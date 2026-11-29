"""The /ticket panels builder under shared/Tickets: real interactions go in, and every message that comes out is one Discord takes."""

import asyncio
import itertools
import json
import os
import re
import subprocess
import sys
import textwrap
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from shared.Tickets import builder
from shared.Tickets import tickets as module
from shared.Utility import panels
from shared.Utility.replies import NO, NOT_YOURS, YES
from tests import wire as wires
from tests.conftest import ROOT
from tests.wire import AMY, BEN, CHANNEL, EPHEMERAL, GUILD, TOP_ROLE, V2

CLOSED = 31
# How the bot under test, whose own /ticket command has the ID 77, writes the command.
COMMAND = "</ticket panels:77>"
INTRO = (
    "## 🎟️ Ticket Panels\nA ticket panel is a message with buttons or a menu that"
    " members open tickets from. Build one here, then post it in a channel."
)
HINT = (
    "*Selecting a channel posts the panel there. A copy posted before stays where"
    " it is and no longer updates.*"
)
EMPTY_LIST = [
    INTRO,
    "**Button Panels:** 0 of 25 saved. A message with up to 5 buttons, one for each"
    " kind of ticket.",
    "**Dropdown Panels:** 0 of 25 saved. A message with one menu of up to 25"
    " options, one for each kind of ticket.",
]
# A panel the way the two old commands saved it, as Firebase gives it back: nothing empty is kept.
OLD_BUTTON = {
    "embed": {
        "title": "Support",
        "description": "Press a button.",
        "color": 5793266,
        "footer": {"text": "", "icon_url": ""},
        "author": {"name": "", "icon_url": ""},
        "thumbnail": "",
        "image": "",
        "timestamp": False,
    },
    "buttons": [
        {
            "label": "Help",
            "emoji": "🎫",
            "color": "green",
            "style": 3,
            "opening_message": "How can we help?",
            "closing_message": "",
        }
    ],
    "type": "button",
    "name": "Main",
    "created_at": "2025-01-01T00:00:00+00:00",
}
OLD_DROPDOWN = {
    "embed": {**OLD_BUTTON["embed"], "title": "Topics"},
    "options": [
        {
            "label": "Report",
            "value": "Report",
            "description": "Report a member",
            "emoji": "",
            "opening_message": "",
            "closing_message": "Thanks.",
        }
    ],
    "type": "dropdown",
    "name": "Menu",
    "created_at": "2025-01-01T00:00:00+00:00",
}


def gone():
    """The error Discord gives for a message that was deleted."""
    return discord.NotFound(MagicMock(status=404, reason="Not Found"), "Unknown")


def forbidden():
    """The error Discord gives for a message of another bot."""
    return discord.Forbidden(MagicMock(status=403, reason="Forbidden"), "Missing")


def refused(code=50035):
    """The error Discord gives for a part it does not take, such as an emoji it does not know; 50006 is its code for an empty message."""
    told = {"code": code, "message": "Invalid"}
    return discord.HTTPException(MagicMock(status=400, reason="Bad"), told)


# How a line that starts a setting begins.
SETTING = re.compile(r"\*\*[^\n]+?:\*\* ")


class Server(wires.Wire):
    """Discord's side of the wire with a channel to post in; posted panels are kept and checked, not sent."""

    def __init__(self, monkeypatch, firebase):
        super().__init__(monkeypatch)
        self.firebase = firebase
        self.guild = self.state._get_guild(GUILD)
        allowed = discord.Permissions(
            view_channel=True, send_messages=True, embed_links=True
        )
        self.guild.get_role(TOP_ROLE)._permissions = allowed.value
        # Messages posted in channels, as {message ID: what it holds now}; `fail` is raised by the next channel request.
        self.posted, self.deleted, self.fail = {}, [], None
        self.posts = itertools.count(5000)

        async def send(channel, content=None, *, embed=None, view=None):
            await asyncio.sleep(0)
            self.trip()
            key = next(self.posts)
            self.keep(key, channel.id, embed, view)
            return SimpleNamespace(id=key, channel=channel)

        async def edit(message, *, embed=None, view=None):
            await asyncio.sleep(0)
            self.trip()
            if message.id not in self.posted:
                raise gone()
            assert self.posted[message.id]["channel"] == message.channel.id
            self.keep(message.id, message.channel.id, embed, view)

        async def delete(message):
            self.trip()
            if self.posted.pop(message.id, None) is None:
                raise gone()
            self.deleted.append(message.id)

        monkeypatch.setattr(discord.TextChannel, "send", send)
        monkeypatch.setattr(discord.PartialMessage, "edit", edit)
        monkeypatch.setattr(discord.PartialMessage, "delete", delete)

        # How often the bot asked Discord for its own commands.
        self.fetches = 0

        async def fetch_commands():
            self.fetches += 1
            return [SimpleNamespace(name="ticket", id=77)]

        self.client.tree.fetch_commands = fetch_commands

        async def inline(function, *args, **kwargs):
            return function(*args, **kwargs)

        monkeypatch.setattr(asyncio, "to_thread", inline)

    def keep(self, key, channel, embed, view):
        """Keeps a posted panel after checking that Discord takes it."""
        payload = {
            "embeds": [embed.to_dict()] if embed else [],
            "components": view.to_components(),
        }
        json.dumps(payload)
        wires.check(payload)
        assert payload["embeds"] or payload["components"], "an empty message"
        self.posted[key] = {"channel": channel, **payload}

    def trip(self):
        """Raises the failure a test asked for, once."""
        error, self.fail = self.fail, None
        if error:
            raise error

    def stored(self, kind=None, panel_id=None):
        """Gives what Firebase holds for the server's panels, a type of them, or one."""
        path = "/".join(f"{one}" for one in (kind, panel_id) if one)
        return self.firebase(f"Ticket Panels/{GUILD}/{path}".rstrip("/")).get()

    def save(self, kind, panel_id, record):
        """Stores a panel as an old command saved it."""
        self.firebase(f"Ticket Panels/{GUILD}/{kind}/{panel_id}").set(record)

    async def settle(self):
        """Lets every callback run to its end."""
        for _ in range(300):
            await asyncio.sleep(0)

    async def open(self, who=AMY):
        """Runs /ticket panels and gives the panel's message."""
        cog, command = module.Ticket(self.client), self.command(who)
        await module.Ticket.ticket_panels.callback(cog, command)
        return self.originals[command.token]

    def texts(self, key) -> list:
        """Gives the texts a message shows, top to bottom, each setting of a group as its own text."""
        parts = wires.flat(self.messages[key]["components"])
        found = []
        for text in (one["content"] for one in parts if one["type"] == 10):
            if not SETTING.match(text):
                found.append(text)
                continue
            for line in text.split("\n"):
                if SETTING.match(line):
                    found.append(line)
                else:
                    found[-1] += f"\n{line}"
        return found

    def controls(self, key) -> list:
        """Gives the labels and placeholders of a message's controls, top to bottom."""
        parts = wires.flat(self.messages[key]["components"])
        return [
            one.get("label") or one.get("placeholder") or wires.mark(one)
            for one in parts
            if one["type"] in (2, 3, 5, 6, 8)
        ]

    def last(self) -> int:
        """Gives the message that was sent last."""
        return max(self.messages)

    def said(self) -> str:
        """Gives the text of the private message that was sent last."""
        return self.messages[self.last()]["content"]

    def fire(self, key, label, values=None, who=AMY, index=0):
        """Starts a press without waiting for it; `values` picks in a menu of texts, `index` chooses among controls sharing a label."""
        parts = wires.flat(self.messages[key]["components"])
        found = [
            one
            for one in parts
            if label in (one.get("label"), one.get("placeholder"), wires.mark(one))
        ]
        one = found[index]
        data = {"custom_id": one["custom_id"], "component_type": one["type"]}
        if values is not None:
            data["values"] = [f"{value}" for value in values]
        self.interaction(3, data, who, key)

    async def press(self, key, label, values=None, who=AMY, index=0, resolved=None):
        """Presses a control and waits for everything it leads to."""
        if resolved is not None:
            return await super().press(key, label, values, who, resolved)
        self.fire(key, label, values, who, index)
        await self.settle()

    async def pick(self, key, channel=CHANNEL):
        """Picks a channel under Posted Message."""
        found = {
            "channels": {
                f"{channel}": {
                    "id": f"{channel}",
                    "type": 0,
                    "name": "x",
                    "permissions": "0",
                }
            }
        }
        await self.press(key, "Select a channel to post in", [channel], resolved=found)

    async def form(self, key, label, *values, index=0):
        """Opens a form with a button and sends it with these values."""
        await self.press(key, label, index=index)
        await self.submit(key, *values)


@pytest.fixture
async def server(monkeypatch, firebase):
    """A server with tickets set up, and Discord's side of the wire."""
    firebase("/Tickets/abc").set(
        {"Server ID": GUILD, "Category ID": 50, "Log Channel ID": 60, "Cooldown": 0}
    )
    made = Server(monkeypatch, firebase)
    yield made
    for task in asyncio.all_tasks():
        if task.get_coro().__name__ == "expire_later":
            task.cancel()


async def built(server, kind="button", name="Main"):
    """Runs /ticket panels and adds a panel; gives the panel's message and the new panel's ID."""
    key = await server.open()
    label = "Add Button Panel" if kind == "button" else "Add Dropdown Panel"
    await server.form(key, label, name)
    return key, next(iter(server.stored(kind)))


# The list


async def test_the_command_opens_a_private_list_with_both_types(server):
    key = await server.open()
    sent = server.messages[key]
    assert sent["flags"] == V2 | EPHEMERAL
    assert server.texts(key) == EMPTY_LIST
    assert server.controls(key) == ["Add Button Panel", "Add Dropdown Panel"]


async def test_tickets_that_are_not_set_up_are_named(server):
    server.firebase("/Tickets/abc").delete()
    key = await server.open()
    assert server.texts(key)[0] == (
        f"{INTRO}\n*Tickets aren't set up in this server yet, so a posted panel"
        " can't open tickets. An admin can set them up with </ticket settings:77>.*"
    )


async def test_adding_a_panel_saves_it_the_way_the_old_commands_did(server):
    key = await server.open()
    await server.press(key, "Add Dropdown Panel")
    modal = server.modal()
    assert modal["title"] == "New Dropdown Panel"
    boxes = [one for one in wires.flat(modal["components"]) if one["type"] == 4]
    assert [(one["label"], one["max_length"]) for one in boxes] == [("Panel Name", 100)]
    await server.submit(key, "  Help Desk ")
    ((panel_id, record),) = server.stored("dropdown").items()
    assert len(panel_id) == 8
    created = record.pop("created_at")
    assert created.endswith("+00:00")
    assert record == {
        "embed": {
            "title": "",
            "description": "",
            "color": 5793266,
            "footer": {"text": "", "icon_url": ""},
            "author": {"name": "", "icon_url": ""},
            "thumbnail": "",
            "image": "",
            "fields": [],
            "timestamp": False,
        },
        "options": [],
        "buttons": [],
        "type": "dropdown",
        "name": "Help Desk",
    }
    assert server.texts(key) == [
        "## 🎟️ Help Desk\nDropdown Panel. Only staff see the name.",
        "**Name:** Help Desk",
        "**Message:** Nothing written yet.",
        "**Options:** 0 of 25. Add one to post.",
        f"**Posted Message:** Not posted yet.\n{HINT}",
        "**Duplicate Panel:** Starts a new panel with this one's message and"
        " options. The copy is not posted.",
        "**Remove Panel:** Deletes this panel.",
    ]
    assert server.controls(key) == [
        "Change Name",
        "Edit Message",
        "Manage Options",
        "Select a channel to post in",
        "Duplicate Panel",
        "Remove Panel",
        "Back",
    ]


async def test_saved_panels_of_both_types_are_listed_without_their_ids(server):
    server.save("button", "p1", {**OLD_BUTTON, "message_id": 4242, "channel_id": 30})
    server.save("dropdown", "p2", OLD_DROPDOWN)
    server.save("dropdown", "p3", {"message_id": 7})
    key = await server.open()
    assert server.texts(key)[3:] == [
        "**Main:** Button Panel with 1 button. Posted in <#30>.",
        "**Menu:** Dropdown Panel with 1 option. Not posted yet.",
        "**Unnamed panel:** Dropdown Panel with 0 options. Posted.",
    ]
    assert "1 of 25 saved." in server.texts(key)[1]
    assert "2 of 25 saved." in server.texts(key)[2]
    assert server.controls(key)[2:] == ["Edit"] * 3
    assert not any("p1" in text or "p2" in text for text in server.texts(key))


async def test_a_type_that_is_full_cannot_take_another_panel(server):
    for number in range(25):
        server.save("button", f"p{number}", {"name": f"N{number}", "type": "button"})
    key = await server.open()
    assert server.find(key, "Add Button Panel")["disabled"] is True
    assert not server.find(key, "Add Dropdown Panel").get("disabled")
    assert "1 / 4" in server.controls(key)


async def test_a_panel_added_when_the_type_filled_up_meanwhile_is_refused(server):
    key = await server.open()
    await server.press(key, "Add Button Panel")
    for number in range(25):
        server.save("button", f"p{number}", {"name": f"N{number}", "type": "button"})
    await server.submit(key, "One More")
    assert server.said() == (
        f"{NO} This server already has 25 button panels. Remove one before adding"
        " another."
    )
    assert len(server.stored("button")) == 25


async def test_two_add_forms_sent_at_once_make_one_panel(server):
    key = await server.open()
    await server.press(key, "Add Button Panel")
    modal = server.modal()
    box = wires.flat(modal["components"])[1]
    rows = [
        {
            "type": 1,
            "components": [
                {"type": 4, "custom_id": box["custom_id"], "value": "Twice"}
            ],
        }
    ]
    data = {"custom_id": modal["custom_id"], "components": rows}
    server.interaction(5, data, AMY, key)
    server.interaction(5, data, AMY, key)
    await server.settle()
    assert len(server.stored("button")) == 1
    assert server.said() == panels.STILL_WORKING


# One panel


async def test_a_new_name_is_saved_and_nothing_else_changes(server):
    server.save("button", "p1", OLD_BUTTON)
    key = await server.open()
    await server.press(key, "Edit")
    await server.press(key, "Change Name")
    box = wires.flat(server.modal()["components"])[1]
    assert box["value"] == "Main"
    await server.submit(key, "Front Desk")
    assert server.stored("button", "p1") == {**OLD_BUTTON, "name": "Front Desk"}
    assert server.texts(key)[1].startswith("**Name:** Front Desk")
    await server.form(key, "Change Name", "   ")
    assert server.said() == f"{NO} Type a name for the panel."
    assert server.stored("button", "p1")["name"] == "Front Desk"


async def test_an_old_panel_shows_what_it_holds(server):
    server.save("button", "p1", {**OLD_BUTTON, "message_id": 4242, "channel_id": 30})
    key = await server.open()
    await server.press(key, "Edit")
    assert server.texts(key) == [
        "## 🎟️ Main\nButton Panel. Only staff see the name.",
        "**Name:** Main",
        "**Message:** Titled **Support**. Opens with a preview.",
        "**Buttons:** 1 of 5, **Help**",
        "**Posted Message:** Posted in <#30>, [view message]"
        f"(https://discord.com/channels/{GUILD}/30/4242).\n{HINT}",
        "**Update:** The posted message updates by itself when you change the panel"
        " here. You can also update it now.",
        "**Duplicate Panel:** Starts a new panel with this one's message and"
        " buttons. The copy is not posted.",
        "**Remove Panel:** Deletes this panel and its posted message.",
    ]
    await server.press(key, "Back")
    assert server.controls(key)[-1] == "Edit"


async def test_the_message_is_written_in_the_designer_and_saved_as_before(server):
    key, panel_id = await built(server)
    await server.press(key, "Edit Message")
    designer = server.last()
    assert designer != key
    assert server.controls(designer) == [
        "Edit Text",
        "Edit Images",
        "Edit Fields",
        "Select a color",
        "Save",
        "Cancel",
    ]
    assert server.messages[designer]["embeds"][-1]["title"] == "Panel Message"
    await server.press(designer, "Edit Text")
    labels = [
        one["label"]
        for one in wires.flat(server.modal()["components"])
        if one["type"] == 4
    ]
    assert labels == ["Embed Title", "Embed Description", "Footer Text", "Author Name"]
    await server.submit(designer, "Support", "Press a button.", "", "")
    await server.press(designer, "Save")
    assert designer not in server.messages
    stored = server.stored("button", panel_id)
    assert stored["embed"] == {
        **OLD_BUTTON["embed"],
        "fields": [],
    }
    assert server.texts(key)[2] == (
        "**Message:** Titled **Support**. Opens with a preview."
    )


async def test_cancelling_the_designer_saves_nothing(server):
    key, panel_id = await built(server)
    before = server.stored("button", panel_id)
    await server.press(key, "Edit Message")
    designer = server.last()
    await server.press(designer, "Edit Text")
    await server.submit(designer, "Support", "", "", "")
    await server.press(designer, "Cancel")
    assert server.stored("button", panel_id) == before


async def test_an_empty_message_cannot_be_saved(server):
    key, panel_id = await built(server)
    await server.press(key, "Edit Message")
    await server.press(server.last(), "Save")
    assert server.said() == f"{NO} The message is empty. Add some text first."


async def test_a_message_saved_for_a_panel_deleted_meanwhile_is_refused(server):
    key, panel_id = await built(server)
    await server.press(key, "Edit Message")
    designer = server.last()
    await server.press(designer, "Edit Text")
    await server.submit(designer, "Support", "", "", "")
    server.firebase(f"Ticket Panels/{GUILD}/button/{panel_id}").delete()
    await server.press(designer, "Save")
    assert server.said() == f"{NO} That panel no longer exists."
    assert server.stored() is None


# Buttons and options


COLORS = {"green": "Green", "blue": "Blue", "red": "Red", "grey": "Grey"}
BUTTON_BOXES = [
    ("Button Label", 80, True),
    ("Emoji", 60, False),
    ("Color", wires.RADIO, list(COLORS.items()), ["grey"], True),
    ("Opening Message, shown in the new ticket", 3900, False),
    ("Closing Message, sent when it closes", 1024, False),
]
OPTION_BOXES = [
    ("Option Label", 100, True),
    ("Description under the Label", 100, False),
    ("Emoji", 60, False),
    ("Opening Message, shown in the new ticket", 3900, False),
    ("Closing Message, sent when it closes", 1024, False),
]


def boxes(server) -> list:
    """Gives the label, limit and whether it is required of each box of the form opened last; a pick gives its options and the one picked in place of a limit."""
    found = []
    for row in server.modal()["components"]:
        one = row["component"] if row["type"] == 18 else row["components"][0]
        label = row["label"] if row["type"] == 18 else one["label"]
        if one["type"] == 4:
            found.append((label, one["max_length"], one["required"]))
        else:
            picked = [o["value"] for o in one["options"] if o.get("default")]
            offered = [(o["value"], o["label"]) for o in one["options"]]
            found.append((label, one["type"], offered, picked, one["required"]))
    return found


async def test_a_button_is_added_in_one_form_and_saved_as_before(server):
    key, panel_id = await built(server)
    await server.press(key, "Manage Buttons")
    assert server.texts(key) == [
        "## 🎟️ Main\nThe buttons of this panel.",
        "**Add Button:** 0 of 5 used. Each button opens a ticket with its own"
        " opening and closing message.",
    ]
    assert server.controls(key) == ["Add Button", "Back"]
    await server.press(key, "Add Button", index=0)
    assert server.modal()["title"] == "Add Button" and boxes(server) == BUTTON_BOXES
    await server.submit(key, " Help ", "🎫", "green", "How can we help?", "")
    assert server.stored("button", panel_id)["buttons"] == OLD_BUTTON["buttons"]
    assert server.texts(key)[1:] == [
        "**Add Button:** 1 of 5 used. Each button opens a ticket with its own"
        " opening and closing message.",
        "**Remove Button:** Select the button to remove.",
        "**1. 🎫 Help:** Green button.\n> **Opening:** How can we help?",
    ]
    assert server.controls(key) == [
        "Add Button",
        "Select the button to remove",
        "Edit Button",
        "Back",
    ]
    await server.press(key, "Back")
    assert server.texts(key)[3] == "**Buttons:** 1 of 5, **Help**"


async def test_an_option_is_added_in_one_form_and_saved_as_before(server):
    key, panel_id = await built(server, "dropdown", "Menu")
    await server.press(key, "Manage Options")
    await server.press(key, "Add Option", index=0)
    assert server.modal()["title"] == "Add Option" and boxes(server) == OPTION_BOXES
    await server.submit(key, "Report", "Report a member", "", "", "Thanks.")
    assert server.stored("dropdown", panel_id)["options"] == OLD_DROPDOWN["options"]
    assert server.texts(key)[3] == (
        "**1. Report:** Report a member\n> **Closing:** Thanks."
    )
    await server.form(key, "Add Option", "Report", "", "", "", "", index=0)
    assert server.said() == f"{NO} This panel already has an option called **Report**."
    assert len(server.stored("dropdown", panel_id)["options"]) == 1


@pytest.mark.parametrize(
    "values, answer",
    [
        (
            ("Help", ":ticket:", "red", "", ""),
            f"{NO} I can't read **:ticket:** as an emoji. Paste one emoji, or leave"
            " the box empty.",
        ),
        (("   ", "", "red", "", ""), f"{NO} Type a label."),
    ],
)
async def test_a_button_that_discord_would_refuse_is_not_saved(server, values, answer):
    key, panel_id = await built(server)
    await server.press(key, "Manage Buttons")
    await server.form(key, "Add Button", *values, index=0)
    assert server.said() == answer
    assert not server.stored("button", panel_id).get("buttons")


@pytest.mark.parametrize(
    "typed, kept",
    [
        ("<:yes:1036811164891480194>", "<:yes:1036811164891480194>"),
        ("<a:hoyoverse:1366950037728530472>", "<a:hoyoverse:1366950037728530472>"),
        ("1️⃣", "1️⃣"),
        ("👨‍👩‍👧", "👨‍👩‍👧"),
    ],
)
async def test_emojis_are_read(server, typed, kept):
    key, panel_id = await built(server)
    await server.press(key, "Manage Buttons")
    await server.form(key, "Add Button", "Help", typed, "blue", "", "", index=0)
    made = server.stored("button", panel_id)["buttons"][0]
    assert (made["emoji"], made["color"], made["style"]) == (kept, "blue", 1)


def test_a_color_the_form_does_not_offer_is_still_checked():
    """A form sent by hand cannot save a color no button has; gray is read as grey."""
    made = builder.typed_choice("button", {}, ("Help", "", "gray", "", ""))
    assert (made["color"], made["style"]) == ("grey", 2)
    with pytest.raises(builder.Refused) as refused:
        builder.typed_choice("button", {}, ("Help", "", "purple", "", ""))
    assert str(refused.value) == f"{NO} A button can be green, blue, red or grey."


async def test_the_color_of_a_button_is_picked_and_shows_the_one_saved(server):
    key, panel_id = await built(server)
    await server.press(key, "Manage Buttons")
    await server.form(key, "Add Button", "Help", "", "red", "", "", index=0)
    await server.press(key, "Edit Button")
    color = server.modal()["components"][2]
    assert (color["type"], color["label"]) == (18, "Color")
    assert color["component"]["type"] == wires.RADIO
    assert boxes(server)[2] == (
        "Color",
        wires.RADIO,
        list(COLORS.items()),
        ["red"],
        True,
    )
    assert all(row["type"] == 18 for row in server.modal()["components"])
    await server.submit(key, "Help", "", "green", "", "")
    made = server.stored("button", panel_id)["buttons"][0]
    assert (made["color"], made["style"]) == ("green", 3)


async def test_a_sixth_button_is_refused(server):
    five = [{**OLD_BUTTON["buttons"][0], "label": f"B{n}"} for n in range(5)]
    server.save("button", "p1", {**OLD_BUTTON, "buttons": five[:4]})
    key = await server.open()
    await server.press(key, "Edit")
    await server.press(key, "Manage Buttons")
    await server.press(key, "Add Button", index=0)
    server.save("button", "p1", {**OLD_BUTTON, "buttons": five})
    await server.submit(key, "Sixth", "", "red", "", "")
    assert server.said() == (
        f"{NO} A button panel can have at most 5 buttons. Remove one first."
    )
    assert server.stored("button", "p1")["buttons"] == five
    assert server.find(key, "Add Button")["disabled"] is True


async def test_a_button_is_edited_in_place_and_keeps_what_was_not_typed(server):
    server.save("button", "p1", OLD_BUTTON)
    key = await server.open()
    await server.press(key, "Edit")
    await server.press(key, "Manage Buttons")
    await server.press(key, "Edit Button")
    assert server.modal()["title"] == "Edit Button"
    found = [
        one for one in wires.flat(server.modal()["components"]) if one["type"] == 4
    ]
    assert [one.get("value") for one in found] == [
        "Help",
        "🎫",
        "How can we help?",
        None,
    ]
    assert boxes(server)[2][3] == ["green"]
    await server.submit(key, "Help", "🎫", "red", "How can we help?", "Bye.")
    assert server.stored("button", "p1") == {
        **OLD_BUTTON,
        "buttons": [
            {
                **OLD_BUTTON["buttons"][0],
                "color": "red",
                "style": 4,
                "closing_message": "Bye.",
            }
        ],
    }


async def test_an_edit_of_a_button_that_changed_meanwhile_is_refused(server):
    server.save("button", "p1", OLD_BUTTON)
    key = await server.open()
    await server.press(key, "Edit")
    await server.press(key, "Manage Buttons")
    await server.press(key, "Edit Button")
    other = {**OLD_BUTTON["buttons"][0], "label": "Other"}
    server.save("button", "p1", {**OLD_BUTTON, "buttons": [other]})
    await server.submit(key, "Mine", "", "red", "", "")
    assert server.said() == (
        f"{NO} This panel was changed somewhere else. Check it and try again."
    )
    assert server.stored("button", "p1")["buttons"] == [other]
    assert "**1. 🎫 Other:**" in server.texts(key)[-1]


async def test_a_long_stored_text_is_kept_whole_when_its_box_is_left_alone(server):
    long = "x" * 3990
    button = {**OLD_BUTTON["buttons"][0], "opening_message": long}
    server.save("button", "p1", {**OLD_BUTTON, "buttons": [button]})
    key = await server.open()
    await server.press(key, "Edit")
    await server.press(key, "Manage Buttons")
    await server.press(key, "Edit Button")
    await server.submit(key, "Help", "🎫", "blue", long[:3900], "")
    made = server.stored("button", "p1")["buttons"][0]
    assert made["opening_message"] == long and made["color"] == "blue"


async def test_removing_a_button_asks_first(server):
    two = [OLD_BUTTON["buttons"][0], {**OLD_BUTTON["buttons"][0], "label": "Report"}]
    server.save("button", "p1", {**OLD_BUTTON, "buttons": two})
    key = await server.open()
    await server.press(key, "Edit")
    await server.press(key, "Manage Buttons")
    menu = server.find(key, "Select the button to remove")
    assert [(one["label"], one["value"]) for one in menu["options"]] == [
        ("1. Help", "0"),
        ("2. Report", "1"),
    ]
    await server.press(key, "Select the button to remove", ["1"])
    question = server.last()
    assert server.messages[question]["content"] == (
        "⚠️ Remove the button **Report**? This deletes its opening and closing"
        " message."
    )
    assert server.controls(question) == ["Remove Button", "Cancel"]
    await server.press(question, "Cancel")
    assert server.messages[question]["content"] == "Cancelled, nothing was changed."
    assert server.stored("button", "p1")["buttons"] == two
    await server.press(key, "Select the button to remove", ["1"])
    question = server.last()
    await server.press(question, "Remove Button")
    assert server.messages[question]["content"] == (
        f"{YES} The button **Report** was removed."
    )
    assert server.messages[question]["components"] == []
    assert server.stored("button", "p1")["buttons"] == two[:1]
    assert server.controls(key) == [
        "Add Button",
        "Select the button to remove",
        "Edit Button",
        "Back",
    ]


async def test_two_confirmations_at_once_remove_one_button(server):
    three = [{**OLD_BUTTON["buttons"][0], "label": f"B{n}"} for n in range(3)]
    server.save("button", "p1", {**OLD_BUTTON, "buttons": three})
    key = await server.open()
    await server.press(key, "Edit")
    await server.press(key, "Manage Buttons")
    await server.press(key, "Select the button to remove", ["1"])
    question = server.last()
    server.fire(question, "Remove Button")
    server.fire(question, "Remove Button")
    await server.settle()
    assert server.stored("button", "p1")["buttons"] == [three[0], three[2]]


async def test_the_last_button_of_a_posted_panel_stays(server):
    server.save("button", "p1", {**OLD_BUTTON, "message_id": 4242, "channel_id": 30})
    key = await server.open()
    await server.press(key, "Edit")
    await server.press(key, "Manage Buttons")
    await server.press(key, "Select the button to remove", ["0"])
    assert server.said() == (
        f"{NO} A posted panel needs at least one button. Add another before you"
        " remove this one, or delete the panel."
    )
    assert server.stored("button", "p1")["buttons"] == OLD_BUTTON["buttons"]


# Posting


async def test_posting_needs_something_to_offer_and_a_usable_channel(server):
    key, panel_id = await built(server)
    await server.pick(key)
    assert server.said() == (
        f"{NO} Add at least one button before you post this panel. Press **Manage"
        " Buttons**."
    )
    await server.press(key, "Manage Buttons")
    await server.form(key, "Add Button", "Help", "", "grey", "", "", index=0)
    await server.press(key, "Back")
    await server.pick(key, CLOSED)
    assert server.said() == (
        f"{NO} I can't use <#31>. I need the **Send Messages, Embed Links** permission"
        " there."
    )
    assert server.posted == {}
    menu = server.find(key, "Select a channel to post in")
    assert menu["channel_types"] == [0, 5, 2, 13] and menu["min_values"] == 1


async def test_a_panel_with_buttons_and_no_message_is_posted_as_the_old_commands_did(
    server,
):
    key, panel_id = await built(server)
    await server.press(key, "Manage Buttons")
    await server.form(key, "Add Button", "Help", "", "grey", "", "", index=0)
    await server.press(key, "Back")
    mark = len(server.messages)
    await server.pick(key)
    assert len(server.messages) == mark
    ((message, posted),) = server.posted.items()
    assert posted["embeds"] == []
    assert [one["label"] for one in posted["components"][0]["components"]] == ["Help"]
    assert server.stored("button", panel_id)["message_id"] == message
    await server.press(key, "Manage Buttons")
    await server.form(key, "Add Button", "Report", "", "red", "", "", index=0)
    buttons = server.posted[message]["components"][0]["components"]
    assert [one["label"] for one in buttons] == ["Help", "Report"]
    assert server.posted[message]["embeds"] == []


async def test_discord_refusing_a_panel_for_having_no_message_is_said(server):
    key, panel_id = await built(server)
    await server.press(key, "Manage Buttons")
    await server.form(key, "Add Button", "Help", "", "grey", "", "", index=0)
    await server.press(key, "Back")
    server.fail = refused(50006)
    await server.pick(key)
    assert server.said() == (
        f"{NO} Discord refused this panel because it has no message. Press **Edit"
        " Message** and write one first."
    )
    server.fail = refused()
    await server.pick(key)
    assert server.said().startswith(f"{NO} Discord refused this panel. Check that")
    assert server.posted == {} and "message_id" not in server.stored("button", panel_id)


async def test_a_posted_panel_carries_the_ids_old_panels_carry(server):
    two = [OLD_BUTTON["buttons"][0], {**OLD_BUTTON["buttons"][0], "label": "Report"}]
    server.save("button", "p1", {**OLD_BUTTON, "buttons": two})
    server.save("dropdown", "p2", OLD_DROPDOWN)
    key = await server.open()
    await server.press(key, "Edit", index=0)
    mark = len(server.messages)
    await server.pick(key)
    assert len(server.messages) == mark
    ((message, posted),) = server.posted.items()
    assert posted["channel"] == CHANNEL
    assert posted["embeds"][0]["title"] == "Support"
    buttons = posted["components"][0]["components"]
    assert [(one["custom_id"], one["label"], one["style"]) for one in buttons] == [
        ("create", "Help", 3),
        ("create:1", "Report", 3),
    ]
    assert buttons[0]["emoji"]["name"] == "🎫"
    assert server.stored("button", "p1") == {
        **OLD_BUTTON,
        "buttons": two,
        "message_id": message,
        "channel_id": CHANNEL,
    }
    assert server.texts(key)[4].startswith(
        f"**Posted Message:** Posted in <#{CHANNEL}>, [view message]"
        f"(https://discord.com/channels/{GUILD}/{CHANNEL}/{message})."
    )
    await server.press(key, "Back")
    await server.press(key, "Edit", index=1)
    await server.pick(key)
    menu = server.posted[max(server.posted)]["components"][0]["components"][0]
    assert menu["custom_id"] == "ticketcreation"
    assert menu["placeholder"] == "Select a ticket category..."
    assert [(one["label"], one["value"]) for one in menu["options"]] == [
        ("Report", "Report")
    ]
    assert menu["options"][0]["description"] == "Report a member"


async def test_two_picks_at_once_post_one_message(server):
    server.save("button", "p1", OLD_BUTTON)
    key = await server.open()
    await server.press(key, "Edit")
    one = server.find(key, "Select a channel to post in")
    found = {
        "channels": {"30": {"id": "30", "type": 0, "name": "x", "permissions": "0"}}
    }
    data = {
        "custom_id": one["custom_id"],
        "component_type": 8,
        "values": ["30"],
        "resolved": found,
    }
    server.interaction(3, data, AMY, key)
    server.interaction(3, data, AMY, key)
    await server.settle()
    assert len(server.posted) == 1
    assert server.said() == panels.STILL_WORKING


async def test_posting_again_follows_the_new_copy_and_leaves_the_old_one(server):
    server.save("button", "p1", OLD_BUTTON)
    key = await server.open()
    await server.press(key, "Edit")
    await server.pick(key)
    await server.pick(key)
    first, second = sorted(server.posted)
    assert server.stored("button", "p1")["message_id"] == second
    assert server.deleted == []
    await server.form(key, "Change Name", "Renamed")
    await server.press(key, "Manage Buttons")
    await server.form(key, "Edit Button", "Changed", "", "red", "", "")
    labels = {
        message: posted["components"][0]["components"][0]["label"]
        for message, posted in server.posted.items()
    }
    assert labels == {first: "Help", second: "Changed"}


async def test_a_panel_that_cannot_be_posted_is_explained(server, caplog):
    server.save("button", "p1", OLD_BUTTON)
    key = await server.open()
    await server.press(key, "Edit")
    server.fail = forbidden()
    await server.pick(key)
    assert server.said() == f"{NO} I don't have permission to post in that channel."
    server.fail = refused()
    await server.pick(key)
    assert server.said() == (
        f"{NO} Discord refused this panel. Check that every emoji is one I can use"
        " and that the image links in its message work."
    )
    server.fail = discord.HTTPException(MagicMock(status=500, reason="x"), "secret")
    await server.pick(key)
    assert server.said() == (
        f"{NO} Something went wrong on our side. Please try again in a moment."
    )
    assert "Could not post in that channel" in caplog.text
    assert "message_id" not in server.stored("button", "p1")


async def test_posting_a_panel_deleted_meanwhile_does_not_bring_it_back(server):
    server.save("button", "p1", OLD_BUTTON)
    key = await server.open()
    await server.press(key, "Edit")
    server.firebase(f"Ticket Panels/{GUILD}/button/p1").delete()
    await server.pick(key)
    assert server.said() == f"{NO} That panel no longer exists."
    assert server.stored() is None and server.posted == {}
    assert server.texts(key) == EMPTY_LIST


async def posted_panel(server):
    """A saved button panel posted in the channel; gives the builder's message and the posted one."""
    server.save("button", "p1", OLD_BUTTON)
    key = await server.open()
    await server.press(key, "Edit")
    await server.pick(key)
    return key, next(iter(server.posted))


async def test_every_change_shows_on_the_posted_message(server):
    key, message = await posted_panel(server)
    await server.press(key, "Manage Buttons")
    await server.form(key, "Add Button", "Report", "", "red", "", "", index=0)
    buttons = server.posted[message]["components"][0]["components"]
    assert [(one["custom_id"], one["label"]) for one in buttons] == [
        ("create", "Help"),
        ("create:1", "Report"),
    ]
    await server.press(key, "Back")
    await server.press(key, "Edit Message")
    designer = server.last()
    await server.press(designer, "Edit Text")
    await server.submit(designer, "New Title", "Press a button.", "", "")
    await server.press(designer, "Save")
    assert server.posted[message]["embeds"][0]["title"] == "New Title"
    server.firebase(f"Ticket Panels/{GUILD}/button/p1/embed/title").set("By Hand")
    await server.press(key, "Update Now")
    assert server.posted[message]["embeds"][0]["title"] == "By Hand"
    assert server.stored("button", "p1")["message_id"] == message


async def test_a_posted_message_that_was_deleted_is_forgotten_and_said(server):
    key, message = await posted_panel(server)
    del server.posted[message]
    await server.form(key, "Change Name", "Renamed")
    assert server.stored("button", "p1")["message_id"] == message
    await server.press(key, "Update Now")
    assert server.said() == (
        f"{NO} I couldn't find the posted message, so it was probably deleted. Your"
        " change is saved. Post the panel again under **Posted Message**."
    )
    stored = server.stored("button", "p1")
    assert "message_id" not in stored and "channel_id" not in stored
    assert stored == {**OLD_BUTTON, "name": "Renamed"}
    assert server.texts(key)[4].startswith("**Posted Message:** Not posted yet.")
    assert "Update Now" not in server.controls(key)


async def test_a_posted_message_in_a_deleted_channel_is_forgotten(server):
    server.save("button", "p1", {**OLD_BUTTON, "message_id": 4242, "channel_id": 77})
    key = await server.open()
    assert server.texts(key)[3] == (
        "**Main:** Button Panel with 1 button. Posted in a channel that no longer"
        " exists."
    )
    await server.press(key, "Edit")
    await server.press(key, "Update Now")
    assert server.said().startswith(f"{NO} I couldn't find the posted message, so")
    assert server.stored("button", "p1") == OLD_BUTTON


async def test_an_old_record_without_its_channel_is_looked_for_here(server):
    server.save("button", "p1", {**OLD_BUTTON, "message_id": 4242})
    server.posted[4242] = {"channel": CHANNEL}
    key = await server.open()
    await server.press(key, "Edit")
    assert server.texts(key)[4].startswith("**Posted Message:** Posted.\n")
    await server.press(key, "Update Now")
    assert server.posted[4242]["embeds"][0]["title"] == "Support"
    del server.posted[4242]
    await server.press(key, "Update Now")
    assert server.said() == (
        f"{NO} I couldn't find the posted message from this channel. Your change is"
        f" saved. Run {COMMAND} in the channel the panel is in, or post it again"
        " under **Posted Message**."
    )
    assert server.stored("button", "p1")["message_id"] == 4242


async def test_a_posted_message_i_cannot_edit_is_explained(server, caplog):
    key, message = await posted_panel(server)
    server.fail = forbidden()
    await server.press(key, "Update Now")
    assert server.said() == (
        f"{NO} I can't edit the posted message. Your change is saved. Post the panel"
        " again under **Posted Message**."
    )
    server.fail = refused()
    await server.press(key, "Update Now")
    assert server.said().startswith(f"{NO} Discord refused this panel.")
    assert server.stored("button", "p1")["message_id"] == message


# Duplicating and deleting


async def test_a_copy_has_the_message_and_buttons_and_is_not_posted(server):
    key, message = await posted_panel(server)
    await server.form(key, "Duplicate Panel", "Second")
    saved = server.stored("button")
    assert len(saved) == 2
    copy = next(one for name, one in saved.items() if name != "p1")
    assert copy.pop("created_at") != OLD_BUTTON["created_at"]
    assert copy == {
        "embed": {**OLD_BUTTON["embed"], "fields": []},
        "buttons": OLD_BUTTON["buttons"],
        "options": [],
        "type": "button",
        "name": "Second",
    }
    assert saved["p1"]["message_id"] == message
    assert server.texts(key)[1].startswith("**Name:** Second")
    assert server.texts(key)[4].startswith("**Posted Message:** Not posted yet.")


async def test_a_copy_is_refused_when_the_type_is_full(server):
    for number in range(25):
        server.save("button", f"p{number}", {**OLD_BUTTON, "name": f"N{number}"})
    key = await server.open()
    await server.press(key, "Edit", index=0)
    await server.form(key, "Duplicate Panel", "One More")
    assert server.said().startswith(f"{NO} This server already has 25 button panels.")
    assert len(server.stored("button")) == 25


async def test_deleting_asks_first_and_cancel_keeps_the_panel(server):
    key, message = await posted_panel(server)
    server.save("button", "p2", {**OLD_BUTTON, "name": "Other"})
    await server.press(key, "Remove Panel")
    question = server.last()
    assert server.messages[question]["content"] == (
        "⚠️ Remove the panel **Main**? Its posted message will be deleted too."
    )
    assert server.controls(question) == ["Remove Panel", "Cancel"]
    await server.press(question, "Cancel")
    assert set(server.stored("button")) == {"p1", "p2"} and message in server.posted
    await server.press(key, "Remove Panel")
    question = server.last()
    await server.press(question, "Remove Panel")
    assert server.messages[question]["content"] == (
        f"{YES} The panel **Main** was removed. Its posted message was deleted too."
    )
    assert server.deleted == [message]
    assert set(server.stored("button")) == {"p2"}
    assert server.texts(key)[3:] == [
        "**Other:** Button Panel with 1 button. Not posted yet."
    ]


async def test_two_delete_confirmations_at_once_delete_once(server):
    key, message = await posted_panel(server)
    await server.press(key, "Remove Panel")
    question = server.last()
    server.fire(question, "Remove Panel")
    server.fire(question, "Remove Panel")
    await server.settle()
    assert server.deleted == [message] and server.stored() is None


async def test_deleting_a_panel_whose_message_is_already_gone(server):
    key, message = await posted_panel(server)
    del server.posted[message]
    await server.press(key, "Remove Panel")
    await server.press(server.last(), "Remove Panel")
    assert server.stored() is None
    assert server.said().startswith(f"{YES} The panel **Main** was removed.")


async def test_a_panel_that_was_never_posted_is_deleted_without_touching_discord(
    server,
):
    server.save("button", "p1", OLD_BUTTON)
    key = await server.open()
    await server.press(key, "Edit")
    await server.press(key, "Remove Panel")
    question = server.last()
    assert server.messages[question]["content"] == "⚠️ Remove the panel **Main**?"
    server.fail = forbidden()
    await server.press(question, "Remove Panel")
    assert server.said() == f"{YES} The panel **Main** was removed."
    assert server.stored() is None


async def test_a_panel_whose_message_cannot_be_deleted_is_kept(server):
    key, message = await posted_panel(server)
    await server.press(key, "Remove Panel")
    server.fail = forbidden()
    await server.press(server.last(), "Remove Panel")
    assert server.said() == (
        f"{NO} I don't have permission to delete the posted panel."
    )
    assert server.stored("button", "p1")["message_id"] == message
    assert message in server.posted
    assert server.texts(key)[1].startswith("**Name:** Main")


# What is stored


EMBED_AS_BEFORE = {
    "title": "Support",
    "description": "Press a button.",
    "color": 5763719,
    "footer": {"text": "Foot", "icon_url": "https://x.test/f.png"},
    "author": {"name": "Auth", "icon_url": ""},
    "thumbnail": "",
    "image": "https://x.test/a.png",
    "fields": [{"name": "F", "value": "V", "inline": False}],
    "timestamp": False,
}
# What /ticket button and /ticket dropdown at b5e2d66 stored for these inputs, read from their own Save.
AS_BEFORE = {
    "button": {
        "embed": EMBED_AS_BEFORE,
        "buttons": [
            {
                "label": "Help",
                "emoji": "🎫",
                "color": "green",
                "style": 3,
                "opening_message": "How can we help?",
                "closing_message": "",
            },
            {
                "label": "Report",
                "emoji": "",
                "color": "red",
                "style": 4,
                "opening_message": "",
                "closing_message": "Bye.",
            },
        ],
        "options": [],
        "type": "button",
        "name": "Main",
    },
    "dropdown": {
        "embed": EMBED_AS_BEFORE,
        "buttons": [],
        "options": [
            {
                "label": "Help",
                "value": "Help",
                "description": "Get help",
                "emoji": "🎫",
                "opening_message": "How can we help?",
                "closing_message": "",
            },
            {
                "label": "Report",
                "value": "Report",
                "description": "",
                "emoji": "",
                "opening_message": "",
                "closing_message": "Bye.",
            },
        ],
        "type": "dropdown",
        "name": "Main",
    },
}


@pytest.mark.parametrize("kind", ["button", "dropdown"])
async def test_a_panel_built_here_is_stored_exactly_as_the_old_commands_stored_it(
    server, kind
):
    key, panel_id = await built(server, kind)
    await server.press(key, "Edit Message")
    designer = server.last()
    await server.form(
        designer, "Edit Text", "Support", "Press a button.", "Foot", "Auth"
    )
    await server.form(
        designer, "Edit Images", "https://x.test/a.png", "", "", "https://x.test/f.png"
    )
    await server.press(designer, "Select a color", [5763719])
    await server.press(designer, "Edit Fields")
    await server.form(designer, "Add Field", "F", "V", False)
    await server.press(designer, "Back")
    await server.press(designer, "Save")
    if kind == "button":
        await server.press(key, "Manage Buttons")
        await server.form(
            key, "Add Button", "Help", "🎫", "green", "How can we help?", "", index=0
        )
        await server.form(key, "Add Button", "Report", "", "red", "", "Bye.", index=0)
    else:
        await server.press(key, "Manage Options")
        await server.form(
            key, "Add Option", "Help", "Get help", "🎫", "How can we help?", "", index=0
        )
        await server.form(key, "Add Option", "Report", "", "", "", "Bye.", index=0)
    stored = server.stored(kind, panel_id)
    assert stored.pop("created_at")
    assert stored == AS_BEFORE[kind]
    assert list(server.stored()) == [kind]


async def test_opening_and_looking_writes_nothing(server):
    server.save("button", "p1", {**OLD_BUTTON, "message_id": 4242, "channel_id": 30})
    server.save("dropdown", "p2", OLD_DROPDOWN)
    before = json.dumps(server.stored(), sort_keys=True)
    key = await server.open()
    await server.press(key, "Edit", index=0)
    await server.press(key, "Manage Buttons")
    await server.form(key, "Edit Button", "Help", "🎫", "green", "How can we help?", "")
    await server.press(key, "Back")
    await server.form(key, "Change Name", "Main")
    await server.press(key, "Edit Message")
    await server.press(server.last(), "Save")
    await server.press(key, "Back")
    assert json.dumps(server.stored(), sort_keys=True) == before
    assert server.posted == {} and server.deleted == []


# Who may press, and when it ends


async def test_only_the_member_who_opened_it_can_press(server):
    key = await server.open()
    await server.press(key, "Add Button Panel", who=BEN)
    assert server.said() == NOT_YOURS
    assert [
        payload for _, _, payload in server.requests if (payload or {}).get("type") == 9
    ] == []


async def test_a_timed_out_panel_keeps_its_controls_disabled(server, monkeypatch):
    monkeypatch.setattr(panels, "LIFETIME", 0)
    server.save("button", "p1", OLD_BUTTON)
    key = await server.open()
    before = server.controls(key)
    await server.settle()
    assert server.controls(key) == before != []
    parts = wires.flat(server.messages[key]["components"])
    assert all(one["disabled"] for one in parts if one["type"] in (2, 3, 5, 6, 8))
    assert "expired" not in " ".join(server.texts(key))


async def test_a_form_sent_after_the_time_ran_out_still_saves(server, monkeypatch):
    server.save("dropdown", "p1", OLD_DROPDOWN)
    key = await server.open()
    await server.press(key, "Add Button Panel")
    monkeypatch.setattr(panels, "LIFETIME", 0)
    await server.press(key, "Edit")
    monkeypatch.setattr(panels, "LIFETIME", 840)
    await server.submit(key, "Late")
    assert [one["name"] for one in server.stored("button").values()] == ["Late"]
    fresh = server.last()
    assert fresh != key and "Add Button Panel" in server.controls(fresh)


# Two moderators at once


def typed(server, *values) -> dict:
    """Gives the data of the open form filled with these values, to send later."""
    return server.filled(*values)


@pytest.fixture
def threads(monkeypatch):
    """Makes database work give the event loop back, as a real thread does."""

    async def threaded(function, *args, **kwargs):
        await asyncio.sleep(0)
        return function(*args, **kwargs)

    monkeypatch.setattr(asyncio, "to_thread", threaded)


async def two_at_buttons(server, record):
    """Opens one stored panel's buttons for Amy and for Ben and gives both messages."""
    server.save("button", "p1", record)
    amy, ben = await server.open(AMY), await server.open(BEN)
    for key, who in ((amy, AMY), (ben, BEN)):
        await server.press(key, "Edit", who=who)
        await server.press(key, "Manage Buttons", who=who)
    return amy, ben


def labels(server) -> list:
    """Gives the labels of the stored panel's buttons, in order."""
    return [one["label"] for one in server.stored("button", "p1").get("buttons", [])]


async def test_two_moderators_adding_a_button_at_once_keep_both(server, threads):
    amy, ben = await two_at_buttons(server, {**OLD_BUTTON, "message_id": 5000})
    server.posted[5000] = {"channel": CHANNEL}
    await server.press(amy, "Add Button", who=AMY)
    first = typed(server, "Amy", "", "green", "", "")
    await server.press(ben, "Add Button", who=BEN)
    second = typed(server, "Ben", "", "red", "", "")
    server.interaction(5, first, AMY, amy)
    server.interaction(5, second, BEN, ben)
    await server.settle()
    assert labels(server) == ["Help", "Amy", "Ben"]
    shown = server.posted[5000]["components"][0]["components"]
    assert [one["label"] for one in shown] == ["Help", "Amy", "Ben"]
    assert vars(server.client)["ticket_panel_turns"].data == {}


async def test_an_edit_and_an_add_at_once_both_count(server, threads):
    amy, ben = await two_at_buttons(server, OLD_BUTTON)
    await server.press(amy, "Edit Button", who=AMY)
    first = typed(server, "Aid", "", "green", "", "")
    await server.press(ben, "Add Button", who=BEN)
    second = typed(server, "Ben", "", "red", "", "")
    server.interaction(5, second, BEN, ben)
    server.interaction(5, first, AMY, amy)
    await server.settle()
    assert labels(server) == ["Aid", "Ben"]


async def test_two_edits_of_one_button_at_once_refuse_the_later_one(server, threads):
    amy, ben = await two_at_buttons(server, OLD_BUTTON)
    await server.press(amy, "Edit Button", who=AMY)
    first = typed(server, "Aid", "", "green", "", "")
    await server.press(ben, "Edit Button", who=BEN)
    second = typed(server, "Assist", "", "red", "", "")
    server.interaction(5, first, AMY, amy)
    server.interaction(5, second, BEN, ben)
    await server.settle()
    assert labels(server) == ["Aid"]
    assert server.said() == (
        f"{NO} This panel was changed somewhere else. Check it and try again."
    )


async def test_five_buttons_stay_the_most_when_two_are_added_at_once(server, threads):
    four = [{**OLD_BUTTON["buttons"][0], "label": f"B{n}"} for n in range(4)]
    amy, ben = await two_at_buttons(server, {**OLD_BUTTON, "buttons": four})
    await server.press(amy, "Add Button", who=AMY)
    first = typed(server, "Amy", "", "green", "", "")
    await server.press(ben, "Add Button", who=BEN)
    second = typed(server, "Ben", "", "red", "", "")
    server.interaction(5, first, AMY, amy)
    server.interaction(5, second, BEN, ben)
    await server.settle()
    assert labels(server) == ["B0", "B1", "B2", "B3", "Amy"]
    assert server.said() == (
        f"{NO} A button panel can have at most 5 buttons. Remove one first."
    )


async def test_a_change_that_fails_lets_the_next_one_through(server, threads):
    amy, ben = await two_at_buttons(server, {**OLD_BUTTON, "message_id": 5000})
    server.posted[5000] = {"channel": CHANNEL}
    server.fail = RuntimeError("down")
    await server.form(amy, "Add Button", "Amy", "", "green", "", "", index=0)
    await server.form(amy, "Add Button", "Ben", "", "red", "", "", index=0)
    assert labels(server) == ["Help", "Amy", "Ben"]
    assert vars(server.client)["ticket_panel_turns"].data == {}


# Limits


def size(server, key):
    """Gives a message's number of components and characters of text as Discord counts them."""
    parts = wires.flat(server.messages[key]["components"])
    return len(parts), sum(len(one["content"]) for one in parts if one["type"] == 10)


async def every_page(server, key) -> list:
    """Walks a panel's pages and gives the size of each."""
    sizes = [size(server, key)]
    while panels.NEXT_EMOJI in server.controls(key) and not server.find(
        key, panels.NEXT_EMOJI
    ).get("disabled"):
        await server.press(key, panels.NEXT_EMOJI)
        sizes.append(size(server, key))
    return sizes


async def first_page(server, key) -> None:
    """Goes back to a panel's first page."""
    while panels.PREVIOUS_EMOJI in server.controls(key) and not server.find(
        key, panels.PREVIOUS_EMOJI
    ).get("disabled"):
        await server.press(key, panels.PREVIOUS_EMOJI)


async def manage_first(server, key, kind) -> None:
    """Opens the first listed panel of a type, turning the pages to it."""
    await first_page(server, key)
    while True:
        rows = [text for text in server.texts(key) if " Panel with " in text]
        found = [n for n, text in enumerate(rows) if f"{kind} Panel with" in text]
        if found:
            return await server.press(key, "Edit", index=found[0])
        await server.press(key, panels.NEXT_EMOJI)


async def test_everything_fits_discord_with_the_longest_real_data(
    server, monkeypatch, caplog
):
    wide, markdown = "W" * 100, "*_~`|" * 20
    field = {"name": "W" * 256, "value": "W" * 1024, "inline": True}
    embed = {
        **OLD_BUTTON["embed"],
        "title": "*" * 256,
        "description": "W" * 2000,
        "fields": [field] * 2,
    }
    option = {
        "label": markdown,
        "value": markdown,
        "description": markdown,
        "emoji": "<a:" + "e" * 32 + ":12345678901234567890>",
        "opening_message": "*" * 3900,
        "closing_message": "*" * 1024,
    }
    options = [{**option, "label": f"{n:02}{markdown}"[:100]} for n in range(25)]
    button = {**option, "label": "*" * 80, "color": "green", "style": 3}
    for number in range(25):
        posted = {"message_id": 10**19 + number, "channel_id": CHANNEL}
        server.save(
            "button",
            f"b{number:02}",
            {
                **OLD_BUTTON,
                **posted,
                "name": markdown,
                "embed": embed,
                "buttons": [button] * 5,
            },
        )
        server.save(
            "dropdown",
            f"d{number:02}",
            {
                **OLD_DROPDOWN,
                **posted,
                "name": wide,
                "embed": embed,
                "options": options,
            },
        )
    server.firebase("/Tickets/abc").delete()
    # The longest ID a bot's own /ticket command can have.
    server.client.ticket_command = 2**64 - 1
    key = await server.open()
    sizes = await every_page(server, key)
    assert len(sizes) == 7
    for kind, noun in (("Button", "Button"), ("Dropdown", "Option")):
        await manage_first(server, key, kind)
        sizes.append(size(server, key))
        await server.press(key, f"Manage {noun}s")
        sizes += await every_page(server, key)
        await server.press(key, f"Edit {noun}", index=0)
        wires.check_modal(server.modal())
        await first_page(server, key)
        menu = server.find(key, f"Select the {noun.lower()} to remove")
        assert len(menu["options"]) == (5 if kind == "Button" else 25)
        await server.press(key, "Back")
        await server.pick(key)
        sizes.append(size(server, key))
        await server.press(key, "Back")
    monkeypatch.setattr(panels, "LIFETIME", 0)
    late = await server.open()
    await server.settle()
    sizes.append(size(server, late))
    assert "failed" not in caplog.text
    assert max(count for count, _ in sizes) == 36
    assert max(text for _, text in sizes) == 3538
    assert len(server.posted) == 2
    for posted in server.posted.values():
        wires.check(posted)


# What members and the other bots rely on


async def test_discord_is_asked_for_the_bots_commands_once(server):
    keys = [await server.open(), await server.open(BEN), await server.open()]
    assert server.fetches == 1
    server.firebase("/Tickets/abc").delete()
    await server.form(keys[0], "Add Button Panel", "Support")
    assert server.fetches == 1
    assert server.texts(keys[0])[0].endswith("set them up with </ticket settings:77>.*")


async def test_a_bot_whose_command_is_not_found_names_it_in_plain_text(
    server, monkeypatch
):
    server.client.tree.fetch_commands = AsyncMock(side_effect=RuntimeError("down"))
    server.firebase("/Tickets/abc").delete()
    monkeypatch.setattr(panels, "LIFETIME", 0)
    key = await server.open()
    await server.settle()
    assert server.texts(key)[0].endswith("set them up with `/ticket settings`.*")
    assert "expired" not in " ".join(server.texts(key))
    await server.open()
    assert server.client.tree.fetch_commands.await_count == 1


def test_the_ticket_commands_are_the_old_ones_with_one_builder():
    names = sorted(one.name for one in module.Ticket.__cog_app_commands__)
    assert names == [
        "add",
        "close",
        "create",
        "delete",
        "notify",
        "panels",
        "settings",
        "snippet",
    ]
    made = module.Ticket.ticket_panels
    assert made.description == (
        "Create, edit and post the panels members open tickets from"
    )
    assert made.parameters == []
    needs = [check.__closure__[0].cell_contents for check in made.checks]
    assert needs == [{"manage_channels": True}, {"manage_channels": True}]


async def test_the_ids_of_buttons_already_posted_are_unchanged():
    ids = {
        view.__name__: [item.custom_id for item in view().children]
        for view in (
            module.CloseTicketButton,
            module.TicketAdminButtons,
            module.ConfirmCloseTicketButtons,
            module.CreateTicketButtonView,
            module.SelectView,
        )
    }
    assert ids == {
        "CloseTicketButton": ["close"],
        "TicketAdminButtons": ["reopen", "delete"],
        "ConfirmCloseTicketButtons": ["yes", "no"],
        "CreateTicketButtonView": ["create"],
        "SelectView": ["ticketcreation"],
    }
    assert module.ExtraTicketButton.__discord_ui_compiled_template__.pattern == (
        "create:(?P<index>[0-9]+)"
    )
    assert module.ConfirmTicketButton.__discord_ui_compiled_template__.pattern == (
        "confirm:(?P<panel>[0-9]+)"
    )
    made = module.CreateTicketButtonView("Open", "🎫", discord.ButtonStyle.green)
    assert made.children[0].label == "Open"
    assert module.SelectView("Pick", [discord.SelectOption(label="A")], timeout=None)


async def test_firebase_is_read_and_written_off_the_event_loop(firebase, monkeypatch):
    made = wires.Wire(monkeypatch)
    loop_thread, seen = threading.get_ident(), set()
    real = firebase().get.__func__

    def watched(self):
        seen.add(threading.get_ident())
        return real(self)

    monkeypatch.setattr(type(firebase()), "get", watched)
    cog, command = module.Ticket(made.client), made.command()
    await module.Ticket.ticket_panels.callback(cog, command)
    assert seen and loop_thread not in seen
    for task in asyncio.all_tasks():
        if task.get_coro().__name__ == "expire_later":
            task.cancel()


def test_the_other_bots_can_load_every_file_by_their_own_path(tmp_path):
    """BrawlKit and Custom-Bots load `Fischl.shared.Tickets.<file>`, with no top-level `shared`, `commands` or `utils`."""
    os.symlink(ROOT, tmp_path / "Fischl")
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "secret.py").write_text("GROQ_API_KEY = 'test'\n")
    script = textwrap.dedent(
        """
        import asyncio, importlib, os, sys
        sys.path[:] = [p for p in sys.path if p and os.path.realpath(p) != os.path.realpath(sys.argv[1])]
        sys.path.insert(0, os.getcwd())
        from unittest.mock import AsyncMock, MagicMock
        names = sorted(n[:-3] for n in os.listdir("Fischl/shared/Tickets") if n.endswith(".py"))
        for name in names:
            loaded = importlib.import_module(f"Fischl.shared.Tickets.{name}")
            bot = MagicMock()
            bot.add_cog = AsyncMock()
            asyncio.run(loaded.setup(bot))
        tickets = sys.modules["Fischl.shared.Tickets.tickets"]
        for view in ("CloseTicketButton", "TicketAdminButtons", "ConfirmCloseTicketButtons", "CreateTicketButtonView", "SelectView"):
            async def make():
                return getattr(tickets, view)().is_persistent()
            assert asyncio.run(make())
        assert not {"shared", "commands", "utils", "asyncpg"} & set(sys.modules)
        print(",".join(names))
        """
    )
    done = subprocess.run(
        [sys.executable, "-c", script, ROOT],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHONPATH": ""},
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "builder,tickets"


@pytest.mark.parametrize("package", ["shared.Tickets", "Fischl.shared.Tickets"])
@pytest.mark.parametrize("order", [("builder", "tickets"), ("tickets", "builder")])
def test_the_tickets_file_exists_once_whichever_file_loads_first(
    tmp_path, package, order
):
    """A bot loads the files of the folder as extensions in the order the disk gives them; the builder must use the copy the bot loaded."""
    os.symlink(ROOT, tmp_path / "Fischl")
    os.symlink(os.path.join(ROOT, "shared"), tmp_path / "shared")
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "secret.py").write_text("GROQ_API_KEY = 'test'\n")
    script = textwrap.dedent(
        """
        import asyncio, gc, os, sys, types
        sys.path[:] = [p for p in sys.path if p and os.path.realpath(p) != os.path.realpath(sys.argv[1])]
        sys.path.insert(0, os.getcwd())
        import discord
        from discord.ext import commands
        package, order = sys.argv[2], sys.argv[3].split(",")
        name = f"{package}.tickets"

        async def load():
            bot = commands.Bot(command_prefix="-", intents=discord.Intents.none())
            for file in order:
                await bot.load_extension(f"{package}.{file}")
                if file == "builder" and order[0] == "builder":
                    assert name not in sys.modules
            return bot

        bot = asyncio.run(load())
        gc.collect()
        copies = [one for one in gc.get_objects() if isinstance(one, types.ModuleType) and one.__name__.endswith("Tickets.tickets")]
        loaded, builder = sys.modules[name], sys.modules[f"{package}.builder"]
        assert copies == [loaded], copies
        assert builder.tickets() is loaded
        assert type(bot.cogs["ticket"]) is loaded.Ticket
        assert [one.name for one in bot.tree.get_commands()] == ["ticket"]
        """
    )
    done = subprocess.run(
        [sys.executable, "-c", script, ROOT, package, ",".join(order)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHONPATH": ""},
    )
    assert done.returncode == 0, done.stderr
