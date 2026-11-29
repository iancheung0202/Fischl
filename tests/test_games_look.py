"""Tests for the wording, layout and safety helpers every minigame shares."""

import inspect
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from commands.Events import helperFunctions
from commands.Events.config import MORA_EMOTE
from commands.Events.games import common, truths, typed
from shared.Utility import replies
from tests.games import Channel, Message

GONE = discord.NotFound(MagicMock(status=404), "gone")
DENIED = discord.Forbidden(MagicMock(status=403), "denied")


def test_coins_fact_and_the_time_up_embed():
    assert common.coins(1234567) == f"{MORA_EMOTE} `1,234,567`"
    assert common.coins("5,000 - 7,000") == f"{MORA_EMOTE} `5,000 - 7,000`"
    assert common.fact("Reward", "x") == "> **Reward:** x"
    embed = common.timed_out("Hangman", "Nobody won.", "> **Word:** pyro")
    assert (embed.title, embed.description, embed.color) == (
        "Hangman",
        "⏳ Time's up. Nobody won.\n> **Word:** pyro",
        common.OVER,
    )


def test_fitted_keeps_what_fits_and_counts_the_rest():
    assert common.fitted(["a", "b"]) == "a\nb"
    assert common.fitted(["aaaa", "bbbb", "cccc"], room=10) == (
        "aaaa\nbbbb\n*and 1 more member*"
    )
    assert common.fitted(["aaaa"] * 4, room=5).endswith("*and 3 more members*")
    assert len(common.fitted(["<@123456789012345678> won"] * 500)) < 4096


@pytest.mark.asyncio
async def test_switch_off_leaves_links_working():
    view = discord.ui.View()
    view.add_item(discord.ui.Button(label="Play"))
    view.add_item(discord.ui.Select(options=[discord.SelectOption(label="a")]))
    view.add_item(discord.ui.Button(label="Site", url="https://fischl.app"))
    replies.switch_off(view)
    assert [item.disabled for item in view.children] == [True, True, False]
    assert len(view.children) == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [GONE, DENIED])
async def test_show_survives_a_message_that_cannot_be_edited(error):
    assert await common.show(None, content="x") is False
    message = SimpleNamespace(edit=AsyncMock())
    assert await common.show(message, content="x") is True
    message.edit.assert_awaited_once_with(content="x")
    message.edit.side_effect = error
    assert await common.show(message, content="x") is False


@pytest.mark.asyncio
async def test_too_few_says_so_and_survives_a_closed_channel():
    channel = Channel()
    await common.too_few(channel)
    (sent,) = channel.sent
    assert sent.embed.description == f"{common.NO_EMOTE} {common.TOO_FEW}"
    assert sent.embed.color == common.LOST
    await common.too_few(SimpleNamespace(send=AsyncMock(side_effect=DENIED)))


@pytest.mark.asyncio
async def test_an_empty_hot_seat_keeps_its_button_turned_off():
    channel = Channel()
    view = truths.HotSeatView(None, channel, 7, 5000, "intro")
    view.message = Message(channel, view=view)
    await view.on_timeout()
    assert [(item.label, item.disabled) for item in view.children] == [
        ("Enter Statements", True)
    ]
    assert view.message.view is view
    assert view.message.embed.description == (
        "⏳ Time's up. <@7> didn't send their statements."
    )
    assert view.message.embed.color == common.OVER

    sent = truths.HotSeatView(None, channel, 7, 5000, "intro")
    sent.message = Message(channel, view=sent)
    sent.submitted = True  # the game turned the button off when it took them
    replies.switch_off(sent)
    await sent.on_timeout()
    assert sent.message.embed is None


@pytest.mark.asyncio
async def test_tier_button_from_before_a_restart_points_to_mora():
    view = helperFunctions.TierRewardsView()
    interaction = SimpleNamespace(response=SimpleNamespace(send_message=AsyncMock()))
    await view.show_tier_rewards.callback(interaction)
    interaction.response.send_message.assert_awaited_once_with(
        helperFunctions.TIERS_GONE, ephemeral=True
    )
    assert "`/mora`" in helperFunctions.TIERS_GONE


def test_the_typing_picture_loads_pillow_only_when_drawn():
    assert not {"Image", "ImageDraw", "ImageFont"} & set(vars(typed))
    assert "from PIL import" in inspect.getsource(typed.draw)
    assert "to_thread(draw" in inspect.getsource(typed.picture_url)
    assert "DRAW_LOCK" in inspect.getsource(typed.picture_url)
