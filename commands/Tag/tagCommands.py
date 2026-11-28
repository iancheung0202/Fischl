import datetime

import discord
from discord import app_commands
from discord.ext import commands

from commands.Tag import tagStore as store
from commands.Tag.tagEvent import HELD, log_embed
from utils.commands import SlashCommand
from utils.replies import NO, WENT_WRONG, YES, confirm, failed, log

NOT_SET_UP = (
    "{} Tag roles aren't set up in this server yet. An admin can turn them on with {}."
)


class tag_embed_modal(discord.ui.Modal, title="Tag Role Thank-You Message"):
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
            await interaction.response.send_message(
                f"{NO} Thank-you messages are no longer set up here, so the message "
                f"was not saved. Run {SlashCommand('tag thanks')} again.",
                ephemeral=True,
            )
            return

        where = "by DM" if thanks["dm"] else f'in <#{thanks["channel_id"]}>'
        embed = discord.Embed(
            title="Thank-You Message Saved",
            description=f"I'll send it {where} when a member starts wearing the server tag, at most once a day per member.",
            colour=0x00FF00,
        )
        embed.timestamp = datetime.datetime.now(datetime.timezone.utc)
        await interaction.response.send_message(embed=embed, ephemeral=True)


@app_commands.guild_only()
class TagCommands(commands.GroupCog, name="tag"):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        super().__init__()

    @app_commands.command(
        name="migrate",
        description="Move this server's tag roles from the Fischl Vanity bot to Fischl",
    )
    @app_commands.checks.has_permissions(manage_roles=True)
    async def tag_migrate(
        self,
        interaction: discord.Interaction,
    ) -> None:
        """Starts watching a server that was set up with Fischl Vanity."""
        try:
            await store.enable(self.bot.pool, interaction.guild.id)
        except Exception as e:
            await failed(interaction, e)
            return

        embed = discord.Embed(
            title="Tag Roles Migrated",
            description="Your tag role settings and thank-you message from Fischl Vanity now run on Fischl. Remove Fischl Vanity from this server so the two bots don't both handle your roles.",
            colour=0x00FFBB,
        )
        embed.timestamp = datetime.datetime.now(datetime.timezone.utc)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(
        name="enable", description="Give a role to members who wear your server tag"
    )
    @app_commands.describe(
        sample_user="A member who wears the tag you want",
        role="The role to give members who wear the tag",
        log_channel="The channel where role changes are logged",
    )
    @app_commands.checks.has_permissions(manage_roles=True)
    async def tag_enable(
        self,
        interaction: discord.Interaction,
        sample_user: discord.Member,
        role: discord.Role,
        log_channel: discord.TextChannel,
    ) -> None:
        """Saves the tag, role and log channel, then gives the role to holders."""
        tag = sample_user.primary_guild
        if tag is None or tag.id is None or tag.tag is None:
            await interaction.response.send_message(
                f"{NO} {sample_user.mention} isn't wearing a server tag. Choose a member who wears the tag you want.",
                ephemeral=True,
            )
            return
        tag_server_id = tag.id

        try:
            await store.set_roles(
                self.bot.pool,
                interaction.guild.id,
                tag_server_id,
                role.id,
                log_channel.id,
            )
        except Exception as e:
            await failed(interaction, e)
            return

        embed = discord.Embed(
            title="Tag Roles Enabled",
            description=f"Members who wear the **{tag.tag}** tag get {role.mention}. Role changes are logged in {log_channel.mention}.\n\nNext, make sure my role is above {role.mention} in the server's role list.",
            colour=0x00FF00,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

        await store.enable(self.bot.pool, interaction.guild.id)

        # Only members the bot already holds; the minute check scans the rest.
        for member in interaction.guild.members:
            if (
                member.primary_guild
                and member.primary_guild.id == tag_server_id
                and member.primary_guild.tag is not None
            ):
                if role not in member.roles:
                    await member.add_roles(role)
                    await log_channel.send(embed=log_embed(member, HELD))

    @app_commands.command(
        name="disable",
        description="Turn off tag roles and delete their settings in this server",
    )
    @app_commands.checks.has_permissions(manage_roles=True)
    async def tag_disable(
        self,
        interaction: discord.Interaction,
    ) -> None:
        """Asks first, then forgets the server's tag role and thank-you settings."""
        pool, guild_id = self.bot.pool, interaction.guild.id
        not_set_up = NOT_SET_UP.format(NO, SlashCommand("tag enable"))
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
            "Turn off tag roles in this server? This deletes the tag, role and log "
            "channel settings and the thank-you message. Members keep the roles "
            "they already have.",
            "Turn Off",
        )
        if press is None:
            return
        try:
            found = await store.disable(pool, guild_id)
        except Exception:
            log.exception("/tag disable failed")
            await press.response.edit_message(content=WENT_WRONG, view=None)
            return
        text = (
            f"{YES} Tag roles are turned off and their settings were deleted. "
            f"You can set them up again with {SlashCommand('tag enable')}."
        )
        await press.response.edit_message(
            content=text if found else not_set_up, view=None
        )

    @app_commands.command(
        name="thanks",
        description="Set where members who wear the tag are thanked, then write the message",
    )
    @app_commands.describe(
        dm="Send the thank-you message by DM instead of in a channel",
        channel="The channel for thank-you messages (leave empty when using DM)",
    )
    @app_commands.checks.has_permissions(manage_roles=True)
    async def tag_thanks(
        self,
        interaction: discord.Interaction,
        dm: bool = False,
        channel: discord.TextChannel = None,
    ) -> None:
        """Saves where the thank-you goes, then asks for the message."""
        if not dm and not channel:
            await interaction.response.send_message(
                f"{NO} Choose a `channel` or set `dm` to True, so I know where to send the thank-you message.",
                ephemeral=True,
            )
            return
        if dm and channel:
            await interaction.response.send_message(
                f"{NO} Choose either a `channel` or `dm`, not both.",
                ephemeral=True,
            )
            return

        try:
            await store.set_thanks(
                self.bot.pool, interaction.guild.id, channel.id if channel else None, dm
            )
        except Exception as e:
            await failed(interaction, e)
            return
        await interaction.response.send_modal(tag_embed_modal())


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(TagCommands(bot))
