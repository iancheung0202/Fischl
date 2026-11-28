import datetime
import random
import re

import discord
from discord.ext import commands
from enkapy import Enka

from commands.CoOp import coOpStore as store
from commands.CoOp import coOpTexts as texts
from utils.replies import log

CO_OP_CHANNEL_ID = 1230900481023541258


# Each region's name, its helper role, and its embed colour.
REGIONS = (
    ("NA", 1324388256166580294, 0x6161F9),
    ("EU", 1324388110469042240, 0x50C450),
    ("Asia", 1324388341566673007, 0xF96262),
    ("SAR", 1324388413163704363, 0xF7D31A),
)
GAME = "Genshin Impact"
REP_ROLE = (
    "Members with **25+ rep points** can earn the <@&1233873593268703292> role "
    "by opening a ticket <:cuteribbon:1180277888168247316>"
)


def panel(guild, channel):
    """Gives the request panel of this server."""
    embed = texts.panel(
        GAME,
        f"https://discord.com/channels/{guild.id}/customize-community",
        f"- {REP_ROLE}\n- Your UID and World Level are saved for next time.\n",
    )
    embed.set_image(
        url="https://media.discordapp.net/attachments/957252297501577276/965133143365550090/unknown.png"
    )
    embed.set_footer(text=f"{guild.name} • #{channel.name}", icon_url=guild.icon.url)
    return embed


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
        uid_value = self.uid.value.strip()
        if uid_value:
            await store.save_uid(
                interaction.client.pool, interaction.user.id, uid_value
            )

        coop_channel = interaction.client.get_channel(CO_OP_CHANNEL_ID)
        region, role, embedColor = next(
            found for found in REGIONS if found[0] in self.title
        )
        helperRole = interaction.guild.get_role(role)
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
        embed.set_footer(
            icon_url=interaction.guild.icon.url, text=interaction.guild.name
        )
        embed.timestamp = datetime.datetime.now(datetime.timezone.utc)

        emote = random.choice(
            ["<:yae_hi:1364813223307645000>", "<:lumine_hello:1364813205016412211>"]
        )
        msg = await coop_channel.send(
            content=texts.asking(emote, interaction.user, helperRole),
            embed=embed,
            view=CoOpView(),
        )
        await msg.create_thread(
            name=f"{interaction.user.name} - {embedTitle}", auto_archive_duration=1440
        )
        await interaction.response.send_message(
            texts.sent(msg.jump_url), ephemeral=True
        )
        async for msge in interaction.channel.history(limit=10):
            if (
                msge.author == interaction.client.user
                and msge.embeds
                and msge.embeds[0].title is not None
                and texts.panel_title(GAME) in msge.embeds[0].title
            ):
                await msge.delete()

        await interaction.channel.send(
            embed=panel(interaction.guild, interaction.channel), view=CoOpButtonView()
        )


class UnClaimButton(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label=texts.UNCLAIM, style=discord.ButtonStyle.red, custom_id="unclaimcelestial"
    )
    async def unclaimcelestial(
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
        label=texts.CLAIM,
        style=discord.ButtonStyle.green,
        custom_id="accepthelpcelestial",
    )
    async def accepthelpcelestial(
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

        description = interaction.message.embeds[0].description
        wanted = next((role for region, role, _ in REGIONS if region in description), 0)
        correct = any(role.id == wanted for role in interaction.user.roles)
        if not (correct):
            await interaction.response.send_message(
                texts.NO_ROLE + texts.GET_ROLE, ephemeral=True
            )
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
        label=texts.CLOSE,
        style=discord.ButtonStyle.red,
        custom_id="closehelpcelestial",
    )
    async def closehelp(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ):
        await closeCoOpRequest(interaction)

    @discord.ui.button(
        label=texts.COPY,
        style=discord.ButtonStyle.grey,
        custom_id="copyrawuidcelestial",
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
        custom_id="closehelpcelestial",
        disabled=True,
    )
    async def resolved(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ):
        pass


class CoOpButtonView(discord.ui.View):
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
        uid, wl = await self.fetch_uid_and_wl(interaction)
        modal = CoOpHelpModal(
            title=f"{texts.FORM} - {button.label}",
            uid_default=uid,
            wl_default=str(wl) if wl is not None else None,
        )
        await interaction.response.send_modal(modal)

    @discord.ui.button(
        label="NA", style=discord.ButtonStyle.blurple, custom_id="nacoopcelestial"
    )
    async def na(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.ask(interaction, button)

    @discord.ui.button(
        label="EU", style=discord.ButtonStyle.blurple, custom_id="eucoopcelestial"
    )
    async def eu(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.ask(interaction, button)

    @discord.ui.button(
        label="Asia", style=discord.ButtonStyle.blurple, custom_id="asiacoopcelestial"
    )
    async def asia(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.ask(interaction, button)

    @discord.ui.button(
        label="SAR", style=discord.ButtonStyle.blurple, custom_id="sarcoopcelestial"
    )
    async def sar(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.ask(interaction, button)

    @discord.ui.button(
        label=texts.REP_INFO,
        style=discord.ButtonStyle.grey,
        custom_id="repsystemcoopcelestial",
    )
    async def howToUseCoOp(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ):
        await interaction.response.send_message(
            embed=texts.rep_info(f"\n- {REP_ROLE}"), ephemeral=True
        )


class CoOpSendViewCelestial(commands.Cog):
    def __init__(self, bot):
        self.client = bot

    @commands.Cog.listener()
    async def on_message(self, message):
        if message.author == self.client.user or message.author.bot == True:
            return

        if message.content == "-cooppanel" and message.guild.id == 1168706427435622410:
            await message.channel.send(
                embed=panel(message.guild, message.channel), view=CoOpButtonView()
            )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(CoOpSendViewCelestial(bot))
