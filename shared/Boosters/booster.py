"""Booster roles: the thank-you message, custom roles and auto responses of server boosters."""

import asyncio
import contextlib
import functools
import io
import logging
import re
import time

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks
from discord.ui import Button, Modal, TextInput, View
from firebase_admin import db

from ..Utility import designer, panels
from ..Utility.replies import NO, YES, confirm, failed, say, switch_off, trouble

ROOT = "Booster Role"
# Fischl's channel for files that need a lasting link; other bots cannot see it.
MEDIA_CHANNEL = 1026968305208131645
# This server lets every member use the booster commands, with its own base role.
OPEN_SERVER = 783528750474199041
OPEN_SERVER_BASE_ROLE = 1377445878876471447
# Discord's answers for a member who left and for a deleted account.
GONE_CODES = (10007, 10013)
CACHE_SECONDS = 300
PANEL_TIMEOUT = 180
SWEEP_MINUTES = 60
SWEEP_DELAY = 300
MEDIA_HEIGHT = 150
RESPONSE_LENGTH = 300
BROWSER = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko)"
    " Chrome/114.0.0.0 Safari/537.36"
)
PLACEHOLDERS = {
    "{mention}": "mentions the booster",
    "{server}": "is the server's name",
    "{user}": "is the booster's username",
    "{boost}": "is the number of boosts the server has",
}
# The settings that hold a channel, and what I need in each to use it.
CHANNEL_KINDS = (discord.ChannelType.text, discord.ChannelType.news)
READS = ("view_channel",)
POSTS = ("view_channel", "send_messages", "embed_links")
NOT_ENABLED = (
    f"{NO} Booster roles aren't set up in this server yet. An admin can turn them on"
    " with `/boosterrole settings`."
)
NOT_BOOSTING = f"{NO} You need to be boosting this server to use this."
NO_LOG = (
    f"{NO} The staff channel for booster requests isn't set. Ask an admin to pick"
    " one with `/boosterrole settings`."
)
LOG_GONE = (
    f"{NO} The staff channel for booster requests no longer exists. Ask an admin to"
    " pick another one with `/boosterrole settings`."
)
EXPIRED_LINK = (
    f"{NO} I couldn't open a link in your response. Discord file links expire after"
    " 24 hours, so upload the file somewhere else and use that link."
)
NO_BOOSTER_ROLE = (
    f"{NO} This server doesn't have a booster role yet. Discord creates it the first"
    " time the server is boosted, so turn this on after that."
)
NEEDS_MANAGE_ROLES = f"{NO} I need the **Manage Roles** permission to do this."
ROLE_TOO_HIGH = (
    f"{NO} I can't create roles above {{}} because it is not below my highest role."
    " Move my role above it in the server's role list."
)
TURNED_OFF_MEANWHILE = (
    f"{NO} Booster roles were turned off in the meantime, so the message was not"
    " saved."
)
ABOVE_BASE_ROLE = "Make sure my role is above {}."

log = logging.getLogger(__name__)
# Every server's settings and when they were read; messages that mention someone ask for them.
cache = {"at": None, "servers": {}, "writes": 0}
refreshing = asyncio.Lock()
# Request messages a staff member is answering right now, against a double press.
handling = set()


async def read(path: str = ""):
    """Gives what Firebase holds under the booster settings, without pausing the bot."""
    return await asyncio.to_thread(db.reference(f"{ROOT}/{path}".rstrip("/")).get)


async def write(path: str, value) -> None:
    """Saves a value under the booster settings and forgets the kept copy."""
    await asyncio.to_thread(db.reference(f"{ROOT}/{path}").set, value)
    forget()


async def merge(path: str, values: dict) -> None:
    """Saves some keys under the booster settings, leaving the others."""
    await asyncio.to_thread(db.reference(f"{ROOT}/{path}").update, values)
    forget()


async def remove(path: str) -> None:
    """Deletes a path under the booster settings and forgets the kept copy."""
    await asyncio.to_thread(db.reference(f"{ROOT}/{path}").delete)
    forget()


def forget() -> None:
    """Drops the kept settings, also for a read that is under way."""
    cache["at"] = None
    cache["writes"] += 1


async def servers(fresh: bool = False) -> dict:
    """Gives every server's settings, read at most every few minutes."""
    async with refreshing:
        stale = cache["at"] is None or time.monotonic() - cache["at"] > CACHE_SECONDS
        if fresh or stale:
            writes = cache["writes"]
            cache["servers"] = await read() or {}
            cache["at"] = time.monotonic() if writes == cache["writes"] else None
    return cache["servers"]


def parse_color(text: str) -> discord.Color:
    """Gives the colour of a 3 or 6 digit hex code, or pink."""
    code = (text or "").lstrip("#").lower()
    if len(code) in (3, 6) and all(digit in "0123456789abcdef" for digit in code):
        if len(code) == 3:
            code = "".join(digit * 2 for digit in code)
        return discord.Color(int(code, 16))
    return discord.Color.pink()


def script(string: str, user, guild) -> str:
    """Fills the variables of a thank-you text."""
    return (
        string.replace("{mention}", user.mention)
        .replace("{server}", guild.name)
        .replace("{user}", user.name)
        .replace("{boost}", str(guild.premium_subscription_count))
    )


def resized(content: bytes, max_height: int) -> io.BytesIO:
    """Gives an image or GIF shrunk to a height, as a PNG or GIF."""
    from PIL import Image, ImageSequence

    def shrunk(picture):
        width, height = picture.size
        new_height = min(height, max_height)
        return picture.resize(
            (int((new_height / height) * width), new_height), Image.LANCZOS
        )

    out = io.BytesIO()
    with Image.open(io.BytesIO(content)) as image:
        if image.format == "GIF":
            frames = [frame.copy() for frame in ImageSequence.Iterator(image)]
            durations = [frame.info.get("duration", 100) for frame in frames]
            frames = [shrunk(frame) for frame in frames]
            frames[0].save(
                out,
                format="GIF",
                save_all=True,
                append_images=frames[1:],
                duration=durations,
                loop=0,
            )
        else:
            shrunk(image).save(out, format="PNG")
    out.seek(0)
    return out


async def rehosted(client, text: str):
    """Gives a response with its image links moved to lasting ones, or None when a link is dead."""
    channel = client.get_channel(MEDIA_CHANNEL)
    async with aiohttp.ClientSession(headers={"User-Agent": BROWSER}) as session:
        for url in re.findall(r"https?://[^\s]+", text):
            try:
                async with session.get(url) as response:
                    if response.status != 200:
                        return None
                    kind = response.headers.get("Content-Type", "")
                    if not kind.startswith("image/") or not channel:
                        continue
                    data = await response.read()
                media = await asyncio.to_thread(resized, data, MEDIA_HEIGHT)
                name = "response_media.gif" if "gif" in kind else "response_media.png"
                posted = await channel.send(file=discord.File(media, filename=name))
                text = text.replace(url, posted.attachments[0].url)
            except Exception:
                continue
    return text


async def member_of(guild, user_id: int):
    """Gives a member of a server, or None when they left."""
    try:
        return await guild.fetch_member(user_id)
    except discord.NotFound as error:
        if error.code not in GONE_CODES:
            raise
    return None


async def tell(member, text: str) -> None:
    """Sends a member a DM, when they take DMs."""
    with contextlib.suppress(discord.HTTPException):
        await member.send(text)


async def log_action(guild, config: dict, content: str, title: str) -> None:
    """Posts an entry in a server's booster log channel."""
    channel = guild.get_channel((config or {}).get("log") or 0)
    if channel:
        embed = discord.Embed(
            title=title, description=content, color=discord.Color.blue()
        )
        with contextlib.suppress(discord.HTTPException):
            await channel.send(embed=embed)


def request_of(interaction: discord.Interaction):
    """Gives the request embed under a pressed button, with its server and member IDs."""
    embed = interaction.message.embeds[0]
    server, member = embed.footer.text.split("|")
    return embed, int(server.split(":")[1]), int(member.split(":")[1])


def field(embed: discord.Embed, name: str):
    """Gives the value of an embed's field, or None."""
    return next((item.value for item in embed.fields if item.name == name), None)


async def claim(interaction: discord.Interaction) -> bool:
    """Marks a request as being answered; False when someone already is."""
    if interaction.message.id in handling:
        await interaction.response.send_message(
            f"{NO} Someone is already handling this request.", ephemeral=True
        )
        return False
    handling.add(interaction.message.id)
    try:
        await interaction.response.defer(ephemeral=True)
    except BaseException:
        handling.discard(interaction.message.id)
        raise
    return True


async def close_request(interaction, embed, title: str, color) -> None:
    """Marks a request message as answered and removes its buttons."""
    embed.title, embed.color = title, color
    await interaction.message.edit(embed=embed, view=None)


def icon_fields(embed: discord.Embed, icon_url) -> None:
    """Adds a role request's icon to an embed."""
    if icon_url:
        embed.add_field(name="Icon", value=f"[View Icon]({icon_url})", inline=False)
        embed.set_thumbnail(url=icon_url)
    else:
        embed.add_field(name="Icon", value="None", inline=False)


def is_booster(member) -> bool:
    """Tells whether a member may use the booster commands in their server."""
    return bool(member.premium_since) or member.guild.id == OPEN_SERVER


class AutoResponseSetupModal(Modal, title="Auto Response Setup"):
    """Asks a booster for their auto response."""

    response = TextInput(
        label="Response",
        style=discord.TextStyle.paragraph,
        placeholder="Text, an image link or a GIF link",
        required=True,
        max_length=RESPONSE_LENGTH,
    )

    def __init__(self, panel):
        super().__init__()
        self.panel = panel

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        await self.panel.submit(interaction, self.response.value)

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        """Tells the member the form failed and keeps the details in the log."""
        await failed(interaction, error)


class AutoResponseApprovalView(View):
    """The staff buttons under an auto response request."""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Approve",
        style=discord.ButtonStyle.green,
        custom_id="approveAutoResponse",
    )
    async def approve(self, interaction: discord.Interaction, button: Button):
        if not await claim(interaction):
            return
        try:
            embed, guild_id, user_id = request_of(interaction)
            config = await read(str(guild_id)) or {}
            if not config.get("log"):
                missing = NO_LOG if "base_role" in config else NOT_ENABLED
                return await interaction.followup.send(missing, ephemeral=True)
            await remove(f"{guild_id}/pending_autoresponses/{user_id}")
            await write(
                f"{guild_id}/autoresponses/{user_id}",
                {"response": field(embed, "Response")},
            )
            await close_request(
                interaction,
                embed,
                f"{YES} Auto Response Approved",
                discord.Color.green(),
            )
            guild = interaction.client.get_guild(guild_id)
            booster = guild and await member_of(guild, user_id)
            if booster:
                await tell(
                    booster,
                    f"{YES} Your auto response in **{guild.name}** was approved.\n"
                    "You can view or reset it with `/boosterrole autoresponse`.",
                )
            await interaction.followup.send(
                f"{YES} Auto response approved.", ephemeral=True
            )
        finally:
            handling.discard(interaction.message.id)

    @discord.ui.button(
        label="Reject", style=discord.ButtonStyle.red, custom_id="rejectAutoResponse"
    )
    async def reject(self, interaction: discord.Interaction, button: Button):
        if not await claim(interaction):
            return
        try:
            embed, guild_id, user_id = request_of(interaction)
            await remove(f"{guild_id}/pending_autoresponses/{user_id}")
            await close_request(
                interaction, embed, f"{NO} Auto Response Rejected", discord.Color.red()
            )
            guild = interaction.client.get_guild(guild_id)
            booster = guild and await member_of(guild, user_id)
            if booster:
                await tell(
                    booster,
                    f"{NO} Your auto response in **{guild.name}** was not approved by"
                    " staff.\nYou can submit a new one with `/boosterrole"
                    " autoresponse`.",
                )
            await interaction.followup.send(
                f"{YES} Auto response rejected.", ephemeral=True
            )
        finally:
            handling.discard(interaction.message.id)


class AutoResponsePanelView(View):
    """A booster's own auto response: its state, with Setup and Reset."""

    def __init__(self, user_id: int, status: str, config=None):
        super().__init__(timeout=PANEL_TIMEOUT)
        self.user_id = user_id
        self.status = status  # "not_set", "pending" or "active"
        self.config = config or {}
        self.message = None
        self.update_button_states()

    def update_button_states(self) -> None:
        """Enables Setup with nothing set and Reset with an active response."""
        self.setup_button.disabled = self.status != "not_set"
        self.reset_button.disabled = self.status != "active"

    def create_embed(self) -> discord.Embed:
        """Gives the panel for the current state."""
        embed = discord.Embed(
            title="🎭 Auto Response",
            description=(
                "Set a response I send whenever someone mentions you, for as long as"
                " you boost this server. It can be text, an image link or a GIF"
                " link.\n\nStaff approve every response before it goes live."
            ),
            color=discord.Color.blue(),
        )
        status = {
            "not_set": f"{NO} Not set up",
            "pending": "⏳ Pending approval",
            "active": f"{YES} Active",
        }[self.status]
        embed.add_field(name="Current Status", value=status, inline=False)
        if self.status != "not_set":
            embed.add_field(
                name="Response Preview", value=self.config["response"], inline=False
            )
        if self.status == "pending":
            embed.add_field(
                name="Note",
                value=(
                    "Staff are reviewing your response. You can change it once they"
                    " answer."
                ),
                inline=False,
            )
        embed.set_footer(text="The buttons turn off after 3 minutes.")
        return embed

    async def redraw(self, status: str, config: dict) -> None:
        """Shows the panel in a new state."""
        self.status, self.config = status, config
        self.update_button_states()
        await self.message.edit(embed=self.create_embed(), view=self)

    async def submit(self, interaction: discord.Interaction, text: str) -> None:
        """Sends a booster's response to the staff for approval."""
        response = await rehosted(interaction.client, text)
        if response is None:
            return await interaction.followup.send(EXPIRED_LINK, ephemeral=True)
        guild, booster = interaction.guild, interaction.user
        config = await read(str(guild.id)) or {}
        if not config.get("log"):
            return await interaction.followup.send(NO_LOG, ephemeral=True)
        log_channel = guild.get_channel(config["log"])
        if not log_channel:
            return await interaction.followup.send(LOG_GONE, ephemeral=True)
        pending = {"response": response}
        await write(f"{guild.id}/pending_autoresponses/{booster.id}", pending)
        await self.redraw("pending", pending)
        embed = discord.Embed(
            title="⏳ Auto Response Pending Approval",
            description=f"Booster: {booster.mention} (`{booster.id}`)",
            color=discord.Color.orange(),
        )
        embed.add_field(name="Trigger Phrase", value="Mention Only", inline=False)
        embed.add_field(name="Response", value=response, inline=False)
        embed.set_footer(text=f"Server ID: {guild.id} | Member ID: {booster.id}")
        await log_channel.send(embed=embed, view=AutoResponseApprovalView())
        await interaction.followup.send(
            f"{YES} Auto response sent to staff for approval.", ephemeral=True
        )

    @discord.ui.button(label="Set Up", style=discord.ButtonStyle.green)
    async def setup_button(self, interaction: discord.Interaction, button: Button):
        await interaction.response.send_modal(AutoResponseSetupModal(self))

    @discord.ui.button(label="Reset", style=discord.ButtonStyle.red)
    async def reset_button(self, interaction: discord.Interaction, button: Button):
        press = await confirm(
            interaction,
            "Reset your auto response? Your saved response will be removed.",
            "Reset",
        )
        if not press:
            return
        guild_id = interaction.guild.id
        await remove(f"{guild_id}/autoresponses/{self.user_id}")
        await remove(f"{guild_id}/pending_autoresponses/{self.user_id}")
        await press.response.edit_message(
            content=f"{YES} Auto response reset.", view=None
        )
        with contextlib.suppress(discord.HTTPException):
            await self.redraw("not_set", {})

    async def on_timeout(self) -> None:
        """Greys out the buttons in place, so the panel stays readable."""
        switch_off(self)
        with contextlib.suppress(discord.HTTPException, AttributeError):
            await self.message.edit(view=self)


def pending_embed(pending: dict) -> discord.Embed:
    """Gives the notice for a booster whose role request is still waiting."""
    embed = discord.Embed(
        title="⏳ Pending Role Request",
        description=(
            "You already have a pending role request. Please wait for staff approval."
        ),
        color=discord.Color.orange(),
    )
    embed.add_field(name="Name", value=pending.get("name", "Not set"), inline=False)
    embed.add_field(name="Color", value=pending.get("color", "Not set"), inline=False)
    icon_fields(embed, pending.get("icon_url"))
    return embed


async def set_icon(role: discord.Role, icon_url: str) -> None:
    """Gives a role its icon from a link, when that works."""
    with contextlib.suppress(Exception):
        async with aiohttp.ClientSession() as session, session.get(icon_url) as resp:
            if resp.status == 200:
                await role.edit(display_icon=await resp.read())


class RoleApprovalView(View):
    """The staff buttons under a custom role request."""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Approve", style=discord.ButtonStyle.green, custom_id="approveRole"
    )
    async def approve(self, interaction: discord.Interaction, button: Button):
        if not await claim(interaction):
            return
        try:
            await self.create_role(interaction)
        finally:
            handling.discard(interaction.message.id)

    async def create_role(self, interaction: discord.Interaction):
        """Creates the requested role above the base role and gives it to the booster."""
        embed, guild_id, user_id = request_of(interaction)
        name, color = field(embed, "Name"), field(embed, "Color")
        icon = re.search(r"\[View Icon\]\((.*?)\)", field(embed, "Icon") or "")

        def answer(text):
            return interaction.followup.send(text, ephemeral=True)

        guild = interaction.client.get_guild(guild_id)
        if not guild:
            return await answer(f"{NO} I'm no longer in that server.")
        booster = await member_of(guild, user_id)
        if not booster:
            return await answer(f"{NO} That member has left the server.")
        config = await read(str(guild_id)) or {}
        if not config.get("base_role"):
            return await answer(NOT_ENABLED)
        base_role = guild.get_role(config["base_role"])
        if not base_role:
            return await answer(
                f"{NO} The role that custom roles go above no longer exists. Pick"
                " another one with `/boosterrole settings`."
            )
        try:
            role = await guild.create_role(name=name, color=parse_color(color))
            if icon:
                await set_icon(role, icon.group(1))
            await guild.edit_role_positions(positions={role: base_role.position + 1})
            await booster.add_roles(role)
            await merge(f"{guild_id}/roles", {str(user_id): role.id})
            await remove(f"{guild_id}/pending_roles/{user_id}")
            await close_request(
                interaction,
                embed,
                f"{YES} Role Request Approved",
                discord.Color.green(),
            )
            await tell(
                booster,
                f"{YES} Your custom booster role in **{guild.name}** was"
                f" approved.\n- **Name:** {name}\n- **Color:** `{color}`",
            )
            await answer(f"{YES} Role request approved and the role was created.")
        except discord.Forbidden:
            await answer(
                f"{NO} I don't have permission to create that role."
                f" {ABOVE_BASE_ROLE.format(base_role.mention)}"
            )
        except Exception as error:
            await answer(trouble(error, "create that role"))

    @discord.ui.button(
        label="Reject", style=discord.ButtonStyle.red, custom_id="rejectRole"
    )
    async def reject(self, interaction: discord.Interaction, button: Button):
        if not await claim(interaction):
            return
        try:
            embed, guild_id, user_id = request_of(interaction)
            await remove(f"{guild_id}/pending_roles/{user_id}")
            await close_request(
                interaction, embed, f"{NO} Role Request Rejected", discord.Color.red()
            )
            guild = interaction.client.get_guild(guild_id)
            booster = guild and await member_of(guild, user_id)
            if booster:
                await tell(
                    booster,
                    f"{NO} Your custom booster role request in **{guild.name}** was"
                    " not approved by staff.\nYou can submit a new one with"
                    " `/boosterrole create`.",
                )
            await interaction.followup.send(
                f"{YES} Role request rejected.", ephemeral=True
            )
        finally:
            handling.discard(interaction.message.id)


def count(number: int, noun: str) -> str:
    """Gives "1 role" or "3 roles"."""
    return f"{number} {noun}" if number == 1 else f"{number} {noun}s"


def listing(lines: list, limit: int = 4000) -> str:
    """Gives lines as one text short enough for an embed, saying how many were left out."""
    shown, used = [], 0
    for line in lines:
        used += len(line) + 1
        if used > limit:
            break
        shown.append(line)
    if len(shown) < len(lines):
        shown.append(f"And {len(lines) - len(shown)} more.")
    return "\n".join(shown)


BELOW = (
    "My highest role is not above this one, so I can't create custom roles. Move my"
    " role above it."
)


class BoosterPanel(panels.Panel):
    """The /boosterrole settings panel."""

    title = "Booster Roles"
    emoji = "💎"
    intro = (
        "I thank members who boost the server. Boosters can ask for a role of their"
        " own and for an auto response, and staff approve every request."
    )

    async def load(self):
        """Reads the server's booster record; it is on once it names the role custom roles go above."""
        self.config = await read(str(self.guild.id)) or {}
        self.on = "base_role" in self.config

    def settings(self):
        """Lists the role, the three channels, the message, the custom roles and the auto responses."""
        config = self.config
        if not self.on:
            kept = self.kept()
            return [panels.Setting("Kept From Before", kept)] if kept else []
        return [
            panels.Setting(
                "Custom Roles Go Above",
                self.anchor(),
                self.role_select(
                    self.set_base,
                    config["base_role"],
                    assignable=False,
                    clearable=False,
                    placeholder="Select the role custom roles go above",
                ),
            ),
            *([panels.Note(BELOW)] if self.below() else []),
            panels.Heading("Channels"),
            self.channel_line(
                "Discord's Boost Messages",
                "system_channel",
                "Where Discord posts its own boost messages",
                READS,
            ),
            self.channel_line(
                "Thank-You", "channel", "Where I post the thank-you message", POSTS
            ),
            self.channel_line(
                "Staff", "log", "Where staff approve requests and read the log", POSTS
            ),
            panels.Heading("Thank-You and Requests"),
            panels.Setting(
                "Thank-You Message",
                "Written" if config.get("embed") else "Not set",
                self.button("Edit Message", self.edit_message),
            ),
            panels.Setting(
                "Custom Roles",
                self.tally("roles", "role", "pending_roles"),
                self.button("View Roles", self.view_roles),
            ),
            panels.Setting(
                "Auto Responses",
                self.tally("autoresponses", "response", "pending_autoresponses"),
                self.button("View Responses", self.view_responses),
            ),
        ]

    def below(self) -> bool:
        """Says whether the role custom roles go above is not under my highest role, so none can be created."""
        role = self.guild.get_role(self.config["base_role"])
        return bool(role) and role >= self.guild.me.top_role

    def anchor(self) -> str:
        """Gives the role custom roles are created above, or says it was deleted."""
        role = self.guild.get_role(self.config["base_role"])
        return role.mention if role else "The role was deleted. Pick another one."

    def channel_line(self, name: str, key: str, hint: str, needs) -> panels.Setting:
        """Gives the line of one channel setting with its select, which says what the channel is for."""
        channel_id = self.config.get(key)
        if not channel_id:
            value = "Not set"
        elif self.guild.get_channel(channel_id):
            value = f"<#{channel_id}>"
        else:
            value = "The channel was deleted. Pick another one."
        select = self.channel_select(
            functools.partial(self.set_channel, key),
            channel_id,
            needs=needs,
            types=CHANNEL_KINDS,
            placeholder=hint,
        )
        return panels.Setting(name, value, select)

    def tally(self, key: str, noun: str, pending: str) -> str:
        """Gives how many entries a list holds and how many requests wait for staff."""
        have, waiting = self.config.get(key) or {}, self.config.get(pending) or {}
        if not have and not waiting:
            return "None yet"
        return f"{count(len(have), noun)}, {count(len(waiting), 'request')} waiting"

    def kept(self) -> str:
        """Names what a record without its role still holds, which Turn On brings back."""
        config = self.config
        channels = sum(
            1 for key in ("system_channel", "channel", "log") if key in config
        )
        counted = (
            (channels, "channel"),
            (len(config.get("roles") or {}), "custom role"),
            (len(config.get("autoresponses") or {}), "auto response"),
            (
                len(config.get("pending_roles") or {})
                + len(config.get("pending_autoresponses") or {}),
                "pending request",
            ),
        )
        found = ["The thank-you message"] if config.get("embed") else []
        found += [count(number, noun) for number, noun in counted if number]
        return f"{', '.join(found)}. Turn on to use them again." if found else ""

    def off_warning(self):
        """Names what turning off deletes."""
        roles = count(len(self.config.get("roles") or {}), "custom booster role")
        return (
            f"Turn off booster roles? This deletes {roles} from the server, every"
            " auto response and pending request, and this server's booster"
            " settings with the thank-you message. This cannot be undone."
        )

    async def turn_on(self, interaction):
        """Starts the server with custom roles going above its booster role."""
        guild = self.guild
        if not guild.me.guild_permissions.manage_roles:
            return await say(interaction, NEEDS_MANAGE_ROLES)
        role = guild.premium_subscriber_role
        if guild.id == OPEN_SERVER:
            role = guild.get_role(OPEN_SERVER_BASE_ROLE)
        if not role:
            return await say(interaction, NO_BOOSTER_ROLE)
        await merge(str(guild.id), {"base_role": role.id})

    async def ask_off(self, interaction):
        """Asks before turning off, when I can delete the custom roles at all."""
        if not self.guild.me.guild_permissions.manage_roles:
            return await say(interaction, NEEDS_MANAGE_ROLES)
        await super().ask_off(interaction)

    async def turn_off(self, interaction):
        """Deletes every custom role and the server's booster record, and logs each step."""
        guild = self.guild
        config = await read(str(guild.id)) or {}
        deleted, kept = 0, []
        for role_id in (config.get("roles") or {}).values():
            role = guild.get_role(role_id)
            if not role:
                continue
            try:
                await role.delete()
                deleted += 1
                entry = (
                    f"🗑️ Deleted role `{role.name}` (ID: `{role.id}`) while turning"
                    " off booster roles.",
                    "Role Deleted",
                )
            except Exception:
                kept.append(f"<@&{role.id}>")
                log.exception(
                    "Could not delete booster role %s in %s", role_id, guild.id
                )
                entry = (
                    f"⚠️ Could not delete role `{role.name}` (ID: `{role.id}`)."
                    " Delete it by hand.",
                    "Role Not Deleted",
                )
            await log_action(guild, config, *entry)
        await log_action(
            guild,
            config,
            f"### 🚫 Booster roles turned off by {interaction.user.mention}\n"
            f"- Deleted roles: `{deleted}`\n"
            f"- Roles I couldn't delete: `{len(kept)}`\n"
            f"- Removed `{len(config.get('autoresponses') or {})}` auto responses\n"
            f"- Removed `{len(config.get('pending_autoresponses') or {})}` pending"
            " auto responses\n"
            f"- Removed `{len(config.get('pending_roles') or {})}` pending role"
            " requests\n"
            "- Settings deleted",
            "Booster Roles Turned Off",
        )
        await remove(str(guild.id))
        if kept:
            await say(
                interaction,
                f"{NO} I couldn't delete {count(len(kept), 'custom role')}, so delete"
                f" them by hand.\n{listing(kept, 1500)}",
            )

    async def store(self, values: dict) -> None:
        """Saves settings, unless booster roles were turned off in the meantime."""
        if await read(f"{self.guild.id}/base_role") is not None:
            await merge(str(self.guild.id), values)

    async def set_base(self, interaction, role):
        """Saves the role custom roles are created above, when I can create roles there."""
        if role is None:
            return
        if role >= self.guild.me.top_role:
            return await say(interaction, ROLE_TOO_HIGH.format(role.mention))
        await self.store({"base_role": role.id})

    async def set_channel(self, key: str, interaction, channel):
        """Saves a picked channel, or none when the select was cleared."""
        await self.store({key: channel and channel.id})

    async def edit_message(self, interaction):
        """Opens the designer on the thank-you message."""
        record, guild = self.config.get("embed"), self.guild

        async def save(press, message):
            if await read(f"{guild.id}/base_role") is None:
                return TURNED_OFF_MEANWHILE
            dumped = designer.BOOSTER_THANKS.dump(message, record)
            await write(f"{guild.id}/embed", dumped)

        await designer.open(
            interaction,
            designer.BOOSTER_THANKS.load(record),
            save=save,
            done=self.refresh,
            parts=designer.BOOSTER_THANKS.parts,
            title="Thank-You Message",
            placeholders=PLACEHOLDERS,
            fill=lambda text: script(text, interaction.user, guild),
        )

    async def view_roles(self, interaction):
        """Lists who has a custom role and who waits for one."""
        roles = self.config.get("roles") or {}
        waiting = self.config.get("pending_roles") or {}
        if not roles and not waiting:
            return await say(interaction, f"{NO} No one has a custom booster role yet.")
        lines = [f"<@{user}> has <@&{role}>" for user, role in roles.items()]
        for user, asked in waiting.items():
            name = discord.utils.escape_markdown(f"{(asked or {}).get('name', '')}")
            lines.append(f"<@{user}> asked for **{name}** and waits for staff")
        embed = discord.Embed(
            title="Custom Booster Roles",
            description=listing(lines),
            color=discord.Color.blue(),
        )
        await say(interaction, embed=embed)

    async def view_responses(self, interaction):
        """Lists the active auto responses and the ones waiting for staff."""
        active = self.config.get("autoresponses") or {}
        waiting = self.config.get("pending_autoresponses") or {}
        if not active and not waiting:
            return await say(interaction, f"{NO} No auto responses are active yet.")
        lines = [
            f"<@{user}>{note}\n{(saved or {}).get('response', '')}\n"
            for found, note in ((active, ""), (waiting, " (waiting for staff)"))
            for user, saved in found.items()
        ]
        embed = discord.Embed(
            title="Auto Responses",
            description=listing(lines),
            color=discord.Color.blue(),
        )
        await say(interaction, embed=embed)


class BoosterRole(commands.GroupCog, name="boosterrole"):
    """The /boosterrole commands, the thank-you message and the hourly cleanup."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.unloading = False

    async def cog_load(self):
        self.cleanup_loop.start()

    def cog_unload(self):
        self.unloading = True
        self.cleanup_loop.cancel()

    async def cog_app_command_error(self, interaction, error) -> None:
        await failed(interaction, error)

    @tasks.loop(minutes=SWEEP_MINUTES)
    async def cleanup_loop(self):
        await self.cleanup_all()

    @cleanup_loop.before_loop
    async def before_cleanup_loop(self):
        await self.bot.wait_until_ready()
        await asyncio.sleep(SWEEP_DELAY)

    async def cleanup_all(self) -> None:
        """Cleans up the custom roles of every server this bot is in."""
        if self.unloading or self.bot.is_closed():
            return
        for guild_id, config in (await servers(fresh=True)).items():
            guild = self.bot.get_guild(int(guild_id))
            if guild and "base_role" in config:
                try:
                    await self.sweep(guild, config)
                except Exception:
                    log.exception("Booster cleanup failed in server %s", guild_id)

    async def sweep(self, guild: discord.Guild, config: dict) -> None:
        """Deletes the roles of members who left or stopped boosting, and gives back missing ones."""
        if not guild.roles:
            return
        for user_id, role_id in list(config.get("roles", {}).items()):
            try:
                await self.check_role(guild, config, user_id, role_id)
            except Exception:
                log.exception("Booster cleanup failed for %s in %s", user_id, guild.id)
                await log_action(
                    guild,
                    config,
                    f"⚠️ Could not check the custom role of <@{user_id}> (ID:"
                    f" `{user_id}`). I'll try again at the next cleanup.",
                    "Cleanup Error",
                )
        for user_id in list(config.get("pending_roles", {})):
            with contextlib.suppress(discord.HTTPException, ValueError):
                member = await member_of(guild, int(user_id))
                if not member or not is_booster(member):
                    await remove(f"{guild.id}/pending_roles/{user_id}")

    async def check_role(self, guild, config: dict, user_id: str, role_id) -> None:
        """Cleans up one booster's custom role."""
        mention = f"<@{user_id}> (ID: `{user_id}`)"
        role = guild.get_role(role_id)
        if not role:
            if await read(f"{guild.id}/roles/{user_id}") != role_id:
                return
            await remove(f"{guild.id}/roles/{user_id}")
            return await log_action(
                guild,
                config,
                f"🧹 Forgot the custom role of {mention} because the role no longer"
                " exists.",
                "Role Cleanup",
            )
        named = f"role `{role.name}` (ID: `{role.id}`)"
        try:
            booster = await member_of(guild, int(user_id))
        except discord.HTTPException:
            return
        if booster and is_booster(booster):
            if role not in booster.roles:
                await self.give_back(guild, config, booster, role, named)
            return
        if booster:
            whom = f"{booster.mention} (ID: `{booster.id}`), who is no longer boosting"
        else:
            whom = f"a member who left the server (ID: `{user_id}`)"
        try:
            await role.delete()
            entry = (f"🗑️ Deleted {named} of {whom}.", "Expired Booster Cleanup")
        except discord.Forbidden:
            entry = (
                f"⚠️ Could not delete {named} of {whom}. I don't have permission.",
                "Cleanup Error",
            )
        except discord.HTTPException:
            log.exception("Could not delete booster role %s in %s", role.id, guild.id)
            entry = (
                f"⚠️ Could not delete {named} of {whom}. Discord refused the request.",
                "Cleanup Error",
            )
        await log_action(guild, config, *entry)
        await remove(f"{guild.id}/roles/{user_id}")
        for path, what, title in (
            ("autoresponses", "auto response", "Auto Response Cleanup"),
            (
                "pending_autoresponses",
                "pending auto response",
                "Pending Auto Response Cleanup",
            ),
        ):
            if user_id in config.get(path, {}):
                await remove(f"{guild.id}/{path}/{user_id}")
                await log_action(
                    guild, config, f"🧹 Removed the {what} of {mention}.", title
                )

    async def give_back(self, guild, config, booster, role, named: str) -> None:
        """Gives a booster their custom role again when it went missing."""
        whom = f"{booster.mention} (ID: `{booster.id}`)"
        try:
            await booster.add_roles(role)
            entry = (
                f"🔧 Gave {named} back to {whom}, who was missing it.",
                "Role Given Back",
            )
        except discord.Forbidden:
            entry = (
                f"⚠️ Could not give {named} back to {whom}. I don't have permission.",
                "Cleanup Error",
            )
        except discord.HTTPException:
            log.exception(
                "Could not give back booster role %s in %s", role.id, guild.id
            )
            entry = (
                f"⚠️ Could not give {named} back to {whom}. Discord refused the"
                " request.",
                "Cleanup Error",
            )
        await log_action(guild, config, *entry)

    async def send_booster_embed(self, guild, user, config: dict) -> None:
        """Posts a server's thank-you message for a new boost."""
        if not config.get("channel") or not config.get("embed"):
            return
        channel = guild.get_channel(config["channel"])
        if not channel:
            return
        data = config["embed"]
        embed = discord.Embed(
            title=script(data.get("title", ""), user, guild),
            description=script(data.get("description", ""), user, guild),
            color=parse_color(data.get("color", "#FF73FA")),
        )
        if data.get("image"):
            embed.set_image(url=data["image"])
        content = script(data.get("message", ""), user, guild)
        await channel.send(content or None, embed=embed)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        """Thanks a new booster, and answers a mention of a booster with their auto response."""
        if message.guild is None or message.author.bot:
            return
        boost = message.type == discord.MessageType.premium_guild_subscription
        if not boost and not ("<@" in message.content and ">" in message.content):
            return
        config = (await servers()).get(str(message.guild.id))
        if not config:
            return
        if boost:
            if config.get("system_channel") == message.channel.id and isinstance(
                message.author, discord.Member
            ):
                await self.send_booster_embed(message.guild, message.author, config)
            return
        for user_id, saved in config.get("autoresponses", {}).items():
            if not re.search(f"<@!?{user_id}>", message.content):
                continue
            with contextlib.suppress(Exception):
                booster = await member_of(message.guild, int(user_id))
                if booster and booster != message.author and is_booster(booster):
                    await message.channel.send(saved["response"])

    @app_commands.command(
        name="autoresponse",
        description="Set the response I send when someone mentions you",
    )
    @app_commands.checks.cooldown(1, 5, key=lambda i: (i.guild_id, i.user.id))
    async def autoresponse(self, interaction: discord.Interaction):
        if not is_booster(interaction.user):
            return await interaction.response.send_message(NOT_BOOSTING, ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        config = await read(str(interaction.guild.id))
        if not config:
            return await interaction.followup.send(NOT_ENABLED, ephemeral=True)
        user = str(interaction.user.id)
        active = config.get("autoresponses", {}).get(user)
        pending = config.get("pending_autoresponses", {}).get(user)
        if active:
            view = AutoResponsePanelView(interaction.user.id, "active", active)
        elif pending:
            view = AutoResponsePanelView(interaction.user.id, "pending", pending)
        else:
            view = AutoResponsePanelView(interaction.user.id, "not_set")
        view.message = await interaction.followup.send(
            embed=view.create_embed(), view=view, ephemeral=True, wait=True
        )

    @app_commands.command(
        name="create", description="Create or update your booster role"
    )
    @app_commands.describe(
        color="A hex color code for your role, like #FF0000",
        name="The name of your role",
        icon_attachment="A role icon, if the server has role icons",
        user="The booster to create a role for (admins only)",
    )
    @app_commands.checks.bot_has_permissions(manage_roles=True, manage_guild=True)
    async def create(
        self,
        interaction: discord.Interaction,
        color: str,
        name: str,
        icon_attachment: discord.Attachment = None,
        user: discord.Member = None,
    ):
        guild = interaction.guild
        if (
            not interaction.user.guild_permissions.administrator
            and user is not None
            and user != interaction.user
        ):
            return await interaction.response.send_message(
                f"{NO} You need the **Administrator** permission to create a booster"
                " role for someone else.",
                ephemeral=True,
            )
        user = user or interaction.user
        await interaction.response.defer(ephemeral=True)

        def answer(text):
            return interaction.followup.send(text, ephemeral=True)

        config = await read(str(guild.id))
        if not config:
            return await answer(NOT_ENABLED)
        if "base_role" not in config:
            return await answer(NOT_ENABLED)
        if not is_booster(user):
            if user != interaction.user:
                return await answer(f"{NO} {user.mention} isn't boosting this server.")
            return await answer(NOT_BOOSTING)
        role_id = config.get("roles", {}).get(str(user.id))
        if role_id and guild.get_role(role_id):
            return await answer(
                f"{NO} You already have a custom role. Remove it with `/boosterrole"
                " remove` first, then create a new one."
            )
        pending = config.get("pending_roles", {}).get(str(user.id))
        if pending:
            return await interaction.followup.send(
                embed=pending_embed(pending), ephemeral=True
            )
        icon_url, icon_ignored = None, False
        if icon_attachment and guild.premium_tier <= 1:
            icon_ignored = True
        elif icon_attachment:
            channel = self.bot.get_channel(MEDIA_CHANNEL)
            with contextlib.suppress(Exception):
                posted = await channel.send(file=await icon_attachment.to_file())
                icon_url = posted.attachments[0].url
        if not config.get("log"):
            return await answer(NO_LOG)
        log_channel = guild.get_channel(config["log"])
        if not log_channel:
            return await answer(LOG_GONE)
        await write(
            f"{guild.id}/pending_roles/{user.id}",
            {"name": name, "color": color, "icon_url": icon_url},
        )
        request = discord.Embed(
            title="⏳ Custom Role Pending Approval",
            description=f"Booster: {user.mention} (`{user.id}`)",
            color=discord.Color.orange(),
        )
        done = discord.Embed(
            title=f"{YES} Role Request Submitted",
            description=(
                "Staff will review your custom role. I'll DM you when they answer."
            ),
            color=discord.Color.green(),
        )
        for embed in (request, done):
            embed.add_field(name="Name", value=name, inline=False)
            embed.add_field(name="Color", value=color, inline=False)
            icon_fields(embed, icon_url)
        request.set_footer(text=f"Server ID: {guild.id} | Member ID: {user.id}")
        await log_channel.send(embed=request, view=RoleApprovalView())
        if icon_ignored:
            done.add_field(
                name="Icon Not Used",
                value=(
                    "This server needs 7 boosts before roles can have icons, so your"
                    " icon was left out."
                ),
                inline=False,
            )
        await interaction.followup.send(embed=done, ephemeral=True)

    @app_commands.command(name="remove", description="Remove your booster role")
    @app_commands.checks.cooldown(1, 600, key=lambda i: (i.guild_id, i.user.id))
    @app_commands.checks.bot_has_permissions(manage_roles=True)
    async def remove(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        guild, user = interaction.guild, interaction.user

        def answer(text):
            return interaction.followup.send(text, ephemeral=True)

        config = await read(str(guild.id))
        if not config:
            return await answer(NOT_ENABLED)
        role_id = config.get("roles", {}).get(str(user.id))
        role = guild.get_role(role_id) if role_id else None
        if not role:
            return await answer(f"{NO} You don't have a custom booster role.")
        try:
            await role.delete()
        except discord.Forbidden:
            return await answer(
                f"{NO} I don't have permission to delete that role. Ask an admin to"
                " move my role above it."
            )
        await remove(f"{guild.id}/roles/{user.id}")
        await log_action(
            guild,
            config,
            f"{user.mention} (ID: {user.id}) removed their booster role named"
            f" `{role.name}`.",
            "Booster Role Removed",
        )
        await answer(f"{YES} Your booster role **{role.name}** was deleted.")

    @app_commands.command(
        name="cleanup",
        description="Remove the custom roles of members who stopped boosting",
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.checks.bot_has_permissions(manage_roles=True)
    async def cleanup(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        config = await read(str(interaction.guild.id))
        if not config:
            return await interaction.followup.send(NOT_ENABLED, ephemeral=True)
        if "base_role" in config:
            await self.sweep(interaction.guild, config)
        await interaction.followup.send(f"{YES} Cleanup finished.", ephemeral=True)

    @app_commands.command(
        name="settings", description="Set up and manage booster roles in this server"
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def settings(self, interaction: discord.Interaction):
        """Opens the settings panel."""
        await BoosterPanel.open(interaction)


async def setup(bot: commands.Bot):
    bot.add_view(AutoResponseApprovalView())
    bot.add_view(RoleApprovalView())
    await bot.add_cog(BoosterRole(bot))
