"""Welcome: the message new members are greeted with, its settings panel and /welcome."""

import asyncio
import collections
import contextlib
import copy
import io
import os
import tempfile
import time

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands
from discord.ui import Button, View
from firebase_admin import db

from ..Utility import designer, panels
from ..Utility.embed import link_emoji, now
from ..Utility.replies import NO, YES, failed, say, trouble

# Fischl's own channel that hosts the drawn cards; other bots cannot see it.
CARD_LOG = 1026904121237831700
# Servers whose new members also get the welcome message in a DM.
DM_COPY_SERVERS = {791534106919305226, 1363145981235036360}
BACKGROUNDS = "./assets/Welcome Image Background"
DEFAULT_ICON = "./assets/DefaultIcon.png"
CARD_SIZE = (1024, 576)
CARD_NAME = "welcome.png"
CARD_DIMMING = 0.6
LEGACY_CACHE_SECONDS = 300
COLOR_API = "https://www.thecolorapi.com/id"
HEX_DIGITS = set("0123456789abcdefABCDEF")
# The parts of the welcome message the designer edits.
PARTS = (
    "content",
    "title",
    "description",
    "color",
    "image",
    "thumbnail",
    "footer",
    "footer_icon",
    "author",
    "author_icon",
    "fields",
    "links",
)
PLACEHOLDERS = {
    "{mention}": "mentions the new member",
    "{user}": "is their username",
    "{server}": "is the server's name",
    "{count}": "is the member count",
    "{count-th}": "is the member count as 1st, 2nd, 3rd and so on",
}
# The most of a message's opening line the panel shows.
SUMMARY_LENGTH = 100
NOTHING_SENT = "New members get nothing until the channel and the message are set."
CHANNEL_GONE = "The channel set before no longer exists. Pick a new one."
NO_MESSAGE = "Not written yet"
CARD_WITHOUT_BACKGROUND = "No card is drawn until a background is uploaded."
BACKGROUND_SET = "Uploaded, replace it with `/welcome upload`"
NO_BACKGROUND = "Not uploaded, add one with `/welcome upload`"
CARD_NEEDS_BACKGROUND = (
    f"{NO} This server has no background image yet. Add one with `/welcome upload`"
    " first."
)
SAMPLE_UNFINISHED = (
    f"{NO} The welcome message isn't finished yet. Pick a channel and write the"
    " message first."
)
SAMPLE_CHANNEL_GONE = f"{NO} I couldn't find the welcome channel. Pick a new one."
OFF_WARNING = (
    "Turn off welcome messages? This deletes this server's welcome message: its"
    " text, embed, link buttons and channel. The background image you uploaded is"
    " kept."
)
# Why a welcome message was not sent: half set up, turned off, or its channel is gone.
UNSET, OFF, GONE = "unset", "off", "gone"
# The old `/Welcome` list and when it was read; joins in servers without a welcome ask for it.
legacy_cache = {"at": None, "settings": None}
saving = collections.defaultdict(asyncio.Lock)
# What The Color API made of each odd colour text.
api_colors = {}


async def read(path: str):
    """Gives what Firebase holds at a path, without pausing the bot."""
    return await asyncio.to_thread(db.reference(path).get)


async def write(path: str, value) -> None:
    """Saves a value at a Firebase path, without pausing the bot."""
    await asyncio.to_thread(db.reference(path).set, value)


async def remove(path: str) -> None:
    """Deletes a Firebase path, without pausing the bot."""
    await asyncio.to_thread(db.reference(path).delete)


def of_server(records, guild_id: int):
    """Gives the key and record of a server in an old list, or (None, None)."""
    for key, value in (records or {}).items():
        if value.get("Server ID") == guild_id:
            return key, value
    return None, None


async def legacy_settings(guild_id: int):
    """Gives a server's key and record in the old `/Welcome` list, read at most every few minutes."""
    at = legacy_cache["at"]
    if at is None or time.monotonic() - at > LEGACY_CACHE_SECONDS:
        legacy_cache["settings"] = await read("/Welcome")
        legacy_cache["at"] = time.monotonic()
    return of_server(legacy_cache["settings"], guild_id)


async def legacy_content(guild_id: int):
    """Gives a server's key and record in the old `/Welcome Content` list."""
    return of_server(await read("/Welcome Content"), guild_id)


def keys_of_server(records, guild_id: int) -> list:
    """Gives the key of every record a server has in an old list."""
    return [
        key
        for key, value in (records or {}).items()
        if value.get("Server ID") == guild_id
    ]


async def mirror(path: str, key, record: dict) -> None:
    """Saves a server's record in an old list, in place when it has one."""
    if key:
        return await write(f"{path}/{key}", record)
    await asyncio.to_thread(lambda: db.reference(path).push().set(record))


def background(guild_id: int) -> str:
    """Gives where a server's card background is kept."""
    return f"{BACKGROUNDS}/{guild_id}.png"


def font(size: int, fallback_size: int):
    """Gives the card font and whether it is the fallback one."""
    from PIL import ImageFont

    try:
        return ImageFont.truetype("./assets/ja-jp.ttf", size), False
    except Exception:
        return ImageFont.truetype("./assets/LilitaOne-Regular.ttf", fallback_size), True


def draw_card(avatar, name: str, bg: str) -> bytes:
    """Draws the welcome card: the round avatar, "Welcome" and the name on the background."""
    from PIL import Image, ImageDraw

    card = Image.open(bg)
    try:
        face = Image.open(io.BytesIO(avatar))
    except Exception:
        face = Image.open(DEFAULT_ICON)
    bigsize = (face.size[0] * 3, face.size[1] * 3)
    mask = Image.new("L", bigsize, 0)
    ImageDraw.Draw(mask).ellipse((0, 0) + bigsize, fill=255)
    face.putalpha(mask.resize(face.size, Image.LANCZOS))
    card.paste(face, (384, 50), face.convert("RGBA"))
    draw, white = ImageDraw.Draw(card), (255, 255, 255)
    heading, fallback = font(75, 90)
    draw.text(
        (330, 330) if fallback else (325, 320), "Welcome", font=heading, fill=white
    )
    small, small_fallback = font(35, 50)
    fallback = fallback or small_fallback
    width, top = (24, 430) if fallback else (20, 410)
    draw.text((1024 / 2 - width * (len(name) / 2), top), name, font=small, fill=white)
    out = io.BytesIO()
    card.save(out, "PNG")
    return out.getvalue()


async def welcome_card(user, guild_id: int):
    """Gives a member's card as a file, or None when it cannot be drawn, as with no background."""
    if not os.path.exists(background(guild_id)):
        return None
    try:
        avatar = await user.avatar.with_static_format("png").with_size(256).read()
    except Exception:
        avatar = None
    try:
        card = await asyncio.to_thread(
            draw_card, avatar, f"{user.name}", background(guild_id)
        )
    except Exception:
        return None
    return discord.File(io.BytesIO(card), filename=CARD_NAME)


async def hosted(client, card: discord.File, guild):
    """Posts a card in Fischl's card channel and gives its link, or None when the channel is out of reach."""
    channel = client.get_channel(CARD_LOG)
    if not channel:
        return None
    message = await channel.send(f"**Guild Name:** {guild}", file=card)
    return message.attachments[0].proxy_url


def save_background(image: bytes, path: str) -> None:
    """Crops an uploaded image to the card's shape, dims it and saves it."""
    from PIL import Image, ImageEnhance

    os.makedirs(os.path.dirname(path), exist_ok=True)
    picture = Image.open(io.BytesIO(image))
    if picture.mode not in ("RGB", "RGBA", "L", "LA"):
        picture = picture.convert("RGB")
    width, height = picture.size
    ideal = CARD_SIZE[0] / float(CARD_SIZE[1])
    if width / float(height) > ideal:
        offset = (width - int(ideal * height)) / 2
        box = (offset, 0, width - offset, height)
    else:
        offset = (height - int(width / ideal)) / 2
        box = (0, offset, width, height - offset)
    picture = picture.crop(box).resize(CARD_SIZE, Image.LANCZOS)
    stored = io.BytesIO()
    picture.save(stored, "PNG")
    dimmed = ImageEnhance.Brightness(Image.open(stored)).enhance(CARD_DIMMING)
    handle, draft = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    with os.fdopen(handle, "wb") as file:
        dimmed.save(file, "PNG")
    os.chmod(draft, 0o644)
    os.replace(draft, path)


def ordinal(n: int) -> str:
    """Gives a number with its ending, as in 1st, 2nd, 3rd, 11th."""
    if 4 <= n % 100 <= 20:
        return f"{n}th"
    return f"{n}" + {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")


def script(string: str, user, guild) -> str:
    """Fills the variables of a welcome text in for a member."""
    values = {
        "{mention}": lambda: user.mention,
        "{server}": lambda: guild.name,
        "{user}": lambda: user.name,
        "{count}": lambda: guild.member_count,
        "{count-th}": lambda: ordinal(guild.member_count),
    }
    for variable, value in values.items():
        if variable in string:
            string = string.replace(variable, f"{value()}")
    return string


def plain_color(text: str):
    """Reads a colour written as six hex digits, with or without `#`; None for anything else."""
    digits = text[1:] if text.startswith("#") else text
    if len(digits) == 6 and set(digits) <= HEX_DIGITS:
        return int(digits, 16)
    return None


async def legacy_color(text: str) -> discord.Color:
    """Gives the colour of an old record; odd spellings are read by The Color API, blurple when it cannot."""
    color = plain_color(text)
    if color is not None:
        return discord.Color(color)
    if text not in api_colors:
        digits = text[1:] if text.startswith("#") else text
        try:
            timeout = aiohttp.ClientTimeout(total=10)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(COLOR_API, params={"hex": digits}) as answer:
                    found = await answer.json()
        except Exception:
            return discord.Color.blurple()
        try:
            api_colors[text] = discord.Color(int(found["hex"]["clean"], 16))
        except Exception:
            api_colors[text] = discord.Color.blurple()
    return api_colors[text]


def links_view(links, user, guild):
    """Gives a view of the link buttons filled in for a member, or None without links."""
    if not links:
        return None
    view = View()
    for link in links:
        view.add_item(
            Button(
                label=script(link["label"], user, guild),
                url=script(link["url"], user, guild),
                emoji=link_emoji(link["emoji"]),
                style=discord.ButtonStyle.link,
            )
        )
    return view


class WelcomeEditor:
    """One server's welcome message: its channel, text, embed, link buttons and card switch."""

    def __init__(self, guild_id: int, data=None):
        self.guild_id = guild_id
        self.channel_id = None
        self.welcome_image_enabled = False
        self.message_content = ""
        self.embed_data = {
            "title": "",
            "description": "",
            "color": discord.Color.blurple().value,
            "footer": {"text": "", "icon_url": ""},
            "author": {"name": "", "icon_url": ""},
            "thumbnail": "",
            "image": "",
            "fields": [],
            "timestamp": False,
        }
        self.button_links = []
        if data:
            self.channel_id = data.get("channel_id")
            self.welcome_image_enabled = data.get("welcome_image_enabled", False)
            self.message_content = data.get("message_content", "")
            for key, value in (data.get("embed") or {}).items():
                if isinstance(value, dict) and isinstance(
                    self.embed_data.get(key), dict
                ):
                    self.embed_data[key].update(value)
                elif not isinstance(value, dict):
                    self.embed_data[key] = value
            self.button_links = data.get("button_links") or []

    @classmethod
    def from_legacy(cls, guild_id: int, settings: dict, content, color=None):
        """Gives an editor filled from a server's records in the two old lists."""
        editor = cls(guild_id)
        editor.channel_id = settings.get("Welcome Channel ID")
        editor.welcome_image_enabled = settings.get("Welcome Image Enabled", False)
        if content:
            editor.message_content = content.get("Message Content", "")
            editor.embed_data["title"] = content.get("Title", "")
            editor.embed_data["description"] = content.get("Description", "")
            if color is not None:
                editor.embed_data["color"] = color
        return editor

    def to_dict(self) -> dict:
        """Gives the record kept at `/WelcomeV2/<server>`."""
        return copy.deepcopy(
            {
                "channel_id": self.channel_id,
                "welcome_image_enabled": self.welcome_image_enabled,
                "message_content": self.message_content,
                "embed": self.embed_data,
                "button_links": self.button_links,
            }
        )

    def is_embed_empty(self) -> bool:
        """Says whether the embed has nothing Discord would show."""
        data = self.embed_data
        return not (
            data["title"]
            or data["description"]
            or data["image"]
            or data["thumbnail"]
            or data["fields"]
            or data["author"]["name"]
            or data["footer"]["text"]
        )

    def to_embed(self, user, guild) -> discord.Embed:
        """Gives the embed filled in for a member."""
        data = self.embed_data
        embed = discord.Embed(
            title=script(data["title"], user, guild) if data["title"] else None,
            description=(
                script(data["description"], user, guild)
                if data["description"]
                else None
            ),
            color=data["color"],
        )
        if data["footer"]["text"]:
            embed.set_footer(
                text=script(data["footer"]["text"], user, guild),
                icon_url=data["footer"]["icon_url"] or None,
            )
        if data["author"]["name"]:
            embed.set_author(
                name=script(data["author"]["name"], user, guild),
                icon_url=data["author"]["icon_url"] or None,
            )
        if data["thumbnail"]:
            embed.set_thumbnail(url=data["thumbnail"])
        if data["image"]:
            embed.set_image(url=data["image"])
        for field in data["fields"]:
            embed.add_field(
                name=script(field["name"], user, guild),
                value=script(field["value"], user, guild),
                inline=field["inline"],
            )
        if data["timestamp"]:
            embed.timestamp = now()
        return embed

    def preview(self, user, guild):
        """Gives the embed to show in the editor, or None when it has no content."""
        return None if self.is_embed_empty() else self.to_embed(user, guild)

    async def greeting(self, client, member) -> dict:
        """Gives what to send for a member: text, embed with the card or image, and link buttons."""
        guild = member.guild
        embed, files = self.preview(member, guild), []
        card = self.welcome_image_enabled and await welcome_card(member, guild.id)
        if card:
            embed = embed or self.to_embed(member, guild)
            url = await hosted(client, card, guild)
            if not url:
                files, url = [card], f"attachment://{CARD_NAME}"
            embed.set_image(url=url)
        return {
            "content": script(self.message_content, member, guild) or None,
            "embed": embed,
            "view": links_view(self.button_links, member, guild),
            "files": files,
        }

    async def save(self) -> None:
        """Saves the message, and the server's records in the two old lists `/help` and older code read."""
        async with saving[self.guild_id]:
            await self.store()

    async def store(self) -> None:
        """Writes the three records; `save` keeps two of these from running at once for a server."""
        guild_id, color = self.guild_id, self.embed_data["color"]
        await write(f"/WelcomeV2/{guild_id}", self.to_dict())
        legacy_cache["at"] = None
        key, _ = await legacy_settings(guild_id)
        settings = {
            "Server ID": guild_id,
            "Welcome Channel ID": self.channel_id,
            "Welcome Image Enabled": self.welcome_image_enabled,
        }
        await mirror("/Welcome", key, settings)
        key, _ = await legacy_content(guild_id)
        content = {
            "Server ID": guild_id,
            "Message Content": self.message_content,
            "Title": self.embed_data["title"],
            "Description": self.embed_data["description"],
            "Color": f"#{color:06x}",
        }
        await mirror("/Welcome Content", key, content)
        legacy_cache["at"] = None


async def saved_editor(guild_id: int):
    """Gives a server's welcome message, from the old lists when it was never edited since; None with welcomes off."""
    data = await read(f"/WelcomeV2/{guild_id}")
    if data:
        return WelcomeEditor(guild_id, data)
    _, settings = await legacy_settings(guild_id)
    if not settings:
        return None
    _, content = await legacy_content(guild_id)
    color = content and (await legacy_color(content.get("Color", ""))).value
    return WelcomeEditor.from_legacy(guild_id, settings, content, color)


async def legacy_greeting(client, member, settings: dict, content: dict) -> dict:
    """Gives what to send for a member in a server still on the old records."""
    guild = member.guild
    embed, files = None, []
    card = settings["Welcome Image Enabled"] and await welcome_card(member, guild.id)
    if content["Title"] != "" or content["Description"] != "":
        embed = discord.Embed(
            title=script(content["Title"], member, guild),
            description=script(content["Description"], member, guild),
            color=await legacy_color(content["Color"]),
        )
        if card:
            url = await hosted(client, card, guild)
            if not url:
                files, url = [card], f"attachment://{CARD_NAME}"
            embed.set_image(url=url)
    elif card:
        files = [card]
    return {
        "content": script(content["Message Content"], member, guild),
        "embed": embed,
        "files": files,
    }


async def greet(client, member, dm=True):
    """Sends a member their server's welcome message; gives the channel it went to, or UNSET, OFF or GONE."""
    guild = member.guild
    data = await read(f"/WelcomeV2/{guild.id}")
    if data:
        editor = WelcomeEditor(guild.id, data)
        if not editor.channel_id:
            return UNSET
        channel = client.get_channel(editor.channel_id)
        if not channel:
            return GONE
        message = await editor.greeting(client, member)
        if not (message["content"] or message["embed"]):
            return UNSET
        await channel.send(**message)
        if dm and guild.id in DM_COPY_SERVERS:
            message["files"] = []
            with contextlib.suppress(discord.Forbidden):
                await member.send(**message)
        return channel
    _, settings = await legacy_settings(guild.id)
    _, content = await legacy_content(guild.id) if settings else (None, None)
    if not content:
        return OFF
    channel = client.get_channel(settings["Welcome Channel ID"])
    if not channel:
        return GONE
    await channel.send(**await legacy_greeting(client, member, settings, content))
    return channel


def message_of(editor: WelcomeEditor) -> dict:
    """Gives a server's welcome message in the form the designer edits, as a copy of its own."""
    saved = editor.to_dict()
    return {
        "message_content": saved["message_content"],
        "embed_data": saved["embed"],
        "button_links": saved["button_links"],
    }


def summary(editor: WelcomeEditor) -> str:
    """Gives the message in a line for the panel: how it opens, or that nothing is written."""
    data = editor.embed_data
    if editor.is_embed_empty() and not editor.message_content:
        return NO_MESSAGE
    texts = (editor.message_content, data["title"], data["description"])
    first = next((text.strip() for text in texts if text.strip()), "")
    if not first:
        return "Written"
    return discord.utils.escape_markdown(first.splitlines()[0][:SUMMARY_LENGTH])


async def current(guild_id: int, fresh: bool = True):
    """Gives a server's welcome message as saved now; an empty one for a server without, when `fresh`."""
    editor = await saved_editor(guild_id)
    return editor or (WelcomeEditor(guild_id) if fresh else None)


async def forget(guild_id: int) -> None:
    """Deletes a server's welcome message, from the old lists too."""
    async with saving[guild_id]:
        paths = [f"/WelcomeV2/{guild_id}"]
        for path in ("/Welcome", "/Welcome Content"):
            keys = keys_of_server(await read(path), guild_id)
            paths += [f"{path}/{key}" for key in keys]
        await asyncio.gather(*map(remove, paths))
        legacy_cache["at"] = None


class WelcomePanel(panels.Panel):
    """The /welcome settings panel."""

    title = "Welcome Messages"
    emoji = "👋"
    intro = (
        "New members are greeted in a channel you choose, with your own message and"
        " a card that shows their avatar and name."
    )
    # Whether Turn On was pressed here; nothing is saved until something is set.
    started = False

    async def load(self):
        """Reads the server's welcome message, from the old lists when it was never edited since."""
        self.editor = await current(self.guild.id, self.started)
        self.on = self.editor is not None
        self.has_background = os.path.exists(background(self.guild.id))

    def settings(self):
        """Lists the channel, the message, the card, its background and the sample."""
        editor = self.editor
        if not editor:
            return []
        card = editor.welcome_image_enabled
        unset = summary(editor) == NO_MESSAGE or not editor.channel_id
        undrawn = editor.welcome_image_enabled and not self.has_background
        return [
            panels.Setting(
                "Channel",
                self.channel_value(),
                self.channel_select(
                    self.set_channel,
                    editor.channel_id,
                    clearable=False,
                    placeholder="Select the welcome channel",
                ),
            ),
            panels.Setting(
                "Message",
                summary(editor),
                [
                    self.button("Edit Message", self.edit_message),
                    self.button("Send Sample", self.send_sample),
                ],
            ),
            *([panels.Note(NOTHING_SENT)] if unset else []),
            panels.Heading("Welcome Card"),
            panels.Setting(
                "Card",
                panels.state(card),
                self.toggle(card, self.toggle_card, self.toggle_card, "Card"),
            ),
            panels.Setting(
                "Background",
                BACKGROUND_SET if self.has_background else NO_BACKGROUND,
            ),
            *([panels.Note(CARD_WITHOUT_BACKGROUND)] if undrawn else []),
        ]

    def channel_value(self) -> str:
        """Gives the channel in words: its mention, or that it is not set or gone."""
        channel_id = self.editor.channel_id
        if not channel_id:
            return "Not set"
        if not self.guild.get_channel(channel_id):
            return CHANNEL_GONE
        return f"<#{channel_id}>"

    def off_warning(self):
        """Names what turning off deletes."""
        return OFF_WARNING

    async def turn_on(self, interaction):
        """Shows the empty settings; the server is saved once something is set."""
        self.started = True

    async def turn_off(self, interaction):
        """Deletes the server's welcome message, from the old lists too."""
        self.started = False
        await forget(self.guild.id)

    async def set_channel(self, interaction, channel):
        """Saves the channel new members are welcomed in."""
        editor = await current(self.guild.id)
        editor.channel_id = channel.id
        await editor.save()

    async def toggle_card(self, interaction):
        """Turns the drawn card on or off; turning it on needs an uploaded background."""
        editor = await current(self.guild.id)
        turning_on = not editor.welcome_image_enabled
        if turning_on and not os.path.exists(background(self.guild.id)):
            return await say(interaction, CARD_NEEDS_BACKGROUND)
        editor.welcome_image_enabled = turning_on
        await editor.save()

    async def send_sample(self, interaction):
        """Welcomes the member who pressed, the way a new member would be."""
        try:
            channel = await greet(interaction.client, interaction.user, dm=False)
        except discord.HTTPException as error:
            return await say(interaction, trouble(error, "post in the welcome channel"))
        if channel == GONE:
            return await say(interaction, SAMPLE_CHANNEL_GONE)
        if channel in (UNSET, OFF):
            return await say(interaction, SAMPLE_UNFINISHED)
        await say(interaction, f"{YES} Sample sent to {channel.mention}.")

    async def edit_message(self, interaction):
        """Opens the designer on the welcome message, previewed for the member who pressed."""
        editor, member = await current(self.guild.id), interaction.user
        await designer.open(
            interaction,
            message_of(editor),
            save=self.save_message,
            done=self.refresh,
            parts=PARTS,
            title="Welcome Message",
            placeholders=PLACEHOLDERS,
            fill=lambda text: script(text, member, self.guild),
            empty_ok=True,
        )

    async def save_message(self, interaction, message):
        """Keeps the designed message, leaving the channel and the card as they are."""
        editor = await current(self.guild.id)
        editor.message_content = message["message_content"]
        editor.embed_data = message["embed_data"]
        editor.button_links = message["button_links"]
        await editor.save()


@app_commands.guild_only()
class Welcome(commands.GroupCog, name="welcome"):
    """The /welcome commands."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        super().__init__()

    async def cog_app_command_error(self, interaction, error) -> None:
        await failed(interaction, error)

    @app_commands.command(
        name="settings",
        description="Set up and manage welcome messages in this server",
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def welcome_settings(self, interaction: discord.Interaction) -> None:
        """Opens the settings panel."""
        await WelcomePanel.open(interaction)

    @app_commands.command(
        name="upload",
        description="Upload a custom background image for welcome messages",
    )
    @app_commands.describe(
        background_image="The background image, which is cropped to 1024x576"
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def welcome_upload(
        self, interaction: discord.Interaction, background_image: discord.Attachment
    ) -> None:
        """Saves the server's card background and turns the card on."""
        if not (background_image.content_type or "").startswith("image/"):
            return await interaction.response.send_message(
                f"{NO} That file isn't an image. Upload a PNG or JPG.", ephemeral=True
            )
        await interaction.response.defer(ephemeral=True)
        guild_id = interaction.guild_id
        image = await background_image.read()
        await asyncio.to_thread(save_background, image, background(guild_id))
        async with saving[guild_id]:
            data = await read(f"/WelcomeV2/{guild_id}")
            if data and not data.get("welcome_image_enabled"):
                await write(f"/WelcomeV2/{guild_id}/welcome_image_enabled", True)
        embed = discord.Embed(
            title=f"{YES} Background Uploaded",
            description=(
                "Your background image is saved. Turn the welcome card on or off"
                " in `/welcome settings`."
            ),
            color=discord.Color.green(),
            timestamp=now(),
        )
        await interaction.followup.send(embed=embed)


class OnWelcomeMemberJoin(commands.Cog):
    """Welcomes each new member."""

    def __init__(self, bot):
        self.client = bot

    @commands.Cog.listener()
    async def on_member_join(self, member):
        with contextlib.suppress(discord.Forbidden):
            await greet(self.client, member)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Welcome(bot))
    await bot.add_cog(OnWelcomeMemberJoin(bot))
