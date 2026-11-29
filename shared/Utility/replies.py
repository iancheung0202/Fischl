"""The one voice: the icons, stock sentences and small reply helpers every system uses.

It lives under `shared/` because the other bots load it too; Fischl adds its support link in `utils/replies.py`.
"""

import logging
import time

import discord

YES = "<:yes:1036811164891480194>"
NO = "<:no:1036810470860013639>"

NOT_YOURS = f"{NO} This isn't yours to use. Run the command yourself to get your own."
EXPIRED = f"{NO} This has expired. Run the command again."
WENT_WRONG = f"{NO} Something went wrong on our side. Please try again in a moment."
CANCELLED = "Cancelled, nothing was changed."

log = logging.getLogger("shared")


def soon(seconds: float) -> str:
    """Gives Discord's live "in 12 seconds" text for a wait of this many seconds."""
    return f"<t:{int(time.time() + seconds) + 1}:R>"


def permissions(names) -> str:
    """Gives permission names the way Discord's settings show them, so "Manage Server" for manage_guild."""
    shown = (name.replace("guild", "server").replace("_", " ") for name in names)
    return ", ".join(name.title() for name in shown)


def listed(names) -> str:
    """Gives names as "the role", "the role and the log channel" and so on."""
    names = list(names)
    if len(names) < 2:
        return "".join(names)
    return f"{', '.join(names[:-1])} and {names[-1]}"


def refusal(error: Exception, apology: str = WENT_WRONG) -> str:
    """Gives the sentence a member reads when a command check turned them away, or the apology."""
    checks = discord.app_commands
    if isinstance(error, checks.CommandOnCooldown):
        return f"{NO} You can use this again {soon(error.retry_after)}."
    if isinstance(error, checks.MissingPermissions):
        needed = permissions(error.missing_permissions)
        return f"{NO} You need the **{needed}** permission to use this."
    if isinstance(error, checks.BotMissingPermissions):
        needed = permissions(error.missing_permissions)
        return f"{NO} I need the **{needed}** permission to do this."
    if isinstance(error, checks.NoPrivateMessage):
        return f"{NO} This only works inside a server."
    if isinstance(error, checks.CheckFailure):
        return f"{NO} You can't use this command here."
    return apology


def trouble(error: Exception, what: str) -> str:
    """Gives the sentence for a Discord action that failed: no permission to do `what`, or the stock apology."""
    if isinstance(error, discord.Forbidden):
        return f"{NO} I don't have permission to {what}."
    log.error("Could not %s", what, exc_info=error)
    return WENT_WRONG


async def say(interaction: discord.Interaction, text: str = None, **more):
    """Answers privately, whether or not the interaction was already answered."""
    if interaction.response.is_done():
        await interaction.followup.send(text, ephemeral=True, **more)
    else:
        await interaction.response.send_message(text, ephemeral=True, **more)


async def failed(
    interaction: discord.Interaction, error: Exception, apology: str = WENT_WRONG
):
    """Tells the member why a command failed in plain words and keeps the details in the log."""
    text = refusal(error, apology)
    if text == apology:
        name = interaction.command.qualified_name if interaction.command else "?"
        log.error("/%s failed", name, exc_info=error)
    try:
        await say(interaction, text)
    except discord.HTTPException:
        pass


def switch_off(view) -> None:
    """Turns off every button and menu of a view that timed out; they stay where they were, and links keep working."""
    for item in view.walk_children():
        if hasattr(item, "disabled") and not getattr(item, "url", None):
            item.disabled = True


class Confirm(discord.ui.View):
    """Two buttons that ask the member to confirm; `confirmed` is True, False, or None on a timeout."""

    def __init__(self, user_id: int, label: str = "Confirm"):
        super().__init__(timeout=60)
        self.user_id = user_id
        self.confirmed = None
        self.interaction = None
        self.yes.label = label
        if label.startswith("Turn Off"):
            self.yes.emoji = NO

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        """Lets only the member who was asked answer."""
        if interaction.user.id == self.user_id:
            return True
        await say(interaction, NOT_YOURS)
        return False

    async def settle(self, interaction: discord.Interaction, confirmed: bool):
        """Records the answer and hands back the interaction to reply with."""
        self.confirmed = confirmed
        self.interaction = interaction
        self.stop()

    @discord.ui.button(label="Confirm", style=discord.ButtonStyle.danger)
    async def yes(self, interaction: discord.Interaction, button: discord.ui.Button):
        """Confirms."""
        await self.settle(interaction, True)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def no(self, interaction: discord.Interaction, button: discord.ui.Button):
        """Cancels."""
        await self.settle(interaction, False)


async def confirm(
    interaction: discord.Interaction, question: str, label: str = "Confirm"
):
    """Asks before something is deleted; gives the button press to answer on, or None if they backed out. A question nobody answered keeps its buttons, disabled."""
    view = Confirm(interaction.user.id, label)
    text = f"⚠️ {question}"
    if interaction.response.is_done():
        asked = await interaction.followup.send(
            text, view=view, ephemeral=True, wait=True
        )
        edit = asked.edit
    else:
        await interaction.response.send_message(text, view=view, ephemeral=True)
        edit = interaction.edit_original_response
    await view.wait()
    if view.confirmed:
        return view.interaction
    try:
        if view.interaction:
            await view.interaction.response.edit_message(content=CANCELLED, view=None)
        else:
            switch_off(view)
            await edit(content=f"{text}\n\n{CANCELLED}", view=view)
    except discord.HTTPException:
        pass
    return None


async def setup(bot) -> None:
    """Nothing to load; every file under `shared/` is loaded as an extension."""
