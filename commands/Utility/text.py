import asyncio
import io
import re

import discord
from discord import app_commands
from discord.ext import commands

from commands.Utility.color import BAD_HEX
from utils.replies import NO, say

FONT = "./assets/ja-jp.ttf"
SIZE = (3500, 250)
BACKGROUND = (0, 0, 1)
TOO_LONG = f"{NO} Your text can be at most 30 characters. Split it up and run the command once for each part."


def draw(colour, phrase):
    """Draws the phrase on a see-through strip and gives it as a file to send."""
    from PIL import Image, ImageChops, ImageDraw, ImageFont

    strip = Image.new("RGB", SIZE, BACKGROUND)
    font = ImageFont.truetype(FONT, 200)
    ImageDraw.Draw(strip).text((20, 0), phrase, font=font, fill=colour)

    inked = Image.new("L", SIZE, 0)
    for band, empty in zip(strip.split(), BACKGROUND):
        changed = band.point(lambda value, empty=empty: 255 * (value != empty))
        inked = ImageChops.lighter(inked, changed)
    picture = Image.new("RGBA", SIZE, (255, 255, 255, 0))
    picture.paste(strip, mask=inked)

    file = io.BytesIO()
    picture.save(file, "PNG")
    file.seek(0)
    return discord.File(file, filename="text.png")


class Text(commands.Cog):
    """The command that writes a phrase in the Genshin font."""

    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="text", description="Write a phrase in the Genshin font")
    @app_commands.describe(
        color="Hex code of the text color, such as #ffffff",
        phrase="The words to write, up to 30 characters",
    )
    async def text(
        self, interaction: discord.Interaction, color: str, phrase: str
    ) -> None:
        """Sends the phrase as a picture in the chosen colour."""
        await interaction.response.defer(ephemeral=True)
        if len(phrase) > 30:
            return await say(interaction, TOO_LONG)
        if color[0] != "#":
            color = "#" + color
        if not re.search(r"^#(?:[0-9a-fA-F]{3}){1,2}$", color):
            return await say(interaction, BAD_HEX)

        from PIL import ImageColor

        colour = ImageColor.getcolor(color, "RGB")
        file = await asyncio.to_thread(draw, colour, phrase)
        await interaction.followup.send(file=file)


async def setup(bot):
    await bot.add_cog(Text(bot))
