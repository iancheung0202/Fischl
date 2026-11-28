"""The owner's and single-server commands are registered only where they can be used."""

from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord.ext import commands

from commands.Custom import bulletin
from commands.Events import mora
from commands.Utility import database

HOME, BULLETIN = 783528750474199041, 1281655927791030293


def names(bot, guild_id=None):
    guild = discord.Object(id=guild_id) if guild_id else None
    return {command.name for command in bot.tree.get_commands(guild=guild)}


@pytest.fixture
async def bot():
    found = commands.Bot(command_prefix="-", intents=discord.Intents.none())
    found.tree.sync = AsyncMock(return_value=[])
    found.pool = MagicMock()
    return found


def test_the_servers_are_the_ones_the_code_names():
    assert database.HOME == HOME and bulletin.BULLETIN == BULLETIN


async def test_database_is_registered_in_the_home_server_only(bot):
    await database.setup(bot)
    assert "database" not in names(bot)
    assert "database" in names(bot, HOME)
    assert "database" not in names(bot, BULLETIN)
    bot.tree.sync.assert_awaited_once_with(guild=discord.Object(id=HOME))


async def test_fixstreak_is_registered_in_the_home_server_only(bot):
    await mora.setup(bot)
    assert "fixstreak" not in names(bot)
    assert "fixstreak" in names(bot, HOME)
    assert {"mora", "gift", "streak"} <= names(bot)
    bot.tree.sync.assert_awaited_once_with(guild=discord.Object(id=HOME))


async def test_send_leaderboard_is_registered_in_meropide_bulletin_only(
    bot, monkeypatch
):
    monkeypatch.setattr(bulletin.CustomCommands, "cog_load", AsyncMock())
    await bulletin.setup(bot)
    assert "send-leaderboard" not in names(bot)
    assert "send-leaderboard" in names(bot, BULLETIN)
    assert "send-leaderboard" not in names(bot, HOME)
    bot.tree.sync.assert_awaited_once_with(guild=discord.Object(id=BULLETIN))


async def test_discord_is_sent_each_list_without_the_others_commands(monkeypatch):
    """Runs the real sync: the global list loses the three and each server gets its own."""
    bot = commands.Bot(command_prefix="-", intents=discord.Intents.none())
    bot.pool = MagicMock()
    bot._connection.application_id = 1
    sent = {}

    async def to_server(application_id, guild_id, payload):
        sent[guild_id] = {command["name"] for command in payload}
        return []

    async def to_everyone(application_id, payload):
        sent[None] = {command["name"] for command in payload}
        return []

    monkeypatch.setattr(bot.http, "bulk_upsert_guild_commands", to_server)
    monkeypatch.setattr(bot.http, "bulk_upsert_global_commands", to_everyone)
    monkeypatch.setattr(bulletin.CustomCommands, "cog_load", AsyncMock())
    for module in (bulletin, mora, database):
        await module.setup(bot)
    await bot.tree.sync()  # what fischl.py does once every file is loaded
    assert sent[HOME] == {"database", "fixstreak"}
    assert sent[BULLETIN] == {"send-leaderboard"}
    assert not sent[None] & {"database", "fixstreak", "send-leaderboard"}
    assert {"mora", "gift", "streak"} <= sent[None]


@pytest.mark.parametrize(
    "error",
    [
        discord.Forbidden(MagicMock(status=403, reason="Forbidden"), "Missing Access"),
        RuntimeError("no connection"),
    ],
)
async def test_a_server_that_cannot_be_reached_does_not_stop_the_load(caplog, error):
    bot = MagicMock()
    bot.tree.sync = AsyncMock(side_effect=error)
    await database.register_in(bot, BULLETIN)
    assert "Could not register the commands of server" in caplog.text
