import re

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

from utils.replies import NO, failed, log, say

BAD_HEX = f"{NO} That isn't a hex code. Use 3 or 6 characters from 0-9 and A-F, such as `#ff0000` or `f00`."
NOT_FOUND = f"{NO} I couldn't find that color. Check the hex code and try again."
LOOKUP_DOWN = f"{NO} The color lookup isn't answering right now. Please try again in a few minutes."


def complementary(hex_clean):
    """Gives the hex code of the opposite colour."""
    return f"#{0xFFFFFF - int(hex_clean, 16):06x}"


def details(hex_clean, data):
    """Builds the embed describing a colour from the colour site's answer."""
    if data.get("hex", {}).get("clean") == "000000" and hex_clean != "000000":
        raise ValueError("Invalid color")
    opposite = complementary(hex_clean)
    contrast = data["contrast"]["value"].upper()
    contrast = {"#FFFFFF": "white", "#000000": "black"}.get(contrast, contrast)
    name = data["name"]["value"]
    match = data["name"]["exact_match_name"] and "Exact match" or "Closest named color"
    embed = discord.Embed(
        title=f"Information About {name}",
        description=f"-# *{match}: {name}*",
        color=discord.Color(int(hex_clean, 16)),
    )
    fields = {
        "HEX": f"[{data['hex']['value']}](https://colorhexa.com/{hex_clean})",
        "RGB": data["rgb"]["value"],
        "HSL": data["hsl"]["value"],
        "CMYK": data["cmyk"]["value"],
        "HSV": data["hsv"]["value"],
        "XYZ": data["XYZ"]["value"],
        "Complementary": f"[{opposite}](https://colorhexa.com/{opposite.lstrip('#')})",
        "Contrast": f"Best with **{contrast}** text",
    }
    for label, value in fields.items():
        embed.add_field(name=label, value=value, inline=True)
    embed.set_thumbnail(
        url=f"https://dummyimage.com/200x200/{hex_clean}/{hex_clean}.png"
    )
    return embed


class Color(commands.Cog):
    """The command that describes a colour."""

    def __init__(self, bot):
        self.bot = bot
        self.session = aiohttp.ClientSession()

    async def cog_unload(self):
        await self.session.close()

    async def describe(self, interaction, hex_clean):
        """Looks the colour up and sends what the colour site says about it."""
        async with self.session.get(
            "https://www.thecolorapi.com/id",
            params={"hex": hex_clean, "format": "json"},
        ) as response:
            if response.status != 200:
                log.error("/color lookup answered with status %s", response.status)
                return await say(interaction, LOOKUP_DOWN)
            embed = details(hex_clean, await response.json())
            await interaction.response.send_message(embed=embed)

    @app_commands.command(
        name="color", description="Show a hex color with its name and codes"
    )
    @app_commands.describe(
        hex="Hex code of the color, 3 or 6 characters, with or without #"
    )
    @app_commands.checks.cooldown(3, 30)
    async def color(self, interaction: discord.Interaction, hex: str) -> None:
        """Shows a colour's name, its codes in every format and a swatch."""
        hex_clean = hex.lstrip("#").lower()
        if not re.fullmatch(r"^([a-f0-9]{3}){1,2}$", hex_clean):
            return await say(interaction, BAD_HEX)
        if len(hex_clean) == 3:
            hex_clean = "".join(letter * 2 for letter in hex_clean)

        try:
            await self.describe(interaction, hex_clean)
        except (KeyError, ValueError):
            await say(interaction, NOT_FOUND)
        except Exception as error:
            await failed(interaction, error)

    @color.error
    async def color_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ):
        """Tells a member who is on cooldown how long to wait."""
        if isinstance(error, app_commands.CommandOnCooldown):
            return await failed(interaction, error)
        raise error


async def setup(bot):
    await bot.add_cog(Color(bot))
