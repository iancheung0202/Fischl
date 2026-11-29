import discord
from discord import app_commands
from discord.ext import commands

from utils.pagination import BasePaginationView
from utils.replies import NO, say

NONE = f"{NO} This server has no emotes yet."


def written(emoji):
    """Gives an emoji next to the text a member types to use it."""
    return f"{emoji} `<{'a' if emoji.animated else ''}:{emoji.name}:{emoji.id}>`\n"


@app_commands.guild_only()
class Emote(commands.GroupCog, name="emotes", group_description="…"):
    """The command that lists a server's emojis."""

    def __init__(self, bot):
        self.bot = bot
        super().__init__()

    @app_commands.command(name="all", description="Show every emote in this server")
    async def emote_all(self, interaction: discord.Interaction) -> None:
        """Lists the server's emojis, 25 to a page."""
        lines = [written(emoji) for emoji in interaction.guild.emojis]
        if not lines:
            return await say(interaction, NONE)
        title = f"Emotes in {interaction.guild.name}"
        pages = [
            discord.Embed(title=title, description="".join(lines[start : start + 25]))
            for start in range(0, len(lines), 25)
        ]
        view = BasePaginationView(pages)
        view.message = await interaction.response.send_message(
            embed=pages[0], view=view
        )


async def setup(bot):
    await bot.add_cog(Emote(bot))
