import asyncio
import logging
import random
import time

import discord

from commands.Events.config import CURRENCY_EMOTES, NO_EMOTE, YES_EMOTE
from commands.Events.games.common import (
    LOST,
    WON,
    coins,
    count,
    delete_soon,
    earn,
    fact,
    notice,
    prize,
    show,
    timed_out,
    took_part,
    user_and_title,
)
from shared.Utility.replies import switch_off

SECONDS = 300
EGG_WALK = "Egg Walk"
MYSTERY_NUMBER = "Guess The Mystery Number"
COUNTING = "Currency Counting"


async def eggWalk(channel, client):
    reward = await prize(client, channel, 2000, 3000)
    start = time.time()
    message = await channel.send(
        embed=notice(
            EGG_WALK,
            "Count from 1 to 10 in chat, one number per message. **Nobody may"
            " count twice in a row.**\nEach number you type wins you"
            f" {coins(reward)} if the count reaches 10.",
            discord.Color.dark_purple(),
        )
    )
    number = 1
    previous = None
    typed = {}
    earned = {}

    async def failed(answer, description: str) -> bool:
        """Marks a wrong message and says why the game ended; False when it could not be marked."""
        try:
            await answer.add_reaction(NO_EMOTE)
        except Exception:
            return False
        await answer.reply(embed=notice(EGG_WALK, description, LOST))
        return True

    while number <= 10:
        try:
            answer = await client.wait_for(
                "message",
                check=lambda sent: sent.channel == channel,
                timeout=max(start + SECONDS - time.time(), 0),
            )
        except asyncio.TimeoutError:
            await show(
                message,
                embed=timed_out(EGG_WALK, f"The count stopped at `{number - 1}`."),
            )
            return
        try:
            if not answer.content.isnumeric():
                continue
            if answer.content.strip() != str(number):
                if await failed(
                    answer,
                    f"Wrong number. The next number was `{number}`, so the count"
                    " is over.",
                ):
                    break
                continue
            if answer.author == previous:
                if await failed(
                    answer,
                    f"{answer.author.mention} counted twice in a row, so the count"
                    " is over.",
                ):
                    break
                continue
            try:
                await answer.add_reaction(YES_EMOTE)
            except Exception:
                continue
            number += 1
            previous = answer.author
            typed[previous.id] = typed.get(previous.id, 0) + 1
        except Exception:
            logging.exception("Egg Walk stopped")
            return

    if number <= 10:
        return await took_part(client, channel, typed)
    lines = []
    for uid, numbers in typed.items():
        text, earned[uid] = await earn(client, channel, uid, numbers * reward)
        name = await user_and_title(uid, channel.guild.id, client.pool)
        lines.append(f"- {name} typed `{numbers}` and won {coins(text)}")
    await message.reply(
        embed=notice(EGG_WALK, "The count reached 10!\n\n" + "\n".join(lines), WON)
    )
    for uid in typed:
        await count(client, channel, uid, earned[uid], start)


class GuessNumberButton(discord.ui.Button):
    def __init__(self, number: int):
        super().__init__(
            label=str(number),
            style=discord.ButtonStyle.secondary,
            row=(number - 1) // 5,
        )
        self.number = number

    async def callback(self, interaction: discord.Interaction):
        view = self.view
        if view.winner_id:
            return await interaction.response.defer()
        view.participants.add(interaction.user.id)
        if self.number != view.target_number:
            self.style = discord.ButtonStyle.danger
            self.disabled = True
            return await interaction.response.edit_message(view=view)
        self.style = discord.ButtonStyle.success
        view.winner_id = interaction.user.id
        view.winner_text, view.earned = await earn(
            interaction.client, interaction.channel, view.winner_id, view.reward
        )
        switch_off(view)
        view.stop()
        await interaction.response.defer()


class GuessNumberView(discord.ui.View):
    def __init__(self, target_number: int, reward: int):
        super().__init__(timeout=SECONDS)
        self.target_number = target_number
        self.reward = reward
        self.participants = set()
        self.winner_id = None
        self.earned = 0
        self.winner_text = ""
        for number in range(1, 11):
            self.add_item(GuessNumberButton(number))


async def guessTheNumber(channel, client):
    reward = await prize(client, channel, 3000, 5000)
    start = time.time()
    embed = notice(
        MYSTERY_NUMBER,
        "I'm thinking of a number from 1 to 10. First to guess it wins"
        f" {coins(reward)}.",
        discord.Color.dark_purple(),
    )
    view = GuessNumberView(random.randint(1, 10), reward)
    message = await channel.send(embed=embed, view=view)
    await view.wait()

    if view.winner_id:
        embed.color = WON
        name = await user_and_title(view.winner_id, channel.guild.id, client.pool)
        embed.description += (
            f"\n\n{name} guessed `{view.target_number}` and won"
            f" {coins(view.winner_text)}."
        )
    else:
        embed = timed_out(
            MYSTERY_NUMBER,
            "Nobody guessed the number.",
            fact("Answer", f"`{view.target_number}`"),
        )
        switch_off(view)
    await show(message, embed=embed, view=view)

    for uid in view.participants:
        if uid == view.winner_id:
            await count(client, channel, uid, view.earned, start)
        else:
            await count(client, channel, uid, won=False)


async def countingCurrency(channel, client):
    reward = await prize(client, channel, 3000, 5000)
    start = time.time()
    grid = [
        [
            random.choice(CURRENCY_EMOTES[:3]) if random.random() < 0.2 else None
            for _ in range(15)
        ]
        for _ in range(15)
    ]
    drawn = "".join("".join(cell or "ㅤ" for cell in row) + "\n" for row in grid)
    wanted = random.choice(CURRENCY_EMOTES[:3])
    number = sum(row.count(wanted) for row in grid)
    message = await channel.send(
        embed=notice(
            COUNTING,
            f"{drawn}\nFirst to type how many {wanted} there are wins"
            f" {coins(reward)}.",
            discord.Color.blue(),
        )
    )
    guessed = set()
    winner = None
    earned = 0

    while winner is None:
        try:
            answer = await client.wait_for(
                "message",
                check=lambda sent: sent.channel == channel and not sent.author.bot,
                timeout=max(start + SECONDS - time.time(), 0),
            )
        except asyncio.TimeoutError:
            lost = timed_out(
                COUNTING,
                "Nobody counted right.",
                fact("Answer", f"`{number}` {wanted}"),
            )
            lost.description = f"{drawn}\n{lost.description}"
            await show(message, embed=lost)
            break
        try:
            if not answer.content.isnumeric():
                continue
            guessed.add(answer.author.id)
            right = int(answer.content.strip()) == number
            try:
                await answer.add_reaction(YES_EMOTE if right else NO_EMOTE)
            except Exception:
                continue
            if not right:
                asyncio.create_task(delete_soon(answer))
                continue
            winner = answer.author.id
            text, earned = await earn(client, channel, winner, reward)
            name = await user_and_title(winner, channel.guild.id, client.pool)
            await answer.reply(
                embed=notice(
                    COUNTING,
                    f"{name} counted `{number}` {wanted} and won {coins(text)}.",
                    WON,
                )
            )
        except Exception:
            logging.exception("Currency Counting stopped")
            return

    if winner:
        await count(client, channel, winner, earned, start)
    await took_part(client, channel, guessed, but={winner})


async def setup(bot) -> None:
    pass
