import random
import time

import discord

from commands.Events.config import NO_EMOTE, WORDS, YES_EMOTE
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
    user_and_title,
)
from commands.Events.helperFunctions import get_channel_mora_multiplier
from shared.Utility.replies import switch_off

LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXY"
TITLE = "Hangman"


def choose_word() -> str:
    """Gives a random word that can be spelled with the 25 letter buttons."""
    words = [word for word in WORDS if "z" not in word.lower()]
    return random.choice(words).lower() if words else "error"


def update_word(word: str, guessed_letters) -> str:
    """Gives the word with each letter not yet guessed as an underscore."""
    return "".join(letter if letter in guessed_letters else "_" for letter in word)


def format_guess_dict(guesses: dict) -> str:
    """Lists each member with the letters they guessed."""
    return (
        "\n".join(
            f"- <@{uid}>: {', '.join(sorted(letters))}"
            for uid, letters in guesses.items()
        )
        or "None yet."
    )


class HangmanButton(discord.ui.Button):
    def __init__(self, letter: str, row: int):
        super().__init__(label=letter, style=discord.ButtonStyle.secondary, row=row)

    async def callback(self, interaction: discord.Interaction):
        view = self.view
        letter = self.label.lower()
        uid = interaction.user.id
        if view.winner_id or view.tries <= 0:
            return await interaction.response.defer()
        view.participants.add(uid)
        self.disabled = True
        if letter in view.word:
            self.style = discord.ButtonStyle.success
            view.guessed_letters.add(letter)
            view.correct_letters.setdefault(uid, set()).add(letter)
        else:
            self.style = discord.ButtonStyle.danger
            view.tries -= 1
            view.incorrect_letters.setdefault(uid, set()).add(letter)

        solved = "_" not in update_word(view.word, view.guessed_letters)
        if not solved and view.tries > 0:
            view.board(view.embed.clear_fields())
            return await interaction.response.edit_message(embed=view.embed, view=view)
        if solved:
            view.winner_id = uid
            view.winner_text, view.earned = await earn(
                interaction.client, interaction.channel, uid, view.bonus_reward
            )
        switch_off(view)
        view.stop()
        await interaction.response.defer()


class HangmanView(discord.ui.View):
    def __init__(
        self, word: str, embed, tries: int, word_reward: int, bonus_reward: int
    ):
        super().__init__(timeout=300)
        self.word = word
        self.embed = embed
        self.tries = tries
        self.guessed_letters = set()
        self.correct_letters = {}
        self.incorrect_letters = {}
        self.participants = set()
        self.winner_id = None
        self.earned = 0
        self.winner_text = ""
        self.word_reward = word_reward
        self.bonus_reward = bonus_reward
        for place, letter in enumerate(LETTERS):
            self.add_item(HangmanButton(letter, row=place // 5))

    def board(self, embed: discord.Embed) -> discord.Embed:
        """Adds the word so far, each member's letters and the tries left to an embed."""
        embed.add_field(
            name="Word",
            value=f"`{update_word(self.word, self.guessed_letters)}`",
            inline=False,
        )
        embed.add_field(
            name=f"{YES_EMOTE} Right Letters",
            value=format_guess_dict(self.correct_letters),
        )
        embed.add_field(
            name=f"{NO_EMOTE} Wrong Letters",
            value=format_guess_dict(self.incorrect_letters),
        )
        return embed.add_field(name="Tries Left", value=f"`{self.tries}`")


async def ending(view, channel, client) -> discord.Embed:
    """Gives the embed for how the game ended: solved, out of tries or out of time."""
    if view.winner_id:
        name = await user_and_title(view.winner_id, channel.guild.id, client.pool)
        return notice(
            TITLE,
            f"The word is complete! Each right letter won {coins(view.word_reward)},"
            f" and {name} won {coins(view.winner_text)} more for finishing it.",
            WON,
        )
    switch_off(view)
    answer = fact("Answer", f"`{view.word}`")
    if view.correct_letters:
        answer += f"\nEach right letter still won {coins(view.word_reward)}."
    if view.tries <= 0:
        return notice(TITLE, f"Out of tries, so the game is over.\n{answer}", LOST)
    return timed_out(TITLE, "The word wasn't finished.", answer)


async def hangmanGame(channel, client):
    multiplier = await get_channel_mora_multiplier(client.pool, channel.id)
    word_reward = int(1500 * multiplier)
    bonus_reward = int(3000 * multiplier)
    word = choose_word()
    start = time.time()
    embed = notice(
        TITLE,
        f"Press a letter to guess it. Each right letter wins {coins(word_reward)},"
        f" and whoever completes the word wins {coins(bonus_reward)} more.",
        discord.Color.blurple(),
    )
    view = HangmanView(
        word, embed, round(5 + 0.4 * len(word)), word_reward, bonus_reward
    )
    view.board(embed)
    message = await channel.send(embed=embed, view=view)
    await view.wait()

    final = view.board(await ending(view, channel, client))
    for uid, letters in view.correct_letters.items():
        found = sum(word.count(letter) for letter in letters)
        await earn(client, channel, uid, found * word_reward)
    await show(message, embed=final, view=view)
    if view.winner_id:
        await count(client, channel, view.winner_id, view.earned, start)
    await took_part(client, channel, view.participants, but={view.winner_id})


async def setup(bot) -> None:
    pass
