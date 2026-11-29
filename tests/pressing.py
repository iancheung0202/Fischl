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
        names = [getattr(item, name, None) for name in ("label", "placeholder")]
        if label in names or label == str(getattr(item, "emoji", None)):
            return item
    raise AssertionError(f"no control {label!r}")


def typed(modal, *values):
    """Fills a modal's boxes as if the member typed the values."""
    for one, value in zip(modal.children, values):
        getattr(one, "component", one)._value = value
    return modal


def lost() -> discord.HTTPException:
    """The error Discord gives for a message that can no longer be edited."""
    return discord.NotFound(MagicMock(status=404), "Unknown Message")


def entries(panel) -> list:
    """Gives a settings panel as its title with On or Off, what it does, then a text per line of its settings; headings and notes are left out."""
    texts = [
        one.content
        for one in panel.walk_children()
        if isinstance(one, discord.ui.TextDisplay)
    ]
    lines = "\n".join(texts[1:]).split("\n")
    kept = [line for line in lines if not line.startswith("### ") and not noted(line)]
    return [texts[0], *kept]


def noted(line: str) -> bool:
    """Says whether a line of a panel is a note, which is in italics."""
    return line.startswith("*") and not line.startswith("**")


def notes(panel) -> list:
    """Gives the notes of a settings panel, without their italics."""
    texts = [
        one.content
        for one in panel.walk_children()
        if isinstance(one, discord.ui.TextDisplay)
    ]
    lines = "\n".join(texts[1:]).split("\n")
    return [line[1:-1] for line in lines if noted(line)]
