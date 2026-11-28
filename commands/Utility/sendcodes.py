import discord
from discord import app_commands
from discord.ext import commands

from commands.Utility import posting
from utils.replies import NO, YES, say

# Per game: its full name, its redeem page, the link for one code, the button emoji.
GAMES = {
    "genshin": (
        "Genshin Impact",
        "https://genshin.mihoyo.com/en/gift",
        "https://genshin.hoyoverse.com/en/gift?code={}",
        "<:PRIMOGEM:1364031230357540894>",
    ),
    "hsr": (
        "Honkai: Star Rail",
        "https://hsr.hoyoverse.com/gift?lang=en-us",
        "https://hsr.hoyoverse.com/gift?code={}&lang=en-us",
        "<:Jade:1222617029815832657>",
    ),
    "zzz": (
        "Zenless Zone Zero",
        "https://zenless.hoyoverse.com/redemption",
        "https://zenless.hoyoverse.com/redemption?code={}",
        "<:Polychrome:1316607903939035236>",
    ),
}
DEFAULT_IMAGE = "https://media.discordapp.net/attachments/957252297501577276/965133143365550090/unknown.png"
MISMATCH = f"{NO} The number of codes ({{}}) and rewards ({{}}) don't match. Give one reward for each code, or leave `reward` empty."


def parts(text):
    """Splits a comma-separated option into its entries."""
    return [part.strip() for part in text.split(",")]


def announcement(game, codes, rewards):
    """Builds the embed listing every code and the view with a button for each."""
    name, page, link, emoji = GAMES[game]
    lines = ""
    view = discord.ui.View()
    for index, code in enumerate(codes):
        reward = rewards[index] if rewards else ""
        label = f"**{reward}:** " if reward else ""
        lines += f"{YES} {label}`{code}` | **[Direct Link]({link.format(code)})**\n"
        view.add_item(
            discord.ui.Button(
                label=reward or code,
                style=discord.ButtonStyle.link,
                emoji=emoji,
                url=link.format(code),
            )
        )
    embed = discord.Embed(
        title=f"Latest {name} Redemption Codes",
        description=f"""<:link:943068848058413106> ***[Redeem with the buttons below.]({page})***
<:MelonBread_KeqingNote:1342924552392671254> **Note:** Codes expire quickly, so redeem them soon.

<:code1:1108803434141982751><:code2:1108803491171934218><:code3:1108803565331431454>
{lines}""",
        color=discord.Color.blurple(),
    )
    return embed, view


class SendCodes(commands.Cog):
    """The command that announces a game's redemption codes."""

    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(
        name="sendcodes",
        description="Post redemption codes with redeem links and buttons",
    )
    @app_commands.choices(
        game=[
            app_commands.Choice(name="Genshin Impact", value="genshin"),
            app_commands.Choice(name="Honkai: Star Rail", value="hsr"),
            app_commands.Choice(name="Zenless Zone Zero", value="zzz"),
        ]
    )
    @app_commands.describe(
        game="The game the codes are for",
        codes="The redemption codes, separated by commas",
        role="A role to ping with the message",
        reward="What each code gives, separated by commas, in the same order as the codes",
        separate_msg="Also send each code as its own message for easy copying",
        image="An image of the rewards to show in the embed",
    )
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_messages=True)
    @app_commands.checks.has_permissions(manage_messages=True)
    async def sendcode(
        self,
        interaction: discord.Interaction,
        game: app_commands.Choice[str],
        codes: str,
        role: discord.Role = None,
        reward: str = None,
        separate_msg: bool = False,
        image: discord.Attachment = None,
    ) -> None:
        """Posts the codes with a redeem button each, then plain copies if asked."""
        codes = parts(codes)
        rewards = parts(reward) if reward is not None else None
        if rewards and len(codes) != len(rewards):
            return await say(interaction, MISMATCH.format(len(codes), len(rewards)))

        embed, view = announcement(game.value, codes, rewards)
        if image is None:
            embed.set_image(url=DEFAULT_IMAGE)
        else:
            embed.set_image(url=await posting.hosted(interaction, image, "sendcodes"))
        posting.sign(embed, interaction.guild)

        headline = "**• Redeemable Codes**"
        if not await posting.post(interaction, headline, role, embed, view):
            return
        if separate_msg:
            await interaction.channel.send(
                "-# <:BunnyNerd:1224838490743767121> Copy the codes below ⬇️"
            )
            for code in codes:
                await interaction.channel.send(code)
        await say(interaction, posting.SENT)


async def setup(bot):
    await bot.add_cog(SendCodes(bot))
