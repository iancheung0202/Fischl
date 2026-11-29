"""Stand-ins for interactions that remember whether they were answered, for the tests of panels and their blocks."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord

GUILD = 5
AMY = 7
BEN = 8


def guild():
    """A server called Tavern in which the bot may do anything."""
    made = MagicMock(id=GUILD)
    made.name = "Tavern"
    return made


def press(user=AMY, **changes):
    """An interaction by a member of the server; `response.is_done()` turns true once it is answered."""
    it = MagicMock()
    answered = []
    it.response.is_done.side_effect = lambda: bool(answered)
    for name in ("defer", "send_message", "send_modal", "edit_message"):
        answer = AsyncMock(side_effect=lambda *_, **__: answered.append(True))
        setattr(it.response, name, answer)
    it.followup.send = AsyncMock(return_value=MagicMock(edit=AsyncMock()))
    it.edit_original_response = AsyncMock()
    it.delete_original_response = AsyncMock()
    it.user = SimpleNamespace(id=user)
    it.guild = guild()
    it.guild_id = GUILD
    it.data = {}
    for name, value in changes.items():
        setattr(it, name, value)
    return it


async def use(view, item, it):
    """Presses a control the way discord.py does: the view's check, the callback, and the view's error path."""
    if not await view.interaction_check(it):
        return
    try:
        await item.callback(it)
    except Exception as error:
        await view.on_error(it, error, item)


def control(view, label):
    """Gives the button with this label, or the select with this placeholder."""
    for item in view.walk_children():
        if label in (getattr(item, "label", None), getattr(item, "placeholder", None)):
            return item
    raise AssertionError(f"no control {label!r}")


def typed(modal, *values):
    """Fills a modal's boxes as if the member typed the values."""
    for one, value in zip(modal.children, values):
        one._value = value
    return modal


def lost() -> discord.HTTPException:
    """The error Discord gives for a message that can no longer be edited."""
    return discord.NotFound(MagicMock(status=404), "Unknown Message")
