import asyncio
import types
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord.ui import Button, TextDisplay

from cogs import presenceFilter
from commands.Tag import tagCommands, tagEvent
from commands.Tag import tagStore as store
from shared.Utility import designer, panels
from tests.pressing import AMY, BEN, control, press, typed, use
from utils.replies import NO, NOT_YOURS, WENT_WRONG, YES

GUILD, ROLE, LOG_CHANNEL, TAG_SERVER = 111, 222, 333, 999


def payload(user_id, tag_guild, roles, guild_id=GUILD):
    """A member as Discord sends it in a join or update event."""
    return {
        "guild_id": str(guild_id),
        "roles": [str(role) for role in roles],
        "joined_at": "2024-01-01T00:00:00+00:00",
        "flags": 0,
        "user": {
            "id": str(user_id),
            "username": "u",
            "discriminator": "0",
            "avatar": None,
            "primary_guild": {
                "identity_guild_id": str(tag_guild) if tag_guild else None,
                "identity_enabled": bool(tag_guild),
                "tag": "TAG" if tag_guild else None,
                "badge": None,
            },
        },
    }


class Guild:
    id = GUILD
    name = "Guild"
    owner_id = 0

    def __init__(self, state):
        self._state = state
        self._members = {}
        self.role = MagicMock(spec=discord.Role)
        self.role.id = ROLE
        self.role.__ge__ = lambda a, b: False
        self.role.__lt__ = lambda a, b: False
        self.default_role = MagicMock()
        self.default_role.id = GUILD
        self.default_role.__lt__ = lambda a, b: True
        self.log = MagicMock()
        self.log.id = LOG_CHANNEL
        self.log.send = AsyncMock()
        self.me = MagicMock()
        self.me.guild_permissions.manage_roles = True
        self.scans = 0
        self.members = []

    def get_role(self, role_id):
        return self.role if role_id == ROLE else None

    def get_channel(self, channel_id):
        return self.log if channel_id == LOG_CHANNEL else None

    def get_channel_or_thread(self, channel_id):
        return self.get_channel(channel_id)

    def get_member(self, member_id):
        return self._members.get(member_id)

    def fetch_members(self, limit=None):
        self.scans += 1

        async def members():
            for data in self.members:
                yield discord.Member(data=data, guild=self, state=self._state)

        return members()


@pytest.fixture
def discord_side(monkeypatch, no_loops):
    """A bot with one server, and a record of what reaches discord.py."""
    parsed = []
    state = MagicMock()
    state.store_user = lambda data, cache=True: discord.User(state=state, data=data)
    state.raw_presence_flag = False
    events = ("GUILD_MEMBER_ADD", "GUILD_MEMBER_UPDATE", "PRESENCE_UPDATE")
    original = {
        event: (lambda data, event=event: parsed.append((event, data)))
        for event in events
    }
    state.parsers = dict(original)
    guild = Guild(state)
    state._get_guild = lambda guild_id: guild if guild_id == GUILD else None
    bot = MagicMock()
    bot._connection = state
    bot.get_guild = state._get_guild
    master = MagicMock()
    master.send = AsyncMock()
    bot.get_channel = lambda channel_id: master
    bot.wait_until_ready = AsyncMock()
    add, remove = AsyncMock(), AsyncMock()
    monkeypatch.setattr(discord.Member, "add_roles", add)
    monkeypatch.setattr(discord.Member, "remove_roles", remove)
    return types.SimpleNamespace(
        state=state,
        guild=guild,
        bot=bot,
        master=master,
        add=add,
        remove=remove,
        parsed=parsed,
        original=original,
    )


@pytest.fixture
async def env(discord_side, pool):
    """The same, with the server set up for tag roles in Postgres."""
    discord_side.bot.pool = discord_side.pool = pool
    await store.create(pool)
    await store.set_roles(pool, GUILD, TAG_SERVER, ROLE, LOG_CHANNEL)
    await store.enable(pool, GUILD)
    return discord_side


async def start(env):
    cog = tagEvent.TagRoleHandler(env.bot)
    await cog.tag_check.coro(cog)
    return cog


async def settle(cog):
    while cog._tasks:
        await asyncio.gather(*cog._tasks)


async def send(env, cog, event, data):
    env.state.parsers[event](data)
    await settle(cog)


async def test_scans_once_at_start(env):
    env.guild.members = [payload(1, TAG_SERVER, [])]
    cog = await start(env)
    assert env.guild.scans == 1 and env.add.await_count == 1
    await cog.tag_check.coro(cog)
    assert env.guild.scans == 1


async def test_scans_again_after_an_hour_or_new_settings(env):
    cog = await start(env)
    settings, at = cog._last_sweep[GUILD]
    cog._last_sweep[GUILD] = (settings, at - tagEvent.SWEEP_INTERVAL - 1)
    await cog.tag_check.coro(cog)
    assert env.guild.scans == 2
    await store.set_roles(env.pool, GUILD, 555, ROLE, LOG_CHANNEL)
    await cog.tag_check.coro(cog)
    assert env.guild.scans == 3


async def test_update_gives_role_and_logs(env):
    cog = await start(env)
    await send(env, cog, "GUILD_MEMBER_UPDATE", payload(5, TAG_SERVER, []))
    assert env.parsed[-1][0] == "GUILD_MEMBER_UPDATE"
    assert env.add.await_count == 1 and env.remove.await_count == 0
    embed = env.guild.log.send.await_args.kwargs["embed"]
    assert embed.description == "🟢 <@5> is wearing the server tag."
    assert (embed.footer.text, embed.colour.value) == ("Role added", 0x00FF00)
    assert env.master.send.await_count == 1
    assert env.guild._members == {}


async def test_update_removes_role(env):
    cog = await start(env)
    await send(env, cog, "GUILD_MEMBER_UPDATE", payload(5, None, [ROLE]))
    assert env.remove.await_count == 1 and env.add.await_count == 0


async def test_nothing_to_change(env):
    cog = await start(env)
    for data in (
        payload(5, 12345, []),
        payload(6, TAG_SERVER, [ROLE]),
        payload(7, None, []),
    ):
        await send(env, cog, "GUILD_MEMBER_UPDATE", data)
    assert env.add.await_count == 0 and env.remove.await_count == 0


async def test_join_with_tag(env):
    cog = await start(env)
    await send(env, cog, "GUILD_MEMBER_ADD", payload(8, TAG_SERVER, []))
    assert env.add.await_count == 1


async def test_other_server_ignored_and_repeat_skipped(env):
    cog = await start(env)
    await send(env, cog, "GUILD_MEMBER_UPDATE", payload(9, TAG_SERVER, [], 4242))
    assert env.add.await_count == 0
    await send(env, cog, "GUILD_MEMBER_UPDATE", payload(9, TAG_SERVER, []))
    await send(env, cog, "GUILD_MEMBER_UPDATE", payload(9, TAG_SERVER, []))
    assert env.add.await_count == 1


async def test_role_above_bot_is_not_watched(env):
    env.guild.role.__ge__ = lambda a, b: True
    cog = await start(env)
    assert GUILD not in cog._active and env.guild.scans == 0
    assert env.guild.log.send.await_count == 1


async def test_unload_restores_parsers(env):
    cog = await start(env)
    cog.cog_unload()
    assert (
        env.state.parsers["GUILD_MEMBER_UPDATE"] is env.original["GUILD_MEMBER_UPDATE"]
    )


def test_presence_filter(discord_side):
    env = discord_side
    presenceFilter.PresenceFilter(env.bot)
    parse = env.state.parsers["PRESENCE_UPDATE"]
    parse({"guild_id": str(GUILD), "user": {"id": "1"}})
    parse({"guild_id": "77", "user": {"id": "1"}})
    assert env.parsed == []
    env.guild._members[1] = object()
    parse({"guild_id": str(GUILD), "user": {"id": "1"}})
    assert len(env.parsed) == 1
    env.state.raw_presence_flag = True
    parse({"guild_id": "77", "user": {"id": "1"}})
    assert len(env.parsed) == 2


THANKS_CHANNEL = 444


def thanks_channel(env):
    """Adds a channel to the server for thank-you messages and returns it."""
    channel = MagicMock()
    channel.send = AsyncMock()
    log = env.guild.get_channel
    env.guild.get_channel = lambda i: channel if i == THANKS_CHANNEL else log(i)
    return channel


async def test_thanks_in_channel_once_a_day(env):
    channel = thanks_channel(env)
    await store.set_thanks(env.pool, GUILD, THANKS_CHANNEL, False)
    await store.set_message(
        env.pool, GUILD, "hi {mention} {user} {server} {tag}", "T", "", "#ff0000", ""
    )
    cog = await start(env)
    await send(env, cog, "GUILD_MEMBER_UPDATE", payload(5, TAG_SERVER, []))
    content = channel.send.await_args.args[0]
    embed = channel.send.await_args.kwargs["embed"]
    assert content == "hi <@5> u Guild TAG"
    assert (embed.title, embed.description, embed.color.value) == ("T", "", 0xFF0000)
    assert embed.image.url is None

    cog._recent.clear()
    await send(env, cog, "GUILD_MEMBER_UPDATE", payload(5, TAG_SERVER, []))
    assert env.add.await_count == 2 and channel.send.await_count == 1

    await env.pool.execute(
        "UPDATE tag_thanks_cooldown SET thanked_at = thanked_at - 86400"
    )
    cog._recent.clear()
    await send(env, cog, "GUILD_MEMBER_UPDATE", payload(5, TAG_SERVER, []))
    assert channel.send.await_count == 2


async def test_thanks_by_dm_without_embed(env, monkeypatch):
    dm = AsyncMock()
    monkeypatch.setattr(discord.Member, "send", dm)
    await store.set_thanks(env.pool, GUILD, None, True)
    await store.set_message(env.pool, GUILD, "thanks", "", "", "", "")
    cog = await start(env)
    await send(env, cog, "GUILD_MEMBER_UPDATE", payload(5, TAG_SERVER, []))
    assert dm.await_args.args == ("thanks",) and dm.await_args.kwargs == {"embed": None}


async def test_thanks_embed_defaults_to_blurple_with_image(env):
    channel = thanks_channel(env)
    await store.set_thanks(env.pool, GUILD, THANKS_CHANNEL, False)
    await store.set_message(env.pool, GUILD, "", "", "", "", "https://x/y.png")
    cog = await start(env)
    await send(env, cog, "GUILD_MEMBER_UPDATE", payload(5, TAG_SERVER, []))
    embed = channel.send.await_args.kwargs["embed"]
    assert embed.color == discord.Color.blurple()
    assert embed.image.url == "https://x/y.png"


async def test_no_thanks_set_up_starts_no_cooldown(env):
    cog = await start(env)
    await send(env, cog, "GUILD_MEMBER_UPDATE", payload(5, TAG_SERVER, []))
    assert await env.pool.fetchval("SELECT count(*) FROM tag_thanks_cooldown") == 0


async def test_removal_sends_no_thanks(env):
    channel = thanks_channel(env)
    await store.set_thanks(env.pool, GUILD, THANKS_CHANNEL, False)
    cog = await start(env)
    await send(env, cog, "GUILD_MEMBER_UPDATE", payload(5, None, [ROLE]))
    embed = env.guild.log.send.await_args.kwargs["embed"]
    assert embed.description == "🔴 <@5> is not wearing the server tag."
    assert (embed.footer.text, embed.colour.value) == ("Role removed", 0xFF0000)
    assert embed.fields[0].value == f"Guild ({GUILD})"
    assert channel.send.await_count == 0


async def test_incomplete_or_disabled_settings_are_not_watched(env):
    await env.pool.execute("UPDATE tag_roles SET tag_guild_id = NULL")
    cog = await start(env)
    assert cog._active == {}
    await store.set_roles(env.pool, GUILD, TAG_SERVER, ROLE, LOG_CHANNEL)
    await env.pool.execute("DELETE FROM tag_enabled")
    await cog.tag_check.coro(cog)
    assert cog._active == {} and env.guild.scans == 0


async def test_store_disable(env):
    await store.set_thanks(env.pool, GUILD, None, True)
    await store.disable(env.pool, GUILD)
    assert await store.watched(env.pool) == []
    assert await store.thanks(env.pool, GUILD) is None
    assert await store.roles(env.pool, GUILD) is None
    assert await store.enabled(env.pool, GUILD) is False
    await store.enable(env.pool, GUILD)
    await store.disable(env.pool, GUILD)
    assert await env.pool.fetchval("SELECT count(*) FROM tag_enabled") == 0


async def test_set_thanks_keeps_the_message(env):
    await store.set_thanks(env.pool, GUILD, THANKS_CHANNEL, False)
    await store.set_message(env.pool, GUILD, "c", "t", "d", "#000000", "i")
    await store.set_thanks(env.pool, GUILD, None, True)
    row = dict(await store.thanks(env.pool, GUILD))
    assert row == {
        "guild_id": GUILD,
        "channel_id": None,
        "dm": True,
        "content": "c",
        "title": "t",
        "description": "d",
        "color": "#000000",
        "image": "i",
    }


INTRO = (
    "## Tag Roles\nMembers who wear the server tag get a role, and lose it when they"
    " stop wearing the tag."
)
NEEDED = "Not set. Roles are given once the tag, the role and the log channel are set."
NOT_SENT = "**Thank-You**\nNot sent. Pick a thank-you channel or send it by DM."
SENT = "**Thank-You**\nSent {} when a member starts wearing the tag, at most once a day per member."
FRESH = [
    INTRO,
    "**Status**\nTurned off",
    "**Tag**\nNot set",
    "**Role**\nNot set",
    "**Log Channel**\nNot set",
    NOT_SENT,
    "**Thank-You Channel**\nNot set",
    "**Thank-You Message**\nChoose where the thank-you goes first.",
]
SET_UP = [
    "**Tag**\nThe tag of another server",
    "**Role**\n<@&222>",
    "**Log Channel**\n<#333>",
]
OFF_QUESTION = (
    "Turn off tag roles in this server? This deletes the tag, role and log channel "
    "settings and the thank-you message. Members keep the roles they already have."
)
MEMBERS = "Select a member who wears the tag"
LOGS, THANKS = "Select a log channel", "Select a thank-you channel"
DRAFTS = []


@pytest.fixture(autouse=True)
async def closed():
    """Ends the panels and designers a test opened."""
    opened = []
    original = panels.Panel.__init__

    def remember(self, interaction):
        original(self, interaction)
        opened.append(self)

    panels.Panel.__init__ = remember
    yield
    panels.Panel.__init__ = original
    for panel in opened:
        panel.retire()
    while DRAFTS:
        DRAFTS.pop().rest()


def wearer(tag_server=TAG_SERVER, letters="TAG", user=AMY):
    """A member as a select or a command hands it over, wearing a tag or none."""
    tag = SimpleNamespace(id=tag_server, tag=letters)
    return SimpleNamespace(
        id=user,
        mention=f"<@{user}>",
        name="amy",
        primary_guild=tag,
        roles=[],
        top_role=MagicMock(),
    )


def click(env, user=AMY):
    """A press or a command by a member of the test server."""
    it = press(guild=env.guild, guild_id=GUILD, client=env.bot)
    it.user = wearer(user=user)
    return it


def givable(env):
    """Makes the server's role one the bot can give, and gives it."""
    role = env.guild.role
    role.guild, role.managed, role.mention = env.guild.me.guild, False, "<@&222>"
    role.is_default.return_value = False
    return role


def text_channel(env, channel_id, **allowed):
    """Adds a text channel to the server, in which the bot may do everything unless told."""
    made = MagicMock(spec=discord.TextChannel, id=channel_id, send=AsyncMock())
    made.mention = f"<#{channel_id}>"
    may = discord.Permissions(**allowed) if allowed else discord.Permissions.all()
    made.permissions_for.return_value = may
    known = env.guild.get_channel
    env.guild.get_channel = lambda i: made if i == channel_id else known(i)
    return made


async def bare(env):
    """Empties the server's tag settings."""
    await env.pool.execute(
        "DELETE FROM tag_roles; DELETE FROM tag_enabled; DELETE FROM tag_thanks"
    )


async def panel_of(env, user=AMY):
    """Runs /tag settings and gives the panel it answered with."""
    cog = tagCommands.TagCommands(env.bot)
    it = click(env, user)
    await cog.settings.callback(cog, it)
    sent = it.followup.send.await_args.kwargs
    assert sent["ephemeral"] is True
    return sent["view"]


def texts(panel) -> list:
    """Gives the panel's texts from top to bottom."""
    return [i.content for i in panel.walk_children() if isinstance(i, TextDisplay)]


async def push(env, panel, label, user=AMY):
    """Presses a button of the panel and gives the press."""
    await use(panel, control(panel, label), it := click(env, user))
    return it


async def pick(env, panel, placeholder, *chosen):
    """Picks in a select of the panel, by ID or as the member given, and gives the press."""
    it, select = click(env), control(panel, placeholder)
    select._values = [
        SimpleNamespace(id=one) if isinstance(one, int) else one for one in chosen
    ]
    await use(panel, select, it)
    return it


def said(it):
    """The sentence a press was answered with, privately."""
    call = it.followup.send.await_args
    assert call.kwargs == {"ephemeral": True}
    return call.args[0]


async def roles_row(env):
    row = await store.roles(env.pool, GUILD)
    return row and tuple(row)


async def thanks_row(env):
    row = await store.thanks(env.pool, GUILD)
    return row and tuple(row)[1:]


async def turn_off(env, panel, monkeypatch, answer=True):
    """Presses Turn Off and answers its question; gives the answering press and the question."""
    reply = click(env) if answer else None
    monkeypatch.setattr(panels, "confirm", AsyncMock(return_value=reply))
    await push(env, panel, "Turn Off")
    return reply, panels.confirm.await_args.args[1:]


def test_the_only_command_is_settings_for_manage_roles():
    group = tagCommands.TagCommands(MagicMock()).app_command
    assert [command.name for command in group.commands] == ["settings"]
    assert group.name == "tag" and group.guild_only
    (check,) = tagCommands.TagCommands.settings.checks
    allowed = MagicMock()
    allowed.permissions = discord.Permissions(manage_roles=True)
    assert check(allowed) is True
    for lacking in ("manage_roles",):
        refused = MagicMock()
        refused.permissions = discord.Permissions(
            **{"manage_guild": True, lacking: False}
        )
        with pytest.raises(discord.app_commands.MissingPermissions) as error:
            check(refused)
        assert error.value.missing_permissions == [lacking]


async def test_a_refused_command_is_answered_privately(env):
    cog = tagCommands.TagCommands(env.bot)
    it = click(env)
    error = discord.app_commands.MissingPermissions(["manage_roles"])
    await cog.settings.on_error(cog, it, error)
    call = it.response.send_message.await_args
    assert call.kwargs["ephemeral"] is True and "Manage Roles" in call.args[0]


async def test_a_server_with_nothing_saved_opens_turned_off_with_every_setting(env):
    await bare(env)
    panel = await panel_of(env)
    assert texts(panel) == FRESH
    labels = [
        getattr(item, "label", None) or item.placeholder
        for item in panel.walk_children()
        if hasattr(item, "disabled")
    ]
    assert labels == [
        "Turn On",
        MEMBERS,
        "Select a role",
        LOGS,
        "Send by DM",
        THANKS,
        "Edit Message",
    ]
    assert control(panel, "Edit Message").disabled is True
    assert control(panel, "Select a role").default_values == []
    kinds = [discord.ChannelType.text, discord.ChannelType.news]
    assert control(panel, LOGS).channel_types == kinds
    assert control(panel, THANKS).channel_types == kinds
    assert (control(panel, MEMBERS).min_values, control(panel, MEMBERS).max_values) == (
        1,
        1,
    )


async def test_a_server_set_up_and_turned_on_shows_its_values(env):
    await store.set_thanks(env.pool, GUILD, None, True)
    await store.set_message(env.pool, GUILD, "hi", "", "", "", "")
    panel = await panel_of(env)
    assert texts(panel) == [
        INTRO,
        "**Status**\nTurned on",
        *SET_UP,
        SENT.format("by DM"),
        "**Thank-You Channel**\nNot set",
        "**Thank-You Message**\nOpens with a preview.",
    ]
    assert [one.id for one in control(panel, "Select a role").default_values] == [ROLE]
    assert [one.id for one in control(panel, LOGS).default_values] == [LOG_CHANNEL]
    assert control(panel, "Turn Off").style is discord.ButtonStyle.danger
    assert (
        control(panel, "Send in Channel")
        and not control(panel, "Edit Message").disabled
    )


async def test_a_server_saved_by_fischl_vanity_opens_turned_off_with_its_values(env):
    """What /tag migrate was for: settings in Postgres and no row in tag_enabled."""
    text_channel(env, THANKS_CHANNEL)
    await env.pool.execute("DELETE FROM tag_enabled")
    await store.set_thanks(env.pool, GUILD, THANKS_CHANNEL, False)
    await store.set_message(env.pool, GUILD, None, "T", None, "#ff0000", None)
    before = await roles_row(env), await thanks_row(env)
    panel = await panel_of(env)
    assert texts(panel)[1:] == [
        "**Status**\nTurned off",
        *SET_UP,
        SENT.format("in <#444>"),
        "**Thank-You Channel**\n<#444>",
        "**Thank-You Message**\nOpens with a preview.",
        "**Saved Settings**\nKept while tag roles are turned off.",
    ]
    assert await store.watched(env.pool) == []

    it = await push(env, panel, "Turn On")
    it.followup.send.assert_not_awaited()
    assert texts(panel)[1] == "**Status**\nTurned on"
    assert [tuple(row) for row in await store.watched(env.pool)] == [
        (GUILD, TAG_SERVER, ROLE, LOG_CHANNEL)
    ]
    assert (await roles_row(env), await thanks_row(env)) == before
    cog = await start(env)
    assert cog._active == {GUILD: (ROLE, LOG_CHANNEL, TAG_SERVER)}


async def test_the_tag_is_named_by_whose_it_is(env):
    panel = await panel_of(env)
    assert panel.tag_words(None) == NEEDED
    assert panel.tag_words(GUILD) == "This server's tag"
    assert panel.tag_words(TAG_SERVER) == "The tag of another server"
    other = MagicMock()
    other.name = "Harbor"
    env.bot.get_guild = lambda guild_id: other
    assert panel.tag_words(TAG_SERVER) == "The tag of **Harbor**"
    panel.worn[GUILD] = "TVN"
    assert panel.tag_words(GUILD) == "**TVN**, this server's tag"


async def test_everything_is_set_from_the_panel_and_read_by_the_minute_check(env):
    await bare(env)
    givable(env)
    log = text_channel(env, LOG_CHANNEL)
    panel = await panel_of(env)
    await push(env, panel, "Turn On")
    assert texts(panel)[1:5] == [
        "**Status**\nTurned on",
        f"**Tag**\n{NEEDED}",
        f"**Role**\n{NEEDED}",
        f"**Log Channel**\n{NEEDED}",
    ]
    assert await roles_row(env) is None and await store.watched(env.pool) == []

    it = await pick(env, panel, MEMBERS, wearer(GUILD, "TVN", user=9))
    it.followup.send.assert_not_awaited()
    assert await roles_row(env) == (GUILD, None, None)
    assert texts(panel)[2] == "**Tag**\n**TVN**, this server's tag"
    await pick(env, panel, MEMBERS, wearer(TAG_SERVER))
    await pick(env, panel, "Select a role", ROLE)
    assert await roles_row(env) == (TAG_SERVER, ROLE, None)
    it = await pick(env, panel, LOGS, LOG_CHANNEL)
    it.followup.send.assert_not_awaited()
    assert texts(panel)[2:5] == [
        "**Tag**\n**TAG**, the tag of another server",
        "**Role**\n<@&222>",
        "**Log Channel**\n<#333>",
    ]
    assert [tuple(row) for row in await store.watched(env.pool)] == [
        (GUILD, TAG_SERVER, ROLE, LOG_CHANNEL)
    ]

    cog = await start(env)
    await send(env, cog, "GUILD_MEMBER_UPDATE", payload(5, TAG_SERVER, []))
    assert env.add.await_count == 1
    assert log.send.await_args.kwargs["embed"].description == (
        "🟢 <@5> is wearing the server tag."
    )


@pytest.mark.parametrize("tag", [None, SimpleNamespace(id=None, tag=None)])
async def test_a_member_without_a_tag_is_refused_and_nothing_is_saved(env, tag):
    panel = await panel_of(env)
    member = wearer(user=8)
    member.primary_guild = tag
    it = await pick(env, panel, MEMBERS, member)
    assert said(it) == (
        f"{NO} <@8> isn't wearing a server tag. "
        "Choose a member who wears the tag you want."
    )
    assert await roles_row(env) == (TAG_SERVER, ROLE, LOG_CHANNEL)


async def test_a_default_tag_as_discord_sends_it_is_refused(env):
    panel = await panel_of(env)
    member = wearer(user=8)
    member.primary_guild = discord.PrimaryGuild._default(MagicMock())
    assert said(await pick(env, panel, MEMBERS, member)).startswith(f"{NO} <@8> isn't")


async def test_a_role_the_bot_cannot_give_is_refused_and_not_saved(env):
    await env.pool.execute("UPDATE tag_roles SET role_id = 1")
    role = givable(env)
    panel = await panel_of(env)
    role.managed = True
    assert said(await pick(env, panel, "Select a role", ROLE)) == (
        f"{NO} <@&222> is managed by Discord or by another app, so I can't give it to"
        " members. Pick another role."
    )
    role.managed, role.__ge__ = False, lambda a, b: True
    assert said(await pick(env, panel, "Select a role", ROLE)) == (
        f"{NO} I can't give or remove <@&222> because it is not below my highest "
        "role. Move my role above it in the server's role list."
    )
    role.__ge__ = lambda a, b: False
    env.guild.me.guild_permissions.manage_roles = False
    assert said(await pick(env, panel, "Select a role", ROLE)) == (
        f"{NO} I need the **Manage Roles** permission to give <@&222>."
    )
    assert await roles_row(env) == (TAG_SERVER, 1, LOG_CHANNEL)
    assert "**Role**\nA role that was deleted. Pick another one." in texts(panel)


@pytest.mark.parametrize("which", [LOGS, THANKS])
async def test_a_channel_the_bot_cannot_post_embeds_in_is_refused(env, which):
    text_channel(env, 31, view_channel=True, send_messages=True)
    panel = await panel_of(env)
    assert said(await pick(env, panel, which, 31)) == (
        f"{NO} I can't use <#31>. I need the **Embed Links** permission there."
    )
    assert await roles_row(env) == (TAG_SERVER, ROLE, LOG_CHANNEL)
    assert await thanks_row(env) is None


async def test_clearing_the_role_or_log_channel_stops_the_roles_and_says_so(env):
    panel = await panel_of(env)
    await pick(env, panel, "Select a role")
    assert await roles_row(env) == (TAG_SERVER, None, LOG_CHANNEL)
    assert f"**Role**\n{NEEDED}" in texts(panel)
    await pick(env, panel, LOGS)
    assert await roles_row(env) == (TAG_SERVER, None, None)
    assert await store.enabled(env.pool, GUILD) is True
    assert (await start(env))._active == {}


async def test_a_deleted_role_or_channel_is_named_as_deleted(env):
    await env.pool.execute("UPDATE tag_roles SET role_id = 1, log_channel_id = 2")
    await store.set_thanks(env.pool, GUILD, 3, False)
    panel = await panel_of(env)
    assert texts(panel)[3:7] == [
        "**Role**\nA role that was deleted. Pick another one.",
        "**Log Channel**\nA channel that was deleted. Pick another one.",
        SENT.format("in <#3>"),
        "**Thank-You Channel**\nA channel that was deleted. Pick another one.",
    ]
    assert control(panel, "Select a role").default_values == []


async def test_another_members_press_changes_nothing(env):
    panel = await panel_of(env)
    for label in ("Turn Off", "Send by DM", "Select a role"):
        it = click(env, BEN)
        await use(panel, control(panel, label), it)
        it.response.send_message.assert_awaited_once_with(NOT_YOURS, ephemeral=True)
    assert await roles_row(env) == (TAG_SERVER, ROLE, LOG_CHANNEL)
    assert await thanks_row(env) is None


async def test_the_thank_you_goes_by_dm_or_in_a_channel_and_keeps_its_message(env):
    text_channel(env, THANKS_CHANNEL)
    panel = await panel_of(env)
    await pick(env, panel, THANKS)
    assert await thanks_row(env) is None

    await push(env, panel, "Send by DM")
    assert await thanks_row(env) == (None, True, None, None, None, None, None)
    assert texts(panel)[5:] == [
        SENT.format("by DM"),
        "**Thank-You Channel**\nNot set",
        "**Thank-You Message**\nNot written yet.",
    ]
    await store.set_message(env.pool, GUILD, "c", "t", "d", "#000000", "i")
    message = ("c", "t", "d", "#000000", "i")

    await pick(env, panel, THANKS, THANKS_CHANNEL)
    assert await thanks_row(env) == (THANKS_CHANNEL, False, *message)
    assert texts(panel)[5:7] == [
        SENT.format("in <#444>"),
        "**Thank-You Channel**\n<#444>",
    ]
    assert [one.id for one in control(panel, THANKS).default_values] == [THANKS_CHANNEL]

    await push(env, panel, "Send by DM")
    assert await thanks_row(env) == (THANKS_CHANNEL, True, *message)
    assert texts(panel)[5:7] == [
        SENT.format("by DM"),
        "**Thank-You Channel**\n<#444>, not used while the thank-you goes by DM",
    ]
    await push(env, panel, "Send in Channel")
    assert await thanks_row(env) == (THANKS_CHANNEL, False, *message)

    needs = (
        f"{NO} The thank-you needs somewhere to go. Pick a channel or send it by DM."
    )
    assert said(await pick(env, panel, THANKS)) == needs
    assert await thanks_row(env) == (THANKS_CHANNEL, False, *message)

    await push(env, panel, "Send by DM")
    await pick(env, panel, THANKS)
    assert await thanks_row(env) == (None, True, *message)
    assert said(await push(env, panel, "Send in Channel")) == needs
    assert await thanks_row(env) == (None, True, *message)


async def test_a_thank_you_set_in_the_panel_is_sent_by_the_listener(env):
    channel = text_channel(env, THANKS_CHANNEL)
    panel = await panel_of(env)
    await pick(env, panel, THANKS, THANKS_CHANNEL)
    screen = await design(env, panel)
    await write(env, screen, "hi {mention}", "T", "")
    await use(screen, control(screen, "Save"), click(env))
    cog = await start(env)
    await send(env, cog, "GUILD_MEMBER_UPDATE", payload(5, TAG_SERVER, []))
    assert channel.send.await_args.args == ("hi <@5>",)
    embed = channel.send.await_args.kwargs["embed"]
    assert (embed.title, embed.color) == ("T", discord.Color.blurple())


async def design(env, panel):
    """Presses Edit Message and gives the designer's first screen."""
    it = await push(env, panel, "Edit Message")
    shown = it.followup.send.await_args.kwargs
    assert shown["ephemeral"] is True
    DRAFTS.append(shown["view"].editor)
    return shown["view"]


async def write(env, screen, *typed_texts):
    """Types the message text, title and description in the designer; gives the form's press."""
    await use(screen, control(screen, "Edit Text"), it := click(env))
    sent = click(env)
    await typed(it.response.send_modal.await_args.args[0], *typed_texts).on_submit(sent)
    return sent


@pytest.mark.parametrize(
    "stored",
    [
        (None, None, None, None, None),
        ("c", "t", "d", "#00ff00", "https://x/y.png"),
        ("", "T", "", "", ""),
        ("hi", None, None, "red", None),
        ("hi", "t", None, "#FF0000", None),
    ],
)
async def test_opening_and_saving_the_message_changes_nothing_stored(env, stored):
    await store.set_thanks(env.pool, GUILD, None, True)
    await store.set_message(env.pool, GUILD, *stored)
    panel = await panel_of(env)
    screen = await design(env, panel)
    if not any(stored):
        await write(env, screen, "hello", "", "")
        stored = ("hello", None, None, None, None)
    await use(screen, control(screen, "Save"), it := click(env))
    it.delete_original_response.assert_awaited_once_with()
    it.followup.send.assert_not_awaited()
    assert await thanks_row(env) == (None, True, *stored)


async def test_the_designer_shows_the_placeholders_filled_and_saves_them_as_typed(env):
    await store.set_thanks(env.pool, GUILD, None, True)
    await store.set_message(env.pool, GUILD, "old", "T", "", "#ff0000", "")
    panel = await panel_of(env)
    screen = await design(env, panel)
    note = screen.editor.screen.shown()["embeds"][-1]
    assert note.title == "Thank-You Message"
    for line in (
        "`{mention}` mentions the member",
        "`{user}` is the member's username",
        "`{server}` is the server's name",
        "`{tag}` is the tag the member wears",
    ):
        assert line in note.description
    assert [i.label for i in screen.children if isinstance(i, Button)] == [
        "Edit Text",
        "Edit Images",
        "Save",
        "Cancel",
    ]
    sent = await write(env, screen, "{mention} {user} {server} {tag}", "T", "")
    assert sent.response.edit_message.await_args.kwargs["content"] == (
        f"<@{AMY}> amy Guild TAG"
    )
    panel.member.primary_guild = discord.PrimaryGuild._default(MagicMock())
    assert panel.fill("{tag}") == "No Tag"
    await use(screen, control(screen, "Save"), it := click(env))
    assert await thanks_row(env) == (
        None,
        True,
        "{mention} {user} {server} {tag}",
        "T",
        "",
        "#ff0000",
        "",
    )
    assert "**Thank-You Message**\nOpens with a preview." in texts(panel)


async def test_a_message_is_not_saved_once_the_thank_you_was_deleted(env):
    await store.set_thanks(env.pool, GUILD, None, True)
    panel = await panel_of(env)
    screen = await design(env, panel)
    await write(env, screen, "hello", "", "")
    await store.disable(env.pool, GUILD)
    await use(screen, control(screen, "Save"), it := click(env))
    assert said(it) == (
        f"{NO} Choose where the thank-you goes first, then write its message."
    )
    assert await thanks_row(env) is None
    it.delete_original_response.assert_not_awaited()

    panel = await panel_of(env)
    button = control(panel, "Edit Message")
    assert button.disabled is True
    assert said(await push(env, panel, "Edit Message")).startswith(f"{NO} Choose where")


async def test_turning_off_asks_then_deletes_what_disable_deleted(env, monkeypatch):
    await store.set_thanks(env.pool, GUILD, None, True)
    await store.claim_thanks(env.pool, GUILD, 5, 1000.0, 86400)
    panel = await panel_of(env)
    reply, asked = await turn_off(env, panel, monkeypatch)
    assert asked == (OFF_QUESTION, "Turn Off")
    reply.edit_original_response.assert_awaited_once_with(
        content=f"{YES} Tag Roles turned off.", view=None
    )
    assert texts(panel) == FRESH
    for table in ("tag_enabled", "tag_roles", "tag_thanks"):
        assert await env.pool.fetchval(f"SELECT count(*) FROM {table}") == 0
    assert await env.pool.fetchval("SELECT count(*) FROM tag_thanks_cooldown") == 1


async def test_turning_off_deletes_nothing_when_cancelled(env, monkeypatch):
    await store.set_thanks(env.pool, GUILD, None, True)
    panel = await panel_of(env)
    await turn_off(env, panel, monkeypatch, answer=False)
    assert texts(panel)[1] == "**Status**\nTurned on"
    assert len(await store.watched(env.pool)) == 1
    assert await store.thanks(env.pool, GUILD) is not None


@pytest.mark.parametrize("left", ["tag_thanks", "tag_enabled"])
async def test_turning_off_clears_a_server_left_half_set_up(env, monkeypatch, left):
    await store.set_thanks(env.pool, GUILD, None, True)
    for table in {"tag_roles", "tag_thanks"} - {left}:
        await env.pool.execute(f"DELETE FROM {table}")
    panel = await panel_of(env)
    await turn_off(env, panel, monkeypatch)
    assert texts(panel) == FRESH
    assert await store.enabled(env.pool, GUILD) is False
    assert await store.thanks(env.pool, GUILD) is None


async def test_turning_off_that_fails_gets_the_apology(env, monkeypatch):
    panel = await panel_of(env)
    monkeypatch.setattr(store, "disable", AsyncMock(side_effect=OSError("secret")))
    reply, _ = await turn_off(env, panel, monkeypatch)
    reply.edit_original_response.assert_awaited_once_with(content=WENT_WRONG, view=None)
    assert texts(panel)[1] == "**Status**\nTurned on"


@pytest.mark.parametrize(
    "failing, label",
    [("enable", "Turn On"), ("set_thanks", "Send by DM"), ("set_roles", MEMBERS)],
)
async def test_a_press_answers_when_the_database_fails(
    env, monkeypatch, failing, label
):
    await env.pool.execute("DELETE FROM tag_enabled")
    panel = await panel_of(env)
    monkeypatch.setattr(store, failing, AsyncMock(side_effect=OSError("secret")))
    it, item = click(env), control(panel, label)
    item._values = [wearer()]
    await use(panel, item, it)
    assert said(it) == WENT_WRONG
    assert await store.enabled(env.pool, GUILD) is False


def holder(role=None, tag_server=TAG_SERVER):
    """A member the bot already holds, who wears a tag."""
    made = wearer(tag_server, user=7)
    made.roles, made.add_roles = [role] if role else [], AsyncMock()
    return made


async def test_turning_on_gives_the_role_to_wearers_the_bot_already_holds(env):
    await env.pool.execute("DELETE FROM tag_enabled")
    new, has, other = holder(), holder(env.guild.role), holder(tag_server=12345)
    env.guild.members = [new, has, other]
    panel = await panel_of(env)
    await pick(env, panel, "Select a role", ROLE)
    new.add_roles.assert_not_awaited()

    await push(env, panel, "Turn On")
    new.add_roles.assert_awaited_once_with(env.guild.role)
    has.add_roles.assert_not_awaited()
    other.add_roles.assert_not_awaited()
    line = env.guild.log.send.await_args.kwargs["embed"]
    assert line.description == "🟢 <@7> was already wearing the server tag."
    assert (line.footer.text, line.colour.value) == ("Role added", 0x00FF00)
    assert env.guild.log.send.await_count == 1

    await pick(env, panel, LOGS, LOG_CHANNEL)
    assert new.add_roles.await_count == 2


async def test_a_role_that_cannot_be_given_on_turning_on_still_turns_on(env):
    await env.pool.execute("DELETE FROM tag_enabled")
    member = holder()
    member.add_roles.side_effect = discord.Forbidden(MagicMock(status=403), "no")
    env.guild.members = [member, holder()]
    panel = await panel_of(env)
    it = await push(env, panel, "Turn On")
    it.followup.send.assert_not_awaited()
    assert texts(panel)[1] == "**Status**\nTurned on"
    env.guild.log.send.assert_not_awaited()


async def test_the_panel_fits_one_message_at_its_longest(env):
    await store.set_thanks(env.pool, GUILD, THANKS_CHANNEL, True)
    await env.pool.execute("UPDATE tag_roles SET role_id = NULL, log_channel_id = NULL")
    panel = await panel_of(env)
    panel.worn[TAG_SERVER] = "WXYZ"
    other = MagicMock()
    other.name = "N" * 100
    env.bot.get_guild = lambda guild_id: other
    panel.expired = True
    panel.draw()
    assert len(list(panel.walk_children())) <= 40


async def test_thanks_without_a_message_sends_an_empty_one(env):
    channel = thanks_channel(env)
    await store.set_thanks(env.pool, GUILD, THANKS_CHANNEL, False)
    cog = await start(env)
    await send(env, cog, "GUILD_MEMBER_UPDATE", payload(5, TAG_SERVER, []))
    channel.send.assert_awaited_once_with("", embed=None)


async def test_thanks_still_sent_when_the_cooldown_cannot_be_read(env, monkeypatch):
    channel = thanks_channel(env)
    await store.set_thanks(env.pool, GUILD, THANKS_CHANNEL, False)
    cog = await start(env)
    monkeypatch.setattr(store, "claim_thanks", AsyncMock(side_effect=OSError))
    await send(env, cog, "GUILD_MEMBER_UPDATE", payload(5, TAG_SERVER, []))
    assert channel.send.await_count == 1


@pytest.mark.parametrize("column", ["role_id", "log_channel_id"])
async def test_settings_missing_a_role_or_channel_are_not_watched(env, column):
    await env.pool.execute(f"UPDATE tag_roles SET {column} = NULL")
    cog = await start(env)
    assert cog._active == {}


async def test_only_one_of_many_claims_at_once_wins(env):
    claims = [store.claim_thanks(env.pool, GUILD, 5, 1000.0, 86400) for _ in range(20)]
    assert sum(await asyncio.gather(*claims)) == 1
    assert await store.claim_thanks(env.pool, GUILD, 5, 1000.0 + 86400, 86400) is True
    assert await store.claim_thanks(env.pool, GUILD, 5, 1000.0 + 86401, 86400) is False


async def test_role_above_the_bot_is_reported_in_the_log(env):
    env.guild.role.__ge__ = lambda a, b: True
    env.guild.role.mention = "<@&222>"
    cog = await start(env)
    embed = env.guild.log.send.await_args.kwargs["embed"]
    assert embed.description == (
        f"{NO} I can't give or remove <@&222> because it is not below my highest role. "
        "Move my role above it in the server's role list."
    )
    assert cog._active == {}


async def test_a_saved_but_off_server_can_delete_its_settings_as_disable_did(
    env, monkeypatch
):
    await env.pool.execute("DELETE FROM tag_enabled")
    panel = await panel_of(env)
    assert not panel.on
    reply = click(env)
    monkeypatch.setattr(panels, "confirm", AsyncMock(return_value=reply))
    await push(env, panel, "Delete Settings")
    assert panels.confirm.await_args.args[1:] == (
        f"Delete the saved tag role settings? {tagCommands.DELETES}",
        "Delete",
    )
    reply.edit_original_response.assert_awaited_once_with(
        content=f"{YES} The saved tag role settings were deleted.", view=None
    )
    assert await roles_row(env) is None and await thanks_row(env) is None
    assert "Delete Settings" not in [
        getattr(item, "label", None) for item in panel.walk_children()
    ]


async def test_delete_settings_is_not_shown_while_on_or_with_nothing_saved(env):
    labels = lambda panel: [getattr(i, "label", None) for i in panel.walk_children()]
    assert "Delete Settings" not in labels(await panel_of(env))
    await bare(env)
    assert "Delete Settings" not in labels(await panel_of(env))


async def test_a_role_not_below_the_members_own_is_refused_unless_they_own_the_server(
    env,
):
    role = givable(env)
    role.__ge__ = lambda a, b: b is not env.guild.me.top_role
    before = await roles_row(env)
    panel = await panel_of(env)
    assert said(await pick(env, panel, "Select a role", ROLE)) == (
        f"{NO} You can only choose a role below your own highest role. Pick another"
        " role."
    )
    assert await roles_row(env) == before


async def test_delete_settings_leaves_a_server_turned_on_meanwhile(env, monkeypatch):
    await env.pool.execute("DELETE FROM tag_enabled")
    panel = await panel_of(env)
    await store.enable(env.pool, GUILD)
    before = await roles_row(env)
    reply = click(env)
    monkeypatch.setattr(panels, "confirm", AsyncMock(return_value=reply))
    await push(env, panel, "Delete Settings")
    reply.edit_original_response.assert_awaited_once_with(
        content=tagCommands.TURNED_ON_MEANWHILE, view=None
    )
    assert await store.enabled(env.pool, GUILD) and await roles_row(env) == before
