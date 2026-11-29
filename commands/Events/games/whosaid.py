import asyncio
import random

import discord

from commands.Events.config import NO_EMOTE, YES_EMOTE
from commands.Events.games.common import (
    ONE_GUESS,
    WON,
    coins,
    count,
    earn,
    fact,
    notice,
    prize,
    show,
    timed_out,
    user_and_title,
)
from commands.Events.games.guess import GuessView
from shared.Utility.replies import switch_off
from utils.replies import failed

MAX_SUBMISSIONS = 5
SUBMISSION_WINDOW = 60
TITLE = "Who Said That"
EXPIRED = f"{NO_EMOTE} This game is no longer taking phrases."
SUBMITTED = f"{NO_EMOTE} You've already sent a phrase."


def submission_embed(reward: int, submissions: int) -> discord.Embed:
    return notice(
        TITLE,
        "Press **Submit Phrase** and write something about yourself. Once"
        f" **{MAX_SUBMISSIONS} phrases** are in, or after **1 minute** with at"
        " least 2, I'll show one of them and the first to guess who wrote it"
        f" wins {coins(reward)}.\n{fact('Phrases', f'`{submissions}`')}",
        0x27F5B4,
    )


class WhoSaidThatModal(discord.ui.Modal, title=TITLE):
    phrase_input = discord.ui.TextInput(
        label="A Phrase About Yourself",
        style=discord.TextStyle.short,
        max_length=200,
    )

    def __init__(self, game):
        super().__init__()
        self.game = game

    async def on_submit(self, interaction: discord.Interaction):
        game = self.game
        uid = interaction.user.id
        if game.closed:
            return await interaction.response.send_message(EXPIRED, ephemeral=True)
        if uid in game.submissions:
            return await interaction.response.send_message(SUBMITTED, ephemeral=True)
        game.submissions[uid] = str(self.phrase_input)
        full = len(game.submissions) >= MAX_SUBMISSIONS
        if full:
            game.close()
        await interaction.response.send_message(
            f"{YES_EMOTE} Your phrase is in.", ephemeral=True
        )
        await count(game.client, game.channel, uid, won=False)
        if not await show(
            game.message, embed=submission_embed(game.reward, len(game.submissions))
        ):
            return
        if full:
            await game.reveal()

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        """Tells the member the form failed and keeps the details in the log."""
        await failed(interaction, error)


class WhoSaidItView(discord.ui.View):
    """Collects one phrase per member for a minute, then asks who wrote one of them."""

    def __init__(self, client, channel, reward):
        super().__init__(timeout=None)
        self.client = client
        self.channel = channel
        self.reward = reward
        self.submissions = {}
        self.closed = False
        self.message = None

    def close(self) -> None:
        self.closed = True
        self.stop()

    @discord.ui.button(
        label="Submit Phrase", emoji="✍️", style=discord.ButtonStyle.blurple
    )
    async def submit(self, interaction: discord.Interaction, button):
        if self.closed:
            return await interaction.response.send_message(EXPIRED, ephemeral=True)
        if interaction.user.id in self.submissions:
            return await interaction.response.send_message(SUBMITTED, ephemeral=True)
        await interaction.response.send_modal(WhoSaidThatModal(self))

    async def name(self, uid: int) -> str:
        """Gives a member's display name, or "Unknown Member" for one who has left."""
        guild = self.channel.guild
        try:
            member = guild.get_member(uid) or await guild.fetch_member(uid)
        except discord.NotFound:
            return "Unknown Member"
        return member.display_name

    async def reveal(self) -> None:
        """Shows one of the phrases with a button for each member who sent one."""
        author, phrase = random.choice(list(self.submissions.items()))
        authors = list(self.submissions)
        random.shuffle(authors)
        quoted = f"Someone wrote this:\n\n> {phrase}"
        embed = notice(
            TITLE,
            f"{quoted}\n\nFirst to guess who wrote it wins {coins(self.reward)}."
            f" {ONE_GUESS}",
            0x27F5B4,
        )

        def won(button, name: str, text: str) -> discord.Embed:
            embed.color = WON
            embed.description += (
                f"\n\n{name} guessed **{button.label}** and won {coins(text)}."
            )
            return embed

        lost = timed_out(
            TITLE, "Nobody guessed right.", fact("Answer", await self.name(author))
        )
        lost.description = f"{quoted}\n\n{lost.description}"
        view = GuessView(
            self.client,
            self.channel,
            self.reward,
            won,
            lost,
            [(uid == author, {"label": await self.name(uid)}) for uid in authors],
            barred=author,
            barred_text=f"{NO_EMOTE} The phrase is yours, so you can't guess this round.",
            fast_win=False,
        )
        view.message = self.message
        await show(self.message, embed=embed, view=view)

    async def window(self) -> None:
        """Waits out the minute for phrases, then ends it."""
        await asyncio.sleep(SUBMISSION_WINDOW)
        await self.time_up()

    async def time_up(self) -> None:
        """Ends the minute for phrases: a guess round for two or more, a default win for one."""
        if self.closed:
            return
        self.close()
        if len(self.submissions) >= 2:
            return await self.reveal()
        switch_off(self)
        if not self.submissions:
            return await show(
                self.message,
                embed=timed_out(TITLE, "Nobody sent a phrase."),
                view=self,
            )
        (uid,) = self.submissions
        text, earned = await earn(self.client, self.channel, uid, self.reward)
        name = await user_and_title(uid, self.channel.guild.id, self.client.pool)
        await show(
            self.message,
            embed=notice(
                TITLE,
                f"⏳ Time's up. Only {name} sent a phrase, so they won"
                f" {coins(text)} by default.",
                WON,
            ),
            view=self,
        )
        await count(self.client, self.channel, uid, earned)


async def whoSaidIt(channel, client):
    reward = await prize(client, channel, 3000, 5000)
    view = WhoSaidItView(client, channel, reward)
    view.message = await channel.send(embed=submission_embed(reward, 0), view=view)
    asyncio.create_task(view.window())


async def setup(bot) -> None:
    pass
