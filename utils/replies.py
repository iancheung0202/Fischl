"""The bot's one voice: the icons, stock sentences and small reply helpers every system uses."""

import logging
import time

import discord

YES = "<:yes:1036811164891480194>"
NO = "<:no:1036810470860013639>"
SUPPORT = "https://discord.gg/kaycd3fxHh"

NOT_YOURS = f"{NO} This isn't yours to use. Run the command yourself to get your own."
EXPIRED = f"{NO} This has expired. Run the command again."
WENT_WRONG = (
    f"{NO} Something went wrong on our side. Please try again; if it keeps "
    f"happening, tell us in the [support server]({SUPPORT})."
)

log = logging.getLogger("fischl")


def soon(seconds: float) -> str:
    """Gives Discord's live "in 12 seconds" text for a wait of this many seconds."""
    return f"<t:{int(time.time() + seconds) + 1}:R>"


def refusal(error: Exception) -> str:
    """Gives the sentence a member reads when a command check turned them away, or the stock apology."""
    checks = discord.app_commands
    if isinstance(error, checks.CommandOnCooldown):
        return f"{NO} You can use this again {soon(error.retry_after)}."
    if isinstance(error, checks.MissingPermissions):
        needed = ", ".join(
            name.replace("_", " ").title() for name in error.missing_permissions
        )
        return f"{NO} You need the **{needed}** permission to use this."
    if isinstance(error, checks.BotMissingPermissions):
        needed = ", ".join(
            name.replace("_", " ").title() for name in error.missing_permissions
        )
        return f"{NO} I need the **{needed}** permission to do this."
    if isinstance(error, checks.NoPrivateMessage):
        return f"{NO} This only works inside a server."
    if isinstance(error, checks.CheckFailure):
        return f"{NO} You can't use this command here."
    return WENT_WRONG


async def say(interaction: discord.Interaction, text: str = None, **more):
    """Answers privately, whether or not the interaction was already answered."""
    if interaction.response.is_done():
        await interaction.followup.send(text, ephemeral=True, **more)
    else:
        await interaction.response.send_message(text, ephemeral=True, **more)


async def failed(interaction: discord.Interaction, error: Exception):
    """Tells the member why a command failed in plain words and keeps the details in the log."""
    text = refusal(error)
    if text == WENT_WRONG:
        name = interaction.command.qualified_name if interaction.command else "?"
        log.error("/%s failed", name, exc_info=error)
    try:
        await say(interaction, text)
    except discord.HTTPException:
        pass


class Confirm(discord.ui.View):
    """Two buttons that ask the member to confirm; `confirmed` is True, False, or None on a timeout."""

    def __init__(self, user_id: int, label: str = "Confirm", danger: bool = True):
        super().__init__(timeout=60)
        self.user_id = user_id
        self.confirmed = None
        self.interaction = None
        self.yes.label = label
        self.yes.style = (
            discord.ButtonStyle.danger if danger else discord.ButtonStyle.success
        )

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
    """Asks before something is deleted; gives the button press to answer on, or None if they backed out."""
    view = Confirm(interaction.user.id, label)
    await say(interaction, f"⚠️ {question}", view=view)
    await view.wait()
    if view.confirmed:
        return view.interaction
    text = "Cancelled, nothing was changed."
    if view.interaction:
        await view.interaction.response.edit_message(content=text, view=None)
    else:
        await interaction.edit_original_response(content=text, view=None)
    return None
