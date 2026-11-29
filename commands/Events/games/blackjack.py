import asyncio
import random
import time

import discord

from commands.Events.config import NO_EMOTE
from commands.Events.games.common import (
    LOST,
    OVER,
    WON,
    coins,
    count,
    earn,
    fact,
    notice,
    prize,
    show,
    took_part,
)
from shared.Utility.replies import switch_off

TITLE = "Group Blackjack"
YOUR_TURN = "🃏 Your Turn"

DECK = [
    (rank, suit)
    for rank in ["A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K"]
    for suit in ["♠", "♥", "♦", "♣"]
]
SUIT_EMOJIS = {"♠": "♠️", "♥": "♥️", "♦": "♦️", "♣": "♣️"}
JOIN_SECONDS = 120


def hand_value(cards) -> int:
    """Gives the blackjack value of a hand, counting an ace as 1 when 11 would go over 21."""
    value = aces = 0
    for rank, _ in cards:
        if rank in ("J", "Q", "K"):
            value += 10
        elif rank == "A":
            aces += 1
            value += 11
        else:
            value += int(rank)
    while value > 21 and aces:
        value -= 10
        aces -= 1
    return value


def shown(cards, hide_first: bool = False) -> str:
    """Gives a hand as text, with the first card face down when asked."""
    return " ".join(
        "`??`" if hide_first and place == 0 else f"`{rank}{SUIT_EMOJIS[suit]}`"
        for place, (rank, suit) in enumerate(cards)
    )


def lobby_embed(reward: int, deadline: float, players: int) -> discord.Embed:
    return notice(
        TITLE,
        "A blackjack table just opened. Press **Play Blackjack** to start a game"
        " of your own against the dealer.\n"
        f"{fact('Win', coins(reward))}\n"
        f"{fact('Natural Blackjack', coins(int(reward * 1.5)))}\n"
        f"{fact('Players', f'`{players}`')}\n"
        f"The table closes <t:{int(deadline)}:R>. One game per member.",
        0x1A6635,
    )


class EventBlackjackGameView(discord.ui.View):
    """One member's hand against the dealer, shown only to that member."""

    def __init__(
        self,
        client,
        channel,
        user_id,
        reward,
        dealer_cards,
        player_cards,
        active_players,
    ):
        super().__init__(timeout=60)
        self.client = client
        self.channel = channel
        self.user_id = user_id
        self.reward = reward
        self.dealer_cards = dealer_cards
        self.player_cards = player_cards
        self.active_players = active_players
        self.game_over = False
        self.message = None
        self.start_time = time.time()

    def draw(self):
        """Gives a card that is in neither hand."""
        used = self.dealer_cards + self.player_cards
        return random.choice([card for card in DECK if card not in used])

    def hands(self, embed: discord.Embed) -> discord.Embed:
        """Adds both hands to an embed; the dealer's first card stays hidden until the game is over."""
        if self.game_over:
            dealer = (
                f"{shown(self.dealer_cards)} (Value: {hand_value(self.dealer_cards)})"
            )
        else:
            dealer = f"{shown(self.dealer_cards, hide_first=True)} (Value: ?)"
        embed.add_field(name="🎩 Dealer", value=dealer, inline=False)
        embed.add_field(
            name="🎲 Your Hand",
            value=f"{shown(self.player_cards)} (Value: {hand_value(self.player_cards)})",
            inline=False,
        )
        return embed

    def embed(self, title, description, color) -> discord.Embed:
        embed = self.hands(
            discord.Embed(title=title, description=description, color=color)
        )
        embed.add_field(name="🏆 Prize", value=coins(self.reward), inline=False)
        return embed

    def close(self) -> None:
        self.game_over = True
        self.active_players.discard(self.user_id)
        switch_off(self)
        self.stop()

    async def pay(self, amount: int) -> str:
        """Pays the member and counts the win; gives the amount as shown."""
        text, earned = await earn(self.client, self.channel, self.user_id, amount)
        await count(
            self.client,
            self.channel,
            self.user_id,
            earned,
            self.start_time,
            joined=False,
        )
        return text

    async def finish(self, interaction, title, description, color, amount=0) -> None:
        self.close()
        await interaction.response.edit_message(
            embed=self.embed(title, description, color), view=self
        )
        if amount > 0:
            await self.pay(amount)

    async def resolve(self, interaction) -> None:
        """Draws for the dealer up to 17 and settles the hand."""
        while hand_value(self.dealer_cards) < 17:
            self.dealer_cards.append(self.draw())
        dealer = hand_value(self.dealer_cards)
        player = hand_value(self.player_cards)
        if dealer > 21 or player > dealer:
            reason = "The dealer went bust." if dealer > 21 else "You beat the dealer."
            await self.finish(
                interaction,
                "🎉 You Win!",
                f"{reason} You won {coins(self.reward)}!",
                WON,
                self.reward,
            )
        elif dealer > player:
            await self.finish(
                interaction,
                "💔 Dealer Wins",
                "The dealer's hand is higher, so there is no prize this time.",
                LOST,
            )
        else:
            consolation = self.reward // 4
            await self.finish(
                interaction,
                "🤝 Push",
                f"It's a tie, so you get a consolation of {coins(consolation)}.",
                OVER,
                consolation,
            )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message(
                f"{NO_EMOTE} This isn't your game. Press **Play Blackjack** to start your own.",
                ephemeral=True,
            )
            return False
        if self.game_over:
            await interaction.response.defer()
            return False
        return True

    @discord.ui.button(
        label="Hit", emoji="🎯", style=discord.ButtonStyle.primary, row=0
    )
    async def hit_button(self, interaction: discord.Interaction, button):
        self.player_cards.append(self.draw())
        value = hand_value(self.player_cards)
        if value > 21:
            await self.finish(
                interaction,
                "💥 Bust",
                "You went over 21, so there is no prize this time.",
                LOST,
            )
        elif value == 21:
            await self.resolve(interaction)
        else:
            embed = self.embed(YOUR_TURN, "Hit or Stand?", discord.Color.blue())
            embed.set_footer(text="You have 60 seconds for each move.")
            await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(
        label="Stand", emoji="✋", style=discord.ButtonStyle.green, row=0
    )
    async def stand_button(self, interaction: discord.Interaction, button):
        await self.resolve(interaction)

    @discord.ui.button(
        label="Double Down", emoji="💵", style=discord.ButtonStyle.red, row=0
    )
    async def double_down_button(self, interaction: discord.Interaction, button):
        self.reward *= 2
        self.player_cards.append(self.draw())
        if hand_value(self.player_cards) > 21:
            await self.finish(
                interaction,
                "💥 Bust",
                "You went over 21 after doubling down, so there is no prize this"
                " time.",
                LOST,
            )
        else:
            await self.resolve(interaction)

    @discord.ui.button(
        label="Surrender", emoji="🏳️", style=discord.ButtonStyle.grey, row=1
    )
    async def surrender_button(self, interaction: discord.Interaction, button):
        consolation = self.reward // 4
        await self.finish(
            interaction,
            "🏳️ Surrendered",
            f"You surrendered and get a consolation of {coins(consolation)}.",
            OVER,
            consolation,
        )

    async def on_timeout(self):
        if self.game_over or not self.message:
            return
        self.close()
        embed = self.hands(
            notice(
                "⏳ Time's Up",
                "You took more than 60 seconds, so your game ended without a prize.",
                OVER,
            )
        )
        await show(self.message, embed=embed, view=self)


class EventBlackjackLobbyView(discord.ui.View):
    """The table: each member may start one game of their own until the deadline."""

    def __init__(self, client, channel, reward):
        super().__init__(timeout=None)
        self.client = client
        self.channel = channel
        self.reward = reward
        self.active_players = set()
        self.all_participants = set()
        self.deadline = time.time() + JOIN_SECONDS
        self.game_msg = None

    def refusal(self, uid: int):
        """Gives why a member may not start a game, or None when they may."""
        if time.time() > self.deadline:
            return "The blackjack table has closed, so no new games can start."
        if uid in self.active_players:
            return "You already have a game in progress."
        if uid in self.all_participants:
            return "You've already played your game at this table."

    async def deal(self, interaction, game) -> None:
        """Shows a member their first two cards, settling at once on a natural blackjack."""
        player = hand_value(game.player_cards)
        dealer = hand_value(game.dealer_cards)
        if player != 21 and dealer != 21:
            embed = game.embed(YOUR_TURN, "Hit or Stand?", discord.Color.blue())
            embed.set_footer(text="You have 60 seconds for each move.")
            await interaction.response.send_message(
                embed=embed, view=game, ephemeral=True
            )
            game.message = await interaction.original_response()
            return
        game.game_over = True
        self.active_players.discard(game.user_id)
        game.stop()
        if dealer != 21:
            text, earned = await earn(
                self.client, self.channel, game.user_id, int(self.reward * 1.5)
            )
            embed = game.embed(
                "🎰 Natural Blackjack!",
                f"You got blackjack and won {coins(text)}, 1.5 times the prize!",
                WON,
            )
        elif player == 21:
            embed = game.embed(
                "🤝 Push",
                "You and the dealer both got blackjack, so there is no prize.",
                OVER,
            )
        else:
            embed = game.embed(
                "💔 Dealer Blackjack",
                "The dealer got a natural blackjack, so there is no prize this"
                " time.",
                LOST,
            )
        await interaction.response.send_message(embed=embed, ephemeral=True)
        if dealer != 21:
            await count(
                self.client,
                self.channel,
                game.user_id,
                earned,
                game.start_time,
                joined=False,
            )

    @discord.ui.button(
        label="Play Blackjack", emoji="🃏", style=discord.ButtonStyle.green
    )
    async def join_button(self, interaction: discord.Interaction, button):
        uid = interaction.user.id
        refusal = self.refusal(uid)
        if refusal:
            return await interaction.response.send_message(
                f"{NO_EMOTE} {refusal}", ephemeral=True
            )
        self.active_players.add(uid)
        self.all_participants.add(uid)
        deck = list(DECK)
        random.shuffle(deck)
        game = EventBlackjackGameView(
            self.client,
            self.channel,
            uid,
            self.reward,
            [deck[1], deck[3]],
            [deck[0], deck[2]],
            self.active_players,
        )
        await self.deal(interaction, game)
        await show(
            self.game_msg,
            embed=lobby_embed(self.reward, self.deadline, len(self.all_participants)),
            view=self,
        )


async def groupBlackjack(channel, client):
    reward = await prize(client, channel, 3000, 5000)
    lobby = EventBlackjackLobbyView(client, channel, reward)
    lobby.game_msg = await channel.send(
        embed=lobby_embed(reward, lobby.deadline, 0), view=lobby
    )
    await asyncio.sleep(JOIN_SECONDS)

    lobby.join_button.disabled = True
    await show(
        lobby.game_msg,
        embed=notice(
            TITLE,
            "🔒 The table has closed, so no new games can start.\n"
            f"{fact('Players', f'`{len(lobby.all_participants)}`')}",
            OVER,
        ),
        view=lobby,
    )
    await asyncio.sleep(30)
    lobby.stop()
    await took_part(client, channel, lobby.all_participants)


async def setup(bot) -> None:
    pass
