"""Sticky messages: the /sticky settings panel that adds, edits and removes them."""

import contextlib
import functools
import re

import discord
from discord import app_commands
from discord.ext import commands

from commands.Sticky import stickyStore as store
from shared.Utility import designer, panels, pickers
from utils.replies import NO, WENT_WRONG, YES, failed, say

# Characters of a sticky message shown in the panel.
PREVIEW = 100
# What I need in a channel to post a sticky message and find the old one again.
NEEDS = ("view_channel", "send_messages", "read_message_history")
# The kinds of channel a sticky message can be in.
PLACES = (
    discord.ChannelType.text,
    discord.ChannelType.news,
    discord.ChannelType.voice,
    discord.ChannelType.stage_voice,
    discord.ChannelType.public_thread,
    discord.ChannelType.private_thread,
    discord.ChannelType.news_thread,
)
# Markdown that would spill over the lines after a preview.
LOUD = re.compile(r"```|^(?:-# |#{1,3} )+", re.MULTILINE)
ADD_HINT = "Pick a channel, then write the message. A channel that has one opens it."
SEVERAL = "One of {} sticky messages here that take turns. This one is next."
PAUSED = "Turned off, so I don't post it again."
CANNOT_SEND = (
    f"{NO} I can't send messages in {{}}. Give me the **Send Messages** permission"
    " there and try again."
)
CHANNEL_GONE = f"{NO} That channel no longer exists."
NOTHING_YET = (
    f"{NO} There is no sticky message to turn on yet. Pick a channel under"
    " **Add Sticky Message** to write the first one."
)
ALREADY_REMOVED = f"{NO} The sticky message in {{}} was already removed."
REMOVE_QUESTION = (
    "Remove the sticky message in {}? This deletes its saved text and the message"
    " itself."
)
OFF_ONE = (
    "Turn off sticky messages? This removes the sticky message in <#{}>. Its saved"
    " text and the message itself are deleted."
)
OFF_ALL = (
    "Turn off sticky messages? This removes all {} sticky messages in this server."
    " Their saved text and the messages themselves are deleted."
)
OTHERS_STAY = " The other sticky messages in the channel stay."


async def refresh(bot):
    """Has the listener read the watched channels again; a failure is only printed."""
    try:
        await bot.get_cog("StickyHandler").load()
    except Exception as e:
        print(f"[Sticky] Failed to reload the watched channels: {e}")


async def unstick(bot, channel):
    """Forgets the channel's oldest stuck message and deletes it; False if none."""
    message_id = await store.take(bot.pool, channel.id)
    if message_id is None:
        return False
    try:
        old = await channel.fetch_message(message_id)
        await old.delete()
    except Exception:
        pass
    return True


async def stick(bot, channel, text):
    """Sticks a message to a channel, in place of its oldest one, and watches the channel; gives a sentence when it cannot be sent."""
    try:
        msg = await channel.send(text)
    except discord.Forbidden:
        return CANNOT_SEND.format(channel.mention)
    await unstick(bot, channel)
    await store.add(bot.pool, channel.id, msg.id, text)
    await store.enable(bot.pool, channel.id)
    await refresh(bot)


def preview(text: str) -> str:
    """Gives the first line of a sticky message, short enough for the panel."""
    lines = (line.strip() for line in LOUD.sub("", text).splitlines())
    first = next((line for line in lines if line), "")
    if len(first) > PREVIEW:
        first = first[: PREVIEW - 1]
        if first.rfind("<") > first.rfind(">"):
            first = first[: first.rfind("<")]
        first = f"{first.rstrip()}…"
    return first or "Opens with a preview."


class StickyPanel(panels.Panel):
    """The /sticky settings panel: one line for every channel of the server with a sticky message."""

    title = "Sticky Messages"
    emoji = "📌"
    intro = (
        "Keeps a message at the bottom of a channel, however many messages are sent"
        " after it."
    )
    apology = WENT_WRONG

    def __init__(self, interaction: discord.Interaction):
        super().__init__(interaction)
        self.bot = interaction.client
        self.stuck = []

    async def load(self):
        """Reads the sticky messages of the server's channels; they are on when at least one is posted again."""
        guild = self.guild
        places = sorted(guild.channels, key=lambda place: (place.position, place.id))
        places += sorted(guild.threads, key=lambda place: place.id)
        rows = await store.listed(self.bot.pool, [place.id for place in places])
        found = {row["channel_id"]: row for row in rows}
        self.stuck = [found[place.id] for place in places if place.id in found]
        self.on = any(row["watched"] for row in rows)

    def settings(self):
        """Lists the channel picker that adds a sticky message, then every channel that has one."""
        add = self.channel_select(
            self.write,
            needs=NEEDS,
            types=PLACES,
            clearable=False,
            placeholder="Select a channel",
        )
        rows = [panels.Setting("Add Sticky Message", ADD_HINT, add)]
        if self.stuck:
            rows.append(panels.Heading("Channels"))
        for row in self.stuck:
            rows += self.entry(row)
        return rows

    def entry(self, row) -> list:
        """Gives one channel's group: its message's first line, what is unusual about it, and the menu that changes it."""
        notes = []
        if row["count"] > 1:
            notes.append(panels.Note(SEVERAL.format(row["count"])))
        actions = {"edit": "Edit Message", "remove": "Remove Sticky"}
        if not row["watched"]:
            notes.append(panels.Note(PAUSED))
            actions = {"on": "Turn On", **actions}
        menu = self.choice(
            functools.partial(self.change, row["channel_id"]),
            actions,
            placeholder="Select a sticky to edit or remove",
        )
        name, text = f"<#{row['channel_id']}>", preview(row["content"])
        return [panels.Setting(name, text, menu, alone=True), *notes]

    def off_warning(self):
        """Names what turning off deletes: every sticky message of the server."""
        total = sum(row["count"] for row in self.stuck)
        if total == 1:
            return OFF_ONE.format(self.stuck[0]["channel_id"])
        return OFF_ALL.format(total)

    async def turn_on(self, interaction):
        """Has every sticky message of the server posted again."""
        if not self.stuck:
            return await say(interaction, NOTHING_YET)
        for row in self.stuck:
            await store.enable(self.bot.pool, row["channel_id"])
        await refresh(self.bot)

    async def turn_off(self, interaction):
        """Removes every sticky message of the server, as removing them one by one does."""
        for row in self.stuck:
            channel = self.guild.get_channel_or_thread(row["channel_id"])
            while channel and await unstick(self.bot, channel):
                await store.leave(self.bot.pool, channel.id)
        await refresh(self.bot)

    async def change(self, channel_id, interaction, action):
        """Runs what was picked in a channel's menu."""
        channel = self.guild.get_channel_or_thread(channel_id)
        if channel is None:
            return await say(interaction, CHANNEL_GONE)
        if action == "on":
            await store.enable(self.bot.pool, channel_id)
            return await refresh(self.bot)
        if action == "remove":
            return await self.remove(interaction, channel)
        problem = pickers.channel_problem(channel, self.guild.me, NEEDS)
        if problem:
            return await say(interaction, problem)
        await self.write(interaction, channel)

    async def write(self, interaction, channel):
        """Opens the designer on the channel's sticky message, or on an empty one."""
        channel = self.guild.get_channel_or_thread(channel.id)
        if channel is None:
            return await say(interaction, pickers.CHANNEL_GONE)
        row = await store.oldest(self.bot.pool, channel.id)
        message = designer.blank()
        designer.set_part(message, "content", row["content"] if row else "")
        await designer.open(
            interaction,
            message,
            save=functools.partial(self.save, channel),
            done=self.refresh,
            parts=("content",),
            title=f"Sticky Message in #{channel.name}",
        )

    async def save(self, channel, interaction, message):
        """Posts the designed message as the channel's sticky message, or says why it cannot."""
        text = designer.part(message, "content") or ""
        if not text.strip():
            return designer.EMPTY
        return await stick(self.bot, channel, text)

    async def remove(self, interaction, channel):
        """Removes the channel's oldest sticky message once the member confirms."""
        row = next((r for r in self.stuck if r["channel_id"] == channel.id), None)
        question = REMOVE_QUESTION.format(channel.mention)
        if row and row["count"] > 1:
            question += OTHERS_STAY
        press = await self.ask(interaction, question, "Remove Sticky")
        if press is None:
            return
        await press.response.defer()
        done = ALREADY_REMOVED.format(channel.mention)
        if await unstick(self.bot, channel):
            await store.leave(self.bot.pool, channel.id)
            await refresh(self.bot)
            done = f"{YES} The sticky message in {channel.mention} was removed."
        with contextlib.suppress(discord.HTTPException):
            await press.edit_original_response(content=done, view=None)


@app_commands.guild_only()
class Sticky(commands.GroupCog, name="sticky"):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        super().__init__()

    @app_commands.command(
        name="settings", description="Set up and manage sticky messages in this server"
    )
    @app_commands.checks.bot_has_permissions(manage_messages=True)
    @app_commands.checks.has_permissions(manage_messages=True)
    async def settings(self, interaction: discord.Interaction) -> None:
        """Opens the settings panel."""
        await StickyPanel.open(interaction)

    @settings.error
    async def sticky_error(self, interaction: discord.Interaction, error: Exception):
        """Tells the member why the command failed, without the error text."""
        await failed(interaction, error)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Sticky(bot))
