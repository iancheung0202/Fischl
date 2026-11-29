"""Tickets: panels members open tickets from, the ticket channels, transcripts and /ticket."""

import asyncio
import contextlib
import datetime
import functools
import hashlib
import importlib
import io
import re
import time
from collections import defaultdict

import discord
from assets.secret import GROQ_API_KEY
from discord import app_commands
from discord.ext import commands
from discord.ui import (
    Button,
    Modal,
    Select,
    TextInput,
    UserSelect,
    View,
)
from firebase_admin import db

from ..Utility import panels as layout
from ..Utility import pickers
from ..Utility.replies import CANCELLED, NO, YES, failed, say, soon

REPLY = "<:reply:1036792837821435976>"
CLOSE_HINT = "You can use {} or click the red button below to close this ticket."
CLOSED_MARK = ":no_entry_sign:"
# Fischl's own channel that hears about every ticket; other bots cannot see it.
GLOBAL_LOG = 1417408712980697099
MISSING_PERMISSIONS = (
    f"{NO} I couldn't create the ticket channel. An admin needs to give my role the"
    " **Manage Channels** permission."
)
NOT_SET_UP = (
    f"{NO} Tickets aren't set up in this server yet. An admin can turn them on with"
    " `/ticket settings`."
)
NOT_A_TICKET = f"{NO} This only works in a ticket channel."
NO_CATEGORY = (
    f"{NO} The ticket category no longer exists. An admin can pick a new one with"
    " `/ticket settings`."
)
NOT_CLOSED = (
    "I couldn't save the transcript, so this ticket is still open. Check that I can"
    " send messages and files in the ticket log channel, then close it again."
)
SNIPPET_LIMIT = 25
# The longest opening message that fits a ticket's first embed with the closing hint under it, and the longest closing message an embed field shows.
OPENING_LIMIT = 3900
CLOSING_LIMIT = 1024
DEFAULT_AVATAR = "https://discord.com/assets/5d6a5e9d7d77ac29116e.png"
BUTTON_STYLES = {
    "green": discord.ButtonStyle.green,
    "blue": discord.ButtonStyle.blurple,
    "red": discord.ButtonStyle.red,
    "grey": discord.ButtonStyle.gray,
}
# Servers whose ticket channels are named after the topic: words in it -> name ending.
LUMINE_MAINS = 1094228164324114493
LUMINE_ENDINGS = {"general": "support", "role": "role", "partner": "partner"}
SPLIT_SERVER = 1197491630807199834
SPLIT_PARTNER_CATEGORY = 1253988610194018384
SPLIT_PARTNER_LOG = 1235251162056495226
SPLIT_ENDINGS = {"help": "support", "rule": "report"}
CLUB_SERVER = 791534106919305226
CLUB_TOPIC = "Club/Clan Applications"
CLUB_ROLE = 1429160134084661429
STAFF_PING_SERVER = 1281655927791030293
STAFF_PING = "[ <@&1309928108312498227> ]"


def remember_command(interaction: discord.Interaction) -> None:
    """Keeps the ID of the running bot's own /ticket command, read from a use of it."""
    data = interaction.data or {}
    if data.get("name") == "ticket" and f"{data.get('id', '')}".isdigit():
        vars(interaction.client)["ticket_command"] = int(data["id"])


async def mention(client, name: str) -> str:
    """Gives `/ticket <name>` as a mention of the running bot's own command; as plain text while its ID is not known. Asks Discord at most once."""
    kept = vars(client)
    if "ticket_command" not in kept:
        kept["ticket_command"] = None
        # A lookup that fails for any reason leaves the plain text; it must never stop a ticket.
        with contextlib.suppress(Exception):
            for command in await client.tree.fetch_commands():
                if command.name == "ticket" and not kept["ticket_command"]:
                    kept["ticket_command"] = command.id
    found = kept["ticket_command"]
    return f"</ticket {name}:{found}>" if found else f"`/ticket {name}`"


def underway(client, what: str) -> set:
    """Gives the tickets being opened or closed right now; kept on the bot, so every copy of this file a bot loads sees the same ones."""
    return vars(client).setdefault(f"tickets_{what}", set())


def now() -> datetime.datetime:
    """Gives the current time in UTC."""
    return datetime.datetime.now(datetime.timezone.utc)


async def read(path: str):
    """Gives what Firebase holds at a path, without pausing the bot."""
    return await asyncio.to_thread(db.reference(path).get)


async def write(path: str, value) -> None:
    """Saves a value at a Firebase path, without pausing the bot."""
    await asyncio.to_thread(db.reference(path).set, value)


async def remove(path: str) -> None:
    """Deletes a Firebase path, without pausing the bot."""
    await asyncio.to_thread(db.reference(path).delete)


async def server_config(guild_id: int):
    """Gives a server's ticket settings and their key, or (None, None) with tickets off."""
    for key, value in (await read("/Tickets") or {}).items():
        if value.get("Server ID") == guild_id:
            return key, value
    return None, None


async def log_channel(guild: discord.Guild):
    """Gives the channel a server's ticket logs go to, or None."""
    _, config = await server_config(guild.id)
    return guild.get_channel(config["Log Channel ID"]) if config else None


def ask_groq(prompt: str) -> str:
    """Gives Groq's answer to a prompt; this waits on the network."""
    from groq import Groq

    client = Groq(api_key=GROQ_API_KEY, timeout=30, max_retries=0)
    chat = client.chat.completions.create(
        messages=[{"role": "user", "content": prompt}],
        model="openai/gpt-oss-120b",
    )
    return chat.choices[0].message.content


async def generate(prompt: str) -> str:
    """Gives the AI's answer to a prompt, without pausing the bot."""
    return await asyncio.to_thread(ask_groq, prompt)


def stamped(embed: discord.Embed) -> discord.Embed:
    """Gives the embed back with the current time on it."""
    embed.timestamp = now()
    return embed


def with_author(embed: discord.Embed, name: str, avatar) -> discord.Embed:
    """Puts a name on the embed, with the avatar when there is one."""
    if avatar:
        return embed.set_author(name=name, icon_url=avatar.url)
    return embed.set_author(name=name)


def link_view(label: str, url: str, emoji=None) -> View:
    """Gives a view holding one link button."""
    view = View()
    view.add_item(
        Button(style=discord.ButtonStyle.link, label=label, url=url, emoji=emoji)
    )
    return view


def ticket_link(channel, label="View Ticket", emoji=None) -> View:
    """Gives a link button to a ticket channel."""
    url = f"https://discord.com/channels/{channel.guild.id}/{channel.id}"
    return link_view(label, url, emoji)


async def send_global_log(client, embed: discord.Embed, **kwargs) -> None:
    """Posts to Fischl's own ticket log, when this bot can see it."""
    channel = client.get_channel(GLOBAL_LOG)
    if channel:
        await channel.send(embed=embed, **kwargs)


def owner_of(channel):
    """Gives the member ID an open ticket channel belongs to, or None."""
    topic = getattr(channel, "topic", None) or ""
    return int(topic) if topic.isdigit() else None


def is_closed(channel) -> bool:
    """Says whether the channel is a closed ticket."""
    return CLOSED_MARK in (getattr(channel, "topic", None) or "")


def closed_owner_of(channel):
    """Gives the member ID a closed ticket belonged to, or None."""
    if not is_closed(channel):
        return None
    try:
        return int(channel.topic.split(":")[2].strip())
    except Exception:
        return None


def ticket_of(category, user_id: int):
    """Gives the member's open ticket in the category, or None."""
    for channel in category.channels:
        if str(channel.topic) == str(user_id):
            return channel
    return None


def user_fields(embed: discord.Embed, member, channel) -> discord.Embed:
    """Adds the six facts about a ticket's member to its first embed."""
    facts = {
        "Member": member.mention,
        "Member ID": member.id,
        "Highest Role": member.roles[-1].mention,
        "Ticket Created": f"<t:{int(channel.created_at.timestamp())}:R>",
        "Server Joined": f"<t:{int(member.joined_at.timestamp())}:R>",
        "Account Created": f"<t:{int(member.created_at.timestamp())}:R>",
    }
    for name, value in facts.items():
        embed.add_field(name=name, value=f"{value}", inline=True)
    return embed


async def open_channel(guild, category, member, name: str):
    """Makes a ticket channel only its member and the staff can see."""
    channel = await guild.create_text_channel(name, category=category)
    await channel.edit(topic=member.id)
    await channel.set_permissions(
        member, send_messages=True, read_messages=True, attach_files=True
    )
    return channel


async def legacy_topic(interaction: discord.Interaction):
    """Reads the topic off an old panel, with the server's instructions embed for it."""
    try:
        shown = interaction.message.embeds[0]
        if "Are you sure you want to make a ticket" in shown.description:
            topic = shown.description.split("**")[1]
        else:
            topic = f"{shown.title}"
        instructions = await read(f"/Ticket Instructions/{interaction.guild.id}")
        for name, info in (instructions or {}).items():
            if name.strip().lower() == topic.strip().lower():
                return topic, discord.Embed(
                    title=info.get("title", ""),
                    description=info.get("description", ""),
                    color=int(info.get("color", "#5865F2").lstrip("#"), 16),
                )
        return topic, None
    except Exception:
        return "", None


def routed(guild, topic: str, category, log):
    """Gives the channel-name ending, category and log a server's own rules pick."""
    words = topic.lower()
    if guild.id == LUMINE_MAINS:
        endings = [end for word, end in LUMINE_ENDINGS.items() if word in words]
        return (endings[0] if endings else None), category, log
    if guild.id == SPLIT_SERVER:
        if "partner" in words:
            category = guild.get_channel(SPLIT_PARTNER_CATEGORY)
            return None, category, guild.get_channel(SPLIT_PARTNER_LOG)
        endings = [end for word, end in SPLIT_ENDINGS.items() if word in words]
        return (endings[0] if endings else None), category, log
    return None, category, log


async def refusal(interaction: discord.Interaction, config, category):
    """Gives why the member may not open a ticket now, or None."""
    guild, user = interaction.guild, interaction.user
    existing = ticket_of(category, user.id)
    if existing:
        return f"{NO} You already have an open ticket at <#{existing.id}>."
    if await read(f"/Ticket Blacklist/{guild.id}/{user.id}"):
        return f"{NO} You have been blocked from opening tickets in **{guild.name}**."
    last = await read(f"/Tickets Cooldown/{guild.id}/users/{user.id}/last_created")
    left = (config.get("Cooldown") or 0) - (time.time() - (last or 0))
    if last and left > 0:
        return f"{NO} You can open another ticket {soon(left)}."
    return None


async def create_ticket(
    interaction, topic=None, custom_opening_message=None, closing_message=None
):
    """Opens a ticket channel for the member who pressed a panel."""
    await interaction.response.defer(ephemeral=True, thinking=True)
    await start_ticket(interaction, topic, custom_opening_message, closing_message)


async def start_ticket(
    interaction, topic=None, custom_opening_message=None, closing_message=None
):
    """Opens a ticket channel once the press has been acknowledged."""
    guild, user = interaction.guild, interaction.user
    _, config = await server_config(guild.id)
    if not config:
        return await interaction.followup.send(NOT_SET_UP, ephemeral=True)
    key, opening = (guild.id, user.id), underway(interaction.client, "opening")
    if key in opening:
        return await interaction.followup.send(
            f"{NO} Your ticket is already being created.", ephemeral=True
        )
    opening.add(key)
    try:
        await open_ticket(
            interaction, config, topic, custom_opening_message, closing_message
        )
    finally:
        opening.discard(key)


async def open_ticket(interaction, config, topic, opening_message, closing_message):
    """Checks the member may open a ticket, then makes it and tells everyone."""
    guild, user = interaction.guild, interaction.user
    category = guild.get_channel(config["Category ID"])
    if category is None:
        return await interaction.followup.send(NO_CATEGORY, ephemeral=True)
    refused = await refusal(interaction, config, category)
    if refused:
        return await interaction.followup.send(refused, ephemeral=True)
    log = guild.get_channel(config["Log Channel ID"])
    special = None
    if topic is None:
        topic, special = await legacy_topic(interaction)
    ending, category, log = routed(guild, topic, category, log)
    welcome = f"**{user.mention}, welcome!**"
    try:
        name = f"{user.name}-{ending}" if ending else f"{user.name}"
        channel = await open_channel(guild, category, user, name)
        club = guild.id == CLUB_SERVER and CLUB_TOPIC in topic
        role = guild.get_role(CLUB_ROLE) if club else None
        if role:
            await channel.set_permissions(
                role, send_messages=True, read_messages=True, attach_files=True
            )
            welcome = (
                f"<@&{CLUB_ROLE}> A new club/clan application has been created by"
                f" {user.mention}."
            )
    except Exception:
        return await interaction.followup.send(MISSING_PERMISSIONS, ephemeral=True)
    embed = discord.Embed(
        title="Ticket Created",
        description=(
            f"{user.mention} created a new ticket <t:{int(now().timestamp())}:R>."
        ),
        color=discord.Colour.green(),
    )
    if topic:
        embed.add_field(name="Ticket Topic", value=topic)
    stamped(with_author(embed, user.name, user.avatar))
    embed.set_footer(text=f"Ticket ID: {channel.id}")
    if log:
        with contextlib.suppress(discord.HTTPException):
            await log.send(embed=embed, view=ticket_link(channel))
    embed.title = f"Ticket Created in {guild.name}"
    await send_global_log(interaction.client, embed)
    hint = CLOSE_HINT.format(await mention(interaction.client, "close"))
    first = discord.Embed(
        title=topic if topic else "New Ticket",
        description=f"Type your message in this channel.\n{hint}",
        color=discord.Colour.gold(),
    )
    if opening_message:
        first.description = f"> {opening_message[:OPENING_LIMIT]}\n\n{hint}"
    ping_role = config.get("Ping Role ID")
    ping = f"||<@&{ping_role}>||" if ping_role is not None else ""
    await channel.send(
        f"{welcome} {ping}",
        embed=user_fields(stamped(first), user, channel),
        view=CloseTicketButton(),
    )
    if special is not None:
        await channel.send(embed=special)
    await interaction.followup.send(
        f"{YES} Ticket created at <#{channel.id}>.", ephemeral=True
    )
    interaction.client.dispatch("usage", "ticket", "opened", guild.id, user.id)
    if closing_message:
        await write(f"/Ticket Closing Messages/{channel.id}", closing_message)
    await write(
        f"/Tickets Cooldown/{guild.id}/users/{user.id}/last_created", time.time()
    )


async def panel_choices(guild_id: int, message_id: int) -> list:
    """Gives the options or buttons of the saved panel posted as this message."""
    saved = await read(f"Ticket Panels/{guild_id}") or {}
    for panels in saved.values():
        for panel in panels.values():
            if panel.get("message_id") == message_id:
                return panel.get("options") or panel.get("buttons") or []
    return []


def labelled(choices: list, label: str):
    """Gives the option or button with this label, or None."""
    return next((one for one in choices if one.get("label") == label), None)


async def open_from_button(interaction: discord.Interaction, index: int = 0):
    """Opens the ticket the panel's button at this place stands for."""
    await interaction.response.defer(ephemeral=True, thinking=True)
    choices = await panel_choices(interaction.guild.id, interaction.message.id)
    choice = choices[index] if index < len(choices) else {}
    await start_ticket(
        interaction,
        topic=choice.get("label") if len(choices) > 1 else None,
        custom_opening_message=choice.get("opening_message"),
        closing_message=choice.get("closing_message"),
    )


class CreateTicketButton(Button):
    """A panel's first button, and the confirm button of prompts sent before a restart."""

    def __init__(self, title, emoji, color):
        super().__init__(label=title, emoji=emoji, style=color, custom_id="create")

    async def callback(self, interaction: discord.Interaction):
        await open_from_button(interaction)


class ExtraTicketButton(
    discord.ui.DynamicItem[Button], template=r"create:(?P<index>[0-9]+)"
):
    """A panel's second to fifth button; Discord wants every button's ID different."""

    def __init__(self, title, emoji, color, index: int):
        super().__init__(
            Button(label=title, emoji=emoji, style=color, custom_id=f"create:{index}")
        )
        self.index = index

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(item.label, item.emoji, item.style, int(match["index"]))

    async def callback(self, interaction: discord.Interaction):
        await open_from_button(interaction, self.index)


class ConfirmTicketButton(
    discord.ui.DynamicItem[Button], template=r"confirm:(?P<panel>[0-9]+)"
):
    """Confirms a dropdown choice; its ID names the panel the choice was made on."""

    def __init__(self, panel: int):
        super().__init__(
            Button(label="Create Ticket", emoji="🎫", custom_id=f"confirm:{panel}")
        )
        self.panel = panel

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["panel"]))

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        topic, _ = await legacy_topic(interaction)
        choices = await panel_choices(interaction.guild.id, self.panel)
        option = labelled(choices, topic) or {}
        await start_ticket(
            interaction,
            custom_opening_message=option.get("opening_message"),
            closing_message=option.get("closing_message"),
        )


class CreateTicketButtonView(View):
    """Holds one button that opens a ticket."""

    def __init__(
        self,
        title="Create Ticket",
        emoji="🎫",
        color=discord.ButtonStyle.grey,
        *,
        timeout=None,
    ):
        super().__init__(timeout=timeout)
        self.add_item(CreateTicketButton(title, emoji, color))


class PanelSelect(Select):
    """A panel's dropdown: choosing a topic asks the member to confirm it."""

    def __init__(self, placeholder, options):
        super().__init__(
            placeholder=placeholder,
            max_values=1,
            min_values=1,
            options=options,
            custom_id="ticketcreation",
        )

    async def callback(self, interaction: discord.Interaction):
        chosen = self.values[0]
        embed = discord.Embed(
            title="Confirm Ticket",
            description=f"Are you sure you want to make a ticket about **{chosen}**?",
            colour=0x4F545B,
        )
        with_author(embed, interaction.user.name, interaction.user.avatar)
        icon = interaction.guild.icon
        embed.set_footer(
            icon_url=icon.url if icon else None,
            text=f"{interaction.guild.name}, #{interaction.channel.name}",
        )
        view = View(timeout=None)
        view.add_item(ConfirmTicketButton(interaction.message.id))
        # A stopped view is sent but not kept, so its expiry cannot unregister the button.
        view.stop()
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


class SelectView(View):
    """Holds a panel's dropdown."""

    def __init__(self, placeholder=None, options=None, *, timeout=None):
        super().__init__(timeout=timeout)
        self.add_item(PanelSelect(placeholder, options or []))


def panel_view(panel_type: str, choices: list):
    """Gives the view a posted panel carries, or None with nothing to offer."""
    if not choices:
        return None
    if panel_type == "dropdown":
        options = [
            discord.SelectOption(
                label=option["label"][:100],
                value=option["label"],
                description=(option.get("description") or "")[:100] or None,
                emoji=option.get("emoji") or None,
            )
            for option in choices
        ]
        return SelectView("Select a ticket category...", options)
    view = View(timeout=None)
    for index, button in enumerate(choices):
        style = BUTTON_STYLES.get(button.get("color"), discord.ButtonStyle.grey)
        kind = ExtraTicketButton if index else CreateTicketButton
        extra = (index,) if index else ()
        view.add_item(kind(button["label"], button.get("emoji") or None, style, *extra))
    return view


class CloseTicketButton(View):
    """The red button under a ticket's first message."""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Close Ticket",
        style=discord.ButtonStyle.red,
        custom_id="close",
        emoji="🔒",
    )
    async def close(self, interaction: discord.Interaction, button: Button):
        await ask_to_close(interaction, None, offer_message=True)


def notice(title: str, description: str) -> discord.Embed:
    """Gives a red embed with the current time on it."""
    return stamped(discord.Embed(title=title, description=description, color=0xFF0000))


async def ask_to_close(interaction, closing_message, offer_message=False):
    """Asks whether to close the ticket, when the channel is an open one."""
    channel = interaction.channel
    if is_closed(channel):
        return await interaction.response.send_message(
            f"{NO} This ticket is already closed.", ephemeral=True
        )
    owner = owner_of(channel)
    if owner is None:
        return await interaction.response.send_message(NOT_A_TICKET, ephemeral=True)
    if closing_message and interaction.user.id == owner:
        return await interaction.response.send_message(
            f"{NO} Only staff can set a closing message.", ephemeral=True
        )
    view = ConfirmCloseTicketButtons(
        override_closing_message=closing_message,
        ticket_owner_id=owner if offer_message else None,
        interaction_user_id=interaction.user.id,
    )
    embed = notice("⚠️ Close This Ticket?", "Only staff can reopen it.")
    await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


async def delete_soon(channel) -> None:
    """Deletes a ticket channel after five seconds."""
    await asyncio.sleep(5)
    await channel.delete()
    await remove(f"/Ticket Closing Messages/{channel.id}")


DELETING = ("Deleting Ticket", "This ticket will be deleted in 5 seconds.")


class TicketAdminButtons(View):
    """The staff's buttons under a closed ticket."""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Reopen Ticket",
        style=discord.ButtonStyle.grey,
        custom_id="reopen",
        emoji="🔓",
    )
    async def reopen(self, interaction: discord.Interaction, button: Button):
        channel, staff = interaction.channel, interaction.user
        try:
            user = await interaction.client.fetch_user(closed_owner_of(channel))
        except Exception:
            return await interaction.response.send_message(
                f"{NO} I couldn't find this ticket's owner, so it can't be reopened.",
                ephemeral=True,
            )
        await interaction.response.defer(ephemeral=True)
        await channel.edit(topic=user.id)
        await channel.set_permissions(
            user, send_messages=True, read_messages=True, attach_files=True
        )
        embed = discord.Embed(title="Ticket Reopened", color=0xFFFF00)
        embed.add_field(name="Ticket Owner", value=f"{user.mention}", inline=True)
        embed.add_field(name="Reopened By", value=f"{staff.mention}", inline=True)
        stamped(with_author(embed, user.name, user.avatar))
        embed.set_footer(text=f"Ticket ID: {channel.id}")
        log = await log_channel(interaction.guild)
        if log:
            await log.send(embed=embed, view=ticket_link(channel))
        embed = discord.Embed(
            title="Ticket Reopened",
            description=(
                f"Your ticket in **{interaction.guild.name}** was reopened by"
                f" {staff.mention}."
            ),
            color=0xFFFF00,
        )
        try:
            view = ticket_link(channel, emoji="🎫")
            await user.send(embed=stamped(embed), view=view)
        except Exception:
            pass
        embed = discord.Embed(
            title="🔓 Ticket Reopened",
            description=(
                f"{staff.mention} reopened this ticket. {user.mention} can see it"
                " again."
            ),
            color=0xFFFF00,
        )
        await interaction.message.delete()
        await channel.send(embed=stamped(embed), view=CloseTicketButton())
        await interaction.followup.send(f"{YES} Ticket reopened.", ephemeral=True)

    @discord.ui.button(
        label="Delete Ticket",
        style=discord.ButtonStyle.grey,
        custom_id="delete",
        emoji="🗑️",
    )
    async def delete(self, interaction: discord.Interaction, button: Button):
        await interaction.response.defer()
        await interaction.message.delete()
        await interaction.channel.send(embed=notice(*DELETING))
        await delete_soon(interaction.channel)


async def mention_names(interaction, text: str, names: dict) -> str:
    """Swaps user mentions in transcript text for the users' names."""
    result, last_end = "", 0
    for match in re.finditer(r"<@!?([0-9]+)>", text):
        uid = int(match.group(1))
        if uid not in names:
            try:
                names[uid] = (await interaction.client.fetch_user(uid)).name
            except Exception:
                names[uid] = f"user:{uid}"
        result += text[last_end : match.start()]
        result += f"<span class='mention'>@{names[uid]}</span>"
        last_end = match.end()
    return result + text[last_end:]


async def parse_mentions(interaction, text, names=None):
    """Swaps user, role, channel and command mentions for what a browser can show."""

    def replace_role(match):
        rid = int(match.group(1))
        role = interaction.guild.get_role(rid)
        color = f"rgb{role.color.to_rgb()}" if role and role.color else "#ccc"
        name = role.name if role else f"role:{rid}"
        return f"<span style='color: {color};'>@{name}</span>"

    def replace_channel(match):
        cid = int(match.group(1))
        channel = interaction.guild.get_channel(cid)
        name = channel.name if channel else f"channel:{cid}"
        return f"<span class='mention'>#{name}</span>"

    text = await mention_names(interaction, text, {} if names is None else names)
    text = re.sub(r"<@&([0-9]+)>", replace_role, text)
    text = re.sub(r"<#([0-9]+)>", replace_channel, text)
    return re.sub(
        r"</([A-Za-z\- ]+):[0-9]+>", r"<span class='mention'>/\1</span>", text
    )


def parse_markdown(text):
    text = re.sub(r"\*\*(.*?)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"__(.*?)__", r"<u>\1</u>", text)
    text = re.sub(r"[\*_](.*?)[\*_]", r"<em>\1</em>", text)
    text = re.sub(r"`(.*?)`", r"<code>\1</code>", text)
    text = re.sub(r"```(.*?)```", r"<pre><code>\1</code></pre>", text, flags=re.DOTALL)
    text = re.sub(r"^#\s+(.*?)$", r"<h1>\1</h1>", text, flags=re.MULTILINE)
    text = re.sub(r"^##\s+(.*?)$", r"<h2>\1</h2>", text, flags=re.MULTILINE)
    text = re.sub(r"^###\s+(.*?)$", r"<h3>\1</h3>", text, flags=re.MULTILINE)
    text = re.sub(r"-#\s+(.*?)$", r"<small>\1</small>", text, flags=re.MULTILINE)
    text = re.sub(
        r"\|\|(.*?)\|\|", r'<span class="spoiler">\1</span>', text, flags=re.DOTALL
    )

    def replace_timestamp(match):
        timestamp = int(match.group(1))
        style = match.group(2) if match.group(2) else None
        return f"<span class='discord-timestamp' data-timestamp='{timestamp}' data-style='{style}'></span>"

    text = re.sub(r"<t:(\d+)(?::([a-zA-Z]))?>", replace_timestamp, text)

    lines = text.split("\n")
    in_blockquote = False
    new_lines = []
    for line in lines:
        stripped = line.lstrip()
        if stripped.startswith(">"):
            content = re.sub(r"^>\s*", "", stripped)
            if not in_blockquote:
                new_lines.append("<blockquote>")
                in_blockquote = True
            new_lines.append(content)
        else:
            if in_blockquote:
                new_lines.append("</blockquote>")
                in_blockquote = False
            new_lines.append(line)
    if in_blockquote:
        new_lines.append("</blockquote>")
    text = "\n".join(new_lines)

    return text


def transcript_head(interaction, user, messages) -> str:
    """Gives the transcript's facts block and the page up to its first message."""
    iconURL = interaction.guild.icon.url if interaction.guild.icon else DEFAULT_AVATAR
    return (
        f"""<Server-Info>
    Server: {interaction.guild.name} ({interaction.guild.id})
    Channel: #{interaction.channel.name} ({interaction.channel.id})
    Ticket Owner: {user} ({user.id if user else 'Unknown'})
    Messages: {len(messages)}
    Attachments: {sum(1 for message in messages if message.attachments)}

    """
        f"</Server-Info><!DOCTYPE html> <html> <head> <meta name='viewport' content='width=device-width, initial-scale=1.0'> <title>{user}</title> <script data-cfasync='false'> function formatDiscordTimestamps() {{ document.querySelectorAll('.discord-timestamp').forEach(element => {{ const timestamp = parseInt(element.dataset.timestamp); const style = element.dataset.style; const date = new Date(timestamp * 1000); let formatted; switch (style) {{ case 't': formatted = date.toLocaleTimeString('en-US', {{ hour: 'numeric', minute: '2-digit', hour12: true }}); break; case 'T': formatted = date.toLocaleTimeString('en-US', {{ hour: 'numeric', minute: '2-digit', second: '2-digit', hour12: true }}); break; case 'd': formatted = date.toLocaleDateString('en-US', {{ month: 'numeric', day: 'numeric', year: 'numeric' }}); break; case 'D': formatted = date.toLocaleDateString('en-US', {{ month: 'long', day: 'numeric', year: 'numeric' }}); break; case 'f': formatted = date.toLocaleDateString('en-US', {{ month: 'long', day: 'numeric', year: 'numeric' }}) + ' ' + date.toLocaleTimeString('en-US', {{ hour: 'numeric', minute: '2-digit', hour12: true }}); break; case 'F': formatted = date.toLocaleDateString('en-US', {{ weekday: 'long', month: 'long', day: 'numeric', year: 'numeric' }}) + ' ' + date.toLocaleTimeString('en-US', {{ hour: 'numeric', minute: '2-digit', hour12: true }}); break; case 'R': const now = new Date(); const diff = now - date; const seconds = Math.floor(diff / 1000); const intervals = {{ year: 31536000, month: 2592000, week: 604800, day: 86400, hour: 3600, minute: 60, second: 1 }}; for (const [unit, secondsInUnit] of Object.entries(intervals)) {{ const count = Math.floor(seconds / secondsInUnit); if (count >= 1) {{ formatted = `${{count}} ${{unit}}${{count !== 1 ? 's' : ''}} ago`; break; }} }} break; default: formatted = date.toLocaleDateString('en-US', {{ month: 'long', day: 'numeric', year: 'numeric' }}) + ' ' + date.toLocaleTimeString('en-US', {{ hour: 'numeric', minute: '2-digit', hour12: true }}); }} element.textContent = formatted; }}); }} function initializeSpoilers() {{ document.querySelectorAll('.spoiler').forEach(spoiler => {{ spoiler.addEventListener('click', () => {{ spoiler.classList.toggle('revealed'); }}); }}); }} window.addEventListener('DOMContentLoaded', () => {{ formatDiscordTimestamps(); initializeSpoilers(); }}); </script> <style> Server-Info {{visibility: hidden}} body {{ background-color: #2c2f33; color: white; font-family: 'Segoe UI', sans-serif; padding: 20px; }} .chat-container {{ max-width: 800px; margin: auto; }} .message {{ display: flex; gap: 12px; }} .message.grouped {{ margin-bottom: 6px; }} .message.not-grouped {{ margin: 20px 0 6px 0; }} .avatar {{ border-radius: 50%; width: 40px; height: 40px; }} .content {{ flex: 1; }} .username {{ font-weight: 600; }} .userid {{ font-size: 0.8em; color: #999; margin-left: 5px; }} .text {{ padding: 2px 0px; white-space: pre-wrap; margin-top: 2px; }} .attachment-img {{ max-width: 300px; border-radius: 6px; margin-top: 6px; }} .media-file {{ background-color: #4f545c; padding: 10px; border-radius: 8px; display: inline-flex; align-items: center; gap: 8px; color: white; margin-top: 6px; text-decoration: none; }} .embed {{ background-color: #2f3136; padding: 10px 15px; border-left: 6px solid #7289da; border-radius: 8px; margin-top: 6px; }} .embed-title {{ font-weight: bold; color: white; }} .embed-description {{ color: #ccc; font-size: 0.95em; }} .header-container {{ display: flex; gap: 20px; margin-bottom: 30px; align-items: center; }} .header-container img {{ width: 80px; border-radius: 20px; }} .header-info div {{ margin-bottom: 5px; }} .app-badge {{ display: inline-flex; align-items: center; background-color: #5a5df0; color: white; font-weight: 600; font-family: sans-serif; border-radius: 5px; padding: 2px 8px; font-size: 12px; margin-left: 4px; box-shadow: 0 1px 2px rgba(0, 0, 0, 0.2); }} .mention {{ background-color: rgb(65,68,112); color: rgb(183,195,234); padding: 2px 4px; border-radius: 3px; font-weight: 500; }} .embed-fields {{ margin-top: 10px; display: flex; flex-direction: column; gap: 10px;}} .embed-field {{ background-color: rgba(255, 255, 255, 0.05); padding: 8px 12px; border-radius: 6px; }} .embed-field-name {{ font-weight: bold; color: #fff; margin-bottom: 4px; font-size: 0.95em; }} .embed-field-value {{ color: #ccc; font-size: 0.95em; white-space: pre-wrap; }} blockquote {{ border-left: 3px solid rgb(101, 101, 108); padding-left: 10px; margin-left: 5px; color: #dcddde; }} .spoiler {{ position: relative; cursor: pointer; display: inline-block; }} .spoiler::after {{ content: ''; position: absolute; top: 0; left: 0; right: 0; bottom: 0; background-color: rgba(101, 101, 108); border-radius: 3px; transition: opacity 0.2s; }} .spoiler.revealed::after {{ opacity: 0; }} </style> </head> <body> <div class='chat-container'> <div class='header-container'> <img src='{iconURL}' /> <div class='header-info'> <div><strong>Server:</strong> {interaction.guild.name} ({interaction.guild.id})</div> <div><strong>Channel:</strong> #{interaction.channel.name} ({interaction.channel.id})</div> <div><strong>Ticket Owner:</strong> {user} ({user.id if user else 'Unknown'})</div> </div> </div>"
    )


IMAGE_ENDINGS = (".png", ".jpg", ".jpeg", ".gif", ".webp")
VIDEO_ENDINGS = (".mp4", ".mov", ".webm", ".mkv")
AUDIO_ENDINGS = (".mp3", ".wav", ".ogg", ".m4a")
FILE_ICON = "https://cdn.discordapp.com/attachments/1026904121237831700/1129787805381423265/file.png"


def attachment_html(attachment) -> str:
    """Gives one attachment as the page shows it."""
    name = attachment.filename.lower()
    if name.endswith(IMAGE_ENDINGS):
        return f'<img class="attachment-img" src="{attachment.url}" />'
    if name.endswith(VIDEO_ENDINGS):
        return f'<video class="attachment-media" controls> <source src="{attachment.url}" type="video/mp4"> Your browser doesn\'t support embedded videos. </video>'
    if name.endswith(AUDIO_ENDINGS):
        return f'<audio class="attachment-media" controls> <source src="{attachment.url}" type="audio/mpeg"> Your browser doesn\'t support embedded audio. </audio>'
    return f"<a href='{attachment.url}' download class='media-file'> <img src='{FILE_ICON}' height='20'> <span>{attachment.filename}</span> </a>"


async def embed_html(interaction, embed, names) -> str:
    """Gives one embed as the page shows it; nothing for an embed without text."""
    if not (embed.title or embed.description or embed.fields):
        return ""
    color = embed.color if embed.color else "#7289da"
    html = f"<div class='embed' style='border-left-color: {color};'>"
    if embed.title:
        html += f"<div class='embed-title'>{embed.title}</div>"
    if embed.description:
        text = await parse_mentions(
            interaction, parse_markdown(embed.description), names
        )
        html += f"<div class='embed-description'>{text}</div>"
    if embed.fields:
        html += "<div class='embed-fields'>"
        for field in embed.fields:
            value = await parse_mentions(
                interaction, parse_markdown(field.value), names
            )
            html += "<div class='embed-field'>"
            html += f"<div class='embed-field-name'>{parse_markdown(field.name)}</div>"
            html += f"<div class='embed-field-value'>{value}</div>"
            html += "</div>"
        html += "</div>"
    return html + "</div>"


async def message_html(interaction, msg, grouped: bool, names) -> str:
    """Gives one message as the page shows it."""
    author = msg.author
    avatar = author.avatar.url if getattr(author, "avatar", None) else DEFAULT_AVATAR
    color = author.color if hasattr(author, "color") else "#dfe0e2"
    if grouped:
        html = "<div class='message grouped'><div style='width: 40px;'></div>"
        html += "<div class='content'>"
    else:
        html = f"<div class='message not-grouped'><img class='avatar' src='{avatar}' />"
        html += "<div class='content'>"
        html += (
            f"<div><span class='username' style='color: {color};'>{author.name}</span>"
        )
        if getattr(author, "bot", False):
            html += "<div class='app-badge' data-toggle='tooltip' title='Verified Bot'>BOT</div>"
        html += f"<code class='userid'>({author.id})</code></div>"
    if msg.content:
        text = await parse_mentions(interaction, parse_markdown(msg.content), names)
        html += f"<div class='text'>{text}</div>"
    for attachment in msg.attachments:
        html += attachment_html(attachment)
    for embed in msg.embeds:
        html += await embed_html(interaction, embed, names)
    return html + "</div></div>"


async def get_transcript(interaction, user):
    """Gives the ticket's history as a web page, who wrote in it and how often."""
    messages = [message async for message in interaction.channel.history(limit=None)]
    parts = [transcript_head(interaction, user, messages)]
    counts = defaultdict(int)
    names = {}
    last_author = None
    for msg in reversed(messages):
        if msg.author != interaction.client.user:
            counts[msg.author] += 1
        grouped = last_author == msg.author.id
        parts.append(await message_html(interaction, msg, grouped, names))
        last_author = msg.author.id
    parts.append("</div></body></html>")
    return "".join(parts), list(counts), counts


SUMMARY_PROMPT = (
    "The following is the entire history of the ticket in a Discord server for a user. "
    "Please summarise the entire interaction into 1 sentence. "
    "Only give 1 response option. Do not output additional text such as 'Here is the summary:'. "
    "Do not include any metadata or user info. Only focus on the conversation content.\n\n"
    "Full transcript:\n"
)
CONFIRMED = f"{YES} Closing this ticket."


async def summary_of(page: str) -> str:
    """Gives the AI's one-sentence summary of a transcript."""
    try:
        return await generate(SUMMARY_PROMPT + page.split("<!DOCTYPE html>")[1])
    except Exception as error:
        print(error)
        return "No summary available."


async def ticket_topic(channel):
    """Gives the title of the embed a ticket starts with."""
    async for first in channel.history(limit=1, oldest_first=True):
        return first.embeds[0].title if first.embeds else None
    return None


def closed_log(interaction, user, involved, counts) -> discord.Embed:
    """Gives the log entry for a closed ticket, before its topic, link and summary."""
    closer = interaction.user.mention
    if user:
        embed = discord.Embed(
            title="Ticket Closed",
            description=f"{user.mention}'s ticket was closed by {closer}.",
            color=0xE44D41,
        )
        with_author(embed, user.name, user.avatar)
        embed.set_footer(text=f"Ticket ID: {interaction.channel.id}")
    else:
        embed = discord.Embed(
            title="Ticket Closed",
            description=(
                f"A ticket whose owner could not be found was closed by {closer}."
            ),
            color=0xE44D41,
        )
    people = "\n".join(f"- {one.mention} `({counts[one]})`" for one in involved)
    embed.add_field(name="Members Involved", value=people or "None", inline=True)
    return stamped(embed)


async def log_closure(interaction, embed, page: str):
    """Posts the transcript to the server's log and the global one; gives its link."""
    data = page.encode("utf-8")
    name = f"{interaction.channel.id}.html"
    summary = await summary_of(page)
    embed.add_field(name="Ticket Topic", value=await ticket_topic(interaction.channel))
    log = await log_channel(interaction.guild)
    url = None
    if log:
        sent = await log.send(embed=embed, file=discord.File(io.BytesIO(data), name))
        checksum = hashlib.sha256(data + str(log.id).encode()).hexdigest()[:20]
        url = f"https://fischl.app/logs/{log.id}-{sent.id}-{checksum}"
        embed.add_field(name="Transcript Link", value=url, inline=False)
    embed.add_field(name="Ticket Summary", value=summary)
    if log:
        await sent.edit(embed=embed)
    embed.title = f"Ticket Closed in {interaction.guild.name}"
    await send_global_log(
        interaction.client, embed, file=discord.File(io.BytesIO(data), name)
    )
    return url


async def tell_owner(interaction, user, closing_message, view) -> None:
    """Tells the ticket's owner it is closed and takes the channel away from them."""
    guild = interaction.guild
    embed = discord.Embed(
        title="Ticket Closed",
        description=f"Your ticket in **{guild.name}** is now closed.",
        color=0xE44D41,
    )
    embed.set_footer(text="You can open a new ticket whenever you need more help.")
    if closing_message:
        embed.description += f"\n\n> {closing_message}"
    try:
        await user.send(embed=stamped(embed), view=view)
    except Exception:
        pass
    try:
        await interaction.channel.set_permissions(
            user, send_messages=False, read_messages=False, attach_files=False
        )
    except Exception:
        pass


async def perform_ticket_close(interaction: discord.Interaction, closing_message=None):
    """Closes the ticket once, however many confirmations arrive together."""
    channel, closing = interaction.channel, underway(interaction.client, "closing")
    if channel.id in closing or is_closed(channel):
        return
    closing.add(channel.id)
    try:
        await close_ticket(interaction, closing_message)
        interaction.client.dispatch(
            "usage", "ticket", "closed", interaction.guild_id, interaction.user.id
        )
    finally:
        closing.discard(channel.id)


async def close_ticket(interaction: discord.Interaction, closing_message=None):
    """Closes the ticket: transcript, logs, a DM to its owner and the staff panel."""
    channel = interaction.channel
    farewell = await channel.send(
        embed=notice("Closing Ticket", "Saving the transcript and closing this ticket.")
    )
    try:
        user = await interaction.client.fetch_user(owner_of(channel))
    except Exception:
        user = None
    try:
        page, involved, counts = await get_transcript(interaction, user)
        embed = closed_log(interaction, user, involved, counts)
        url = await log_closure(interaction, embed, page)
    except Exception:
        with contextlib.suppress(discord.HTTPException):
            await farewell.edit(embed=notice("Ticket Not Closed", NOT_CLOSED))
        raise
    if closing_message is None:
        closing_message = await read(f"/Ticket Closing Messages/{channel.id}")
    if user:
        view = link_view("View Transcript", url, "📜") if url else View()
        await tell_owner(interaction, user, closing_message, view)
    await farewell.delete()
    closer = interaction.user.mention
    if user:
        embed = discord.Embed(
            title="Ticket Closed",
            description=(
                f"{closer} closed this ticket. {user.mention} can no longer see it."
            ),
            color=0xE44D41,
        )
        if closing_message:
            shown = closing_message
            if len(shown) > CLOSING_LIMIT:
                shown = f"{shown[: CLOSING_LIMIT - 3]}..."
            embed.add_field(name="Closing Message", value=shown, inline=False)
    else:
        embed = discord.Embed(
            title="Ticket Closed",
            description=f"{closer} closed this ticket. Its owner could not be found.",
            color=0xE44D41,
        )
    await channel.send(embed=embed)
    embed = discord.Embed(
        title="Staff Controls",
        description="Reopen or delete this ticket.",
        color=0xE44D41,
    )
    view = TicketAdminButtons()
    if url:
        view.add_item(
            Button(
                style=discord.ButtonStyle.link,
                label="View Transcript",
                emoji="📜",
                url=url,
            )
        )
    await channel.send(embed=embed, view=view)
    await channel.edit(topic=f"{CLOSED_MARK} {channel.topic}")


def confirmed() -> discord.Embed:
    """Gives the green line shown once a closure is confirmed."""
    return discord.Embed(description=CONFIRMED, color=discord.Color.green())


class ClosingMessageModal(Modal):
    """Asks staff for the message the owner gets with the closure."""

    def __init__(self):
        super().__init__(title="Set Closing Message")
        self.add_item(
            TextInput(
                label="Closing Message",
                placeholder="Sent to the ticket's owner with the closure",
                style=discord.TextStyle.paragraph,
                required=True,
            )
        )

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.edit_message(embed=confirmed(), view=None)
        await perform_ticket_close(interaction, self.children[0].value)

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        """Tells the member the form failed and keeps the details in the log."""
        await failed(interaction, error)


class SetClosingMessageButton(Button):
    """Lets staff close the ticket with a message of their own."""

    def __init__(self):
        super().__init__(label="Set Closing Message")

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(ClosingMessageModal())


class ConfirmCloseTicketButtons(View):
    """Asks whether the ticket should really be closed."""

    def __init__(
        self,
        override_closing_message=None,
        ticket_owner_id=None,
        interaction_user_id=None,
    ):
        super().__init__(timeout=None)
        self.override_closing_message = override_closing_message
        staff = ticket_owner_id is not None and interaction_user_id is not None
        if staff and interaction_user_id != ticket_owner_id:
            self.add_item(SetClosingMessageButton())

    @discord.ui.button(
        label="Close Ticket", style=discord.ButtonStyle.red, custom_id="yes"
    )
    async def yes(self, interaction: discord.Interaction, button: Button):
        await interaction.response.edit_message(embed=confirmed(), view=None)
        await perform_ticket_close(interaction, self.override_closing_message)

    @discord.ui.button(
        label="Cancel", style=discord.ButtonStyle.secondary, custom_id="no"
    )
    async def red(self, interaction: discord.Interaction, button: Button):
        await interaction.response.edit_message(
            content=CANCELLED, embed=None, view=None
        )


async def snippet_autocomplete(
    interaction: discord.Interaction, current: str
) -> list[app_commands.Choice[str]]:
    """Offers the server's snippet aliases that hold what was typed."""
    snippets = await read(f"/Ticket Snippets/{interaction.guild.id}") or {}
    return [
        app_commands.Choice(name=alias, value=alias)
        for alias in snippets
        if current.lower() in alias.lower()
    ][:25]


@app_commands.guild_only()
class Ticket(commands.GroupCog, name="ticket"):
    """The /ticket commands."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        super().__init__()

    async def cog_app_command_error(self, interaction, error):
        await failed(interaction, error)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        """Lets every use through, after keeping the command's ID for mentions."""
        remember_command(interaction)
        return True

    @app_commands.command(
        name="notify",
        description="DM the ticket's owner that their ticket needs a reply",
    )
    @app_commands.describe(message="A message to include in the DM")
    async def ticket_notify(
        self, interaction: discord.Interaction, message: str = None
    ) -> None:
        channel, guild = interaction.channel, interaction.guild
        message = "" if message is None else f"\n\n> {message}"
        try:
            user = await interaction.client.fetch_user(owner_of(channel))
        except Exception:
            return await interaction.response.send_message(NOT_A_TICKET, ephemeral=True)
        if interaction.user.id == user.id:
            return await interaction.response.send_message(
                f"{NO} You can't notify yourself.", ephemeral=True
            )
        embed = discord.Embed(
            title="Your Ticket Needs a Reply",
            description=(
                f"Your ticket in **{guild.name}** is waiting for a reply from"
                f" you.{message}\n\nIf your issue is solved, please say so in the"
                " ticket so staff can close it."
            ),
            color=0xE44D41,
        )
        try:
            view = ticket_link(channel, emoji="🎫")
            await user.send(embed=stamped(embed), view=view)
        except Exception:
            return await interaction.response.send_message(
                f"{NO} I couldn't DM {user.mention}. Their DMs may be closed.",
                ephemeral=True,
            )
        await interaction.response.send_message(
            f"{YES} {user.mention} was notified by DM."
        )

    @app_commands.command(
        name="delete", description="Delete this closed ticket channel"
    )
    @app_commands.checks.bot_has_permissions(manage_channels=True)
    @app_commands.checks.has_permissions(manage_channels=True)
    async def ticket_delete(self, interaction: discord.Interaction) -> None:
        if closed_owner_of(interaction.channel) is None:
            return await interaction.response.send_message(
                f"{NO} This only works in a closed ticket. Close the ticket first.",
                ephemeral=True,
            )
        await interaction.response.send_message(embed=notice(*DELETING))
        await delete_soon(interaction.channel)

    @app_commands.command(
        name="close",
        description="Close this ticket and hide it from its owner",
    )
    @app_commands.describe(
        closing_message="A closing message for the ticket's owner (staff only)"
    )
    async def ticket_close(
        self, interaction: discord.Interaction, closing_message: str = None
    ) -> None:
        await ask_to_close(interaction, closing_message)

    @app_commands.command(
        name="panels",
        description="Create, edit and post the panels members open tickets from",
    )
    @app_commands.checks.bot_has_permissions(manage_channels=True)
    @app_commands.checks.has_permissions(manage_channels=True)
    async def ticket_panels(self, interaction: discord.Interaction) -> None:
        builder = importlib.import_module(f"{__package__}.builder")
        await builder.PanelsPanel.open(interaction)

    @app_commands.command(
        name="add", description="Add a member to this ticket (staff only)"
    )
    @app_commands.describe(user="The member to add")
    @app_commands.checks.has_permissions(manage_channels=True)
    async def ticket_add(self, interaction: discord.Interaction, user: discord.Member):
        channel = interaction.channel
        owner_id = owner_of(channel)
        if owner_id is None:
            return await interaction.response.send_message(NOT_A_TICKET, ephemeral=True)
        await channel.set_permissions(user, read_messages=True, send_messages=True)
        embed = discord.Embed(
            description=f"{user.mention} has been added to this ticket.", color=0x00FF00
        )
        await interaction.response.send_message(embed=embed)
        log = await log_channel(interaction.guild)
        if not log:
            return
        try:
            owner = await interaction.client.fetch_user(owner_id)
            whose = f"{owner.mention}'s ticket."
        except Exception:
            whose = "a ticket created by someone who left the server."
        embed = discord.Embed(
            title="Member Added",
            description=(
                f"{user.mention} was added by {interaction.user.mention} to {whose}"
            ),
            color=0x6B9F6B,
        )
        embed.set_footer(text=f"Ticket ID: {channel.id}")
        await log.send(embed=embed, view=ticket_link(channel))

    @app_commands.command(
        name="create",
        description="Open a ticket for a member (staff only, skips cooldown and blacklist)",
    )
    @app_commands.describe(user="The member to open a ticket for")
    @app_commands.checks.has_permissions(manage_channels=True)
    async def ticket_create(
        self, interaction: discord.Interaction, user: discord.Member
    ):
        await interaction.response.defer(ephemeral=True, thinking=True)
        guild, staff = interaction.guild, interaction.user
        _, config = await server_config(guild.id)
        category = guild.get_channel(config["Category ID"]) if config else None
        if not category:
            return await interaction.followup.send(NOT_SET_UP, ephemeral=True)
        existing = ticket_of(category, user.id)
        if existing:
            return await interaction.followup.send(
                content=(
                    f"{NO} {user.mention} already has an open ticket at"
                    f" <#{existing.id}>."
                ),
                ephemeral=True,
            )
        key, opening = (guild.id, user.id), underway(interaction.client, "opening")
        if key in opening:
            return await interaction.followup.send(
                f"{NO} {user.mention}'s ticket is already being created.",
                ephemeral=True,
            )
        opening.add(key)
        try:
            channel = await open_channel(guild, category, user, f"{user.name}")
        except Exception:
            return await interaction.followup.send(
                content=MISSING_PERMISSIONS, ephemeral=True
            )
        finally:
            opening.discard(key)
        embed = discord.Embed(
            title="Ticket Created",
            description=(
                f"{staff.mention} created a new ticket for {user.mention}"
                f" <t:{int(now().timestamp())}:R>."
            ),
            color=discord.Colour.green(),
        )
        embed.add_field(name="Ticket Topic", value="Created by server staff")
        stamped(with_author(embed, user.name, user.avatar))
        embed.set_footer(text=f"Ticket ID: {channel.id}")
        log = guild.get_channel(config["Log Channel ID"])
        if log:
            await log.send(embed=embed, view=ticket_link(channel))
        embed.title = f"Ticket Created in {guild.name}"
        await send_global_log(interaction.client, embed)
        hint = CLOSE_HINT.format(await mention(interaction.client, "close"))
        first = discord.Embed(
            title="New Ticket",
            description=(
                f"{staff.mention} opened this ticket for {user.mention}.\n{hint}"
            ),
            color=discord.Colour.gold(),
        )
        ping = STAFF_PING if guild.id == STAFF_PING_SERVER else ""
        await channel.send(
            f"**{user.mention}, welcome!** {ping}",
            embed=user_fields(stamped(first), user, channel),
            view=CloseTicketButton(),
        )
        try:
            await user.send(
                f"Staff in **{guild.name}** opened a ticket for you and would like a"
                f" reply.\n{REPLY} <#{channel.id}>"
            )
            status = "They were notified by DM."
        except Exception:
            status = "I couldn't DM them."
        await interaction.followup.send(
            content=(
                f"{YES} Ticket for {user.mention} created at <#{channel.id}>. {status}"
            ),
            ephemeral=True,
        )

    @app_commands.command(
        name="snippet", description="Send a prewritten reply in this ticket"
    )
    @app_commands.describe(
        alias="The snippet to send",
        anonymous="Hide who sent it",
        ping="Ping the ticket's owner",
    )
    @app_commands.autocomplete(alias=snippet_autocomplete)
    async def ticket_snippet(
        self,
        interaction: discord.Interaction,
        alias: str,
        anonymous: bool = False,
        ping: bool = False,
    ) -> None:
        channel, user = interaction.channel, interaction.user
        owner_id = owner_of(channel)
        refused = None
        if (getattr(channel, "topic", None) or "").startswith(CLOSED_MARK):
            refused = f"{NO} This ticket is closed, so snippets can't be sent here."
        elif owner_id is None:
            refused = NOT_A_TICKET
        elif owner_id == user.id:
            refused = f"{NO} You can't send snippets in your own ticket."
        if refused:
            return await interaction.response.send_message(refused, ephemeral=True)
        snippets = await read(f"/Ticket Snippets/{interaction.guild.id}") or {}
        response = snippets.get(alias)
        if not response:
            return await interaction.response.send_message(
                f"{NO} There is no snippet called **{alias}**.", ephemeral=True
            )
        embed = discord.Embed(color=discord.Color.gold())
        if not anonymous:
            embed.set_author(
                name=f"Sent by {user.name}",
                icon_url=user.avatar.url if user.avatar else None,
            )
        content = (f"<@{owner_id}> " if ping else "") + response
        await channel.send(content=content, embed=embed)
        await interaction.response.send_message(
            f"{YES} Snippet **{alias}** sent.", ephemeral=True
        )

    @app_commands.command(
        name="settings", description="Set up and manage tickets in this server"
    )
    @app_commands.checks.bot_has_permissions(manage_channels=True)
    @app_commands.checks.has_permissions(manage_guild=True)
    async def ticket_settings(self, interaction: discord.Interaction) -> None:
        await TicketPanel.open(interaction)


UNITS = (("d", 86400), ("h", 3600), ("m", 60), ("s", 1))
BAD_KEY = re.compile(r"[.$#\[\]/]")
FIELD_LIMIT = 1024
START_TICKETS = (
    "Press **Turn On** to create a ticket category and a log channel. You can change"
    " both later."
)
PANEL_COMMANDS = (
    "Create, edit and post ticket panels with {}. Need help? Join the"
    " [support server](https://discord.gg/BXkc8CC4uJ)."
)
COOLDOWN_HINT = "1d2h30m is 1 day, 2 hours and 30 minutes. Leave empty for none."
# Each page of the settings panel: its title, its emoji, what it is for and its tab.
PAGES = {
    "settings": (
        "Tickets",
        "🎫",
        "Members open a ticket from a panel, and staff answer in a private channel.",
        "Settings",
        "⚙️",
    ),
    "access": (
        "Role Access",
        "👥",
        "Roles that can see and manage tickets.",
        "Role Access",
        "👥",
    ),
    "blacklist": (
        "Blacklist",
        "🚫",
        "Members on this list can't open tickets.",
        "Blacklist",
        "🚫",
    ),
    "snippets": (
        "Snippets",
        "📝",
        "Prewritten replies staff can send with {}.",
        "Snippets",
        "📝",
    ),
}
DISABLE_WARNING = (
    "This deletes this server's ticket settings, saved panels, snippets, blacklist"
    " and cooldowns. Posted panels stop working and existing ticket channels stay"
    " until you delete them.\n\n**This cannot be undone.**"
)
# What a server keeps besides its settings record; all of it goes when tickets are disabled.
SERVER_PATHS = (
    "Ticket Panels",
    "Ticket Blacklist",
    "Ticket Instructions",
    "Ticket Snippets",
    "Tickets Cooldown",
)


def cooldown_parts(seconds: int) -> list:
    """Splits seconds into parts like 1d, 2h, 30m and 5s, leaving out the empty ones."""
    parts = []
    for letter, size in UNITS:
        count, seconds = divmod(seconds, size)
        if count > 0:
            parts.append(f"{count}{letter}")
    return parts


def cooldown_seconds(text: str) -> int:
    """Reads a duration like 1d2h30m into seconds."""
    total = 0
    for letter, size in UNITS:
        found = re.search(rf"(\d+){letter}", text)
        if found:
            total += int(found.group(1)) * size
    return total


def shortened(lines: str) -> str:
    """Cuts a list at the last whole line that fits."""
    if len(lines) <= FIELD_LIMIT:
        return lines
    return lines[: lines.rfind("\n", 0, FIELD_LIMIT - 3)] + "\n..."


def push_config(data: dict) -> None:
    """Stores a new server's settings."""
    db.reference("/Tickets").push().set(data)


class TicketPanel(layout.Panel):
    """The /ticket settings panel: the settings, role access, the blacklist and the snippets."""

    start = START_TICKETS

    def __init__(self, interaction: discord.Interaction):
        super().__init__(interaction)
        # The page that is open, a key of PAGES.
        self.shown = "settings"
        # What the open page's select has picked: a role, a member's ID or a snippet's alias.
        self.chosen = None
        self.client = interaction.client
        # The running bot's own /ticket commands as mentions, once `load` asked for them.
        self.commands = {}

    title = property(lambda self: PAGES[self.shown][0])
    emoji = property(lambda self: PAGES[self.shown][1])
    intro = property(
        lambda self: PAGES[self.shown][2].format(self.commands.get("snippet"))
    )
    status = property(lambda self: self.shown == "settings")

    async def load(self):
        """Reads the server's settings, panels, blacklist and snippets; tickets are on once the server has settings."""
        guild_id = self.guild.id
        (self.key, self.config), self.panels, self.blacklisted, self.snippets = (
            await asyncio.gather(
                server_config(guild_id),
                read(f"/Ticket Panels/{guild_id}"),
                read(f"/Ticket Blacklist/{guild_id}"),
                read(self.path()),
            )
        )
        self.on = bool(self.config)
        if not self.on:
            self.shown = "settings"
        for name in ("panels", "snippet"):
            self.commands[name] = await mention(self.client, name)

    def settings(self):
        """Lists the open page."""
        return getattr(self, f"{self.shown}_page")() if self.on else []

    def tabs(self):
        """Gives the four pages, once tickets are on."""
        if not self.on:
            return []
        return [
            self.tab(
                page[3],
                functools.partial(self.show, name),
                name == self.shown,
                emoji=page[4],
            )
            for name, page in PAGES.items()
        ]

    async def show(self, name, interaction):
        """Opens a page with nothing picked."""
        self.shown, self.chosen = name, None

    def off_warning(self):
        """Names what turning off deletes."""
        return DISABLE_WARNING

    async def turn_on(self, interaction):
        """Makes the ticket category and log channel and stores the server's settings."""
        guild, me = self.guild, interaction.client.user
        _, data = await server_config(guild.id)
        if data:
            return
        category = await guild.create_category("Tickets")
        log = await guild.create_text_channel("ticket-logs", category=category)
        for channel in (category, log):
            await channel.set_permissions(me, read_messages=True, manage_channels=True)
        for channel in (category, log):
            await channel.set_permissions(guild.default_role, read_messages=False)
        data = {
            "Server Name": guild.name,
            "Server ID": guild.id,
            "Category ID": category.id,
            "Log Channel ID": log.id,
            "Ping Role ID": None,
            "Cooldown": 0,
        }
        await asyncio.to_thread(push_config, data)

    async def turn_off(self, interaction):
        """Deletes the server's settings, panels, snippets, blacklist and cooldowns."""
        guild_id = self.guild.id
        key, _ = await server_config(guild_id)
        paths = [f"/{path}/{guild_id}" for path in SERVER_PATHS]
        if key:
            paths.append(f"/Tickets/{key}")
        await asyncio.gather(*map(remove, paths))

    def settings_page(self):
        """Lists the category, the log channel, the ping role and the cooldown, then the counts."""
        config, guild = self.config, self.guild
        category = guild.get_channel(config.get("Category ID") or 0)
        log = guild.get_channel(config.get("Log Channel ID") or 0)
        role = guild.get_role(config.get("Ping Role ID") or 0)
        seconds = config.get("Cooldown", 0)
        typed = layout.box(
            "Cooldown Duration",
            "".join(cooldown_parts(seconds)),
            required=False,
            placeholder="1d2h30m",
        )
        saved = self.panels or {}
        return [
            layout.Setting(
                "Category",
                category.mention if category else "Not set",
                self.picker(
                    pickers.channel_select(
                        category,
                        types=(discord.ChannelType.category,),
                        clearable=False,
                        placeholder="Select the ticket category",
                        custom_id="category_select",
                    ),
                    "Category ID",
                    "category",
                ),
            ),
            layout.Setting(
                "Log Channel",
                log.mention if log else "Not set",
                self.picker(
                    pickers.channel_select(
                        log,
                        clearable=False,
                        placeholder="Select the log channel",
                        custom_id="log_select",
                    ),
                    "Log Channel ID",
                    "channel",
                ),
            ),
            layout.Setting(
                "Ping Role",
                role.mention if role else "Not set",
                self.picker(
                    pickers.role_select(
                        role,
                        clearable=False,
                        placeholder="Select a ping role (optional)",
                        custom_id="role_select",
                    ),
                    "Ping Role ID",
                    "role",
                ),
            ),
            layout.Setting(
                "Cooldown",
                self.format_cooldown(seconds),
                self.form(
                    "Change Cooldown",
                    "Set Cooldown",
                    [typed],
                    self.set_cooldown,
                    COOLDOWN_HINT,
                ),
            ),
            layout.Heading("Overview"),
            layout.Setting("Dropdown Panels", f"`{len(saved.get('dropdown') or {})}`"),
            layout.Setting("Button Panels", f"`{len(saved.get('button') or {})}`"),
            layout.Setting("Access Roles", f"`{len(self.get_access_roles())}`"),
            layout.Setting("Blacklisted Members", f"`{len(self.blacklisted or {})}`"),
            layout.Note(PANEL_COMMANDS.format(self.commands["panels"])),
        ]

    def picker(self, select, name: str, what: str):
        """Makes a select save what is picked under this setting, unless the server no longer has it."""
        find = self.guild.get_role if what == "role" else self.guild.get_channel

        def problem(chosen):
            if not find(chosen.id):
                return f"{NO} I couldn't find that {what}. Pick another one."

        save = functools.partial(self.save, name)
        select.callback = functools.partial(self.pick, select, problem, save)
        return select

    def format_cooldown(self, seconds) -> str:
        """Gives a cooldown as words."""
        return ", ".join(cooldown_parts(seconds)) or "No cooldown"

    def get_access_roles(self) -> list:
        """Gives the roles that can read the ticket category."""
        guild = self.guild
        category = guild.get_channel((self.config or {}).get("Category ID") or 0)
        if not category:
            return []
        return [
            role
            for role in guild.roles
            if role != guild.default_role
            and category.permissions_for(role).read_messages
        ]

    async def save(self, name, interaction, chosen):
        """Saves one setting: a picked channel or role by its ID, anything else as it is."""
        key, _ = await server_config(self.guild.id)
        if key:
            await write(f"/Tickets/{key}/{name}", getattr(chosen, "id", chosen))

    async def set_cooldown(self, interaction, typed):
        """Saves how long a member waits between two tickets."""
        await self.save("Cooldown", interaction, cooldown_seconds(typed.strip()))

    async def choose(self, interaction, chosen):
        """Keeps what the open page's select picked, for its buttons to act on."""
        self.chosen = chosen

    async def chosen_or_ask(self, interaction, what: str):
        """Gives what was picked in the select; asks for a choice when nothing was."""
        if not self.chosen:
            await say(interaction, f"{NO} Select a {what} first.")
        return self.chosen

    def access_page(self):
        """Lists the roles that see tickets, and gives or takes that access."""
        roles = self.get_access_roles()
        picked = self.chosen.id if self.chosen else None
        controls = [
            self.role_select(self.choose, picked, assignable=False),
            self.button("Add Access", self.grant),
            self.button("Remove Access", self.revoke),
        ]
        listed = shortened("\n".join(f"- {role.mention}" for role in roles))
        return [
            layout.Setting("Access Roles", f"`{len(roles)}`", controls),
            listed or "No roles yet",
        ]

    async def set_access(self, interaction, **permissions):
        """Changes what the picked role may do in the ticket category."""
        role = await self.chosen_or_ask(interaction, "role")
        category = self.guild.get_channel(self.config.get("Category ID") or 0)
        if role and category:
            await category.set_permissions(role, **permissions)

    async def grant(self, interaction):
        """Lets the picked role see and manage tickets."""
        await self.set_access(
            interaction,
            read_messages=True,
            send_messages=True,
            manage_messages=True,
            read_message_history=True,
        )

    async def revoke(self, interaction):
        """Takes the picked role's ticket access away."""
        await self.set_access(interaction, read_messages=None, send_messages=None)

    def blacklist_page(self):
        """Lists who may not open tickets, and adds or removes members."""
        users = [f"- <@{user_id}> ({user_id})" for user_id in self.blacklisted or {}]
        select = UserSelect(placeholder="Select a member", min_values=0)
        if self.chosen:
            kind = discord.SelectDefaultValueType.user
            select.default_values = [
                discord.SelectDefaultValue(id=self.chosen, type=kind)
            ]
        select.callback = functools.partial(self.pick_member, select)
        controls = [
            select,
            self.button("Add Member", self.blacklist),
            self.button("Remove Member", self.unblacklist),
        ]
        listed = users[:10] or ["No one is blacklisted"]
        if len(users) > 10:
            listed.append(f"Plus {len(users) - 10} more")
        return [
            layout.Setting("Blacklisted Members", f"`{len(users)}`", controls),
            "\n".join(listed),
        ]

    async def pick_member(self, select, interaction):
        """Keeps the picked member's ID."""
        picked = interaction.data.get("values") or [0]
        await self.act(self.choose, interaction, int(picked[0]))

    async def set_blacklisted(self, interaction, blocked: bool):
        """Puts the picked member on the blacklist or takes them off."""
        user_id = await self.chosen_or_ask(interaction, "member")
        if not user_id:
            return
        path = f"/Ticket Blacklist/{self.guild.id}/{user_id}"
        await (write(path, True) if blocked else remove(path))

    async def blacklist(self, interaction):
        """Stops the picked member from opening tickets."""
        await self.set_blacklisted(interaction, True)

    async def unblacklist(self, interaction):
        """Lets the picked member open tickets again."""
        await self.set_blacklisted(interaction, False)

    def path(self, alias: str = "") -> str:
        """Gives where the server's snippets, or one of them, are kept."""
        return f"/Ticket Snippets/{self.guild.id}/{alias}".rstrip("/")

    def snippets_page(self):
        """Lists the server's prewritten answers, to add, edit or remove one."""
        snippets = self.snippets or {}
        controls = [self.opener("Add Snippet", self.add_snippet)]
        if snippets:
            options = [
                discord.SelectOption(
                    label=alias,
                    value=alias,
                    description=response[:50],
                    default=alias == self.chosen,
                )
                for alias, response in list(snippets.items())[:SNIPPET_LIMIT]
            ]
            select = Select(
                placeholder="Select a snippet to edit or remove", options=options
            )
            select.callback = functools.partial(self.pick_snippet, select)
            controls = [
                select,
                *controls,
                self.opener("Edit Snippet", self.edit_snippet),
                self.button("Remove Snippet", self.remove_snippet),
            ]
        listed = "\n".join(
            f"- **{alias}**: {response[:50]}{'...' if len(response) > 50 else ''}"
            for alias, response in snippets.items()
        )
        return [
            layout.Setting(
                "Current Snippets", f"`{len(snippets)}/{SNIPPET_LIMIT}`", controls
            ),
            shortened(listed) or "No snippets yet",
        ]

    def opener(self, label, handler) -> Button:
        """Gives a button whose handler answers the press itself, with a form or a refusal."""
        made = Button(label=label, style=layout.tone(label))
        made.callback = handler
        return made

    async def pick_snippet(self, select, interaction):
        """Keeps the picked snippet's alias."""
        await self.act(self.choose, interaction, select.values[0])

    def boxes(self, alias="", response="") -> list:
        """Gives the two boxes of the snippet form."""
        return [
            layout.box(
                "Alias", alias, placeholder="Short name for the snippet", max_length=50
            ),
            layout.box(
                "Response",
                response,
                long=True,
                placeholder="The prewritten response",
                max_length=2000,
            ),
        ]

    async def add_snippet(self, interaction):
        """Asks for a new snippet, unless the server has as many as it can."""
        snippets = await read(self.path()) or {}
        if len(snippets) >= SNIPPET_LIMIT:
            return await say(
                interaction,
                f"{NO} A server can have at most {SNIPPET_LIMIT} snippets. Remove"
                " one first.",
            )
        save = functools.partial(self.save_snippet, None)
        await self.show_form("Add Snippet", self.boxes(), save, interaction)

    async def edit_snippet(self, interaction):
        """Asks for the picked snippet's new alias and text."""
        alias = await self.chosen_or_ask(interaction, "snippet")
        if not alias:
            return
        response = await read(self.path(alias)) or ""
        save = functools.partial(self.save_snippet, alias)
        boxes = self.boxes(alias, response)
        await self.show_form("Edit Snippet", boxes, save, interaction)

    async def save_snippet(self, old_alias, interaction, alias, response):
        """Saves a snippet under its alias, moving it when the alias changed."""
        alias, response = alias.strip(), response.strip()
        if not alias or not response:
            return await say(interaction, f"{NO} Enter both an alias and a response.")
        if BAD_KEY.search(alias):
            return await say(
                interaction,
                f"{NO} That alias has a character I can't save. Use letters, numbers,"
                " spaces, - and _.",
            )
        if old_alias and old_alias != alias:
            await remove(self.path(old_alias))
            self.chosen = None
        await write(self.path(alias), response)

    async def remove_snippet(self, interaction):
        """Asks before removing the picked snippet."""
        alias = await self.chosen_or_ask(interaction, "snippet")
        if not alias:
            return
        question = f"The snippet **{alias}** and its text will be removed."
        press = await self.ask(interaction, question, "Remove Snippet")
        if press is None:
            return
        await press.response.defer()
        await remove(self.path(alias))
        self.chosen = None
        with contextlib.suppress(discord.HTTPException):
            await press.edit_original_response(
                content=f"{YES} Snippet **{alias}** removed.", view=None
            )


async def setup(bot: commands.Bot) -> None:
    bot.add_dynamic_items(ExtraTicketButton, ConfirmTicketButton)
    await bot.add_cog(Ticket(bot))
