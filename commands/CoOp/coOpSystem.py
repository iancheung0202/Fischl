import datetime
import random
import re

import discord
from discord import app_commands
from discord.ext import commands
from enkapy import Enka

from commands.CoOp import coOpSettings
from commands.CoOp import coOpStore as store
from commands.CoOp import coOpTexts as texts
from shared.Utility import designer
from utils.commands import SlashCommand
from utils.replies import CANCELLED, NO, YES, failed, log, say, trouble

# Liyue Harbor's Carry Committee may claim a request in any region.
CARRY = {1073116154798809098: 1145946099270549535}


def not_set_up():
    """Gives the reply for a server where co-op is off."""
    return (
        f"{NO} Co-op isn't set up in this server yet. "
        f"An admin can turn it on with {SlashCommand('co-op settings')}."
    )


def no_channel():
    """Gives the reply for a server whose co-op channel was deleted."""
    return (
        f"{NO} The co-op channel no longer exists. An admin can select a new one "
        f"with {SlashCommand('co-op settings')}."
    )


async def closeCoOpRequest(interaction):
    match = re.search(r"<@(\d+)>", interaction.message.content)
    if match:
        userID = match.group(1)
    else:
        userID = " "
    if (
        str(userID) == str(interaction.user.id)
        or interaction.user.guild_permissions.administrator
    ):
        embed = interaction.message.embeds[0]
        await interaction.response.edit_message(
            content=texts.closed(interaction.message.content),
            embed=embed,
            view=CoOpViewResolved(),
        )
    else:
        await interaction.response.send_message(texts.NOT_REQUESTER, ephemeral=True)


class CoOpHelpModal(discord.ui.Modal):

    def __init__(self, title=texts.FORM, uid_default=None, wl_default=None):
        super().__init__(title=title, timeout=None)
        self.uid = discord.ui.TextInput(
            label="Your UID",
            style=discord.TextStyle.short,
            placeholder=texts.UID_HINT,
            required=True,
            default=str(uid_default) if uid_default else "",
            max_length=10,
        )
        self.wl = discord.ui.TextInput(
            label="Your World Level",
            style=discord.TextStyle.short,
            placeholder="Your World Level, 0 to 9",
            required=True,
            default=str(wl_default) if wl_default else "",
            max_length=1,
        )
        self.runs = discord.ui.TextInput(
            label="Number of Runs",
            style=discord.TextStyle.short,
            placeholder=texts.RUNS_HINT,
            required=True,
            max_length=2,
        )
        self.request = discord.ui.TextInput(
            label="Your Help Request",
            style=discord.TextStyle.long,
            placeholder=texts.REQUEST_HINT,
            required=True,
            max_length=2000,
        )
        self.add_item(self.uid)
        self.add_item(self.wl)
        self.add_item(self.runs)
        self.add_item(self.request)

    async def on_submit(self, interaction: discord.Interaction):
        pool = interaction.client.pool
        uid_value = self.uid.value.strip()
        if uid_value:
            await store.save_uid(pool, interaction.user.id, uid_value)

        settings = await store.server(pool, interaction.guild.id)
        coop_channel = interaction.client.get_channel(settings["channel_id"])
        if coop_channel is None:
            await interaction.response.send_message(no_channel(), ephemeral=True)
            return
        region, role, embedColor = next(
            found for found in store.REGIONS if found[0] in self.title
        )
        helperRole = interaction.guild.get_role(settings[role])
        embedTitle = f"{region} Region Co-op Request"

        embed = discord.Embed(description=texts.steps(embedTitle), color=embedColor)
        embed.add_field(name="UID", value=f"> {self.uid.value}", inline=True)
        embed.add_field(name="World Level", value=f"> WL{self.wl.value}", inline=True)
        embed.add_field(
            name="Runs",
            value=f"> {self.runs.value} run{'s' if self.runs.value.isdigit() and int(self.runs.value) > 1 else ''}",
            inline=True,
        )
        embed.add_field(name="Request", value=f"> {self.request.value}", inline=False)
        try:
            embed.set_footer(
                icon_url=interaction.guild.icon.url, text=interaction.guild.name
            )
        except Exception:
            embed.set_footer(text=interaction.guild.name)
        embed.timestamp = datetime.datetime.now(datetime.timezone.utc)

        emote = random.choice(
            ["<:yae_hi:1364813223307645000>", "<:lumine_hello:1364813205016412211>"]
        )
        msg = await coop_channel.send(
            content=texts.asking(emote, interaction.user, helperRole),
            embed=embed,
            view=CoOpView(),
        )

        await interaction.response.send_message(
            texts.sent(msg.jump_url), ephemeral=True
        )
        thread = await msg.create_thread(
            name=f"{interaction.user.name} - {embedTitle}", auto_archive_duration=1440
        )

        try:
            old = await store.take_panel(pool, interaction.channel.id)
            if old is not None:
                oldMsg = None
                try:
                    oldMsg = await interaction.channel.fetch_message(old)
                    await oldMsg.delete()
                except Exception:
                    pass
                newMsg = await interaction.channel.send(
                    oldMsg.content,
                    embed=oldMsg.embeds[0],
                    view=CoOpButtonViewSystem(),
                )
                await store.stick_panel(pool, interaction.channel.id, newMsg.id)
        except Exception as error:
            log.warning("co-op panel was not sent again", exc_info=error)


class UnClaimButton(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label=texts.UNCLAIM, style=discord.ButtonStyle.red, custom_id="unclaimsystem"
    )
    async def unclaimsystem(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ):
        id = texts.request_id(interaction.message.content)
        ogMsg = await interaction.channel.fetch_message(id)
        embed = ogMsg.embeds[0]
        desc = texts.without_claim(embed.description, interaction.user)
        if desc is None:
            await interaction.response.send_message(
                content=texts.NOT_CLAIMED, ephemeral=True
            )
            return
        embed.description = desc
        content = ogMsg.content
        await ogMsg.edit(content=content, embed=embed, view=CoOpView())
        thread = await interaction.guild.fetch_channel(id)
        await thread.send(texts.left(interaction.user))
        await interaction.response.send_message(content=texts.UNCLAIMED, ephemeral=True)


class CoOpView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label=texts.CLAIM, style=discord.ButtonStyle.green, custom_id="accepthelpsystem"
    )
    async def accepthelpsystem(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ):
        thread = await interaction.guild.fetch_channel(interaction.message.id)
        match = re.search(r"<@(\d+)>", interaction.message.content)
        if match:
            userID = match.group(1)
        else:
            userID = " "
        if str(userID) == str(interaction.user.id):
            await interaction.response.send_message(texts.OWN_REQUEST, ephemeral=True)
            return

        if str(interaction.user.id) in interaction.message.embeds[0].description:
            await interaction.response.send_message(
                texts.already_claimed(interaction.message.id),
                view=UnClaimButton(),
                ephemeral=True,
            )
            return

        oldembed = interaction.message.embeds[0]
        if oldembed.description.count("Claimed by") >= 3:
            await interaction.response.send_message(texts.FULL, ephemeral=True)
            return

        settings = await store.server(interaction.client.pool, interaction.guild.id)
        if settings is None:
            await interaction.response.send_message(not_set_up(), ephemeral=True)
            return
        description = interaction.message.embeds[0].description
        wanted = next(
            (role for region, role, _ in store.REGIONS if region in description), None
        )
        allowed = {
            settings[wanted] if wanted else None,
            CARRY.get(interaction.guild.id),
        }
        correct = any(role.id in allowed for role in interaction.user.roles)

        if not (correct):
            await interaction.response.send_message(texts.NO_ROLE, ephemeral=True)
            return

        await thread.send(texts.joined(interaction.user))
        embed = interaction.message.embeds[0]
        embed.description = texts.claim_line(interaction.user) + embed.description
        content = interaction.message.content
        await interaction.message.edit(content=content, embed=embed, view=CoOpView())
        await interaction.response.send_message(
            texts.claimed(interaction.message.id),
            view=UnClaimButton(),
            ephemeral=True,
        )

    @discord.ui.button(
        label=texts.CLOSE, style=discord.ButtonStyle.red, custom_id="closehelpsystem"
    )
    async def closehelp(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ):
        await closeCoOpRequest(interaction)

    @discord.ui.button(
        label=texts.COPY,
        style=discord.ButtonStyle.grey,
        custom_id="copyrawuidsystem",
    )
    async def copyrawuid(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ):
        await interaction.response.send_message(
            texts.uid_in(interaction.message), ephemeral=True
        )


class CoOpViewResolved(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label=texts.CLOSED,
        style=discord.ButtonStyle.grey,
        custom_id="closehelpsystem",
        disabled=True,
    )
    async def resolved(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ):
        pass


class CoOpButtonViewSystem(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    async def fetch_uid_and_wl(self, interaction):
        try:
            uid = int(await store.uid(interaction.client.pool, interaction.user.id))
        except Exception:
            uid = None

        wl = None
        if uid:
            try:
                client = Enka()
                await client.load_lang()
                user = await client.fetch_user(uid)
                wl = user.player.worldLevel
            except Exception as error:
                log.info("Enka gave no world level: %s", error)
                wl = None
        return uid, wl

    async def ask(self, interaction, button):
        """Opens the request form for the button's region."""
        if await store.server(interaction.client.pool, interaction.guild.id) is None:
            await interaction.response.send_message(not_set_up(), ephemeral=True)
            return
        uid, wl = await self.fetch_uid_and_wl(interaction)
        modal = CoOpHelpModal(
            title=f"{texts.FORM} - {button.label}",
            uid_default=uid,
            wl_default=str(wl) if wl is not None else None,
        )
        await interaction.response.send_modal(modal)

    @discord.ui.button(
        label="NA", style=discord.ButtonStyle.blurple, custom_id="nasystem"
    )
    async def na(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.ask(interaction, button)

    @discord.ui.button(
        label="EU", style=discord.ButtonStyle.blurple, custom_id="eusystem"
    )
    async def eu(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.ask(interaction, button)

    @discord.ui.button(
        label="Asia", style=discord.ButtonStyle.blurple, custom_id="asiasystem"
    )
    async def asia(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.ask(interaction, button)

    @discord.ui.button(
        label="SAR", style=discord.ButtonStyle.blurple, custom_id="sarsystem"
    )
    async def sar(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.ask(interaction, button)


SENT = (
    f"{YES} Co-op panel sent.{{}} Wrong channel? Delete the panel and run "
    f"{{}} in the right one.{{}}"
)
STICKY = " It will stay the last message in this channel."
NEEDS_TEXT = (
    f"{NO} Give the panel a title or a description to use the images, the footer "
    "and the time."
)


def new_panel(guild):
    """Gives the message a new request panel starts as: no color, and the server icon beside the footer once it has text."""
    message = designer.blank()
    designer.set_part(message, "color", None)
    designer.set_part(message, "footer_icon", guild.icon.url if guild.icon else "")
    return message


async def stick(pool, channel, message):
    """Makes a message the channel's sticky panel, deleting the one before it."""
    try:
        old = await store.take_panel(pool, channel.id)
        if old is not None:
            await (await channel.fetch_message(old)).delete()
    except Exception:
        pass
    await store.stick_panel(pool, channel.id, message.id)


async def design_panel(interaction, sticky):
    """Opens the designer on a new request panel, which Save sends to the channel."""
    pool, channel, sent = interaction.client.pool, interaction.channel, []

    async def post(press, message):
        """Sends the panel, or gives the sentence saying why it cannot be sent."""
        data = message["embed_data"]
        extras = (data["thumbnail"], data["image"], data["timestamp"])
        if not (data["title"] or data["description"]) and (
            any(extras) or data["footer"]["text"]
        ):
            return NEEDS_TEXT
        try:
            posted = await channel.send(
                **designer.COOP_PANEL.dump(message), view=CoOpButtonViewSystem()
            )
        except discord.HTTPException as error:
            return trouble(error, "send messages in this channel")
        if sticky:
            await stick(pool, channel, posted)
        sent.append(posted)

    async def done(press):
        """Says the panel was sent, or that nothing was."""
        if not sent:
            return await say(press, CANCELLED)
        off = await store.server(pool, interaction.guild.id) is None
        hint = (
            f" Co-op is off, so turn it on with {SlashCommand('co-op settings')} first."
            if off
            else ""
        )
        text = SENT.format(STICKY if sticky else "", SlashCommand("co-op panel"), hint)
        await say(press, text)

    await designer.open(
        interaction,
        new_panel(interaction.guild),
        save=post,
        done=done,
        parts=designer.COOP_PANEL.parts,
        title="Co-op Panel",
        empty_ok=True,
    )


@app_commands.guild_only()
class CoOp(commands.GroupCog, name="co-op"):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        super().__init__()

    async def cog_load(self):
        await store.create(self.bot.pool)

    @app_commands.command(
        name="settings",
        description="Set up and manage co-op requests and reputation in this server",
    )
    @app_commands.checks.has_permissions(manage_messages=True, manage_guild=True)
    async def coop_settings(self, interaction: discord.Interaction) -> None:
        """Opens the settings panel."""
        await coOpSettings.CoOpPanel.open(interaction)

    @coop_settings.error
    async def coop_settings_error(
        self, interaction: discord.Interaction, error: Exception
    ):
        await failed(interaction, error)

    @app_commands.command(
        name="panel",
        description="Design a co-op request panel and send it to this channel",
    )
    @app_commands.describe(
        is_sticky_panel="Keep the panel as the last message in this channel",
    )
    @app_commands.checks.bot_has_permissions(
        create_public_threads=True, send_messages_in_threads=True
    )
    @app_commands.checks.has_permissions(manage_messages=True, manage_guild=True)
    async def coop_panel(
        self, interaction: discord.Interaction, is_sticky_panel: bool
    ) -> None:
        """Opens the designer on a new request panel."""
        await design_panel(interaction, is_sticky_panel)

    @coop_panel.error
    async def coop_panel_error(
        self, interaction: discord.Interaction, error: Exception
    ):
        await failed(interaction, error)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(CoOp(bot))
