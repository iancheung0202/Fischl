"""The co-op request flow (panel, form, request, claim, close) and the /co-op commands."""

import asyncio
import collections
import datetime
import functools
import random
import weakref

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

from commands.CoOp import coOpSettings
from commands.CoOp import coOpStore as store
from commands.CoOp import coOpTexts as texts
from shared.Utility import designer, panels
from utils.commands import SlashCommand
from utils.replies import CANCELLED, NO, WENT_WRONG, YES, failed, log, say, trouble

# Liyue Harbor's Carry Committee may claim a request in any region.
CARRY = {1073116154798809098: 1145946099270549535}
# The most helpers one request takes, and the longest request that fits its embed field.
HELPERS, REQUEST_LENGTH = 3, 1000
# How many requests are kept as last written, for presses that arrive together.
REMEMBERED = 500
# The longest one press may keep a request to itself.
HOLD = 30
HELLOS = ("<:yae_hi:1364813223307645000>", "<:lumine_hello:1364813205016412211>")
# Enka's page of a Genshin player, and how long a form waits for it before it opens.
ENKA, ENKA_WAIT = "https://enka.network/api/uid/{}?info", 1.5

# How long a region button may take before its form opens; Discord gives three seconds in all.
FORM_WAIT = 2
# Each region's colour, and where a server's requests go: the channel, each region's helper role,
# and a role that may claim any region.
COLOURS = {region: colour for region, _, colour in store.REGIONS}
Place = collections.namedtuple("Place", "channel roles carry")
# The World Levels a request form offers: what is saved -> what the menu shows.
LEVELS = {f"{level}": f"World Level {level}" for level in range(10)}


def not_set_up():
    """Gives the reply for a server where co-op is off."""
    return texts.not_set_up(SlashCommand("co-op settings"))


def no_channel():
    """Gives the reply for a server whose co-op channel was deleted."""
    return f"{texts.NO_CHANNEL} {texts.new_channel(SlashCommand('co-op settings'))}"


def turn(client, key):
    """Gives the lock that lets one press at a time change a request or send a panel again."""
    locks = vars(client).setdefault("coop_turns", weakref.WeakValueDictionary())
    lock = locks.get(key)
    if lock is None:
        lock = locks[key] = asyncio.Lock()
    return lock


async def alone(client, key, work):
    """Runs work alone for a request or a channel, and gives up after HOLD seconds so a hung call cannot keep it locked."""
    async with turn(client, key):
        return await asyncio.wait_for(work(), HOLD)


def latest(client, message):
    """Gives a request as it is now: what this press saw, or what I wrote to it since if that is newer."""
    # Every change to a request is made here, so this needs no fetch and no Read Message History.
    kept = vars(client).setdefault("coop_requests", {}).get(message.id)
    if kept is None or kept.edited_at is None:
        return message
    seen = message.edited_at
    return kept if seen is None or kept.edited_at >= seen else message


async def write(client, message, **changes):
    """Edits a request and keeps the result for the presses that were made before it."""
    kept = vars(client).setdefault("coop_requests", {})
    kept[message.id] = await message.edit(**changes)
    while len(kept) > REMEMBERED:
        del kept[next(iter(kept))]


async def world_level(uid):
    """Gives a Genshin player's World Level from Enka, or None when Enka has none in time."""
    try:
        timeout = aiohttp.ClientTimeout(total=ENKA_WAIT)
        agent = {"User-Agent": "Mozilla/5.0"}
        async with aiohttp.ClientSession(timeout=timeout, headers=agent) as session:
            async with session.get(ENKA.format(uid)) as reply:
                reply.raise_for_status()
                found = await reply.json(content_type=None)
                return found["playerInfo"]["worldLevel"]
    except Exception as error:
        log.info("Enka gave no world level: %r", error)


async def apologise(interaction, error, what):
    """Logs a failed press or form and tells the member something went wrong."""
    log.error("co-op %s failed", what, exc_info=error)
    try:
        await say(interaction, WENT_WRONG)
    except discord.HTTPException:
        pass


async def tell_thread(interaction, request_id, text):
    """Says in a request's thread who joined or left; a thread that is gone is only logged."""
    try:
        thread = await interaction.guild.fetch_channel(request_id)
        await thread.send(text)
    except discord.HTTPException as error:
        log.info("co-op thread %s was not told: %r", request_id, error)


class Buttons(discord.ui.View):
    """Buttons that keep working after a restart; each is a label, a style, a custom ID and what a press does."""

    def __init__(self, *buttons):
        super().__init__(timeout=None)
        for label, style, custom_id, handler in buttons:
            button = discord.ui.Button(label=label, style=style, custom_id=custom_id)
            button.disabled = handler is None
            if handler:
                button.callback = handler
            self.add_item(button)

    async def on_error(self, interaction, error, item):
        await apologise(interaction, error, f"button {item.custom_id}")


class RequestForm(discord.ui.Modal):
    """The form a region button opens: the UID, the World Level, the runs and the request."""

    def __init__(self, region, uid="", level=""):
        super().__init__(title=f"{texts.FORM} - {region}", timeout=None)
        self.region = region
        short = functools.partial(discord.ui.TextInput, style=discord.TextStyle.short)
        self.uid = short(
            label="Your UID", placeholder=texts.UID_HINT, default=uid, max_length=10
        )
        self.level = panels.menu("Your World Level", LEVELS, level)
        self.runs = short(
            label="Number of Runs", placeholder=texts.RUNS_HINT, max_length=2
        )
        self.request = discord.ui.TextInput(
            label="Your Help Request",
            style=discord.TextStyle.long,
            placeholder=texts.REQUEST_HINT,
            max_length=REQUEST_LENGTH,
        )
        for box in (self.uid, self.level, self.runs, self.request):
            named = isinstance(box, discord.ui.Label)
            self.add_item(box if named else panels.Form.explained(box, ""))

    async def on_submit(self, interaction: discord.Interaction):
        await post(interaction, self)

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        await apologise(interaction, error, "request form")


def panel_view():
    """Gives the buttons of a request panel: one per region."""
    blurple = discord.ButtonStyle.blurple
    return Buttons(
        *(
            (region, blurple, f"{region.lower()}system", functools.partial(ask, region))
            for region in COLOURS
        )
    )


def request_view():
    """Gives the buttons under an open request."""
    style = discord.ButtonStyle
    return Buttons(
        (texts.CLAIM, style.green, "accepthelpsystem", claim),
        (texts.CLOSE, style.red, "closehelpsystem", close),
        (texts.COPY, style.grey, "copyrawuidsystem", copy),
    )


def unclaim_view():
    """Gives the Unclaim button a helper gets with their claim."""
    return Buttons((texts.UNCLAIM, discord.ButtonStyle.red, "unclaimsystem", unclaim))


def closed_view():
    """Gives the greyed-out button under a closed request."""
    return Buttons((texts.CLOSED, discord.ButtonStyle.grey, "closehelpsystem", None))


# What makes the views that must keep working after a restart.
VIEWS = (panel_view, request_view, unclaim_view)


async def place(interaction):
    """Gives the saved channel and helper roles of this server, or None with co-op off."""
    saved = await store.server(interaction.client.pool, interaction.guild.id)
    if saved is None:
        return None
    roles = {region: saved[column] for region, column, _ in store.REGIONS}
    return Place(saved["channel_id"], roles, CARRY.get(interaction.guild.id))


async def remembered(interaction):
    """Gives the UID a member used last and their World Level, each "" when not known."""
    saved = await store.uid(interaction.client.pool, interaction.user.id)
    if not (saved or "").isdecimal():
        return "", ""
    level = await world_level(int(saved))
    return str(int(saved)), "" if level is None else str(level)


async def before_form(interaction):
    """Gives whether co-op is set up here, and what the form starts with."""
    if await place(interaction) is None:
        return False, ("", "")
    return True, await remembered(interaction)


async def ask(region, interaction):
    """Opens the request form for a region, empty when what it starts with takes too long."""
    try:
        ready, filled = await asyncio.wait_for(before_form(interaction), FORM_WAIT)
    except asyncio.TimeoutError:
        ready, filled = True, ("", "")
    if not ready:
        return await say(interaction, not_set_up())
    await interaction.response.send_modal(RequestForm(region, *filled))


def request_embed(guild, form):
    """Gives the embed of a request from what the member typed."""
    title = texts.request_title(form.region)
    embed = discord.Embed(description=texts.steps(title), color=COLOURS[form.region])
    embed.add_field(name="UID", value=f"> {form.uid.value.strip()}")
    embed.add_field(name="World Level", value=f"> WL{panels.answer(form.level)}")
    embed.add_field(name="Runs", value=f"> {texts.runs(form.runs.value)}")
    embed.add_field(name="Request", value=f"> {form.request.value}", inline=False)
    embed.set_footer(text=guild.name, icon_url=guild.icon and guild.icon.url)
    embed.timestamp = datetime.datetime.now(datetime.timezone.utc)
    return embed


async def resend(interaction):
    """Sends a sticky panel again as it was, so it stays last; one that is gone is forgotten."""
    pool, channel = interaction.client.pool, interaction.channel
    old = await store.take_panel(pool, channel.id)
    if old is None:
        return
    panel = await channel.fetch_message(old)
    try:
        await panel.delete()
    except discord.HTTPException:
        pass
    new = await channel.send(panel.content, embeds=panel.embeds, view=panel_view())
    await store.stick_panel(pool, channel.id, new.id)


async def post(interaction, form):
    """Posts a member's request for its region's helpers, opens its thread and sends the panel again."""
    await interaction.response.defer(ephemeral=True, thinking=True)
    member, client = interaction.user, interaction.client
    uid = form.uid.value.strip()
    if uid:
        await store.save_uid(client.pool, member.id, uid)
    found = await place(interaction)
    if found is None:
        return await say(interaction, not_set_up())
    channel = client.get_channel(found.channel)
    if channel is None:
        return await say(interaction, no_channel())
    hello, role = random.choice(HELLOS), found.roles[form.region]
    try:
        posted = await channel.send(
            content=texts.asking(hello, member, role),
            embed=request_embed(interaction.guild, form),
            view=request_view(),
        )
    except discord.HTTPException as error:
        what = "send messages in the co-op channel"
        return await say(interaction, trouble(error, what))
    await say(interaction, texts.sent(posted.jump_url))
    client.dispatch("usage", "coop", "request", interaction.guild_id, member.id)
    name = f"{member.name} - {texts.request_title(form.region)}"
    try:
        await posted.create_thread(name=name, auto_archive_duration=1440)
    except discord.HTTPException as error:
        log.warning("co-op thread was not opened", exc_info=error)
    try:
        await alone(client, interaction.channel.id, lambda: resend(interaction))
    except Exception as error:
        log.warning("co-op panel was not sent again", exc_info=error)


async def claim_refusal(interaction, message):
    """Gives why this member cannot claim a request, with the Unclaim button when they hold it already, or None."""
    member, description = interaction.user, message.embeds[0].description
    if not texts.is_open(message.content):
        return texts.ALREADY_CLOSED, None
    if texts.requester(message.content) == member.id:
        return texts.OWN_REQUEST, None
    if texts.holds(description, member):
        return texts.already_claimed(message.id), unclaim_view()
    if description.count("Claimed by") >= HELPERS:
        return texts.FULL, None
    found = await place(interaction)
    if found is None:
        return not_set_up(), None
    region = next(
        (role for name, role in found.roles.items() if name in description), None
    )
    if not {region, found.carry} & {role.id for role in member.roles}:
        return texts.NO_ROLE, None


async def claim(interaction):
    """Adds a helper to a request, once however many presses arrive together."""
    await interaction.response.defer(ephemeral=True, thinking=True)
    client, request_id = interaction.client, interaction.message.id

    async def add():
        """Adds the claim line; gives True once it is there."""
        message = latest(client, interaction.message)
        refusal = await claim_refusal(interaction, message)
        if refusal:
            text, view = refusal
            return await say(interaction, text, **({"view": view} if view else {}))
        embed = message.embeds[0].copy()
        embed.description = texts.claim_line(interaction.user) + embed.description
        try:
            await write(client, message, embed=embed)
        except discord.NotFound:
            return await say(interaction, texts.GONE)
        return True

    if await alone(client, request_id, add):
        await tell_thread(interaction, request_id, texts.joined(interaction.user))
        await say(interaction, texts.claimed(request_id), view=unclaim_view())


async def unclaim(interaction):
    """Takes a helper off a request, once, and takes the Unclaim button away."""
    await interaction.response.defer()
    client = interaction.client
    request_id = texts.request_id(interaction.message.content)

    async def show(text):
        await interaction.edit_original_response(content=text, view=None)

    async def remove():
        """Removes the claim line; gives True once it is gone."""
        try:
            message = vars(client).get("coop_requests", {}).get(request_id)
            message = message or await interaction.channel.fetch_message(request_id)
            embed = message.embeds[0].copy()
            description = texts.without_claim(embed.description, interaction.user)
            if description is None:
                shown = await interaction.original_response()
                if shown.content != texts.UNCLAIMED:
                    await show(texts.NOT_CLAIMED)
                return False
            embed.description = description
            await write(client, message, embed=embed)
        except discord.NotFound:
            return await show(texts.GONE)
        await show(texts.UNCLAIMED)
        return True

    if await alone(client, request_id, remove):
        await tell_thread(interaction, request_id, texts.left(interaction.user))


async def close(interaction):
    """Closes a request for the member who made it or an admin."""
    member, pressed = interaction.user, interaction.message
    if not (
        texts.requester(pressed.content) == member.id
        or member.guild_permissions.administrator
    ):
        return await say(interaction, texts.NOT_REQUESTER)
    await interaction.response.defer()
    client = interaction.client

    async def shut():
        """Changes the line above the request and its buttons, if it is still open."""
        message = latest(client, pressed)
        if texts.is_open(message.content):
            closed = texts.closed(message.content)
            try:
                await write(client, message, content=closed, view=closed_view())
            except discord.NotFound:
                pass

    await alone(client, pressed.id, shut)


async def copy(interaction):
    """Gives the member the request's UID alone, so it can be copied on a phone."""
    await say(interaction, texts.uid_in(interaction.message))


SENT = (
    f"{YES} Co-op panel sent.{{}} Wrong channel? Delete the panel and run "
    f"{{}} in the right one.{{}}"
)
STICKY = " It will stay the last message in this channel."
NEEDS_TEXT = (
    f"{NO} Give the panel a title or a description to use the images, the footer "
    "and the time."
)


def new_panel(guild):
    """Gives the message a new request panel starts as: no color, and the server icon beside the footer once it has text."""
    message = designer.blank()
    designer.set_part(message, "color", None)
    designer.set_part(message, "footer_icon", guild.icon.url if guild.icon else "")
    return message


async def stick(pool, channel, message):
    """Makes a message the channel's sticky panel, deleting the one before it."""
    try:
        old = await store.take_panel(pool, channel.id)
        if old is not None:
            await (await channel.fetch_message(old)).delete()
    except Exception:
        pass
    await store.stick_panel(pool, channel.id, message.id)


async def design_panel(interaction, sticky):
    """Opens the designer on a new request panel, which Save sends to the channel."""
    pool, channel, sent = interaction.client.pool, interaction.channel, []

    async def post(press, message):
        """Sends the panel, or gives the sentence saying why it cannot be sent."""
        data = message["embed_data"]
        extras = (data["thumbnail"], data["image"], data["timestamp"])
        if not (data["title"] or data["description"]) and (
            any(extras) or data["footer"]["text"]
        ):
            return NEEDS_TEXT
        try:
            posted = await channel.send(
                **designer.COOP_PANEL.dump(message), view=panel_view()
            )
        except discord.HTTPException as error:
            return trouble(error, "send messages in this channel")
        if sticky:
            await stick(pool, channel, posted)
        sent.append(posted)

    async def done(press):
        """Says the panel was sent, or that nothing was."""
        if not sent:
            return await say(press, CANCELLED)
        off = await store.server(pool, interaction.guild.id) is None
        hint = (
            f" Co-op is off, so turn it on with {SlashCommand('co-op settings')} first."
            if off
            else ""
        )
        text = SENT.format(STICKY if sticky else "", SlashCommand("co-op panel"), hint)
        await say(press, text)

    await designer.open(
        interaction,
        new_panel(interaction.guild),
        save=post,
        done=done,
        parts=designer.COOP_PANEL.parts,
        title="Co-op Panel",
        empty_ok=True,
    )


@app_commands.guild_only()
class CoOp(commands.GroupCog, name="co-op"):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        super().__init__()

    async def cog_load(self):
        await store.create(self.bot.pool)

    @app_commands.command(
        name="settings",
        description="Set up and manage co-op requests and reputation in this server",
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def coop_settings(self, interaction: discord.Interaction) -> None:
        """Opens the settings panel."""
        await coOpSettings.CoOpPanel.open(interaction)

    @coop_settings.error
    async def coop_settings_error(
        self, interaction: discord.Interaction, error: Exception
    ):
        await failed(interaction, error)

    @app_commands.command(
        name="panel",
        description="Design a co-op request panel and send it to this channel",
    )
    @app_commands.describe(
        is_sticky_panel="Keep the panel as the last message in this channel",
    )
    @app_commands.checks.bot_has_permissions(
        create_public_threads=True, send_messages_in_threads=True
    )
    @app_commands.checks.has_permissions(manage_messages=True, manage_guild=True)
    async def coop_panel(
        self, interaction: discord.Interaction, is_sticky_panel: bool
    ) -> None:
        """Opens the designer on a new request panel."""
        await design_panel(interaction, is_sticky_panel)

    @coop_panel.error
    async def coop_panel_error(
        self, interaction: discord.Interaction, error: Exception
    ):
        await failed(interaction, error)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(CoOp(bot))
