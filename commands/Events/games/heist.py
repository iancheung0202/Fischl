import asyncio
import random

import discord

from commands.Events.games.common import (
    WON,
    coins,
    count,
    earn,
    fitted,
    notice,
    show,
    timed_out,
)
from commands.Events.helperFunctions import get_channel_mora_multiplier
from shared.Utility.replies import switch_off
from utils.replies import soon

SECONDS = 20
TITLE = "Bank Heist"
BOARD = "Top Thieves"


def presses(clicks: int) -> str:
    return f"`{clicks}` press{'es' if clicks != 1 else ''}"


class BankHeistView(discord.ui.View):
    """One button; every press adds a random amount to what the member who pressed will be paid."""

    def __init__(self, multiplier: float, embed: discord.Embed):
        super().__init__(timeout=None)
        self.multiplier = multiplier
        self.embed = embed
        self.clicks = {}
        self.stolen = {}

    def ranked(self) -> list:
        """Gives the members by what they have stolen, most first."""
        return sorted(self.stolen, key=self.stolen.get, reverse=True)

    @discord.ui.button(style=discord.ButtonStyle.grey, label="Steal Mora", emoji="💰")
    async def steal(self, interaction: discord.Interaction, button):
        uid = interaction.user.id
        self.clicks[uid] = self.clicks.get(uid, 0) + 1
        self.stolen[uid] = self.stolen.get(uid, 0) + int(
            random.randint(500, 600) * self.multiplier
        )
        self.embed.set_field_at(
            0,
            name=BOARD,
            value="\n".join(
                f"{place}. <@{member}> {coins(self.stolen[member])}"
                f" ({presses(self.clicks[member])})"
                for place, member in enumerate(self.ranked()[:10], 1)
            ),
            inline=False,
        )
        await interaction.response.edit_message(embed=self.embed)


async def end_heist(view, message, client) -> None:
    """Closes the heist after 20 seconds, pays everyone what they stole and counts the top member as winner."""
    await asyncio.sleep(SECONDS)
    view.stop()
    switch_off(view)
    ranked = view.ranked()
    if not ranked:
        return await show(
            message, embed=timed_out(TITLE, "Nobody joined the heist."), view=view
        )
    lines = []
    for place, uid in enumerate(ranked, 1):
        text, earned = await earn(client, message.channel, uid, view.stolen[uid])
        lines.append(f"{place}. <@{uid}> {coins(text)} ({presses(view.clicks[uid])})")
        await count(client, message.channel, uid, earned, won=uid == ranked[0])
    await show(
        message,
        embed=notice(
            TITLE,
            "⏳ Time's up. Everyone keeps what they stole.\n\n" + fitted(lines),
            WON,
        ),
        view=view,
    )


async def bankHeist(channel, client):
    multiplier = await get_channel_mora_multiplier(client.pool, channel.id)
    low, high = int(500 * multiplier), int(600 * multiplier)
    embed = notice(
        TITLE,
        "Press **Steal Mora** as many times as you can.\nEach press steals"
        f" {coins(low)} to {coins(high)}. The heist ends {soon(SECONDS)}.",
        discord.Color.gold(),
    )
    embed.add_field(name=BOARD, value="Nobody yet.", inline=False)
    view = BankHeistView(multiplier, embed)
    message = await channel.send(embed=embed, view=view)
    asyncio.create_task(end_heist(view, message, client))


async def setup(bot) -> None:
    pass
