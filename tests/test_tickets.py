"""Tickets under shared/Tickets: panels, opening, closing, transcripts, /ticket and its settings."""

import asyncio
import datetime
import hashlib
import importlib.util
import threading
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from shared.Tickets import tickets as module
from shared.Tickets.tickets import (
    CloseTicketButton,
    ClosingMessageModal,
    ConfirmCloseTicketButtons,
    CreateTicketButtonView,
    ExtraTicketButton,
    SelectView,
    Ticket,
    TicketAdminButtons,
    TicketPanel,
    cooldown_parts,
    cooldown_seconds,
    create_ticket,
    get_transcript,
    panel_view,
    perform_ticket_close,
    shortened,
)
from shared.Utility import panels
from tests import pressing

# The closing hint of a bot whose own /ticket command Discord could not name.
CLOSE_HINT = module.CLOSE_HINT.format("`/ticket close`")
GUILD = 5
CATEGORY = 50
LOG = 60
AMY = 7
STAFF = 9
WHEN = datetime.datetime(2025, 1, 1, tzinfo=datetime.timezone.utc)


class Person(SimpleNamespace):
    """A user or member; one person is one dictionary key."""

    def __hash__(self):
        return hash(self.id)

    def __str__(self):
        return self.name

    def __eq__(self, other):
        return self.id == getattr(other, "id", None)

    def __ne__(self, other):
        return not self == other


class Channel(discord.Object):
    """A text channel that remembers what was sent to it."""

    created_at = WHEN

    def __init__(self, guild, channel_id, name="general", topic=None):
        super().__init__(channel_id, type=discord.TextChannel)
        self.guild, self.name, self.topic = guild, name, topic
        self.sent, self.messages, self.permissions = [], [], {}
        self.deleted = False
        self.mention = f"<#{channel_id}>"
        self.channels = []
        guild.channels[channel_id] = self

    async def send(self, content=None, **parts):
        message = MagicMock(id=1000 + len(self.sent), channel=self)
        message.jump_url = (
            f"https://discord.com/channels/{GUILD}/{self.id}/{message.id}"
        )
        message.delete, message.edit = AsyncMock(), AsyncMock()
        if "embed" in parts:
            parts["embed"] = parts["embed"].copy()
        self.sent.append(SimpleNamespace(content=content, message=message, **parts))
        return message

    async def edit(self, **changes):
        self.topic = str(changes.get("topic", self.topic))

    async def set_permissions(self, target, **permissions):
        self.permissions[target.id] = permissions

    async def delete(self):
        self.deleted = True

    async def fetch_message(self, message_id):
        return next(s.message for s in self.sent if s.message.id == message_id)

    def history(self, limit=None, oldest_first=False):
        async def walk():
            ordered = self.messages if oldest_first else self.messages[::-1]
            for message in ordered[:limit]:
                yield message

        return walk()


class Guild:
    """A server with a ticket category and a log channel."""

    def __init__(self, guild_id=GUILD):
        self.id, self.name, self.icon = guild_id, "Teyvat", None
        self.channels, self.next_id = {}, 100
        self.default_role = SimpleNamespace(id=guild_id, mention="@everyone")
        self.roles = [self.default_role]
        self.client = MagicMock()
        self.client.user = Person(id=1, name="fischl")
        self.client.get_channel = lambda channel_id: None
        self.people = {}
        self.category = Channel(self, CATEGORY, "Tickets")
        self.log = Channel(self, LOG, "ticket-logs")

    def get_channel(self, channel_id):
        return self.channels.get(channel_id)

    get_channel_or_thread = get_channel

    def get_role(self, role_id):
        return next((role for role in self.roles if role.id == role_id), None)

    async def create_text_channel(self, name, category=None):
        self.next_id += 1
        channel = Channel(self, self.next_id, name)
        if category:
            category.channels.append(channel)
        return channel

    async def create_category(self, name):
        self.next_id += 1
        return Channel(self, self.next_id, name)


def member(user_id=AMY, name="amy"):
    """A member who accepts DMs."""
    return Person(
        id=user_id,
        name=name,
        mention=f"<@{user_id}>",
        avatar=None,
        bot=False,
        color="#ffffff",
        roles=[SimpleNamespace(mention="@everyone"), SimpleNamespace(mention="<@&3>")],
        joined_at=WHEN,
        created_at=WHEN,
        send=AsyncMock(),
    )


def press(guild, user=None, channel=None, **changes):
    """An interaction by a member in the server."""
    it = MagicMock()
    for name in ("send_message", "edit_message", "send_modal", "defer"):
        setattr(it.response, name, AsyncMock())
    it.response.is_done = lambda: any(
        getattr(it.response, name).await_count
        for name in ("send_message", "edit_message", "send_modal", "defer")
    )
    it.edit_original_response = AsyncMock()
    it.followup.send = AsyncMock()
    it.message.delete = AsyncMock()
    it.guild, it.guild_id = guild, guild.id
    it.user = user or member()
    it.channel = channel or Channel(guild, 70)
    people = guild.people
    people.setdefault(AMY, member())
    people.setdefault(STAFF, member(STAFF, "staff"))
    people[it.user.id] = it.user

    async def fetch_user(user_id):
        if user_id not in people:
            raise discord.NotFound(MagicMock(status=404), "unknown")
        return people[user_id]

    it.client = guild.client
    it.client.fetch_user = fetch_user
    it.data = {}
    for name, value in changes.items():
        setattr(it, name, value)
    return it


def edited(it) -> str:
    """Gives the text an interaction's message was last edited to."""
    return it.response.edit_message.call_args.kwargs.get("content")


def said(it) -> str:
    """Gives the text of the last direct answer to an interaction."""
    call = it.response.send_message.call_args
    return call.args[0] if call.args else call.kwargs.get("content")


def followed(it) -> str:
    """Gives the text of the last follow-up to an interaction."""
    call = it.followup.send.call_args
    return call.args[0] if call.args else call.kwargs.get("content")


def labelled(view, label):
    """Gives the view's button with this label."""
    return next(i for i in view.children if getattr(i, "label", None) == label)


def typed(modal, *values):
    """Fills a modal's boxes as if the member typed the values."""
    for box, value in zip(modal.children, values):
        box._value = value
    return modal


def choice(label, **parts):
    """A panel button or option as it is saved."""
    base = {"label": label, "emoji": "", "opening_message": "", "closing_message": ""}
    return {**base, **parts}


@pytest.fixture
def guild(firebase, monkeypatch):
    """A server with tickets on and no AI to call."""
    firebase("/Tickets/abc").set(
        {
            "Server ID": GUILD,
            "Server Name": "Teyvat",
            "Category ID": CATEGORY,
            "Log Channel ID": LOG,
            "Cooldown": 0,
        }
    )
    firebase("/Tickets/other").set({"Server ID": 999, "Category ID": 1})
    monkeypatch.setattr(module, "ask_groq", lambda prompt: "A short summary.")
    return Guild()


# Opening


async def test_a_ticket_is_opened_logged_and_answered(guild, firebase):
    it = press(guild)
    await create_ticket(it, topic="Billing", closing_message="Bye!")
    channel = guild.category.channels[0]
    assert channel.name == "amy" and channel.topic == str(AMY)
    assert channel.permissions[AMY] == {
        "send_messages": True,
        "read_messages": True,
        "attach_files": True,
    }
    first = channel.sent[0]
    assert first.content == "**<@7>, welcome!** "
    assert first.embed.title == "Billing"
    assert first.embed.description.startswith("Type your message in this channel.\n")
    assert [field.name for field in first.embed.fields] == [
        "Member",
        "Member ID",
        "Highest Role",
        "Ticket Created",
        "Server Joined",
        "Account Created",
    ]
    assert first.embed.fields[2].value == "<@&3>"
    assert isinstance(first.view, CloseTicketButton)
    logged = guild.log.sent[0].embed
    assert logged.title == "Ticket Created" and logged.fields[0].value == "Billing"
    assert logged.description.startswith("<@7> created a new ticket <t:")
    assert logged.description.endswith(":R>.")
    assert logged.footer.text == f"Ticket ID: {channel.id}"
    assert followed(it) == f"{module.YES} Ticket created at <#{channel.id}>."
    assert firebase(f"/Ticket Closing Messages/{channel.id}").get() == "Bye!"
    assert firebase(f"/Tickets Cooldown/{GUILD}/users/{AMY}/last_created").get()


async def test_an_opening_message_and_ping_role_are_shown(guild, firebase):
    firebase("/Tickets/abc/Ping Role ID").set(44)
    await create_ticket(press(guild), topic="Help", custom_opening_message="Say hi")
    first = guild.category.channels[0].sent[0]
    assert first.content == "**<@7>, welcome!** ||<@&44>||"
    assert first.embed.description == f"> Say hi\n\n{CLOSE_HINT}"


async def test_no_ticket_without_settings(firebase):
    it = press(Guild(guild_id=123))
    await create_ticket(it, topic="Help")
    assert followed(it) == (
        f"{module.NO} Tickets aren't set up in this server yet. An admin can turn"
        " them on with `/ticket settings`."
    )


async def test_a_second_ticket_is_refused(guild):
    await create_ticket(press(guild), topic="Help")
    it = press(guild)
    await create_ticket(it, topic="Help")
    channel = guild.category.channels[0]
    assert followed(it) == (
        f"{module.NO} You already have an open ticket at <#{channel.id}>."
    )
    assert len(guild.category.channels) == 1


async def test_two_presses_at_once_open_one_ticket(guild):
    first, second = press(guild), press(guild)
    await asyncio.gather(
        create_ticket(first, topic="Help"), create_ticket(second, topic="Help")
    )
    assert len(guild.category.channels) == 1
    assert guild.client.tickets_opening == set()


async def test_blacklisted_and_cooling_members_are_refused(guild, firebase):
    firebase(f"/Ticket Blacklist/{GUILD}/{AMY}").set(True)
    it = press(guild)
    await create_ticket(it, topic="Help")
    assert followed(it) == (
        f"{module.NO} You have been blocked from opening tickets in **Teyvat**."
    )
    firebase(f"/Ticket Blacklist/{GUILD}/{AMY}").delete()
    firebase("/Tickets/abc/Cooldown").set(7200)

    opened = time.time()
    firebase(f"/Tickets Cooldown/{GUILD}/users/{AMY}/last_created").set(opened)
    it = press(guild)
    await create_ticket(it, topic="Help")
    start = f"{module.NO} You can open another ticket <t:"
    assert followed(it).startswith(start) and followed(it).endswith(":R>.")
    assert abs(int(followed(it)[len(start) : -4]) - (opened + 7200)) <= 2
    assert not guild.category.channels


async def test_missing_permissions_are_explained(guild):
    guild.create_text_channel = AsyncMock(side_effect=RuntimeError("no"))
    it = press(guild)
    await create_ticket(it, topic="Help")
    assert followed(it) == module.MISSING_PERMISSIONS


# Panels


def buttons(*labels):
    """Buttons as a panel saves them, each in the next color."""
    colors = ["green", "red", "blue", "grey", "green"]
    return [choice(label, color=color) for label, color in zip(labels, colors)]


async def test_every_panel_button_gets_its_own_id_and_style():
    view = panel_view("button", buttons("A", "B", "C"))
    assert [item.custom_id for item in view.children] == [
        "create",
        "create:1",
        "create:2",
    ]
    styles = [getattr(item, "item", item).style for item in view.children]
    assert styles == [
        discord.ButtonStyle.green,
        discord.ButtonStyle.red,
        discord.ButtonStyle.blurple,
    ]
    assert view.is_persistent()


async def test_a_dropdown_panel_lists_its_options():
    options = [choice("Help", description="Get help"), choice("Report", description="")]
    view = panel_view("dropdown", options)
    select = view.children[0]
    assert isinstance(view, SelectView) and select.custom_id == "ticketcreation"
    assert select.placeholder == "Select a ticket category..."
    assert [(o.label, o.value, o.description) for o in select.options] == [
        ("Help", "Help", "Get help"),
        ("Report", "Report", None),
    ]


async def test_a_panel_with_nothing_to_offer_has_no_view():
    assert panel_view("button", []) is None
    assert panel_view("dropdown", []) is None


async def test_a_panel_saved_before_some_parts_existed_still_posts():
    view = panel_view("button", [{"label": "Open"}])
    assert view.children[0].style == discord.ButtonStyle.grey
    assert view.children[0].emoji is None
    select = panel_view("dropdown", [{"label": "Help"}]).children[0]
    assert select.options[0].description is None and select.options[0].emoji is None


async def test_the_views_registered_at_startup_take_no_arguments():
    for view in (
        CloseTicketButton,
        TicketAdminButtons,
        ConfirmCloseTicketButtons,
        CreateTicketButtonView,
        SelectView,
    ):
        assert view().is_persistent()


def row(*buttons):
    """A message's component row holding (custom_id, label) buttons."""
    children = [SimpleNamespace(custom_id=cid, label=label) for cid, label in buttons]
    return [SimpleNamespace(children=children)]


async def test_a_saved_panel_keeps_its_messages_after_a_restart(guild, firebase):
    firebase(f"/Ticket Panels/{GUILD}/button/p1").set(
        {
            "name": "Main",
            "message_id": 4242,
            "buttons": [
                choice("Help", color="green"),
                choice("Report", color="red", closing_message="Thanks"),
            ],
        }
    )
    click = press(guild, data={"custom_id": "create:1"})
    click.message.id = 4242
    click.message.components = row(("create", "Help"), ("create:1", "Report"))
    item = SimpleNamespace(label="Report", emoji=None, style=discord.ButtonStyle.red)
    button = await ExtraTicketButton.from_custom_id(click, item, {"index": "1"})
    await button.callback(click)
    channel = guild.category.channels[0]
    assert channel.sent[0].embed.title == "Report"
    assert firebase(f"/Ticket Closing Messages/{channel.id}").get() == "Thanks"


async def test_a_dropdown_choice_is_confirmed_then_opened(guild, firebase):
    firebase(f"/Ticket Panels/{GUILD}/dropdown/p1").set(
        {
            "name": "Main",
            "message_id": 4242,
            "options": [choice("Help", description="", opening_message="Welcome in")],
        }
    )
    pick = press(guild)
    pick.message.id = 4242
    select = SelectView().children[0]
    select._values = ["Help"]
    await select.callback(pick)
    sent = pick.response.send_message.call_args.kwargs
    assert sent["embed"].title == "Confirm Ticket"
    assert sent["embed"].description == (
        "Are you sure you want to make a ticket about **Help**?"
    )
    assert sent["ephemeral"] is True
    confirm = sent["view"]
    assert confirm.children[0].custom_id == "confirm:4242"
    assert confirm.children[0].item.label == "Create Ticket"
    click = press(guild)
    click.message.embeds = [sent["embed"]]
    await confirm.children[0].callback(click)
    channel = guild.category.channels[0]
    assert channel.sent[0].embed.title == "Help"
    assert channel.sent[0].embed.description.startswith("> Welcome in")


# Closing


def ticket(guild, owner=AMY, closed=False):
    """A ticket channel with its first message and two more."""
    topic = f":no_entry_sign: {owner}" if closed else str(owner)
    channel = Channel(guild, 80, "amy", topic)
    amy, staff = member(), member(STAFF, "staff")
    bot = Person(id=1, name="fischl", avatar=None, bot=True)
    first = SimpleNamespace(
        author=bot,
        content="",
        attachments=[],
        embeds=[discord.Embed(title="Billing", description="Type here")],
    )
    hello = SimpleNamespace(
        author=amy, content="**hi** <@9>", attachments=[], embeds=[]
    )
    reply = SimpleNamespace(author=staff, content="hello", attachments=[], embeds=[])
    again = SimpleNamespace(author=staff, content="bye", attachments=[], embeds=[])
    channel.messages = [first, hello, reply, again]
    return channel


async def test_the_close_button_asks_first(guild):
    channel = ticket(guild)
    owner = press(guild, channel=channel)
    await CloseTicketButton().children[0].callback(owner)
    sent = owner.response.send_message.call_args.kwargs
    assert sent["embed"].title == "⚠️ Close This Ticket?"
    assert sent["embed"].description == "Only staff can reopen it."
    assert [item.label for item in sent["view"].children] == ["Close Ticket", "Cancel"]
    assert [item.custom_id for item in sent["view"].children] == ["yes", "no"]
    staff = press(guild, user=member(STAFF, "staff"), channel=channel)
    await CloseTicketButton().children[0].callback(staff)
    view = staff.response.send_message.call_args.kwargs["view"]
    assert [item.label for item in view.children] == [
        "Close Ticket",
        "Cancel",
        "Set Closing Message",
    ]


async def test_closing_twice_or_outside_a_ticket_is_refused(guild):
    it = press(guild, channel=ticket(guild, closed=True))
    await CloseTicketButton().children[0].callback(it)
    assert said(it) == f"{module.NO} This ticket is already closed."
    outside = press(guild)
    await Ticket.ticket_close.callback(None, outside, None)
    assert said(outside) == f"{module.NO} This only works in a ticket channel."


async def test_only_staff_set_a_closing_message(guild):
    it = press(guild, channel=ticket(guild))
    await Ticket.ticket_close.callback(None, it, "bye")
    assert said(it) == f"{module.NO} Only staff can set a closing message."


async def test_closing_logs_a_transcript_the_website_accepts(guild, firebase):
    channel = ticket(guild)
    firebase(f"/Ticket Closing Messages/{channel.id}").set("Thanks for asking")
    staff = member(STAFF, "staff")
    it = press(guild, user=staff, channel=channel)
    owner = await it.client.fetch_user(AMY)
    await perform_ticket_close(it)

    logged = guild.log.sent[0]
    page = logged.file.fp.read()
    assert logged.file.filename == f"{channel.id}.html"
    assert page.decode().startswith("<Server-Info>\n    Server: Teyvat (5)\n")
    assert "</Server-Info><!DOCTYPE html>" in page.decode()
    embed = logged.message.edit.call_args.kwargs["embed"]
    assert logged.embed.title == "Ticket Closed"
    assert logged.embed.description == "<@7>'s ticket was closed by <@9>."
    fields = {field.name: field.value for field in embed.fields}
    assert fields["Members Involved"] == "- <@7> `(1)`\n- <@9> `(2)`"
    assert fields["Ticket Topic"] == "Billing"
    assert fields["Ticket Summary"] == "A short summary."
    checksum = hashlib.sha256(page + str(LOG).encode()).hexdigest()[:20]
    url = f"https://fischl.app/logs/{LOG}-{logged.message.id}-{checksum}"
    assert fields["Transcript Link"] == url

    dm = owner.send.call_args.kwargs
    assert dm["embed"].title == "Ticket Closed"
    assert dm["embed"].description == (
        "Your ticket in **Teyvat** is now closed.\n\n> Thanks for asking"
    )
    assert dm["view"].children[0].url == url
    assert dm["view"].children[0].label == "View Transcript"
    assert channel.permissions[AMY] == {
        "send_messages": False,
        "read_messages": False,
        "attach_files": False,
    }
    closing, closed, panel = channel.sent
    closing.message.delete.assert_awaited_once()
    assert closed.embed.title == "Ticket Closed"
    assert closed.embed.description == (
        "<@9> closed this ticket. <@7> can no longer see it."
    )
    assert panel.embed.title == "Staff Controls"
    assert panel.embed.description == "Reopen or delete this ticket."
    assert [(item.label, str(item.emoji)) for item in panel.view.children] == [
        ("Reopen Ticket", "🔓"),
        ("Delete Ticket", "🗑️"),
        ("View Transcript", "📜"),
    ]
    assert [item.custom_id for item in panel.view.children[:2]] == ["reopen", "delete"]
    assert channel.topic == f":no_entry_sign: {AMY}"


async def test_a_member_with_closed_dms_still_loses_the_channel(guild):
    channel = ticket(guild)
    it = press(guild, user=member(STAFF, "staff"), channel=channel)
    owner = await it.client.fetch_user(AMY)
    owner.send.side_effect = RuntimeError("closed")
    await perform_ticket_close(it)
    assert channel.permissions[AMY]["read_messages"] is False


async def test_closing_after_the_member_left(guild):
    channel = ticket(guild, owner=12345)
    it = press(guild, user=member(STAFF, "staff"), channel=channel)
    await perform_ticket_close(it)
    embed = guild.log.sent[0].embed
    assert embed.description == (
        "A ticket whose owner could not be found was closed by <@9>."
    )
    assert channel.sent[1].embed.description == (
        "<@9> closed this ticket. Its owner could not be found."
    )


async def test_a_failing_ai_does_not_stop_the_close(guild, monkeypatch):
    def broken(prompt):
        raise RuntimeError("down")

    monkeypatch.setattr(module, "ask_groq", broken)
    channel = ticket(guild)
    it = press(guild, user=member(STAFF, "staff"), channel=channel)
    await perform_ticket_close(it)
    embed = guild.log.sent[0].message.edit.call_args.kwargs["embed"]
    assert embed.fields[-1].value == "No summary available."


async def test_closing_never_writes_a_file(guild, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("opened a file")

    monkeypatch.setattr("builtins.open", refuse)
    channel = ticket(guild)
    await perform_ticket_close(press(guild, user=member(STAFF), channel=channel))
    assert channel.topic.startswith(":no_entry_sign:")


async def test_confirm_buttons(guild):
    channel = ticket(guild)
    it = press(guild, user=member(STAFF, "staff"), channel=channel)
    view = ConfirmCloseTicketButtons(override_closing_message="Custom bye")
    await view.children[1].callback(it)
    cancelled = it.response.edit_message.call_args.kwargs
    assert cancelled == {
        "content": "Cancelled, nothing was changed.",
        "embed": None,
        "view": None,
    }
    await view.children[0].callback(it)
    confirmed = it.response.edit_message.call_args.kwargs["embed"]
    assert confirmed.description == f"{module.YES} Closing this ticket."
    assert channel.sent[1].embed.fields[0].value == "Custom bye"


async def test_a_typed_closing_message_closes_the_ticket(guild):
    channel = ticket(guild)
    it = press(guild, user=member(STAFF, "staff"), channel=channel)
    await typed(ClosingMessageModal(), "See you").on_submit(it)
    it.response.edit_message.assert_awaited_once()
    assert channel.sent[1].embed.fields[0].value == "See you"


async def test_reopen_gives_the_channel_back(guild):
    channel = ticket(guild, closed=True)
    it = press(guild, user=member(STAFF, "staff"), channel=channel)
    await TicketAdminButtons().children[0].callback(it)
    assert channel.topic == str(AMY)
    assert channel.permissions[AMY]["read_messages"] is True
    assert guild.log.sent[0].embed.title == "Ticket Reopened"
    assert channel.sent[0].embed.title == "🔓 Ticket Reopened"
    assert isinstance(channel.sent[0].view, CloseTicketButton)
    assert followed(it) == f"{module.YES} Ticket reopened."
    owner = await it.client.fetch_user(AMY)
    dm = owner.send.call_args.kwargs
    assert dm["embed"].description == "Your ticket in **Teyvat** was reopened by <@9>."
    assert dm["view"].children[0].label == "View Ticket"


async def test_reopen_when_the_member_is_gone(guild):
    channel = ticket(guild, owner=12345, closed=True)
    it = press(guild, channel=channel)
    await TicketAdminButtons().children[0].callback(it)
    assert said(it) == (
        f"{module.NO} I couldn't find this ticket's owner, so it can't be reopened."
    )


async def test_delete_removes_the_channel(guild, firebase, monkeypatch):
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    channel = ticket(guild, closed=True)
    firebase(f"/Ticket Closing Messages/{channel.id}").set("bye")
    await TicketAdminButtons().children[1].callback(press(guild, channel=channel))
    assert channel.deleted and channel.sent[0].embed.title == "Deleting Ticket"
    assert channel.sent[0].embed.description == (
        "This ticket will be deleted in 5 seconds."
    )
    assert firebase(f"/Ticket Closing Messages/{channel.id}").get() is None


# Transcript


async def test_the_transcript_groups_messages_and_names_mentions(guild):
    channel = ticket(guild)
    it = press(guild, channel=channel)
    page, involved, counts = await get_transcript(it, member())
    assert [user.id for user in involved] == [AMY, STAFF]
    assert list(counts.values()) == [1, 2]
    assert "<strong>hi</strong> <span class='mention'>@staff</span>" in page
    assert page.count("message grouped") == 1
    assert "Ticket Owner: amy (7)" in page
    assert page.endswith("</div></body></html>")
    assert "<div class='embed-title'>Billing</div>" in page


# Commands


async def test_notify(guild):
    channel = ticket(guild)
    staff = press(guild, user=member(STAFF, "staff"), channel=channel)
    owner = await staff.client.fetch_user(AMY)
    await Ticket.ticket_notify.callback(None, staff, "please answer")
    embed = owner.send.call_args.kwargs["embed"]
    assert embed.title == "Your Ticket Needs a Reply"
    assert embed.description == (
        "Your ticket in **Teyvat** is waiting for a reply from you.\n\n"
        "> please answer\n\n"
        "If your issue is solved, please say so in the ticket so staff can close it."
    )
    assert said(staff) == f"{module.YES} <@7> was notified by DM."
    owner.send.side_effect = RuntimeError("closed")
    await Ticket.ticket_notify.callback(None, staff, None)
    assert said(staff) == (f"{module.NO} I couldn't DM <@7>. Their DMs may be closed.")
    own = press(guild, channel=channel)
    await Ticket.ticket_notify.callback(None, own, None)
    assert said(own) == f"{module.NO} You can't notify yourself."
    outside = press(guild)
    await Ticket.ticket_notify.callback(None, outside, None)
    assert said(outside) == module.NOT_A_TICKET


async def test_add_logs_who_was_added_to_whose_ticket(guild):
    channel = ticket(guild)
    it = press(guild, user=member(STAFF, "staff"), channel=channel)
    await Ticket.ticket_add.callback(None, it, member(11, "ben"))
    assert channel.permissions[11] == {"read_messages": True, "send_messages": True}
    assert guild.log.sent[0].embed.description == (
        "<@11> was added by <@9> to <@7>'s ticket."
    )
    outside = press(guild)
    await Ticket.ticket_add.callback(None, outside, member(11, "ben"))
    assert said(outside) == module.NOT_A_TICKET


async def test_staff_create_a_ticket_for_a_member(guild):
    it = press(guild, user=member(STAFF, "staff"))
    amy = member()
    await Ticket.ticket_create.callback(None, it, amy)
    channel = guild.category.channels[0]
    assert channel.topic == str(AMY)
    assert channel.sent[0].embed.description.startswith(
        "<@9> opened this ticket for <@7>.\nYou can use"
    )
    assert guild.log.sent[0].embed.title == "Ticket Created"
    assert guild.log.sent[0].embed.description.startswith(
        "<@9> created a new ticket for <@7> <t:"
    )
    assert amy.send.call_args.args[0].startswith(
        "Staff in **Teyvat** opened a ticket for you and would like a reply.\n"
    )
    assert guild.log.sent[0].embed.fields[0].value == "Created by server staff"
    assert followed(it) == (
        f"{module.YES} Ticket for <@7> created at <#{channel.id}>."
        " They were notified by DM."
    )
    again = press(guild, user=member(STAFF, "staff"))
    await Ticket.ticket_create.callback(None, again, amy)
    assert followed(again) == (
        f"{module.NO} <@7> already has an open ticket at <#{channel.id}>."
    )


async def test_snippets_are_sent_in_other_members_tickets(guild, firebase):
    firebase(f"/Ticket Snippets/{GUILD}/hello").set("Hello there")
    channel = ticket(guild)
    it = press(guild, user=member(STAFF, "staff"), channel=channel)
    await Ticket.ticket_snippet.callback(None, it, "hello", False, True)
    assert channel.sent[0].content == "<@7> Hello there"
    assert channel.sent[0].embed.author.name == "Sent by staff"
    assert said(it) == f"{module.YES} Snippet **hello** sent."
    await Ticket.ticket_snippet.callback(None, it, "nope", False, False)
    assert said(it) == f"{module.NO} There is no snippet called **nope**."
    own = press(guild, channel=channel)
    await Ticket.ticket_snippet.callback(None, own, "hello", False, False)
    assert said(own) == f"{module.NO} You can't send snippets in your own ticket."
    outside = press(guild)
    await Ticket.ticket_snippet.callback(None, outside, "hello", False, False)
    assert said(outside) == module.NOT_A_TICKET
    closed = press(
        guild, user=member(STAFF, "staff"), channel=ticket(guild, closed=True)
    )
    await Ticket.ticket_snippet.callback(None, closed, "hello", False, False)
    assert said(closed) == (
        f"{module.NO} This ticket is closed, so snippets can't be sent here."
    )


async def test_delete_command_needs_a_closed_ticket(guild, monkeypatch):
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    it = press(guild, channel=ticket(guild))
    await Ticket.ticket_delete.callback(None, it)
    assert said(it) == (
        f"{module.NO} This only works in a closed ticket. Close the ticket first."
    )
    assert not it.channel.deleted


# Settings


def test_cooldowns_are_read_and_written():
    assert cooldown_parts(93784) == ["1d", "2h", "3m", "4s"]
    assert cooldown_seconds("1d2h3m4s") == 93784
    assert cooldown_seconds("") == 0 and cooldown_parts(0) == []


def test_long_lists_are_cut_at_a_whole_line():
    lines = "\n".join(f"- line {number:04d}" for number in range(200))
    cut = shortened(lines)
    assert len(cut) <= 1024 and cut.endswith("\n...")
    assert shortened("short") == "short"


async def settings(guild, it=None):
    """Opens the settings panel; gives it."""
    return await TicketPanel.open(it or press(guild))


def lines(panel) -> list:
    """Gives a panel's texts from top to bottom, a text per line."""
    shown = [
        item.content
        for item in panel.walk_children()
        if isinstance(item, discord.ui.TextDisplay)
    ]
    return [shown[0], *"\n".join(shown[1:]).split("\n")]


def controls(panel) -> list:
    """Gives a panel's buttons by label and selects by placeholder, from top to bottom."""
    found = []
    for item in panel.walk_children():
        name = getattr(item, "label", None) or getattr(item, "placeholder", None)
        found += [name] if name else []
    return found


async def push(guild, panel, label, **changes):
    """Presses a button of the panel; gives the press."""
    it = press(guild, **changes)
    await pressing.use(panel, pressing.control(panel, label), it)
    return it


async def pick(guild, panel, placeholder, *chosen):
    """Picks roles or channels by ID, or values, in a select of the panel; gives the press."""
    it = press(guild)
    select = pressing.control(panel, placeholder)
    plain = isinstance(select, discord.ui.Select)
    select._values = [one if plain else SimpleNamespace(id=one) for one in chosen]
    await pressing.use(panel, select, it)
    return it


async def fill(guild, panel, label, *values):
    """Opens a form of the panel and sends it with these values; gives the press it was sent with."""
    opened = await push(guild, panel, label)
    form = opened.response.send_modal.call_args.args[0]
    sent = press(guild)
    await pressing.typed(form, *values).on_submit(sent)
    return sent


def confirming(monkeypatch, guild, answer=True):
    """Answers the panel's next confirm question; gives the question's mock and the press it was answered on."""
    answered = press(guild) if answer else None
    asked = AsyncMock(return_value=answered)
    monkeypatch.setattr(panels, "confirm", asked)
    return asked, answered


ON = f"## 🎫 Tickets\n{module.YES} **On**"
OFF = f"## 🎫 Tickets\n{module.NO} **Off**"
TABS = ["Settings", "Role Access", "Blacklist", "Snippets"]


async def test_the_settings_screen(guild, firebase):
    firebase(f"/Ticket Panels/{GUILD}/button/p1").set({"name": "A"})
    panel = await settings(guild)
    assert lines(panel) == [
        ON,
        "Members open a ticket from a panel, and staff answer in a private channel.",
        f"**Category:** <#{CATEGORY}>",
        f"**Log Channel:** <#{LOG}>",
        "**Ping Role:** Not set",
        "**Cooldown:** No cooldown",
        "### Overview",
        "**Dropdown Panels:** `0`",
        "**Button Panels:** `1`",
        "**Access Roles:** `0`",
        "**Blacklisted Members:** `0`",
        f"*{module.PANEL_COMMANDS.format('`/ticket panels`')}*",
    ]
    assert controls(panel) == [
        "Turn Off",
        "Select the ticket category",
        "Select the log channel",
        "Select a ping role (optional)",
        "Change Cooldown",
        *TABS,
    ]
    ids = [item.custom_id for item in panel.walk_children() if item.is_dispatchable()]
    assert ids[1:4] == ["category_select", "log_select", "role_select"]
    styles = [pressing.control(panel, tab).style for tab in TABS]
    assert styles == [discord.ButtonStyle.primary] + [discord.ButtonStyle.secondary] * 3


async def test_a_new_cooldown_is_saved_and_shown(guild, firebase):
    panel = await settings(guild)
    await fill(guild, panel, "Change Cooldown", "1h30m")
    assert firebase("/Tickets/abc/Cooldown").get() == 5400
    assert "**Cooldown:** 1h, 30m" in lines(panel)
    opened = await push(guild, panel, "Change Cooldown")
    form = opened.response.send_modal.call_args.args[0]
    assert form.title == "Set Cooldown" and form.boxes[0].default == "1h30m"
    assert form.children[0].description == module.COOLDOWN_HINT


async def test_choosing_a_log_channel_saves_it(guild, firebase):
    Channel(guild, 61, "logs2")
    panel = await settings(guild)
    await pick(guild, panel, "Select the log channel", 61)
    assert firebase("/Tickets/abc/Log Channel ID").get() == 61
    assert "**Log Channel:** <#61>" in lines(panel)
    shown = pressing.control(panel, "Select the log channel").default_values
    assert [one.id for one in shown] == [61]


async def test_disabling_clears_everything_and_offers_enable(
    guild, firebase, monkeypatch
):
    for path in module.SERVER_PATHS:
        firebase(f"/{path}/{GUILD}/x").set("y")
    panel = await settings(guild)
    _, answered = confirming(monkeypatch, guild)
    await push(guild, panel, "Turn Off")
    assert firebase("/Tickets/abc").get() is None
    assert firebase("/Tickets/other").get()
    for path in module.SERVER_PATHS:
        assert firebase(f"/{path}/{GUILD}").get() is None
    assert answered.edit_original_response.call_args.kwargs == {
        "content": f"{module.YES} Tickets turned off.",
        "view": None,
    }
    assert controls(panel) == ["Turn On"]
    assert lines(panel)[0] == OFF and lines(panel)[-1] == (
        "Press **Turn On** to create a ticket category and a log channel. You can"
        " change both later."
    )


async def test_enabling_makes_the_channels_and_the_record(firebase):
    guild = Guild(guild_id=77)
    panel = await settings(guild)
    assert controls(panel) == ["Turn On"]
    it = await push(guild, panel, "Turn On")
    it.response.defer.assert_awaited_once()
    key, config = await module.server_config(77)
    assert key and config["Server Name"] == "Teyvat" and config["Cooldown"] == 0
    category = guild.get_channel(config["Category ID"])
    assert category.name == "Tickets"
    assert category.permissions[77] == {"read_messages": False}
    assert guild.get_channel(config["Log Channel ID"]).name == "ticket-logs"
    assert lines(panel)[0] == ON and controls(panel)[-4:] == TABS


async def test_blacklist_screen_adds_and_removes(guild, firebase):
    for user_id in range(100, 112):
        firebase(f"/Ticket Blacklist/{GUILD}/{user_id}").set(True)
    panel = await settings(guild)
    await push(guild, panel, "Blacklist")
    assert lines(panel)[:3] == [
        "## 🚫 Blacklist\nMembers on this list can't open tickets.",
        "**Blacklisted Members:** `12`",
        "- <@100> (100)",
    ]
    assert lines(panel)[-1] == "Plus 2 more" and len(lines(panel)) == 13
    assert controls(panel) == [
        "Select a member",
        "Add Member",
        "Remove Member",
        *TABS,
    ]
    assert pressing.control(panel, "Blacklist").style == discord.ButtonStyle.primary
    it = await push(guild, panel, "Add Member")
    assert followed(it) == f"{module.NO} Select a member first."
    it = press(guild, data={"values": ["555"]})
    await pressing.use(panel, pressing.control(panel, "Select a member"), it)
    shown = pressing.control(panel, "Select a member").default_values
    assert [one.id for one in shown] == [555]
    await push(guild, panel, "Add Member")
    assert firebase(f"/Ticket Blacklist/{GUILD}/555").get() is True
    await push(guild, panel, "Remove Member")
    assert firebase(f"/Ticket Blacklist/{GUILD}/555").get() is None


async def test_role_access_screen(guild):
    helper = SimpleNamespace(id=31, mention="<@&31>")
    guild.roles.append(helper)
    guild.category.permissions_for = lambda role: SimpleNamespace(
        read_messages=role.id in guild.category.permissions
        and guild.category.permissions[role.id].get("read_messages")
    )
    panel = await settings(guild)
    await push(guild, panel, "Role Access")
    assert lines(panel) == [
        "## 👥 Role Access\nRoles that can see and manage tickets.",
        "**Access Roles:** `0`",
        "No roles yet",
    ]
    assert controls(panel) == ["Select a role", "Add Access", "Remove Access", *TABS]
    it = await push(guild, panel, "Add Access")
    assert followed(it) == f"{module.NO} Select a role first."
    await pick(guild, panel, "Select a role", 31)
    await push(guild, panel, "Add Access")
    assert guild.category.permissions[31] == {
        "read_messages": True,
        "send_messages": True,
        "manage_messages": True,
        "read_message_history": True,
    }
    assert lines(panel)[1:] == ["**Access Roles:** `1`", "- <@&31>"]
    await push(guild, panel, "Remove Access")
    assert lines(panel)[1:] == ["**Access Roles:** `0`", "No roles yet"]


async def test_snippets_screen(guild, firebase, monkeypatch):
    panel = await settings(guild)
    await push(guild, panel, "Snippets")
    assert lines(panel) == [
        "## 📝 Snippets\nPrewritten replies staff can send with `/ticket snippet`.",
        "**Current Snippets:** `0/25`",
        "No snippets yet",
    ]
    assert controls(panel) == ["Add Snippet", *TABS]
    await fill(guild, panel, "Add Snippet", "hi", "Hello there")
    assert firebase(f"/Ticket Snippets/{GUILD}/hi").get() == "Hello there"
    assert lines(panel)[1:] == ["**Current Snippets:** `1/25`", "- **hi**: Hello there"]
    assert controls(panel)[:4] == [
        "Select a snippet to edit or remove",
        "Add Snippet",
        "Edit Snippet",
        "Remove Snippet",
    ]
    it = await fill(guild, panel, "Add Snippet", "a/b", "x")
    assert followed(it) == (
        f"{module.NO} That alias has a character I can't save. Use letters, numbers,"
        " spaces, - and _."
    )
    assert firebase(f"/Ticket Snippets/{GUILD}").get() == {"hi": "Hello there"}
    await pick(guild, panel, "Select a snippet to edit or remove", "hi")
    opened = await push(guild, panel, "Edit Snippet")
    form = opened.response.send_modal.call_args.args[0]
    assert form.title == "Edit Snippet"
    assert [box.default for box in form.boxes] == ["hi", "Hello there"]
    await fill(guild, panel, "Edit Snippet", "hey", "Yo")
    assert firebase(f"/Ticket Snippets/{GUILD}").get() == {"hey": "Yo"}
    await pick(guild, panel, "Select a snippet to edit or remove", "hey")
    asked, answered = confirming(monkeypatch, guild, False)
    await push(guild, panel, "Remove Snippet")
    assert asked.call_args.args[1:] == (
        "The snippet **hey** and its text will be removed.",
        "Remove Snippet",
    )
    assert firebase(f"/Ticket Snippets/{GUILD}").get() == {"hey": "Yo"}
    asked, answered = confirming(monkeypatch, guild)
    await push(guild, panel, "Remove Snippet")
    assert firebase(f"/Ticket Snippets/{GUILD}").get() is None
    assert answered.edit_original_response.call_args.kwargs == {
        "content": f"{module.YES} Snippet **hey** removed.",
        "view": None,
    }
    assert lines(panel)[-1] == "No snippets yet"


async def test_setup_registers_the_cog_and_extra_buttons():
    bot = MagicMock()
    bot.add_cog = AsyncMock()
    await module.setup(bot)
    bot.add_dynamic_items.assert_called_once_with(
        ExtraTicketButton, module.ConfirmTicketButton
    )
    assert isinstance(bot.add_cog.call_args.args[0], Ticket)


# Review round 1


def dropdown(firebase, *options):
    """Saves a posted dropdown panel with these options."""
    firebase(f"/Ticket Panels/{GUILD}/dropdown/p1").set(
        {"message_id": 4242, "options": list(options)}
    )


async def pick_topic(guild, topic):
    """Chooses a topic on the posted dropdown and gives the confirm prompt sent."""
    pick = press(guild)
    pick.message.id = 4242
    select = SelectView().children[0]
    select._values = [topic]
    await select.callback(pick)
    return pick.response.send_message.call_args.kwargs


async def test_a_dropdown_choice_never_reaches_another_panels_button(guild, firebase):
    dropdown(firebase, choice("Help", description="", opening_message="Welcome in"))
    await pick_topic(guild, "Help")
    plain = press(guild, data={"custom_id": "create"})
    plain.message.id = 9
    plain.message.embeds = [discord.Embed(title="Support", description="Press")]
    plain.message.components = row(("create", "Create Ticket"))
    await CreateTicketButtonView().children[0].callback(plain)
    first = guild.category.channels[0].sent[0].embed
    assert first.title == "Support"
    assert first.description.startswith("Type your message in this channel.")


async def test_two_confirm_prompts_keep_their_own_choice(guild, firebase):
    dropdown(
        firebase,
        choice("Help", description="", opening_message="Welcome in"),
        choice("Report", description="", closing_message="Thanks"),
    )
    prompts = [await pick_topic(guild, topic) for topic in ("Help", "Report")]
    for sent, user in zip(prompts, (member(), member(8, "bob"))):
        click = press(guild, user=user)
        click.message.embeds = [sent["embed"]]
        button = await module.ConfirmTicketButton.from_custom_id(
            click, None, {"panel": "4242"}
        )
        await button.callback(click)
        click.response.defer.assert_awaited_once()
    help_ticket, report = guild.category.channels[:2]
    assert help_ticket.sent[0].embed.description.startswith("> Welcome in")
    assert report.sent[0].embed.title == "Report"
    assert firebase(f"/Ticket Closing Messages/{help_ticket.id}").get() is None
    assert firebase(f"/Ticket Closing Messages/{report.id}").get() == "Thanks"


async def test_an_old_single_button_panel_keeps_its_title_and_instructions(
    guild, firebase
):
    firebase(f"/Ticket Instructions/{GUILD}/support").set(
        {"title": "Read me", "description": "Rules", "color": "#ff0000"}
    )
    firebase(f"/Ticket Panels/{GUILD}/button/p1").set(
        {"message_id": 4242, "buttons": [choice("Open", opening_message="Hi")]}
    )
    click = press(guild, data={"custom_id": "create"})
    click.message.id = 4242
    click.message.embeds = [discord.Embed(title="Support", description="Press")]
    click.message.components = row(("create", "Open"))
    await CreateTicketButtonView().children[0].callback(click)
    channel = guild.category.channels[0]
    assert channel.sent[0].embed.title == "Support"
    assert channel.sent[0].embed.description.startswith("> Hi")
    assert channel.sent[1].embed.title == "Read me"
    assert channel.sent[1].embed.color.value == 0xFF0000


async def test_a_stale_settings_screen_writes_nothing(guild, firebase):
    Channel(guild, 61, "logs2")
    panel = await settings(guild)
    firebase("/Tickets/abc").delete()
    await pick(guild, panel, "Select the log channel", 61)
    assert firebase("/Tickets").get() == {"other": {"Server ID": 999, "Category ID": 1}}
    assert controls(panel) == ["Turn On"]


async def test_a_setting_follows_the_record_to_its_new_key(guild, firebase):
    Channel(guild, 61, "logs2")
    panel = await settings(guild)
    record = firebase("/Tickets/abc").get()
    firebase("/Tickets/abc").delete()
    firebase("/Tickets/new").set(record)
    await pick(guild, panel, "Select the log channel", 61)
    assert firebase("/Tickets/abc").get() is None
    assert firebase("/Tickets/new").get() == {**record, "Log Channel ID": 61}


async def test_a_stale_disable_removes_the_live_record(guild, firebase, monkeypatch):
    panel = await settings(guild)
    record = firebase("/Tickets/abc").get()
    firebase("/Tickets/abc").delete()
    firebase("/Tickets/new").set(record)
    confirming(monkeypatch, guild)
    await push(guild, panel, "Turn Off")
    assert firebase("/Tickets").get() == {"other": {"Server ID": 999, "Category ID": 1}}


async def test_disabling_leaves_other_servers_alone(guild, firebase, monkeypatch):
    paths = (
        "Ticket Panels",
        "Ticket Blacklist",
        "Ticket Instructions",
        "Ticket Snippets",
        "Tickets Cooldown",
    )
    for path in paths:
        firebase(f"/{path}/{GUILD}/x").set("y")
        firebase(f"/{path}/999/x").set("y")
    firebase("/Ticket Closing Messages/55").set("Bye")
    firebase(f"/Ticket Closing Messages/{GUILD}").set("Bye")
    assert module.SERVER_PATHS == paths
    confirming(monkeypatch, guild)
    await push(guild, await settings(guild), "Turn Off")
    for path in paths:
        assert firebase(f"/{path}").get() == {"999": {"x": "y"}}
    assert firebase("/Ticket Closing Messages/55").get() == "Bye"
    assert firebase(f"/Ticket Closing Messages/{GUILD}").get() == "Bye"


async def test_enabling_twice_keeps_one_record(guild, firebase):
    record = firebase("/Tickets/abc").get()
    firebase("/Tickets/abc").delete()
    panel = await settings(guild)
    firebase("/Tickets/abc").set(record)
    await push(guild, panel, "Turn On")
    assert set(firebase("/Tickets").get()) == {"abc", "other"}
    assert guild.category.channels == [] and lines(panel)[0] == ON


async def test_two_confirmations_close_the_ticket_once(guild):
    channel = ticket(guild)
    staff = member(STAFF, "staff")
    presses = [press(guild, user=staff, channel=channel) for _ in range(2)]
    await asyncio.gather(*map(module.perform_ticket_close, presses))
    assert len(guild.log.sent) == 1
    assert channel.topic.count(module.CLOSED_MARK) == 1
    assert guild.client.tickets_closing == set()


async def test_firebase_and_the_ai_are_called_off_the_event_loop(guild, monkeypatch):
    threads = []
    monkeypatch.setattr(
        module, "ask_groq", lambda prompt: threads.append(threading.get_ident())
    )
    kind = type(module.db.reference("/Tickets"))
    for name in ("get", "set", "delete"):
        monkeypatch.setattr(
            kind, name, lambda self, *value: threads.append(threading.get_ident())
        )
    await module.generate("hi")
    await module.read("/Tickets/abc")
    await module.write("/Tickets/abc/Cooldown", 5)
    await module.remove("/Tickets/abc/Cooldown")
    assert len(threads) == 4 and threading.get_ident() not in threads


async def test_old_records_with_missing_parts_still_work(guild, firebase):
    firebase("/Tickets/broken").set({"Log Channel ID": 61})
    firebase("/Tickets/abc/Cooldown").delete()
    firebase(f"/Ticket Panels/{GUILD}/button/p1").set(
        {"message_id": 4242, "buttons": [{"label": "Open"}]}
    )
    click = press(guild, data={"custom_id": "create"})
    click.message.id = 4242
    click.message.embeds = [discord.Embed(title="Support", description="Press")]
    click.message.components = row(("create", "Open"))
    await CreateTicketButtonView().children[0].callback(click)
    channel = guild.category.channels[0]
    assert channel.sent[0].embed.title == "Support"
    assert firebase(f"/Ticket Closing Messages/{channel.id}").get() is None


@pytest.mark.parametrize(
    "server, topic, name, category, log",
    [
        (module.LUMINE_MAINS, None, None, "c", "l"),
        (module.SPLIT_SERVER, "Partner request", None, "partner", "partner-log"),
        (module.SPLIT_SERVER, "Something else", None, "c", "l"),
        (GUILD, "Partner request", None, "c", "l"),
    ],
)
def test_routing_by_topic(server, topic, name, category, log):
    channels = {
        module.SPLIT_PARTNER_CATEGORY: "partner",
        module.SPLIT_PARTNER_LOG: "partner-log",
    }
    place = SimpleNamespace(id=server, get_channel=channels.get)
    if topic is None:
        word, ending = next(iter(module.LUMINE_ENDINGS.items()))
        assert module.routed(place, f"My {word.upper()}", "c", "l") == (
            ending,
            "c",
            "l",
        )
        return
    assert module.routed(place, topic, "c", "l") == (name, category, log)


async def test_buttons_sharing_a_label_keep_their_own_messages(guild, firebase):
    buttons = [
        choice("Help", opening_message="One"),
        choice("Help", opening_message="Two"),
    ]
    firebase(f"/Ticket Panels/{GUILD}/button/p1").set(
        {"message_id": 4242, "buttons": buttons}
    )
    click = press(guild, data={"custom_id": "create:1"})
    click.message.id = 4242
    item = SimpleNamespace(label="Help", emoji=None, style=discord.ButtonStyle.red)
    button = await ExtraTicketButton.from_custom_id(click, item, {"index": "1"})
    await button.callback(click)
    assert guild.category.channels[0].sent[0].embed.description.startswith("> Two")


async def test_delete_command_leaves_other_channels_alone(guild):
    channel = Channel(guild, 71, "clock")
    channel.topic = "Server time 12:30:45"
    channel.delete = AsyncMock()
    it = press(guild, user=member(STAFF, "staff"), channel=channel)
    await Ticket(MagicMock()).ticket_delete.callback(Ticket(MagicMock()), it)
    assert said(it) == (
        f"{module.NO} This only works in a closed ticket. Close the ticket first."
    )
    channel.delete.assert_not_called()


async def test_enabling_redraws_through_the_button_press(firebase):
    guild = Guild(guild_id=77)
    opened = press(guild)
    panel = await settings(guild, opened)
    pressed = await push(guild, panel, "Turn On")
    opened.edit_original_response.assert_not_called()
    assert pressed.edit_original_response.call_args.kwargs["view"] is panel


async def test_a_confirm_prompt_is_not_kept_by_the_bot(guild, firebase):
    dropdown(firebase, choice("Help", description=""))
    sent = await pick_topic(guild, "Help")
    assert sent["view"].is_finished()
    assert [item.custom_id for item in sent["view"].children] == ["confirm:4242"]


async def test_staff_cannot_create_one_members_ticket_twice_at_once(guild):
    cog = Ticket(MagicMock())
    staff, amy = member(STAFF, "staff"), member()
    presses = [press(guild, user=staff) for _ in range(2)]
    make = guild.create_text_channel

    async def slow(name, category=None):
        await asyncio.sleep(0.05)
        return await make(name, category=category)

    guild.create_text_channel = slow
    await asyncio.gather(*(cog.ticket_create.callback(cog, it, amy) for it in presses))
    assert len(guild.category.channels) == 1
    answers = sorted(followed(it) or "" for it in presses)
    assert answers[0] == f"{module.NO} <@{AMY}>'s ticket is already being created."
    assert guild.client.tickets_opening == set()


async def test_a_press_is_acknowledged_before_firebase_is_read(guild, monkeypatch):
    click = press(guild, data={"custom_id": "create"})
    click.message.embeds = [discord.Embed(title="Support", description="Press")]
    order = []
    click.response.defer = AsyncMock(side_effect=lambda **_: order.append("defer"))
    read = module.read

    async def watched(path):
        order.append("read")
        return await read(path)

    monkeypatch.setattr(module, "read", watched)
    await CreateTicketButtonView().children[0].callback(click)
    assert order[0] == "defer" and "read" in order


# Wording pass: confirm steps and error paths


def forbidden():
    """Discord's answer when the bot lacks a permission."""
    return discord.Forbidden(MagicMock(status=403), "Missing Permissions")


async def test_a_failed_command_is_explained_without_its_error(guild, caplog):
    cog, checks = Ticket(MagicMock()), discord.app_commands
    it = press(guild)
    await cog.cog_app_command_error(it, checks.MissingPermissions(["manage_channels"]))
    assert said(it) == (
        f"{module.NO} You need the **Manage Channels** permission to use this."
    )
    await cog.cog_app_command_error(
        it, checks.BotMissingPermissions(["manage_channels"])
    )
    assert followed(it) == (
        f"{module.NO} I need the **Manage Channels** permission to do this."
    )
    await cog.cog_app_command_error(it, RuntimeError("secret detail"))
    assert followed(it) == (
        f"{module.NO} Something went wrong on our side. Please try again in a moment."
    )
    assert "secret detail" in caplog.text


async def test_settings_pickers_explain_a_missing_choice(guild, firebase):
    panel = await settings(guild)
    before = firebase("/Tickets/abc").get()
    for placeholder, what in (
        ("Select the ticket category", "category"),
        ("Select the log channel", "channel"),
        ("Select a ping role (optional)", "role"),
    ):
        it = await pick(guild, panel, placeholder, 999)
        assert followed(it) == (
            f"{module.NO} I couldn't find that {what}. Pick another one."
        )
    assert firebase("/Tickets/abc").get() == before


async def test_turning_tickets_off_names_what_is_deleted(guild, firebase, monkeypatch):
    panel = await settings(guild)
    asked, _ = confirming(monkeypatch, guild, False)
    await push(guild, panel, "Turn Off")
    assert asked.call_args.args[1:] == (
        "This deletes this server's ticket settings, saved panels, snippets, blacklist"
        " and cooldowns. Posted panels stop working and existing ticket channels stay"
        " until you delete them.\n\n**This cannot be undone.**",
        "Turn Off",
    )
    assert firebase("/Tickets/abc").get() and lines(panel)[0] == ON


async def test_snippet_limits_and_empty_boxes_are_explained(guild, firebase):
    panel = await settings(guild)
    await push(guild, panel, "Snippets")
    it = await fill(guild, panel, "Add Snippet", " ", "x")
    assert followed(it) == f"{module.NO} Enter both an alias and a response."
    for number in range(25):
        firebase(f"/Ticket Snippets/{GUILD}/s{number}").set("text")
    await push(guild, panel, "Snippets")
    it = await push(guild, panel, "Add Snippet")
    assert said(it) == (
        f"{module.NO} A server can have at most 25 snippets. Remove one first."
    )
    it = await push(guild, panel, "Edit Snippet")
    assert said(it) == f"{module.NO} Select a snippet first."
    it = await push(guild, panel, "Remove Snippet")
    assert followed(it) == f"{module.NO} Select a snippet first."


async def test_every_settings_page_fits_one_message_with_the_longest_real_data(
    guild, firebase
):
    for number in range(40):
        role = SimpleNamespace(id=10**18 + number, mention=f"<@&{10**18 + number}>")
        guild.roles.append(role)
        firebase(f"/Ticket Blacklist/{GUILD}/{10**18 + number}").set(True)
    guild.category.permissions_for = lambda role: SimpleNamespace(read_messages=True)
    for number in range(25):
        firebase(f"/Ticket Snippets/{GUILD}/{'a' * 48}{number:02}").set("*" * 2000)
    firebase("/Tickets/abc/Cooldown").set(93784)
    panel = await settings(guild)
    sizes = {}
    for tab in TABS:
        await push(guild, panel, tab)
        panel.expired = True
        panel.draw()
        parts = list(panel.walk_children())
        text = sum(
            len(one.content) for one in parts if isinstance(one, discord.ui.TextDisplay)
        )
        sizes[tab] = (len(parts), text)
        assert all(one.disabled for one in parts if hasattr(one, "disabled"))
        panel.expired = False
    assert sizes == {
        "Settings": (22, 457),
        "Role Access": (15, 1095),
        "Blacklist": (15, 567),
        "Snippets": (16, 1112),
    }


async def test_a_ticket_made_by_staff_is_logged_with_its_owners_avatar(guild):
    it = press(guild, user=member(STAFF, "staff"))
    amy = member()
    amy.avatar = SimpleNamespace(url="https://cdn.example/amy.png")
    it.user.avatar = SimpleNamespace(url="https://cdn.example/staff.png")
    await Ticket.ticket_create.callback(None, it, amy)
    author = guild.log.sent[0].embed.author
    assert (author.name, author.icon_url) == ("amy", "https://cdn.example/amy.png")


# The panel builder change


def second_copy():
    """The tickets file loaded once more, as a bot does that imports it and also loads it as an extension."""
    spec = importlib.util.find_spec("shared.Tickets.tickets")
    copy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(copy)
    return copy


async def test_two_copies_of_the_file_open_one_ticket_between_them(guild):
    copy = second_copy()
    assert copy.create_ticket is not create_ticket
    make = guild.create_text_channel

    async def slow(name, category=None):
        await asyncio.sleep(0.05)
        return await make(name, category=category)

    guild.create_text_channel = slow
    first, second = press(guild), press(guild)
    await asyncio.gather(
        create_ticket(first, topic="Help"), copy.create_ticket(second, topic="Help")
    )
    assert len(guild.category.channels) == 1
    answers = sorted([followed(first), followed(second)])
    assert answers[0] == f"{module.NO} Your ticket is already being created."
    assert guild.client.tickets_opening == set()


async def test_two_copies_of_the_file_close_a_ticket_once_between_them(
    guild, monkeypatch
):
    copy = second_copy()
    monkeypatch.setattr(copy, "ask_groq", lambda prompt: "A short summary.")
    channel = ticket(guild)
    staff = member(STAFF, "staff")
    presses = [press(guild, user=staff, channel=channel) for _ in range(2)]
    await asyncio.gather(
        module.perform_ticket_close(presses[0]), copy.perform_ticket_close(presses[1])
    )
    assert len(guild.log.sent) == 1
    assert channel.topic.count(module.CLOSED_MARK) == 1


async def test_a_ticket_opens_with_an_opening_message_too_long_for_its_embed(guild):
    long = "x" * 4000
    await create_ticket(press(guild), topic="Help", custom_opening_message=long)
    shown = guild.category.channels[0].sent[0].embed.description
    assert shown == f"> {'x' * 3900}\n\n{CLOSE_HINT}"
    assert len(shown) <= 4096


async def test_a_ticket_closes_with_a_closing_message_too_long_for_a_field(guild):
    channel = ticket(guild)
    it = press(guild, user=member(STAFF, "staff"), channel=channel)
    await perform_ticket_close(it, "y" * 3000)
    closed = next(s for s in channel.sent if s.embed.title == "Ticket Closed")
    assert closed.embed.fields[0].value == "y" * 1021 + "..."
    assert channel.topic.startswith(module.CLOSED_MARK)
    owner = await it.client.fetch_user(AMY)
    assert owner.send.call_args.kwargs["embed"].description.endswith("y" * 3000)


async def test_the_settings_screen_names_the_one_builder_command(guild):
    panel = await settings(guild)
    assert lines(panel)[-1] == (
        "*Create, edit and post ticket panels with `/ticket panels`. Need help? Join"
        " the [support server](https://discord.gg/BXkc8CC4uJ).*"
    )


def with_commands(guild, *found):
    """Lets the bot ask Discord for its own commands, and gives the stand-in that counts the asking."""
    found = [SimpleNamespace(name=name, id=number) for name, number in found]
    guild.client.tree.fetch_commands = AsyncMock(return_value=found)
    return guild.client.tree.fetch_commands


async def test_commands_are_mentioned_with_the_running_bots_own_id(guild):
    asked = with_commands(guild, ("mora", 5), ("ticket", 4242))
    await create_ticket(press(guild), topic="Help")
    first = guild.category.channels[0].sent[0]
    assert first.embed.description == (
        "Type your message in this channel.\nYou can use </ticket close:4242> or"
        " click the red button below to close this ticket."
    )
    panel = await settings(guild)
    assert lines(panel)[-1].startswith(
        "*Create, edit and post ticket panels with </ticket panels:4242>."
    )
    await push(guild, panel, "Snippets")
    assert "\nPrewritten replies staff can send with </ticket snippet:4242>." in (
        lines(panel)[0]
    )
    assert asked.await_count == 1


@pytest.mark.parametrize(
    "found", [[], RuntimeError("down"), discord.DiscordException()]
)
async def test_a_command_that_cannot_be_looked_up_is_named_in_plain_text(guild, found):
    asked = with_commands(guild)
    asked.side_effect = found if isinstance(found, Exception) else None
    for _ in range(3):
        assert await module.mention(guild.client, "close") == "`/ticket close`"
    assert asked.await_count == 1


async def test_a_use_of_the_command_teaches_its_id_without_asking_discord(guild):
    asked = with_commands(guild, ("ticket", 4242))
    it = press(guild)
    it.data = {"id": "99", "name": "ticket", "type": 1}
    assert await module.Ticket(guild.client).interaction_check(it) is True
    assert await module.mention(guild.client, "panels") == "</ticket panels:99>"
    it.data = {"custom_id": "create", "component_type": 2}
    module.remember_command(it)
    assert await module.mention(guild.client, "close") == "</ticket close:99>"
    assert asked.await_count == 0


async def test_the_access_buttons_carry_no_outcome_icons(guild):
    panel = await settings(guild)
    await push(guild, panel, "Role Access")
    found = {
        one.label: (one.emoji, one.style)
        for one in panel.walk_children()
        if isinstance(one, discord.ui.Button)
    }
    assert found["Add Access"] == (None, discord.ButtonStyle.success)
    assert found["Remove Access"] == (None, discord.ButtonStyle.danger)


async def test_a_deleted_category_is_named_with_the_command_that_fixes_it(guild):
    del guild.channels[CATEGORY]
    it = press(guild)
    await create_ticket(it, topic="Billing")
    assert followed(it) == module.NO_CATEGORY
    assert "/ticket settings" in module.NO_CATEGORY
    assert it.followup.send.call_args.kwargs == {"ephemeral": True}


async def test_a_ticket_still_opens_when_the_log_channel_is_gone(guild):
    del guild.channels[LOG]
    it = press(guild)
    await create_ticket(it, topic="Billing")
    channel = guild.category.channels[0]
    assert isinstance(channel.sent[0].view, CloseTicketButton)
    assert followed(it) == f"{module.YES} Ticket created at <#{channel.id}>."


async def test_a_close_that_fails_says_the_ticket_is_still_open(guild, monkeypatch):
    async def broken(interaction, user):
        raise RuntimeError("no transcript")

    monkeypatch.setattr(module, "get_transcript", broken)
    channel = ticket(guild)
    it = press(guild, user=member(STAFF, "staff"), channel=channel)
    with pytest.raises(RuntimeError):
        await module.close_ticket(it)
    farewell = channel.sent[-1].message
    shown = farewell.edit.call_args.kwargs["embed"]
    assert (shown.title, shown.description) == ("Ticket Not Closed", module.NOT_CLOSED)
    farewell.delete.assert_not_awaited()
