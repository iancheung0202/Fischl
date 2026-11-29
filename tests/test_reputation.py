import asyncio
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from commands.CoOp import coOpSettings, coOpStore, coOpSystem
from commands.CoOp import reputationStore as store
from commands.CoOp import reputationSystem
from shared.Utility import panels
from tests.pressing import AMY, BEN, control, press, typed, use
from tests.test_coop import (  # noqa: F401
    admin,
    answering,
    look,
    no_timers_left,
    pick,
    selects,
    send_form,
    server,
    told,
)
from utils.replies import CANCELLED, NO, NOT_YOURS, WENT_WRONG, YES

GUILD, OTHER, AUTHOR, MEMBER, ROLE = 10, 11, 50, 60, 70
TABLES = ("reputation_servers", "reputation_roles", "reputation_points")


@pytest.fixture
async def cog(pool):
    bot = MagicMock()
    bot.pool = pool
    found = reputationSystem.ReputationSystem(bot)
    await found.cog_load()
    return found


def member(user_id):
    found = MagicMock()
    found.id = user_id
    found.name = f"user{user_id}"
    found.add_roles = AsyncMock()
    found.guild.get_role = role
    return found


def role(role_id):
    found = MagicMock()
    found.id = role_id
    found.mention = f"<@&{role_id}>"
    return found


def message(content, guild=GUILD, gone=()):
    found = MagicMock()
    found.content = content
    found.author = member(AUTHOR)
    found.author.bot = False
    found.guild.id = guild
    members = {}

    async def fetch(user_id):
        if user_id in gone:
            raise discord.NotFound(MagicMock(status=404), "gone")
        return members.setdefault(user_id, member(user_id))

    found.guild.fetch_member = fetch
    found.members = members
    found.channel.send = AsyncMock()
    found.reply = AsyncMock()
    return found


def sent(found):
    return found.channel.send.await_args.args[0]


async def test_store_keeps_settings_rewards_and_points(pool):
    await store.create(pool)
    assert await store.max_rep(pool, GUILD) is None
    assert await store.enable(pool, GUILD, 5) is True
    assert await store.enable(pool, GUILD, 9) is False
    assert await store.max_rep(pool, GUILD) == 9
    assert await store.add_reward(pool, GUILD, 2, 30) is True
    assert await store.add_reward(pool, GUILD, 1, 10) is True
    assert await store.add_reward(pool, GUILD, 1, 99) is False
    assert await store.rewards(pool, GUILD) == {1: 10, 2: 30}
    assert list(await store.rewards(pool, GUILD)) == [1, 2]
    assert await store.remove_reward(pool, GUILD, 2) is True
    assert await store.remove_reward(pool, GUILD, 2) is False
    assert await store.points(pool, GUILD, MEMBER) == 0
    assert await store.give(pool, GUILD, MEMBER, 3) == 3
    assert await store.give(pool, GUILD, MEMBER, 4) == 7
    assert await store.points(pool, OTHER, MEMBER) == 0
    assert await store.disable(pool, GUILD) is True
    assert await store.disable(pool, GUILD) is False
    assert await store.rewards(pool, GUILD) == {}
    assert await store.points(pool, GUILD, MEMBER) == 7


async def test_reps_given_together_all_count(pool):
    await store.create(pool)
    await asyncio.gather(*(store.give(pool, GUILD, MEMBER, 1) for _ in range(40)))
    assert await store.points(pool, GUILD, MEMBER) == 40


@pytest.mark.parametrize("content", ["-rep", "-toprep", f"-giverep <@{MEMBER}> 1"])
async def test_nothing_is_said_with_the_system_off(cog, content):
    found = message(content)
    await cog.on_message(found)
    found.channel.send.assert_not_awaited()
    found.reply.assert_not_awaited()


@pytest.mark.parametrize(
    "content", ["hello", "-", "-help", "rep", "-report", "-reps", "-toprepeat 3"]
)
async def test_other_messages_do_not_reach_the_database(content):
    bot = MagicMock()
    bot.pool = None
    await reputationSystem.ReputationSystem(bot).on_message(message(content))


async def test_rep_shows_the_named_member_or_the_author(cog, pool):
    await store.enable(pool, GUILD, 999)
    await store.give(pool, GUILD, MEMBER, 4)
    found = message(f"-rep <@{MEMBER}>")
    await cog.on_message(found)
    assert sent(found) == f"**user{MEMBER}** has **4 rep points**."
    for content in ("-rep", "-rep nobody", f"-REP <@{MEMBER}>"[:4]):
        found = message(content)
        await cog.on_message(found)
        assert sent(found) == f"**user{AUTHOR}** has **0 rep points**."


async def test_giverep_adds_up_and_gives_the_role_once(cog, pool):
    await store.enable(pool, GUILD, 5)
    await store.add_reward(pool, GUILD, ROLE, 6)
    found = message(f"-giverep <@{MEMBER}> 5")
    await cog.on_message(found)
    assert sent(found) == (
        f"{YES} Gave **5 rep points** to **user{MEMBER}**. They now have **5**."
    )
    assert found.channel.send.await_args.kwargs["embeds"] == []
    found.members[MEMBER].add_roles.assert_not_awaited()
    found = message(f"-giverep {MEMBER} 2")
    await cog.on_message(found)
    assert sent(found).endswith("They now have **7**.")
    (embed,) = found.channel.send.await_args.kwargs["embeds"]
    assert embed.description == (f"🎉 **user{MEMBER}** earned the <@&{ROLE}> role!")
    found.members[MEMBER].add_roles.assert_awaited_once()
    found = message(f"-giverep {MEMBER} 2")
    await cog.on_message(found)
    assert found.channel.send.await_args.kwargs["embeds"] == []
    assert await store.points(pool, GUILD, MEMBER) == 9
    assert await store.points(pool, OTHER, MEMBER) == 0


@pytest.mark.parametrize(
    "content, said",
    [
        ("-giverep", reputationSystem.USAGE),
        (f"-giverep <@{MEMBER}>", reputationSystem.USAGE),
        (f"-giverep <@{MEMBER}> lots", reputationSystem.USAGE),
        (
            f"-giverep <@{MEMBER}> 6",
            f"{NO} You can give at most 5 rep points at once.",
        ),
        (f"-giverep <@{AUTHOR}> 1", f"{NO} You can't give rep points to yourself."),
        (f"-giverep <@{MEMBER}> 0", f"{NO} Give at least 1 rep point."),
    ],
)
async def test_giverep_refuses(cog, pool, content, said):
    assert reputationSystem.USAGE == (
        f"{NO} Use `-giverep @member amount`, for example `-giverep @Fischl 1`."
    )
    await store.enable(pool, GUILD, 5)
    found = message(content)
    await cog.on_message(found)
    found.reply.assert_awaited_once_with(said)
    assert await pool.fetchval("SELECT count(*) FROM reputation_points") == 0


async def test_toprep_lists_this_server_and_skips_members_who_left(cog, pool):
    await store.enable(pool, GUILD, 999)
    for user_id, amount in ((1, 5), (2, 9), (3, 7)):
        await store.give(pool, GUILD, user_id, amount)
    await store.give(pool, OTHER, 4, 100)
    found = message("-toprep 2", gone={3})
    await cog.on_message(found)
    embed = found.channel.send.await_args.kwargs["embed"]
    assert embed.title == "Reputation Leaderboard - Top 2"
    assert embed.description == "1. **user2** - **9**\n"
    found = message("-toprep")
    await cog.on_message(found)
    embed = found.channel.send.await_args.kwargs["embed"]
    assert embed.title == "Reputation Leaderboard - Top 10"
    assert embed.description == (
        "1. **user2** - **9**\n2. **user3** - **7**\n3. **user1** - **5**\n"
    )
    found = message("-toprep", guild=OTHER + 1)
    await store.enable(pool, OTHER + 1, 999)
    await cog.on_message(found)
    assert sent(found) == "Nobody in this server has rep points yet."


INTRO = (
    "Members give each other rep points with `/rep give` or "
    "`-giverep`, see them with `/rep show` and `/rep top` or `-rep` and `-toprep`, "
    "and earn roles for them."
)
ADD = [
    "Select a role, then type the rep points a member needs " "for it.",
    "<Select a role to add>",
]
NEEDS_COOP = "*Turn on co-op to add or remove role rewards.*"
OFF, ON = f"## ⭐ Reputation\n{NO} **Off**", f"## ⭐ Reputation\n{YES} **On**"
EMPTY = [OFF, "[Turn On]", INTRO, "Press **Turn On** to set it up."]
BOTH = f"{NO} Turn on both co-op and reputation before you {{}} a reward."
BAD_NUMBER = f"{NO} {{}} must be a whole number from 1 up."


def body(panel):
    """Gives the panel's lines above Back, which every state of it ends with."""
    shown = look(panel)
    assert shown[-1] == "[Back]"
    return shown[:-1]


def limit(most):
    """Gives the panel's lines for a gift limit."""
    return [f"**Gift Limit:** Up to {most} at once", "[Change Limit]"]


async def settings(pool, coop=True, guild=None, user=None):
    """Opens the reputation panel from /co-op settings; gives it and the interaction."""
    await store.create(pool)
    await coOpStore.create(pool)
    if coop:
        await coOpStore.enable(pool, GUILD, 20, 1, 2, 3, 4)
    it = admin(pool, guild or server(roles=(70, 71, 72)))
    await coOpSystem.CoOp.coop_settings.callback(MagicMock(), it)
    first = it.followup.send.await_args.kwargs["view"]
    it = admin(pool, it.guild)
    await use(first, control(first, "Manage Reputation"), it)
    return it.edit_original_response.await_args.kwargs["view"], it


async def add(panel, it, role_id, cost):
    """Selects a role to add as a reward and types its rep points; gives the sent form."""
    pressed = await pick(panel, 0, role_id, admin(it.client.pool, it.guild))
    modal = pressed.response.send_modal.await_args.args[0]
    assert modal.title == "Add Role Reward"
    assert [box.label for box in modal.children] == ["Rep Points Needed"]
    sent = admin(it.client.pool, it.guild)
    await typed(modal, cost).on_submit(sent)
    return sent


async def test_a_new_server_turns_on_and_starts_with_the_usual_limit(pool):
    panel, it = await settings(pool, coop=False)
    assert body(panel) == EMPTY
    pressed = admin(pool, it.guild)
    await use(panel, control(panel, "Turn On"), pressed)
    assert told(pressed) == [] and await store.max_rep(pool, GUILD) == 999
    assert body(panel) == [
        ON,
        "[Turn Off]",
        INTRO,
        *limit("999 rep points"),
        NEEDS_COOP,
    ]
    await coOpStore.enable(pool, GUILD, 20, 1, 2, 3, 4)
    await panel.refresh()
    assert body(panel)[5:] == ADD


async def test_turn_on_pressed_on_an_old_panel_keeps_the_limit_set_since(pool):
    panel, it = await settings(pool)
    await store.enable(pool, GUILD, 5)
    await use(panel, control(panel, "Turn On"), admin(pool, it.guild))
    assert await store.max_rep(pool, GUILD) == 5


async def test_a_server_set_up_with_the_old_buttons_opens_as_it_is(pool):
    await store.create(pool)
    await store.enable(pool, GUILD, 1)
    await store.add_reward(pool, GUILD, 71, 30)
    await store.add_reward(pool, GUILD, 70, 1)
    await store.add_reward(pool, GUILD, 99, -4)
    saved = [await pool.fetch(f"SELECT * FROM {table}") for table in TABLES]
    panel, _ = await settings(pool)
    assert body(panel) == [
        ON,
        "[Turn Off]",
        INTRO,
        *limit("1 rep point"),
        *ADD,
        "**1:** <@&99> at -4 rep points, a role that no longer exists",
        "[Remove Reward]",
        "**2:** <@&70> at 1 rep point",
        "[Remove Reward]",
        "**3:** <@&71> at 30 rep points",
        "[Remove Reward]",
    ]
    assert [await pool.fetch(f"SELECT * FROM {table}") for table in TABLES] == saved


async def test_the_limit_is_changed_in_a_form_and_read_by_giverep(cog, pool):
    await store.enable(pool, GUILD, 5)
    panel, it = await settings(pool)
    button = control(panel, "Change Limit")
    pressed = admin(pool, it.guild)
    await use(panel, button, pressed)
    modal = pressed.response.send_modal.await_args.args[0]
    assert (modal.title, [(box.label, box.default) for box in modal.children]) == (
        "Gift Limit",
        [("Most Rep Points per Gift", "5")],
    )
    for bad in ("lots", "0", "-3", "1.5", str(2**63)):
        sent = await send_form(panel, "Change Limit", admin(pool, it.guild), bad)
        assert told(sent) == [BAD_NUMBER.format("The limit")]
    assert await store.max_rep(pool, GUILD) == 5
    sent = await send_form(panel, "Change Limit", admin(pool, it.guild), " 20 ")
    assert told(sent) == [] and await store.max_rep(pool, GUILD) == 20
    assert body(panel)[3] == "**Gift Limit:** Up to 20 rep points at once"

    found = message(f"-giverep <@{MEMBER}> 21")
    await cog.on_message(found)
    found.reply.assert_awaited_once_with(
        f"{NO} You can give at most 20 rep points at once."
    )
    found = message(f"-giverep <@{MEMBER}> 20")
    await cog.on_message(found)
    assert await store.points(pool, GUILD, MEMBER) == 20


async def test_a_limit_sent_after_reputation_was_turned_off_does_not_turn_it_on(pool):
    await store.create(pool)
    await store.enable(pool, GUILD, 5)
    panel, it = await settings(pool)
    pressed = admin(pool, it.guild)
    await use(panel, control(panel, "Change Limit"), pressed)
    modal = typed(pressed.response.send_modal.await_args.args[0], "9")
    await store.disable(pool, GUILD)
    sent = admin(pool, it.guild)
    await modal.on_submit(sent)
    assert told(sent) == [f"{NO} Reputation is off in this server. Turn it on first."]
    assert await store.max_rep(pool, GUILD) is None


async def test_a_reward_is_added_by_selecting_its_role_and_given_by_giverep(cog, pool):
    await store.enable(pool, GUILD, 5)
    panel, it = await settings(pool)
    for bad in ("many", "0", "-2", str(2**63)):
        sent = await add(panel, it, 70, bad)
        assert told(sent) == [BAD_NUMBER.format("The rep points needed")]
    assert await store.rewards(pool, GUILD) == {}
    sent = await add(panel, it, 70, "5")
    assert told(sent) == [] and await store.rewards(pool, GUILD) == {70: 5}
    assert body(panel)[7:] == [
        "**1:** <@&70> at 5 rep points",
        "[Remove Reward]",
    ]
    assert selects(panel)[0].default_values == []
    sent = await add(panel, it, 70, "8")
    assert told(sent) == [
        f"{NO} <@&70> is already a reward in this server. Remove it first to "
        "change its rep points."
    ]
    assert await store.rewards(pool, GUILD) == {70: 5}

    found = message(f"-giverep <@{MEMBER}> 5")
    await cog.on_message(found)
    found.members[MEMBER].add_roles.assert_awaited_once()


async def test_a_role_i_cannot_give_is_refused_as_a_reward(pool):
    await store.create(pool)
    await store.enable(pool, GUILD, 5)
    panel, it = await settings(pool)
    it.guild.get_role(71).managed = True
    pressed = await pick(panel, 0, 71, admin(pool, it.guild))
    pressed.response.send_modal.assert_not_awaited()
    assert told(pressed) == [
        f"{NO} <@&71> is managed by Discord or by another app, so I can't give it "
        "to members. Pick another role."
    ]
    it.guild.get_role(72).__ge__ = lambda self, other: True
    pressed = await pick(panel, 0, 72, admin(pool, it.guild))
    assert told(pressed)[0].startswith(f"{NO} I can't give or remove <@&72>")
    pressed = await pick(panel, 0, 12345, admin(pool, it.guild))
    assert told(pressed) == [f"{NO} I couldn't find that role. Pick another one."]
    assert await store.rewards(pool, GUILD) == {}


async def test_removing_a_reward_asks_first(pool):
    await store.create(pool)
    await store.enable(pool, GUILD, 5)
    await store.add_reward(pool, GUILD, 70, 1)
    await store.add_reward(pool, GUILD, 71, 9)
    panel, it = await settings(pool)
    pressed = answering(admin(pool, it.guild), yes=False)
    await use(panel, control(panel, "Remove Reward"), pressed)
    assert (pressed.question, pressed.button) == (
        "⚠️ Remove the <@&70> reward (1 rep point)? Members who already earned the "
        "role keep it.",
        "Remove Reward",
    )
    pressed.pressed.response.edit_message.assert_awaited_once_with(
        content=CANCELLED, view=None
    )
    assert await store.rewards(pool, GUILD) == {70: 1, 71: 9}
    pressed = answering(admin(pool, it.guild))
    await use(panel, control(panel, "Remove Reward"), pressed)
    pressed.pressed.response.edit_message.assert_awaited_once_with(
        content=f"{YES} Removed the <@&70> reward.", view=None
    )
    assert await store.rewards(pool, GUILD) == {71: 9}
    assert body(panel)[7:] == [
        "**1:** <@&71> at 9 rep points",
        "[Remove Reward]",
    ]

    button = control(panel, "Remove Reward")
    await store.remove_reward(pool, GUILD, 71)
    pressed = answering(admin(pool, it.guild))
    await use(panel, button, pressed)
    assert told(pressed) == [f"{NO} That role isn't a reward any more."]


async def test_rewards_need_co_op_on_as_before(pool):
    await store.create(pool)
    await store.enable(pool, GUILD, 5)
    await store.add_reward(pool, GUILD, 70, 1)
    panel, it = await settings(pool)
    select, button = selects(panel)[0], control(panel, "Remove Reward")
    await coOpStore.disable(pool, GUILD)
    pressed = await pick(panel, 0, 71, admin(pool, it.guild))
    sent = admin(pool, it.guild)
    await typed(pressed.response.send_modal.await_args.args[0], "5").on_submit(sent)
    assert told(sent) == [BOTH.format("add")]
    assert body(panel)[5:] == [
        NEEDS_COOP,
        "**1:** <@&70> at 1 rep point",
    ]
    assert select not in selects(panel)
    pressed = answering(admin(pool, it.guild))
    await use(panel, button, pressed)
    assert told(pressed) == [BOTH.format("remove")]
    assert await store.rewards(pool, GUILD) == {70: 1}


async def test_turn_off_asks_first_and_keeps_the_points(pool):
    await store.create(pool)
    await store.enable(pool, GUILD, 7)
    await store.enable(pool, OTHER, 8)
    await store.add_reward(pool, GUILD, 71, 30)
    await store.add_reward(pool, GUILD, 70, 1)
    await store.add_reward(pool, OTHER, 70, 1)
    await store.give(pool, GUILD, MEMBER, 3)
    panel, it = await settings(pool)
    pressed = answering(admin(pool, it.guild), yes=False)
    await use(panel, control(panel, "Turn Off"), pressed)
    assert (pressed.question, pressed.button) == (
        "⚠️ Turn off reputation in this server? This deletes the gift limit and "
        "all 2 role rewards. Members keep their rep points.",
        "Turn Off",
    )
    assert await store.max_rep(pool, GUILD) == 7
    assert len(await store.rewards(pool, GUILD)) == 2

    pressed = answering(admin(pool, it.guild))
    await use(panel, control(panel, "Turn Off"), pressed)
    pressed.pressed.edit_original_response.assert_awaited_once_with(
        content=f"{YES} Reputation turned off.", view=None
    )
    assert body(panel) == EMPTY
    assert await store.max_rep(pool, GUILD) is None
    assert await store.rewards(pool, GUILD) == {}
    assert await store.points(pool, GUILD, MEMBER) == 3
    assert await store.max_rep(pool, OTHER) == 8
    assert await store.rewards(pool, OTHER) == {70: 1}

    await store.enable(pool, GUILD, 7)
    await store.add_reward(pool, GUILD, 70, 1)
    await panel.refresh()
    pressed = answering(admin(pool, it.guild), yes=False)
    await use(panel, control(panel, "Turn Off"), pressed)
    assert "all 1 role reward. Members" in pressed.question


async def test_another_member_cannot_use_the_reputation_panel(pool):
    await store.create(pool)
    await store.enable(pool, GUILD, 7)
    panel, it = await settings(pool)
    other = await pick(panel, 0, 70, admin(pool, it.guild, BEN))
    other.response.send_message.assert_awaited_once_with(NOT_YOURS, ephemeral=True)
    other.response.send_modal.assert_not_awaited()
    for label in ("Turn Off", "Change Limit"):
        other = admin(pool, it.guild, BEN)
        await use(panel, control(panel, label), other)
        other.response.send_message.assert_awaited_once_with(NOT_YOURS, ephemeral=True)
    assert await store.max_rep(pool, GUILD) == 7


async def test_many_rewards_are_shown_in_pages(pool):
    await store.create(pool)
    await store.enable(pool, GUILD, 7)
    for role_id in range(100, 130):
        await store.add_reward(pool, GUILD, role_id, role_id)
    panel, it = await settings(pool)
    shown = body(panel)
    assert shown[3:7] == [*limit("7 rep points"), *ADD][:4]
    assert "**6:**" in shown[-7] and shown[-4:-1] == [
        "[None]",
        "[1 / 4]",
        "[None]",
    ]
    for _ in range(3):
        await use(panel, control(panel, panels.NEXT_EMOJI), admin(pool, it.guild))
    assert "**30:**" in body(panel)[-7]
    pressed = answering(admin(pool, it.guild))
    await use(panel, control(panel, "Remove Reward"), pressed)
    assert 122 not in await store.rewards(pool, GUILD)


def test_nothing_reads_firebase():
    import inspect

    for module in (coOpSystem, coOpSettings, reputationSystem):
        source = inspect.getsource(module)
        assert "Global Reps" not in source
        assert "firebase" not in source


async def test_role_is_given_only_by_the_gift_that_reaches_its_cost():
    found = member(MEMBER)
    for before, after, given in ((0, 9, 0), (5, 10, 1), (10, 11, 0), (0, 30, 1)):
        found.add_roles.reset_mock()
        embeds = await reputationSystem.earned(found, before, after, {ROLE: 10})
        assert (len(embeds), found.add_roles.await_count) == (given, given)
        assert all(embed.color == discord.Color.green() for embed in embeds)


async def test_reward_of_a_deleted_role_is_skipped():
    found = member(MEMBER)
    found.guild.get_role = lambda role_id: None
    assert await reputationSystem.earned(found, 0, 10, {ROLE: 10}) == []
    found.add_roles.assert_not_awaited()


@pytest.mark.parametrize(
    "text, number",
    [("5", 5), (" +5 ", 5), ("1_000", 1000), (str(2**63 - 1), 2**63 - 1)]
    + [(text, None) for text in ("-5", "0", "+-5", "x", "", "1.5", str(2**63))],
)
def test_number_typed_in_a_form(text, number):
    assert coOpSettings.counted(text) == number


async def test_toprep_shows_between_one_and_fifty(cog, pool):
    await store.enable(pool, GUILD, 999)
    for user_id in range(1, 53):
        await store.give(pool, GUILD, user_id, user_id)
    for asked, shown in (("99", 50), ("0", 1), ("-3", 1)):
        found = message(f"-toprep {asked}")
        await cog.on_message(found)
        embed = found.channel.send.await_args.kwargs["embed"]
        assert embed.title == f"Reputation Leaderboard - Top {shown}"
        assert embed.description.count("\n") == shown
        assert embed.color.value == 0xEB7660


async def test_bots_and_direct_messages_get_no_answer(cog, pool):
    await store.enable(pool, GUILD, 999)
    found = message("-rep")
    found.author.bot = True
    await cog.on_message(found)
    found.channel.send.assert_not_awaited()
    found = message("-rep")
    found.guild = None
    await cog.on_message(found)
    found.channel.send.assert_not_awaited()


async def test_reps_for_someone_not_in_the_server_are_not_saved(cog, pool):
    await store.enable(pool, GUILD, 999)
    found = message(f"-giverep {MEMBER} 2", gone={MEMBER})
    await cog.on_message(found)
    found.reply.assert_awaited_once_with(
        f"{NO} I can't find that member in this server."
    )
    found.channel.send.assert_not_awaited()
    assert await store.points(pool, GUILD, MEMBER) == 0


def slash(pool, user=AUTHOR, gone=()):
    """A slash command used by a member of the server."""
    it = press(user)
    it.client.pool = pool
    it.user = member(user)
    it.guild.id = GUILD
    found = message("", gone=gone)
    it.guild.fetch_member, it.members = found.guild.fetch_member, found.members
    return it


def said(it):
    """Gives what a slash command answered and whether only the member sees it."""
    call = it.followup.send.await_args or it.response.send_message.await_args
    text = call.args[0] if call.args else call.kwargs.get("embed")
    return text, call.kwargs.get("ephemeral", False)


def test_slash_commands():
    cog = reputationSystem.ReputationSystem
    assert cog.__cog_group_name__ == "rep"
    assert cog(MagicMock()).app_command.guild_only
    found = {
        command.name: (
            command.description,
            [
                (option.name, option.description, option.required)
                for option in command.parameters
            ],
        )
        for command in cog.__cog_app_commands__
    }
    assert found == {
        "show": (
            "See a member's rep points",
            [("user", "The member to look at (yourself if left empty)", False)],
        ),
        "give": (
            "Give rep points to a member who helped you",
            [
                ("user", "The member to give rep points to", True),
                ("amount", "The rep points to give", True),
            ],
        ),
        "top": (
            "See the members with the most rep points",
            [("count", "How many members to list, 1 to 50 (10 if left empty)", False)],
        ),
    }
    amount = cog.rep_give.parameters[1]
    count = cog.rep_top.parameters[0]
    assert (amount.min_value, amount.max_value) == (1, None)
    assert (count.min_value, count.max_value, count.default) == (1, 50, 10)
    assert [name for name, _ in cog(MagicMock()).get_listeners()] == ["on_message"]


async def test_slash_commands_say_reputation_is_off(cog, pool):
    off = (
        f"{NO} Reputation isn't set up in this server yet. An admin can turn it on "
        "with `/co-op settings`."
    )
    for use_it in (
        lambda it: cog.rep_show.callback(cog, it),
        lambda it: cog.rep_give.callback(cog, it, member(MEMBER), 1),
        lambda it: cog.rep_top.callback(cog, it),
    ):
        it = slash(pool)
        await use_it(it)
        assert said(it) == (off, True)
        it.response.defer.assert_awaited_once_with()
        it.delete_original_response.assert_awaited_once_with()
    assert await pool.fetchval("SELECT count(*) FROM reputation_points") == 0


async def test_any_whitespace_may_follow_the_command_word(cog, pool):
    await store.enable(pool, GUILD, 999)
    for content in ("-rep\n@someone", "-rep\t", "-toprep\n3", "-REP\n"):
        found = message(content)
        await cog.on_message(found)
        found.channel.send.assert_awaited_once()
    found = message(f"-giverep\n<@{MEMBER}> 1")
    await cog.on_message(found)
    found.reply.assert_awaited_once_with(reputationSystem.USAGE)


async def test_slash_show_says_what_rep_says(cog, pool):
    await store.enable(pool, GUILD, 999)
    await store.give(pool, GUILD, MEMBER, 4)
    it = slash(pool)
    await cog.rep_show.callback(cog, it, member(MEMBER))
    it.response.defer.assert_awaited_once_with()
    it.response.send_message.assert_not_awaited()
    found = message(f"-rep <@{MEMBER}>")
    await cog.on_message(found)
    assert said(it) == (sent(found), False)
    assert sent(found) == f"**user{MEMBER}** has **4 rep points**."
    it = slash(pool)
    await cog.rep_show.callback(cog, it)
    assert said(it) == (f"**user{AUTHOR}** has **0 rep points**.", False)


async def test_slash_give_does_what_giverep_does(cog, pool):
    await store.enable(pool, GUILD, 5)
    await store.add_reward(pool, GUILD, ROLE, 6)
    found = message(f"-giverep <@{MEMBER}> 5")
    await cog.on_message(found)
    target = member(MEMBER)
    it = slash(pool)
    await cog.rep_give.callback(cog, it, target, 2)
    it.response.defer.assert_awaited_once_with()
    assert said(it) == (
        f"{YES} Gave **2 rep points** to **user{MEMBER}**. They now have **7**.",
        False,
    )
    (embed,) = it.followup.send.await_args.kwargs["embeds"]
    assert embed.description == f"🎉 **user{MEMBER}** earned the <@&{ROLE}> role!"
    target.add_roles.assert_awaited_once()
    assert await store.points(pool, GUILD, MEMBER) == 7

    for user, amount, why in (
        (member(MEMBER), 6, f"{NO} You can give at most 5 rep points at once."),
        (member(AUTHOR), 1, f"{NO} You can't give rep points to yourself."),
        (member(MEMBER), 0, f"{NO} Give at least 1 rep point."),
    ):
        it = slash(pool)
        await cog.rep_give.callback(cog, it, user, amount)
        assert said(it) == (why, True)
        it.delete_original_response.assert_awaited_once_with()
    assert await store.points(pool, GUILD, MEMBER) == 7
    assert await store.points(pool, GUILD, AUTHOR) == 0


async def test_slash_top_shows_what_toprep_shows(cog, pool):
    await store.enable(pool, GUILD, 999)
    it = slash(pool)
    await cog.rep_top.callback(cog, it)
    assert said(it) == ("Nobody in this server has rep points yet.", False)
    for user_id, amount in ((1, 5), (2, 9), (3, 7), (4, 1)):
        await store.give(pool, GUILD, user_id, amount)
    it = slash(pool, gone={3})
    await cog.rep_top.callback(cog, it, 3)
    it.response.defer.assert_awaited_once_with()
    found = message("-toprep 3", gone={3})
    await cog.on_message(found)
    embed = it.followup.send.await_args.kwargs["embed"]
    assert embed.to_dict() == found.channel.send.await_args.kwargs["embed"].to_dict()
    assert embed.title == "Reputation Leaderboard - Top 3"
    assert embed.description == "1. **user2** - **9**\n2. **user1** - **5**\n"
    it = slash(pool, gone={1, 2, 3, 4})
    await cog.rep_top.callback(cog, it)
    assert said(it) == ("Nobody in this server has rep points yet.", False)


async def test_slash_errors_are_put_in_plain_words(cog, pool, caplog):
    it = slash(pool)
    it.command.qualified_name = "rep give"
    error = discord.app_commands.TransformerError(
        "5", discord.AppCommandOptionType.user, MagicMock()
    )
    await cog.cog_app_command_error(it, error)
    assert said(it) == (f"{NO} I can't find that member in this server.", True)
    it = slash(pool)
    it.command.qualified_name = "rep give"
    await cog.cog_app_command_error(it, RuntimeError("secret"))
    assert said(it) == (WENT_WRONG, True) and "/rep give failed" in caplog.text


async def test_two_gifts_at_once_give_the_role_once(cog, pool):
    await store.enable(pool, GUILD, 5)
    await store.add_reward(pool, GUILD, ROLE, 6)
    target = member(MEMBER)
    uses = [slash(pool, user) for user in (AMY, BEN, AUTHOR)]
    await asyncio.gather(*(cog.rep_give.callback(cog, it, target, 5) for it in uses))
    assert await store.points(pool, GUILD, MEMBER) == 15
    target.add_roles.assert_awaited_once()
    earned = [len(it.followup.send.await_args.kwargs["embeds"]) for it in uses]
    assert sorted(earned) == [0, 0, 1]


async def test_a_role_i_cannot_give_does_not_lose_the_gift(cog, pool):
    await store.enable(pool, GUILD, 5)
    await store.add_reward(pool, GUILD, ROLE, 1)
    found = message(f"-giverep <@{MEMBER}> 1")
    target = await found.guild.fetch_member(MEMBER)
    target.add_roles.side_effect = discord.Forbidden(MagicMock(status=403), "no")
    await cog.on_message(found)
    assert sent(found).endswith("They now have **1**.")
    assert found.channel.send.await_args.kwargs["embeds"] == []


async def test_more_rep_points_than_fit_are_refused(cog, pool):
    await store.enable(pool, GUILD, 2**63 - 1)
    await store.give(pool, GUILD, MEMBER, 2**62)
    it = slash(pool)
    await cog.rep_give.callback(cog, it, member(MEMBER), 2**62)
    assert said(it) == (
        f"{NO} **user{MEMBER}** can't hold that many rep points.",
        False,
    )
    assert await store.points(pool, GUILD, MEMBER) == 2**62


async def test_what_reputation_sends_fits_discord_with_the_longest_real_data(pool):
    await store.create(pool)
    await store.enable(pool, GUILD, 2**63 - 1)
    for user_id in range(1, 61):
        await store.give(pool, GUILD, user_id, 2**62)
    guild = MagicMock(id=GUILD)

    async def fetch_member(user_id):
        found = member(user_id)
        found.name = "W" * 32
        return found

    guild.fetch_member = fetch_member
    embed = await reputationSystem.board(pool, guild, 50)
    assert embed.description.count("\n") == 50
    assert len(embed.description) <= 4096 and len(embed) <= 6000

    for role_id in range(1, 31):
        await store.add_reward(pool, GUILD, role_id, 1)
    target = member(100)
    target.name = "W" * 32
    text, embeds = await reputationSystem.gift(pool, GUILD, target, 2**62)
    assert len(text) <= 2000 and len(embeds) == 10
    assert sum(len(embed) for embed in embeds) <= 6000
    assert target.add_roles.await_count == 30

    panel, it = await settings(pool, guild=server(roles=range(1, 31)))
    for page in range(panel.pages):
        panel.page = page
        panel.draw()
        panel.measure()
        parts = panel.to_components()
        count = len(list(panel.walk_children()))
        text = sum(
            len(one.content) for one in panel.walk_children() if hasattr(one, "content")
        )
        assert count <= 40 and text <= 4000 and parts
        for select in selects(panel):
            assert len(getattr(select, "options", [])) <= 25
    assert panel.pages > 1
