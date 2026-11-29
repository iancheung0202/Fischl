import random
import time

import discord

from commands.Events.games.common import (
    LOST,
    WON,
    coins,
    count,
    earn,
    notice,
    prize,
    show,
    timed_out,
    user_and_title,
)
from shared.Utility.replies import switch_off

MELON = "Snatch The Watermelon"
ICE_CREAM = "Pick Up Ice Cream"
SICK = ["having tooth decay", "having a brain freeze", "catching a cold", "melt"]


class PickUpView(discord.ui.View):
    """One button the first member to press it wins; `expired` is shown when nobody does."""

    def __init__(self, emoji: str, reward: int, expired: discord.Embed, picked):
        super().__init__(timeout=300)
        self.reward = reward
        self.expired = expired
        self.picked = picked
        self.start_time = time.time()
        self.message = None
        self.pick.emoji = emoji

    @discord.ui.button(style=discord.ButtonStyle.grey)
    async def pick(self, interaction: discord.Interaction, button):
        if self.is_finished():
            return await interaction.response.defer()
        self.stop()
        button.disabled = True
        embed, earned, won = await self.picked(self, interaction)
        await interaction.response.edit_message(content="", embed=embed, view=self)
        await count(
            interaction.client,
            interaction.channel,
            interaction.user.id,
            earned,
            self.start_time,
            won,
        )

    async def on_timeout(self):
        switch_off(self)
        await show(self.message, embed=self.expired, view=self)


async def melon_picked(view, interaction) -> tuple:
    """Pays whoever took the watermelon; gives the embed saying so, the Mora counted and True for a win."""
    client, channel, uid = interaction.client, interaction.channel, interaction.user.id
    text, earned = await earn(client, channel, uid, view.reward)
    name = await user_and_title(uid, interaction.guild.id, client.pool)
    embed = notice(
        MELON, f"{name} picked up the watermelon and won {coins(text)}.", WON
    )
    return (embed, earned, True)


async def ice_cream_picked(view, interaction) -> tuple:
    """Pays or charges whoever ate the ice cream, on a coin toss; gives the same three as the watermelon."""
    client, channel, user = interaction.client, interaction.channel, interaction.user
    amount = random.randint(min(3000, view.reward), view.reward)
    if random.choice(["pos", "neg"]) == "pos":
        text, earned = await earn(client, channel, user.id, amount)
        name = await user_and_title(user.id, interaction.guild.id, client.pool)
        embed = notice(
            ICE_CREAM, f"{name} enjoyed the ice cream and won {coins(text)}.", WON
        )
        return (embed, earned, True)
    reason = random.choice(SICK)
    text, earned = await earn(client, channel, user.id, -amount)
    name = await user_and_title(user.id, interaction.guild.id, client.pool)
    if reason == "melt":
        description = (
            f"The ice cream melted before {name} could eat it, and they lost"
            f" {coins(text)}."
        )
    else:
        description = f"{name} ate the ice cream and lost {coins(text)} for {reason}."
    return (notice(ICE_CREAM, description, LOST), earned, False)


async def pickUpTheWatermelon(channel, client):
    reward = await prize(client, channel, 3000, 5000)
    expired = timed_out(MELON, "Nobody picked up the watermelon.")
    view = PickUpView("🍉", reward, expired, melon_picked)
    view.message = await channel.send(
        embed=notice(
            MELON,
            f"First to press 🍉 wins {coins(reward)}.",
            discord.Color.fuchsia(),
        ),
        view=view,
    )


async def pickUpIceCream(channel, client):
    most = await prize(client, channel, 5000, 8000)
    expired = timed_out(ICE_CREAM, "The ice cream melted before anyone ate it.")
    view = PickUpView("🍦", most, expired, ice_cream_picked)
    view.message = await channel.send(
        embed=notice(
            ICE_CREAM,
            f"First to press 🍦 wins or loses up to {coins(most)}. It's a 50/50"
            " chance.",
            discord.Color.fuchsia(),
        ),
        view=view,
    )


async def setup(bot) -> None:
    pass
