import time

import discord

from commands.Events.config import NO_EMOTE, YES_EMOTE
from commands.Events.games.common import (
    LOST,
    NOT_PLAYING,
    OVER,
    WON,
    coins,
    count,
    earn,
    fact,
    notice,
    prize,
    show,
    timed_out,
    too_few,
    user_and_title,
)
from shared.Utility.replies import switch_off

SPLIT_OR_STEAL = "Split or Steal"
RPS = "Rock Paper Scissors Duel"
BEATS = {"Rock": "Scissors", "Scissors": "Paper", "Paper": "Rock"}
RPS_EMOJIS = {"Rock": "🪨", "Paper": "📄", "Scissors": "✂️"}


async def last_two(channel, messages: int) -> list:
    """Gives the two members who wrote most recently in a channel, or fewer when there are not two."""
    players = {}
    async for message in channel.history(limit=messages):
        if not message.author.bot:
            players.setdefault(message.author.id, message.author)
        if len(players) == 2:
            break
    return list(players.values())


class DuelView(discord.ui.View):
    """Two members each make one hidden choice; the game settles when both have chosen."""

    title = ""
    changed = f"{NO_EMOTE} You've already chosen. You can't change your choice."

    def __init__(self, client, channel, players, reward):
        super().__init__(timeout=300)
        self.client = client
        self.channel = channel
        self.players = players
        self.reward = reward
        self.choices = {}
        self.message = None
        self.start_time = time.time()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        uid = interaction.user.id
        if uid not in (player.id for player in self.players):
            refusal = NOT_PLAYING
        elif uid in self.choices:
            refusal = self.changed
        else:
            return True
        await interaction.response.send_message(refusal, ephemeral=True)
        return False

    async def name(self, player) -> str:
        return await user_and_title(player.id, self.channel.guild.id, self.client.pool)

    async def choose(self, interaction: discord.Interaction, choice: str) -> bool:
        """Records a choice; True when it was the second one, after turning the buttons off."""
        self.choices[interaction.user.id] = choice
        if len(self.choices) < 2:
            other = next(
                player for player in self.players if player.id != interaction.user.id
            )
            await interaction.response.send_message(
                f"{YES_EMOTE} You chose **{choice}**. Waiting for"
                f" {other.mention} to choose.",
                ephemeral=True,
            )
            return False
        self.stop()
        switch_off(self)
        await interaction.response.defer()
        await show(self.message, view=self)
        return True

    async def paid(self, player, amount: int) -> tuple:
        return await earn(self.client, self.channel, player.id, amount)

    async def won(self, player, earned: int) -> None:
        await count(
            self.client, self.channel, player.id, earned, self.start_time, duel=True
        )

    async def lost(self, player) -> None:
        await count(self.client, self.channel, player.id, won=False)

    async def pick(self, interaction: discord.Interaction, choice: str) -> None:
        """Takes a member's choice and settles the game once both are in."""
        if await self.choose(interaction, choice):
            await self.settle()

    async def on_timeout(self):
        """Leaves the buttons in place, turned off, and says who did not choose."""
        switch_off(self)
        missing = " and ".join(
            player.mention for player in self.players if player.id not in self.choices
        )
        await show(
            self.message,
            embed=timed_out(
                self.title, f"{missing} didn't choose, so nobody wins Mora."
            ),
            view=self,
        )


class SplitOrStealView(DuelView):
    title = SPLIT_OR_STEAL

    @discord.ui.button(label="Split", emoji="🤝", style=discord.ButtonStyle.green)
    async def split(self, interaction: discord.Interaction, button):
        await self.pick(interaction, "Split")

    @discord.ui.button(label="Steal", emoji="🤑", style=discord.ButtonStyle.red)
    async def steal(self, interaction: discord.Interaction, button):
        await self.pick(interaction, "Steal")

    async def both_split(self) -> None:
        a, b = self.players
        half = int(self.reward / 2)
        text_a, earned_a = await self.paid(a, half)
        text_b, earned_b = await self.paid(b, half)
        name_a, name_b = await self.name(a), await self.name(b)
        if earned_a == earned_b:
            each = f"You each won {coins(text_a)}!"
        else:
            each = f"{name_a} won {coins(text_a)} and {name_b} won {coins(text_b)}!"
        await self.message.reply(
            embed=notice(
                SPLIT_OR_STEAL,
                f"🤝 {name_a} and {name_b} both chose **Split**. {each}",
                WON,
            )
        )
        await self.won(a, earned_a)
        await self.won(b, earned_b)

    async def both_steal(self) -> None:
        a, b = self.players
        await self.message.reply(
            embed=notice(
                SPLIT_OR_STEAL,
                f"🤑 {await self.name(a)} and {await self.name(b)} both chose"
                " **Steal**, so nobody wins Mora.",
                LOST,
            )
        )
        await self.lost(a)
        await self.lost(b)

    async def one_stole(self, stealer, other) -> None:
        text, earned = await self.paid(stealer, self.reward)
        await self.message.reply(
            embed=notice(
                SPLIT_OR_STEAL,
                f"🤑 {await self.name(stealer)} chose **Steal** and"
                f" {other.mention} chose **Split**. {stealer.mention} takes it all"
                f" and won {coins(text)}!",
                WON,
            )
        )
        await self.won(stealer, earned)
        await self.lost(other)

    async def settle(self) -> None:
        a, b = self.players
        stole_a, stole_b = (self.choices[player.id] == "Steal" for player in (a, b))
        if stole_a and stole_b:
            await self.both_steal()
        elif stole_a:
            await self.one_stole(a, b)
        elif stole_b:
            await self.one_stole(b, a)
        else:
            await self.both_split()


async def splitOrSteal(channel, client):
    reward = await prize(client, channel, 10000, 14000)
    players = await last_two(channel, 10)
    if len(players) < 2:
        return await too_few(channel)
    view = SplitOrStealView(client, channel, players, reward)
    view.message = await channel.send(
        content=f"{players[0].mention} vs {players[1].mention}",
        embed=notice(
            SPLIT_OR_STEAL,
            f"You two found {coins(reward)}. Each of you secretly picks **Split**"
            " or **Steal**.\n"
            f"{fact('Both Split', 'you get half each')}\n"
            f"{fact('One Steals', 'the one who steals takes it all')}\n"
            f"{fact('Both Steal', 'nobody gets anything')}",
            0x7F00FF,
        ),
        view=view,
    )


class RPSView(DuelView):
    title = RPS

    @discord.ui.button(label="Rock", emoji="🪨", style=discord.ButtonStyle.grey)
    async def rock(self, interaction: discord.Interaction, button):
        await self.pick(interaction, "Rock")

    @discord.ui.button(label="Paper", emoji="📄", style=discord.ButtonStyle.grey)
    async def paper(self, interaction: discord.Interaction, button):
        await self.pick(interaction, "Paper")

    @discord.ui.button(label="Scissors", emoji="✂️", style=discord.ButtonStyle.grey)
    async def scissors(self, interaction: discord.Interaction, button):
        await self.pick(interaction, "Scissors")

    async def tie(self, choice: str) -> None:
        share = int(self.reward / 7)
        parts = []
        for player in self.players:
            text, earned = await self.paid(player, share)
            await count(self.client, self.channel, player.id, earned, won=False)
            parts.append(f"{player.mention} won {coins(text)}")
        await self.message.reply(
            embed=notice(
                RPS,
                f"You both chose {RPS_EMOJIS[choice]} **{choice}**, so it's a tie."
                f" {' and '.join(parts)}.",
                OVER,
            )
        )

    async def settle(self) -> None:
        a, b = self.players
        choice_a, choice_b = self.choices[a.id], self.choices[b.id]
        if choice_a == choice_b:
            return await self.tie(choice_a)
        winner, loser = (a, b) if BEATS[choice_a] == choice_b else (b, a)
        text, earned = await self.paid(winner, self.reward)
        await self.message.reply(
            embed=notice(
                RPS,
                f"{await self.name(winner)} won {coins(text)}!\n"
                f"> {a.mention} chose {RPS_EMOJIS[choice_a]} **{choice_a}**\n"
                f"> {b.mention} chose {RPS_EMOJIS[choice_b]} **{choice_b}**",
                WON,
            )
        )
        await self.won(winner, earned)
        await self.lost(loser)


async def rockPaperScissors(channel, client):
    reward = await prize(client, channel, 5000, 7000)
    players = await last_two(channel, 50)
    if len(players) < 2:
        return await too_few(channel)
    view = RPSView(client, channel, players, reward)
    view.message = await channel.send(
        content=f"{players[0].mention} vs {players[1].mention}",
        embed=notice(
            RPS,
            "Each of you secretly picks **Rock**, **Paper** or **Scissors**. The"
            f" winner gets {coins(reward)}.",
            0xFF5349,
        ),
        view=view,
    )


async def setup(bot) -> None:
    pass
