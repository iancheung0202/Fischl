import asyncio
import types
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord.ui import ChannelSelect, RoleSelect, TextDisplay

from commands.Vanity import vanityCommands, vanityEvent
from commands.Vanity import vanityStore as store
from shared.Utility import panels
from tests.pressing import AMY, control, press, typed, use
from utils.replies import NO, NOT_YOURS, WENT_WRONG, YES

GUILD, ROLE, LOG_CHANNEL, THANKS_CHANNEL, USER = 111, 222, 333, 444, 5


def channel(channel_id):
    found = MagicMock()
    found.id = channel_id
    found.mention = f"<#{channel_id}>"
    found.send = AsyncMock()
    return found


class Guild:
    id = GUILD
    name = "Guild"

    def __init__(self):
        self.role = MagicMock(spec=discord.Role)
        self.role.id = ROLE
        self.role.mention = "<@&222>"
        self.role.name = "Vain"
        self.role.members = [1, 2, 3]
        self.channels = {c: channel(c) for c in (LOG_CHANNEL, THANKS_CHANNEL)}
        self.log = self.channels[LOG_CHANNEL]
        self.members = []
        self.chunk = AsyncMock()

    def get_role(self, role_id):
        return self.role if role_id == ROLE else None

    def get_channel(self, channel_id):
        return self.channels.get(channel_id)

    get_channel_or_thread = get_channel


def member(guild, status_text="", status="online", has_role=False):
    """A member with a custom status, as a presence update gives it."""
    found = MagicMock()
    found.id = USER
    found.guild = guild
    found.mention = f"<@{USER}>"
    found.name = "u"
    found.status = status
    found.activities = [discord.CustomActivity(name=status_text)] if status_text else []
    found.activity = found.activities[0] if status_text else None
    found.roles = [guild.role] if has_role else []
    found.add_roles = AsyncMock()
    found.remove_roles = AsyncMock()
    found.send = AsyncMock()
    return found


@pytest.fixture
async def env(pool):
    await store.create(pool)
    guild = Guild()
    bot = MagicMock()
    bot.pool = pool
    bot.master = channel(1)
    bot.get_channel = lambda channel_id: (
        bot.master
        if channel_id == vanityEvent.MASTER_LOG_CHANNEL
        else guild.get_channel(channel_id)
    )
    bot.get_guild = lambda guild_id: guild if guild_id == GUILD else None
    bot.fetch_channel = AsyncMock(side_effect=discord.NotFound(MagicMock(), "gone"))
    await store.set_roles(pool, GUILD, "discord.gg/traveler", ROLE, LOG_CHANNEL)
    await store.enable(pool, GUILD)
    cog = vanityEvent.OnStatusUpdate(bot)
    bot.get_cog = lambda name: cog if name == "OnStatusUpdate" else None
    await cog.cog_load()
    return types.SimpleNamespace(bot=bot, guild=guild, pool=pool, cog=cog)


def said(mock):
    """What a channel was sent: (content, embed description, embed footer)."""
    args, kwargs = mock.send.call_args
    embed = kwargs.get("embed")
    return (
        args[0] if args else None,
        embed and embed.description,
        embed and embed.footer.text,
    )


async def update(env, before, after):
    await env.cog.on_presence_update(member(env.guild, **before), after)
    return after


async def test_adding_the_link_gives_the_role_and_logs(env):
    after = member(env.guild, "join gg/traveler now")
    await update(env, {}, after)
    after.add_roles.assert_awaited_once_with(env.guild.role)
    text = f"🟢 <@{USER}> added the vanity link to their status."
    assert said(env.guild.log) == (None, text, "Role added")
    assert said(env.bot.master)[1:] == (text, "Role added")
    master = env.bot.master.send.call_args.kwargs["embed"]
    assert (master.fields[0].name, master.fields[0].value) == ("Guild", "Guild (111)")
    assert env.guild.log.send.call_args.kwargs["embed"].fields == []


async def test_coming_back_online_with_the_link(env):
    after = member(env.guild, "gg/traveler")
    await update(env, {"status": "offline"}, after)
    after.add_roles.assert_awaited_once()
    text = f"⚪ <@{USER}> came back online."
    assert said(env.guild.log) == (None, text, "Role added")


async def test_role_given_quietly_if_the_link_was_already_there(env):
    after = member(env.guild, "gg/traveler")
    await update(env, {"status_text": "gg/traveler"}, after)
    after.add_roles.assert_awaited_once()
    env.guild.log.send.assert_not_awaited()


async def test_nothing_said_when_the_role_cannot_be_given(env):
    after = member(env.guild, "gg/traveler")
    after.add_roles.side_effect = discord.Forbidden(MagicMock(), "no")
    await update(env, {}, after)
    env.guild.log.send.assert_not_awaited()


async def test_removing_the_link_takes_the_role(env):
    after = member(env.guild, "", has_role=True)
    await update(env, {"status_text": "gg/traveler"}, after)
    after.remove_roles.assert_awaited_once_with(env.guild.role)
    text = f"🔴 <@{USER}> removed the vanity link from their status."
    assert said(env.guild.log) == (None, text, "Role removed")


async def test_going_offline_keeps_the_role(env):
    after = member(env.guild, "", status="offline", has_role=True)
    await update(env, {"status_text": "gg/traveler"}, after)
    after.remove_roles.assert_not_awaited()
    assert said(env.guild.log) == (
        None,
        f"🟡 <@{USER}> went offline.",
        "Role kept",
    )


async def test_back_online_without_the_link_takes_the_role(env):
    after = member(env.guild, "", has_role=True)
    await update(env, {"status": "offline"}, after)
    after.remove_roles.assert_awaited_once()
    assert said(env.guild.log)[2] == "Role removed"


@pytest.mark.parametrize(
    "before, after",
    [
        ({}, {}),
        ({}, {"status_text": "gg/traveler", "has_role": True}),
        ({"status_text": "gg/traveler"}, {}),
        ({"status": "offline"}, {}),
    ],
)
async def test_nothing_to_change(env, before, after):
    after = member(env.guild, **after)
    await update(env, before, after)
    after.add_roles.assert_not_awaited()
    after.remove_roles.assert_not_awaited()
    env.guild.log.send.assert_not_awaited()


async def test_server_that_is_not_enabled_is_ignored(env):
    await env.pool.execute("DELETE FROM vanity_enabled")
    await env.cog.load()
    after = member(env.guild, "gg/traveler")
    await update(env, {}, after)
    after.add_roles.assert_not_awaited()


@pytest.mark.parametrize("link", ["bro", None])
async def test_link_without_a_dot_is_skipped(env, link):
    await store.set_roles(env.pool, GUILD, link, ROLE, LOG_CHANNEL)
    await env.cog.load()
    after = member(env.guild, "bro")
    await update(env, {}, after)
    after.add_roles.assert_not_awaited()


async def test_deleted_role_turns_the_server_off_but_keeps_thanks(env):
    await store.set_thanks(env.pool, GUILD, THANKS_CHANNEL, False)
    await store.set_roles(env.pool, GUILD, "discord.gg/traveler", 9, LOG_CHANNEL)
    await env.cog.load()
    await update(env, {}, member(env.guild, "gg/traveler"))
    args, kwargs = env.guild.log.send.call_args
    assert args == ()
    assert kwargs["embed"].title == "Vanity Roles Turned Off"
    assert kwargs["embed"].description == (
        "The vanity role was deleted, so I turned vanity roles off. "
        "You can set them up again with `/vanity settings`."
    )
    assert kwargs["embed"].colour.value == 0xFF0000
    assert env.bot.master.send.await_count == 1
    assert env.cog.watched == {}
    assert await store.roles(env.pool, GUILD) is None
    assert await store.enabled(env.pool) == []
    assert await store.thanks(env.pool, GUILD) is not None


async def test_log_channel_is_fetched_when_not_cached(env):
    await store.set_roles(env.pool, GUILD, "discord.gg/traveler", ROLE, 777)
    await env.cog.load()
    fetched = channel(777)
    env.bot.fetch_channel = AsyncMock(return_value=fetched)
    await update(env, {}, member(env.guild, "gg/traveler"))
    fetched.send.assert_awaited_once()


async def test_ian_activity_is_saved(env, firebase):
    after = member(env.guild, "hello")
    after.id = vanityEvent.IAN
    after.activities = [MagicMock(to_dict=lambda: {"name": "x", "id": 5, "l": [1]})]
    await env.cog.on_presence_update(member(env.guild), after)
    assert firebase("/Ian Activity").get() == [{"name": "x", "id": "5", "l": ["1"]}]


async def test_ready_loads_members_of_enabled_servers_once(env):
    await store.enable(env.pool, 12345)
    await env.cog.on_ready()
    await env.cog.on_ready()
    env.guild.chunk.assert_awaited_once()


@pytest.fixture
async def thanks(env, monkeypatch):
    """Thanks in a channel, with every placeholder in the message."""
    monkeypatch.setattr(
        vanityEvent, "embed_color", AsyncMock(return_value=discord.Color(0xFF8800))
    )
    await store.set_thanks(env.pool, GUILD, THANKS_CHANNEL, False)
    await store.set_message(
        env.pool,
        GUILD,
        "{mention} {server} {user} {count} {count-th} {role} {rolename} {link}",
        "T {user}",
        "",
        "#ff8800",
        "",
    )
    return env.guild.channels[THANKS_CHANNEL]


async def test_thanks_in_channel_fills_placeholders(env, thanks):
    await update(env, {}, member(env.guild, "gg/traveler"))
    args, kwargs = thanks.send.call_args
    assert args == ("<@5> Guild u 3 3rd <@&222> Vain discord.gg/traveler",)
    assert (kwargs["embed"].title, kwargs["embed"].description) == ("T u", "")
    assert kwargs["embed"].colour.value == 0xFF8800
    vanityEvent.embed_color.assert_awaited_once_with("ff8800", GUILD)
    assert env.bot.master.send.await_count == 2
    assert env.bot.master.send.call_args.args == args


async def test_thanks_once_a_day(env, thanks, monkeypatch):
    now = 1_000_000
    monkeypatch.setattr(vanityEvent.time, "time", lambda: now)
    await update(env, {}, member(env.guild, "gg/traveler"))
    now += 86400
    await update(env, {}, member(env.guild, "gg/traveler"))
    assert thanks.send.await_count == 1
    now += 1
    await update(env, {}, member(env.guild, "gg/traveler"))
    assert thanks.send.await_count == 2


async def test_thanks_by_dm_without_embed(env, thanks):
    await store.set_thanks(env.pool, GUILD, None, True)
    await store.set_message(env.pool, GUILD, "hi", "", "", "", "")
    after = await update(env, {}, member(env.guild, "gg/traveler"))
    after.send.assert_awaited_once_with("hi", embed=None)
    thanks.send.assert_not_awaited()


async def test_thanks_embed_with_image_only(env, thanks):
    await store.set_message(env.pool, GUILD, "", "", "", "", "https://i/x.png")
    await update(env, {}, member(env.guild, "gg/traveler"))
    args, kwargs = thanks.send.call_args
    assert args == ("",)
    assert kwargs["embed"].image.url == "https://i/x.png"


async def test_thanks_without_a_message_sends_an_empty_one(env):
    await store.set_thanks(env.pool, GUILD, THANKS_CHANNEL, False)
    await update(env, {}, member(env.guild, "gg/traveler"))
    env.guild.channels[THANKS_CHANNEL].send.assert_awaited_once_with("", embed=None)


@pytest.mark.parametrize("setup", ["none", "off", "missing channel"])
async def test_no_thanks_starts_no_cooldown(env, setup):
    if setup == "off":
        await store.set_message(env.pool, GUILD, "hi", "", "", "", "")
    if setup == "missing channel":
        await store.set_thanks(env.pool, GUILD, 987, False)
    await update(env, {}, member(env.guild, "gg/traveler"))
    assert env.bot.master.send.await_count == 1
    assert await env.pool.fetchval("SELECT count(*) FROM vanity_thanks_cooldown") == 0


async def test_thanks_still_sent_when_the_cooldown_cannot_be_read(
    env, thanks, monkeypatch
):
    monkeypatch.setattr(store, "claim_thanks", AsyncMock(side_effect=OSError))
    await update(env, {}, member(env.guild, "gg/traveler"))
    thanks.send.assert_awaited_once()


async def test_embed_color(monkeypatch):
    assert await vanityEvent.embed_color("", GUILD) == discord.Color.blurple()

    def failing(*args, **kwargs):
        raise vanityEvent.aiohttp.ClientError()

    monkeypatch.setattr(vanityEvent.aiohttp.ClientSession, "get", failing)
    assert await vanityEvent.embed_color("zz", GUILD) == discord.Color.blurple()


async def test_stopping_thanks_keeps_the_message(env):
    await store.set_thanks(env.pool, GUILD, THANKS_CHANNEL, False)
    await store.set_message(env.pool, GUILD, "hi", "t", "d", "#fff", "i")
    assert await store.stop_thanks(env.pool, GUILD)
    assert not await store.stop_thanks(env.pool, GUILD)
    assert await store.thanks(env.pool, GUILD) is None
    await store.set_thanks(env.pool, GUILD, None, True)
    assert tuple(await store.thanks(env.pool, GUILD)) == (
        GUILD,
        None,
        True,
        "hi",
        "t",
        "d",
        "#fff",
        "i",
    )


async def test_store_disable(env):
    await store.set_thanks(env.pool, GUILD, THANKS_CHANNEL, False)
    assert await store.disable(env.pool, GUILD)
    assert await store.watched(env.pool) == []
    assert await store.enabled(env.pool) == []
    assert await store.thanks(env.pool, GUILD) is None
    await store.enable(env.pool, GUILD)
    await store.set_thanks(env.pool, GUILD, THANKS_CHANNEL, False)
    assert not await store.disable(env.pool, GUILD)
    assert await store.enabled(env.pool) == [GUILD]
    assert await store.thanks(env.pool, GUILD) is None


BOT_TOP, AMY_TOP = 10, 5
HIGH, MANAGED, OTHER, CLOSED, OWNER = 223, 224, 225, 445, 99
LINK = "discord.gg/traveler"
INTRO = "Members who put your server's invite link in their status get a role."
SAVED_INTRO = (
    f"{INTRO}\nThis server's settings are saved, but vanity roles are turned off."
    " Press **Turn On** to start giving the role."
)
DELETES = (
    "This deletes the link, role and log channel settings and the thank-you"
    " message. Members keep the roles they already have."
)
OFF_QUESTION = f"Turn off vanity roles in this server? {DELETES}"
INTRO_LOG = "Vanity role changes are logged in this channel. A member who goes offline keeps the role, and I check their status again when they come back online."
ROLES_FIRST = (
    f"{NO} Set the invite link, the role and the log channel first, then the thank-you."
)
WRITTEN = ("hi {mention}", "t", "d", "#fff", "https://i.example/a.png")


class Role:
    """A role with a place in the server's list."""

    managed = False

    def __init__(self, guild, role_id, position, name="Vain"):
        self.guild, self.id, self.position, self.name = guild, role_id, position, name
        self.mention = f"<@&{role_id}>"
        self.members = [1, 2, 3]

    def is_default(self):
        return False

    def __ge__(self, other):
        return self.position >= other.position


def text_channel(channel_id, allowed=discord.Permissions.all()):
    found = MagicMock(spec=discord.TextChannel)
    found.id = channel_id
    found.mention = f"<#{channel_id}>"
    found.send = AsyncMock()
    found.permissions_for.return_value = allowed
    return found


@pytest.fixture
async def server(env):
    """Gives the server roles and channels a panel can judge, and ends the panels and rounds a test started."""
    guild = env.guild
    roles = {
        ROLE: Role(guild, ROLE, 1),
        HIGH: Role(guild, HIGH, 7),
        MANAGED: Role(guild, MANAGED, 2),
        OTHER: Role(guild, OTHER, 2, "Other"),
    }
    roles[MANAGED].managed = True
    guild.role, guild.get_role = roles[ROLE], roles.get
    seen_only = discord.Permissions(view_channel=True)
    guild.channels = {
        LOG_CHANNEL: text_channel(LOG_CHANNEL),
        THANKS_CHANNEL: text_channel(THANKS_CHANNEL),
        CLOSED: text_channel(CLOSED, seen_only),
    }
    guild.log = guild.channels[LOG_CHANNEL]
    guild.get_channel = guild.get_channel_or_thread = guild.channels.get
    guild.owner_id = OWNER
    guild.me = types.SimpleNamespace(
        guild=guild,
        top_role=types.SimpleNamespace(position=BOT_TOP),
        guild_permissions=discord.Permissions.all(),
    )
    opened, original = [], panels.Panel.__init__

    def remember(self, interaction):
        original(self, interaction)
        opened.append(self)

    panels.Panel.__init__ = remember
    yield env
    panels.Panel.__init__ = original
    for panel in opened:
        panel.retire()
    await rounds()


async def rounds():
    """Waits for the rounds that give the role to end."""
    await asyncio.gather(*vanityCommands.ROUNDS)


def amy(env, user_id=AMY, top=AMY_TOP):
    return types.SimpleNamespace(
        id=user_id,
        guild=env.guild,
        mention=f"<@{user_id}>",
        name="amy",
        top_role=types.SimpleNamespace(position=top),
    )


def click(env, user=None):
    """A press by Amy in the server."""
    it = press(guild=env.guild, client=env.bot)
    it.user = user or amy(env)
    return it


async def open_panel(env):
    it = click(env)
    return await vanityCommands.VanityPanel.open(it), it


def texts(panel):
    return [i.content for i in panel.walk_children() if isinstance(i, TextDisplay)]


def labels(panel):
    """Gives the labels of the panel's buttons and the placeholders of its selects."""
    return [
        getattr(i, "label", None) or i.placeholder
        for i in panel.walk_children()
        if hasattr(i, "disabled")
    ]


def selects(panel):
    """Gives the role select, the log channel select and the thank-you channel select."""
    return [
        i for i in panel.walk_children() if isinstance(i, (RoleSelect, ChannelSelect))
    ]


def defaults(panel):
    return [[d.id for d in one.default_values] for one in selects(panel)]


async def pick(env, panel, which, picked_id, user=None):
    """Picks a role (0), a log channel (1) or a thank-you channel (2); None clears it."""
    it, select = click(env, user), selects(panel)[which]
    select._values = [] if picked_id is None else [types.SimpleNamespace(id=picked_id)]
    await use(panel, select, it)
    return it


async def type_link(env, panel, link):
    it = click(env)
    await use(panel, control(panel, "Change Link"), it)
    form = it.response.send_modal.await_args.args[0]
    sent = click(env)
    await typed(form, link).on_submit(sent)
    return sent, form


async def push(env, panel, label, user=None):
    it = click(env, user)
    await use(panel, control(panel, label), it)
    return it


async def rows(env):
    """Gives everything the vanity tables hold."""
    return {
        table: [tuple(row) for row in await env.pool.fetch(f"TABLE {table} ORDER BY 1")]
        for table in ("vanity_enabled", "vanity_roles", "vanity_thanks")
    }


def refused(it):
    return it.followup.send.await_args.args[0]


@pytest.fixture
def asked(monkeypatch):
    """Answers the confirm question with a press, or with None when `answer.press` is cleared."""
    answer = types.SimpleNamespace(press=press())
    answer.confirm = AsyncMock(side_effect=lambda *_: answer.press)
    monkeypatch.setattr(panels, "confirm", answer.confirm)
    return answer


async def wipe(env):
    await env.pool.execute(
        "DELETE FROM vanity_roles; DELETE FROM vanity_enabled; DELETE FROM vanity_thanks"
    )
    await env.cog.load()


def test_the_only_command_is_settings_for_managers():
    cog = vanityCommands.VanityCommands()
    assert [c.name for c in cog.walk_app_commands()] == ["settings"]
    command = cog.settings
    assert command.description == "Set up and manage vanity roles in this server"
    assert cog.__cog_app_commands_group__.guild_only
    allowed = MagicMock()
    allowed.permissions = discord.Permissions(manage_roles=True)
    assert all(check(allowed) for check in command.checks)
    for one in ("manage_guild", "manage_messages"):
        denied = MagicMock()
        denied.permissions = discord.Permissions(**{one: True})
        with pytest.raises(discord.app_commands.MissingPermissions):
            [check(denied) for check in command.checks]


async def test_command_opens_the_panel_privately(server):
    cog, it = vanityCommands.VanityCommands(), click(server)
    await cog.settings.callback(cog, it)
    it.response.defer.assert_awaited_once_with(ephemeral=True)
    sent = it.followup.send.await_args.kwargs
    assert isinstance(sent["view"], vanityCommands.VanityPanel) and sent["ephemeral"]


async def test_command_error_is_answered(server, monkeypatch):
    failed = AsyncMock()
    monkeypatch.setattr(vanityCommands, "failed", failed)
    cog, it, error = vanityCommands.VanityCommands(), click(server), RuntimeError("x")
    await cog.on_error(it, error)
    failed.assert_awaited_once_with(it, error)


async def test_panel_of_a_server_that_was_never_set_up(server):
    await wipe(server)
    panel, _ = await open_panel(server)
    assert texts(panel) == [
        f"## Vanity Roles\n{INTRO}",
        "**Status**\nTurned off",
        "**Invite Link**\nNot set",
        "**Role**\nNot set",
        "**Log Channel**\nNot set",
        "**Thank-You Channel**\nNot set",
        "**Thank-You by DM**\nOff",
        "**Thank-You Message**\nNot written yet.",
    ]
    assert labels(panel) == [
        "Turn On",
        "Change Link",
        "Select a role",
        "Select a channel",
        "Select a channel",
        "Send by DM",
        "Edit Message",
    ]
    assert defaults(panel) == [[], [], []]
    role, log, thanks = selects(panel)
    assert (role.min_values, log.min_values, thanks.min_values) == (1, 1, 0)
    assert (
        log.channel_types
        == thanks.channel_types
        == [
            discord.ChannelType.text,
            discord.ChannelType.news,
        ]
    )


async def test_panel_of_a_server_that_is_on(server):
    await store.set_thanks(server.pool, GUILD, THANKS_CHANNEL, False)
    await store.set_message(server.pool, GUILD, *WRITTEN)
    panel, _ = await open_panel(server)
    assert texts(panel) == [
        f"## Vanity Roles\n{INTRO}",
        "**Status**\nTurned on",
        f"**Invite Link**\n`{LINK}`\nI look for `gg/traveler` in a member's status.",
        "**Role**\n<@&222>",
        "**Log Channel**\n<#333>",
        "**Thank-You Channel**\n<#444>",
        "**Thank-You by DM**\nOff",
        "**Thank-You Message**\nOpens with a preview.",
    ]
    assert labels(panel)[0] == "Turn Off" and "Delete Settings" not in labels(panel)
    assert defaults(panel) == [[ROLE], [LOG_CHANNEL], [THANKS_CHANNEL]]


async def test_configured_server_that_was_never_turned_on_opens_off_with_its_values(
    server,
):
    """What the 79 servers that have settings but are not enabled see."""
    await server.pool.execute("DELETE FROM vanity_enabled")
    await store.set_thanks(server.pool, GUILD, None, True)
    await store.set_message(server.pool, GUILD, *WRITTEN)
    await server.cog.load()
    before = await rows(server)
    panel, _ = await open_panel(server)
    assert texts(panel) == [
        f"## Vanity Roles\n{SAVED_INTRO}",
        "**Status**\nTurned off",
        f"**Invite Link**\n`{LINK}`\nI look for `gg/traveler` in a member's status.",
        "**Role**\n<@&222>",
        "**Log Channel**\n<#333>",
        "**Thank-You Channel**\nNot used, thank-yous go by DM.",
        "**Thank-You by DM**\nOn",
        "**Thank-You Message**\nOpens with a preview.",
        "**Saved Settings**\nKept while vanity roles are turned off.",
    ]
    assert labels(panel) == [
        "Turn On",
        "Change Link",
        "Select a role",
        "Select a channel",
        "Select a channel",
        "Stop DMs",
        "Edit Message",
        "Delete Settings",
    ]
    assert defaults(panel) == [[ROLE], [LOG_CHANNEL], []]
    assert await rows(server) == before


async def test_turn_on_does_what_enable_and_migrate_did(server):
    await server.pool.execute("DELETE FROM vanity_enabled")
    await server.cog.load()
    before = await rows(server)
    holder = member(server.guild, "join discord.gg/traveler")
    has_it = member(server.guild, "discord.gg/traveler", has_role=True)
    server.guild.members = [holder, has_it, member(server.guild, "hello")]
    panel, _ = await open_panel(server)
    it = await push(server, panel, "Turn On")
    it.response.defer.assert_awaited_once_with()
    it.followup.send.assert_not_awaited()
    await rounds()
    assert await rows(server) == {**before, "vanity_enabled": [(GUILD,)]}
    assert GUILD in server.cog.watched
    assert texts(panel)[:2] == [f"## Vanity Roles\n{INTRO}", "**Status**\nTurned on"]
    assert labels(panel)[0] == "Turn Off"
    sends = server.guild.log.send.await_args_list
    assert [call.kwargs["embed"].title for call in sends] == ["Vanity Role Log", None]
    assert sends[0].kwargs["embed"].description == INTRO_LOG
    assert sends[1].kwargs["embed"].description == (
        f"🟢 <@{USER}> already had the vanity link in their status."
    )
    holder.add_roles.assert_awaited_once_with(server.guild.role)
    has_it.add_roles.assert_not_awaited()
    server.guild.members[2].add_roles.assert_not_awaited()
    after = member(server.guild, "discord.gg/traveler")
    await update(server, {}, after)
    after.add_roles.assert_awaited_once_with(server.guild.role)


async def test_turn_on_goes_on_when_the_log_or_a_member_fails(server, capsys):
    await server.pool.execute("DELETE FROM vanity_enabled")
    server.guild.log.send.side_effect = discord.Forbidden(MagicMock(), "no")
    bad = member(server.guild, "discord.gg/traveler")
    bad.add_roles.side_effect = discord.Forbidden(MagicMock(), "no")
    good = member(server.guild, "discord.gg/traveler")
    server.guild.members = [bad, good]
    panel, _ = await open_panel(server)
    await push(server, panel, "Turn On")
    await rounds()
    good.add_roles.assert_awaited_once()
    assert await store.enabled(server.pool) == [GUILD]
    printed = capsys.readouterr().out
    assert "Could not send intro message to log channel 333" in printed
    assert "Failed to add role to" in printed
    assert "Failed to send role-added log" in printed


@pytest.mark.parametrize(
    "saved, problem",
    [
        ((None, None, None), "set the invite link, the role and the log channel."),
        ((LINK, None, LOG_CHANNEL), "set the role."),
        ((LINK, ROLE, None), "set the log channel."),
        (("bro", ROLE, LOG_CHANNEL), "set the invite link."),
        ((LINK, 999, LOG_CHANNEL), "set the role."),
        ((LINK, ROLE, 999), "set the log channel."),
        ((None, 999, 999), "set the invite link, the role and the log channel."),
    ],
)
async def test_turn_on_is_refused_until_link_role_and_log_channel_are_usable(
    server, saved, problem
):
    await wipe(server)
    if any(saved):
        await store.set_roles(server.pool, GUILD, *saved)
    before = await rows(server)
    panel, _ = await open_panel(server)
    it = await push(server, panel, "Turn On")
    assert refused(it) == f"{NO} Before I can turn vanity roles on, {problem}"
    assert await rows(server) == before and server.cog.watched == {}
    assert texts(panel)[1] == "**Status**\nTurned off"
    server.guild.log.send.assert_not_awaited()


async def test_turn_on_is_refused_for_a_role_or_channel_i_cannot_use_now(server):
    await server.pool.execute("DELETE FROM vanity_enabled")
    panel, _ = await open_panel(server)
    server.guild.role.position = BOT_TOP
    it = await push(server, panel, "Turn On")
    assert refused(it) == (
        f"{NO} I can't give or remove <@&222> because it is not below my highest"
        " role. Move my role above it in the server's role list."
    )
    server.guild.role.position = 1
    server.guild.log.permissions_for.return_value = discord.Permissions(
        view_channel=True, send_messages=True
    )
    it = await push(server, panel, "Turn On")
    assert refused(it) == (
        f"{NO} I can't use <#333>. I need the **Embed Links** permission there."
    )
    assert await store.enabled(server.pool) == []


async def test_legacy_values_that_are_gone_or_unreadable_are_said(server):
    await server.pool.execute("DELETE FROM vanity_enabled")
    await store.set_roles(server.pool, GUILD, "bro", 998, 999)
    await store.set_thanks(server.pool, GUILD, 997, False)
    panel, _ = await open_panel(server)
    assert texts(panel)[2:7] == [
        "**Invite Link**\n`bro`\nThis isn't an invite link I can look for. Change it.",
        "**Role**\nThe saved role was deleted. Pick another one.",
        "**Log Channel**\nThe saved channel was deleted. Pick another one.",
        "**Thank-You Channel**\nThe saved channel was deleted. Pick another one.",
        "**Thank-You by DM**\nOff",
    ]
    assert defaults(panel) == [[], [], []]
    assert texts(panel)[7] == (
        "**Thank-You Message**\nNot written yet."
        " Members are not thanked until you write one."
    )


async def test_switch_left_on_without_settings_shows_off(server):
    """`/vanity migrate` could switch a server on that had nothing saved."""
    await server.pool.execute("DELETE FROM vanity_roles")
    panel, _ = await open_panel(server)
    assert texts(panel)[:3] == [
        f"## Vanity Roles\n{INTRO}",
        "**Status**\nTurned off",
        "**Invite Link**\nNot set",
    ]


async def test_first_setup_is_saved_once_all_three_are_chosen_then_turned_on(server):
    await wipe(server)
    panel, _ = await open_panel(server)
    sent, form = await type_link(server, panel, "https://discord.gg/traveler")
    assert (form.title, form.children[0].label, form.children[0].default) == (
        "Invite Link",
        "Invite Link",
        None,
    )
    assert form.children[0].max_length == 100 and form.children[0].required
    sent.response.defer.assert_awaited_once_with()
    await pick(server, panel, 0, ROLE)
    assert await rows(server) == {
        "vanity_enabled": [],
        "vanity_roles": [],
        "vanity_thanks": [],
    }
    assert texts(panel)[:5] == [
        f"## Vanity Roles\n{INTRO}",
        "**Status**\nTurned off",
        f"**Invite Link**\n`{LINK}`\nI look for `gg/traveler` in a member's status.",
        "**Role**\n<@&222>",
        "**Log Channel**\nNot set",
    ]
    it = await push(server, panel, "Send by DM")
    assert refused(it) == ROLES_FIRST
    it = await push(server, panel, "Turn On")
    assert (
        refused(it) == f"{NO} Before I can turn vanity roles on, set the log channel."
    )
    await pick(server, panel, 1, LOG_CHANNEL)
    assert await rows(server) == {
        "vanity_enabled": [],
        "vanity_roles": [(GUILD, LINK, ROLE, LOG_CHANNEL)],
        "vanity_thanks": [],
    }
    assert texts(panel)[0] == f"## Vanity Roles\n{SAVED_INTRO}"
    server.guild.log.send.assert_not_awaited()
    await push(server, panel, "Turn On")
    assert await store.enabled(server.pool) == [GUILD]
    assert [tuple(r) for r in await store.watched(server.pool)] == [
        (GUILD, LINK, ROLE, LOG_CHANNEL)
    ]
    assert server.guild.log.send.await_count == 1


async def test_setup_of_a_server_switched_on_without_settings_starts_at_once(server):
    await server.pool.execute("DELETE FROM vanity_roles")
    await server.cog.load()
    holder = member(server.guild, "discord.gg/traveler")
    server.guild.members = [holder]
    panel, _ = await open_panel(server)
    await type_link(server, panel, LINK)
    await pick(server, panel, 0, ROLE)
    assert server.cog.watched == {} and await store.roles(server.pool, GUILD) is None
    await pick(server, panel, 1, LOG_CHANNEL)
    await rounds()
    assert GUILD in server.cog.watched and texts(panel)[1] == "**Status**\nTurned on"
    assert server.guild.log.send.await_count == 2
    holder.add_roles.assert_awaited_once_with(server.guild.role)


@pytest.mark.parametrize(
    "link", ["traveler", "discord.gg", "discord.gg/", "", "discord gg/x", "a.b/x"]
)
async def test_link_that_is_no_invite_link_is_refused(server, link):
    before = await rows(server)
    panel, _ = await open_panel(server)
    sent, form = await type_link(server, panel, link)
    assert form.children[0].default == LINK
    assert refused(sent) == (
        f"{NO} That doesn't look like an invite link. Write it like"
        " `discord.gg/yourinvite`."
    )
    assert await rows(server) == before


async def test_changing_the_link_role_and_log_channel_while_on_takes_effect_at_once(
    server,
):
    server.guild.channels[555] = text_channel(555)
    holder = member(server.guild, "discord.gg/fischl")
    server.guild.members = [holder]
    panel, _ = await open_panel(server)
    await type_link(server, panel, " HTTPS://discord.gg/fischl ")
    await rounds()
    assert server.cog.watched[GUILD]["link"] == "discord.gg/fischl"
    holder.add_roles.assert_awaited_once_with(server.guild.role)
    server.guild.log.send.assert_awaited_once()
    assert server.guild.log.send.await_args.kwargs["embed"].footer.text == "Role added"

    it = await pick(server, panel, 0, OTHER)
    await rounds()
    it.followup.send.assert_not_awaited()
    assert server.cog.watched[GUILD]["role_id"] == OTHER
    assert holder.add_roles.await_args.args == (server.guild.get_role(OTHER),)

    await pick(server, panel, 1, 555)
    await rounds()
    assert tuple(server.cog.watched[GUILD]) == (GUILD, "discord.gg/fischl", OTHER, 555)
    new_log = server.guild.channels[555].send
    assert new_log.await_args.kwargs["embed"].description == INTRO_LOG
    assert new_log.await_count == 1 and holder.add_roles.await_count == 2
    assert texts(panel)[2:5] == [
        "**Invite Link**\n`discord.gg/fischl`\nI look for `gg/fischl` in a member's status.",
        "**Role**\n<@&225>",
        "**Log Channel**\n<#555>",
    ]
    assert defaults(panel)[:2] == [[OTHER], [555]]
    assert await store.enabled(server.pool) == [GUILD]


async def test_changing_settings_while_off_stays_off_and_quiet(server):
    await server.pool.execute("DELETE FROM vanity_enabled")
    await server.cog.load()
    server.guild.members = [member(server.guild, "discord.gg/traveler")]
    panel, _ = await open_panel(server)
    await pick(server, panel, 0, OTHER)
    await pick(server, panel, 1, THANKS_CHANNEL)
    await rounds()
    assert await rows(server) == {
        "vanity_enabled": [],
        "vanity_roles": [(GUILD, LINK, OTHER, THANKS_CHANNEL)],
        "vanity_thanks": [],
    }
    assert server.cog.watched == {}
    server.guild.members[0].add_roles.assert_not_awaited()
    server.guild.channels[THANKS_CHANNEL].send.assert_not_awaited()


@pytest.mark.parametrize(
    "role, said",
    [
        (
            MANAGED,
            f"{NO} <@&224> is managed by Discord or by another app, so I can't give it"
            " to members. Pick another role.",
        ),
        (
            HIGH,
            f"{NO} You can only choose a role below your own highest role. Pick"
            " another role.",
        ),
        (777, f"{NO} I couldn't find that role. Pick another one."),
    ],
)
async def test_role_that_cannot_be_used_is_refused_and_not_saved(server, role, said):
    before = await rows(server)
    panel, _ = await open_panel(server)
    it = await pick(server, panel, 0, role)
    assert refused(it) == said and it.followup.send.await_args.kwargs == {
        "ephemeral": True
    }
    assert await rows(server) == before and defaults(panel)[0] == [ROLE]


async def test_role_above_the_bot_is_refused(server):
    server.guild.get_role(HIGH).position = BOT_TOP + 1
    before = await rows(server)
    panel, _ = await open_panel(server)
    panel.owner_id = OWNER
    it = await pick(server, panel, 0, HIGH, amy(server, OWNER))
    assert refused(it) == (
        f"{NO} I can't give or remove <@&223> because it is not below my highest"
        " role. Move my role above it in the server's role list."
    )
    assert await rows(server) == before


async def test_owner_may_choose_a_role_above_their_own(server):
    it = click(server, amy(server, OWNER, top=1))
    panel = await vanityCommands.VanityPanel.open(it)
    await pick(server, panel, 0, HIGH, amy(server, OWNER, top=1))
    assert (await store.roles(server.pool, GUILD))["role_id"] == HIGH


@pytest.mark.parametrize("which", [1, 2])
async def test_channel_i_cannot_post_in_is_refused_and_not_saved(server, which):
    before = await rows(server)
    panel, _ = await open_panel(server)
    it = await pick(server, panel, which, CLOSED)
    assert refused(it) == (
        f"{NO} I can't use <#445>. I need the **Send Messages, Embed Links**"
        " permission there."
    )
    it = await pick(server, panel, which, 778)
    assert refused(it) == f"{NO} I couldn't find that channel. Pick another one."
    assert await rows(server) == before


async def test_thank_you_channel_dm_and_off(server):
    await store.set_message(server.pool, GUILD, *WRITTEN)
    panel, _ = await open_panel(server)
    assert texts(panel)[5:8] == [
        "**Thank-You Channel**\nNot set",
        "**Thank-You by DM**\nOff",
        "**Thank-You Message**\nOpens with a preview.",
    ]
    await pick(server, panel, 2, THANKS_CHANNEL)
    assert tuple(await store.thanks(server.pool, GUILD)) == (
        GUILD,
        THANKS_CHANNEL,
        False,
        *WRITTEN,
    )
    assert texts(panel)[5] == "**Thank-You Channel**\n<#444>"
    assert defaults(panel)[2] == [THANKS_CHANNEL]

    await push(server, panel, "Send by DM")
    assert tuple(await store.thanks(server.pool, GUILD)) == (
        GUILD,
        None,
        True,
        *WRITTEN,
    )
    assert texts(panel)[5:7] == [
        "**Thank-You Channel**\nNot used, thank-yous go by DM.",
        "**Thank-You by DM**\nOn",
    ]
    assert defaults(panel)[2] == []

    await pick(server, panel, 2, None)
    assert (await store.thanks(server.pool, GUILD))["dm"] is True

    await push(server, panel, "Stop DMs")
    assert await store.thanks(server.pool, GUILD) is None
    assert (await rows(server))["vanity_thanks"] == [(GUILD, None, None, *WRITTEN)]
    assert texts(panel)[5:8] == [
        "**Thank-You Channel**\nNot set",
        "**Thank-You by DM**\nOff",
        "**Thank-You Message**\nOpens with a preview.",
    ]

    await pick(server, panel, 2, THANKS_CHANNEL)
    await pick(server, panel, 2, None)
    assert (await rows(server))["vanity_thanks"] == [(GUILD, None, None, *WRITTEN)]
    await pick(server, panel, 2, None)
    assert (await rows(server))["vanity_thanks"] == [(GUILD, None, None, *WRITTEN)]


async def test_thank_you_set_from_the_panel_is_sent_by_the_listener(
    server, monkeypatch
):
    monkeypatch.setattr(
        vanityEvent, "embed_color", AsyncMock(return_value=discord.Color(1))
    )
    panel, _ = await open_panel(server)
    await pick(server, panel, 2, THANKS_CHANNEL)
    assert texts(panel)[7] == (
        "**Thank-You Message**\nNot written yet."
        " Members are not thanked until you write one."
    )
    await store.set_message(server.pool, GUILD, "hi {mention}", "", "", "", "")
    await update(server, {}, member(server.guild, "discord.gg/traveler"))
    assert said(server.guild.channels[THANKS_CHANNEL])[0] == f"hi <@{USER}>"


async def test_thank_you_needs_the_role_settings(server):
    await wipe(server)
    panel, _ = await open_panel(server)
    for it in (
        await pick(server, panel, 2, THANKS_CHANNEL),
        await push(server, panel, "Send by DM"),
        await push(server, panel, "Edit Message"),
    ):
        assert refused(it) == ROLES_FIRST
    assert (await rows(server))["vanity_thanks"] == []


async def designed(env, panel):
    """Opens the designer from the panel; gives its screen and what it showed."""
    it = await push(env, panel, "Edit Message")
    shown = it.followup.send.await_args.kwargs
    return shown["view"], shown


async def test_designer_shows_the_saved_message_with_todays_placeholders(server):
    await store.set_thanks(server.pool, GUILD, THANKS_CHANNEL, False)
    await store.set_message(
        server.pool,
        GUILD,
        "hi {mention} {user}",
        "{server} {count} {count-th}",
        "{role} {rolename} {link}",
        "#fff",
        "",
    )
    panel, _ = await open_panel(server)
    screen, shown = await designed(server, panel)
    try:
        embed, guide = shown["embeds"]
        assert shown["content"] == f"hi <@{AMY}> amy" and shown["ephemeral"]
        assert (embed.title, embed.description, embed.colour.value) == (
            "Guild 3 3rd",
            f"<@&222> Vain {LINK}",
            0xFFFFFF,
        )
        assert screen.editor.title == "Thank-You Message"
        assert screen.editor.parts == (
            "content",
            "title",
            "description",
            "color",
            "image",
        )
        assert list(screen.editor.placeholders) == [
            "{mention}",
            "{user}",
            "{server}",
            "{role}",
            "{rolename}",
            "{count}",
            "{count-th}",
            "{link}",
        ]
        for placeholder in screen.editor.placeholders:
            assert placeholder in guide.description
            assert placeholder not in vanityEvent.script(
                placeholder, amy(server), server.guild.role, LINK
            )
    finally:
        screen.editor.rest()


@pytest.mark.parametrize(
    "stored",
    [
        WRITTEN,
        ("only text", None, None, None, None),
        ("", "t", "", "", ""),
        ("c", "t", "d", "ff0000", ""),
        ("c", "t", "d", "notacolor", "https://i.example/a.png"),
    ],
)
@pytest.mark.parametrize("place", [(THANKS_CHANNEL, False), (None, True), (None, None)])
async def test_designer_save_without_a_change_keeps_the_row_as_it_is(
    server, stored, place
):
    await store.set_message(server.pool, GUILD, *stored)
    await server.pool.execute(
        "UPDATE vanity_thanks SET channel_id = $1, dm = $2", *place
    )
    before = await rows(server)
    panel, _ = await open_panel(server)
    screen, _ = await designed(server, panel)
    await use(screen, control(screen, "Save"), click(server))
    assert await rows(server) == before


async def test_designer_save_round_trip(server, monkeypatch):
    await store.set_thanks(server.pool, GUILD, THANKS_CHANNEL, False)
    await store.set_message(server.pool, GUILD, *WRITTEN)
    panel, _ = await open_panel(server)
    screen, _ = await designed(server, panel)
    await use(screen, control(screen, "Edit Text"), it := click(server))
    form = it.response.send_modal.await_args.args[0]
    assert [box.default for box in form.children] == ["hi {mention}", "t", "d"]
    await typed(form, "Thanks {mention}!", "", "For {link}").on_submit(click(server))
    await use(screen, control(screen, "Save"), click(server))
    assert (await rows(server))["vanity_thanks"] == [
        (
            GUILD,
            THANKS_CHANNEL,
            False,
            "Thanks {mention}!",
            "",
            "For {link}",
            "#fff",
            "https://i.example/a.png",
        )
    ]
    assert texts(panel)[7] == "**Thank-You Message**\nOpens with a preview."

    monkeypatch.setattr(
        vanityEvent, "embed_color", AsyncMock(return_value=discord.Color(1))
    )
    await update(server, {}, member(server.guild, "discord.gg/traveler"))
    sent = server.guild.channels[THANKS_CHANNEL].send.await_args
    assert sent.args == (f"Thanks <@{USER}>!",)
    assert (sent.kwargs["embed"].title, sent.kwargs["embed"].description) == (
        "",
        f"For {LINK}",
    )
    vanityEvent.embed_color.assert_awaited_once_with("fff", GUILD)

    again, shown = await designed(server, panel)
    assert shown["content"] == f"Thanks <@{AMY}>!"
    assert shown["embeds"][0].image.url == "https://i.example/a.png"
    again.editor.rest()


async def test_first_message_is_written_while_thanks_are_off_and_kept(server):
    panel, _ = await open_panel(server)
    screen, _ = await designed(server, panel)
    await use(screen, control(screen, "Edit Text"), it := click(server))
    form = it.response.send_modal.await_args.args[0]
    await typed(form, "Welcome {mention}", "", "").on_submit(click(server))
    await use(screen, control(screen, "Save"), click(server))
    saved = (await rows(server))["vanity_thanks"]
    assert saved[0][:4] == (GUILD, None, None, "Welcome {mention}")
    assert await store.thanks(server.pool, GUILD) is None
    assert texts(panel)[5:8] == [
        "**Thank-You Channel**\nNot set",
        "**Thank-You by DM**\nOff",
        "**Thank-You Message**\nOpens with a preview.",
    ]
    await push(server, panel, "Send by DM")
    assert tuple(await store.thanks(server.pool, GUILD))[1:4] == (
        None,
        True,
        "Welcome {mention}",
    )


async def test_designer_preview_before_a_role_is_usable(server):
    await store.set_roles(server.pool, GUILD, LINK, 999, LOG_CHANNEL)
    await store.set_message(
        server.pool, GUILD, "{role} {rolename} {count}", "", "", "", ""
    )
    panel, _ = await open_panel(server)
    screen, shown = await designed(server, panel)
    assert shown["content"] == "@role role 0"
    screen.editor.rest()


async def test_turn_off_asks_first_and_deletes_what_disable_deleted(server, asked):
    await store.set_thanks(server.pool, GUILD, THANKS_CHANNEL, False)
    await store.set_message(server.pool, GUILD, *WRITTEN)
    await store.claim_thanks(server.pool, GUILD, USER, 100, 10)
    panel, _ = await open_panel(server)
    it = await push(server, panel, "Turn Off")
    asked.confirm.assert_awaited_once_with(it, OFF_QUESTION, "Turn Off")
    asked.press.edit_original_response.assert_awaited_once_with(
        content=f"{YES} Vanity Roles turned off.", view=None
    )
    assert await rows(server) == {
        "vanity_enabled": [],
        "vanity_roles": [],
        "vanity_thanks": [],
    }
    assert (
        await server.pool.fetchval("SELECT count(*) FROM vanity_thanks_cooldown") == 1
    )
    assert server.cog.watched == {}
    assert texts(panel)[:3] == [
        f"## Vanity Roles\n{INTRO}",
        "**Status**\nTurned off",
        "**Invite Link**\nNot set",
    ]
    after = member(server.guild, "discord.gg/traveler")
    await update(server, {}, after)
    after.add_roles.assert_not_awaited()


async def test_backing_out_of_turn_off_changes_nothing(server, asked):
    asked.press = None
    before = await rows(server)
    panel, _ = await open_panel(server)
    await push(server, panel, "Turn Off")
    assert await rows(server) == before and GUILD in server.cog.watched
    assert texts(panel)[1] == "**Status**\nTurned on"


async def test_turn_off_that_fails_says_so_and_reads_the_settings_again(
    server, asked, monkeypatch, caplog
):
    panel, _ = await open_panel(server)
    monkeypatch.setattr(store, "disable", AsyncMock(side_effect=RuntimeError("down")))
    server.cog.watched = {}
    await push(server, panel, "Turn Off")
    asked.press.edit_original_response.assert_awaited_once_with(
        content=WENT_WRONG, view=None
    )
    assert GUILD in server.cog.watched and "down" in caplog.text


async def test_turn_off_is_said_when_the_reload_fails(
    server, asked, monkeypatch, capsys
):
    panel, _ = await open_panel(server)
    monkeypatch.setattr(server.cog, "load", AsyncMock(side_effect=RuntimeError("down")))
    await push(server, panel, "Turn Off")
    asked.press.edit_original_response.assert_awaited_once_with(
        content=f"{YES} Vanity Roles turned off.", view=None
    )
    assert "Failed to reload the vanity settings: down" in capsys.readouterr().out


@pytest.mark.parametrize("left", ["roles", "thanks", "both"])
async def test_saved_settings_of_a_server_that_is_off_can_be_deleted(
    server, asked, left
):
    """`/vanity disable` also cleared a thank-you left without role settings."""
    await store.set_message(server.pool, GUILD, *WRITTEN)
    await server.pool.execute("DELETE FROM vanity_enabled")
    if left == "thanks":
        await server.pool.execute("DELETE FROM vanity_roles")
    if left == "roles":
        await server.pool.execute("DELETE FROM vanity_thanks")
    await server.cog.load()
    panel, _ = await open_panel(server)
    assert texts(panel)[0] == f"## Vanity Roles\n{SAVED_INTRO}"
    it = await push(server, panel, "Delete Settings")
    asked.confirm.assert_awaited_once_with(
        it, f"Delete the saved vanity role settings? {DELETES}", "Delete"
    )
    asked.press.response.defer.assert_awaited_once_with()
    asked.press.edit_original_response.assert_awaited_once_with(
        content=f"{YES} The saved vanity role settings were deleted.", view=None
    )
    assert await rows(server) == {
        "vanity_enabled": [],
        "vanity_roles": [],
        "vanity_thanks": [],
    }
    assert "Delete Settings" not in labels(panel)
    assert texts(panel)[0] == f"## Vanity Roles\n{INTRO}"


async def test_deleting_saved_settings_can_be_backed_out_of_or_fail(
    server, asked, monkeypatch, caplog
):
    await server.pool.execute("DELETE FROM vanity_enabled")
    before = await rows(server)
    panel, _ = await open_panel(server)
    asked.press = None
    await push(server, panel, "Delete Settings")
    assert await rows(server) == before
    asked.press = press()
    monkeypatch.setattr(store, "disable", AsyncMock(side_effect=RuntimeError("down")))
    await push(server, panel, "Delete Settings")
    asked.press.edit_original_response.assert_awaited_once_with(
        content=WENT_WRONG, view=None
    )
    assert "down" in caplog.text


async def test_another_member_cannot_press_the_panel(server, asked):
    before = await rows(server)
    panel, _ = await open_panel(server)
    ben = amy(server, 8)
    presses = [
        await push(server, panel, "Turn Off", ben),
        await push(server, panel, "Change Link", ben),
        await push(server, panel, "Send by DM", ben),
        await push(server, panel, "Edit Message", ben),
        await pick(server, panel, 0, OTHER, ben),
        await pick(server, panel, 1, THANKS_CHANNEL, ben),
        await pick(server, panel, 2, THANKS_CHANNEL, ben),
    ]
    for it in presses:
        it.response.send_message.assert_awaited_once_with(NOT_YOURS, ephemeral=True)
        it.response.send_modal.assert_not_awaited()
    asked.confirm.assert_not_awaited()
    assert await rows(server) == before


async def test_failed_save_gets_the_apology_and_changes_nothing(
    server, monkeypatch, caplog
):
    panel, _ = await open_panel(server)
    before = await rows(server)
    monkeypatch.setattr(store, "set_roles", AsyncMock(side_effect=RuntimeError("down")))
    it = await pick(server, panel, 0, OTHER)
    assert refused(it) == WENT_WRONG and await rows(server) == before
    assert "down" in caplog.text


async def test_panel_store_reads(pool):
    await store.create(pool)
    assert await store.roles(pool, GUILD) is None
    assert await store.message(pool, GUILD) is None
    assert await store.is_enabled(pool, GUILD) is False
    await store.enable(pool, GUILD)
    await store.set_roles(pool, GUILD, LINK, ROLE, None)
    await store.set_message(pool, GUILD, *WRITTEN)
    assert await store.is_enabled(pool, GUILD) is True
    assert dict(await store.roles(pool, GUILD)) == {
        "link": LINK,
        "role_id": ROLE,
        "log_channel_id": None,
    }
    assert tuple(await store.message(pool, GUILD)) == (None, None, *WRITTEN)
    assert await store.roles(pool, GUILD + 1) is None


async def test_panel_adds_no_table_or_column(pool):
    await store.create(pool)
    columns = await pool.fetch(
        """SELECT table_name, column_name, data_type FROM information_schema.columns
        WHERE table_schema = 'public' ORDER BY table_name, ordinal_position"""
    )
    assert [tuple(row) for row in columns] == [
        ("vanity_enabled", "guild_id", "bigint"),
        ("vanity_roles", "guild_id", "bigint"),
        ("vanity_roles", "link", "text"),
        ("vanity_roles", "role_id", "bigint"),
        ("vanity_roles", "log_channel_id", "bigint"),
        ("vanity_thanks", "guild_id", "bigint"),
        ("vanity_thanks", "channel_id", "bigint"),
        ("vanity_thanks", "dm", "boolean"),
        ("vanity_thanks", "content", "text"),
        ("vanity_thanks", "title", "text"),
        ("vanity_thanks", "description", "text"),
        ("vanity_thanks", "color", "text"),
        ("vanity_thanks", "image", "text"),
        ("vanity_thanks_cooldown", "guild_id", "bigint"),
        ("vanity_thanks_cooldown", "user_id", "bigint"),
        ("vanity_thanks_cooldown", "thanked_at", "bigint"),
    ]


@pytest.mark.parametrize("order", [("Commands", "Event"), ("Event", "Commands")])
async def test_commands_reach_the_listener_in_any_load_order(pool, order):
    from discord.ext import commands as ext

    bot = ext.Bot(command_prefix="-", intents=discord.Intents.none())
    bot.pool = pool
    for name in order:
        await bot.load_extension(f"commands.Vanity.vanity{name}")
    await store.set_roles(pool, GUILD, "discord.gg/traveler", ROLE, LOG_CHANNEL)
    await store.enable(pool, GUILD)
    await vanityCommands.reload(bot)
    assert GUILD in bot.get_cog("OnStatusUpdate").watched
    names = [c.qualified_name for c in bot.tree.walk_commands()]
    assert names == ["vanity", "vanity settings"]


async def test_deleted_role_is_announced_once(env):
    await store.set_roles(env.pool, GUILD, "discord.gg/traveler", 9, LOG_CHANNEL)
    await env.cog.load()
    updates = [update(env, {}, member(env.guild, "gg/traveler")) for _ in range(5)]
    await asyncio.gather(*updates)
    assert env.guild.log.send.await_count == 1


async def test_deleted_role_is_announced_when_the_database_fails(env, monkeypatch):
    await store.set_roles(env.pool, GUILD, "discord.gg/traveler", 9, LOG_CHANNEL)
    await env.cog.load()
    monkeypatch.setattr(store, "drop_roles", AsyncMock(side_effect=OSError))
    await update(env, {}, member(env.guild, "gg/traveler"))
    assert env.guild.log.send.await_count == 1


async def test_overlapping_loads_end_on_what_is_saved(env):
    async def flip(on):
        await (store.enable if on else store.drop_roles)(env.pool, GUILD)
        await env.cog.load()

    await asyncio.gather(*(flip(i % 2 == 0) for i in range(20)))
    await env.cog.load()
    assert list(env.cog.watched) == [
        r["guild_id"] for r in await store.watched(env.pool)
    ]


async def test_one_thanks_for_claims_at_once(env):
    claims = [store.claim_thanks(env.pool, GUILD, USER, 100, 86400) for _ in range(20)]
    assert sum(await asyncio.gather(*claims)) == 1


async def test_count_is_only_read_when_asked_for(env):
    role = MagicMock()
    type(role).members = property(lambda self: 1 / 0)
    who = member(env.guild)
    assert vanityEvent.script("hi {user}", who, role, "l") == "hi u"


async def test_unexpected_color_error_gives_blurple(monkeypatch):
    def failing(*args, **kwargs):
        raise TypeError()

    monkeypatch.setattr(vanityEvent.aiohttp.ClientSession, "get", failing)
    assert await vanityEvent.embed_color("zz", GUILD) == discord.Color.blurple()


async def test_failed_removal_is_still_logged(env):
    after = member(env.guild, "", has_role=True)
    after.remove_roles.side_effect = discord.Forbidden(MagicMock(), "no")
    await update(env, {"status_text": "gg/traveler"}, after)
    assert said(env.guild.log)[2] == "Role removed"


async def test_settings_without_a_log_channel_log_to_the_master_only(env):
    await store.set_roles(env.pool, GUILD, "discord.gg/traveler", ROLE, None)
    await env.cog.load()
    after = await update(env, {}, member(env.guild, "gg/traveler"))
    after.add_roles.assert_awaited_once()
    env.guild.log.send.assert_not_awaited()
    assert env.bot.master.send.await_count == 1


def test_a_saved_link_counts_whenever_the_listener_can_read_it():
    assert vanityCommands.slug_of("https://discord.gg/traveler") == "gg/traveler"
    assert vanityCommands.slug_of("discord.gg/traveler") == "gg/traveler"
    assert vanityCommands.slug_of("traveler") is None
    assert vanityCommands.slug_of(None) is None


async def test_delete_settings_leaves_a_server_turned_on_meanwhile(server, asked):
    await server.pool.execute("DELETE FROM vanity_enabled")
    panel, _ = await open_panel(server)
    await store.enable(server.pool, GUILD)
    before = await rows(server)
    await push(server, panel, "Delete Settings")
    asked.press.edit_original_response.assert_awaited_once_with(
        content=vanityCommands.TURNED_ON_MEANWHILE, view=None
    )
    assert await rows(server) == before


def test_a_link_with_nothing_for_the_listener_to_look_for_has_no_slug():
    assert vanityCommands.slug_of("a..gg/x") is None
