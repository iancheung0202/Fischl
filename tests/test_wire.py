"""The blocks driven through discord.py itself: real presses go in, and the requests Discord would get come out."""

import asyncio
import gc
import weakref

import discord
import pytest

from shared.Utility import copies, designer, panels
from shared.Utility.replies import NO, NOT_YOURS, YES
from tests.wire import AMY, BEN, EPHEMERAL, HIGH_ROLE, LOW_ROLE, V2, Wire, flat, role

ACKNOWLEDGE, REDRAW = ("POST", "callback", 6), ("PATCH", "@original", None)
FOLLOW_UP = ("POST", "{webhook_token}", None)
SAVED = {}


class Demo(panels.Panel):
    """A panel over a dictionary with a role, a typed wait and a designed message."""

    title = "Demos"
    intro = "A demo."

    async def load(self):
        self.on = bool(SAVED)

    def settings(self):
        if not SAVED:
            return []
        wait = [panels.box("Wait", SAVED["wait"])]
        return [
            panels.Setting(
                "Role", "Role", self.role_select(self.set_role, SAVED.get("role"))
            ),
            panels.Setting("Channel", "Channel", self.channel_select(self.set_channel)),
            panels.Setting(
                "Wait", SAVED["wait"], self.form("Change Wait", "Wait", wait, self.wait)
            ),
            panels.Setting(
                "Message", "Message", self.button("Edit Message", self.edit)
            ),
        ]

    def off_warning(self):
        return "Turn off demos? This deletes the demo."

    async def turn_on(self, interaction):
        SAVED.update(wait="5m", message=designer.blank())

    async def turn_off(self, interaction):
        SAVED.clear()

    async def set_role(self, interaction, picked):
        SAVED["role"] = picked and picked.id

    async def set_channel(self, interaction, picked):
        SAVED["channel"] = picked and picked.id

    async def wait(self, interaction, typed):
        SAVED["wait"] = typed

    async def edit(self, interaction):
        await designer.open(
            interaction,
            SAVED["message"],
            save=self.save,
            done=self.refresh,
            parts=designer.TAG_THANKS.parts,
        )

    async def save(self, interaction, message):
        SAVED["message"] = message


@pytest.fixture
async def wire(monkeypatch):
    """Discord's side of the wire, and a Demo panel Amy opened; ends the panels afterwards."""
    SAVED.clear()
    made = Wire(monkeypatch)
    command = made.command()
    made.opened = [await Demo.open(command)]
    made.panel = made.originals[command.token]
    yield made
    for panel in made.opened:
        panel.retire()
    for task in asyncio.all_tasks():
        if task.get_coro().__name__ == "expire_later":
            task.cancel()


async def step(wire, *press, **more):
    """Presses a control and gives the requests that followed."""
    mark = len(wire.requests)
    await wire.press(*press, **more)
    return wire.sent(mark)


async def test_the_panel_is_sent_as_private_components_v2(wire):
    assert wire.sent() == [("POST", "callback", 5), FOLLOW_UP]
    assert wire.requests[0][2]["data"]["flags"] == EPHEMERAL
    sent = wire.messages[wire.panel]
    assert sent["flags"] == V2 | EPHEMERAL and sent["content"] == ""
    frame = sent["components"][0]
    assert (frame["type"], len(sent["components"])) == (17, 1)
    assert frame["components"][0]["accessory"]["label"] == "Turn On"


async def test_every_press_is_acknowledged_then_the_panel_is_redrawn(wire):
    assert await step(wire, wire.panel, "Turn On") == [ACKNOWLEDGE, REDRAW]
    assert wire.find(wire.panel, "Turn Off")["style"] == 4
    assert wire.messages[wire.panel]["flags"] == V2 | EPHEMERAL


async def test_a_picked_role_is_saved_refused_or_cleared(wire):
    await wire.press(wire.panel, "Turn On")
    low = {"roles": {str(LOW_ROLE): role(LOW_ROLE, 1)}}
    sent = await step(wire, wire.panel, "Select a role", [LOW_ROLE], resolved=low)
    assert sent == [ACKNOWLEDGE, REDRAW] and SAVED["role"] == LOW_ROLE
    shown = wire.find(wire.panel, "Select a role")
    assert shown["default_values"] == [{"id": LOW_ROLE, "type": "role"}]
    high = {"roles": {str(HIGH_ROLE): role(HIGH_ROLE, 3)}}
    sent = await step(wire, wire.panel, "Select a role", [HIGH_ROLE], resolved=high)
    assert sent == [ACKNOWLEDGE, FOLLOW_UP, REDRAW] and SAVED["role"] == LOW_ROLE
    refusal = wire.requests[-2][2]
    assert refusal["flags"] == EPHEMERAL and refusal["content"] == (
        f"{NO} I can't give or remove <@&{HIGH_ROLE}> because it is not below my"
        " highest role. Move my role above it in the server's role list."
    )
    assert await step(wire, wire.panel, "Select a role", []) == [ACKNOWLEDGE, REDRAW]
    assert SAVED["role"] is None
    assert "default_values" not in wire.find(wire.panel, "Select a role")


async def test_a_picked_channel_is_checked_for_what_the_bot_may_do_there(wire):
    await wire.press(wire.panel, "Turn On")
    closed = {
        "channels": {
            "31": {"id": "31", "type": 0, "name": "closed", "permissions": "0"}
        }
    }
    sent = await step(wire, wire.panel, "Select a channel", [31], resolved=closed)
    assert sent == [ACKNOWLEDGE, FOLLOW_UP, REDRAW] and "channel" not in SAVED
    assert wire.requests[-2][2]["content"] == (
        f"{NO} I can't use <#31>. I need the **Send Messages** permission there."
    )
    fine = {
        "channels": {
            "30": {"id": "30", "type": 0, "name": "general", "permissions": "0"}
        }
    }
    sent = await step(wire, wire.panel, "Select a channel", [30], resolved=fine)
    assert sent == [ACKNOWLEDGE, REDRAW] and SAVED["channel"] == 30
    assert wire.find(wire.panel, "Select a channel")["channel_types"] == [0]


async def test_a_form_opens_at_once_and_its_answer_redraws_the_panel(wire):
    await wire.press(wire.panel, "Turn On")
    assert await step(wire, wire.panel, "Change Wait") == [("POST", "callback", 9)]
    box = wire.modal()["components"][0]["components"][0]
    assert (wire.modal()["title"], box["label"], box["value"]) == ("Wait", "Wait", "5m")
    mark = len(wire.requests)
    await wire.submit(wire.panel, "10m")
    assert wire.sent(mark) == [ACKNOWLEDGE, REDRAW] and SAVED["wait"] == "10m"


async def test_the_designer_opens_beside_the_panel_and_returns_to_it(wire):
    await wire.press(wire.panel, "Turn On")
    sent = await step(wire, wire.panel, "Edit Message")
    assert sent == [ACKNOWLEDGE, FOLLOW_UP, REDRAW]
    draft = max(wire.messages)
    shown = wire.messages[draft]
    assert draft != wire.panel and shown["flags"] == EPHEMERAL
    assert [embed["title"] for embed in shown["embeds"]] == ["Message"]
    rows = [[c.get("label") for c in row["components"]] for row in shown["components"]]
    assert rows == [["Edit Text", "Edit Images"], [None], ["Save", "Cancel"]]

    assert await step(wire, draft, "Edit Text") == [("POST", "callback", 9)]
    boxes = [row["components"][0]["label"] for row in wire.modal()["components"]]
    assert boxes == ["Message Text", "Embed Title", "Embed Description"]
    mark = len(wire.requests)
    await wire.submit(draft, "Thanks {mention}", "Hello", "")
    assert wire.sent(mark) == [("POST", "callback", 7)]
    assert wire.messages[draft]["content"] == "Thanks {mention}"
    assert [e["title"] for e in wire.messages[draft]["embeds"]] == ["Hello", "Message"]

    sent = await step(wire, draft, "Select a color", [0xED4245])
    assert sent == [("POST", "callback", 7)]
    assert wire.messages[draft]["embeds"][0]["color"] == 0xED4245

    assert await step(wire, draft, "Select a color", ["other"]) == [
        ("POST", "callback", 9)
    ]
    mark = len(wire.requests)
    await wire.submit(draft, "teal")
    assert wire.sent(mark) == [("POST", "callback", 7)]
    assert wire.messages[draft]["embeds"][0]["color"] == 0x1ABC9C

    sent = await step(wire, draft, "Save")
    assert sent == [ACKNOWLEDGE, ("DELETE", "@original", None), REDRAW]
    assert draft not in wire.messages and wire.panel in wire.messages
    saved = SAVED["message"]
    assert saved["message_content"] == "Thanks {mention}"
    assert saved["embed_data"]["title"] == "Hello"
    assert designer.TAG_THANKS.dump(saved)["color"] == "#1abc9c"


async def test_turn_off_asks_and_answers_on_the_question(wire):
    await wire.press(wire.panel, "Turn On")
    assert await step(wire, wire.panel, "Turn Off") == [ACKNOWLEDGE, FOLLOW_UP]
    question = max(wire.messages)
    assert wire.messages[question]["content"] == (
        "⚠️ Turn off demos? This deletes the demo."
    )
    assert SAVED
    sent = await step(wire, question, "Turn Off")
    assert sent == [ACKNOWLEDGE, REDRAW, REDRAW] and SAVED == {}
    assert wire.messages[question]["content"] == f"{YES} Demos turned off."
    assert wire.messages[question]["components"] == []
    assert wire.find(wire.panel, "Turn On")


async def test_another_member_is_told_the_panel_is_not_theirs(wire):
    assert await step(wire, wire.panel, "Turn On", who=BEN) == [("POST", "callback", 4)]
    answer = wire.requests[-1][2]["data"]
    assert (answer["content"], answer["flags"]) == (NOT_YOURS, EPHEMERAL)
    assert SAVED == {}


async def test_an_expired_panel_is_redrawn_disabled(wire, monkeypatch):
    await wire.press(wire.panel, "Turn On")
    monkeypatch.setattr(panels, "LIFETIME", 0)
    mark = len(wire.requests)
    await wire.press(wire.panel, "Select a role", [])
    await wire.settle()
    assert wire.sent(mark) == [ACKNOWLEDGE, REDRAW, REDRAW]
    frame = wire.messages[wire.panel]["components"][0]["components"]
    assert "expired" not in str(frame)
    assert wire.find(wire.panel, "Turn Off")["disabled"] is True
    assert wire.find(wire.panel, "Select a role")["disabled"] is True
    assert await step(wire, wire.panel, "Turn Off") == []


async def test_a_copy_button_on_a_public_message_gives_each_presser_their_own(wire):
    async def make(interaction):
        view = discord.ui.View()
        view.add_item(discord.ui.Button(label="Next"))
        return {"content": f"For <@{interaction.user.id}>", "view": view}

    copies.offer(wire.client, "help", make)
    await copies.setup(wire.client)
    public = discord.ui.View(timeout=None)
    public.add_item(copies.button("help"))
    sent = wire.store(None, {"components": public.to_components()})
    posted = int(sent["id"])
    assert await step(wire, posted, "Get My Own", who=BEN) == [
        ("POST", "callback", 5),
        FOLLOW_UP,
    ]
    assert wire.requests[-2][2]["data"]["flags"] == EPHEMERAL
    copy = wire.messages[max(wire.messages)]
    assert (copy["content"], copy["flags"]) == (f"For <@{BEN}>", EPHEMERAL)
    assert copy["components"][0]["components"][0]["label"] == "Next"
    assert wire.messages[posted]["components"] == sent["components"]


# The tests below came out of the two reviews of these blocks; each failed before its fix.
STATE = {"count": 4, "value": "x", "flips": 0}


class Many(panels.Panel):
    """A panel with as many settings as a test asks for, each with a button that counts its presses."""

    title, intro = "Many", "Many settings."

    async def load(self):
        self.on = True

    def settings(self):
        return [
            panels.Setting(f"S{n}", STATE["value"], self.button("Flip", self.flip))
            for n in range(STATE["count"])
        ]

    def off_warning(self):
        return "Turn off many? This deletes nothing."

    async def flip(self, interaction):
        STATE["flips"] += 1
        await asyncio.sleep(0)


async def many(wire, count=4, value="x"):
    """Opens a Many panel for Amy; gives it and its message."""
    STATE.update(count=count, value=value, flips=0)
    command = wire.command()
    panel = await Many.open(command)
    wire.opened.append(panel)
    return panel, wire.originals[command.token]


def size(wire, key):
    """Gives a message's number of components and of text characters, as Discord counts them."""
    parts = flat(wire.messages[key]["components"])
    return len(parts), sum(len(one["content"]) for one in parts if one["type"] == 10)


async def test_a_copy_button_survives_the_view_it_sits_in(wire):
    """Review A, must-fix 1: a public view that timed out took every copy button in the bot with it."""

    async def make(interaction):
        return {"content": "yours"}

    copies.offer(wire.client, "help", make)
    await copies.setup(wire.client)
    public = discord.ui.View(timeout=0.05)
    public.add_item(discord.ui.Button(label="Next", custom_id="next"))
    public.add_item(copies.button("help"))
    sent = wire.store(None, {"components": public.to_components()})
    wire.state.store_view(public, int(sent["id"]))
    other = discord.ui.View(timeout=None)
    other.add_item(copies.button("help"))
    elsewhere = wire.store(None, {"components": other.to_components()})
    await asyncio.sleep(0.2)
    assert public.is_finished()
    for message in (sent, elsewhere):
        answered = await step(wire, int(message["id"]), "Get My Own", who=BEN)
        assert answered == [("POST", "callback", 5), FOLLOW_UP]
        assert wire.messages[max(wire.messages)]["content"] == "yours"
    stopped = discord.ui.View()
    stopped.add_item(copies.button("help"))
    wire.state.store_view(stopped, int(elsewhere["id"]))
    stopped.stop()
    answered = await step(wire, int(elsewhere["id"]), "Get My Own")
    assert answered == [("POST", "callback", 5), FOLLOW_UP]


async def test_a_copy_button_in_a_view_for_one_member_answers_everyone_once(wire):
    async def make(interaction):
        return {"content": "yours"}

    class Mine(discord.ui.View):
        """A public pager only Amy may press."""

        async def interaction_check(self, interaction):
            if interaction.user.id != AMY:
                await interaction.response.send_message("Not yours", ephemeral=True)
            return interaction.user.id == AMY

    copies.offer(wire.client, "help", make)
    await copies.setup(wire.client)
    public = Mine()
    public.add_item(discord.ui.Button(label="Next", custom_id="next"))
    public.add_item(copies.button("help"))
    sent = wire.store(None, {"components": public.to_components()})
    wire.state.store_view(public, int(sent["id"]))
    answered = await step(wire, int(sent["id"]), "Get My Own", who=BEN)
    assert answered == [("POST", "callback", 5), FOLLOW_UP]
    assert await step(wire, int(sent["id"]), "Next", who=BEN) == [
        ("POST", "callback", 4)
    ]
    public.stop()


async def test_unloading_the_file_stops_the_answers(wire):
    await wire.client.load_extension("shared.Utility.copies")
    assert len(wire.client.extra_events["on_interaction"]) == 1
    await wire.client.reload_extension("shared.Utility.copies")
    assert len(wire.client.extra_events["on_interaction"]) == 1
    await wire.client.unload_extension("shared.Utility.copies")
    assert not wire.client.extra_events.get("on_interaction")


async def test_expiring_a_copy_keeps_the_text_the_copy_shows_by_then(wire, monkeypatch):
    """Review A, should-fix 6."""
    monkeypatch.setattr(copies, "LIFETIME", 0)
    view = discord.ui.View()
    view.add_item(discord.ui.Button(label="Next"))
    it = wire.command()
    await copies.send(it, content="page 1", view=view)
    key = wire.originals[it.token]
    wire.messages[key]["content"] = "page 2"
    await wire.settle()
    assert wire.messages[key]["content"] == "page 2"
    assert wire.find(key, "Next")["disabled"] is True
    assert wire.requests[-1][0] == "PATCH"


async def test_a_closed_panel_is_released(wire):
    """Review A, should-fix 1: discord.py kept every control a panel ever drew, and so the panel."""
    panel, key = await many(wire)
    await wire.press(key, "Flip")
    await wire.press(key, "Flip")
    assert len(wire.state._view_store._views[key]) == 15
    panel.retire()
    wire.opened.clear()
    released = weakref.ref(panel)
    del panel
    await wire.settle()
    gc.collect()
    assert key not in wire.state._view_store._views
    assert released() is None


async def test_an_expired_panel_is_released_too(wire, monkeypatch):
    monkeypatch.setattr(panels, "LIFETIME", 0)
    panel, key = await many(wire)
    await wire.settle()
    assert panel.expired and key not in wire.state._view_store._views
    assert key not in wire.state._view_store._synced_message_views


@pytest.mark.parametrize("count", [0, 1, 10, 11, 12, 16, 17, 40])
async def test_a_panel_fits_discord_open_and_expired_whatever_its_settings(
    wire, monkeypatch, count
):
    """Review A, should-fix 2 and 3: 11 settings opened and then broke at expiry; long values broke at open."""
    monkeypatch.setattr(panels, "LIFETIME", 0.05)
    panel, key = await many(wire, count, "d" * 2000)
    assert size(wire, key)[0] <= 40 and size(wire, key)[1] <= 4000
    while (
        wire.find(key, panels.NEXT_EMOJI if count > 10 else "Turn Off")["disabled"]
        is False
    ):
        if count <= 10:
            break
        await wire.press(key, panels.NEXT_EMOJI)
        assert size(wire, key)[0] <= 38
    await asyncio.sleep(0.1)
    await wire.settle()
    parts, text = size(wire, key)
    assert panel.expired and parts <= 40 and text <= 4000
    assert wire.find(key, "Turn Off")["disabled"] is True


async def test_more_than_ten_settings_are_shown_in_pages(wire):
    panel, key = await many(wire, 19)
    shown = [
        one["content"]
        for one in flat(wire.messages[key]["components"])
        if one["type"] == 10
    ]
    assert shown[2:] == [f"**S{n}:** x" for n in range(8)]
    assert wire.find(key, panels.PREVIOUS_EMOJI)["disabled"] is True
    assert wire.find(key, "1 / 3")["disabled"] is False
    assert await step(wire, key, panels.NEXT_EMOJI) == [ACKNOWLEDGE, REDRAW]
    await wire.press(key, panels.NEXT_EMOJI)
    shown = [
        one["content"]
        for one in flat(wire.messages[key]["components"])
        if one["type"] == 10
    ]
    assert shown[2:] == ["**S16:** x", "**S17:** x", "**S18:** x"]
    assert wire.find(key, panels.NEXT_EMOJI)["disabled"] is True and wire.find(
        key, "3 / 3"
    )
    STATE["count"] = 9
    await wire.press(key, "Flip")
    assert STATE["flips"] == 1 and len(wire.find(key, "Flip")) and panel.pages == 1
    with pytest.raises(AssertionError):
        wire.find(key, panels.PREVIOUS_EMOJI)


async def test_a_second_press_before_the_first_is_done_saves_once(wire):
    """Review A: two fast presses ran the handler twice; the second is now acknowledged and dropped."""
    panel, key = await many(wire)
    one = wire.find(key, "Flip")
    data = {"custom_id": one["custom_id"], "component_type": 2}
    mark = len(wire.requests)
    wire.interaction(3, data, AMY, key)
    wire.interaction(3, data, AMY, key)
    await wire.settle()
    assert STATE["flips"] == 1
    told = ("POST", "callback", 4)
    assert sorted(wire.sent(mark)) == sorted([ACKNOWLEDGE, told, REDRAW])
    dropped = [p for _, _, p in wire.requests[mark:] if (p or {}).get("type") == 4]
    assert dropped[0]["data"]["content"] == panels.STILL_WORKING
    assert dropped[0]["data"]["flags"] == EPHEMERAL
    await wire.press(key, "Flip")
    assert STATE["flips"] == 2


async def test_a_press_on_an_older_rendering_of_the_panel_is_answered(wire):
    panel, key = await many(wire)
    old = wire.find(key, "Flip")
    await wire.press(key, "Flip")
    await wire.press(key, "Flip")
    mark = len(wire.requests)
    wire.interaction(3, {"custom_id": old["custom_id"], "component_type": 2}, AMY, key)
    await wire.settle()
    assert wire.sent(mark) == [ACKNOWLEDGE, REDRAW] and STATE["flips"] == 3


async def test_a_setting_can_open_a_second_panel(wire):
    class Home(Many):
        """A panel whose one setting opens the Many panel beside it."""

        title = "Home"

        def settings(self):
            return [
                panels.Setting("More", "4 settings", self.button("Open", Many.open))
            ]

    class Listed(Many):
        """A second panel that only lists entries."""

        title, status = "Listed", False

    STATE.update(count=4, value="x", flips=0)
    command = wire.command()
    listed = await Listed.open(command)
    wire.opened.append(listed)
    key = wire.originals[command.token]
    labels = [one.get("label") for one in flat(wire.messages[key]["components"])]
    assert "Turn Off" not in labels and labels.count("Flip") == 4
    command = wire.command()
    wire.opened.append(await Home.open(command))
    home = wire.originals[command.token]
    assert await step(wire, home, "Open") == [ACKNOWLEDGE, FOLLOW_UP, REDRAW]
    second = max(wire.messages)
    wire.opened.append(wire.state._view_store._synced_message_views[second])
    assert second != home and wire.messages[second]["flags"] == V2 | EPHEMERAL
    assert await step(wire, second, "Flip") == [ACKNOWLEDGE, REDRAW]
    assert wire.find(home, "Open") and STATE["flips"] == 1


async def opened_designer(wire, message, first=False, **more):
    """Opens the designer for Amy, as a first answer or after a defer; gives its message and what Save handed over."""
    saved = []

    async def save(interaction, kept):
        saved.append(kept)

    it = wire.command()
    if not first:
        await it.response.defer(ephemeral=True)
    await designer.open(it, message, save=save, **more)
    return wire.originals[it.token], saved


def titled(title="Hi") -> dict:
    """A message with a title."""
    message = designer.blank()
    message["embed_data"]["title"] = title
    return message


async def test_the_designer_opened_as_a_first_answer_can_be_pressed(wire):
    """Review A, should-fix 9: this branch of `designer.open` had no test through discord.py."""
    key, saved = await opened_designer(wire, titled(), first=True)
    assert wire.sent()[-1] == ("POST", "callback", 4)
    assert wire.messages[key]["flags"] == EPHEMERAL
    assert await step(wire, key, "Edit Text") == [("POST", "callback", 9)]
    mark = len(wire.requests)
    await wire.submit(key, "", "Hello", "", "", "")
    assert wire.sent(mark) == [("POST", "callback", 7)]
    assert await step(wire, key, "Save") == [ACKNOWLEDGE, REDRAW]
    assert saved[0]["embed_data"]["title"] == "Hello"
    assert wire.messages[key]["content"] == f"{YES} Message saved."
    assert wire.messages[key]["embeds"] == [] and wire.messages[key]["components"] == []


async def test_the_preview_stays_one_discord_takes_when_a_placeholder_lengthens_a_part(
    wire,
):
    """Review A, should-fix 4a: the wire now refuses what Discord refuses, so opening proves the preview is valid."""
    message = titled(("Welcome to {server}! " * 12)[:256])
    key, saved = await opened_designer(
        wire, message, fill=lambda text: text.replace("{server}", "S" * 100)
    )
    assert len(wire.messages[key]["embeds"][0]["title"]) == 256
    assert await step(wire, key, "Save") == [("POST", "callback", 4)]
    assert "**Embed Title** would be" in wire.requests[-1][2]["data"]["content"]
    assert not saved


async def test_the_designer_does_not_save_a_link_button_discord_refuses(wire):
    """Review A, should-fix 4b."""
    message = titled()
    message["button_links"] = [{"label": "Site", "url": "not a link", "emoji": ""}]
    key, saved = await opened_designer(wire, message)
    assert await step(wire, key, "Save") == [("POST", "callback", 4)]
    assert not saved


async def test_edit_text_keeps_a_description_longer_than_its_box(wire):
    """Review A, should-fix 5."""
    message = titled()
    message["embed_data"]["description"] = "d" * 4096
    key, saved = await opened_designer(wire, message)
    await wire.press(key, "Edit Text")
    boxes = [row["components"][0] for row in wire.modal()["components"]]
    typed = [box.get("value") or "" for box in boxes]
    assert len(typed[2]) == 4000
    typed[1] = "New title"
    await wire.submit(key, *typed)
    await wire.press(key, "Save")
    data = saved[0]["embed_data"]
    assert (data["title"], len(data["description"])) == ("New title", 4096)


async def test_the_designer_expires_while_the_answer_it_edits_with_still_works(
    wire, monkeypatch
):
    """Review A, should-fix 7: a press that redrew nothing put the expiry off past the life of the last usable answer."""
    monkeypatch.setattr(designer, "LIFETIME", 0.2)
    key, _ = await opened_designer(wire, titled(), first=True)
    opening = wire.token(key)
    await asyncio.sleep(0.12)
    assert await step(wire, key, "Edit Text") == [("POST", "callback", 9)]
    await asyncio.sleep(0.12)
    await wire.settle()
    assert not wire.messages[key]["content"]
    kept = flat(wire.messages[key]["components"])
    buttons = [one for one in kept if one["type"] == 2]
    assert len(buttons) > 3 and all(one["disabled"] for one in buttons)
    assert opening in wire.urls[-1].split("/")
    mark = len(wire.requests)
    await wire.submit(key, "", "Typed late", "", "", "")
    assert wire.sent(mark) == [("POST", "callback", 7)]
    assert wire.messages[key]["embeds"][0]["title"] == "Typed late"
    assert wire.find(key, "Save")


async def test_a_dead_answer_at_expiry_is_survived(wire, monkeypatch):
    monkeypatch.setattr(designer, "LIFETIME", 0.05)
    key, _ = await opened_designer(wire, titled(), first=True)
    wire.dead.add(wire.token(key))
    await asyncio.sleep(0.1)
    await wire.settle()
    assert wire.find(key, "Save") and wire.requests[-1][0] == "PATCH"


def stored_controls(wire) -> int:
    """Gives how many controls discord.py is still listening for."""
    return sum(len(items) for items in wire.state._view_store._views.values())


@pytest.mark.parametrize("ending", ["Cancel", "Save", "expiry"])
async def test_every_screen_of_a_designer_is_released_when_it_ends(
    wire, monkeypatch, ending
):
    """Review A round 2, item 1: only the last screen was stopped, so each Edit Fields and Back left its controls stored for good."""
    wire.opened.pop().retire()
    if ending == "expiry":
        monkeypatch.setattr(designer, "LIFETIME", 0.3)
    key, saved = await opened_designer(wire, titled(), first=True)
    for _ in range(15):
        await wire.press(key, "Edit Fields")
        await wire.press(key, "Back")
    assert stored_controls(wire) > 100
    if ending == "expiry":
        await asyncio.sleep(0.4)
    else:
        await wire.press(key, ending)
    await wire.settle()
    assert stored_controls(wire) == 0
    assert not wire.state._view_store._synced_message_views
    assert bool(saved) == (ending == "Save")


async def test_a_form_sent_while_a_handler_runs_does_not_start_it_twice(wire):
    """Review B round 2, item 1, through discord.py."""
    gate = asyncio.Event()

    class Slow(Many):
        """A Many panel with a form, whose buttons wait for the test."""

        def settings(self):
            box = [panels.box("Wait", "x")]
            form = self.form("Form", "Form", box, self.typed)
            return [*super().settings(), panels.Setting("F", "f", form)]

        async def flip(self, interaction):
            STATE["flips"] += 1
            await gate.wait()

        async def typed(self, interaction, text):
            STATE["typed"] = text

    STATE.update(count=1, value="x", flips=0, typed=None)
    command = wire.command()
    panel = await Slow.open(command)
    wire.opened.append(panel)
    key = wire.originals[command.token]
    await wire.press(key, "Form")
    await wire.press(key, "Flip")
    mark = len(wire.requests)
    await wire.submit(key, "typed")
    assert wire.sent(mark) == [("POST", "callback", 4)]
    assert STATE["typed"] is None and panel.busy
    await wire.press(key, "Flip")
    assert STATE["flips"] == 1
    gate.set()
    await wire.settle()
    assert not panel.busy
    await wire.press(key, "Form")
    await wire.submit(key, "typed")
    assert STATE["typed"] == "typed"


async def test_a_panel_with_more_stored_roles_than_its_select_takes_still_opens(wire):
    """Review B round 2, item 3, through the wire, which refuses more defaults than picks."""

    class Roles(Many):
        """A panel whose select takes two of the four roles stored."""

        def settings(self):
            stored = [LOW_ROLE, HIGH_ROLE, 50, 5]
            select = self.role_select(self.flip, stored, max_values=2)
            return [panels.Setting("Roles", "x", select)]

    command = wire.command()
    wire.opened.append(await Roles.open(command))
    shown = wire.find(wire.originals[command.token], "Select a role")
    assert [one["id"] for one in shown["default_values"]] == [LOW_ROLE, HIGH_ROLE]


async def test_the_wire_refuses_what_discord_refuses(wire):
    """Review A, should-fix 9: the stand-in took any payload."""
    it = wire.command()
    too_long = discord.Embed(title="t" * 257)
    with pytest.raises(AssertionError, match="an embed part is long"):
        await it.response.send_message(embed=too_long)
    it = wire.command()
    await it.response.defer()
    view = discord.ui.LayoutView()
    view.add_item(discord.ui.TextDisplay("x" * 4001))
    with pytest.raises(AssertionError, match="over 4000"):
        await it.followup.send(view=view)
    link = discord.ui.View()
    link.add_item(discord.ui.Button(label="Site", url="not a link"))
    with pytest.raises(AssertionError, match="a link button has no link"):
        await it.followup.send("x", view=link)
    with pytest.raises(AssertionError, match="content is over 2000"):
        await it.followup.send("x" * 2001)
    wire.dead.add(it.token)
    with pytest.raises(discord.NotFound):
        await it.followup.send("x")


async def test_a_stopped_kept_view_leaves_nothing_in_the_table_of_views():
    from discord.ui import ActionRow, Button
    from discord.ui.view import ViewStore

    class Redrawn(panels.Kept, discord.ui.LayoutView):
        def draw(self):
            self.clear_items()
            self.add_item(ActionRow(Button(label="one"), Button(label="two")))

    store, views = ViewStore(None), []
    for message in range(20):
        view = Redrawn(timeout=None)
        for _ in range(5):
            view.draw()
            store.add_view(view, message)
        assert len(store._views[message]) == 10  # every drawing is still answered
        view.stop()
        views.append(weakref.ref(view))
        del view
    gc.collect()
    assert store._views == {} and store._synced_message_views == {}
    assert not any(view() for view in views)
