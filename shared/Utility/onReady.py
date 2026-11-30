import datetime
import time

import discord
from discord.ext import commands

ONLINE_LOG_CHANNEL = 1036314355169513482
ONLINE = "<a:online:1417419326582947860> Bot Online"
GREEN = 0x7BE81B


def online_embed(servers: int) -> discord.Embed:
    """Gives the log entry for the bot coming online."""
    now = int(time.time())
    return discord.Embed(
        title=ONLINE,
        description=f"**Date:** <t:{now}:D>\n**Time:** <t:{now}:t>\n\n**Servers in:** {servers}\n**Discord Version:** {discord.__version__}",
        colour=GREEN,
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )


class OnReady(commands.Cog):
    def __init__(self, bot):
        self.client = bot

    @commands.Cog.listener()
    async def on_ready(self):
        """Posts that the bot is online in the log channel, if the bot can see it."""
        channel = self.client.get_channel(ONLINE_LOG_CHANNEL)
        if channel:
            await channel.send(embed=online_embed(len(self.client.guilds)))


async def setup(bot):
    await bot.add_cog(OnReady(bot))
