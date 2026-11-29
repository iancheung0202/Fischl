import asyncio
import random
import time

import discord

from commands.Events.config import NO_EMOTE, YES_EMOTE
from commands.Events.games.common import (
    LOST,
    WON,
    coins,
    count,
    earn,
    fact,
    notice,
    show,
    timed_out,
    took_part,
)
from commands.Events.helperFunctions import get_channel_mora_multiplier, get_guild_mora
from shared.Utility.replies import switch_off
from utils.replies import failed

SECONDS = 90
TITLE = "Grand Auction House"
LOWEST, HIGHEST = 1000, 15000
ONCE = f"{NO_EMOTE} You can only bid once per auction."


class BidModal(discord.ui.Modal):
    def __init__(self, auction):
        super().__init__(title="Place Your Bid")
        self.auction = auction
        self.bid_amount = discord.ui.TextInput(
            label=f"Your Bid ({LOWEST:,} to {HIGHEST:,})",
            min_length=4,
            max_length=5,
        )
        self.add_item(self.bid_amount)

    async def refusal(self, interaction: discord.Interaction, bid):
        """Gives the sentence saying why a bid is not taken, or None when it is."""
        if self.auction.closed:
            return f"{NO_EMOTE} This auction has closed."
        if interaction.user.id in self.auction.bids:
            return ONCE
        if bid is None or not LOWEST <= bid <= HIGHEST:
            return (
                f"{NO_EMOTE} Enter a whole number from {LOWEST:,} to {HIGHEST:,}."
                " Press **Place Bid** to try again."
            )
        owned = await get_guild_mora(
            interaction.client.pool, interaction.user.id, interaction.guild.id
        )
        if bid > owned:
            return (
                f"{NO_EMOTE} You only have {coins(owned)}, so you can't bid that"
                " much. Press **Place Bid** to bid less."
            )

    async def on_submit(self, interaction: discord.Interaction):
        try:
            bid = int(self.bid_amount.value)
        except ValueError:
            bid = None
        refusal = await self.refusal(interaction, bid)
        if refusal:
            return await interaction.response.send_message(refusal, ephemeral=True)
        self.auction.bids[interaction.user.id] = bid
        await interaction.response.send_message(
            f"{YES_EMOTE} You bid {coins(bid)}. It is only taken if you win the box.",
            ephemeral=True,
        )
        await self.auction.redraw()

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        """Tells the member the form failed and keeps the details in the log."""
        await failed(interaction, error)


class AuctionView(discord.ui.View):
    def __init__(self, embed: discord.Embed):
        super().__init__(timeout=None)
        self.embed = embed
        self.message = None
        self.bids = {}
        self.closed = False

    async def redraw(self) -> None:
        """Shows how many bids are in on the auction itself."""
        self.embed.set_field_at(0, name="Bids", value=f"`{len(self.bids)}`")
        await show(self.message, embed=self.embed)

    @discord.ui.button(label="Place Bid", emoji="💰", style=discord.ButtonStyle.blurple)
    async def bid_button(self, interaction: discord.Interaction, button):
        if interaction.user.id in self.bids:
            return await interaction.response.send_message(ONCE, ephemeral=True)
        await interaction.response.send_modal(BidModal(self))


async def grandAuctionHouse(channel, client):
    multiplier = await get_channel_mora_multiplier(client.pool, channel.id)
    start = time.time()
    worth = (
        f"A mystery box worth between {coins(int(5000 * multiplier))} and"
        f" {coins(int(15000 * multiplier))} is up for auction.\n**The highest bid"
        " that is not over the box's value wins the box, and keeps its value"
        " minus the bid.**"
    )
    embed = notice(
        TITLE, f"{worth}\nThe auction ends <t:{int(start) + SECONDS}:R>.", 0x3498DB
    )
    embed.add_field(name="Bids", value="`0`")
    view = AuctionView(embed)
    view.message = message = await channel.send(embed=embed, view=view)
    await asyncio.sleep(SECONDS)

    view.closed = True
    view.stop()
    switch_off(view)
    embed.description = f"{worth}\n🔒 The auction has closed."
    await show(message, embed=embed, view=view)

    value = int(random.randint(5000, 15000) * multiplier)
    if not view.bids:
        return await message.reply(
            embed=timed_out(TITLE, "Nobody bid, so the box stays shut.")
        )
    under = {uid: bid for uid, bid in view.bids.items() if bid <= value}
    if not under:
        await message.reply(
            embed=notice(
                TITLE,
                "Every bid was over the box's value, so nobody wins it.\n"
                f"{fact('Box Value', coins(value))}",
                LOST,
            )
        )
        return await took_part(client, channel, view.bids)

    winner = max(under, key=under.get)
    text, earned = await earn(client, channel, winner, value - under[winner])
    await message.reply(
        embed=notice(
            TITLE,
            f"<@{winner}> won the box!\n"
            f"{fact('Box Value', coins(value))}\n"
            f"{fact('Winning Bid', coins(under[winner]))}\n"
            f"{fact('Profit', coins(text))}",
            WON,
        )
    )
    await count(client, channel, winner, earned if earned > 0 else None)
    await took_part(client, channel, view.bids, but={winner})


async def setup(bot) -> None:
    pass
