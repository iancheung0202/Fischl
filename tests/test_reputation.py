import asyncio
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from commands.CoOp import coOpStore, coOpSystem
from commands.CoOp import reputationStore as store
from commands.CoOp import reputationSystem
from tests.test_coop import edited, press
from utils import replies
from utils.replies import NO, YES

GUILD, OTHER, AUTHOR, MEMBER, ROLE = 10, 11, 50, 60, 70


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


@pytest.mark.parametrize("content", ["hello", "-", "-help", "rep"])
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


def interaction(pool):
    found = MagicMock()
    found.client.pool = pool
    found.guild.id = GUILD
    found.message.id = 400
    found.response.send_message = AsyncMock()
    found.response.send_modal = AsyncMock()
    found.response.edit_message = AsyncMock()
    found.response.is_done = MagicMock(return_value=False)
    found.edit_original_response = AsyncMock()
    found.followup.edit_message = AsyncMock()
    return found


def said(found):
    call = found.response.send_message.await_args
    return call.args[0], call.kwargs["ephemeral"]


def field(modal, name, value):
    setattr(modal, name, MagicMock(value=value, __str__=lambda self: value))


async def add(pool, role_id, cost):
    modal, found = coOpSystem.AddRewardModel(), interaction(pool)
    field(modal, "role_id", role_id)
    field(modal, "cost", cost)
    await modal.on_submit(found)
    assert modal.is_finished()
    return said(found)


async def remove(pool, role_id, yes=True):
    modal, found = coOpSystem.RemoveRewardModel(), press(interaction(pool), yes)
    field(modal, "role_id", role_id)
    await modal.on_submit(found)
    assert modal.is_finished()
    return found


async def edit(pool, most):
    modal, found = coOpSystem.CoOpRepEnableModal(), interaction(pool)
    field(modal, "maxrep", most)
    await modal.on_submit(found)
    assert modal.is_finished()
    return said(found)


async def test_forms_are_worded_clearly():
    words = lambda modal: [(item.label, item.placeholder) for item in modal.children]
    hint = "Right-click the role and choose Copy Role ID"
    modal = coOpSystem.AddRewardModel()
    assert modal.title == "Add Role Reward"
    assert words(modal) == [
        ("Role ID", hint),
        ("Rep Points Needed", "A whole number, such as 25"),
    ]
    modal = coOpSystem.RemoveRewardModel()
    assert (modal.title, words(modal)) == ("Remove Role Reward", [("Role ID", hint)])
    modal = coOpSystem.CoOpRepEnableModal()
    assert (modal.title, words(modal)) == (
        "Set Up Reputation",
        [("Most Rep Points per Gift", "A whole number; 999 if left empty")],
    )
    assert [
        (item.custom_id, item.label) for item in coOpSystem.CoOpRepEnableView().children
    ] == [
        ("enable_rep_system", "Set Up Reputation"),
        ("disable_rep_system", "Turn Off Reputation"),
        ("addrepreward", "Add Reward"),
        ("removerepreward", "Remove Reward"),
    ]


async def test_settings_forms(pool):
    await store.create(pool)
    not_id = (
        f"{NO} That isn't a role ID. Right-click the role and choose Copy Role ID, "
        "then paste the number here."
    )
    assert await add(pool, "70", "5") == (
        f"{NO} Reputation is off in this server. Turn it on first.",
        True,
    )
    assert await edit(pool, "") == (
        f"{YES} Reputation is on. Members can give up to 999 rep points at once "
        "with `-giverep @member amount`.",
        True,
    )
    assert said(await remove(pool, "70")) == (
        f"{NO} This server has no role rewards.",
        True,
    )
    assert await add(pool, "70", "many") == (
        f"{NO} The rep points needed must be a whole number.",
        True,
    )
    assert await add(pool, "Eu helper", "5") == (not_id, True)
    assert await add(pool, str(2**63), "5") == (not_id, True)
    assert await store.rewards(pool, GUILD) == {}
    assert await add(pool, " 70 ", "5") == (
        f"{YES} Added <@&70> as a reward for members who reach 5 rep points.",
        True,
    )
    assert await store.rewards(pool, GUILD) == {70: 5}
    assert await add(pool, "70", "8") == (
        f"{NO} <@&70> is already a reward in this server.",
        True,
    )
    assert await edit(pool, "20") == (
        f"{YES} Reputation is updated. Members can give up to 20 rep points at once "
        "with `-giverep @member amount`.",
        True,
    )
    assert said(await remove(pool, "71")) == (
        f"{NO} That role isn't a reward in this server.",
        True,
    )
    assert await store.rewards(pool, GUILD) == {70: 5}


async def test_removing_a_reward_asks_first(pool):
    await store.create(pool)
    await store.enable(pool, GUILD, 5)
    await store.add_reward(pool, GUILD, 70, 1)
    found = await remove(pool, "70", yes=False)
    assert (found.question, found.button) == (
        "⚠️ Remove the <@&70> reward (1 rep point)? Members who already earned the "
        "role keep it.",
        "Remove Reward",
    )
    assert edited(found) == {"content": "Cancelled, nothing was changed.", "view": None}
    assert await store.rewards(pool, GUILD) == {70: 1}
    found = await remove(pool, "70")
    assert edited(found) == {
        "content": f"{YES} Removed the <@&70> reward.",
        "view": None,
    }
    assert await store.rewards(pool, GUILD) == {}


async def test_bad_limit_changes_nothing(pool):
    await store.create(pool)
    for typed in ("lots", str(2**63)):
        assert await edit(pool, typed) == (
            f"{NO} The limit must be a whole number.",
            True,
        )
    assert await store.max_rep(pool, GUILD) is None


@pytest.mark.parametrize(
    "form",
    [
        coOpSystem.AddRewardModel,
        coOpSystem.RemoveRewardModel,
        coOpSystem.CoOpRepEnableModal,
    ],
)
async def test_a_form_that_breaks_apologises_and_lets_go(form, caplog):
    modal, found = form(), interaction(None)
    for name in ("role_id", "cost", "maxrep"):
        field(modal, name, "70")
    with pytest.raises(AttributeError) as error:
        await modal.on_submit(found)
    assert modal.is_finished()
    await modal.on_error(found, error.value)
    assert said(found) == (replies.WENT_WRONG, True)
    assert caplog.records[-1].exc_info[1] is error.value


async def test_command_and_disable_button(pool):
    await store.create(pool)
    await coOpStore.create(pool)
    cog = coOpSystem.CoOp(MagicMock())
    found = interaction(pool)
    await coOpSystem.CoOp.coop_reputation.callback(cog, found)
    embed = found.response.send_message.await_args.kwargs["embed"]
    assert (embed.title, embed.description) == (
        "Reputation Is Off",
        "Reputation is off in this server. Press **Set Up Reputation** to turn it on.",
    )
    view = coOpSystem.CoOpRepEnableView()
    await view.disable_rep_system.callback(found)
    assert said(found) == (f"{NO} Reputation is already off in this server.", True)

    await store.enable(pool, GUILD, 7)
    await store.add_reward(pool, GUILD, 2, 30)
    await store.add_reward(pool, GUILD, 1, 1)
    await store.give(pool, GUILD, MEMBER, 3)
    found = interaction(pool)
    await coOpSystem.CoOp.coop_reputation.callback(cog, found)
    embed = found.response.send_message.await_args.kwargs["embed"]
    assert (embed.title, embed.description) == (
        "Reputation",
        "Reputation is on. Members can give up to **7** rep points at once.",
    )
    assert (embed.fields[0].name, embed.fields[0].value) == (
        "Role Rewards",
        "1. <@&1> • 1 rep point \n2. <@&2> • 30 rep points \n",
    )

    found = press(interaction(pool), yes=False)
    await view.disable_rep_system.callback(found)
    assert (found.question, found.button) == (
        "⚠️ Turn off reputation in this server? This deletes the point limit and "
        "all 2 role rewards. Members keep their rep points.",
        "Turn Off Reputation",
    )
    assert edited(found) == {"content": "Cancelled, nothing was changed.", "view": None}
    assert await store.max_rep(pool, GUILD) == 7
    assert len(await store.rewards(pool, GUILD)) == 2

    found = press(interaction(pool))
    await view.disable_rep_system.callback(found)
    assert edited(found) == {
        "content": f"{YES} Reputation is off in this server.",
        "view": None,
    }
    shown = found.followup.edit_message.await_args
    assert shown.args == (400,) and shown.kwargs["embed"].title == "Reputation Is Off"
    assert await store.max_rep(pool, GUILD) is None
    assert await store.rewards(pool, GUILD) == {}
    assert await store.points(pool, GUILD, MEMBER) == 3


async def test_settings_buttons_open_the_forms_and_show_the_result(pool):
    await store.create(pool)
    await coOpStore.create(pool)
    view = coOpSystem.CoOpRepEnableView()
    for button, action in (
        (view.addrepreward, "add"),
        (view.removerepreward, "remove"),
    ):
        found = interaction(pool)
        await button.callback(found)
        assert said(found) == (
            f"{NO} Turn on both co-op and reputation before you {action} a reward.",
            True,
        )
        found.response.send_modal.assert_not_awaited()
    await coOpStore.enable(pool, GUILD, 1, 1, 2, 3, 4)
    await store.enable(pool, GUILD, 7)
    for button, form in (
        (view.addrepreward, coOpSystem.AddRewardModel),
        (view.removerepreward, coOpSystem.RemoveRewardModel),
        (view.enable_rep_system, coOpSystem.CoOpRepEnableModal),
    ):
        found = interaction(pool)
        found.response.send_modal.side_effect = lambda modal: modal.stop()
        await button.callback(found)
        assert isinstance(found.response.send_modal.await_args.args[0], form)
        assert found.edit_original_response.await_args.kwargs["embed"].title == (
            "Reputation"
        )


def test_nothing_reads_firebase():
    import inspect

    for module in (coOpSystem, reputationSystem):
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
    [("5", 5), ("+5", 5), ("-5", -5), ("1_000", 1000), ("+-5", None), ("x", None)],
)
def test_cost_typed_in_the_form(text, number):
    assert coOpSystem.whole(text) == number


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
