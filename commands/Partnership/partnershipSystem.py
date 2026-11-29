"""Partnerships: the /partner commands and the listener that keeps each posted panel up to date."""

import asyncio

import discord
from discord import app_commands
from discord.ext import commands
from firebase_admin import db

from commands.Partnership import partnerSettings
from commands.Partnership.partnerPanel import (  # noqa: F401
    BLURPLE,
    PartnerRequestButton,
    PartnerRequestButtonView,
    PartnershipRequestModal,
    _log_action,
    _update_panel,
    color,
    edge,
    is_color,
    lookup,
    ref,
    request_channel,
    thread_embed,
    thread_for,
    updated,
)
from utils.commands import SlashCommand
from utils.replies import NO, YES, failed, log

STATUSES = {
    "pending": ("🟡", 0xFEE75C),
    "accepted": ("🟢", 0x57F287),
    "rejected": ("🔴", 0xED4245),
    "blacklisted": ("⚫", 0x000000),
}
# What every partnership command has always asked of a member.
STAFF = app_commands.checks.has_permissions(manage_webhooks=True, manage_channels=True)
THREAD_ONLY = f"{NO} Use this inside a partnership thread."


class PartnershipFirebaseListener:
    """Updates a server's panel when its partners, groups or settings change in Firebase."""

    def __init__(self, bot):
        self.bot = bot
        self.update_queue = asyncio.Queue()
        self.update_task = None

    def start_listeners(self):
        for name in ("partners", "categories", "config"):
            db.reference(f"Partner/{name}").listen(self.changed)
        self.update_task = asyncio.create_task(self._process_updates())
        print("[Partnership] Firebase listeners started successfully")

    def stop_listeners(self):
        if self.update_task:
            self.update_task.cancel()

    def changed(self, event):
        """Queues every server a Firebase event touches; runs on Firebase's thread."""
        if event.path == "/":
            guilds = list(event.data.keys()) if event.data else []
        else:
            guilds = event.path.split("/")[1:2]
        for guild_id in guilds:
            if not guild_id:
                continue
            try:
                asyncio.run_coroutine_threadsafe(
                    self.update_queue.put(int(guild_id)), self.bot.loop
                )
            except Exception as e:
                print(f"[Partnership] Error queuing update: {e}")

    async def _process_updates(self):
        """Updates each queued server once after 2 quiet seconds."""
        pending = {}
        while True:
            try:
                try:
                    guild_id = await asyncio.wait_for(
                        self.update_queue.get(), timeout=2.0
                    )
                    pending[guild_id] = None
                except asyncio.TimeoutError:
                    if pending:
                        guilds = list(pending)
                        pending.clear()
                        for guild_id in guilds:
                            await self._execute_panel_update(guild_id)
                        await asyncio.sleep(0.5)
            except asyncio.CancelledError:
                break
            except Exception as e:
                print(f"[Partnership] Error processing updates: {e}")
                await asyncio.sleep(1)

    async def _execute_panel_update(self, guild_id):
        try:
            if not ref("panels", guild_id).get():
                return
            result = await _update_panel(guild_id, self.bot)
            if updated(result):
                print(f"[Partnership] Panel update successful for guild {guild_id}")
            elif result is not None:
                print(
                    f"[Partnership] Panel update failed for guild {guild_id}: {result}"
                )
        except Exception as e:
            print(
                f"[Partnership] Error executing panel update for guild {guild_id}: {e}"
            )


class Partner(commands.GroupCog, name="partner"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.firebase_listener = PartnershipFirebaseListener(bot)

    async def cog_load(self):
        self.firebase_listener.start_listeners()

    async def cog_unload(self):
        self.firebase_listener.stop_listeners()

    async def cog_app_command_error(
        self, interaction: discord.Interaction, error: Exception
    ):
        """Tells the member why a command failed, without the error's own text."""
        await failed(interaction, error)

    @app_commands.command(
        name="status", description="Update the status of this partnership thread"
    )
    @app_commands.describe(status="New status", reason="Reason for the change")
    @app_commands.choices(
        status=[
            app_commands.Choice(name="🟡 Pending", value="pending"),
            app_commands.Choice(name="🟢 Accepted", value="accepted"),
            app_commands.Choice(name="🔴 Rejected", value="rejected"),
            app_commands.Choice(name="⚫ Blacklisted", value="blacklisted"),
        ]
    )
    @STAFF
    async def partner_status(
        self,
        interaction: discord.Interaction,
        status: str,
        reason: str = "No reason provided",
    ):
        if not isinstance(interaction.channel, discord.Thread):
            await interaction.response.send_message(THREAD_ONLY, ephemeral=True)
            return

        emoji, colour = STATUSES[status]
        old_name = interaction.channel.name
        for mark, _ in STATUSES.values():
            old_name = old_name.removeprefix(mark)
        old_name = old_name.strip()
        await interaction.channel.edit(name=f"{emoji} {old_name}")

        async for message in interaction.channel.history(limit=2, oldest_first=True):
            if (
                message.author.id != interaction.client.user.id
                or len(message.embeds) == 0
            ):
                continue
            embed = message.embeds[0]
            embed.color = colour
            embed.set_footer(
                text=f"Status: {emoji} {status.capitalize()} | Reason: {reason}"
            )
            await message.edit(embed=embed)

        await _log_action(
            interaction.client,
            interaction.guild.id,
            interaction.user,
            f"Partner Status Updated {emoji}",
            {"Server Name": old_name},
        )
        await interaction.response.send_message(
            f"{YES} Status set to {emoji} {status.capitalize()}.", ephemeral=True
        )

    @app_commands.command(
        name="invite",
        description="Invite a server representative to this partnership thread",
    )
    @app_commands.describe(user="Member to invite")
    async def partner_invite(
        self, interaction: discord.Interaction, user: discord.User
    ):
        if not isinstance(interaction.channel, discord.Thread):
            await interaction.response.send_message(THREAD_ONLY, ephemeral=True)
            return

        try:
            await interaction.channel.add_user(user)
            await interaction.response.send_message(
                f"{YES} {user.mention} was added to this thread.", ephemeral=True
            )
        except Exception:
            log.warning("Partnership thread invite failed", exc_info=True)
            await interaction.response.send_message(
                f"{NO} I couldn't add {user.mention}. Check that they are in this server and that I can manage this thread.",
                ephemeral=True,
            )

    @app_commands.command(
        name="create",
        description="Create a partnership thread yourself (ignores the blacklist)",
    )
    @app_commands.describe(invite_link="The server's permanent invite link")
    @STAFF
    async def partner_create(self, interaction: discord.Interaction, invite_link: str):
        await interaction.response.defer(ephemeral=True)
        config = ref("config", interaction.guild.id).get()
        channel = await request_channel(interaction, config)
        if not channel:
            return

        data = await lookup(interaction, invite_link, with_counts="true")
        if not data:
            return
        code = invite_link.split("/")[-1]
        guild = data["guild"]

        thread = await thread_for(channel, interaction.client.user.id, guild["id"])
        if thread:
            await interaction.followup.send(
                f"{NO} That server already has a partnership thread, {thread.mention}.",
                ephemeral=True,
            )
            return

        thread = await channel.create_thread(
            name=f"🟡 {guild.get('name')}", type=discord.ChannelType.private_thread
        )
        embed = thread_embed(
            "Partnership Thread (Started by Staff)", data, "Staff", interaction.user
        )
        await thread.send(content=invite_link, embed=embed)
        await _log_action(
            interaction.client,
            interaction.guild.id,
            interaction.user,
            f"Partnership Thread Created by Staff ({guild.get('name')})",
            {
                "Server ID": guild.get("id"),
                "Server Name": guild.get("name"),
                "Invite Link": f"https://discord.gg/{code}",
                "Members": data.get("approximate_member_count", "Unknown"),
            },
        )
        await interaction.followup.send(
            f"{YES} Thread created in {thread.mention}. Use {SlashCommand('partner invite')} there to invite the server's representatives.",
            ephemeral=True,
        )

    @app_commands.command(
        name="settings",
        description="Set up and manage partnerships in this server",
    )
    @STAFF
    async def partner_settings(self, interaction: discord.Interaction):
        """Opens the settings panel."""
        await partnerSettings.PartnerPanel.open(interaction)


async def setup(bot: commands.Bot):
    await bot.add_cog(Partner(bot))
