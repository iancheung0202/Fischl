import asyncio
import json
import random
import re
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
import pytest
from discord.ui import Button, TextDisplay

from commands.Partnership import partnerPanel as posted
from commands.Partnership import partnerSettings as settings
from commands.Partnership import partnershipSystem as partner
from shared.Utility import designer, panels, pickers
from tests import conftest
from tests.pressing import control, press, typed, use
from utils import replies
from utils.replies import NO, YES

REPLY = posted.REPLY

GUILD, MEMBER, BOT = 77, 42, 999
LOG, PANEL, REQUESTS, SPARE = 1, 2, 3, 4
PARTNER_ROLE, MANAGER_ROLE, SPARE_ROLE = 71, 72, 73
INVITES = {
    "good": (
        200,
        {
            "guild": {"id": "900", "name": "Good", "icon": "abc"},
            "approximate_member_count": 55,
            "expires_at": None,
        },
    ),
    "short": (200, {"guild": {"id": "901", "name": "Short"}, "expires_at": "2030"}),
    "known": (200, {"guild": {"id": "111", "name": "Known"}, "expires_at": None}),
    "gone": (404, {"message": "Unknown Invite"}),
}
# What `/partner setup` wrote for a server with no manager role and no cooldown.
SET_UP = {
    "log_channel": LOG,
    "partner_role": PARTNER_ROLE,
    "request_channel": REQUESTS,
    "panel_channel": PANEL,
    "user_cooldown": 0,
    "partner_manager_role_id": "",
    "enabled": True,
}
INTRO = (
    "Other servers ask to partner with the button on your partner "
    "panel. Each request opens a private thread, and the panel lists your partners."
)
HINTS = {
    "Requests": "Where each request opens a private thread",
    "Panel": "Where the partner panel is posted",
    "Log": "Where partnership actions are logged",
    "Partner": "Given to a partner's representative",
    "Manager": "Pinged in every new request",
}
HEAD = {
    "on": f"## 🌐 Partnerships\n{YES} **On**",
    "off": f"## 🌐 Partnerships\n{NO} **Off**",
}


def channel(channel_id):
    found = MagicMock(spec=discord.TextChannel)
    found.id = channel_id
    found.mention = f"<#{channel_id}>"
    found.sent = []
    found.messages = {}
    found.permissions_for.return_value = discord.Permissions.all()

    async def send(content=None, **options):
        message = MagicMock()
        message.id = 1000 + len(found.sent)
        message.jump_url = f"jump/{message.id}"
        message.edit = AsyncMock()
        message.delete = AsyncMock()
        found.messages[message.id] = message
        found.sent.append((content, options))
        return message

    async def fetch_message(message_id):
        if message_id not in found.messages:
            raise discord.NotFound(MagicMock(status=404, reason="gone"), "gone")
        return found.messages[message_id]

    found.send = send
    found.fetch_message = fetch_message
    return found


def thread(thread_id, server_id):
    found = MagicMock()
    found.mention = f"<#{thread_id}>"
    found.jump_url = f"jump/{thread_id}"
    found.send = AsyncMock()
    found.add_user = AsyncMock()
    first = MagicMock()
    first.author.id = BOT
    first.edit = AsyncMock()
    embed = discord.Embed(title="New Partnership Request")
    embed.add_field(name="Server ID", value=str(server_id))
    first.embeds = [embed]
    found.first = first

    async def history(**options):
        yield first

    found.history = history
    return found


def tavern(channels):
    """A server called Tavern with these channels and three roles, in which the bot may do anything."""
    guild = MagicMock(id=GUILD, threads=[])
    guild.name = "Tavern"
    guild.me.guild = guild
    guild.me.guild_permissions = discord.Permissions.all()
    roles = {}
    for role_id in (PARTNER_ROLE, MANAGER_ROLE, SPARE_ROLE):
        role = MagicMock(id=role_id, managed=False, guild=guild)
        role.mention = f"<@&{role_id}>"
        role.is_default.return_value = False
        role.__ge__ = lambda self, other: False
        roles[role_id] = role
    guild.get_channel = guild.get_channel_or_thread = channels.get
    guild.get_role = roles.get
    return guild


@pytest.fixture
def server(firebase):
    """A server with its channels, one open thread and a fake Discord invite API."""
    channels = {number: channel(number) for number in (LOG, PANEL, REQUESTS, SPARE)}
    requests = channels[REQUESTS]
    requests.threads = [thread(500, "111")]

    async def archived_threads():
        yield thread(501, "222")

    requests.archived_threads = archived_threads
    requests.create_thread = AsyncMock(return_value=thread(600, "900"))
    bot = MagicMock()
    bot.user.id = BOT
    bot.get_channel = channels.get
    bot.get_guild = {900: SimpleNamespace(name="Good *Server*")}.get

    async def fetch_invite(code, **params):
        fetch_invite.asked.append((code, params))
        return INVITES.get(code, INVITES["gone"])

    def command(name):
        return f"/{name}"

    fetch_invite.asked = []
    with patch.object(posted, "fetch_invite", fetch_invite), patch.object(
        posted, "SlashCommand", command
    ), patch.object(partner, "SlashCommand", command), patch.object(
        settings, "SlashCommand", command
    ):
        found = MagicMock()
        found.bot, found.channels, found.firebase = bot, channels, firebase
        found.guild = tavern(channels)
        found.cog = partner.Partner(bot)
        found.invites = fetch_invite.asked
        yield found


@pytest.fixture(autouse=True)
async def no_timers_left(monkeypatch):
    """Ends the panels and the designers a test opened, so no expiry timer outlives it."""
    opened, drafts = [], []
    panel_init, draft_init = panels.Panel.__init__, designer.Draft.__init__

    def remember_panel(self, interaction):
        panel_init(self, interaction)
        opened.append(self)

    def remember_draft(self, *args):
        draft_init(self, *args)
        drafts.append(self)

    monkeypatch.setattr(panels.Panel, "__init__", remember_panel)
    monkeypatch.setattr(designer.Draft, "__init__", remember_draft)
    yield
    for panel in opened:
        panel.retire()
    for draft in drafts:
        draft.rest()


def stored(server, name, guild=GUILD):
    """Gives one part of a server's partnership data as it is in Firebase."""
    return server.firebase(f"Partner/{name}/{guild}").get()


def interaction(server, member=MEMBER):
    """A slash command or a sent request form in the server."""
    found = MagicMock()
    found.client = server.bot
    found.guild = server.guild
    found.user.id = member
    found.user.mention = f"<@{member}>"
    found.user.display_avatar.url = "https://cdn/avatar.png"
    found.channel = server.channels[LOG]
    found.response.send_message = AsyncMock()
    found.response.send_modal = AsyncMock()
    found.response.is_done = MagicMock(return_value=False)

    async def defer(**options):
        found.response.is_done.return_value = True

    found.response.defer = AsyncMock(side_effect=defer)
    found.followup.send = AsyncMock()
    found.edit_original_response = AsyncMock()
    return found


def said(found):
    """Gives what the bot answered, and whether only the member saw it."""
    call = found.response.send_message.await_args or found.followup.send.await_args
    return call.args[0] if call.args else call.kwargs["embed"], call.kwargs.get(
        "ephemeral", False
    )


def run(server, name, *args, member=MEMBER):
    found = interaction(server, member)
    command = getattr(partner.Partner, name).callback
    return found, command(server.cog, found, *args)


def staff(server, member=MEMBER, **permissions):
    """A press in the server by a member who may do everything, or everything but what is switched off."""
    it = press(member, guild=server.guild, client=server.bot)
    it.user = MagicMock(id=member, mention=f"<@{member}>")
    it.user.display_avatar.url = "https://cdn/avatar.png"
    it.user.__str__ = lambda self: "amy"
    allowed = discord.Permissions.all()
    allowed.update(**permissions)
    it.permissions = allowed
    return it


def answering(it, yes=True):
    """Makes the member press the confirming button or Cancel as soon as they are asked."""
    it.pressed = staff(SimpleNamespace(guild=it.guild, bot=it.client))

    async def asked(text=None, **more):
        if isinstance(more.get("view"), replies.Confirm):
            it.question, it.button = text, more["view"].yes.label
            await more["view"].settle(it.pressed, yes)
        return MagicMock(edit=AsyncMock())

    it.followup.send = AsyncMock(side_effect=asked)
    return it


def outcome(it):
    """Gives what was written over a confirm question."""
    it.pressed.response.defer.assert_awaited()
    return it.pressed.edit_original_response.await_args.kwargs


def told(it):
    """Gives what a press was told privately after it was acknowledged."""
    return [call.args[0] for call in it.followup.send.await_args_list if call.args]


def look(panel) -> list:
    """Gives a panel as it reads from top to bottom: its title, a text per line without the headings, [buttons] and <selects>."""
    lines = []
    for item in panel.walk_children():
        if isinstance(item, TextDisplay) and item.content.startswith("## "):
            lines.append(item.content)
        elif isinstance(item, TextDisplay):
            lines += [
                one for one in item.content.split("\n") if not one.startswith("### ")
            ]
        elif isinstance(item, Button):
            lines.append(f"[{item.label}]")
        elif hasattr(item, "placeholder"):
            lines.append(f"<{item.placeholder}>")
    return lines


def selects(panel) -> list:
    """Gives a panel's selects from top to bottom."""
    return [item for item in panel.walk_children() if hasattr(item, "placeholder")]


def defaults(panel):
    """Gives what each role and channel select of a panel shows as picked."""
    return [[one.id for one in select.default_values] for select in selects(panel)]


def buttons(panel, label):
    """Gives every button with this label, from top to bottom."""
    return [
        item
        for item in panel.walk_children()
        if isinstance(item, Button) and label in (item.label, str(item.emoji))
    ]


async def pick(server, panel, number, chosen, **permissions):
    """Picks a role, channel or member by its ID in the panel's select with this number; None clears it."""
    select = selects(panel)[number]
    select._values = [] if chosen is None else [SimpleNamespace(id=chosen)]
    await use(panel, select, it := staff(server, **permissions))
    return it


async def choose(server, panel, value):
    """Chooses a value in the panel's first menu."""
    menu = selects(panel)[0]
    menu._values = [value]
    await use(panel, menu, it := staff(server))
    return it


async def push(server, panel, label, number=0, **permissions):
    """Presses the button with this label, the first one unless a number is given."""
    await use(panel, buttons(panel, label)[number], it := staff(server, **permissions))
    return it


async def fill(server, panel, label, *values, **permissions):
    """Presses a button that opens a form, types the values and sends it."""
    it = await push(server, panel, label)
    modal = typed(it.response.send_modal.await_args.args[0], *values)
    await modal.on_submit(sent := staff(server, **permissions))
    return sent


async def opened(server, kind=None, member=MEMBER):
    """Runs /partner settings, or opens one of the panels under it; gives the panel."""
    it = staff(server, member)
    await partner.Partner.partner_settings.callback(server.cog, it)
    panel = it.followup.send.await_args.kwargs["view"]
    if kind is None:
        return panel
    label = f"Manage {kind.__name__.removesuffix('Panel').replace('Posted', 'Panel')}"
    if not buttons(panel, label):
        return await kind.open(staff(server, member))
    it = await push(server, panel, label)
    return it.edit_original_response.await_args.kwargs["view"]


async def turned_on(server, cooldown=0, manager=""):
    """Saves what `/partner setup` saved and posted, as a server set up before the panel has it."""
    config = {**SET_UP, "user_cooldown": cooldown, "partner_manager_role_id": manager}
    server.firebase(f"Partner/config/{GUILD}").set(config)
    sent = await server.channels[PANEL].send()
    server.firebase(f"Partner/panels/{GUILD}").set(
        {"message_id": sent.id, "channel_id": PANEL}
    )


def group(server, name="Genshin", **record):
    """Saves a group as `/partner add-group` saved it."""
    record = {"title": name, "color": "#5865F2", "prefix": "-", "suffix": "", **record}
    server.firebase(f"Partner/categories/{GUILD}/{name}").set(record)


def add(server, name, invite, category="Genshin"):
    return server.firebase(f"Partner/partners/{GUILD}").push(
        {"name": name, "invite": invite, "category": category}
    )


def lines(status, *values, cooldown="No wait"):
    """Gives the partnership panel's lines down to the cooldown."""
    found = [HEAD[status], "[Turn Off]" if status == "on" else "[Turn On]", INTRO]
    names, hints = list(HINTS), [f"<{hint}>" for hint in HINTS.values()]
    found += [f"**{name}:** {value}" for name, value in zip(names[:3], values)]
    found += hints[:3]
    found += [f"**{name}:** {value}" for name, value in zip(names[3:], values[3:])]
    return found + hints[3:] + [f"**Request Cooldown:** {cooldown}"]


def opens(groups, partners, panel, blacklist):
    """Gives the partnership panel's lines that open the other panels, after the cooldown's button."""
    found = [f"**Groups:** {groups}", f"**Partners:** {partners}"]
    found += [f"**Partner Panel:** {panel}", f"**Blacklist:** {blacklist}"]
    found += ["[Change Cooldown]", "[Manage Groups]", "[Manage Partners]"]
    found += ["[Manage Panel]"] if "Turn partnerships on" not in panel else []
    return found + ["[Manage Blacklist]"]


NOT_SET = ["Not set"] * 5
SAVED = ["<#3>", "<#2>", "<#1>", "<@&71>", "Not set"]
NO_PANEL = "Turn partnerships on to send it"


async def test_commands_and_button_keep_their_names():
    commands = {command.name for command in partner.Partner.__cog_app_commands__}
    assert partner.Partner.__cog_group_name__ == "partner"
    assert commands == {"status", "invite", "create", "settings"}
    button = posted.PartnerRequestButton()
    assert (button.label, button.custom_id) == (
        "Request Partnership",
        "partner_request",
    )
    assert partner.PartnerRequestButtonView().timeout is None
    from utils import persistent

    assert partner.PartnerRequestButtonView in persistent.views


@pytest.mark.parametrize(
    "name, permissions",
    [
        ("partner_invite", set()),
        ("partner_status", {"manage_webhooks", "manage_channels"}),
        ("partner_create", {"manage_webhooks", "manage_channels"}),
        ("partner_settings", {"manage_webhooks", "manage_channels"}),
    ],
)
def test_who_may_use_a_command(name, permissions):
    checks = getattr(partner.Partner, name).checks
    found = set()
    for check in checks:
        found |= set(check.__closure__[0].cell_contents)
    assert found == permissions


async def test_a_command_error_is_logged_and_never_shown(server, caplog):
    found = interaction(server)
    found.command.qualified_name = "partner status"
    await server.cog.cog_app_command_error(found, RuntimeError("secret detail"))
    assert said(found) == (replies.WENT_WRONG, True)
    assert "/partner status failed" in caplog.text and "secret detail" in caplog.text


async def test_a_missing_permission_or_cooldown_is_named(server):
    found = interaction(server)
    missing = discord.app_commands.MissingPermissions(["manage_webhooks"])
    await server.cog.cog_app_command_error(found, missing)
    assert said(found) == (
        f"{NO} You need the **Manage Webhooks** permission to use this.",
        True,
    )
    found = interaction(server)
    found.response.is_done.return_value = True
    await server.cog.cog_app_command_error(found, RuntimeError("late"))
    found.followup.send.assert_awaited_once_with(replies.WENT_WRONG, ephemeral=True)


# The partnership panel


async def test_a_new_server_selects_everything_and_turns_on(server):
    panel = await opened(server)
    assert isinstance(panel, settings.PartnerPanel)
    assert look(panel) == lines("off", *NOT_SET) + opens(
        "0 groups", "0 partners", NO_PANEL, "0 servers"
    )
    assert defaults(panel) == [[]] * 5

    it = await push(server, panel, "Turn On")
    assert told(it) == [
        f"{NO} Before I can turn partnerships on, select the panel channel, the log "
        "channel, the request channel and the partner role."
    ]
    for number, chosen in enumerate((REQUESTS, PANEL, LOG)):
        assert told(await pick(server, panel, number, chosen)) == []
    assert told(await push(server, panel, "Turn On")) == [
        f"{NO} Before I can turn partnerships on, select the partner role."
    ]
    assert stored(server, "config") is None
    assert all(not place.sent for place in server.channels.values())
    await pick(server, panel, 3, PARTNER_ROLE)
    await pick(server, panel, 3, None)
    assert defaults(panel) == [[REQUESTS], [PANEL], [LOG], [], []]
    await pick(server, panel, 3, PARTNER_ROLE)
    assert look(panel)[:14] == lines("off", *SAVED)
    assert panel.draft == {
        "request_channel": REQUESTS,
        "panel_channel": PANEL,
        "log_channel": LOG,
        "partner_role": PARTNER_ROLE,
    }

    assert told(await push(server, panel, "Turn On")) == []
    assert stored(server, "config") == SET_UP
    assert [type(value) for value in stored(server, "config").values()] == [
        type(value) for value in SET_UP.values()
    ]
    assert stored(server, "panels") == {"message_ids": [1000], "channel_id": PANEL}
    assert panel.draft == {}
    assert look(panel) == lines("on", *SAVED) + opens(
        "0 groups", "0 partners", "In <#2>, 1 message.", "0 servers"
    )
    assert [select.min_values for select in selects(panel)] == [1, 1, 1, 1, 0]

    (_, sent), *more = server.channels[PANEL].sent
    assert not more
    assert [embed.title for embed in sent["embeds"]] == [
        "Server Partner List",
        "Instructions",
    ]
    assert sent["view"].children[0].custom_id == "partner_request"
    (_, noted), *more = server.channels[LOG].sent
    assert not more
    assert noted["embed"].description == (
        "📝 Partnership actions will be logged in this channel."
    )
    (_, help), *more = server.channels[REQUESTS].sent
    assert not more
    assert help["embed"].title == "How to Request a Partnership"
    assert (
        help["embed"]
        .fields[0]
        .value.startswith(
            "1. Press **Request Partnership** on [the panel]"
            f"(https://discord.com/channels/{GUILD}/{PANEL}/1000) in <#2>.\n2. Find "
        )
    )
    assert help["embed"].fields[1].value == (
        "- Requests are handled in threads. Find them the same way.\n"
        "- Use /partner create to open a partnership thread yourself."
    )
    assert help["embed"].footer.text == "You can delete or replace this message."


async def test_the_manager_role_and_cooldown_chosen_while_off_are_saved_by_turn_on(
    server,
):
    panel = await opened(server)
    for number, chosen in enumerate((REQUESTS, PANEL, LOG, PARTNER_ROLE, MANAGER_ROLE)):
        await pick(server, panel, number, chosen)
    assert told(await fill(server, panel, "Change Cooldown", "3d12h45m")) == []
    assert look(panel)[13] == "**Request Cooldown:** 3 days, 12 hours and 45 minutes"
    assert stored(server, "config") is None
    await push(server, panel, "Turn On")
    assert stored(server, "config") == {
        **SET_UP,
        "user_cooldown": 3 * 86400 + 12 * 3600 + 45 * 60,
        "partner_manager_role_id": "72",
    }


async def test_turn_on_says_which_channels_it_could_not_post_in(server, caplog):
    panel = await opened(server)
    for number, chosen in enumerate((REQUESTS, PANEL, LOG, PARTNER_ROLE)):
        await pick(server, panel, number, chosen)
    server.channels[PANEL].send = AsyncMock(side_effect=RuntimeError("secret detail"))
    server.channels[REQUESTS].send = AsyncMock(side_effect=RuntimeError("secret"))
    it = await push(server, panel, "Turn On")
    assert told(it) == [
        f"{NO} Your settings were saved, but I couldn't post in <#2> and <#3>. Check "
        "that I can send messages and embed links there. You can send the panel "
        "again under **Manage Panel**."
    ]
    assert "secret detail" in caplog.text
    assert stored(server, "config") == SET_UP and stored(server, "panels") is None
    assert look(panel)[0] == HEAD["on"]
    assert "**Partner Panel:** Not sent yet." in look(panel)


async def test_a_server_set_up_with_the_old_command_opens_as_it_is(server):
    await turned_on(server, cooldown=5400, manager="72")
    server.firebase(f"Partner/config/{GUILD}/embed/header").set({"title": "Partners"})
    group(server)
    group(server, "HSR")
    add(server, "Alpha", "aaa")
    server.firebase(f"Partner/Blacklist/{GUILD}/900").set(True)
    before = server.firebase("Partner").get()
    panel = await opened(server)
    assert look(panel) == lines(
        "on",
        "<#3>",
        "<#2>",
        "<#1>",
        "<@&71>",
        "<@&72>",
        cooldown="1 hour and 30 minutes",
    ) + opens("2 groups", "1 partner", "In <#2>, 1 message.", "1 server")
    assert defaults(panel) == [[REQUESTS], [PANEL], [LOG], [71], [72]]
    for kind in (
        settings.GroupsPanel,
        settings.PartnersPanel,
        settings.PostedPanel,
        settings.BlacklistPanel,
    ):
        await opened(server, kind)
    assert server.firebase("Partner").get() == before


async def test_a_server_with_only_a_written_header_or_deleted_channels_can_be_repaired(
    server,
):
    header = server.firebase(f"Partner/config/{GUILD}/embed/header")
    header.set({"title": "Partners"})
    panel = await opened(server)
    assert look(panel)[:14] == lines("on", *NOT_SET)
    assert "**Partner Panel:** Not sent yet." in look(panel)
    await pick(server, panel, 0, REQUESTS)
    assert stored(server, "config") == {
        "embed": {"header": {"title": "Partners"}},
        "request_channel": REQUESTS,
    }

    await turned_on(server, manager="5")
    header.set({"title": "Partners"})
    server.firebase(f"Partner/config/{GUILD}").update(
        {"log_channel": 8, "partner_role": 9}
    )
    await panel.refresh()
    gone = "The saved channel no longer exists. Select a new one."
    role_gone = "The saved role no longer exists. Select a new one."
    assert look(panel)[:14] == lines("on", "<#3>", "<#2>", gone, role_gone, role_gone)
    assert defaults(panel) == [[REQUESTS], [PANEL], [], [], []]
    await pick(server, panel, 2, LOG)
    await pick(server, panel, 3, PARTNER_ROLE)
    await pick(server, panel, 4, None)
    assert stored(server, "config") == {
        **SET_UP,
        "embed": {"header": {"title": "Partners"}},
    }


async def test_each_setting_is_changed_from_the_panel_and_read_by_a_request(server):
    await turned_on(server)
    panel = await opened(server)
    assert told(await pick(server, panel, 4, MANAGER_ROLE)) == []
    assert told(await fill(server, panel, "Change Cooldown", "1h")) == []
    assert stored(server, "config") == {
        **SET_UP,
        "partner_manager_role_id": "72",
        "user_cooldown": 3600,
    }
    assert look(panel)[10:14] == [
        "**Manager:** <@&72>",
        f"<{HINTS['Partner']}>",
        f"<{HINTS['Manager']}>",
        "**Request Cooldown:** 1 hour",
    ]
    box = (await push(server, panel, "Change Cooldown")).response.send_modal
    assert box.await_args.args[0].boxes[0].default == "1h"

    server.channels[SPARE].create_thread = AsyncMock(return_value=thread(601, "900"))
    assert told(await pick(server, panel, 0, SPARE)) == []
    assert stored(server, "config")["request_channel"] == SPARE
    assert (
        server.channels[SPARE]
        .sent[0][1]["embed"]
        .fields[0]
        .value.startswith(
            "1. Press **Request Partnership** on [the panel]"
            f"(https://discord.com/channels/{GUILD}/{PANEL}/1000) in <#2>."
        )
    )
    server.channels[SPARE].threads = []
    server.channels[SPARE].archived_threads = server.channels[REQUESTS].archived_threads
    found = await request(server, "https://discord.gg/good")
    assert said(found) == (f"{YES} Your request is open in <#601>.", True)
    first = server.channels[SPARE].create_thread.return_value.send.await_args.kwargs
    assert first["content"] == "<@&72> https://discord.gg/good"
    with patch.object(posted, "soon", lambda seconds: f"in {round(seconds)}s"):
        again = await request(server, "https://discord.gg/good")
    assert said(again) == (f"{NO} You can send another request in 3600s.", True)

    assert told(await fill(server, panel, "Change Cooldown", "")) == []
    assert told(await pick(server, panel, 4, None)) == []
    assert stored(server, "config") == {**SET_UP, "request_channel": SPARE}


async def test_a_new_log_channel_gets_the_note_and_the_log(server):
    await turned_on(server)
    panel = await opened(server)
    await pick(server, panel, 2, SPARE)
    assert stored(server, "config") == {**SET_UP, "log_channel": SPARE}
    assert [
        options["embed"].description for _, options in server.channels[SPARE].sent
    ] == ["📝 Partnership actions will be logged in this channel."]
    await pick(server, panel, 2, SPARE)
    assert len(server.channels[SPARE].sent) == 1
    found, call = run(server, "partner_create", "https://discord.gg/good")
    await call
    assert server.channels[SPARE].sent[-1][1]["embed"].title == (
        "Partnership Thread Created by Staff (Good)"
    )
    assert not server.channels[LOG].sent


async def test_a_new_panel_channel_gets_a_new_panel_that_is_kept_up_to_date(server):
    await turned_on(server)
    panel = await opened(server)
    await pick(server, panel, 1, SPARE)
    assert stored(server, "config") == {**SET_UP, "panel_channel": SPARE}
    assert stored(server, "panels") == {"message_ids": [1000], "channel_id": SPARE}
    assert "**Partner Panel:** In <#4>, 1 message." in look(panel)
    assert await posted._update_panel(GUILD, server.bot) == (
        f"{YES} Panel updated (1 message)."
    )
    server.channels[SPARE].messages[1000].edit.assert_awaited_once()
    server.channels[PANEL].messages[1000].edit.assert_not_awaited()
    server.channels[PANEL].messages[1000].delete.assert_not_awaited()


async def test_a_bad_cooldown_is_refused(server):
    await turned_on(server)
    panel = await opened(server)
    it = await fill(server, panel, "Change Cooldown", "soon")
    assert len(told(it)) == 1 and told(it)[0].startswith(NO)
    assert stored(server, "config") == SET_UP
    assert told(await fill(server, panel, "Change Cooldown", "0m")) == []
    assert stored(server, "config") == SET_UP


async def test_a_role_i_cannot_give_and_a_channel_i_cannot_post_in_are_refused(server):
    await turned_on(server)
    panel = await opened(server)
    server.guild.get_role(SPARE_ROLE).managed = True
    assert told(await pick(server, panel, 3, SPARE_ROLE)) == [
        pickers.ROLE_MANAGED.format("<@&73>")
    ]
    assert told(await pick(server, panel, 4, SPARE_ROLE)) == []
    closed = discord.Permissions(view_channel=True, send_messages=True)
    server.channels[SPARE].permissions_for.return_value = closed
    assert told(await pick(server, panel, 0, SPARE)) == [
        f"{NO} I can't use <#4>. I need the **Embed Links, Read Message History, "
        "Create Private Threads, Send Messages In Threads** permission there."
    ]
    assert told(await pick(server, panel, 1, SPARE)) == [
        f"{NO} I can't use <#4>. I need the **Embed Links, Read Message History** "
        "permission there."
    ]
    assert told(await pick(server, panel, 2, SPARE)) == [
        f"{NO} I can't use <#4>. I need the **Embed Links** permission there."
    ]
    assert stored(server, "config") == {**SET_UP, "partner_manager_role_id": "73"}
    assert defaults(panel) == [[REQUESTS], [PANEL], [LOG], [71], [73]]
    assert not server.channels[SPARE].sent


async def test_a_needed_setting_cannot_be_emptied_while_partnerships_are_on(server):
    await turned_on(server)
    panel = await opened(server)
    for number in range(4):
        assert told(await pick(server, panel, number, None)) == [
            f"{NO} Partnerships need this while they are on. Select another one instead."
        ]
    assert stored(server, "config") == SET_UP


async def test_another_member_cannot_use_the_panel(server):
    await turned_on(server)
    group(server)
    for kind in (
        None,
        settings.GroupsPanel,
        settings.PartnersPanel,
        settings.PostedPanel,
        settings.BlacklistPanel,
    ):
        panel = await opened(server, kind)
        item = next(item for item in panel.walk_children() if hasattr(item, "callback"))
        await use(panel, item, it := staff(server, member=8))
        it.response.send_message.assert_awaited_once_with(
            replies.NOT_YOURS, ephemeral=True
        )
        it.response.defer.assert_not_awaited()


async def test_turn_off_asks_first_and_deletes_what_disable_deleted(server):
    await turned_on(server)
    group(server)
    add(server, "Alpha", "aaa")
    server.firebase(f"Partner/Blacklist/{GUILD}/900").set(True)
    server.firebase(f"Partner/Cooldown/{GUILD}/{MEMBER}").set(5.0)
    panel = await opened(server)
    kept = server.firebase("Partner").get()
    await use(panel, control(panel, "Turn Off"), it := answering(staff(server), False))
    assert (it.question, it.button) == (
        "⚠️ Turn off the partnership system? This deletes the panel, the settings, "
        "1 group and 1 partner. Partnership threads and the blacklist are kept.",
        "Turn Off",
    )
    assert server.firebase("Partner").get() == kept
    server.channels[PANEL].messages[1000].delete.assert_not_awaited()

    await use(panel, control(panel, "Turn Off"), it := answering(staff(server)))
    assert outcome(it) == {"content": f"{YES} Partnerships turned off.", "view": None}
    server.channels[PANEL].messages[1000].delete.assert_awaited_once()
    assert server.firebase("Partner").get() == {
        "Blacklist": {str(GUILD): {"900": True}},
        "Cooldown": {str(GUILD): {str(MEMBER): 5.0}},
    }
    turned_off = server.channels[LOG].sent[-1][1]["embed"]
    assert turned_off.title == "Partnership System Turned Off"
    assert turned_off.fields[0].value == (
        "The panel, the settings, 1 group and 1 partner"
    )
    assert look(panel) == lines("off", *NOT_SET) + opens(
        "0 groups", "0 partners", NO_PANEL, "1 server"
    )


async def test_groups_and_partners_saved_without_setup_show_and_turn_on_posts_them(
    server,
):
    group(server)
    add(server, "Alpha", "aaa")
    panel = await opened(server)
    assert look(panel)[0] == HEAD["off"]
    assert look(panel)[14:] == opens("1 group", "1 partner", NO_PANEL, "0 servers")
    for number, chosen in enumerate((REQUESTS, PANEL, LOG, PARTNER_ROLE)):
        await pick(server, panel, number, chosen)
    await push(server, panel, "Turn On")
    embeds = server.channels[PANEL].sent[0][1]["embeds"]
    assert embeds[1].fields[0].value == "- [Alpha](https://discord.gg/aaa) "


# The posted panel


async def test_panel_lists_partners_by_letter(server):
    await turned_on(server)
    group(server, title="Genshin Servers", color="#ff0000", prefix=">", suffix="<")
    server.firebase(f"Partner/categories/{GUILD}/Empty").set({"title": "Empty"})
    add(server, "beta", "bbb")
    add(server, "Alpha", "aaa")
    add(server, "Botty", "123456")
    add(server, "Elsewhere", "eee", "Other")
    header, listed, footer = await posted._build_panel_embeds(GUILD)
    assert (listed.title, listed.color.value) == ("Genshin Servers", 0xFF0000)
    assert [(field.name, field.value) for field in listed.fields] == [
        (
            "A - Z",
            "> [Alpha](https://discord.gg/aaa) <\n> [beta](https://discord.gg/bbb) <\n"
            "> [Botty](https://discord.com/oauth2/authorize?client_id=123456) <",
        )
    ]
    assert header.description == (
        "Staff can write this embed in /partner settings. Press **Manage Panel**, "
        "then **Edit Header**."
    )
    assert footer.description == (
        "Staff can write this embed in /partner settings. Press **Manage Panel**, "
        "then **Edit Footer**."
    )
    assert footer.footer.text == "⚡ Updates on its own, powered by Fischl"


async def test_long_groups_split_into_fields_embeds_and_messages(server):
    await turned_on(server)
    server.firebase(f"Partner/categories/{GUILD}/Genshin").set({"title": "G"})
    for number in range(260):
        add(
            server, f"{chr(65 + number % 26)}{'n' * 40}{number}", "c" * 30 + str(number)
        )
    embeds = await posted._build_panel_embeds(GUILD)
    fields = [field for embed in embeds[1:-1] for field in embed.fields]
    assert all(len(field.value) <= 1024 for field in fields)
    assert sum(field.value.count("\n") + 1 for field in fields) == 260
    assert fields[0].name.startswith("A - ") and fields[-1].name.endswith(" - Z")
    assert all(len(embed.fields) <= 25 for embed in embeds)
    messages = posted._group_embeds_by_message_limit(embeds)
    assert len(messages) > 1
    assert [embed for message in messages for embed in message] == embeds
    assert all(
        len(message) <= 10
        and sum(posted._calculate_embed_size(embed) for embed in message) <= 6000
        for message in messages
    )

    panel = await opened(server, settings.PostedPanel)
    assert told(await push(server, panel, "Send Panel")) == []
    sent = stored(server, "panels")
    assert len(sent["message_ids"]) == len(messages)
    views = [options["view"] for _, options in server.channels[PANEL].sent[1:]]
    assert [view is not None for view in views] == [False] * (len(messages) - 1) + [
        True
    ]
    assert look(panel)[1].startswith(
        f"**Posted Panel:** In <#2>, {len(messages)} messages."
    )


async def test_no_message_gets_more_than_ten_embeds(server):
    await turned_on(server)
    for number in range(14):
        group(server, f"g{number:02}")
        add(server, "Alpha", "aaa", f"g{number:02}")
    messages = posted._group_embeds_by_message_limit(
        await posted._build_panel_embeds(GUILD)
    )
    assert [len(message) for message in messages] == [10, 6]


async def test_a_partner_too_long_for_a_field_is_cut_to_fit_and_never_hangs(server):
    group(server, prefix="p" * 970)
    members = [
        {"name": name, "invite": "abcdefghijklmnop"}
        for name in ("alpha", "zeta" * 5, "漢字" * 10)
    ]
    found = posted.letter_fields(members, stored(server, "categories")["Genshin"])
    assert [name for name, _ in found] == ["A - A", "B - Z", "Z - Z"]
    assert found[0][1].endswith("[alpha](https://discord.gg/abcdefghijklmnop) ")
    assert [len(value) for _, value in found] == [1016, 1023, 1023]
    assert found[1][1].endswith("[zetazetazet…](https://discord.gg/abcdefghijklmnop) ")
    assert found[2][1].endswith(
        "[漢字漢字漢字漢字漢字漢…](https://discord.gg/abcdefghijklmnop) "
    )
    group(server, prefix="p" * 1100)
    assert posted.letter_fields(members, stored(server, "categories")["Genshin"]) == []


async def test_update_edits_in_place_sends_what_is_missing_and_deletes_extras(server):
    await turned_on(server)
    panel = server.channels[PANEL]
    extra = await panel.send()
    server.firebase(f"Partner/panels/{GUILD}").set(
        {"message_ids": [1000, extra.id, 5], "channel_id": PANEL}
    )
    assert await posted._update_panel(GUILD, server.bot) == (
        f"{YES} Panel updated (1 message)."
    )
    panel.messages[1000].edit.assert_awaited_once()
    extra.delete.assert_awaited_once()
    assert server.firebase(f"Partner/panels/{GUILD}/message_ids").get() == [1000]

    del panel.messages[1000]
    await posted._update_panel(GUILD, server.bot)
    assert server.firebase(f"Partner/panels/{GUILD}/message_ids").get() == [1002]


async def test_the_panel_of_the_old_setup_is_updated_in_place(server):
    assert await posted._update_panel(GUILD, server.bot) is None
    await turned_on(server)
    assert stored(server, "panels") == {"message_id": 1000, "channel_id": PANEL}
    panel = await opened(server, settings.PostedPanel)
    assert look(panel) == [
        "## 📋 Partner Panel\nThe message in your panel channel that lists your "
        "partners between a header and a footer, with the **Request Partnership** "
        "button under it.",
        "**Posted Panel:** In <#2>, 1 message.",
        "***Send Panel** posts a new one in <#2>. A panel sent before stays where it"
        " is and no longer updates.*",
        "*The panel updates by itself when partners, groups or these settings"
        " change.*",
        "[Send Panel]",
        "[Update Now]",
        "**Header:** Not written yet, the panel shows a hint in its place",
        "**Footer:** Not written yet, the panel shows a hint in its place",
        "[Edit Header]",
        "[Edit Footer]",
        "[Back]",
    ]
    assert told(await push(server, panel, "Update Now")) == [
        f"{YES} Panel updated (1 message)."
    ]
    server.channels[PANEL].messages[1000].edit.assert_awaited_once()
    assert stored(server, "panels") == {"message_ids": [1000], "channel_id": PANEL}


async def test_send_panel_hides_errors_and_needs_its_channel(server, caplog):
    await turned_on(server)
    server.firebase(f"Partner/panels/{GUILD}").delete()
    panel = await opened(server, settings.PostedPanel)
    assert look(panel)[1].startswith("**Posted Panel:** Not sent yet.")
    assert "[Update Now]" not in look(panel)
    place = server.channels[PANEL]
    send = place.send
    place.send = AsyncMock(side_effect=RuntimeError("secret detail"))
    assert told(await push(server, panel, "Send Panel")) == [
        f"{NO} I couldn't send the panel. Check that I can send messages and "
        "embed links in <#2>, and that every color and image link in your groups "
        "is valid."
    ]
    assert "secret detail" in caplog.text and stored(server, "panels") is None
    place.send = send
    assert told(await push(server, panel, "Send Panel")) == []
    assert stored(server, "panels") == {"message_ids": [1001], "channel_id": PANEL}
    sent = server.channels[LOG].sent[-1][1]["embed"]
    assert sent.title == "Panel Sent"
    assert [(field.name, field.value) for field in sent.fields] == [
        ("Channel", "<#2>"),
        ("Message Count", "1"),
        ("Embed Count", "2"),
    ]

    del server.channels[PANEL]
    await panel.refresh()
    assert look(panel)[1].startswith("**Posted Panel:** Its channel no longer exists.")
    assert told(await push(server, panel, "Send Panel")) == [
        f"{NO} The panel channel is not set or no longer exists. Select one in "
        "/partner settings."
    ]
    assert told(await push(server, panel, "Update Now")) == [
        f"{NO} The panel's channel no longer exists. Send a new panel with "
        "**Send Panel**."
    ]


async def test_a_failed_panel_update_is_logged_and_never_shown(server, caplog):
    await turned_on(server)
    group(server)
    alpha = add(server, "Alpha", "aaa")
    add(server, "Beta", "bbb")
    server.firebase(f"Partner/categories/{GUILD}/Genshin/color").set("secret detail")
    failure = (
        f"{NO} I couldn't update the panel. Check that I can send messages and "
        "embed links in <#2>, and that every color and image link in your groups is "
        "valid. Then open /partner settings, press **Manage Panel** and **Update Now**."
    )
    assert await posted._update_panel(GUILD, server.bot) == failure
    assert not posted.updated(failure) and posted.trouble(failure) == failure
    assert "secret detail" in caplog.text
    assert "Partnership panel update failed in server 77" in caplog.text
    panel = await opened(server, settings.PostedPanel)
    assert told(await push(server, panel, "Update Now")) == [failure]
    panel = await opened(server, settings.PartnersPanel)
    await use(panel, control(panel, "Remove Partner"), it := answering(staff(server)))
    assert outcome(it)["content"] == (
        f"{YES} **Alpha** was removed from the partners.\n{failure}"
    )
    assert alpha.get() is None


async def test_the_panel_under_settings_needs_partnerships_on(server):
    panel = await opened(server, settings.PostedPanel)
    assert look(panel)[1:] == ["**Panel:** Turn partnerships on to send a panel."]
    await turned_on(server)
    off = f"{NO} Partnerships are turned off in this server. Turn them on first."
    for label in ("Send Panel", "Update Now"):
        await panel.refresh()
        server.firebase(f"Partner/config/{GUILD}").delete()
        assert told(await push(server, panel, label)) == [off]
        await turned_on(server)
    assert len(server.channels[PANEL].sent) == 3


async def designed(server, panel, label):
    """Opens the designer from a panel; gives its screen."""
    it = await push(server, panel, label)
    return it.followup.send.await_args.kwargs["view"]


async def write(server, screen, label, *values):
    """Opens one of the designer's forms, types the values and sends it."""
    await use(screen, control(screen, label), it := staff(server))
    form = it.response.send_modal.await_args.args[0]
    await typed(form, *values).on_submit(staff(server))
    return form


@pytest.mark.parametrize("name", ["header", "footer"])
async def test_header_and_footer_are_designed_and_read_by_the_panel(server, name):
    await turned_on(server)
    legacy = {"title": "Old", "color": "ff0000", "image": "https://cdn/old.png"}
    section = server.firebase(f"Partner/config/{GUILD}/embed/{name}")
    section.set(legacy)
    panel = await opened(server, settings.PostedPanel)
    label = f"Edit {name.capitalize()}"
    assert f"**{name.capitalize()}:** Written" in look(panel)

    screen = await designed(server, panel, label)
    assert screen.editor.title == f"Panel {name.capitalize()}"
    assert screen.editor.parts == (
        "title",
        "description",
        "color",
        "thumbnail",
        "image",
    )
    await use(screen, control(screen, "Save"), staff(server))
    assert section.get() == legacy
    assert not server.channels[LOG].sent
    server.channels[PANEL].messages[1000].edit.assert_not_awaited()

    screen = await designed(server, panel, label)
    form = await write(server, screen, "Edit Text", "New", "Partner with us")
    assert [box.default for box in form.children] == ["Old", None]
    await use(screen, control(screen, "Save"), staff(server))
    assert section.get() == {**legacy, "title": "New", "description": "Partner with us"}
    embeds = server.channels[PANEL].messages[1000].edit.await_args.kwargs["embeds"]
    shown = embeds[0 if name == "header" else -1]
    assert (shown.title, shown.description, shown.color.value, shown.image.url) == (
        "New",
        "Partner with us",
        0xFF0000,
        "https://cdn/old.png",
    )
    logged = server.channels[LOG].sent[-1][1]["embed"]
    assert logged.title == f"Panel Edited ({name.capitalize()})"
    assert {field.name: field.value for field in logged.fields} == {
        "title": "New",
        "description": "Partner with us",
    }

    screen = await designed(server, panel, label)
    await write(server, screen, "Edit Text", "", "")
    await write(server, screen, "Edit Images", "", "")
    await use(screen, control(screen, "Save"), staff(server))
    assert section.get() == {"color": "ff0000"}
    embeds = server.channels[PANEL].messages[1000].edit.await_args.kwargs["embeds"]
    assert embeds[0 if name == "header" else -1].description.startswith(
        "Staff can write this embed in /partner settings."
    )
    assert f"**{name.capitalize()}:** {settings.UNWRITTEN}" in look(panel)


async def test_editing_the_header_needs_manage_messages_as_edit_panel_did(server):
    await turned_on(server)
    panel = await opened(server, settings.PostedPanel)
    for label in ("Edit Header", "Edit Footer"):
        it = await push(server, panel, label, manage_messages=False)
        assert told(it) == [
            f"{NO} You need the **Manage Messages** permission to use this."
        ]
    assert told(await push(server, panel, "Update Now", manage_messages=False)) == [
        f"{YES} Panel updated (1 message)."
    ]
    assert told(await push(server, panel, "Send Panel", manage_messages=False)) == []


# Groups


GROUPS_INTRO = (
    "## 🗂️ Partner Groups\nEach group is one embed on the partner panel, with its own "
    "title, color and partners."
)


def group_lines(name, title, shade, picture, before, after, count):
    """Gives the lines of one opened group."""
    return [
        GROUPS_INTRO,
        f"**Name:** `{name}`",
        "*Only staff see the name. The panel shows the title.*",
        f"**Look:** Titled **{title}**, {shade}, {picture}",
        f"**Text Around Each Partner:** Before, {before}. After, {after}.",
        f"**Partners:** {count}",
        "[Change Name]",
        "[Edit Look]",
        "[Change Text]",
        "[Remove Group]",
        "[Back]",
    ]


async def test_a_group_is_added_and_opens_with_the_usual_look(server):
    await turned_on(server)
    panel = await opened(server, settings.GroupsPanel)
    assert look(panel) == [
        GROUPS_INTRO,
        "**Groups:** 0 groups",
        "[Add Group]",
        "[Back]",
    ]
    it = await fill(server, panel, "Add Group", " Genshin ", "")
    assert told(it) == []
    saved = stored(server, "categories")["Genshin"]
    assert isinstance(saved.pop("created_at"), float)
    assert saved == {
        "title": "Genshin",
        "color": "#5865F2",
        "prefix": "-",
        "suffix": "",
    }
    assert look(panel) == group_lines(
        "Genshin", "Genshin", "Blurple", "no thumbnail", "`-`", "nothing", "0 partners"
    )
    created = server.channels[LOG].sent[-1][1]["embed"]
    assert created.title == "Group Created"
    assert [(field.name, field.value) for field in created.fields] == [
        ("Group Name", "Genshin"),
        ("Title", "Genshin"),
        ("Color", "#5865F2"),
        ("Prefix", "-"),
        ("Suffix", "None"),
        ("Thumbnail", "None"),
    ]

    await push(server, panel, "Back")
    await fill(server, panel, "Add Group", "HSR", "Star *Rail*")
    assert stored(server, "categories")["HSR"]["title"] == "Star *Rail*"
    await push(server, panel, "Back")
    add(server, "Alpha", "aaa", "HSR")
    await panel.refresh()
    assert look(panel) == [
        GROUPS_INTRO,
        "**Groups:** 2 groups",
        "[Add Group]",
        "**Genshin:** `Genshin`, 0 partners",
        "[Edit]",
        "**Star \\*Rail\\*:** `HSR`, 1 partner",
        "[Edit]",
        "[Back]",
    ]
    await push(server, panel, "Edit", 1)
    assert look(panel)[1].startswith("**Name:** `HSR`")


async def test_groups_need_a_plain_new_name(server):
    panel = await opened(server, settings.GroupsPanel)
    group(server)
    for name, refusal in (
        ("bad name!", settings.BAD_NAME),
        ("a/b", settings.BAD_NAME),
        ("genshin", settings.NAME_TAKEN),
    ):
        assert told(await fill(server, panel, "Add Group", name, "")) == [refusal]
    assert settings.BAD_NAME == (
        f"{NO} A group name can only have letters, numbers, underscores and hyphens."
    )
    assert settings.NAME_TAKEN == f"{NO} A group with that name already exists."
    assert list(stored(server, "categories")) == ["Genshin"]
    await panel.refresh()
    await push(server, panel, "Edit")
    group(server, "HSR")
    for name, refusal in (
        ("no spaces", settings.BAD_NAME),
        ("hsr", settings.NAME_TAKEN),
    ):
        assert told(await fill(server, panel, "Change Name", name)) == [refusal]
    assert sorted(stored(server, "categories")) == ["Genshin", "HSR"]


async def test_a_group_is_renamed_with_its_partners_and_keeps_everything_else(server):
    await turned_on(server)
    record = {"title": "Genshin Servers", "color": "ff0000", "created_at": 5.5}
    server.firebase(f"Partner/categories/{GUILD}/Genshin").set(record)
    alpha, other = add(server, "Alpha", "aaa"), add(server, "Other", "ooo", "HSR")
    panel = await opened(server, settings.GroupsPanel)
    await push(server, panel, "Edit")
    assert look(panel) == group_lines(
        "Genshin",
        "Genshin Servers",
        "#ff0000",
        "no thumbnail",
        "nothing",
        "nothing",
        "1 partner",
    )
    assert told(await fill(server, panel, "Change Name", "genshin")) == []
    assert stored(server, "categories") == {"genshin": record}
    assert alpha.get()["category"] == "genshin" and other.get()["category"] == "HSR"
    assert look(panel)[1].startswith("**Name:** `genshin`")
    server.channels[PANEL].messages[1000].edit.assert_awaited_once()
    renamed = server.channels[LOG].sent[-1][1]["embed"]
    assert renamed.title == "Group Edited"
    assert [(field.name, field.value) for field in renamed.fields] == [
        ("Original Name", "Genshin"),
        ("New Name", "genshin"),
    ]
    assert told(await fill(server, panel, "Change Name", "genshin")) == []
    assert len(server.channels[LOG].sent) == 1


async def test_the_text_around_each_partner_is_two_plain_boxes(server):
    await turned_on(server)
    group(server)
    add(server, "Alpha", "aaa")
    panel = await opened(server, settings.GroupsPanel)
    await push(server, panel, "Edit")
    it = await push(server, panel, "Change Text")
    form = it.response.send_modal.await_args.args[0]
    assert [(box.label, box.default, box.required) for box in form.children] == [
        ("Text Before Each Partner", "-", False),
        ("Text After Each Partner", None, False),
    ]
    assert told(await fill(server, panel, "Change Text", " > , ", " < ")) == []
    saved = stored(server, "categories")["Genshin"]
    assert (saved["prefix"], saved["suffix"]) == ("> ,", "<")
    assert look(panel)[4] == "**Text Around Each Partner:** Before, `> ,`. After, `<`."
    embeds = server.channels[PANEL].messages[1000].edit.await_args.kwargs["embeds"]
    assert embeds[1].fields[0].value == "> , [Alpha](https://discord.gg/aaa) <"
    await fill(server, panel, "Change Text", "", "")
    saved = stored(server, "categories")["Genshin"]
    assert (saved["prefix"], saved["suffix"]) == ("", "")
    assert look(panel)[4].endswith("Before, nothing. After, nothing.")


async def test_a_groups_look_is_designed_and_read_by_the_panel(server):
    await turned_on(server)
    legacy = {
        "title": "Genshin Servers",
        "color": "ff0000",
        "prefix": ">",
        "suffix": "",
    }
    server.firebase(f"Partner/categories/{GUILD}/Genshin").set(legacy)
    add(server, "Alpha", "aaa")
    panel = await opened(server, settings.GroupsPanel)
    await push(server, panel, "Edit")

    screen = await designed(server, panel, "Edit Look")
    assert screen.editor.title == "Group Embed"
    assert screen.editor.parts == ("title", "color", "thumbnail")
    await use(screen, control(screen, "Save"), staff(server))
    assert stored(server, "categories") == {"Genshin": legacy}

    screen = await designed(server, panel, "Edit Look")
    await write(server, screen, "Edit Text", "Friends")
    await write(server, screen, "Edit Images", "https://cdn/thumb.png")
    await use(screen, control(screen, "Save"), staff(server))
    changed = {**legacy, "title": "Friends", "thumbnail": "https://cdn/thumb.png"}
    assert stored(server, "categories") == {"Genshin": changed}
    embeds = server.channels[PANEL].messages[1000].edit.await_args.kwargs["embeds"]
    assert (embeds[1].title, embeds[1].color.value, embeds[1].thumbnail.url) == (
        "Friends",
        0xFF0000,
        "https://cdn/thumb.png",
    )
    assert look(panel)[3] == "**Look:** Titled **Friends**, #ff0000, a thumbnail"

    screen = await designed(server, panel, "Edit Look")
    await write(server, screen, "Edit Text", "")
    await write(server, screen, "Edit Images", "")
    menu = next(item for item in screen.walk_children() if hasattr(item, "options"))
    teal = staff(server)
    teal.data = {"values": [f"{pickers.COLORS['teal']}"]}
    await use(screen, menu, teal)
    await use(screen, control(screen, "Save"), staff(server))
    saved = stored(server, "categories")["Genshin"]
    assert saved == {**legacy, "title": "Genshin", "color": "#1abc9c"}
    assert look(panel)[3] == "**Look:** Titled **Genshin**, Teal, no thumbnail"


async def test_remove_group_asks_first_and_takes_its_partners_with_it(server):
    await turned_on(server)
    group(server)
    group(server, "HSR")
    add(server, "Alpha", "aaa")
    add(server, "Beta", "bbb")
    kept = add(server, "Other", "ooo", "HSR")
    panel = await opened(server, settings.GroupsPanel)
    await push(server, panel, "Edit")
    before = server.firebase("Partner").get()
    await use(
        panel, control(panel, "Remove Group"), it := answering(staff(server), False)
    )
    assert (it.question, it.button) == (
        "⚠️ Remove the group `Genshin` and its 2 partners? This can't be undone.",
        "Remove Group",
    )
    assert server.firebase("Partner").get() == before

    await use(panel, control(panel, "Remove Group"), it := answering(staff(server)))
    assert outcome(it) == {
        "content": f"{YES} Group `Genshin` and its 2 partners were removed.",
        "view": None,
    }
    assert list(stored(server, "categories")) == ["HSR"]
    assert stored(server, "partners") == {kept.key: kept.get()}
    removed = server.channels[LOG].sent[-1][1]["embed"]
    assert removed.title == "Group Removed"
    assert [(field.name, field.value) for field in removed.fields] == [
        ("Group Name", "Genshin"),
        ("Partners Removed", "2"),
    ]
    assert look(panel)[3:] == ["**HSR:** `HSR`, 1 partner", "[Edit]", "[Back]"]


async def test_a_stored_text_longer_than_its_box_is_kept_unless_it_is_changed(server):
    name, before = "n" * 150, "b" * 150
    group(server, name, prefix=before, suffix="s")
    panel = await opened(server, settings.GroupsPanel)
    await push(server, panel, "Edit")
    it = await push(server, panel, "Change Text")
    boxes = it.response.send_modal.await_args.args[0].children
    assert [box.default for box in boxes] == [before[:100], "s"]
    await fill(server, panel, "Change Text", before[:100], "t")
    saved = stored(server, "categories")[name]
    assert (saved["prefix"], saved["suffix"]) == (before, "t")
    await fill(server, panel, "Change Name", name[:100])
    assert list(stored(server, "categories")) == [name]
    await fill(server, panel, "Change Name", "short")
    assert list(stored(server, "categories")) == ["short"]


async def test_a_group_deleted_meanwhile_is_not_brought_back(server):
    group(server)
    panel = await opened(server, settings.GroupsPanel)
    await push(server, panel, "Edit")
    server.firebase(f"Partner/categories/{GUILD}").delete()
    gone = f"{NO} That group no longer exists."
    assert told(await fill(server, panel, "Change Name", "New")) == [gone]
    group(server)
    await panel.refresh()
    await push(server, panel, "Edit")
    screen = await designed(server, panel, "Edit Look")
    server.firebase(f"Partner/categories/{GUILD}").delete()
    await write(server, screen, "Edit Text", "Friends")
    await use(screen, control(screen, "Save"), it := staff(server))
    assert stored(server, "categories") is None


# Partners


FIND = ["**Shown:** All", "[Find Partner]"]
PARTNERS_INTRO = (
    "## 🔗 Partners\nThe servers and bots listed on your partner panel, by group."
)
ADDING = ["[Add Partner]", "[Add Many]"]
ROLE = "**Partner Role:** <@&71>"
GIVE_ROLE = "<Select a member to give the partner role>"


async def test_partners_need_a_group_first(server):
    panel = await opened(server, settings.PartnersPanel)
    assert look(panel) == [
        PARTNERS_INTRO,
        "**Group:** None yet. Add one under **Manage Groups** first.",
        "[Back]",
    ]


async def test_the_only_group_is_chosen_and_a_partner_is_added_to_it(server):
    await turned_on(server)
    group(server)
    panel = await opened(server, settings.PartnersPanel)
    assert look(panel) == [
        PARTNERS_INTRO,
        "**Group:** Genshin",
        ROLE,
        "<Select a group>",
        *ADDING,
        GIVE_ROLE,
        "[Back]",
    ]
    it = await fill(server, panel, "Add Partner", " Good ", " https://discord.gg/good ")
    assert told(it) == [f"{YES} Added **Good** to the group `Genshin`."]
    assert server.invites[-1] == (
        "good",
        {"with_counts": "true", "with_expiration": "true"},
    )
    (saved,) = stored(server, "partners").values()
    assert isinstance(saved.pop("created_at"), int)
    assert saved == {
        "name": "Good",
        "invite": "good",
        "member_count": 55,
        "staff_id": MEMBER,
        "category": "Genshin",
    }
    assert look(panel)[9:] == [
        "**Good:** <https://discord.gg/good>, in Genshin",
        "[Remove Partner]",
        "[Back]",
    ]
    server.channels[PANEL].messages[1000].edit.assert_awaited_once()
    added = server.channels[LOG].sent[-1][1]["embed"]
    assert added.title == "Partner Added"
    assert [(field.name, field.value) for field in added.fields] == [
        ("Server Name", "Good"),
        ("Invite Code", "good"),
        ("Group", "Genshin"),
        ("Member Count", "55"),
    ]


async def test_add_partner_checks_the_invite(server):
    group(server)
    panel = await opened(server, settings.PartnersPanel)
    for name, link, refusal in (
        ("Gone", "https://discord.gg/gone", posted.BAD_INVITE),
        (
            "Short",
            "short",
            f"{NO} That invite link expires. Use one that never expires.",
        ),
        ("  ", "good", f"{NO} Type the partner's name."),
    ):
        assert told(await fill(server, panel, "Add Partner", name, link)) == [refusal]
    assert stored(server, "partners") is None
    with patch.dict(INVITES, {"groupchat": (200, {"channel": {"id": "1"}})}):
        it = await fill(server, panel, "Add Partner", "GC", "groupchat")
    assert told(it) == [f"{YES} Added **GC** to the group `Genshin`."]
    (saved,) = stored(server, "partners").values()
    assert (saved["invite"], saved["member_count"]) == ("groupchat", 0)


async def test_add_partner_takes_a_bot_id_without_asking_discord(server):
    await turned_on(server)
    group(server)
    panel = await opened(server, settings.PartnersPanel)
    it = await fill(server, panel, "Add Partner", "Botty", "123456")
    assert told(it) == [f"{YES} Added **Botty** to the group `Genshin`."]
    (saved,) = stored(server, "partners").values()
    assert (saved["invite"], saved["member_count"]) == ("123456", "N/A")
    assert server.invites == []
    assert server.channels[LOG].sent[-1][1]["embed"].title == "Bot Partner Added"
    assert look(panel)[9] == (
        "**Botty:** <https://discord.com/oauth2/authorize?client_id=123456>, in Genshin"
    )


async def test_changing_partners_needs_manage_messages_as_the_old_commands_did(server):
    await turned_on(server)
    group(server)
    add(server, "Alpha", "aaa")
    panel = await opened(server, settings.PartnersPanel)
    needs = [f"{NO} You need the **Manage Messages** permission to use this."]
    limited = {"manage_messages": False}
    assert (
        told(await fill(server, panel, "Add Partner", "Good", "good", **limited))
        == needs
    )
    assert told(await fill(server, panel, "Add Many", "[A](b)", **limited)) == needs
    assert told(await push(server, panel, "Remove Partner", **limited)) == needs
    member = MagicMock(spec=discord.Member, add_roles=AsyncMock())
    select = selects(panel)[1]
    select._values = [member]
    await use(panel, select, it := staff(server, **limited))
    assert told(it) == needs
    member.add_roles.assert_not_awaited()
    assert len(stored(server, "partners")) == 1 and server.invites == []


async def test_add_many_reads_links_and_reports_bad_lines(server):
    await turned_on(server)
    group(server)
    panel = await opened(server, settings.PartnersPanel)
    content = "\n".join(
        [
            "- [One](https://discord.gg/one)",
            "",
            "[Two](https://discord.com/invite/two/)",
            "no link here",
            "[Three](three)",
            f"[{'n' * 101}](long)",
            "[ ](blank)",
            "bad 2",
            "bad 3",
            "bad 4",
            "bad 5",
            "bad 6",
        ]
    )
    it = await fill(server, panel, "Add Many", content)
    assert told(it) == [
        f"{YES} Added 4 partners to the group `Genshin`.\n\n**Skipped Lines**\n"
        "Line 4 isn't written as `[Server Name](invite link)`.\n"
        "Line 7 needs a name.\n"
        "Line 8 isn't written as `[Server Name](invite link)`.\n"
        "Line 9 isn't written as `[Server Name](invite link)`.\n"
        "Line 10 isn't written as `[Server Name](invite link)`.\n"
        "and 2 more."
    ]
    saved = sorted(
        (one["name"], one["invite"], one["member_count"], one["category"])
        for one in stored(server, "partners").values()
    )
    assert saved == [
        ("One", "one", 0, "Genshin"),
        ("Three", "three", 0, "Genshin"),
        ("Two", "two", 0, "Genshin"),
        ("n" * 101, "long", 0, "Genshin"),
    ]
    assert server.invites == []
    logged = server.channels[LOG].sent[-1][1]["embed"]
    assert logged.title == "Partners Mass Added"
    assert [(field.name, field.value) for field in logged.fields] == [
        ("Group", "Genshin"),
        ("Added", "4"),
        ("Skipped Lines", "7"),
    ]
    assert told(await fill(server, panel, "Add Many", "nothing")) == [
        f"{NO} Added 0 partners to the group `Genshin`.\n\n**Skipped Lines**\n"
        "Line 1 isn't written as `[Server Name](invite link)`."
    ]
    assert told(await fill(server, panel, "Add Many", "[Four](four)")) == [
        f"{YES} Added 1 partner to the group `Genshin`."
    ]


async def test_the_menu_shows_one_group_or_all_and_partners_go_to_the_one_shown(server):
    group(server, title="Genshin *Servers*")
    group(server, "HSR")
    add(server, "beta", "bbb")
    add(server, "Alpha", "aaa", "HSR")
    add(server, "Lost", "lll", "Deleted")
    panel = await opened(server, settings.PartnersPanel)
    assert look(panel) == [
        PARTNERS_INTRO,
        "**Group:** All groups",
        "*Select a group to add partners to it.*",
        "<Select a group>",
        *FIND,
        "**Alpha:** <https://discord.gg/aaa>, in HSR",
        "[Remove Partner]",
        "**beta:** <https://discord.gg/bbb>, in Genshin \\*Servers\\*",
        "[Remove Partner]",
        "**Lost:** <https://discord.gg/lll>, in a group that no longer exists, so "
        "it is not on the panel",
        "[Remove Partner]",
        "[Back]",
    ]
    menu = selects(panel)[0]
    assert [
        (option.label, option.value, option.default) for option in menu.options
    ] == [
        ("All Groups", "all", True),
        ("Genshin *Servers*", "0", False),
        ("HSR", "1", False),
    ]
    await choose(server, panel, "1")
    assert look(panel) == [
        PARTNERS_INTRO,
        "**Group:** HSR",
        "<Select a group>",
        *ADDING,
        *FIND,
        "**Alpha:** <https://discord.gg/aaa>, in HSR",
        "[Remove Partner]",
        "[Back]",
    ]
    assert [option.default for option in selects(panel)[0].options] == [
        False,
        False,
        True,
    ]
    await fill(server, panel, "Add Partner", "Botty", "123")
    assert sorted(
        one["name"]
        for one in stored(server, "partners").values()
        if one["category"] == "HSR"
    ) == ["Alpha", "Botty"]
    server.firebase(f"Partner/categories/{GUILD}/HSR").delete()
    assert told(await fill(server, panel, "Add Partner", "Late", "456")) == [
        f"{NO} That group no longer exists."
    ]
    await choose(server, panel, "all")
    assert look(panel)[1].startswith("**Group:** All groups")
    assert look(panel)[-3].startswith("**Lost:** ") and "[Add Partner]" not in look(
        panel
    )


async def test_a_partner_is_removed_after_a_question(server):
    await turned_on(server)
    group(server)
    alpha, beta = add(server, "Alpha *One*", "aaa"), add(server, "Beta", "bbb")
    panel = await opened(server, settings.PartnersPanel)
    await use(
        panel,
        buttons(panel, "Remove Partner")[0],
        it := answering(staff(server), False),
    )
    assert (it.question, it.button) == (
        "⚠️ Remove **Alpha \\*One\\*** from your partners?",
        "Remove Partner",
    )
    assert len(stored(server, "partners")) == 2
    await use(
        panel, buttons(panel, "Remove Partner")[0], it := answering(staff(server))
    )
    assert outcome(it) == {
        "content": f"{YES} **Alpha \\*One\\*** was removed from the partners.",
        "view": None,
    }
    assert stored(server, "partners") == {beta.key: beta.get()}
    removed = server.channels[LOG].sent[-1][1]["embed"]
    assert removed.title == "Partner Removed"
    assert [(field.name, field.value) for field in removed.fields] == [
        ("Server Name", "Alpha *One*"),
        ("Invite Code", "aaa"),
    ]
    server.channels[PANEL].messages[1000].edit.assert_awaited_once()
    assert look(panel)[9:] == [
        "**Beta:** <https://discord.gg/bbb>, in Genshin",
        "[Remove Partner]",
        "[Back]",
    ]

    stale = buttons(panel, "Remove Partner")[0]
    beta.delete()
    await use(panel, stale, it := staff(server))
    assert told(it) == [f"{NO} That partner was already removed."]


async def test_the_partner_role_is_given_to_a_picked_member(server):
    await turned_on(server)
    group(server)
    panel = await opened(server, settings.PartnersPanel)
    role = server.guild.get_role(PARTNER_ROLE)

    async def give(member):
        select = selects(panel)[1]
        select._values = [member]
        await use(panel, select, it := staff(server))
        return told(it)

    member = MagicMock(spec=discord.Member, mention="<@9>", add_roles=AsyncMock())
    assert await give(member) == [f"{YES} <@9> now has <@&71>."]
    member.add_roles.assert_awaited_once_with(role)
    visitor = MagicMock(spec=discord.User, mention="<@9>")
    assert await give(visitor) == [f"{NO} That member isn't in this server."]
    member.add_roles = AsyncMock(
        side_effect=discord.Forbidden(MagicMock(status=403), "secret detail")
    )
    assert await give(member) == [
        f"{NO} I couldn't give <@9> the partner role. Check that they are in this "
        "server and that the role still exists below my highest role."
    ]
    role.managed = True
    assert await give(member) == [pickers.ROLE_MANAGED.format("<@&71>")]
    server.firebase(f"Partner/config/{GUILD}/partner_role").set(5)
    await panel.refresh()
    assert GIVE_ROLE not in look(panel)


# The blacklist


BLACKLIST_INTRO = (
    "## 🚫 Partnership Blacklist\nA blacklisted server can't send a partnership request "
    "here. Staff can still open a thread for it."
)


async def test_blacklist_adds_lists_and_removes(server):
    panel = await opened(server, settings.BlacklistPanel)
    assert look(panel) == [
        BLACKLIST_INTRO,
        "**Blacklisted:** 0 servers",
        "[Add Server]",
        "[Back]",
    ]
    it = await fill(server, panel, "Add Server", "https://discord.gg/good")
    assert told(it) == [f"{YES} **Good** is now blacklisted from partnerships."]
    it = await fill(server, panel, "Add Server", "known")
    assert told(it) == [f"{YES} **Known** is now blacklisted from partnerships."]
    assert stored(server, "Blacklist") == {"900": True, "111": True}
    assert look(panel)[3:] == [
        "**Server 1:** `111`, a server I'm not in",
        "[Remove Server]",
        "**Server 2:** Good \\*Server\\*",
        "[Remove Server]",
        "[Back]",
    ]
    assert told(await fill(server, panel, "Add Server", "gone")) == [posted.BAD_INVITE]

    await turned_on(server)
    assert said(await request(server, "good")) == (
        f"{NO} That server is blacklisted from partnerships here. "
        "If you think this is a mistake, ask the staff of this server.",
        True,
    )
    await use(
        panel, buttons(panel, "Remove Server")[1], it := answering(staff(server), False)
    )
    assert (it.question, it.button) == (
        "⚠️ Remove **Good \\*Server\\*** from the blacklist? It can send partnership"
        " requests again.",
        "Remove Server",
    )
    assert len(stored(server, "Blacklist")) == 2
    await use(panel, buttons(panel, "Remove Server")[1], it := answering(staff(server)))
    assert outcome(it) == {
        "content": f"{YES} **Good \\*Server\\*** was removed from the blacklist.",
        "view": None,
    }
    assert stored(server, "Blacklist") == {"111": True}
    assert said(await request(server, "good")) == (
        f"{YES} Your request is open in <#600>.",
        True,
    )


async def test_blacklist_without_a_server_name(server):
    with patch.dict(INVITES, {"nameless": (200, {"guild": {"id": "902"}})}):
        panel = await opened(server, settings.BlacklistPanel)
        it = await fill(server, panel, "Add Server", "nameless")
    assert told(it) == [f"{YES} That server is now blacklisted from partnerships."]
    assert stored(server, "Blacklist") == {"902": True}


# What Discord takes


def measured(panel):
    """Gives a drawn panel's number of components and characters of text as Discord counts them."""
    parts, text = 0, 0
    waiting = list(panel.to_components())
    while waiting:
        part = waiting.pop()
        parts += 1
        text += len(part.get("content", ""))
        waiting += part.get("components", [])
        waiting += [part["accessory"]] if "accessory" in part else []
    return parts, text


async def every_page(server, panel):
    """Gives the size of each page of a panel, also as it is once it has expired."""
    sizes = []
    for page in range(500):
        panel.page = page
        await panel.refresh()
        if page >= panel.pages:
            break
        json.dumps(panel.to_components())
        sizes.append(measured(panel))
    panel.expired = True
    panel.draw()
    sizes.append(measured(panel))
    panel.expired, panel.page = False, 0
    await panel.refresh()
    return sizes


async def test_every_panel_fits_one_message_with_the_longest_real_data(server):
    long = "W" * 6000
    await turned_on(server, cooldown=315_000_000, manager="72")
    for number in range(60):
        name = f"{number:02}{'_' * 5998}"
        group(server, name, title=long, prefix=long, suffix=long, thumbnail=long)
        for partner_number in range(8):
            add(server, f"*{long}", "c" * 6000, name)
    for number in range(300):
        server.firebase(f"Partner/Blacklist/{GUILD}/{10**19 + number}").set(True)
    server.firebase(f"Partner/config/{GUILD}/embed/header").set({"title": long})

    sizes = {}
    panel = await opened(server)
    sizes["main"] = await every_page(server, panel)
    panel = await opened(server, settings.GroupsPanel)
    sizes["groups"] = await every_page(server, panel)
    await push(server, panel, "Edit")
    sizes["group"] = await every_page(server, panel)
    panel = await opened(server, settings.PartnersPanel)
    sizes["partners"] = await every_page(server, panel)
    await choose(server, panel, "more")
    await choose(server, panel, "3")
    assert panel.chosen.startswith("26")
    sizes["partners of a group"] = await every_page(server, panel)
    await fill(server, panel, "Find Partner", "`W" * 50)
    assert panel.sought == "`W" * 50 and len(panel.entries()) == 2
    await fill(server, panel, "Find Partner", "*w")
    sizes["partners found"] = await every_page(server, panel)
    sizes["posted"] = await every_page(
        server, await opened(server, settings.PostedPanel)
    )
    panel = await opened(server, settings.BlacklistPanel)
    sizes["blacklist"] = await every_page(server, panel)

    assert {name: len(found) - 1 for name, found in sizes.items()} == {
        "main": 1,
        "groups": 8,
        "group": 1,
        "partners": 61,
        "partners of a group": 2,
        "partners found": 2,
        "posted": 1,
        "blacklist": 38,
    }
    largest = {
        name: (max(parts for parts, _ in found), max(text for _, text in found))
        for name, found in sizes.items()
    }
    assert all(parts <= 40 and text <= 4000 for parts, text in largest.values())
    assert largest == {
        "main": (25, 501),
        "groups": (36, 906),
        "group": (12, 454),
        "partners": (36, 1786),
        "partners of a group": (39, 1253),
        "partners found": (39, 1281),
        "posted": (14, 484),
        "blacklist": (36, 596),
    }


async def test_the_group_menu_offers_every_group_a_part_at_a_time(server):
    for number in range(50):
        group(server, f"g{number:02}")
    panel = await opened(server, settings.PartnersPanel)
    seen = []
    for _ in range(3):
        options = selects(panel)[0].options
        assert len(options) <= 25
        assert (options[0].label, options[-1].label) == ("All Groups", "More Groups")
        seen += [option.label for option in options[1:-1]]
        await choose(server, panel, "more")
    assert seen == [f"g{number:02}" for number in range(50)]
    assert selects(panel)[0].options[1].label == "g00"
    await choose(server, panel, "more")
    await choose(server, panel, "2")
    assert panel.chosen == "g25" and look(panel)[1] == "**Group:** g25"


async def test_what_discord_shows_fits_its_limits(server):
    for command in partner.Partner.__cog_app_commands__:
        assert len(command.description) <= 100, command.name
        assert command.description[0].isupper() and "⚠" not in command.description
        for option in command.parameters:
            assert len(option.description) <= 100, (command.name, option.name)
    await turned_on(server)
    group(server)
    add(server, "Alpha", "aaa")
    forms = [posted.PartnershipRequestModal()]
    for kind, labels in (
        (None, ["Change Cooldown"]),
        (settings.GroupsPanel, ["Add Group"]),
        (settings.PartnersPanel, ["Add Partner", "Add Many"]),
        (settings.BlacklistPanel, ["Add Server"]),
    ):
        panel = await opened(server, kind)
        for label in labels:
            it = await push(server, panel, label)
            forms.append(it.response.send_modal.await_args.args[0])
    panel = await opened(server, settings.GroupsPanel)
    await push(server, panel, "Edit")
    for label in ("Change Name", "Change Text"):
        it = await push(server, panel, label)
        forms.append(it.response.send_modal.await_args.args[0])
    assert len(forms) == 8
    for form in forms:
        assert len(form.title) <= 45
        for item in getattr(form, "boxes", form.children):
            name = getattr(item, "named", "") or item.label
            assert 0 < len(name) <= 45 and len(item.placeholder or "") <= 100
            assert ":" not in name
        for item in form.children:
            assert len(getattr(item, "description", None) or "") <= 100


# Requests and threads


@pytest.mark.parametrize("deferred", [False, True])
async def test_an_invite_that_cannot_be_checked_is_logged_and_never_shown(
    server, caplog, deferred
):
    await turned_on(server)
    group(server)

    async def offline(code, **params):
        raise RuntimeError("secret detail")

    with patch.object(posted, "fetch_invite", offline):
        answers = [await request(server, "good")]
        found, call = run(server, "partner_create", "good")
        found.response.is_done.return_value = deferred
        await call
        answers.append(found)
        panel = await opened(server, settings.BlacklistPanel)
        pressed = [await fill(server, panel, "Add Server", "good")]
        panel = await opened(server, settings.PartnersPanel)
        pressed.append(await fill(server, panel, "Add Partner", "Good", "good"))
    assert [said(found) for found in answers] == [(posted.INVITE_UNCHECKED, True)] * 2
    assert [told(it) for it in pressed] == [[posted.INVITE_UNCHECKED]] * 2
    assert caplog.text.count("Partnership invite check failed") == 4
    assert "secret detail" in caplog.text
    assert stored(server, "partners") is None
    assert stored(server, "Blacklist") is None
    server.channels[REQUESTS].create_thread.assert_not_awaited()


async def test_an_invite_to_no_server_is_refused(server):
    await turned_on(server)
    with patch.dict(INVITES, {"groupchat": (200, {"channel": {"id": "1"}})}):
        assert said(await request(server, "groupchat")) == (posted.BAD_INVITE, True)
        found, call = run(server, "partner_create", "groupchat")
        await call
        assert said(found) == (posted.BAD_INVITE, True)
        panel = await opened(server, settings.BlacklistPanel)
        it = await fill(server, panel, "Add Server", "groupchat")
        assert told(it) == [posted.BAD_INVITE]
    server.channels[REQUESTS].create_thread.assert_not_awaited()


async def test_requests_need_setup_and_a_request_channel(server):
    not_set_up = (
        f"{NO} The partnership system isn't set up in this server yet. "
        "An admin can turn it on with /partner settings."
    )
    assert said(await request(server, "good")) == (not_set_up, True)
    found, call = run(server, "partner_create", "good")
    await call
    assert said(found) == (not_set_up, True)
    await turned_on(server)
    requests = server.channels.pop(REQUESTS)
    gone = (
        f"{NO} The request channel no longer exists. "
        "An admin can select a new one with /partner settings."
    )
    assert said(await request(server, "good")) == (gone, True)
    found, call = run(server, "partner_create", "good")
    await call
    assert said(found) == (gone, True)
    requests.create_thread.assert_not_awaited()
    assert server.invites == []


async def request(server, link, member=MEMBER):
    modal = posted.PartnershipRequestModal()
    modal.invite_link._value = link
    found = interaction(server, member)
    await modal.on_submit(found)
    return found


async def test_request_opens_a_private_thread(server):
    await turned_on(server, 3600, "72")
    found = await request(server, "https://discord.gg/good")
    created = server.channels[REQUESTS].create_thread
    assert created.await_args.kwargs == {
        "name": "🟡 Good",
        "type": discord.ChannelType.private_thread,
    }
    thread_opened = created.return_value
    thread_opened.add_user.assert_awaited_once_with(found.user)
    first = thread_opened.send.await_args.kwargs
    assert first["content"] == "<@&72> https://discord.gg/good"
    embed = first["embed"]
    assert (embed.title, embed.color.value) == ("New Partnership Request", 0xFEE75C)
    assert [(field.name, field.value) for field in embed.fields] == [
        ("Server ID", "900"),
        ("Server Name", "Good"),
        ("Members", "55"),
        ("Permanent Server Invite", f"{YES} Yes"),
        ("Requester ID", str(MEMBER)),
        ("Requester Mention", f"<@{MEMBER}>"),
    ]
    assert embed.footer.text == "Status: 🟡 Pending"
    assert embed.thumbnail.url == "https://cdn.discordapp.com/icons/900/abc.png"
    assert embed.description == (
        f"{REPLY} *Staff: set the status with /partner status.*\n"
        f"{REPLY} *Staff: add the partner to the panel with /partner settings.*\n"
        f"{REPLY} *Anyone here: bring more people in with /partner invite.*"
    )
    assert said(found) == (f"{YES} Your request is open in <#600>.", True)
    log = server.channels[LOG].sent[-1][1]
    assert log["embed"].title == "New Partnership Request (Good)"
    assert log["view"].children[0].url == "jump/600"
    assert log["view"].children[0].label == "Open Thread"

    with patch.object(posted, "soon", lambda seconds: f"in {round(seconds)}s"):
        again = await request(server, "https://discord.gg/good")
    assert said(again) == (
        f"{NO} You can send another request in 3600s.",
        True,
    )
    again = await request(server, "https://discord.gg/good")
    assert re.fullmatch(
        rf"{NO} You can send another request <t:\d+:R>\.", said(again)[0]
    )
    assert created.await_count == 1
    assert isinstance(stored(server, "Cooldown")[str(MEMBER)], float)


async def test_request_refuses_bad_blacklisted_and_known_servers(server):
    await turned_on(server)
    assert said(await request(server, "gone")) == (posted.BAD_INVITE, True)
    server.firebase(f"Partner/Blacklist/{GUILD}/900").set(True)
    assert said(await request(server, "good")) == (
        f"{NO} That server is blacklisted from partnerships here. "
        "If you think this is a mistake, ask the staff of this server.",
        True,
    )
    assert said(await request(server, "known")) == (
        f"{NO} That server already has a partnership thread, <#500>.",
        True,
    )
    server.channels[REQUESTS].create_thread.assert_not_awaited()
    assert stored(server, "Cooldown") is None


async def test_request_without_a_manager_role_or_icon(server):
    await turned_on(server)
    await request(server, "https://discord.gg/short")
    first = server.channels[REQUESTS].create_thread.return_value.send.await_args.kwargs
    assert first["content"] == " https://discord.gg/short"
    assert first["embed"].thumbnail.url == posted.NO_ICON
    assert first["embed"].fields[2].value == "Unknown"
    assert first["embed"].fields[3].value == f"{NO} No"


async def test_staff_create_skips_the_blacklist(server):
    await turned_on(server)
    server.firebase(f"Partner/Blacklist/{GUILD}/900").set(True)
    found, call = run(server, "partner_create", "https://discord.gg/good")
    await call
    thread_opened = server.channels[REQUESTS].create_thread.return_value
    thread_opened.add_user.assert_not_awaited()
    first = thread_opened.send.await_args.kwargs
    assert first["content"] == "https://discord.gg/good"
    assert first["embed"].title == "Partnership Thread (Started by Staff)"
    assert [field.name for field in first["embed"].fields][4:] == [
        "Staff ID",
        "Staff Mention",
    ]
    assert first["embed"].thumbnail.url is None
    assert server.invites[-1] == ("good", {"with_counts": "true"})
    assert said(found) == (
        f"{YES} Thread created in <#600>. Use /partner invite there to "
        "invite the server's representatives.",
        True,
    )
    assert server.channels[LOG].sent[-1][1]["embed"].title == (
        "Partnership Thread Created by Staff (Good)"
    )

    found, call = run(server, "partner_create", "https://discord.gg/known")
    await call
    assert said(found) == (
        f"{NO} That server already has a partnership thread, <#500>.",
        True,
    )


@pytest.mark.parametrize(
    "status, name, colour",
    [("accepted", "🟡 Good", 0x57F287), ("blacklisted", "🟢🔴 Good ", 0x000000)],
)
async def test_status_renames_the_thread_and_recolours_its_embed(
    server, status, name, colour
):
    await turned_on(server)
    found, call = run(server, "partner_status", status, "because")
    thread_opened = thread(600, "900")
    found.channel = MagicMock(spec=discord.Thread)
    found.channel.name = name
    found.channel.history = thread_opened.history
    found.channel.edit = AsyncMock()
    await call
    emoji = partner.STATUSES[status][0]
    found.channel.edit.assert_awaited_once_with(name=f"{emoji} Good")
    embed = thread_opened.first.edit.await_args.kwargs["embed"]
    assert embed.color.value == colour
    assert (
        embed.footer.text == f"Status: {emoji} {status.capitalize()}, Reason: because"
    )
    found.response.defer.assert_awaited_once_with(ephemeral=True)
    assert said(found) == (
        f"{YES} Status set to {emoji} {status.capitalize()}.",
        True,
    )
    assert (
        server.channels[LOG].sent[-1][1]["embed"].title
        == f"Partner Status Updated {emoji}"
    )
    assert stored(server, "Blacklist") is None


async def test_status_and_invite_only_work_in_threads(server):
    found, call = run(server, "partner_status", "accepted")
    await call
    assert said(found) == (f"{NO} Use this inside a partnership thread.", True)
    found, call = run(server, "partner_invite", MagicMock())
    await call
    assert said(found) == (partner.THREAD_ONLY, True)


async def test_invite_adds_a_member_to_the_thread(server):
    guest = MagicMock()
    guest.mention = "<@9>"
    found, call = run(server, "partner_invite", guest)
    found.channel = MagicMock(spec=discord.Thread)
    found.channel.add_user = AsyncMock()
    await call
    found.channel.add_user.assert_awaited_once_with(guest)
    assert said(found) == (f"{YES} <@9> was added to this thread.", True)

    found, call = run(server, "partner_invite", guest)
    found.channel = MagicMock(spec=discord.Thread)
    found.channel.add_user = AsyncMock(side_effect=RuntimeError)
    await call
    assert said(found) == (
        f"{NO} I couldn't add <@9>. Check that they are in this server "
        "and that I can manage this thread.",
        True,
    )


# The listener


async def test_firebase_changes_queue_each_server_they_touch(server):
    server.bot.loop = asyncio.get_running_loop()
    listener = partner.PartnershipFirebaseListener(server.bot)
    for path, data in (
        ("/", {"5": {}, "x": {}, "6": {}}),
        ("/", None),
        ("/7", {}),
        ("/8/abc/name", "new"),
    ):
        event = MagicMock()
        event.path, event.data = path, data
        listener.changed(event)
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    queued = []
    while not listener.update_queue.empty():
        queued.append(listener.update_queue.get_nowait())
    assert queued == [5, 6, 7, 8]


async def test_listener_updates_a_changed_server_once(server):
    listener = partner.PartnershipFirebaseListener(server.bot)
    listener._execute_panel_update = AsyncMock()
    for guild in (GUILD, 5, GUILD):
        listener.update_queue.put_nowait(guild)
    with patch.object(partner.asyncio, "wait_for", wraps=asyncio.wait_for) as wait_for:
        task = asyncio.create_task(listener._process_updates())
        while not listener._execute_panel_update.await_count == 2:
            await asyncio.sleep(0.05)
        task.cancel()
    assert wait_for.call_args.kwargs == {"timeout": 2.0}
    assert [call.args for call in listener._execute_panel_update.await_args_list] == [
        (GUILD,),
        (5,),
    ]


async def test_listener_skips_servers_without_a_panel(server):
    listener = partner.PartnershipFirebaseListener(server.bot)
    await listener._execute_panel_update(GUILD)
    await turned_on(server)
    await listener._execute_panel_update(GUILD)
    assert server.channels[PANEL].messages[1000].edit.await_count == 1


async def test_the_listener_shows_what_the_panel_saved(server):
    """The listener is the unchanged code that reads what the settings panel writes."""
    await turned_on(server)
    listener = partner.PartnershipFirebaseListener(server.bot)
    panel = await opened(server, settings.GroupsPanel)
    await fill(server, panel, "Add Group", "Genshin", "Genshin Servers")
    panel = await opened(server, settings.PartnersPanel)
    await fill(server, panel, "Add Partner", "Good", "good")
    await listener._execute_panel_update(GUILD)
    embeds = server.channels[PANEL].messages[1000].edit.await_args.kwargs["embeds"]
    assert [embed.title for embed in embeds] == [
        "Server Partner List",
        "Genshin Servers",
        "Instructions",
    ]
    assert embeds[1].fields[0].value == "- [Good](https://discord.gg/good) "


async def test_one_server_never_touches_another(server):
    other = {
        "config": {"enabled": True},
        "partners": {"a": {"name": "Alpha", "invite": "aaa", "category": "Genshin"}},
        "categories": {"Genshin": {"title": "G"}},
        "panels": {"message_ids": [1], "channel_id": 2},
        "Cooldown": {str(MEMBER): 5},
        "Blacklist": {"900": True},
    }
    for name, value in other.items():
        server.firebase(f"Partner/{name}/88").set(value)
    panel = await opened(server)
    for number, chosen in enumerate((REQUESTS, PANEL, LOG, PARTNER_ROLE)):
        await pick(server, panel, number, chosen)
    await push(server, panel, "Turn On")
    await fill(server, panel, "Change Cooldown", "1h")
    await request(server, "https://discord.gg/good")
    assert list(stored(server, "Cooldown")) == [str(MEMBER)]
    groups = await opened(server, settings.GroupsPanel)
    await fill(server, groups, "Add Group", "Genshin", "")
    await fill(server, groups, "Change Name", "Genshin2")
    await fill(server, groups, "Change Text", "a", "b")
    partners = await opened(server, settings.PartnersPanel)
    await fill(server, partners, "Add Partner", "Alpha", "123")
    await fill(server, partners, "Add Many", "[Beta](bbb)")
    await use(partners, control(partners, "Remove Partner"), answering(staff(server)))
    blacklist = await opened(server, settings.BlacklistPanel)
    await fill(server, blacklist, "Add Server", "good")
    await use(blacklist, control(blacklist, "Remove Server"), answering(staff(server)))
    await use(groups, control(groups, "Remove Group"), answering(staff(server)))
    await use(panel, control(panel, "Turn Off"), answering(staff(server)))
    assert sorted(server.firebase("Partner/Cooldown").get()) == [str(GUILD), "88"]
    assert server.firebase(f"Partner/config/{GUILD}").get() is None
    for name, value in other.items():
        assert server.firebase(f"Partner/{name}/88").get() == value


async def test_only_the_keys_the_old_commands_wrote_are_stored(server):
    panel = await opened(server)
    for number, chosen in enumerate((REQUESTS, PANEL, LOG, PARTNER_ROLE, MANAGER_ROLE)):
        await pick(server, panel, number, chosen)
    await push(server, panel, "Turn On")
    groups = await opened(server, settings.GroupsPanel)
    await fill(server, groups, "Add Group", "Genshin", "")
    screen = await designed(server, groups, "Edit Look")
    await write(server, screen, "Edit Images", "https://cdn/thumb.png")
    await use(screen, control(screen, "Save"), staff(server))
    partners = await opened(server, settings.PartnersPanel)
    await fill(server, partners, "Add Partner", "Good", "good")
    await fill(server, partners, "Add Many", "[Beta](bbb)")
    listing = await opened(server, settings.PostedPanel)
    for label in ("Edit Header", "Edit Footer"):
        screen = await designed(server, listing, label)
        await write(server, screen, "Edit Text", "Title", "Text")
        await write(
            server, screen, "Edit Images", "https://cdn/t.png", "https://cdn/i.png"
        )
        await use(screen, control(screen, "Save"), staff(server))
    blacklist = await opened(server, settings.BlacklistPanel)
    await fill(server, blacklist, "Add Server", "good")
    await request(server, "https://discord.gg/known2")

    def shape(value):
        if isinstance(value, dict):
            return {key: shape(item) for key, item in value.items()}
        if isinstance(value, list):
            return [shape(item) for item in value]
        return type(value).__name__

    section = dict.fromkeys(("title", "description", "thumbnail", "image"), "str")
    partner_shape = {
        "name": "str",
        "invite": "str",
        "member_count": "int",
        "staff_id": "int",
        "created_at": "int",
        "category": "str",
    }
    found = shape(server.firebase("Partner").get())
    found["partners"][str(GUILD)] = sorted(
        found["partners"][str(GUILD)].values(), key=str
    )
    assert found == {
        "config": {
            str(GUILD): {
                "log_channel": "int",
                "partner_role": "int",
                "request_channel": "int",
                "panel_channel": "int",
                "user_cooldown": "int",
                "partner_manager_role_id": "str",
                "enabled": "bool",
                "embed": {"header": section, "footer": section},
            }
        },
        "panels": {str(GUILD): {"message_ids": ["int"], "channel_id": "int"}},
        "categories": {
            str(GUILD): {
                "Genshin": {
                    "title": "str",
                    "color": "str",
                    "prefix": "str",
                    "suffix": "str",
                    "thumbnail": "str",
                    "created_at": "float",
                }
            }
        },
        "partners": {str(GUILD): [partner_shape, partner_shape]},
        "Blacklist": {str(GUILD): {"900": "bool"}},
    }


async def test_turn_off_names_and_logs_what_is_stored_when_it_is_pressed(server):
    await turned_on(server)
    panel = await opened(server)
    assert opens("0 groups", "0 partners", "In <#2>, 1 message.", "0 servers")[
        1
    ] in look(panel)
    group(server)
    add(server, "Alpha", "aaa")
    add(server, "Beta", "bbb")
    await use(panel, control(panel, "Turn Off"), it := answering(staff(server)))
    assert it.question == (
        "⚠️ Turn off the partnership system? This deletes the panel, the settings, "
        "1 group and 2 partners. Partnership threads and the blacklist are kept."
    )
    assert outcome(it) == {"content": f"{YES} Partnerships turned off.", "view": None}
    logged = server.channels[LOG].sent[-1][1]["embed"]
    assert logged.fields[0].value == "The panel, the settings, 1 group and 2 partners"
    assert server.firebase("Partner").get() is None


async def test_turn_off_deletes_nothing_once_partnerships_are_off(server):
    await turned_on(server)
    panel = await opened(server)
    for name in ("config", "panels"):
        server.firebase(f"Partner/{name}/{GUILD}").delete()
    group(server)
    add(server, "Alpha", "aaa")
    kept = server.firebase("Partner").get()
    off = f"{NO} Partnerships are already turned off in this server."
    await use(panel, control(panel, "Turn Off"), it := answering(staff(server)))
    assert told(it) == [off] and it.followup.send.await_count == 1
    assert server.firebase("Partner").get() == kept
    assert look(panel)[:14] == lines("off", *NOT_SET)

    await turned_on(server)
    await panel.refresh()
    it = answering(staff(server))
    asked = it.followup.send.side_effect

    async def turned_off_meanwhile(text=None, **more):
        server.firebase(f"Partner/config/{GUILD}").delete()
        return await asked(text, **more)

    it.followup.send = AsyncMock(side_effect=turned_off_meanwhile)
    kept = {**kept, "panels": server.firebase("Partner/panels").get()}
    sent = len(server.channels[LOG].sent)
    await use(panel, control(panel, "Turn Off"), it)
    assert it.question.startswith("⚠️ Turn off the partnership system?")
    assert outcome(it) == {"content": off, "view": None}
    assert server.firebase("Partner").get() == kept
    assert len(server.channels[LOG].sent) == sent
    server.channels[PANEL].messages[1001].delete.assert_not_awaited()


async def test_remove_group_counts_the_partners_stored_when_it_is_pressed(server):
    group(server)
    panel = await opened(server, settings.GroupsPanel)
    await push(server, panel, "Edit")
    assert "**Partners:** 0 partners" in look(panel)
    add(server, "Alpha", "aaa")
    add(server, "Beta", "bbb")
    add(server, "Other", "ooo", "HSR")
    await use(
        panel, buttons(panel, "Remove Group")[0], it := answering(staff(server), False)
    )
    assert it.question == (
        "⚠️ Remove the group `Genshin` and its 2 partners? This can't be undone."
    )
    assert len(stored(server, "partners")) == 3
    await use(panel, buttons(panel, "Remove Group")[0], it := answering(staff(server)))
    assert outcome(it)["content"] == (
        f"{YES} Group `Genshin` and its 2 partners were removed."
    )
    assert [one["name"] for one in stored(server, "partners").values()] == ["Other"]


async def test_a_new_panel_channel_wins_over_an_update_of_the_old_panel(server):
    await turned_on(server)
    panel = await opened(server)
    sending, release = asyncio.Event(), asyncio.Event()
    spare, old = server.channels[SPARE], server.channels[PANEL]
    send, fetch = spare.send, old.fetch_message

    async def slow_send(*args, **options):
        sending.set()
        await release.wait()
        return await send(*args, **options)

    async def fetch_then_release(message_id):
        message = await fetch(message_id)
        release.set()
        await asyncio.sleep(0.01)
        return message

    spare.send, old.fetch_message = slow_send, fetch_then_release
    change = asyncio.create_task(pick(server, panel, 1, SPARE))
    await sending.wait()
    assert stored(server, "config")["panel_channel"] == PANEL
    await partner.PartnershipFirebaseListener(server.bot)._execute_panel_update(GUILD)
    await change
    old.messages[1000].edit.assert_awaited_once()
    assert stored(server, "config")["panel_channel"] == SPARE
    assert stored(server, "panels") == {"message_ids": [1000], "channel_id": SPARE}
    assert len(spare.sent) == 1

    await partner.PartnershipFirebaseListener(server.bot)._execute_panel_update(GUILD)
    spare.messages[1000].edit.assert_awaited_once()
    old.messages[1000].edit.assert_awaited_once()


async def test_a_panel_channel_i_cannot_post_in_is_still_saved_and_named(
    server, caplog
):
    await turned_on(server)
    panel = await opened(server)
    server.channels[SPARE].send = AsyncMock(side_effect=RuntimeError("closed"))
    it = await pick(server, panel, 1, SPARE)
    assert told(it) == [settings.COULD_NOT_POST.format("<#4>")]
    assert stored(server, "config")["panel_channel"] == SPARE
    assert stored(server, "panels") == {"message_id": 1000, "channel_id": PANEL}
    assert "could not post" in caplog.text


@pytest.fixture
def on_loop(monkeypatch):
    """Lists every Firebase call under Partner that runs on the event loop's thread."""
    found, loop = [], threading.current_thread()
    for name in ("get", "set", "update", "delete"):

        def traced(self, *args, _real=getattr(conftest.Ref, name), _name=name):
            if self.path.startswith("Partner") and threading.current_thread() is loop:
                found.append(f"{_name} {self.path}")
            return _real(self, *args)

        monkeypatch.setattr(conftest.Ref, name, traced)
    return found


async def test_no_firebase_call_runs_on_the_event_loop(server, on_loop):
    await turned_on(server)
    group(server)
    add(server, "Alpha", "aaa")
    on_loop.clear()

    panel = await opened(server)
    await pick(server, panel, 2, SPARE)
    await pick(server, panel, 1, SPARE)
    await fill(server, panel, "Change Cooldown", "1h")
    groups = await opened(server, settings.GroupsPanel)
    await push(server, groups, "Edit")
    await fill(server, groups, "Change Text", "*", "")
    await fill(server, groups, "Change Name", "Hoyo")
    partners = await opened(server, settings.PartnersPanel)
    await fill(server, partners, "Add Partner", "Good", "https://discord.gg/good")
    await fill(server, partners, "Add Many", "[One](one)\n[Two](two)")
    await use(
        partners, buttons(partners, "Remove Partner")[0], answering(staff(server))
    )
    panels_panel = await opened(server, settings.PostedPanel)
    await push(server, panels_panel, "Send Panel")
    await push(server, panels_panel, "Update Now")
    screen = await designed(server, panels_panel, "Edit Header")
    await write(server, screen, "Edit Text", "New", "x")
    await use(screen, control(screen, "Save"), staff(server))
    blacklist = await opened(server, settings.BlacklistPanel)
    await fill(server, blacklist, "Add Server", "known")
    await use(
        blacklist, buttons(blacklist, "Remove Server")[0], answering(staff(server))
    )
    await partner.PartnershipFirebaseListener(server.bot)._execute_panel_update(GUILD)
    assert said(await request(server, "good"))[0].startswith(YES)
    found, create = run(server, "partner_create", "good")
    await create
    assert said(found)[0].startswith(YES)
    await use(groups, buttons(groups, "Remove Group")[0], answering(staff(server)))
    await use(panel, control(panel, "Turn Off"), answering(staff(server)))
    await panel.refresh()
    for number, chosen in enumerate((REQUESTS, PANEL, LOG)):
        await pick(server, panel, number, chosen)
    await pick(server, panel, 3, PARTNER_ROLE)
    await use(panel, control(panel, "Turn On"), staff(server))
    assert on_loop == []
    assert stored(server, "config")["enabled"] is True


def members(*names):
    """Gives partners with these names in the order the panel lists them."""
    return [
        {"name": name, "invite": "abcdefgh"} for name in sorted(names, key=str.lower)
    ]


def field_of(*names):
    """Gives the field value the panel has always written for these partners."""
    return "\n".join(f"- [{name}](https://discord.gg/abcdefgh) " for name in names)


DASH = {"prefix": "-", "suffix": ""}


def test_fields_that_showed_every_partner_before_are_written_as_they_were():
    long = [f"{letter}{number} {'n' * 300}" for letter in "ABCD" for number in "012"]
    assert posted.letter_fields(members(*long, "École", "Zeta"), DASH) == [
        ("A - A", field_of(*long[0:3])),
        ("B - B", field_of(*long[3:6])),
        ("C - C", field_of(*long[6:9])),
        ("D - D", field_of(*long[9:12])),
        ("E - Z", field_of("Zeta", "École")),
    ]
    assert [len(field_of(*long[start : start + 3])) for start in (0, 3, 6, 9)] == [
        1013
    ] * 4
    odd = members("_under", "apple", "Banana", "原神 Hub", "🌸 Sakura")
    assert posted.letter_fields(odd, DASH) == [
        ("A - Z", field_of("_under", "apple", "Banana", "原神 Hub", "🌸 Sakura"))
    ]
    assert posted.letter_fields(members("Mid"), {}) == [
        ("A - Z", " [Mid](https://discord.gg/abcdefgh) ")
    ]
    assert posted.letter_fields([], DASH) == []


def test_a_letter_that_fills_more_than_one_field_keeps_every_partner():
    same = [f"Alpha Server {number:02}" for number in range(30)]
    assert posted.letter_fields(members(*same), DASH) == [
        ("A - A", field_of(*same[:20])),
        ("A - Z", field_of(*same[20:])),
    ]
    three = [
        f"{letter}{letter.lower()} Server {number:02}"
        for letter in "ABC"
        for number in range(20)
    ]
    found = posted.letter_fields(members(*three), DASH)
    assert [name for name, _ in found] == ["A - B", "B - C", "C - Z"]
    assert "\n".join(value for _, value in found) == field_of(*three)
    assert all(len(value) <= 1024 for _, value in found)


def test_names_that_start_with_a_digit_or_a_sign_are_listed_first():
    assert posted.letter_fields(members("101 Gaming", "7 Seas", "Apple"), DASH) == [
        ("# - Z", field_of("101 Gaming", "7 Seas", "Apple"))
    ]
    assert posted.letter_fields(members("101 Gaming", "!now"), DASH) == [
        ("# - Z", field_of("!now", "101 Gaming"))
    ]
    digits = [f"{number:02} {'n' * 300}" for number in range(4)]
    found = posted.letter_fields(members(*digits, "Apple", "Zeta"), DASH)
    assert found == [
        ("# - #", field_of(*digits[:3])),
        ("# - Z", field_of(digits[3], "Apple", "Zeta")),
    ]


async def test_a_big_group_is_split_into_embeds_discord_takes(server):
    await turned_on(server)
    group(server, title="T" * 256)
    names = [f"{chr(65 + number % 26)}{number:03} {'n' * 80}" for number in range(400)]
    for name in names:
        add(server, name, "c" * 20)
    embeds = await posted._build_panel_embeds(GUILD)
    listed = embeds[1:-1]
    assert len(listed) > 1 and {embed.title for embed in listed} == {"T" * 256}
    assert all(len(embed) <= 6000 and len(embed.fields) <= 25 for embed in embeds)
    lines = [
        line
        for embed in listed
        for field in embed.fields
        for line in field.value.split("\n")
    ]
    assert lines == [
        f"- [{name}](https://discord.gg/{'c' * 20}) "
        for name in sorted(names, key=str.lower)
    ]
    messages = posted._group_embeds_by_message_limit(embeds)
    assert [embed for message in messages for embed in message] == embeds
    assert all(
        len(message) <= 10 and sum(len(embed) for embed in message) <= 6000
        for message in messages
    )


async def test_a_group_that_fitted_one_embed_is_still_one_embed(server):
    await turned_on(server)
    group(server, thumbnail="https://cdn/t.png")
    names = [f"{chr(65 + number)} {'n' * 150}" for number in range(26)]
    for name in names:
        add(server, name, "abcdefgh")
    _, listed, _ = await posted._build_panel_embeds(GUILD)
    assert (listed.title, listed.thumbnail.url) == ("Genshin", "https://cdn/t.png")
    assert [(field.name, field.value, field.inline) for field in listed.fields] == [
        ("A - E", field_of(*names[0:5]), False),
        ("F - J", field_of(*names[5:10]), False),
        ("K - O", field_of(*names[10:15]), False),
        ("P - T", field_of(*names[15:20]), False),
        ("U - Y", field_of(*names[20:25]), False),
        ("Z - Z", field_of(names[25]), False),
    ]
    assert len(listed) == 4893


async def test_a_partner_without_a_name_or_an_invite_is_left_off_the_panel(server):
    await turned_on(server)
    group(server)
    add(server, "Alpha", "aaa")
    add(server, "", "bbb")
    add(server, "Gamma", "")
    server.firebase(f"Partner/partners/{GUILD}").push({"category": "Genshin"})
    _, listed, _ = await posted._build_panel_embeds(GUILD)
    assert [(field.name, field.value) for field in listed.fields] == [
        (
            "A - Z",
            "- [Alpha](https://discord.gg/aaa) \n- [Gamma](https://discord.gg/) ",
        )
    ]
    assert await posted._update_panel(GUILD, server.bot) == (
        f"{YES} Panel updated (1 message)."
    )
    panel = await opened(server, settings.PartnersPanel)
    assert len(buttons(panel, "Remove Partner")) == 4


async def test_groups_named_with_numbers_come_back_as_a_list_and_still_open(server):
    await turned_on(server)
    for name in ("0", "1", "2"):
        group(server, name, title=f"Group {name}")
    add(server, "Alpha", "aaa", "1")
    as_list = [stored(server, "categories")[name] for name in ("0", "1", "2")]
    assert posted.keyed(as_list) == stored(server, "categories")
    assert posted.keyed([None, as_list[1]]) == {"1": as_list[1]}
    assert posted.keyed(None) == {} and posted.keyed({"a": 1}) == {"a": 1}
    real = posted.read

    async def read(name, guild_id):
        return as_list if name == "categories" else await real(name, guild_id)

    with patch.object(posted, "read", read), patch.object(settings, "read", read):
        assert "**Groups:** 3 groups" in look(await opened(server))
        panel = await opened(server, settings.GroupsPanel)
        assert [line for line in look(panel) if line.startswith("**Group ")] == [
            "**Group 0:** `0`, 0 partners",
            "**Group 1:** `1`, 1 partner",
            "**Group 2:** `2`, 0 partners",
        ]
        panel = await opened(server, settings.PartnersPanel)
        assert "**Alpha:** <https://discord.gg/aaa>, in Group 1" in look(panel)
        embeds = await posted._build_panel_embeds(GUILD)
    assert [embed.title for embed in embeds[1:-1]] == ["Group 1"]


async def test_a_header_without_a_panel_channel_names_no_channel(server):
    server.firebase(f"Partner/config/{GUILD}/embed/header").set({"title": "Partners"})
    panel = await opened(server, settings.PostedPanel)
    assert look(panel)[1:3] == [
        "**Posted Panel:** Not sent yet.",
        "***Send Panel** needs a panel channel. Select one in /partner settings"
        " first. A panel sent before stays where it is and no longer updates.*",
    ]
    assert "None" not in "".join(look(panel))
    assert told(await push(server, panel, "Send Panel")) == [
        f"{NO} The panel channel is not set or no longer exists. Select one in "
        "/partner settings."
    ]


async def test_the_panel_and_log_channel_can_be_announcement_channels(server):
    panel = await opened(server)
    kinds = [set(select.channel_types) for select in selects(panel)[:3]]
    text, news = discord.ChannelType.text, discord.ChannelType.news
    assert kinds == [{text}, {text, news}, {text, news}]


async def test_the_add_forms_do_not_open_without_manage_messages(server):
    await turned_on(server)
    group(server)
    panel = await opened(server, settings.PartnersPanel)
    for label in ("Add Partner", "Add Many"):
        it = await push(server, panel, label, manage_messages=False)
        assert said(it) == (
            f"{NO} You need the **Manage Messages** permission to use this.",
            True,
        )
        it.response.send_modal.assert_not_awaited()
        it = await push(server, panel, label)
        it.response.send_modal.assert_awaited_once()
    many = it.response.send_modal.await_args.args[0].boxes
    assert [box.max_length for box in many] == [None]
    it = await push(server, panel, "Add Partner")
    boxes = it.response.send_modal.await_args.args[0].boxes
    assert [box.max_length for box in boxes] == [None, None]
    long = "N" * 4000
    sent = await fill(server, panel, "Add Partner", long, "123456")
    assert told(sent) == [f"{YES} Added **{'N' * 39}…** to the group `Genshin`."]
    (saved,) = stored(server, "partners").values()
    assert saved["name"] == long
    _, listed, _ = await posted._build_panel_embeds(GUILD)
    assert len(listed.fields[0].value) == 1023 and "N…](" in listed.fields[0].value


async def test_a_blacklisted_server_i_am_not_in_is_named_by_its_id(server):
    server.firebase(f"Partner/Blacklist/{GUILD}/111").set(True)
    panel = await opened(server, settings.BlacklistPanel)
    await use(panel, buttons(panel, "Remove Server")[0], it := answering(staff(server)))
    assert it.question == (
        "⚠️ Remove the server with the ID `111` from the blacklist? It can send "
        "partnership requests again."
    )
    assert outcome(it)["content"] == (
        f"{YES} The server with the ID `111` was removed from the blacklist."
    )
    assert stored(server, "Blacklist") is None


async def test_find_partner_shows_the_partners_with_a_name_or_an_invite(server):
    group(server)
    group(server, "HSR")
    for number in range(20):
        add(server, f"Server {number:02}", f"code{number:02}")
    add(server, "Needle `One`", "zzz", "HSR")
    add(server, "Other", "NEEDLEcode")
    panel = await opened(server, settings.PartnersPanel)
    assert len(buttons(panel, "Remove Partner")) < 22
    await push(server, panel, panels.NEXT_EMOJI)
    assert panel.page == 1 and not buttons(panel, "Find Partner")
    await push(server, panel, panels.PREVIOUS_EMOJI)
    it = await push(server, panel, "Find Partner")
    form = it.response.send_modal.await_args.args[0]
    assert (form.title, [box.default for box in form.boxes]) == (
        "Find Partner",
        [None],
    )
    await typed(form, " needle ").on_submit(staff(server))
    assert panel.page == 0
    assert look(panel)[4:] == [
        "**Shown:** With `needle` in the name or invite",
        "[Find Partner]",
        "**Needle \\`One\\`:** <https://discord.gg/zzz>, in HSR",
        "[Remove Partner]",
        "**Other:** <https://discord.gg/NEEDLEcode>, in Genshin",
        "[Remove Partner]",
        "[Back]",
    ]
    await choose(server, panel, "0")
    assert [line for line in look(panel) if line.startswith("**Other")] and not [
        line for line in look(panel) if line.startswith("**Needle")
    ]
    await fill(server, panel, "Find Partner", "no`thing")
    assert look(panel)[-3:] == [
        "**Shown:** With `no'thing` in the name or invite",
        "[Find Partner]",
        "[Back]",
    ]
    it = await push(server, panel, "Find Partner")
    form = it.response.send_modal.await_args.args[0]
    assert [(box.default, box.required) for box in form.boxes] == [("no`thing", False)]
    await typed(form, "").on_submit(staff(server))
    assert len(buttons(panel, "Remove Partner")) > 2
    assert FIND[0] in look(panel)


async def test_an_update_that_lost_to_a_newer_one_deletes_what_it_sent(server):
    await turned_on(server)
    old = server.channels[PANEL]
    server.firebase(f"Partner/panels/{GUILD}").set(
        {"message_ids": [1000, 2000, 2001], "channel_id": PANEL}
    )
    built = await posted._build_panel_embeds(GUILD)
    three = [[built[0]], [built[0]], [built[1]]]
    send = old.send

    async def send_after_a_newer_update(*args, **options):
        message = await send(*args, **options)
        if len(old.sent) == 3:
            server.firebase(f"Partner/panels/{GUILD}").set(
                {"message_ids": [1000, message.id], "channel_id": PANEL}
            )
        return message

    old.send = send_after_a_newer_update
    with patch.object(posted, "_group_embeds_by_message_limit", return_value=three):
        assert await posted._update_panel(GUILD, server.bot) == (
            f"{YES} Panel updated (3 messages)."
        )
    assert stored(server, "panels") == {"message_ids": [1000, 1002], "channel_id": 2}
    old.messages[1001].delete.assert_awaited_once()
    old.messages[1002].delete.assert_not_awaited()
    old.messages[1000].delete.assert_not_awaited()

    server.firebase(f"Partner/panels/{GUILD}").set(
        {"message_ids": [3000], "channel_id": PANEL}
    )

    async def send_after_turn_off(*args, **options):
        server.firebase(f"Partner/panels/{GUILD}").delete()
        return await send(*args, **options)

    old.send = send_after_turn_off
    await posted._update_panel(GUILD, server.bot)
    assert stored(server, "panels") is None
    old.messages[1003].delete.assert_awaited_once()


async def test_turn_off_during_a_panel_move_stays_off_and_leaves_no_panel(server):
    await turned_on(server)
    panel = await opened(server)
    spare = server.channels[SPARE]
    send = spare.send

    async def send_while_turned_off(*args, **options):
        for name in ("config", "panels"):
            server.firebase(f"Partner/{name}/{GUILD}").delete()
        return await send(*args, **options)

    spare.send = send_while_turned_off
    it = await pick(server, panel, 1, SPARE)
    assert told(it) == [
        f"{NO} Partnerships are turned off in this server. Turn them on first."
    ]
    assert server.firebase("Partner").get() is None
    spare.messages[1000].delete.assert_awaited_once()
    assert look(panel)[:14] == lines("off", *NOT_SET)


def test_field_names_never_run_backwards_whatever_names_start_with():
    firsts = "0 9 ! @ [ \\ ] ^ _ ` a A m Z z { ~ ß é É İ 原 🌸".split(" ")
    order = "#ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    for seed in range(300):
        dice = random.Random(seed)
        names = [
            f"{dice.choice(firsts)}{'x' * dice.randint(0, 120)}{number}"
            for number in range(dice.randint(1, 80))
        ]
        found = posted.letter_fields(members(*names), DASH)
        labels = [name.split(" - ") for name, _ in found]
        flat = [order.index(label) for pair in labels for label in pair]
        assert flat == sorted(flat), (seed, labels)
        assert labels[-1][1] == "Z" and labels[0][0] in "#A"
        shown = "\n".join(value for _, value in found)
        assert shown == field_of(*sorted(names, key=str.lower))
        for (start, end), (_, value) in zip(labels[:-1], found):
            keys = [line[3:].lower()[:1] for line in value.split("\n")]
            assert start <= posted.shelf(keys[0]) and posted.shelf(keys[-1]) == end
    under = [f"_under {number:02}" for number in range(25)]
    apple = [f"Apple {number:02}" for number in range(25)]
    found = posted.letter_fields(members(*under, *apple), DASH)
    assert [name for name, _ in found] == ["A - A", "A - A", "A - Z"]
    eszett = posted.letter_fields(
        members(*apple, *(f"ßeta {n:02}" for n in range(25)), "Zed"), DASH
    )
    assert [name for name, _ in eszett] == ["A - A", "A - Z", "Z - Z"]
    assert posted.letter_fields(members("[EN] Alpha", "7 Seas"), DASH)[0][0] == "# - Z"
    assert posted.letter_fields(members("[EN] Alpha", "Beta"), DASH)[0][0] == "A - Z"


async def test_a_long_name_that_starts_with_a_sign_is_still_named_in_the_hub(server):
    group(server)
    long = "<3 Lovely Community of Genshin Impact Players"
    key = add(server, long, "aaa").key
    panel = await opened(server, settings.PartnersPanel)
    assert settings.cut(long) == "<3 Lovely Community of Genshin Impact P…"
    assert settings.cut("x" * 38 + "  yy") == "x" * 38 + "…"
    assert f"**{settings.plain(long)}:** <https://discord.gg/aaa>, in Genshin" in (
        look(panel)
    )
    it = answering(staff(server), False)
    await use(panel, buttons(panel, "Remove Partner")[0], it)
    assert it.question == (
        "⚠️ Remove **<3 Lovely Community of Genshin Impact P…** from your partners?"
    )
    assert key in stored(server, "partners")


async def test_a_stored_group_title_longer_than_discord_takes_is_cut(server):
    await turned_on(server)
    group(server, title="T" * 300)
    group(server, "Short", title="Short")
    server.firebase(f"Partner/categories/{GUILD}/Bare").set({"color": "#5865F2"})
    for name in ("Genshin", "Short", "Bare"):
        add(server, "Alpha", "aaa", name)
    embeds = await posted._build_panel_embeds(GUILD)
    assert sorted(embed.title for embed in embeds[1:-1]) == [
        "Bare",
        "Short",
        "T" * 256,
    ]
    assert stored(server, "categories")["Genshin"]["title"] == "T" * 300


async def test_a_request_that_breaks_tells_the_member_in_plain_words(server):
    found = interaction(server, MEMBER)
    with patch.object(posted, "failed", AsyncMock()) as failed:
        error = RuntimeError("thread limit")
        await posted.PartnershipRequestModal().on_error(found, error)
    failed.assert_awaited_once_with(found, error)


async def test_a_panel_opened_from_settings_takes_its_message_and_back_returns(server):
    await turned_on(server)
    it = staff(server)
    await partner.Partner.partner_settings.callback(server.cog, it)
    main = it.followup.send.await_args.kwargs["view"]
    for label, kind in (
        ("Manage Groups", settings.GroupsPanel),
        ("Manage Partners", settings.PartnersPanel),
        ("Manage Panel", settings.PostedPanel),
        ("Manage Blacklist", settings.BlacklistPanel),
    ):
        pressed = await push(server, main, label)
        pressed.followup.send.assert_not_awaited()
        panel = pressed.edit_original_response.await_args.kwargs["view"]
        assert type(panel) is kind and panel.origin is main
        frame = list(panel.children[0].children)
        assert frame[-2].spacing is panels.LARGE
        assert [one.label for one in frame[-1].children] == ["Back"]
        group(server, label)
        back = await push(server, panel, "Back")
        assert back.edit_original_response.await_args.kwargs["view"] is main
        assert panel.expired and not main.expired and main._timer
        assert label in main.groups
