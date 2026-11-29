"""The posted partner panel: its data on Firebase, its embeds, and the requests its button opens."""

import asyncio
import datetime
import re
from typing import List

import aiohttp
import discord
from discord.ui import Button, Modal, TextInput, View
from firebase_admin import db

from utils.commands import SlashCommand
from utils.replies import NO, YES, log, say, soon

BLURPLE = "#5865F2"
NO_ICON = "https://encrypted-tbn0.gstatic.com/images?q=tbn:ANd9GcTEkPA5_-j6SudIbSZh-ExIs1eSeuCYIIRthjHfg0P2dbwUH2E&s"
# The most embeds Discord takes in one message.
EMBEDS_PER_MESSAGE = 10
BAD_INVITE = f"{NO} That invite link isn't valid. Check it and try again."
INVITE_UNCHECKED = (
    f"{NO} I couldn't check that invite link. Please try again in a moment."
)


def ref(name, guild_id):
    """Gives one server's part of the partnership data; BrawlKit keeps its own here too."""
    return db.reference(f"Partner/{name}/{guild_id}")


async def read(name, guild_id):
    """Reads one server's part of the partnership data without holding the bot up."""
    return await asyncio.to_thread(ref(name, guild_id).get)


def color(text):
    """Turns a hex code like #5865F2 into a number."""
    return int(text.lstrip("#"), 16)


def is_color(text):
    """Says whether the text is a hex code the panel can use as a color."""
    return bool(re.fullmatch(r"(#*|0[xX])[0-9a-fA-F]{1,6}", text))


def not_set_up():
    """Gives the refusal for a server that has not turned partnerships on."""
    return f"{NO} The partnership system isn't set up in this server yet. An admin can turn it on with {SlashCommand('partner settings')}."


def updated(result):
    """Says whether the line from updating a panel reports a success."""
    return bool(result) and result.startswith(YES)


def trouble(result):
    """Gives the panel's failure line, or nothing when the panel is fine."""
    return "" if result is None or updated(result) else result


def plural(count, word):
    """Gives "1 message" or "2 messages"."""
    return f"{count} {word}{'s' if count != 1 else ''}"


def edge(section, colour, title, name):
    """Builds the header or footer embed, or a hint on how to write it when it is empty."""
    embed = discord.Embed(
        title=section.get("title", None),
        description=section.get("description", None),
        color=color(section.get("color", BLURPLE)),
    )
    if embed.title is None and embed.description is None:
        embed = discord.Embed(
            title=title,
            description=f"Staff can write this embed in {SlashCommand('partner settings')}. Press **Manage Panel**, then **Edit {name}**.",
            color=colour,
        )
    if "thumbnail" in section:
        embed.set_thumbnail(url=section["thumbnail"])
    if "image" in section:
        embed.set_image(url=section["image"])
    return embed


def link(partner, group):
    """Gives a partner's line on the panel; an all-digit invite is a bot's ID."""
    url = (
        f"https://discord.com/oauth2/authorize?client_id={partner['invite']}"
        if partner["invite"].isdigit()
        else f"https://discord.gg/{partner['invite']}"
    )
    return f"{group.get('prefix', '')} [{partner['name']}]({url}) {group.get('suffix', '')}"


def letter_fields(partners, group):
    """Splits a group's sorted partners into fields named by their first letters."""
    fields = []
    first, start = "A", 0
    while first <= "Z" and start < len(partners):
        while start < len(partners) and partners[start]["name"][0].upper() < first:
            start += 1
        if start == len(partners):
            break

        lines, length, end = [], 0, start
        for index in range(start, len(partners)):
            line = link(partners[index], group)
            if length + len(line) + 1 > 1024:
                break
            lines.append(line)
            length += len(line) + 1
            end = index + 1
        if not lines:
            # A line too long for a field is left out; at "Z" no later letter would skip it.
            start += first == "Z"
            first = chr(ord(first) + 1) if first != "Z" else "Z"
            continue

        last = partners[end - 1]["name"][0].upper()
        fields.append([first, last, "\n".join(lines)])
        first = chr(ord(last) + 1) if last != "Z" else "Z"
        start = end

    if fields:
        fields[-1][1] = "Z"
    return [(f"{first} - {last}", value) for first, last, value in fields]


async def _build_panel_embeds(guild_id: int) -> List[discord.Embed]:
    """Builds the panel: the header, each group's partners by letter, and the footer."""
    config = ref("config", guild_id).get()
    partners = ref("partners", guild_id).get() or {}
    groups = ref("categories", guild_id).get() or {}
    sections = config.get("embed", {})
    header = sections.get("header", {})
    footer = sections.get("footer", {})
    fallback = color(header.get("color", BLURPLE))

    embeds = [edge(header, fallback, "Server Partner List", "Header")]
    for name, group in groups.items():
        members = sorted(
            (p for p in partners.values() if p.get("category") == name),
            key=lambda partner: partner["name"].lower(),
        )
        fields = letter_fields(members, group)
        for index in range(0, len(fields), 25):
            embed = discord.Embed(
                title=group.get("title", name),
                color=color(group.get("color", BLURPLE)),
            )
            if group.get("thumbnail"):
                embed.set_thumbnail(url=group["thumbnail"])
            for field, value in fields[index : index + 25]:
                embed.add_field(name=field, value=value, inline=False)
            embeds.append(embed)

    last = edge(footer, fallback, "Instructions", "Footer")
    last.set_footer(text="⚡ Panel automatically updated • Powered by Fischl")
    return embeds + [last]


def _calculate_embed_size(embed: discord.Embed) -> int:
    """Counts an embed's characters, with 100 to spare."""
    size = len(embed.title or "") + len(embed.description or "") + 100
    if embed.author:
        size += len(embed.author.name or "")
    if embed.footer:
        size += len(embed.footer.text or "")
    return size + sum(len(field.name) + len(field.value) for field in embed.fields)


def _group_embeds_by_message_limit(
    embeds: List[discord.Embed], limit: int = 6000
) -> List[List[discord.Embed]]:
    """Splits embeds into messages that each stay under Discord's size limit and its 10 embeds."""
    groups, size = [[]], 0
    for embed in embeds:
        full = len(groups[-1]) == EMBEDS_PER_MESSAGE
        if (size + _calculate_embed_size(embed) > limit or full) and groups[-1]:
            groups.append([])
            size = 0
        groups[-1].append(embed)
        size += _calculate_embed_size(embed)
    return groups if groups[-1] else []


def panel_messages(panel):
    """Gives a panel's message IDs; old panels stored only one."""
    if "message_ids" in panel:
        return panel.get("message_ids", [])
    return [panel["message_id"]] if "message_id" in panel else []


def request_view(last):
    """Gives the Request Partnership button for a panel's last message only."""
    if not last:
        return None
    view = View()
    view.add_item(PartnerRequestButton())
    return view


async def send_panel(guild_id: int, channel):
    """Posts a new panel in a channel and saves it as the one to keep updated; gives its message IDs and its number of embeds."""
    embeds = await _build_panel_embeds(guild_id)
    groups = _group_embeds_by_message_limit(embeds)
    sent = []
    for index, group in enumerate(groups):
        message = await channel.send(
            embeds=group, view=request_view(index == len(groups) - 1)
        )
        sent.append(message.id)
    ref("panels", guild_id).set({"message_ids": sent, "channel_id": channel.id})
    return sent, len(embeds)


async def _update_panel(guild_id: int, bot):
    """Rewrites a server's panel in place and gives the line to tell staff, or None."""
    config = ref("config", guild_id).get()
    panel = ref("panels", guild_id).get()
    if not config or not panel:
        return None

    channel = None
    try:
        channel = bot.get_channel(panel["channel_id"])
        if not channel:
            return None

        groups = _group_embeds_by_message_limit(await _build_panel_embeds(guild_id))
        old = panel_messages(panel)
        new = []
        for index, embeds in enumerate(groups):
            view = request_view(index == len(groups) - 1)
            message = None
            if index < len(old):
                try:
                    message = await channel.fetch_message(old[index])
                    await message.edit(embeds=embeds, view=view)
                except (discord.NotFound, discord.Forbidden):
                    message = None
            if message is None:
                message = await channel.send(embeds=embeds, view=view)
            new.append(message.id)

        for message_id in old[len(groups) :]:
            try:
                await (await channel.fetch_message(message_id)).delete()
            except (discord.NotFound, discord.Forbidden):
                pass

        ref("panels", guild_id).set(
            {"message_ids": new, "channel_id": panel["channel_id"]}
        )
        return f"{YES} Panel updated ({plural(len(groups), 'message')})."
    except Exception:
        log.exception("Partnership panel update failed in server %s", guild_id)
        return f"{NO} I couldn't update the panel. Check that I can send messages and embed links in {channel.mention if channel else 'the panel channel'}, and that every color and image link in your groups is valid. Then open {SlashCommand('partner settings')}, press **Manage Panel** and **Update Now**."


async def delete_panel(guild_id: int, bot):
    """Deletes the posted panel's messages where it still can."""
    panel = ref("panels", guild_id).get()
    if not panel:
        return
    try:
        channel = bot.get_channel(panel.get("channel_id"))
        for message_id in panel_messages(panel) if channel else ():
            try:
                await (await channel.fetch_message(message_id)).delete()
            except (discord.NotFound, discord.Forbidden):
                pass
    except Exception as e:
        print(f"[Partnership] Error deleting panel messages: {e}")


async def _log_action(
    client, guild_id: int, user: discord.User, action: str, details: dict, button=None
):
    """Posts what a member did in the server's partnership log channel."""
    channel_id = (ref("config", guild_id).get() or {}).get("log_channel")
    channel = client.get_channel(channel_id) if channel_id else None
    if not channel:
        return

    embed = discord.Embed(
        title=f"{action}",
        color=0x5865F2,
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    embed.set_author(name=str(user), icon_url=user.display_avatar.url)
    for key, value in details.items():
        embed.add_field(name=key, value=str(value), inline=False)

    view = None
    if button:
        view = View()
        view.add_item(button)
    await channel.send(embed=embed, view=view)


async def fetch_invite(code, **params):
    """Gives the status and answer for an invite; a failed detailed ask has no answer."""
    async with aiohttp.ClientSession() as session:
        async with session.get(
            f"https://discord.com/api/v9/invites/{code}", params=params or None
        ) as resp:
            if resp.status != 200 and params:
                return resp.status, None
            return resp.status, await resp.json()


async def lookup(interaction, link, server=True, **params):
    """Gives an invite's details, or tells the member why the link can't be used and gives None."""
    try:
        status, data = await fetch_invite(link.split("/")[-1], **params)
    except Exception:
        log.exception("Partnership invite check failed")
        await say(interaction, INVITE_UNCHECKED)
        return None
    if status != 200 or (server and "id" not in (data.get("guild") or {})):
        await say(interaction, BAD_INVITE)
        return None
    return data


def permanent(data):
    """Says whether an invite never expires, as text for an embed."""
    return f"{YES} Yes" if data.get("expires_at", None) is None else f"{NO} No"


async def thread_for(channel, bot_id, server_id):
    """Finds the request channel's thread, open or archived, for a server."""
    threads = channel.threads + [thread async for thread in channel.archived_threads()]
    for thread in threads:
        try:
            async for message in thread.history(limit=2, oldest_first=True):
                if message.author.id != bot_id or len(message.embeds) == 0:
                    continue
                for field in message.embeds[0].fields:
                    if field.name == "Server ID" and field.value == str(server_id):
                        return thread
        except Exception as e:
            print(e)
    return None


def thread_embed(title, data, who, user):
    """Builds the first message of a partnership thread."""
    guild = data.get("guild", {})
    embed = discord.Embed(
        title=title,
        description=f"-# - Staff can use {SlashCommand('partner status')} to update this thread and {SlashCommand('partner settings')} to add the partner to the panel.\n-# - Anyone here can use {SlashCommand('partner invite')} to invite other server representatives or staff to this thread.",
        color=0xFEE75C,
    )
    embed.add_field(name="Server ID", value=guild["id"], inline=True)
    embed.add_field(name="Server Name", value=guild.get("name"), inline=True)
    embed.add_field(
        name="Members",
        value=data.get("approximate_member_count", "Unknown"),
        inline=True,
    )
    embed.add_field(name="Permanent Server Invite", value=permanent(data), inline=True)
    embed.add_field(name=f"{who} ID", value=user.id, inline=True)
    embed.add_field(name=f"{who} Mention", value=user.mention, inline=True)
    embed.set_footer(text="Status: 🟡 Pending")
    return embed


def invite_code(url):
    """Pulls the invite code out of a link pasted in a partner list."""
    for start in ("discord.gg/", "discord.com/invite/"):
        if start in url:
            return url.split(start)[-1].split("/")[0]
    return url.rstrip("/").split("/")[-1]


async def request_channel(interaction, config):
    """Gives the channel partnership threads open in, or tells the member what is missing and gives None."""
    if not config:
        await say(interaction, not_set_up())
        return None
    channel = interaction.guild.get_channel(config.get("request_channel"))
    if not channel:
        await say(
            interaction,
            f"{NO} The request channel no longer exists. An admin can select a new one with {SlashCommand('partner settings')}.",
        )
    return channel


class PartnershipRequestModal(Modal, title="Partnership Request"):
    invite_link = TextInput(
        label="Your Server's Permanent Invite Link",
        required=True,
        placeholder="The other details are fetched automatically.",
    )

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        cooldown = ref("Cooldown", interaction.guild.id).child(str(interaction.user.id))
        waited = datetime.datetime.now().timestamp() - (cooldown.get() or 0)
        config = ref("config", interaction.guild.id).get()
        channel = await request_channel(interaction, config)
        if not channel:
            return
        wait = config.get("user_cooldown", 0)
        manager = config.get("partner_manager_role_id", None)

        if waited < wait:
            await interaction.followup.send(
                f"{NO} You can send another request {soon(wait - waited)}.",
                ephemeral=True,
            )
            return

        data = await lookup(
            interaction,
            self.invite_link.value,
            with_counts="true",
            with_expiration="true",
        )
        if not data:
            return
        code = self.invite_link.value.split("/")[-1]
        guild = data["guild"]
        icon = guild.get("icon")
        icon = (
            f"https://cdn.discordapp.com/icons/{guild['id']}/{icon}.png"
            if icon
            else NO_ICON
        )

        if ref("Blacklist", interaction.guild.id).child(guild["id"]).get():
            await interaction.followup.send(
                f"{NO} That server is blacklisted from partnerships here. If you think this is a mistake, ask the staff of this server.",
                ephemeral=True,
            )
            return

        thread = await thread_for(channel, interaction.client.user.id, guild["id"])
        if thread:
            await interaction.followup.send(
                f"{NO} That server already has a partnership thread, {thread.mention}.",
                ephemeral=True,
            )
            return

        thread = await channel.create_thread(
            name=f"🟡 {guild.get('name')}", type=discord.ChannelType.private_thread
        )
        await thread.add_user(interaction.user)

        embed = thread_embed(
            "New Partnership Request", data, "Requester", interaction.user
        )
        embed.set_thumbnail(url=icon)
        ping = f"<@&{manager}>" if manager not in [None, ""] else ""
        await thread.send(content=f"{ping} {self.invite_link}", embed=embed)

        await _log_action(
            interaction.client,
            interaction.guild.id,
            interaction.user,
            f"New Partnership Request ({guild.get('name')})",
            {
                "Server ID": guild.get("id"),
                "Server Name": guild.get("name"),
                "Invite Link": f"https://discord.gg/{code}",
                "Permanent Invite": permanent(data),
                "Members": data.get("approximate_member_count", "Unknown"),
            },
            Button(
                label="Open Thread",
                style=discord.ButtonStyle.link,
                url=thread.jump_url,
            ),
        )
        await interaction.followup.send(
            f"{YES} Your request is open in {thread.mention}.", ephemeral=True
        )
        cooldown.set(datetime.datetime.now().timestamp())


class PartnerRequestButtonView(discord.ui.View):
    def __init__(self, *, timeout=None):
        super().__init__(timeout=timeout)
        self.add_item(PartnerRequestButton())


class PartnerRequestButton(Button):
    def __init__(self):
        super().__init__(
            label="Request Partnership",
            style=discord.ButtonStyle.blurple,
            custom_id="partner_request",
        )

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(PartnershipRequestModal())


async def setup(bot):
    pass
