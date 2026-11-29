import random

import discord

from commands.Events.config import NO_EMOTE, REPLY_EMOTE, TTOL_EMOJIS, YES_EMOTE
from commands.Events.games.common import (
    ONE_GUESS,
    WON,
    coins,
    count,
    fact,
    notice,
    prize,
    show,
    timed_out,
    too_few,
    user_and_title,
)
from commands.Events.games.guess import GuessView
from shared.Utility.replies import switch_off
from utils.replies import failed

TITLE = "Two Truths, One Lie"


class TwoTruthAndALieModal(discord.ui.Modal, title=TITLE):
    truth1 = discord.ui.TextInput(
        label="Truth 1",
        style=discord.TextStyle.short,
        placeholder="Something true about you",
        max_length=256,
    )
    truth2 = discord.ui.TextInput(
        label="Truth 2",
        style=discord.TextStyle.short,
        placeholder="Something else true about you",
        max_length=256,
    )
    lie = discord.ui.TextInput(
        label="Lie",
        style=discord.TextStyle.short,
        placeholder="Something false about you",
        max_length=256,
    )

    def __init__(self, seat):
        super().__init__()
        self.seat = seat

    async def on_submit(self, interaction: discord.Interaction):
        seat = self.seat
        if seat.submitted:
            return await interaction.response.send_message(
                f"{NO_EMOTE} You've already sent your statements.", ephemeral=True
            )
        seat.submitted = True
        seat.stop()
        statements = [str(self.truth1), str(self.truth2), str(self.lie)]
        random.shuffle(statements)
        lie = statements.index(str(self.lie))
        name = await user_and_title(seat.uid, seat.channel.guild.id, seat.client.pool)
        listed = "\n".join(
            f'{emoji} "{statement}"'
            for emoji, statement in zip(TTOL_EMOJIS, statements)
        )
        embed = notice(
            TITLE,
            f"Which of these statements by {name} is the lie? First to spot it"
            f" wins {coins(seat.reward)}. {ONE_GUESS}\n\n{listed}",
            discord.Color.blurple(),
        )

        def won(button, winner: str, text: str) -> discord.Embed:
            embed.color = WON
            embed.description += (
                f"\n\n{winner} picked {button.emoji} and won {coins(text)}."
            )
            return embed.set_footer(text="Now you know each other a little better.")

        lost = timed_out(
            TITLE, "Nobody spotted the lie.", fact("Lie", TTOL_EMOJIS[lie])
        )
        lost.description = f"{listed}\n\n{lost.description}"
        switch_off(seat)
        await show(seat.message, embed=notice(TITLE, seat.intro, None), view=seat)
        await interaction.response.send_message(
            f"{YES_EMOTE} Your statements are in.", ephemeral=True
        )
        await count(seat.client, seat.channel, seat.uid, won=False)
        view = GuessView(
            seat.client,
            seat.channel,
            seat.reward,
            won,
            lost,
            [
                (place == lie, {"emoji": emoji})
                for place, emoji in enumerate(TTOL_EMOJIS[:3])
            ],
            barred=seat.uid,
            barred_text=f"{NO_EMOTE} You can't guess on your own statements.",
        )
        view.message = await seat.channel.send(embed=embed, view=view)

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        """Tells the member the form failed and keeps the details in the log."""
        await failed(interaction, error)


class HotSeatView(discord.ui.View):
    """The button with which the chosen member opens the form for their three statements."""

    def __init__(self, client, channel, uid: int, reward: int, intro: str):
        super().__init__()
        self.client = client
        self.channel = channel
        self.uid = uid
        self.reward = reward
        self.intro = intro
        self.message = None
        self.opened = False
        self.submitted = False

    @discord.ui.button(
        label="Enter Statements", emoji="🤫", style=discord.ButtonStyle.grey
    )
    async def enter(self, interaction: discord.Interaction, button):
        if interaction.user.id != self.uid:
            return await interaction.response.send_message(
                f"{NO_EMOTE} Only the member in the hot seat can use this button.",
                ephemeral=True,
            )
        if not self.opened:
            self.opened = True
            name = await user_and_title(
                self.uid, self.channel.guild.id, self.client.pool
            )
            await show(
                self.message,
                embed=notice(
                    TITLE,
                    f"{self.intro}\n{REPLY_EMOTE} *{name} is writing their"
                    " statements.*",
                    discord.Color.blurple(),
                ),
            )
        await interaction.response.send_modal(TwoTruthAndALieModal(self))

    async def on_timeout(self):
        """Leaves the button in place, turned off, and says the hot seat was left empty."""
        if self.submitted:
            return
        switch_off(self)
        await show(
            self.message,
            embed=timed_out(TITLE, f"<@{self.uid}> didn't send their statements."),
            view=self,
        )


async def twoTruthsAndALie(channel, client):
    reward = await prize(client, channel, 4000, 6000)
    user = None
    async for message in channel.history(limit=10):
        if not message.author.bot:
            user = message.author
            break
    if user is None:
        return await too_few(channel)
    name = await user_and_title(user.id, channel.guild.id, client.pool)
    intro = (
        f"{name} writes **two truths and one lie** about themselves. First to"
        f" spot the lie wins {coins(reward)}."
    )
    view = HotSeatView(client, channel, user.id, reward, intro)
    view.message = await channel.send(
        content=f"{user.mention}, you're in the hot seat!",
        embed=notice(TITLE, intro, discord.Color.blurple()),
        view=view,
    )


async def setup(bot) -> None:
    pass
