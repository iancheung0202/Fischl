import asyncio
import contextlib
import random
import time

import discord

from commands.Events.config import MEMORY_GAME_EMOJIS
from commands.Events.games.common import (
    ALREADY_GUESSED,
    ONE_GUESS,
    WON,
    WRONG,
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

PFP = "Match The Profile Picture"
MEMBERS = "Know Your Members"
MEMORY = "Memory Game"


class GuessButton(discord.ui.Button):
    def __init__(self, right: bool, **look):
        super().__init__(style=discord.ButtonStyle.grey, **look)
        self.right = right

    async def callback(self, interaction: discord.Interaction):
        view = self.view
        uid = interaction.user.id
        if view.winner or uid in view.guessed:
            return await interaction.response.send_message(
                ALREADY_GUESSED, ephemeral=True
            )
        if uid == view.barred:
            return await interaction.response.send_message(
                view.barred_text, ephemeral=True
            )
        view.guessed.add(uid)
        if not self.right:
            await interaction.response.send_message(WRONG, ephemeral=True)
            return await count(view.client, view.channel, uid, won=False)
        view.winner = uid
        view.stop()
        text, earned = await earn(view.client, view.channel, uid, view.reward)
        name = await user_and_title(uid, view.channel.guild.id, view.client.pool)
        switch_off(view)
        for child in view.children:
            child.style = (
                discord.ButtonStyle.success
                if child is self
                else discord.ButtonStyle.secondary
            )
        await interaction.response.edit_message(
            embed=view.won(self, name, text), view=view
        )
        await count(view.client, view.channel, uid, earned, view.since)


class GuessView(discord.ui.View):
    """Buttons of which one is right: each member guesses once and the first right guess is paid.

    `lost` is the embed shown when five minutes pass without a right guess. The rules
    may name a member barred from guessing, with the sentence that member is told.
    """

    def __init__(self, client, channel, reward, won, lost, options, **rules):
        super().__init__(timeout=300)
        self.client = client
        self.channel = channel
        self.reward = reward
        self.won = won
        self.lost = lost
        self.barred = rules.get("barred")
        self.barred_text = rules.get("barred_text")
        self.since = time.time() if rules.get("fast_win", True) else None
        self.guessed = set()
        self.winner = None
        self.message = None
        for right, look in options:
            self.add_item(GuessButton(right, **look))

    async def on_timeout(self):
        """Shows that the game ran out of time, with its buttons left in place and turned off."""
        switch_off(self)
        for child in self.children:
            if child.right:
                child.style = discord.ButtonStyle.success
        await show(self.message, embed=self.lost, view=self)


async def recent_authors(channel, client, messages: int, wanted: int) -> list:
    """Gives up to the wanted number of members, newest first and each once, who wrote the last messages of a channel."""
    authors = {}
    async for message in channel.history(limit=messages):
        author = message.author
        if not author.bot and author.id != client.user.id:
            authors.setdefault(author.id, author)
            if len(authors) == wanted:
                break
    return list(authors.values())


async def matchThePFP(channel, client):
    reward = await prize(client, channel, 3000, 5000)
    users = await recent_authors(channel, client, 200, 3)
    if len(users) < 3:
        return await too_few(channel)
    target = random.choice(users)
    avatar = (target.avatar or target.default_avatar).url

    def won(button, name: str, text: str) -> discord.Embed:
        embed = notice(
            PFP, f"{name} guessed **{button.label}** and won {coins(text)}.", WON
        )
        return embed.set_image(url=avatar)

    lost = timed_out(PFP, "Nobody guessed right.", fact("Answer", target.display_name))
    view = GuessView(
        client,
        channel,
        reward,
        won,
        lost.set_image(url=avatar),
        [(user.id == target.id, {"label": user.display_name}) for user in users],
    )
    embed = notice(
        PFP,
        f"Whose profile picture is this? First to guess right wins {coins(reward)}."
        f" {ONE_GUESS}",
        discord.Color.blurple(),
    )
    embed.set_image(url=avatar)
    view.message = await channel.send(embed=embed, view=view)


async def recent_writers(channel, client) -> set:
    """Gives the IDs of the members who wrote text in the last ten messages."""
    return {
        message.author.id
        async for message in channel.history(limit=10)
        if message.author != client.user and not message.author.bot and message.content
    }


async def still_here(guild, ids) -> list:
    """Gives the members of a server among the IDs."""
    members = []
    for uid in ids:
        try:
            members.append(await guild.fetch_member(uid))
        except discord.NotFound:
            continue
    return members


def join_question(guild, members: list) -> tuple:
    """Picks a question about when two members joined; gives the question and the member who answers it."""
    mode = random.choice(["earlier", "later", "specific"])
    if mode == "earlier":
        return (
            f"Which member has been in **{guild.name}** longer?",
            min(members, key=lambda member: member.joined_at),
        )
    if mode == "later":
        return (
            f"Which member is newer in **{guild.name}**?",
            max(members, key=lambda member: member.joined_at),
        )
    right = random.choice(members)
    return (f"Which member joined on <t:{int(right.joined_at.timestamp())}:D>?", right)


async def knowYourMembers(channel, client):
    reward = await prize(client, channel, 3000, 5000)
    writers = await recent_writers(channel, client)
    if len(writers) < 2:
        return await too_few(channel)
    members = await still_here(channel.guild, writers)
    if len(members) < 2:
        return await too_few(channel)
    selected = random.sample(members, 2)
    question, right = join_question(channel.guild, selected)
    joined = "\n".join(
        fact(member.display_name, f"joined <t:{int(member.joined_at.timestamp())}:D>")
        for member in selected
    )

    def won(button, name: str, text: str) -> discord.Embed:
        return notice(
            MEMBERS,
            f"**{question}**\n\n{name} guessed **{button.label}** and won"
            f" {coins(text)}.\n\n{joined}",
            WON,
        )

    lost = timed_out(MEMBERS, "Nobody guessed right.", joined)
    lost.description = f"**{question}**\n\n{lost.description}"
    view = GuessView(
        client,
        channel,
        reward,
        won,
        lost,
        [
            (member.id == right.id, {"label": member.display_name})
            for member in selected
        ],
    )
    view.message = await channel.send(
        embed=notice(
            MEMBERS,
            f"**{question}**\nFirst to guess right wins {coins(reward)}. {ONE_GUESS}",
            0x9DBFC4,
        ),
        view=view,
    )


async def memoryGame(channel, client):
    reward = await prize(client, channel, 5000, 7000)
    emojis = random.sample(MEMORY_GAME_EMOJIS, 3)
    column = random.randint(1, 3)
    asked = emojis[column - 1]
    embed = notice(
        MEMORY,
        "Remember the order of these emotes. In 5 seconds I'll hide them and ask"
        f" which column one of them was in.\n\nFirst to guess right wins"
        f" {coins(reward)}. {ONE_GUESS}",
        discord.Color.blurple(),
    )
    for place, emoji in enumerate(emojis, start=1):
        embed.add_field(name=f"Column {place}", value=f"`{emoji}`", inline=True)
    shown = await channel.send(embed=embed)
    await asyncio.sleep(5)
    with contextlib.suppress(discord.HTTPException):
        await shown.delete()
    asking = f"**Which of these emotes was in Column {column}?**"

    def won(button, name: str, text: str) -> discord.Embed:
        return notice(
            MEMORY, f"{asking}\n\n{name} guessed {asked} and won {coins(text)}.", WON
        )

    lost = timed_out(MEMORY, "Nobody guessed right.", fact("Answer", asked))
    lost.description = f"{asking}\n\n{lost.description}"
    random.shuffle(emojis)
    view = GuessView(
        client,
        channel,
        reward,
        won,
        lost,
        [(emoji == asked, {"emoji": str(emoji)}) for emoji in emojis],
    )
    view.message = await channel.send(
        embed=notice(
            MEMORY,
            f"{asking}\nFirst to guess right wins {coins(reward)}. {ONE_GUESS}",
            discord.Color.blurple(),
        ),
        view=view,
    )


async def setup(bot) -> None:
    pass
