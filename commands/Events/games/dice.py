import random
import time

import discord

from commands.Events.config import NO_EMOTE
from commands.Events.games.common import (
    WON,
    coins,
    count,
    earn,
    fact,
    fitted,
    notice,
    prize,
    show,
    timed_out,
    took_part,
)
from shared.Utility.replies import switch_off

TITLE = "Roll A Dice"


class RollDiceView(discord.ui.View):
    def __init__(self, target, reward, client):
        super().__init__(timeout=45)
        self.target = target
        self.reward = reward
        self.client = client
        self.start_time = time.time()
        self.user_rolls = {}
        self.message = None

    @discord.ui.button(style=discord.ButtonStyle.blurple, label="Roll Dice", emoji="🎲")
    async def roll(self, interaction: discord.Interaction, button):
        rolls = self.user_rolls.setdefault(interaction.user.id, [])
        if len(rolls) >= 2:
            return await interaction.response.send_message(
                f"{NO_EMOTE} You've already rolled twice. The results come when the"
                " game ends.",
                ephemeral=True,
            )
        rolled = random.randint(1, 6)
        rolls.append(rolled)
        if len(rolls) == 1:
            after = "Press **Roll Dice** again for your second roll."
        else:
            after = "That was your last roll. The results come when the game ends."
        await interaction.response.send_message(
            embed=discord.Embed(
                description=(
                    f"🎲 You rolled **{rolled}**.\n"
                    f"{fact('Your Total', f'`{sum(rolls)}`')}\n"
                    f"{fact('Target', f'`{self.target}`')}\n{after}"
                ),
                color=WON,
            ),
            ephemeral=True,
        )

    async def on_timeout(self):
        """Pays whoever came closest to the target, double for hitting it, and posts the results."""
        switch_off(self)
        if not self.user_rolls:
            return await show(
                self.message, embed=timed_out(TITLE, "Nobody rolled."), view=self
            )
        channel = self.message.channel
        await show(self.message, view=self)
        totals = {uid: sum(rolls) for uid, rolls in self.user_rolls.items()}
        closest = min(abs(total - self.target) for total in totals.values())
        winners = [
            uid for uid, total in totals.items() if abs(total - self.target) == closest
        ]
        lines = []
        for uid in winners:
            exact = totals[uid] == self.target
            text, earned = await earn(
                self.client, channel, uid, self.reward * (2 if exact else 1)
            )
            lines.append(
                f"- <@{uid}> rolled `{totals[uid]}` and won {coins(text)}"
                f"{' (exact match, double prize)' if exact else ''}"
            )
            await count(self.client, channel, uid, earned, self.start_time)
        finished = [uid for uid, rolls in self.user_rolls.items() if len(rolls) == 2]
        await took_part(self.client, channel, finished, but=winners)
        await self.message.reply(
            embed=notice(
                TITLE,
                f"{fact('Target', f'`{self.target}`')}\n\n"
                f"**Closest Roll{'s' if len(winners) != 1 else ''}**\n{fitted(lines)}",
                WON,
            )
        )


async def rollADice(channel, client):
    target = random.randint(2, 12)
    reward = await prize(client, channel, 4000, 6000)
    embed = notice(
        TITLE,
        f"Roll **two dice** and get as close as you can to **{target}**.\n"
        f"{fact('Prize', coins(reward))}\n"
        f"{fact('Exact Match', 'double prize')}",
        discord.Color.blurple(),
    )
    embed.set_footer(text="The game ends when nobody has rolled for 45 seconds.")
    view = RollDiceView(target, reward, client)
    view.message = await channel.send(embed=embed, view=view)


async def setup(bot) -> None:
    pass
