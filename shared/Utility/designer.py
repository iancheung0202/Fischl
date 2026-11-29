"""The message designer: the /embed editor opened on a message a system keeps, with a live preview, and the stored formats it reads and writes.

A message is the record a template of /embed is saved as: `message_content`, `embed_data` and `button_links`.
"""

import asyncio
import contextlib
import copy
import logging
import re
from types import SimpleNamespace

import discord
from discord.ui import Button, Modal, Select, TextInput

from . import embed as editing
from . import pickers
from .replies import CANCELLED, EXPIRED, NO, NOT_YOURS, WENT_WRONG, YES, say, switch_off

# Seconds a screen waits for a press; Discord lets its message be edited for 900.
LIFETIME = 840
ENTRY_LIMIT = 25
EMBED_LIMIT = 6000
CONTENT_LIMIT = 2000
LINK = re.compile(r"https?://\S+")
# Where each part of a message is kept.
PATHS = {
    "content": ("message_content",),
    "title": ("embed_data", "title"),
    "description": ("embed_data", "description"),
    "color": ("embed_data", "color"),
    "image": ("embed_data", "image"),
    "thumbnail": ("embed_data", "thumbnail"),
    "footer": ("embed_data", "footer", "text"),
    "footer_icon": ("embed_data", "footer", "icon_url"),
    "author": ("embed_data", "author", "name"),
    "author_icon": ("embed_data", "author", "icon_url"),
    "timestamp": ("embed_data", "timestamp"),
    "fields": ("embed_data", "fields"),
    "links": ("button_links",),
}
# The text boxes: a part's label, the most Discord takes, and whether it is a long text.
TEXTS = {
    "content": ("Message Text", CONTENT_LIMIT, True),
    "title": ("Embed Title", 256, False),
    "description": ("Embed Description", 4000, True),
    "footer": ("Footer Text", 2048, False),
    "author": ("Author Name", 256, False),
}
IMAGES = {
    "image": ("Large Image Link", 2000, False),
    "thumbnail": ("Small Image Link", 2000, False),
    "author_icon": ("Author Icon Link", 2000, False),
    "footer_icon": ("Footer Icon Link", 2000, False),
}
# The most Discord takes for each text of an embed, once the placeholders are filled in.
LIMITS = {
    "content": CONTENT_LIMIT,
    "title": 256,
    "description": 4096,
    "footer": 2048,
    "author": 256,
}
FIELD_LIMITS = {"name": 256, "value": 1024}
ALL_PARTS = (*PATHS, "no_color")
HINT = "This is a preview. Nothing is saved until you press **Save**."
EMPTY_HINT = "Nothing is written yet. Use the buttons below, then press **Save**."
EMPTY = f"{NO} The message is empty. Add some text first."
BAD_LINK = f"{NO} **{{}}** isn't a link I can show. Press **Edit Images** to fix it."
NOT_A_LINK = (
    f"{NO} I left **{{}}** as it was, because what you typed isn't a link. A link"
    " starts with `https://`."
)
TOO_LONG = (
    f"{NO} The embed is {{}} characters long and Discord allows {EMBED_LIMIT}."
    " Shorten it."
)
PART_TOO_LONG = (
    f"{NO} **{{}}** would be {{}} characters long when posted and Discord allows"
    " {}. Shorten it."
)
BAD_BUTTON = (
    f"{NO} The link button **{{}}** has no link I can use. Press **Edit Links** to"
    " fix it."
)
NO_ROOM = "The embed is too long to show next to this note."
FULL = f"{NO} A message can have at most {ENTRY_LIMIT} {{}}s. Remove one first."

log = logging.getLogger("shared")


def blank() -> dict:
    """Gives a message with nothing in it."""
    return message_of(editing.EmbedEditor(None, None))


def message_of(editor: editing.EmbedEditor) -> dict:
    """Gives the message an editor holds, as a copy of its own."""
    saved = editor.to_dict()
    return {
        key: saved[key] for key in ("message_content", "embed_data", "button_links")
    }


def part(message: dict, name: str):
    """Gives one part of a message, such as its "title" or its "footer_icon"."""
    for key in PATHS[name]:
        message = message[key]
    return message


def set_part(message: dict, name: str, value) -> None:
    """Sets one part of a message."""
    *parents, last = PATHS[name]
    for key in parents:
        message = message[key]
    message[last] = value


def hex_number(digits: str):
    """Reads hex digits the way `int` does into a color number; None when they are none or too many."""
    try:
        number = int(digits, 16)
    except ValueError:
        return None
    return number if 0 <= number <= 0xFFFFFF else None


def tag_color(text) -> int:
    """Reads a color the way the tag thank-you does: `#` and hex digits, blurple for anything else."""
    number = hex_number(text[1:]) if (text or "").startswith("#") else None
    return discord.Color.blurple().value if number is None else number


def tag_posts(text) -> bool:
    """Says whether the tag thank-you can post with this stored color; hex digits it cannot read stop it."""
    return not text or not text.startswith("#") or hex_number(text[1:]) is not None


def vanity_color(text) -> int:
    """Reads a color the way the vanity thank-you does for 3 or 6 hex digits, blurple for anything else."""
    digits = (text or "").lstrip("#")
    if len(digits) == 3:
        digits = "".join(digit * 2 for digit in digits)
    number = hex_number(digits) if re.fullmatch(r"[0-9a-fA-F]{6}", digits) else None
    return discord.Color.blurple().value if number is None else number


def booster_color(text) -> int:
    """Reads a color the way the booster thank-you does: 3 or 6 hex digits, pink for anything else, #FF73FA when none was ever saved."""
    if text is None:
        return 0xFF73FA
    digits = text.lstrip("#")
    if len(digits) == 3:
        digits = "".join(digit * 2 for digit in digits)
    number = hex_number(digits) if re.fullmatch(r"[0-9a-fA-F]{6}", digits) else None
    return discord.Color.pink().value if number is None else number


def partner_color(text) -> int:
    """Reads a color the way the partner panel does: up to 6 hex digits after `#` or `0x`, blurple when there is none."""
    known = re.fullmatch(r"(#*|0[xX])[0-9a-fA-F]{1,6}", text or "")
    number = hex_number(text.lstrip("#")) if known else None
    return discord.Color.blurple().value if number is None else number


def partner_posts(text) -> bool:
    """Says whether the partner panel can post with this stored color; it reads every stored one as hex digits."""
    return text is None or hex_number(text.lstrip("#")) is not None


def always(text) -> bool:
    """Says a stored color never stops the message, for the systems that fall back to their own color."""
    return True


class Flat:
    """A message stored as one record of texts, the way the thank-you messages and the partner panel are."""

    def __init__(self, keys: dict, color, posts=always, sparse: bool = False):
        self.keys = keys
        self.color = color
        self.posts = posts
        self.sparse = sparse
        self.parts = tuple(keys)

    def read(self, name: str, stored):
        """Gives the value of a part for what is stored under its key; a color stored as a number is that color."""
        if name != "color":
            return "" if stored is None else f"{stored}"
        if isinstance(stored, int) and not isinstance(stored, bool):
            return stored if 0 <= stored <= 0xFFFFFF else self.color(None)
        return self.color(stored if isinstance(stored, str) else None)

    def keeps(self, name: str, stored) -> bool:
        """Says whether a stored value may be written back as it is; a color that stops the system from posting may not."""
        if name != "color" or stored is None:
            return True
        return isinstance(stored, str) and self.posts(stored)

    def load(self, record) -> dict:
        """Gives the message a stored record holds; a missing record gives an empty one."""
        record, message = dict(record or {}), blank()
        for name, key in self.keys.items():
            set_part(message, name, self.read(name, record.get(key)))
        return message

    def dump(self, message: dict, record=None) -> dict:
        """Gives the record to store for a message; a part that still means what `record` holds is kept exactly as stored, unless the system cannot post with it."""
        known, stored = record is not None, {}
        record = dict(record or {})
        for name, key in self.keys.items():
            value = part(message, name)
            if name == "color" and value is None:
                value = self.color(None)
            same = key in record and self.read(name, record[key]) == value
            if same and self.keeps(name, record[key]):
                stored[key] = record[key]
            elif known and key not in record and self.read(name, None) == value:
                continue
            elif name == "color":
                stored[key] = f"#{value:06x}"
            elif value or not self.sparse:
                stored[key] = value
        return stored


class Posted:
    """A message kept only as the Discord message it was posted as, the way a co-op panel is."""

    def __init__(self, parts):
        self.parts = tuple(parts)

    def load(self, posted) -> dict:
        """Gives the message a posted message shows; its color is None when the embed has none."""
        message = message_of(editing.EmbedEditor.from_embed(None, None, posted))
        color = posted.embeds[0].color if posted.embeds else None
        set_part(message, "color", color.value if color else None)
        return message

    def dump(self, message: dict, posted=None) -> dict:
        """Gives the `content` and `embed` to post for a message; what the designer cannot edit is taken from `posted`."""
        old = posted.embeds[0] if posted and posted.embeds else None
        embed = old.copy() if old else discord.Embed()
        value = {name: part(message, name) for name in PATHS}
        if "title" in self.parts:
            embed.title = value["title"] or None
        if "description" in self.parts:
            embed.description = value["description"] or None
        if "color" in self.parts:
            embed.color = value["color"]
        if "thumbnail" in self.parts:
            embed.set_thumbnail(url=value["thumbnail"] or None)
        if "image" in self.parts:
            embed.set_image(url=value["image"] or None)
        if "footer" in self.parts and value["footer"]:
            embed.set_footer(
                text=value["footer"], icon_url=value["footer_icon"] or None
            )
        elif "footer" in self.parts:
            embed.remove_footer()
        if "timestamp" in self.parts and not value["timestamp"]:
            embed.timestamp = None
        elif "timestamp" in self.parts and embed.timestamp is None:
            embed.timestamp = editing.now()
        shown = len(embed) or embed.image or embed.thumbnail
        return {"content": value["content"], "embed": embed if shown else None}


THANKS_KEYS = {
    "content": "content",
    "title": "title",
    "description": "description",
    "color": "color",
    "image": "image",
}
TAG_THANKS = Flat(THANKS_KEYS, tag_color, tag_posts)
VANITY_THANKS = Flat(THANKS_KEYS, vanity_color)
BOOSTER_THANKS = Flat({**THANKS_KEYS, "content": "message"}, booster_color)
PARTNER_PANEL = Flat(
    {
        "title": "title",
        "description": "description",
        "color": "color",
        "thumbnail": "thumbnail",
        "image": "image",
    },
    partner_color,
    partner_posts,
    sparse=True,
)
COOP_PANEL = Posted(
    (
        "content",
        "title",
        "description",
        "color",
        "no_color",
        "thumbnail",
        "image",
        "footer",
        "footer_icon",
        "timestamp",
    )
)


class Draft(editing.EmbedEditor):
    """A message being designed for a caller: what may be edited, what is shown beside it and where it goes on Save."""

    def __init__(self, user_id, guild_id):
        super().__init__(user_id, guild_id)
        self.parts = ALL_PARTS
        self.title = "Message"
        self.placeholders = {}
        self.fill = None
        self.save = None
        self.done = None
        self.empty_ok = False
        self.anchor = None
        self.timer = None
        self.screen = None
        # Every screen opened so far; all are stopped when the designer ends, so discord.py lets go of them.
        self.screens = []
        # Where discord.py keeps the screens' controls: its state, and the designer's message once a press named it.
        self.state = None
        self.message_id = None
        self.busy = False

    def keep(self, anchor) -> None:
        """Remembers the newest way to edit the designer's message, and restarts the time until it expires."""
        self.anchor = anchor
        self.rest()
        self.timer = asyncio.create_task(self.expire_later())

    def rest(self) -> None:
        """Drops the timer that would say the designer expired."""
        if self.timer and self.timer is not asyncio.current_task():
            self.timer.cancel()

    async def expire_later(self) -> None:
        """Waits while the newest way to edit the message still works, then disables the screen's controls and says the designer expired under the preview."""
        await asyncio.sleep(LIFETIME)
        screen = self.screen
        if screen is None:
            return
        shown = screen.shown()
        self.end()
        switch_off(screen)
        kept = (shown["content"] or "")[: CONTENT_LIMIT - len(EXPIRED) - 2]
        shown["content"] = f"{kept}\n\n{EXPIRED}".strip()
        with contextlib.suppress(discord.HTTPException):
            await self.anchor.edit_original_response(**shown)

    def end(self) -> None:
        """Ends the designer: no screen is showing, every screen it opened stops listening, and discord.py lets go of what it moved under the message."""
        self.screen = None
        while self.screens:
            self.screens.pop().stop()
        store = getattr(self.state, "_view_store", None)
        if self.message_id is not None:
            getattr(store, "_views", {}).pop(self.message_id, None)

    def texts(self) -> dict:
        """Gives the message with its texts filled in by the caller, as they will be posted."""
        fill = self.fill or (lambda text: text)
        message = message_of(self)
        for name in TEXTS:
            set_part(message, name, fill(part(message, name)))
        for field in part(message, "fields"):
            field["name"], field["value"] = fill(field["name"]), fill(field["value"])
        return message

    def filled(self) -> editing.EmbedEditor:
        """Gives a copy Discord takes as a preview: its texts filled in and cut to what fits, its unusable links left out."""
        message = self.texts()
        for name, limit in LIMITS.items():
            set_part(message, name, part(message, name)[:limit])
        for field in part(message, "fields"):
            for key, limit in FIELD_LIMITS.items():
                field[key] = field[key][:limit]
        for name in self.bad_links():
            set_part(message, name, "")
        return editing.EmbedEditor.from_dict(None, None, message)

    def bad_links(self) -> list:
        """Gives the image parts whose link Discord would refuse."""
        message = message_of(self)
        links = ((name, part(message, name)) for name in IMAGES)
        return [name for name, link in links if link and not LINK.fullmatch(link)]

    def too_long(self) -> list:
        """Gives a sentence for every text longer than Discord takes once its placeholders are filled in."""
        message = self.texts()
        texts = [(TEXTS[name][0], part(message, name), LIMITS[name]) for name in LIMITS]
        for number, field in enumerate(part(message, "fields"), 1):
            texts.append((f"Field {number} Name", field["name"], FIELD_LIMITS["name"]))
            texts.append(
                (f"Field {number} Value", field["value"], FIELD_LIMITS["value"])
            )
        return [
            PART_TOO_LONG.format(label, len(text), limit)
            for label, text, limit in texts
            if len(text) > limit
        ]

    def problems(self) -> list:
        """Gives a sentence for everything Discord would refuse to post."""
        found = [BAD_LINK.format(IMAGES[name][0]) for name in self.bad_links()]
        found += self.too_long()
        found += [
            BAD_BUTTON.format(link["label"] or link["url"])
            for link in self.button_links
            if not LINK.fullmatch(link["url"])
        ]
        embed = self.filled().to_embed()
        if embed and len(embed) > EMBED_LIMIT:
            found.append(TOO_LONG.format(len(embed)))
        return found

    def guide(self) -> discord.Embed:
        """Gives the note under the preview: what this is, what is wrong with it and the placeholders."""
        empty = self.is_empty() and not self.message_content
        lines = [EMPTY_HINT if empty else HINT, *self.problems()]
        if self.placeholders:
            listed = (f"`{name}` {means}" for name, means in self.placeholders.items())
            lines.append("**Placeholders**\n" + "\n".join(listed))
        return discord.Embed(
            title=self.title,
            description="\n\n".join(lines),
            color=discord.Color.light_gray(),
        )


class Screen:
    """What every screen of the designer shares: the preview, the one member it listens to, and an answer to every press."""

    def __init__(self, editor: Draft, original_interaction=None):
        super().__init__(editor, original_interaction)
        self.timeout = None
        editor.screens.append(self)

    @property
    def original_interaction(self):
        """Gives the latest interaction that can edit the designer's message."""
        return self.editor.anchor

    @original_interaction.setter
    def original_interaction(self, interaction):
        if interaction is not None:
            self.editor.keep(interaction)

    def home(self):
        """Gives the designer's first screen, which Back goes to."""
        return Designer

    def shown(self) -> dict:
        """Gives the message this screen shows: the preview, the note under it and the controls."""
        preview, guide = self.editor.filled(), self.editor.guide()
        embed = preview.to_embed()
        if embed and len(embed) + len(guide) > EMBED_LIMIT:
            embed, guide.description = None, f"{guide.description}\n\n{NO_ROOM}"
        return {
            "content": preview.message_content[:CONTENT_LIMIT] or None,
            "embeds": [*([embed] if embed else []), guide],
            "view": self,
        }

    async def update_message(self, interaction: discord.Interaction = None):
        """Shows this screen, on a fresh copy of it when this one stopped listening."""
        if self.is_finished():
            return await type(self)(self.editor).update_message(interaction)
        self.editor.screen = self
        await super().update_message(interaction)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        """Lets only the member who opened the designer use it, one press at a time while it saves."""
        if interaction.user.id != self.editor.user_id:
            await say(interaction, NOT_YOURS)
            return False
        self.editor.message_id = getattr(interaction.message, "id", None)
        busy = self.editor.busy
        if busy:
            await interaction.response.defer()
        return not busy

    async def on_error(self, interaction: discord.Interaction, error: Exception, item):
        """Answers a failed press with the apology and keeps the details in the log."""
        log.error("The message designer failed", exc_info=error)
        with contextlib.suppress(discord.HTTPException):
            await say(interaction, WENT_WRONG)


def anchored(modal):
    """Gives a modal of the embed editor that also keeps its answer to edit the designer's message with."""

    class Anchored(modal):
        """The embed editor's modal, opened from the designer."""

        def __init__(self, draft: Draft, index=None):
            super().__init__(draft, index)
            self.draft = draft
            self.timeout = LIFETIME

        async def on_submit(self, interaction: discord.Interaction):
            """Keeps the entry, and the answer as the newest way to edit the designer's message."""
            await super().on_submit(interaction)
            self.draft.keep(interaction)

    return Anchored


class ListScreen(Screen):
    """A list screen of the designer, which stops at the number of entries Discord takes."""

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        """Refuses one entry more than Discord allows."""
        if not await super().interaction_check(interaction):
            return False
        adding = interaction.data.get("custom_id") == self.add.custom_id
        full = adding and len(self.entries()) >= ENTRY_LIMIT
        if full:
            await say(interaction, FULL.format(self.noun.lower()))
        return not full

    async def update_message(self, interaction: discord.Interaction = None):
        """Shows this screen, unless a form was left open until the designer ended."""
        if interaction is None and self.editor.screen is None:
            return
        if self.selected_index is not None:
            last = len(self.entries()) - 1
            self.selected_index = min(self.selected_index, last) if last >= 0 else None
        await super().update_message(interaction)


class FieldsScreen(ListScreen, editing.FieldsEditorView):
    """The designer's screen for the embed's fields."""

    modal = anchored(editing.FieldModal)


class LinksScreen(ListScreen, editing.ButtonLinksEditorView):
    """The designer's screen for the link buttons."""

    modal = anchored(editing.ButtonLinkModal)


class PartsForm(Modal):
    """Asks for the texts, or the image links, the caller lets the member edit."""

    def __init__(self, screen, title: str, boxes: dict):
        super().__init__(title=title, timeout=LIFETIME)
        self.screen = screen
        self.boxes = boxes
        self.names = [name for name in boxes if name in screen.editor.parts]
        # What each box shows of a text longer than the box; sent back unchanged, the whole text is kept.
        self.cut = {}
        message = message_of(screen.editor)
        for name in self.names:
            label, limit, long = boxes[name]
            style = discord.TextStyle.paragraph if long else discord.TextStyle.short
            default = part(message, name)[:limit] or None
            if len(part(message, name)) > limit:
                self.cut[name] = default
            self.add_item(
                TextInput(
                    label=label,
                    default=default,
                    max_length=limit,
                    style=style,
                    required=False,
                )
            )

    async def on_submit(self, interaction: discord.Interaction):
        """Keeps what was typed, except an image link that is no link, and shows the preview."""
        draft, refused = self.screen.editor, []
        for name, one in zip(self.names, self.children):
            value = one.value.strip() if self.boxes is IMAGES else one.value
            if self.boxes is IMAGES and value and not LINK.fullmatch(value):
                refused.append(NOT_A_LINK.format(self.boxes[name][0]))
            elif self.cut.get(name) == value:
                continue
            elif name == "content":
                draft.message_content = value
            else:
                set_part({"embed_data": draft.embed_data}, name, value)
        await self.screen.update_message(interaction)
        if refused:
            await say(interaction, "\n".join(refused))

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        """Answers with the apology and logs."""
        await self.screen.on_error(interaction, error, None)


class ColorForm(Modal, title="Another Color"):
    """Asks for a color by name or hex code."""

    color = TextInput(label="Color Name or Hex Code", max_length=20)

    def __init__(self, screen):
        super().__init__(timeout=LIFETIME)
        self.screen = screen
        current = screen.editor.embed_data["color"]
        self.color.default = None if current is None else f"#{current:06x}"

    async def on_submit(self, interaction: discord.Interaction):
        """Sets the color, or says why what was typed is none."""
        problem = None
        try:
            self.screen.editor.embed_data["color"] = pickers.read_color(
                self.color.value
            )
        except pickers.Unreadable as error:
            problem = str(error)
        await self.screen.open(Designer, interaction)
        if problem:
            await say(interaction, problem)

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        """Answers with the apology and logs."""
        await self.screen.on_error(interaction, error, None)


class Designer(Screen, editing.EditorView):
    """The designer's first screen: a button for each kind of part the caller allows, the color menu, Save and Cancel."""

    def __init__(self, editor: Draft, original_interaction=None):
        super().__init__(editor, original_interaction)
        parts, time = editor.parts, editor.embed_data["timestamp"]
        offered = (
            (TEXTS, "Edit Text", "📝", self.edit_text),
            (IMAGES, "Edit Images", "🖼️", self.edit_images),
            (("fields",), "Edit Fields", "📋", self.edit_fields),
            (("links",), "Edit Links", "🔗", self.edit_links),
            (
                ("timestamp",),
                "Hide Time" if time else "Show Time",
                "🕒",
                self.toggle_time,
            ),
        )
        for names, label, emoji, callback in offered:
            if any(name in parts for name in names):
                self.press(label, callback, discord.ButtonStyle.secondary, 0, emoji)
        if "color" in parts:
            menu = Select(placeholder="Select a color", options=self.colors(), row=1)
            menu.callback = self.pick_color
            self.add_item(menu)
        self.press("Save", self.save, discord.ButtonStyle.success, 2, "💾")
        self.press("Cancel", self.cancel, discord.ButtonStyle.secondary, 2)

    def press(self, label: str, callback, style, row: int, emoji=None) -> None:
        """Adds a button that runs `callback(interaction)`; `emoji` pictures what it does, the same one as on the embed editor's button for it."""
        button = Button(label=label, style=style, row=row, emoji=emoji)
        button.callback = callback
        self.add_item(button)

    def colors(self) -> list:
        """Gives the color menu: the named colors, the one set now, no color when allowed, and typing another."""
        current = self.editor.embed_data["color"]
        options = [
            discord.SelectOption(
                label=name.title(), value=str(number), default=number == current
            )
            for name, number in pickers.COLORS.items()
        ]
        if current is not None and current not in pickers.COLORS.values():
            custom = discord.SelectOption(
                label=f"#{current:06x}", value=str(current), default=True
            )
            options.insert(0, custom)
        if "no_color" in self.editor.parts:
            none = discord.SelectOption(
                label="No Color", value="none", default=current is None
            )
            options.append(none)
        other = discord.SelectOption(
            label="Another Color",
            value="other",
            description="Type a color name or a hex code",
        )
        return [*options, other]

    async def edit_text(self, interaction: discord.Interaction):
        """Asks for the message's texts."""
        await interaction.response.send_modal(PartsForm(self, "Edit Text", TEXTS))

    async def edit_images(self, interaction: discord.Interaction):
        """Asks for the message's image links."""
        await interaction.response.send_modal(PartsForm(self, "Edit Images", IMAGES))

    async def edit_fields(self, interaction: discord.Interaction):
        """Opens the fields screen."""
        await self.open(FieldsScreen, interaction)

    async def edit_links(self, interaction: discord.Interaction):
        """Opens the link buttons screen."""
        await self.open(LinksScreen, interaction)

    async def toggle_time(self, interaction: discord.Interaction):
        """Shows or hides the time at the foot of the embed."""
        data = self.editor.embed_data
        data["timestamp"] = not data["timestamp"]
        await self.open(Designer, interaction)

    async def pick_color(self, interaction: discord.Interaction):
        """Sets the picked color, or asks for one by name or hex code."""
        value = interaction.data["values"][0]
        if value == "other":
            return await interaction.response.send_modal(ColorForm(self))
        self.editor.embed_data["color"] = None if value == "none" else int(value)
        await self.open(Designer, interaction)

    async def save(self, interaction: discord.Interaction):
        """Hands the message to the caller, unless Discord would refuse to post it."""
        draft = self.editor
        empty = draft.is_empty() and not draft.message_content
        problems = draft.problems() + ([EMPTY] if empty and not draft.empty_ok else [])
        if problems:
            return await say(interaction, problems[0])
        await interaction.response.defer()
        draft.keep(interaction)
        draft.busy = True
        try:
            refusal = await draft.save(interaction, message_of(draft))
        finally:
            draft.busy = False
        if refusal:
            return await say(interaction, refusal)
        await self.close(interaction, f"{YES} Message saved.")

    async def cancel(self, interaction: discord.Interaction):
        """Closes the designer with nothing saved."""
        await interaction.response.defer()
        await self.close(interaction, CANCELLED)

    async def close(self, interaction: discord.Interaction, text: str):
        """Ends the designer: back to the caller's panel when there is one, else a closing line."""
        draft = self.editor
        draft.rest()
        draft.end()
        if not draft.done:
            return await interaction.edit_original_response(
                content=text, embeds=[], view=None
            )
        with contextlib.suppress(discord.HTTPException):
            await interaction.delete_original_response()
        await draft.done(interaction)


async def open(
    interaction: discord.Interaction,
    message: dict,
    *,
    save,
    parts=ALL_PARTS,
    title: str = "Message",
    placeholders: dict = None,
    fill=None,
    done=None,
    empty_ok: bool = False,
) -> None:
    """Opens the designer on a message, privately; Save runs `save(interaction, message)`, then `done(interaction)` brings the caller's panel back."""
    user, guild = interaction.user.id, interaction.guild_id
    draft = Draft.from_dict(user, guild, copy.deepcopy(message))
    draft.parts, draft.title, draft.placeholders = tuple(parts), title, placeholders
    draft.fill, draft.save, draft.done = fill, save, done
    draft.empty_ok = empty_ok
    draft.state = getattr(interaction, "_state", None)
    draft.screen = screen = Designer(draft)
    if not interaction.response.is_done():
        await interaction.response.send_message(**screen.shown(), ephemeral=True)
        return draft.keep(interaction)
    sent = await interaction.followup.send(**screen.shown(), ephemeral=True, wait=True)
    anchor = SimpleNamespace(
        followup=interaction.followup, edit_original_response=sent.edit
    )
    draft.keep(anchor)


async def setup(bot) -> None:
    """Nothing to load; every file under `shared/` is loaded as an extension."""
