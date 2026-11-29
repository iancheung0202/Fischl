import datetime
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from aioprometheus import REGISTRY
from discord import app_commands

from cogs import metrics
from cogs import usageStore as store

DAY = datetime.date(2026, 11, 29)
COMPONENT = discord.InteractionType.component


@pytest.fixture
def cog(no_loops, monkeypatch):
    """A metrics cog with its own numbers and a database that takes anything."""
    REGISTRY.clear()
    monkeypatch.setattr(metrics, "today", lambda: DAY)
    bot = MagicMock()
    bot.pool.execute = AsyncMock()
    return metrics.MetricsCog(bot)


def used(name="birthday settings", guild=5, seconds=2, kind=None, data=None):
    """Gives an interaction made some seconds ago."""
    interaction = MagicMock(guild_id=guild, data=data or {})
    interaction.type = kind or discord.InteractionType.application_command
    interaction.command.qualified_name = name
    interaction.user.id = 7
    interaction.guild.id = guild
    interaction.guild.name = "Mondstadt"
    interaction.created_at = discord.utils.utcnow() - datetime.timedelta(
        seconds=seconds
    )
    return interaction


async def test_command_counts_under_its_full_name(cog):
    await cog.on_app_command_completion(used("birthday settings"), None)
    await cog.on_app_command_completion(used("ticket settings"), None)
    count = cog.commands_counter.get
    assert count({"command": "birthday settings", "status": "ok"}) == 1
    assert count({"command": "ticket settings", "status": "ok"}) == 1


async def test_failed_command_counts_as_failed(cog):
    await cog.on_app_command_failure(used("hug"), RuntimeError())
    assert cog.commands_counter.get({"command": "hug", "status": "failed"}) == 1


async def test_failure_without_a_command_counts_as_unknown(cog):
    interaction = used()
    interaction.command = None
    await cog.on_app_command_failure(interaction, RuntimeError())
    assert cog.commands_counter.get({"command": "unknown", "status": "failed"}) == 1


async def test_command_counts_for_its_server_and_its_time(cog):
    await cog.on_app_command_completion(used("hug", seconds=2), None)
    assert cog.guild_commands.get({"guild_id": "5", "guild": "Mondstadt"}) == 1
    took = cog.command_seconds.get({"command": "hug"})
    assert took[3.0] == 1 and took[1.0] == 0


async def test_command_in_a_dm_counts_for_no_server(cog):
    interaction = used("hug")
    interaction.guild = None
    await cog.on_app_command_completion(interaction, None)
    assert cog.guild_commands.get_all() == []


async def test_every_command_starts_at_zero(cog):
    group = app_commands.Group(name="birthday", description="x")

    @group.command(name="settings", description="x")
    async def settings(interaction):
        pass

    cog.bot.tree.walk_commands.return_value = [group, settings]
    cog.start_at_zero()
    labels = {"command": "birthday settings", "status": "ok"}
    assert cog.commands_counter.get(labels) == 0
    assert len(cog.commands_counter.get_all()) == 1


@pytest.mark.parametrize(
    "kind, data, name",
    [
        (discord.InteractionType.application_command, {}, "command"),
        (discord.InteractionType.modal_submit, {}, "form"),
        (COMPONENT, {"component_type": 2}, "button"),
        (COMPONENT, {"component_type": 3}, "menu"),
        (COMPONENT, {"component_type": 8}, "menu"),
        (discord.InteractionType.autocomplete, {}, "autocomplete"),
    ],
)
async def test_interaction_counts_by_kind(cog, kind, data, name):
    await cog.on_interaction(used(kind=kind, data=data))
    assert cog.interactions.get({"kind": name}) == 1


async def test_member_is_saved_as_active_once_a_day(cog):
    for _ in range(2):
        await cog.on_interaction(used(guild=5))
    cog.bot.pool.execute.assert_awaited_once()
    assert cog.bot.pool.execute.await_args.args[1:] == (DAY, 7, 5)


async def test_typing_a_choice_does_not_make_a_member_active(cog):
    await cog.on_interaction(used(kind=discord.InteractionType.autocomplete))
    cog.bot.pool.execute.assert_not_awaited()


async def test_member_not_saved_is_tried_again(cog, capsys):
    cog.bot.pool.execute.side_effect = [RuntimeError("down"), None]
    for _ in range(2):
        await cog.on_interaction(used())
    assert cog.bot.pool.execute.await_count == 2
    assert capsys.readouterr().out == "Active user not saved: down\n"


async def test_feature_counts_and_its_member_is_active(cog):
    await cog.on_usage("ticket", "opened", 5, 7)
    await cog.on_usage("welcome", "sent", 5)
    assert cog.features.get({"feature": "ticket", "kind": "opened"}) == 1
    assert cog.features.get({"feature": "welcome", "kind": "sent"}) == 1
    cog.bot.pool.execute.assert_awaited_once()


async def test_active_counts_come_from_the_table(cog, pool):
    cog.bot.pool = pool
    await cog.cog_load()
    week_ago, long_ago = DAY - datetime.timedelta(6), DAY - datetime.timedelta(40)
    for day, user, guild in [
        (DAY, 1, 5),
        (DAY, 1, 6),
        (DAY, 2, 0),
        (week_ago, 3, 8),
        (long_ago, 4, 9),
    ]:
        await store.saw(pool, day, user, guild)
    await store.saw(pool, DAY, 1, 5)
    await cog.update_active.coro(cog)
    assert cog.active_users.get({"window": "1d"}) == 2
    assert cog.active_servers.get({"window": "1d"}) == 2
    assert cog.active_users.get({"window": "7d"}) == 3
    assert cog.active_servers.get({"window": "30d"}) == 3
    assert await pool.fetchval("SELECT count(*) FROM usage_active") == 4


async def test_new_day_forgets_who_was_seen(cog, monkeypatch):
    cog.bot.pool.fetchrow = AsyncMock(return_value={"users": 0, "servers": 0})
    await cog.on_interaction(used())
    monkeypatch.setattr(metrics, "today", lambda: DAY + datetime.timedelta(1))
    await cog.update_active.coro(cog)
    assert cog.seen == set()
    await cog.on_interaction(used())
    saves = [c for c in cog.bot.pool.execute.await_args_list if "INSERT" in c.args[0]]
    assert len(saves) == 2
