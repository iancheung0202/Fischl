import datetime

import discord
from discord import app_commands
from discord.ext import commands

from commands.Sticky import stickyStore as store
from utils.commands import SlashCommand
from utils.replies import NO, YES, confirm, failed, say

LIMIT = 2000  # characters Discord allows in one message


async def refresh(bot):
    """Has the listener read the watched channels again; a failure is only printed."""
    try:
        await bot.get_cog("StickyHandler").load()
    except Exception as e:
        print(f"[Sticky] Failed to reload the watched channels: {e}")


async def unstick(bot, channel):
    """Forgets the channel's oldest stuck message and deletes it; False if none."""
    message_id = await store.take(bot.pool, channel.id)
    if message_id is None:
        return False
    try:
        old = await channel.fetch_message(message_id)
        await old.delete()
    except Exception:
        pass
    return True


@app_commands.guild_only()
class Sticky(commands.GroupCog, name="sticky"):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        super().__init__()

    @app_commands.command(
        name="enable", description="Enable sticky messages in a channel"
    )
    @app_commands.describe(
        message="The text to keep at the bottom of the channel",
        channel="The channel to enable sticky messages in (current channel if not provided)",
    )
    @app_commands.checks.bot_has_permissions(manage_messages=True)
    @app_commands.checks.has_permissions(manage_messages=True)
    async def sticky_enable(
        self,
        interaction: discord.Interaction,
        message: str,
        channel: discord.TextChannel = None,
    ) -> None:
        """Sticks a message to a channel, in place of its oldest one."""
        if channel is None:
            channel = interaction.channel

        if len(message) > LIMIT:
            return await say(
                interaction,
                f"{NO} A sticky message can be up to {LIMIT:,} characters long, and yours has {len(message):,}. Shorten it and try again.",
            )
        try:
            msg = await channel.send(message)
        except discord.Forbidden:
            return await say(
                interaction,
                f"{NO} I can't send messages in {channel.mention}. Give me the **Send Messages** permission there and try again.",
            )
        await unstick(self.bot, channel)
        await store.add(self.bot.pool, channel.id, msg.id, message)

        embed = discord.Embed(
            title="Sticky Message Enabled",
            description=f"{YES} Your message now stays at the bottom of {channel.mention}. Use {SlashCommand('sticky enable')} again to change it, or {SlashCommand('sticky disable')} to remove it.",
            colour=0x00FF00,
        )
        embed.timestamp = datetime.datetime.now(datetime.timezone.utc)
        await interaction.response.send_message(embed=embed, ephemeral=True)
        await store.enable(self.bot.pool, channel.id)
        await refresh(self.bot)

    @app_commands.command(
        name="disable", description="Disable sticky messages in a channel"
    )
    @app_commands.describe(
        channel="The channel to disable sticky messages in (current channel if not provided)"
    )
    @app_commands.checks.bot_has_permissions(manage_messages=True)
    @app_commands.checks.has_permissions(manage_messages=True)
    async def sticky_disable(
        self, interaction: discord.Interaction, channel: discord.TextChannel = None
    ) -> None:
        """Removes the channel's oldest stuck message once the member confirms."""
        if channel is None:
            channel = interaction.channel

        none = f"{NO} Sticky messages aren't set up in {channel.mention} yet. You can turn them on with {SlashCommand('sticky enable')}."
        if await store.oldest(self.bot.pool, channel.id) is None:
            return await say(interaction, none)
        pressed = await confirm(
            interaction,
            f"Remove the sticky message in {channel.mention}? This deletes its saved text and the message itself.",
            "Remove Sticky",
        )
        if pressed is None:
            return
        if not await unstick(self.bot, channel):
            return await pressed.response.edit_message(content=none, view=None)
        await pressed.response.edit_message(
            content=f"{YES} The sticky message in {channel.mention} was removed. You can add a new one with {SlashCommand('sticky enable')}.",
            view=None,
        )
        await store.leave(self.bot.pool, channel.id)
        await refresh(self.bot)

    @sticky_enable.error
    @sticky_disable.error
    async def sticky_error(self, interaction: discord.Interaction, error: Exception):
        """Tells the member why the command failed, without the error text."""
        await failed(interaction, error)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Sticky(bot))
