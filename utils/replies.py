"""Fischl's voice: the shared reply helpers, with an apology that points at the support server."""

import logging

import discord

from shared.Utility import replies as shared
from shared.Utility.replies import (  # noqa: F401
    CANCELLED,
    EXPIRED,
    NO,
    NOT_YOURS,
    YES,
    Confirm,
    confirm,
    listed,
    permissions,
    say,
    soon,
    switch_off,
    trouble,
)

SUPPORT = "https://discord.gg/BXkc8CC4uJ"
WENT_WRONG = (
    f"{NO} Something went wrong on our side. Please try again; if it keeps "
    f"happening, tell us in the [support server]({SUPPORT})."
)

log = logging.getLogger("fischl")


def refusal(error: Exception) -> str:
    """Gives the sentence a member reads when a command check turned them away, or the stock apology."""
    return shared.refusal(error, WENT_WRONG)


async def failed(interaction: discord.Interaction, error: Exception):
    """Tells the member why a command failed in plain words and keeps the details in the log."""
    await shared.failed(interaction, error, WENT_WRONG)
