"""How a member's cards look: the Customize page under Settings of the balance command shows the changes on a card as they are made, and nothing is stored until Save; a background is uploaded through a form on that page."""

import asyncio
import contextlib
import functools
import glob
import logging
import os
import re
import time

import discord
from discord.ext import commands
from discord.ui import ActionRow, Select, Separator, TextDisplay

from commands.Events.cardBase import DRAW_LOCK, accent_of, resolve_font_path
from commands.Events.config import (
    ANIMATED_INVENTORY_BG_PATH,
    CUSTOMIZE,
    DEFAULT_BG_PATH,
    FONT_PRESETS,
    FRAMES_DIRECTORY,
    INVENTORY_BG_PATH,
)
from commands.Events.helperFunctions import (
    get_cosmetics,
    get_pinned_item,
    get_user_inventory,
    pin_item,
    unpin_all_items,
    upsert_cosmetics,
)
from commands.Events.mora import ICONS
from commands.Events.moraCards import moves
from commands.Events.quests import update_quest
from commands.Events.trackData import is_elite_active
from shared.Utility import panels
from utils.replies import CANCELLED, NO, WENT_WRONG, YES, say

CARD_SIZE = (720, 256)
# The choices one menu holds, and how many a page shows next to More Choices.
OPTIONS, MENU = 25, 24
MORE = "more"
# The longest label of a menu choice, name shown on a line, and custom title that can be typed.
LABEL_LIMIT, SHOWN, TITLE_LIMIT = 100, 80, 100
HEX = re.compile(r"[0-9a-fA-F]{6}")
EMOTE = re.compile(r"<a?:\w+:\d+>")
# The cosmetics column of each part that is stored as it is kept in the panel.
COLUMNS = {
    "frame": "selected_profile_frame",
    "font": "selected_font",
    "accent": "selected_embed_color_hex",
}
# How old a waiting upload is, in seconds, before no open panel can still hold it.
STALE = 3600
UPLOAD_LABEL = "Upload Background"
ATTACH = f"Press **{UPLOAD_LABEL}** and attach it again."
PLACEHOLDERS = "*The numbers on the card are placeholders.*"
# The emoji on the choices of each part's menu, by its name in the balance command's emojis.
MENU_ICONS = {"frame": "look", "font": "another", "title": "milestones", "pin": "items"}
NOT_OWNED = "Not owned, preview only"
UNOWNED = "*You don't own this frame, so it won't be saved.*"
PICTURE = ("Picture", "A PNG or JPG. Pages show its middle as a 720x96 strip", False)
GIF = ("Animated GIF", "Elite Track: a GIF in place of the picture", False)
NO_FILE = f"{NO} No file was attached. Attach a picture and send the form again."
ANIMATED_LOST = "Default, your animated one is missing"
FONTS_LOCKED = "🔒 More fonts: Elite Track"
TITLES_LOCKED = "🔒 Custom titles: Elite Track"
ACCENT_LOCKED = "🔒 Elite Track"
ACCENT_PAUSED = "*It shows while your Elite Track is active.*"
PIN_NOTE = "*It shows next to your name when you win a minigame.*"
CLOSED = f"{NO} This page has closed. Open {CUSTOMIZE} again."
NOTHING = f"{NO} There is nothing to save yet. Change a part first."
BOTH = f"{NO} You can't set a static and an animated background at the same time. Choose one."
GIF_REFUSED = f"{NO} You haven't unlocked a **custom animated GIF background** on the Elite Track yet."
NOT_A_GIF = f"{NO} An animated background must be a GIF file."
BAD_IMAGE = f"{NO} I couldn't process that image. Please try another PNG or JPEG file."
BAD_GIF = f"{NO} I couldn't process that GIF. Please try another GIF file."
BAD_LENGTH = f"{NO} That isn't a hex color. Use a 6-digit code such as `#ff0000`."
BAD_DIGITS = f"{NO} That isn't a hex color. Use only 0-9 and A-F, such as `#ff0000`."
ACCENT_REFUSED = (
    f"{NO} You haven't unlocked a **custom accent color** on the Elite Track yet."
)
FONT_REFUSED = (
    f"{NO} You haven't unlocked **custom font presets** on the Elite Track yet."
)
FONT_GONE = f"{NO} That font isn't available. Pick one from the list."
TITLE_REFUSED = f"{NO} You haven't unlocked custom titles on the Elite Track yet. You can still pick a title you own from the list."
EMPTY_TITLE = f"{NO} A custom title can't be empty."
TITLE_GONE = f"{NO} You no longer own that title. Pick one from the list."
FRAME_GONE = f"{NO} The **{{}}** profile frame isn't available right now."
NOT_OWNED_ITEM = f"{NO} **{{}}** isn't in your inventory. Pick an item from the list."
UPLOAD_LOST = f"{NO} I couldn't find your upload. {ATTACH}"
NOT_SAVED = f"{NO} I couldn't save your background. {ATTACH}"


def resolve_animated_background_path(animated_background: str | None) -> str | None:
    """Finds a stored animated background by path or by name, with or without `.gif`."""
    if not animated_background:
        return None
    if os.path.exists(animated_background):
        return animated_background
    candidate = f"{ANIMATED_INVENTORY_BG_PATH}/{animated_background}"
    if os.path.exists(candidate):
        return candidate
    if not animated_background.lower().endswith(".gif"):
        candidate = f"{candidate}.gif"
        if os.path.exists(candidate):
            return candidate
    return None


async def process_animated_background_upload(
    attachment: discord.Attachment, output_path: str
):
    """Saves an uploaded GIF at `output_path`, each frame cut to the card's size and dimmed."""
    temp_path = f"{output_path}.upload"
    await attachment.save(temp_path)
    try:
        async with DRAW_LOCK:
            await asyncio.to_thread(dim_animation, temp_path, output_path)
    finally:
        remove(temp_path)


def dim_animation(temp_path: str, output_path: str):
    """Writes the GIF at `temp_path` to `output_path` with each frame cut to the card's size and dimmed."""
    from PIL import Image, ImageEnhance, ImageOps, ImageSequence

    frames, durations, disposals = [], [], []
    with Image.open(temp_path) as image:
        for frame in ImageSequence.Iterator(image):
            fitted = ImageOps.fit(
                frame.convert("RGBA"),
                CARD_SIZE,
                method=Image.LANCZOS,
                centering=(0.5, 0.5),
            )
            frames.append(ImageEnhance.Brightness(fitted).enhance(0.4))
            durations.append(frame.info.get("duration", 100))
            disposals.append(frame.info.get("disposal", 2))
    if not frames:
        raise ValueError("Animated background must contain at least one frame")
    frames[0].save(
        output_path,
        save_all=True,
        append_images=frames[1:],
        duration=durations,
        loop=0,
        disposal=disposals,
        optimize=False,
    )


def save_static_background(path):
    """Cuts the picture at `path` to the card's shape from its middle, saves it, then dims it."""
    from PIL import Image, ImageEnhance

    image = Image.open(path)
    width, height = image.size
    shape = CARD_SIZE[0] / CARD_SIZE[1]
    if width / height > shape:
        offset = (width - int(shape * height)) / 2
        box = (offset, 0, width - offset, height)
    else:
        offset = (height - int(width / shape)) / 2
        box = (0, offset, width, height - offset)
    card = image.crop(box).resize(CARD_SIZE, Image.LANCZOS)
    card.save(path)
    ImageEnhance.Brightness(card).enhance(0.4).save(path)


def remove(path):
    """Deletes a file if it can."""
    try:
        os.remove(path)
    except Exception:
        pass


def sweep(uid: int) -> None:
    """Deletes a member's waiting uploads that outlived every panel, such as those a restart left behind."""
    for folder in (INVENTORY_BG_PATH, ANIMATED_INVENTORY_BG_PATH):
        for path in glob.glob(f"{glob.escape(folder)}/{uid}-temp*"):
            with contextlib.suppress(OSError):
                if time.time() - os.path.getmtime(path) > STALE:
                    os.remove(path)


def mention(item):
    """Gives an inventory item as shown to members: a role mention for a role ID."""
    return f"<@&{item}>" if str(item).isdigit() else item


def frame_label(file):
    """Gives a frame's name without its ending, marked when it moves."""
    name = file.split(".")[0]
    return f"{name} (Animated)" if file.lower().endswith(".gif") else name


def frame_files() -> list:
    """Gives the name of every profile frame file there is."""
    if not os.path.isdir(FRAMES_DIRECTORY):
        return []
    return [
        file
        for file in os.listdir(FRAMES_DIRECTORY)
        if not file.startswith(".")
        and not os.path.isdir(os.path.join(FRAMES_DIRECTORY, file))
    ]


def short(text, limit=LABEL_LIMIT) -> str:
    """Gives a text on one line, cut to what a menu or a line of the panel shows."""
    text = " ".join(f"{text}".split())
    return text if len(text) <= limit else f"{text[: limit - 1].rstrip()}…"


def title_label(name: str) -> str:
    """Gives a title's name for a menu, which cannot show emoji: without them, marked when one moves."""
    plain = EMOTE.sub("", name).strip() or "Title"
    return f"{plain} (Animated)" if "<a:" in name else plain


def read_hex(typed: str) -> str:
    """Gives the six digits of a typed hex color; ValueError with the sentence to show otherwise."""
    digits = typed.strip().lstrip("#")
    if len(digits) != 6:
        raise ValueError(BAD_LENGTH)
    if not HEX.fullmatch(digits):
        raise ValueError(BAD_DIGITS)
    return digits


class CustomizePanel(panels.Panel):
    """The changes to a member's look waiting on the Customize page: what the card is drawn with, one control per part, Save and Cancel. It is never sent itself; `host` is the pages it sits in."""

    intro = "Change a part below and the card follows. Nothing is saved until you press **Save**."
    apology = WENT_WRONG
    status = False

    def __init__(self, interaction: discord.Interaction, open_panels: dict, host):
        super().__init__(interaction)
        self.host = host
        self.member = interaction.user
        self.channel_id = interaction.channel_id
        self.client = interaction.client
        # The member's open panel by member ID, kept on the cog.
        self.open_panels = open_panels
        # The parts changed and not yet saved, by part.
        self.draft = {}
        # The page each long menu is on, by part.
        self.menu_pages = {}
        # What to tell the member once a press ended the changes, and whether they were stored.
        self.ending = None
        self.stored_now = False
        # The columns of an upload already moved into place whose save failed, stored by the next Save.
        self.owed = {}
        # Set once this panel has closed the one before it, so that a newer panel closes them in order.
        self.settled = asyncio.Event()

    @property
    def who(self) -> tuple:
        """Gives the pool, member ID and server ID the inventory helpers take."""
        return self.client.pool, self.owner_id, self.guild.id

    async def load(self) -> None:
        """Reads what the member owns, has chosen and has unlocked."""
        pool, uid, gid = self.who
        self.cosmetics, self.elite, self.inventory, self.pinned, self.files = (
            await asyncio.gather(
                get_cosmetics(pool, gid, uid),
                is_elite_active(pool, uid, gid),
                get_user_inventory(pool, uid, gid),
                get_pinned_item(pool, uid, gid),
                asyncio.to_thread(frame_files),
            )
        )
        self.cosmetics = self.cosmetics or {}
        self.static = f"{INVENTORY_BG_PATH}/{uid}.png"
        self.has_static = os.path.exists(self.static)

    def unlocked(self, column: str) -> bool:
        """Says whether an Elite Track unlock is bought and the Elite Track is running."""
        return bool(self.elite and self.cosmetics.get(column))

    def stored(self, part: str):
        """Gives the saved value of a part, in the form the draft keeps it."""
        saved = self.cosmetics
        if part == "frame":
            return saved.get("selected_profile_frame") or None
        if part == "font":
            return saved.get("selected_font") or "Default"
        if part == "accent":
            return saved.get("selected_embed_color_hex") or None
        if part == "pin":
            return self.pinned
        if saved.get("selected_custom_title"):
            return ("custom", saved["selected_custom_title"])
        key = saved.get("selected_title")
        return ("owned", key) if key else None

    def now(self, part: str):
        """Gives a part as the panel shows it: the change waiting, else what is saved."""
        return self.draft[part] if part in self.draft else self.stored(part)

    def change(self, part: str, value) -> None:
        """Keeps a change to a part, or drops it when it is what is saved already."""
        if value == self.stored(part):
            self.draft.pop(part, None)
        else:
            self.draft[part] = value

    def owned_frames(self) -> list:
        """Gives the frames the member owns."""
        return list(self.cosmetics.get("frames") or [])

    def owned_titles(self) -> dict:
        """Gives the names of the titles the member owns, by key."""
        names = {}
        for entry in self.cosmetics.get("titles") or []:
            if len(entry) >= 2 and entry[1]:
                names.setdefault(entry[0], entry[1])
        return names

    def savable(self) -> dict:
        """Gives the waiting changes that Save stores: all but a frame the member does not own."""
        kept = dict(self.draft)
        if kept.get("frame") and kept["frame"] not in self.owned_frames():
            del kept["frame"]
        return kept

    def background(self) -> str:
        """Gives the background file the card is drawn on, the way the inventory picks it."""
        if "background" in self.draft:
            return self.draft["background"][1]
        animated = self.elite and self.cosmetics.get("selected_animated_background")
        if animated:
            return resolve_animated_background_path(animated) or DEFAULT_BG_PATH
        return self.static if self.has_static else DEFAULT_BG_PATH

    async def look(self) -> dict:
        """Gives what the card is drawn with: the saved look, or the changes waiting over it."""
        if not self.draft:
            return self.host.look
        font = self.draft.get("font") or (
            self.cosmetics.get("selected_font") if self.elite else None
        )
        accent = self.now("accent") if self.elite else None
        background, frame = self.background(), self.now("frame")
        return {
            **self.host.look,
            "bg": background,
            "frame": frame,
            "accent": accent_of(accent),
            "font": resolve_font_path(font),
            "color": discord.Color(int(accent, 16)) if accent else None,
            "title": self.title_text(),
            "moving": await asyncio.to_thread(moves, background, frame),
        }

    def title_text(self) -> str | None:
        """Gives the words of the title chosen, or None."""
        title = self.now("title")
        if not title:
            return None
        kind, value = title
        return value if kind == "custom" else self.owned_titles().get(value)

    def frame_choices(self) -> list:
        """Lists the frames as (file, label, note): the owned ones first, then the rest to preview."""
        owned = [frame for frame in self.owned_frames() if frame in self.files]
        rest = [frame for frame in self.files if frame not in owned]
        by_name = functools.partial(
            sorted, key=lambda frame: frame_label(frame).lower()
        )
        return [(frame, frame_label(frame), None) for frame in by_name(owned)] + [
            (frame, frame_label(frame), NOT_OWNED) for frame in by_name(rest)
        ]

    def font_choices(self) -> list:
        """Lists the fonts the member may use: the default, and the presets once unlocked."""
        free = self.unlocked("selected_font_unlocked")
        return [
            (font, font, None) for font in FONT_PRESETS if free or font == "Default"
        ]

    def title_choices(self) -> list:
        """Lists no title and the titles the member owns."""
        owned = self.owned_titles().items()
        return [(None, "No title", None)] + [
            (("owned", key), title_label(name), None) for key, name in owned
        ]

    def pin_choices(self) -> list:
        """Lists nothing pinned and the items the member bought, each once."""
        found = {}
        for item in self.inventory:
            name = f"{item[0]}"
            if item[2] == 0 or name in found:
                continue
            role = self.guild.get_role(int(name)) if name.isdigit() else None
            kind = "Role" if name.isdigit() else "Title"
            found[name] = f"{kind}: {role.name if role else name}"
        return [(None, "Nothing pinned", None)] + [
            (name, label, None) for name, label in found.items()
        ]

    def menu(self, part: str, choices: list, placeholder: str):
        """Gives the menu of a part, each choice with the part's emoji, or None when the only choice is to have nothing; over 25 choices are shown a page at a time, with More Choices as the last one."""
        if not choices[1:] and choices[0][0] in (None, "Default"):
            return None
        pages = -(-len(choices) // MENU) if len(choices) > OPTIONS else 1
        page = self.menu_pages.get(part, 0) % pages
        first = page * MENU if pages > 1 else 0
        shown = choices[first : first + MENU] if pages > 1 else choices
        current = self.now(part)
        options = [
            discord.SelectOption(
                label=short(label),
                value=f"{first + place}",
                description=note,
                default=value == current,
                emoji=ICONS[MENU_ICONS[part]],
            )
            for place, (value, label, note) in enumerate(shown)
        ]
        if pages > 1:
            note = panels.page_of(page, pages)
            options.append(
                discord.SelectOption(label="More Choices", value=MORE, description=note)
            )
        made = Select(placeholder=placeholder, options=options)

        async def chosen(interaction):
            await self.act(self.pick, interaction, part, choices, made.values[0])

        made.callback = chosen
        return made

    async def pick(self, interaction, part: str, choices: list, value: str) -> None:
        """Keeps what was picked in a menu, or turns the menu to its next page."""
        if value == MORE:
            self.menu_pages[part] = self.menu_pages.get(part, 0) + 1
        else:
            self.change(part, choices[int(value)][0])

    def background_line(self) -> str:
        """Says which background the card has."""
        kind = self.draft.get("background", (None,))[0]
        stored = self.elite and self.cosmetics.get("selected_animated_background")
        if kind:
            shown = f"New {'GIF' if kind == 'animated' else 'picture'}, not saved yet"
        elif stored:
            found = resolve_animated_background_path(stored)
            shown = "Your GIF" if found else ANIMATED_LOST
        else:
            shown = "Your picture" if self.has_static else "Default"
        return shown

    def frame_line(self) -> str:
        """Names the frame shown, and says so when it is only a preview."""
        frame = self.now("frame")
        if not frame:
            return "None"
        name = short(frame_label(frame), SHOWN)
        return (
            name
            if "frame" in self.savable() or "frame" not in self.draft
            else f"{name}, preview only\n{UNOWNED}"
        )

    def title_line(self) -> str:
        """Names the title chosen."""
        title = self.now("title")
        if not title:
            return "None"
        kind, value = title
        return short(
            value if kind == "custom" else self.owned_titles().get(value, "None"), SHOWN
        )

    def upload_button(self):
        """Gives the button that asks for a background file: a picture, and a GIF too once the Elite Track unlocked it."""
        fields = [PICTURE]
        if self.unlocked("selected_animated_background_unlocked"):
            fields.append(GIF)
        fields = [panels.file(name, hint, required) for name, hint, required in fields]
        return self.form(UPLOAD_LABEL, "Background", fields, self.set_background)

    async def set_background(self, interaction, picture, gif=None) -> None:
        """Keeps an uploaded picture or GIF as the waiting background, checked against what the member owns now, or says why it cannot be used."""
        if picture and gif:
            return await say(interaction, BOTH)
        await self.load()
        if not (picture or gif):
            return await say(interaction, NO_FILE)
        if gif and not self.unlocked("selected_animated_background_unlocked"):
            return await say(interaction, GIF_REFUSED)
        if gif and not gif.filename.lower().endswith(".gif"):
            return await say(interaction, NOT_A_GIF)
        await self.stage(interaction, picture, gif)

    async def stage(self, interaction, background, animated_background) -> None:
        """Cuts and dims an upload into a waiting file of this panel alone and puts it in the panel's changes; a file that cannot be read is refused."""
        self.discard()
        name = f"{self.owner_id}-temp-{interaction.id}"
        await asyncio.to_thread(sweep, self.owner_id)
        try:
            if animated_background:
                waiting = "animated", f"{ANIMATED_INVENTORY_BG_PATH}/{name}.gif"
                await process_animated_background_upload(
                    animated_background, waiting[1]
                )
            else:
                waiting = "static", f"{INVENTORY_BG_PATH}/{name}.png"
                await background.save(waiting[1])
                async with DRAW_LOCK:
                    await asyncio.to_thread(save_static_background, waiting[1])
        except Exception:
            logging.exception("Processing a background failed")
            remove(waiting[1])
            return await say(interaction, BAD_GIF if animated_background else BAD_IMAGE)
        if self.expired:  # the member opened Customize somewhere else meanwhile
            return remove(waiting[1])
        self.draft["background"] = waiting

    def lines(self) -> list:
        """Gives the panel's lines as (name, value, button or None, menu or None)."""
        accent, pin = self.now("accent"), self.now("pin")
        color = None
        if self.cosmetics.get("embed_color"):
            color = self.form(
                "Change Color",
                "Accent Color",
                [panels.box("Hex Code", accent and f"#{accent}", max_length=9)],
                self.set_accent,
            )
        custom = None
        if self.unlocked("selected_custom_title_unlocked"):
            kept = self.now("title") or ("", "")
            typed = kept[1][:TITLE_LIMIT] if kept[0] == "custom" else ""
            custom = self.form(
                "Change Custom Title",
                "Custom Title",
                [panels.box("Title", typed, max_length=TITLE_LIMIT)],
                self.set_title,
            )
        fonts = "" if self.unlocked("selected_font_unlocked") else f"\n{FONTS_LOCKED}"
        shade = f"`#{accent}`" if accent else "None"
        if color and not self.elite:
            shade += f"\n{ACCENT_PAUSED}"
        return [
            ("Background", self.background_line(), self.upload_button(), None),
            (
                "Profile Frame",
                self.frame_line(),
                None,
                (
                    self.menu("frame", self.frame_choices(), "Choose a frame")
                    if self.files
                    else None
                ),
            ),
            (
                "Font",
                f"{self.now('font')}{fonts}",
                None,
                self.menu("font", self.font_choices(), "Choose a font"),
            ),
            ("Accent Color", shade if color else ACCENT_LOCKED, color, None),
            (
                "Title",
                self.title_line() + ("" if custom else f"\n{TITLES_LOCKED}"),
                custom,
                self.menu("title", self.title_choices(), "Choose a title"),
            ),
            (
                "Pinned Item",
                f"{short(mention(pin), SHOWN) if pin else 'None'}\n{PIN_NOTE}",
                None,
                self.menu("pin", self.pin_choices(), "Choose an item to pin"),
            ),
        ]

    def parts(self) -> list:
        """Gives what the page shows under the menus: a line and a menu per part, then Save, Cancel and the buttons that ask for a color or a title."""
        made, asks = [Separator()], []
        lines = self.lines()
        for spot, (name, value, button, menu) in enumerate(lines):
            lead = f"{self.intro}\n{PLACEHOLDERS}\n" if not spot else ""
            made.append(TextDisplay(f"{lead}**{name}:** {value}"))
            if button:
                asks.append(button)
            if menu:
                made.append(ActionRow(menu))
        save = self.button("Save", self.save, discord.ButtonStyle.success)
        save.disabled = not (self.savable() or self.owed)
        made.append(ActionRow(save, self.button("Cancel", self.cancel), *asks))
        return made

    def keep(self, edit) -> None:
        """Hands how to edit the message to the pages, which restart the time they stay usable."""
        self.host.keep(edit)

    async def refresh(self, interaction: discord.Interaction = None) -> None:
        """Shows the Customize page again with what the member owns now; after Save or Cancel the changes are let go first and the member is told."""
        if self.expired:
            return
        said = self.ending
        if said:
            self.ending = None
            self.discard()
            self.draft = {}
            if self.stored_now:
                await self.host.reload()
            self.stored_now = False
        await self.host.show(interaction, "look")
        if said:
            await say(interaction, said)

    def finish(self) -> None:
        """Ends the panel for good: deletes the uploads still waiting and lets go of the member."""
        self.discard()
        self.draft = {}
        if self.open_panels.get(self.owner_id) is self:
            del self.open_panels[self.owner_id]
        self.retire()

    def discard(self) -> None:
        """Deletes the upload that was waiting."""
        if "background" in self.draft:
            remove(self.draft.pop("background")[1])

    async def close(self) -> None:
        """Ends the changes from outside a press, when the member opened Customize somewhere else: the pages go back to Settings."""
        if self.expired:
            return
        self.finish()
        await self.host.dropped()

    async def act(self, handler, interaction: discord.Interaction, *values) -> None:
        """Runs a press or a sent form and redraws, holding every other press until the card is drawn; a panel that ended says so."""
        if self.expired or self.ending:
            return await say(interaction, CLOSED)
        if self.busy:
            return await say(interaction, panels.STILL_WORKING)
        self.running += 1
        try:
            await self.run(handler, interaction, *values)
            await self.refresh(interaction)
        finally:
            self.running -= 1

    async def set_accent(self, interaction, typed: str) -> None:
        """Keeps a typed accent color, or says why it cannot be used."""
        if not self.cosmetics.get("embed_color"):
            return await say(interaction, ACCENT_REFUSED)
        try:
            self.change("accent", read_hex(typed))
        except ValueError as error:
            await say(interaction, f"{error}")

    async def set_title(self, interaction, typed: str) -> None:
        """Keeps a typed custom title, or says why it cannot be used."""
        if not self.unlocked("selected_custom_title_unlocked"):
            return await say(interaction, TITLE_REFUSED)
        if not typed.strip():
            return await say(interaction, EMPTY_TITLE)
        self.change("title", ("custom", typed.strip()))

    async def cancel(self, interaction) -> None:
        """Ends the panel with nothing saved."""
        self.ending = CANCELLED

    def problems(self, changes: dict) -> dict:
        """Gives, by part, why a waiting change can no longer be saved."""
        found = {}
        frame, font, title = (
            changes.get("frame"),
            changes.get("font"),
            changes.get("title"),
        )
        kind, upload = changes.get("background", (None, None))
        if frame and frame not in self.files:
            found["frame"] = FRAME_GONE.format(short(frame_label(frame), SHOWN))
        if font and font not in FONT_PRESETS:
            found["font"] = FONT_GONE
        elif font and font != "Default" and not self.unlocked("selected_font_unlocked"):
            found["font"] = FONT_REFUSED
        if "accent" in changes and not self.cosmetics.get("embed_color"):
            found["accent"] = ACCENT_REFUSED
        if title and title[0] == "custom":
            if not self.unlocked("selected_custom_title_unlocked"):
                found["title"] = TITLE_REFUSED
        elif title and title[1] not in self.owned_titles():
            found["title"] = TITLE_GONE
        pin = changes.get("pin")
        if pin and not any(item[0] == f"{pin}" for item in self.inventory):
            found["pin"] = NOT_OWNED_ITEM.format(short(mention(pin), SHOWN))
        if kind == "animated" and not self.unlocked(
            "selected_animated_background_unlocked"
        ):
            found["background"] = GIF_REFUSED
        elif kind and not os.path.exists(upload):
            found["background"] = UPLOAD_LOST
        return found

    def keep_upload(self, kind: str, upload: str) -> dict:
        """Moves a waiting upload to the member's own background file and gives the column that changes."""
        gif = kind == "animated"
        kept = (
            f"{ANIMATED_INVENTORY_BG_PATH}/{self.owner_id}.gif" if gif else self.static
        )
        os.replace(upload, kept)
        return {"selected_animated_background": f"{self.owner_id}.gif" if gif else None}

    async def save(self, interaction) -> None:
        """Stores every waiting change at once, after checking each against what the member owns now; a change that fails the check is dropped and named, and nothing is stored."""
        if self.ending:
            return
        await self.load()
        changes = self.savable()
        refused = self.problems(changes)
        for part in refused:
            if part == "background":
                self.discard()
            self.draft.pop(part, None)
        if refused:
            return await say(interaction, "\n".join(refused.values()))
        if not changes and not self.owed:
            return await say(interaction, NOTHING)
        if "background" in changes:
            try:
                self.owed = self.keep_upload(*changes["background"])
            except OSError:
                logging.exception("Saving a background failed")
                self.discard()
                return await say(interaction, NOT_SAVED)
            del self.draft["background"]
        columns = dict(self.owed)
        for part, column in COLUMNS.items():
            if part in changes:
                columns[column] = changes[part]
        if "title" in changes:
            kind, value = changes["title"] or (None, None)
            columns["selected_title"] = value if kind == "owned" else None
            columns["selected_custom_title"] = value if kind == "custom" else None
        pool, uid, gid = self.who
        if columns:
            await upsert_cosmetics(pool, gid, uid, **columns)
        self.owed = {}
        if "pin" in changes:
            if changes["pin"]:
                await pin_item(pool, uid, gid, changes["pin"])
            else:
                await unpin_all_items(pool, uid, gid)
        self.ending = f"{YES} Your profile is saved.\n{self.summary(changes)}"
        self.stored_now = True
        self.draft = {}
        try:
            await update_quest(
                uid, gid, self.channel_id, {"customize_profile": 1}, self.client
            )
        except Exception:
            logging.exception("Counting the customize quest failed")

    def summary(self, changes: dict) -> str:
        """Lists what was saved, a line for each part."""
        done = []
        if "background" in changes:
            gif = changes["background"][0] == "animated"
            done.append("New animated background" if gif else "New background")
        if "frame" in changes:
            done.append(
                f"Profile frame **{short(frame_label(changes['frame']), SHOWN)}**"
            )
        if "font" in changes:
            done.append(f"Font **{changes['font']}**")
        if "accent" in changes:
            done.append(f"Accent color `#{changes['accent']}`")
        if "title" in changes:
            title = changes["title"]
            name = title and (
                title[1] if title[0] == "custom" else self.owned_titles()[title[1]]
            )
            done.append(f"Title **{short(name, SHOWN)}**" if title else "Title removed")
        if "pin" in changes:
            pin = changes["pin"]
            done.append(
                f"Pinned item **{short(mention(pin), SHOWN)}**"
                if pin
                else "Pinned item removed"
            )
        return "\n".join(f"- {line}" for line in done)


class Customize(commands.Cog):
    """Keeps each member's open Customize page, reached from the balance command's Settings."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        # Each member's open panel, by member ID.
        self.panels = {}

    async def begin(self, host, interaction: discord.Interaction) -> CustomizePanel:
        """Gives the pages of the balance command the changes their Customize page keeps, closing the member's older ones."""
        panel = CustomizePanel(interaction, self.panels, host)
        await panel.load()
        await self.register(panel)
        return panel

    async def register(self, panel: CustomizePanel) -> None:
        """Makes a panel the member's open one and closes the one before it."""
        older, self.panels[panel.owner_id] = self.panels.get(panel.owner_id), panel
        try:
            await self.take_over(older, panel)
        finally:
            panel.settled.set()

    async def take_over(self, old: CustomizePanel, panel: CustomizePanel) -> None:
        """Closes the member's older panel once it closed its own older one and is idle; its waiting changes move to the new one when both are in the same server."""
        if old is None:
            return
        await old.settled.wait()
        while old.busy:
            await asyncio.sleep(0.1)
        if old.expired or old.ending:
            return
        if old.guild.id == panel.guild.id:
            panel.draft, old.draft = old.draft, {}
        await old.close()


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Customize(bot))
