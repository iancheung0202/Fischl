"""Tests for the shared reply helpers in utils/replies.py."""

import asyncio
import re
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord import app_commands

from utils import replies


def interaction(done=False, user=1):
    """Gives a stand-in interaction that records what it was answered with."""
    it = MagicMock()
    it.user.id = user
    it.response.is_done.return_value = done
    it.response.send_message = AsyncMock()
    it.response.edit_message = AsyncMock()
    it.followup.send = AsyncMock()
    it.edit_original_response = AsyncMock()
    it.command.qualified_name = "test"
    return it


def test_soon_is_a_relative_timestamp():
    assert re.fullmatch(r"<t:\d+:R>", replies.soon(12.5))


def test_refusal_names_the_missing_permission():
    error = app_commands.MissingPermissions(["manage_guild"])
    assert "**Manage Server**" in replies.refusal(error)


def test_refusal_gives_live_time_for_a_cooldown():
    error = app_commands.CommandOnCooldown(app_commands.Cooldown(1, 30), 12.53)
    text = replies.refusal(error)
    assert "<t:" in text and "12.53" not in text


def test_refusal_hides_unknown_errors():
    assert replies.refusal(ValueError("secret detail")) == replies.WENT_WRONG


@pytest.mark.asyncio
async def test_say_uses_followup_once_answered():
    it = interaction(done=True)
    await replies.say(it, "hi")
    it.followup.send.assert_awaited_once_with("hi", ephemeral=True)
    it = interaction()
    await replies.say(it, "hi")
    it.response.send_message.assert_awaited_once_with("hi", ephemeral=True)


@pytest.mark.asyncio
async def test_failed_never_shows_the_error_text():
    it = interaction()
    await replies.failed(it, RuntimeError("db password wrong"))
    sent = it.response.send_message.await_args.args[0]
    assert sent == replies.WENT_WRONG


@pytest.mark.asyncio
async def test_failed_survives_a_dead_interaction():
    it = interaction()
    it.response.send_message.side_effect = discord.HTTPException(MagicMock(), "gone")
    await replies.failed(it, RuntimeError("x"))


async def answer(it, press):
    """Runs confirm() and presses a button on the view it sent."""
    task = asyncio.create_task(replies.confirm(it, "Delete it?", "Delete"))
    await asyncio.sleep(0)
    view = it.response.send_message.await_args.kwargs["view"]
    await press(view)
    return await task, view


@pytest.mark.asyncio
async def test_confirm_gives_the_press_when_confirmed():
    it, press = interaction(), interaction()
    got, view = await answer(it, lambda v: v.yes.callback(press))
    assert got is press and view.yes.label == "Delete"


@pytest.mark.asyncio
async def test_confirm_gives_none_and_says_so_when_cancelled():
    it, press = interaction(), interaction()
    got, _ = await answer(it, lambda v: v.no.callback(press))
    assert got is None
    assert (
        "nothing was changed"
        in press.response.edit_message.await_args.kwargs["content"]
    )


@pytest.mark.asyncio
async def test_confirm_turns_other_members_away():
    it, other = interaction(), interaction(user=2)

    async def press(view):
        assert not await view.interaction_check(other)
        view.stop()

    got, _ = await answer(it, press)
    assert got is None
    assert other.response.send_message.await_args.args[0] == replies.NOT_YOURS
