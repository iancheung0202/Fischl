import datetime
import random
import re

import discord
from discord.ext import commands

from commands.CoOp import coOpTexts as texts

CO_OP_CHANNEL_ID = 1242625641669595156


# Each region's name, its helper role, and its embed colour.
REGIONS = (
    ("NA", 1243801662682955818, 0x6161F9),
    ("EU", 1243801705666183271, 0x50C450),
    ("Asia", 1243801752508170313, 0xF96262),
    ("SEA", 1243801803032760320, 0xD935FD),
    ("HMT", 1243801856879235112, 0xF7D31A),
)
GAME = "Wuthering Waves"


def panel(guild, channel):
    """Gives the request panel of this server."""
    embed = texts.panel(
        GAME, "https://discord.com/channels/1197491630807199834/1197491632841429029"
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


class CoOpHelpModalWuwa(discord.ui.Modal, title=texts.FORM):

    uid = discord.ui.TextInput(
        label="Your UID",
        style=discord.TextStyle.short,
        placeholder=texts.UID_HINT,
        required=True,
    )
    wl = discord.ui.TextInput(
        label="Your Union Level",
        style=discord.TextStyle.short,
        placeholder="Your Union Level, 1 to 80",
        required=True,
    )
    request = discord.ui.TextInput(
        label="Your Help Request",
        style=discord.TextStyle.long,
        placeholder=texts.REQUEST_HINT,
        required=True,
    )

    async def on_submit(self, interaction: discord.Interaction):
        coop_channel = interaction.client.get_channel(CO_OP_CHANNEL_ID)
        region, role, embedColor = next(
            found for found in REGIONS if found[0] in self.title
        )
        helperRole = interaction.guild.get_role(role)
        embedTitle = f"{region} Region Co-op Request"

        embed = discord.Embed(description=texts.steps(embedTitle), color=embedColor)
        embed.add_field(name="UID", value=f"> {str(self.uid)}", inline=True)
        embed.add_field(name="Union Level", value=f"> UL{str(self.wl)}", inline=True)
        embed.add_field(name="Request", value=f"> {str(self.request)}", inline=False)
        embed.timestamp = datetime.datetime.now(datetime.timezone.utc)

        emote = random.choice(
            ["<:yae_hi:1364813223307645000>", "<:lumine_hello:1364813205016412211>"]
        )
        msg = await coop_channel.send(
            content=texts.asking(emote, interaction.user, helperRole),
            embed=embed,
            view=CoOpViewWuwa(),
        )
        await msg.create_thread(
            name=f"{interaction.user.name} - {embedTitle}", auto_archive_duration=1440
        )
        await interaction.response.send_message(
            texts.sent(msg.jump_url), ephemeral=True
        )
        async for msge in interaction.channel.history(limit=5):
            if (
                msge.author == interaction.client.user
                and msge.embeds
                and msge.embeds[0].title is not None
                and texts.panel_title(GAME) in msge.embeds[0].title
            ):
                await msge.delete()

        await interaction.channel.send(
            embed=panel(interaction.guild, interaction.channel),
            view=CoOpButtonViewWuwa(),
        )


class UnClaimButtonWuwa(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label=texts.UNCLAIM, style=discord.ButtonStyle.red, custom_id="unclaimwuwa"
    )
    async def unclaimwuwa(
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
        await ogMsg.edit(content=content, embed=embed, view=CoOpViewWuwa())
        thread = await interaction.guild.fetch_channel(id)
        await thread.send(texts.left(interaction.user))
        await interaction.response.send_message(content=texts.UNCLAIMED, ephemeral=True)


class CoOpViewWuwa(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label=texts.CLAIM, style=discord.ButtonStyle.green, custom_id="accepthelpwuwa"
    )
    async def accepthelpwuwa(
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
                view=UnClaimButtonWuwa(),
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
        await interaction.message.edit(
            content=content, embed=embed, view=CoOpViewWuwa()
        )
        await interaction.response.send_message(
            texts.claimed(interaction.message.id),
            view=UnClaimButtonWuwa(),
            ephemeral=True,
        )

    @discord.ui.button(
        label=texts.CLOSE, style=discord.ButtonStyle.red, custom_id="closehelpwuwa"
    )
    async def closehelp(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ):
        await closeCoOpRequest(interaction)

    @discord.ui.button(
        label=texts.COPY, style=discord.ButtonStyle.grey, custom_id="copyrawuidwuwa"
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
        custom_id="closehelpwuwa",
        disabled=True,
    )
    async def resolved(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ):
        pass


class CoOpButtonViewWuwa(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="NA", style=discord.ButtonStyle.blurple, custom_id="nacoopwuwa"
    )
    async def na(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(
            CoOpHelpModalWuwa(title=f"{texts.FORM} - {str(button.label)}")
        )

    @discord.ui.button(
        label="EU", style=discord.ButtonStyle.blurple, custom_id="eucoopwuwa"
    )
    async def eu(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(
            CoOpHelpModalWuwa(title=f"{texts.FORM} - {str(button.label)}")
        )

    @discord.ui.button(
        label="Asia", style=discord.ButtonStyle.blurple, custom_id="asiacoopwuwa"
    )
    async def asia(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(
            CoOpHelpModalWuwa(title=f"{texts.FORM} - {str(button.label)}")
        )

    @discord.ui.button(
        label="SEA", style=discord.ButtonStyle.blurple, custom_id="seacoopwuwa"
    )
    async def sea(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(
            CoOpHelpModalWuwa(title=f"{texts.FORM} - {str(button.label)}")
        )

    @discord.ui.button(
        label="HMT", style=discord.ButtonStyle.blurple, custom_id="hmtcoopwuwa"
    )
    async def hmt(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(
            CoOpHelpModalWuwa(title=f"{texts.FORM} - {str(button.label)}")
        )

    @discord.ui.button(
        label=texts.REP_INFO,
        style=discord.ButtonStyle.grey,
        custom_id="repsystemcoopwuwa",
    )
    async def howToUseCoOp(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ):
        await interaction.response.send_message(embed=texts.rep_info(), ephemeral=True)


class CoOpSendViewWuwa(commands.Cog):
    def __init__(self, bot):
        self.client = bot

    @commands.Cog.listener()
    async def on_message(self, message):
        if message.author == self.client.user or message.author.bot == True:
            return

        if message.content == "-cooppanel" and message.guild.id == 1197491630807199834:
            await message.channel.send(
                embed=panel(message.guild, message.channel), view=CoOpButtonViewWuwa()
            )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(CoOpSendViewWuwa(bot))
