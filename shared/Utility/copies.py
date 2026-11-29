"""Private copies: a button on a public message that gives whoever presses it their own working copy, which only they see."""

import asyncio
import contextlib
import logging
import re

import discord
from discord.ui import Button, LayoutView, TextDisplay

from .replies import NO, WENT_WRONG, say

# Seconds a copy stays usable; Discord lets its message be edited for 900.
LIFETIME = 840
CONTENT_LIMIT = 2000
COPY_ID = re.compile(r"copy:(?P<name>[\w-]+)")
EXPIRED_COPY = f"{NO} This has expired. Press the button again for a new one."
GONE = f"{NO} This button no longer works. Run the command again."

log = logging.getLogger("shared")


def makers(bot) -> dict:
    """Gives the bot's copy makers by name; they are kept on the bot so every file sees the same ones."""
    return vars(bot).setdefault("private_copies", {})


def offer(bot, name: str, make) -> None:
    """Has the copy button called `name` send what `make(interaction)` gives: the keyword arguments of a message."""
    makers(bot)[name] = make


def button(name: str, label: str = "Get My Own", **options) -> "CopyButton":
    """Gives the button to put on a public message, in any view; it keeps working when the view ends and after a restart."""
    return CopyButton(name, label, **options)


async def send(interaction: discord.Interaction, **message) -> None:
    """Sends the member their own private message; its controls are disabled, with a note, once it can no longer be edited."""
    if not interaction.response.is_done():
        await interaction.response.defer(ephemeral=True, thinking=True)
    sent = await interaction.followup.send(**message, ephemeral=True, wait=True)
    view = message.get("view")
    if view:
        view.copy_timer = asyncio.create_task(expire(view, sent, interaction.followup))


async def expire(view, sent, followup) -> None:
    """Waits out a copy's lifetime, then disables its controls and says it expired under what the copy shows by then."""
    await asyncio.sleep(LIFETIME)
    view.stop()
    for item in view.walk_children():
        if hasattr(item, "disabled"):
            item.disabled = True
    with contextlib.suppress(discord.HTTPException):
        if isinstance(view, LayoutView):
            with contextlib.suppress(ValueError):
                view.add_item(TextDisplay(EXPIRED_COPY))
            return await sent.edit(view=view)
        shown = await followup.fetch_message(sent.id)
        content = f"{shown.content}\n\n{EXPIRED_COPY}".strip()
        if len(content) > CONTENT_LIMIT:
            return await sent.edit(view=view)
        await sent.edit(content=content, view=view)


class CopyButton(Button):
    """The button on a public message; no view answers it, `answer` does, so it outlives every view it is put in."""

    def __init__(self, name: str, label: str = "Get My Own", **options):
        options.setdefault("style", discord.ButtonStyle.secondary)
        super().__init__(label=label, custom_id=f"copy:{name}", **options)

    def is_dispatchable(self) -> bool:
        """Keeps views from listening for this button, and so from answering it or forgetting it."""
        return False


async def answer(interaction: discord.Interaction) -> None:
    """Sends whoever pressed a copy button their own copy, or says why it could not."""
    pressed = interaction.type is discord.InteractionType.component
    found = pressed and COPY_ID.fullmatch(interaction.data.get("custom_id", ""))
    if not found:
        return
    make = makers(interaction.client).get(found["name"])
    try:
        if make is None:
            return await say(interaction, GONE)
        await interaction.response.defer(ephemeral=True, thinking=True)
        await send(interaction, **await make(interaction))
    except Exception as error:
        log.error("The %s copy failed", found["name"], exc_info=error)
        with contextlib.suppress(discord.HTTPException):
            await say(interaction, WENT_WRONG)


async def setup(bot) -> None:
    """Has the bot answer every copy button, whatever message it is on and whenever that was posted."""
    bot.add_listener(answer, "on_interaction")
