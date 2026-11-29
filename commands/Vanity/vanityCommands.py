import datetime
import re

import discord
from discord import app_commands
from discord.ext import commands

from commands.Vanity import vanityStore as store
from commands.Vanity.vanityEvent import HELD, log_embed
from utils.commands import SlashCommand
from utils.replies import NO, WENT_WRONG, YES, confirm, failed, log

NOT_SET_UP = "{} Vanity roles aren't set up in this server yet. An admin can turn them on with {}."

LINK_PATTERN = re.compile(r"^[\w.-]+\.[a-zA-Z]{2,}/.+$")


async def refresh(bot):
    """Has the listener read the settings again; a failure is only printed."""
    try:
        await bot.get_cog("OnStatusUpdate").load()
    except Exception as e:
        print(f"[Vanity] Failed to reload the vanity settings: {e}")


class embed_modal(discord.ui.Modal, title="Vanity Role Thank-You Message"):
    msg = discord.ui.TextInput(
        label="Message Content",
        style=discord.TextStyle.paragraph,
        placeholder="You can use the variables listed at fischl.app/variables.",
        max_length=2000,
        required=False,
    )
    embedtitle = discord.ui.TextInput(
        label="Embed Title",
        style=discord.TextStyle.paragraph,
        placeholder="You can use the variables listed at fischl.app/variables.",
        max_length=256,
        required=False,
    )
    description = discord.ui.TextInput(
        label="Embed Description",
        style=discord.TextStyle.paragraph,
        placeholder="You can use the variables listed at fischl.app/variables.",
        max_length=4000,
        required=False,
    )
    color = discord.ui.TextInput(
        label="Embed Color",
        style=discord.TextStyle.short,
        placeholder="A hex code, such as #ff0000.",
        max_length=7,
        required=False,
    )
    image = discord.ui.TextInput(
        label="Embed Image",
        style=discord.TextStyle.paragraph,
        placeholder="A permanent link to an image.",
        required=False,
    )

    async def on_submit(self, interaction: discord.Interaction):
        """Saves the message and confirms where it will be sent."""
        pool = interaction.client.pool
        try:
            await store.set_message(
                pool,
                interaction.guild.id,
                self.msg.value,
                self.embedtitle.value,
                self.description.value,
                self.color.value,
                self.image.value,
            )
            thanks = await store.thanks(pool, interaction.guild.id)
        except Exception as e:
            await failed(interaction, e)
            return

        if thanks is None:
            description = f"Thank-you messages are turned off, so it won't be sent yet. Run {SlashCommand('vanity thanks')} with a channel or DM to turn them on."
        else:
            where = "by DM" if thanks["dm"] else f'in <#{thanks["channel_id"]}>'
            description = f"I'll send it {where} when a member adds the vanity link to their status, at most once a day per member."
        embed = discord.Embed(
            title="Thank-You Message Saved",
            description=description,
            colour=0x00FF00,
        )
        embed.timestamp = datetime.datetime.now(datetime.timezone.utc)
        await interaction.response.send_message(embed=embed, ephemeral=True)


@app_commands.guild_only()
class VanityCommands(commands.GroupCog, name="vanity"):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        super().__init__()

    @app_commands.command(
        name="migrate",
        description="Move this server's vanity roles from the Fischl Vanity bot to Fischl",
    )
    @app_commands.checks.has_permissions(manage_roles=True)
    async def vanity_migrate(
        self,
        interaction: discord.Interaction,
    ) -> None:
        """Starts watching a server that was set up with Fischl Vanity."""
        try:
            await store.enable(self.bot.pool, interaction.guild.id)
        except Exception as e:
            await failed(interaction, e)
            return
        await refresh(self.bot)

        embed = discord.Embed(
            title="Vanity Roles Migrated",
            description="Your vanity role settings and thank-you message from Fischl Vanity now run on Fischl. Remove Fischl Vanity from this server so the two bots don't both handle your roles.",
            colour=0x00FFBB,
        )
        embed.timestamp = datetime.datetime.now(datetime.timezone.utc)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(
        name="enable",
        description="Give a role to members who put your invite link in their status",
    )
    @app_commands.describe(
        link="Your server's invite link, such as discord.gg/traveler",
        role="The role to give members who have the link in their status",
        log_channel="The channel where role changes are logged",
    )
    @app_commands.checks.has_permissions(manage_roles=True)
    async def vanity_enable(
        self,
        interaction: discord.Interaction,
        link: str,
        role: discord.Role,
        log_channel: discord.TextChannel,
    ) -> None:
        """Saves the link, role and log channel, then gives the role to who has the link."""
        if not LINK_PATTERN.match(link):
            await interaction.response.send_message(
                f"{NO} That doesn't look like an invite link. Write it like `discord.gg/yourinvite`.",
                ephemeral=True,
            )
            return

        try:
            await store.set_roles(
                self.bot.pool, interaction.guild.id, link, role.id, log_channel.id
            )
        except Exception as e:
            await failed(interaction, e)
            return

        link_slug = link.split(".")[1]
        embed = discord.Embed(
            title="Vanity Roles Enabled",
            description=f"Members with `{link_slug}` in their status get {role.mention}. Role changes are logged in {log_channel.mention}.\n\nNext, make sure my role is above {role.mention} in the server's role list.",
            colour=0x00FF00,
        )
        embed.timestamp = datetime.datetime.now(datetime.timezone.utc)
        await interaction.response.send_message(embed=embed, ephemeral=True)

        try:
            await store.enable(self.bot.pool, interaction.guild.id)
        except Exception as e:
            print(
                f"[Vanity] Failed to enable guild {interaction.guild.id} after saving: {e}"
            )
        await refresh(self.bot)

        embed = discord.Embed(
            title="Vanity Role Log",
            description="Vanity role changes are logged in this channel. A member who goes offline keeps the role, and I check their status again when they come back online.",
            colour=discord.Color.blurple(),
        )
        embed.timestamp = datetime.datetime.now(datetime.timezone.utc)
        try:
            await log_channel.send(embed=embed)
        except (discord.Forbidden, discord.HTTPException) as e:
            print(
                f"[Vanity] Could not send intro message to log channel {log_channel.id} in guild {interaction.guild.id}: {e}"
            )

        await self.give_to_holders(interaction.guild, link_slug, role, log_channel)

    async def give_to_holders(self, guild, link_slug, role, log_channel):
        """Gives the role to the loaded members who already show the link."""
        for member in guild.members:
            if (link_slug in str(member.activity)) and role not in member.roles:
                try:
                    await member.add_roles(role)
                except (discord.Forbidden, discord.HTTPException) as e:
                    print(
                        f"[Vanity] Failed to add role to {member} in guild {guild.id}: {e}"
                    )
                    continue
                try:
                    await log_channel.send(embed=log_embed(member, HELD))
                except (discord.Forbidden, discord.HTTPException) as e:
                    print(
                        f"[Vanity] Failed to send role-added log for {member} in guild {guild.id}: {e}"
                    )

    @app_commands.command(
        name="disable",
        description="Turn off vanity roles and delete their settings in this server",
    )
    @app_commands.checks.has_permissions(manage_roles=True)
    async def vanity_disable(
        self,
        interaction: discord.Interaction,
    ) -> None:
        """Asks first, then forgets the server's vanity settings and its thank-you."""
        pool, guild_id = self.bot.pool, interaction.guild.id
        not_set_up = NOT_SET_UP.format(NO, SlashCommand("vanity enable"))
        try:
            found = await store.has_settings(pool, guild_id)
        except Exception as e:
            await failed(interaction, e)
            return
        if not found:
            await interaction.response.send_message(not_set_up, ephemeral=True)
            return

        press = await confirm(
            interaction,
            "Turn off vanity roles in this server? This deletes the link, role and "
            "log channel settings and the thank-you message. Members keep the roles "
            "they already have.",
            "Turn Off",
        )
        if press is None:
            return
        try:
            found = await store.disable(pool, guild_id)
        except Exception:
            log.exception("/vanity disable failed")
            await refresh(self.bot)
            await press.response.edit_message(content=WENT_WRONG, view=None)
            return
        text = (
            f"{YES} Vanity roles are turned off and their settings were deleted. "
            f"You can set them up again with {SlashCommand('vanity enable')}."
        )
        await refresh(self.bot)
        await press.response.edit_message(
            content=text if found else not_set_up, view=None
        )

    @app_commands.command(
        name="thanks",
        description="Set where members are thanked and write the message, or use no options to turn it off",
    )
    @app_commands.describe(
        dm="Send the thank-you message by DM instead of in a channel",
        channel="The channel for thank-you messages (leave empty when using DM or turning it off)",
    )
    @app_commands.checks.has_permissions(manage_roles=True)
    async def vanity_thanks(
        self,
        interaction: discord.Interaction,
        dm: bool = False,
        channel: discord.TextChannel = None,
    ) -> None:
        """Turns the thank-you off, or sets where it goes and asks for its message."""
        pool = self.bot.pool
        try:
            if not await store.has_roles(pool, interaction.guild.id):
                await interaction.response.send_message(
                    NOT_SET_UP.format(NO, SlashCommand("vanity enable")),
                    ephemeral=True,
                )
                return

            if channel is not None and dm:
                await interaction.response.send_message(
                    f"{NO} Choose either a `channel` or `dm`, not both.",
                    ephemeral=True,
                )
                return

            was_on = await store.stop_thanks(pool, interaction.guild.id)
            if channel is None and not dm:
                await interaction.response.send_message(
                    (
                        f"{YES} Thank-you messages are turned off. Vanity roles are still on."
                        if was_on
                        else f"{NO} Choose a `channel` or set `dm` to True, so I know where to send the thank-you message."
                    ),
                    ephemeral=True,
                )
                return

            await store.set_thanks(
                pool, interaction.guild.id, channel.id if channel else None, dm
            )
        except Exception as e:
            await failed(interaction, e)
            return

        await interaction.response.send_modal(embed_modal())


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(VanityCommands(bot))
