"""The drawing base of every Events card: a parchment page under a strip of the member's background, and the pieces a card is built from. The look is written down in docs/cards.md."""

import asyncio
import datetime
import functools
import io
import math
import os
import re
import unicodedata

import aiohttp

from commands.Events.config import (
    DEFAULT_BG_PATH,
    FONT_PATH,
    FONT_PRESETS,
    FRAMES_DIRECTORY,
)

SCALE = 2  # cards are drawn at twice the size they are laid out in, so they stay sharp
SMOOTH = (
    3  # shapes are drawn this much larger again and shrunk, so their edges are soft
)
WIDTH = 720  # the width of a member's background
EDGE = 24
GAP = 12
BANNER = 96  # the strip of the member's background over a page
AVATAR = 64  # the member's picture on the strip
WORN = 1.2  # how much wider than the avatar an avatar decoration is
FRAME_FOR = 128  # the avatar size a profile frame is made for
DEFAULT_AVATAR = "assets/DefaultIcon.png"
HEAD = 32  # a section's heading band
MARKED = 0.15  # the part of a bar from which a diamond marks where it stands
ROW = 38  # one row of a list

PARCHMENT = (236, 229, 216)
PAPER = (244, 239, 229)  # the lighter inside of a section
RULE = (214, 203, 182)
BAR_SLOT = (226, 217, 199)  # the unfilled part of a bar
INK = (59, 66, 85)
SOFT = (131, 122, 105)  # quiet text on parchment
NAVY = (59, 66, 85)
NIGHT = (45, 51, 68)
CREAM = (236, 229, 216)
MIST = (190, 186, 178)  # quiet text on navy
GOLD = (211, 188, 142)
AMBER = (224, 164, 60)  # the fill of a bar, and a number that matters
BROWN = (156, 107, 50)  # gold as text on parchment
GREEN = (118, 160, 52)
RED = (204, 82, 68)
# The top and bottom colour of an item tile, by its stars; 0 is a locked tile.
# The seven elements, each the colour of one tab's pages: the star and the edge of its headings.
PYRO = (239, 122, 53)
HYDRO = (76, 194, 241)
ANEMO = (116, 194, 168)
ELECTRO = (198, 149, 235)
DENDRO = (165, 200, 59)
CRYO = (159, 214, 227)
GEO = (250, 182, 50)
BAND = 0.5  # how far a heading band is darkened from its tone
TINT = 0.86  # how far a section's paper is from its tone
# The plates of the first three places.
# How hard a card is squeezed as a PNG, 0 to 9: 2 takes half the time of 6 for a file about a sixth larger.
PNG_EFFORT = 2
NAME_ROOM = (
    240  # the width a long name keeps on a strip before the page's name is made smaller
)
STRIP_GAP = 28  # the least space between the page's name and the names on its right
NAME_LIGHT = 175  # the least light a name in the accent has on a strip; its hue stays
FIRST_PLACE = (214, 160, 52)
SECOND_PLACE = (150, 160, 176)
THIRD_PLACE = (176, 118, 78)
RARITY = {
    0: ((104, 108, 116), (140, 144, 150)),
    1: ((111, 115, 121), (141, 145, 151)),
    2: ((74, 118, 100), (126, 172, 134)),
    3: ((78, 100, 140), (95, 165, 192)),
    4: ((94, 87, 137), (177, 133, 198)),
    5: ((156, 107, 50), (228, 170, 84)),
}
TILE_FOOT = (233, 229, 220)  # the sign on a tile without a picture
TILE_EDGE = (201, 190, 168)

EMOTE = re.compile(r"<a?:\w+:(\d+)>")
ASSETS_DIRECTORY = "assets"
TWEMOJI = "https://cdn.jsdelivr.net/gh/jdecked/twemoji@15.1.0/assets/72x72/{}.png"
MENTION = re.compile(r"</([^:>]+):\d+>")
TOKEN = re.compile(r"<a?:\w+:\d+>|<[@#][!&]?\d+>")
MARKUP = re.compile(r"[*_`~|]")
UNDRAWN = re.compile(
    "[\U0001f000-\U0001faff\u2600-\u27bf\u2b00-\u2bff\ufe0f\u200d\U000e0020-\U000e007f]"
)
LONG_NUMBER = re.compile(r"\d{1,3}(?:,\d{3}){2,}(?:\.\d+)?|\d{7,}(?:\.\d+)?")
PART = re.compile(r"\s*(?:/|of)\s*\d")
WORD = re.compile(r"[^\W\d_]{3,}")
UNITS = (
    (10**21, "Sx"),
    (10**18, "Qi"),
    (10**15, "Q"),
    (10**12, "T"),
    (10**9, "B"),
    (10**6, "M"),
    (10**3, "K"),
)
DRAW_LOCK = asyncio.Lock()  # one drawing at a time keeps memory flat


def plain(text) -> str:
    """Gives a text as a card can draw it: commands as /name, no markup, no emoji."""
    text = MENTION.sub(r"/\1", str(text))
    return " ".join(UNDRAWN.sub("", MARKUP.sub("", TOKEN.sub("", text))).split())


def bare(char: str, known) -> str:
    """Gives an accented letter no font has as its plain letter, or nothing when that cannot be drawn either."""
    base = unicodedata.normalize("NFD", char)[0]
    return base if base != char and ord(base) in known else ""


def named(text, path: str = None) -> str:
    """Gives a name as a card can draw it: every character the member's font, the card's own or the spare one has, so an underscore stays; emotes, mentions and what no font has are left out."""
    text = TOKEN.sub("", MENTION.sub(r"/\1", str(text)))
    # An accent typed apart joins its letter, and a fullwidth or mathematical letter becomes the plain one.
    text = unicodedata.normalize("NFKC", text)
    known = glyphs(path or FONT_PATH) | glyphs(FONT_PATH)
    if known:
        known |= spare_glyphs()
        text = "".join(
            c if c.isspace() or ord(c) in known else bare(c, known) for c in text
        )
    return " ".join(UNDRAWN.sub("", text).split())


def short(amount: float, down: bool = False) -> str:
    """Writes an amount as 4Sx, 2.5Qi, 3.1Q, 2.4T, 1.5B, 1.5M, 20K or 300: one decimal under a hundred of a unit, none after, and never a .0. Rounded to the nearest, or down for an amount that must not look larger than it is."""
    sign, amount = "-" * (amount < 0), abs(amount)
    for size, letter in UNITS:
        value = amount / size
        if down:
            if amount < size:
                continue
            value = amount // size if amount >= 100 * size else amount * 10 // size / 10
        elif value < 0.9995 and not (letter == "K" and amount >= 999.5):
            continue
        if value >= 99.95:
            return f"{sign}{value:,.0f}{letter}"
        return f"{sign}{f'{value:.1f}'.removesuffix('.0')}{letter}"
    return f"{sign}{math.floor(amount) if down else round(amount)}"


def number(amount: float, down: bool = False) -> str:
    """Writes an amount the one way every card does: in full with commas under a million, short from there, rounded down when asked."""
    return f"{amount:,.0f}" if abs(amount) < 1_000_000 else short(amount, down)


def compact(text) -> str:
    """Gives a text with every number of a million or more in it written short, so a number is never cut; the reached side of `7 / 9` or `7 of 9` is rounded down, so it never looks finished early."""
    text = str(text)

    def write(found) -> str:
        whole = found.group().replace(",", "")
        amount = float(whole) if "." in whole else int(whole)
        return short(amount, bool(PART.match(text, found.end())))

    return LONG_NUMBER.sub(write, text)


def until(timestamp: float, now: float) -> str:
    """Gives the time left until a moment as 3d 4h, 5h 2m or 12m."""
    left = max(0, int(timestamp - now))
    if left >= 86400:
        return f"{left // 86400}d {left % 86400 // 3600}h"
    if left >= 3600:
        return f"{left // 3600}h {left % 3600 // 60}m"
    return f"{left // 60}m"


def day(timestamp: float) -> str:
    """Gives a moment as a date, such as 4 Mar 2026."""
    moment = datetime.datetime.fromtimestamp(timestamp, datetime.timezone.utc)
    return f"{moment.day} {moment:%b %Y}"


def resolve_font_path(font_name: str | None) -> str:
    """Gives the font file of a preset, or the default font when the preset or its file is missing."""
    font_path = FONT_PRESETS.get(font_name, FONT_PATH) if font_name else FONT_PATH
    return font_path if os.path.exists(font_path) else FONT_PATH


def accent_of(accent_color_hex: str | None):
    """Gives the accent colour as RGB, or None for no colour or one that cannot be read."""
    from PIL import ImageColor

    if not accent_color_hex:
        return None
    try:
        return ImageColor.getrgb(f"#{accent_color_hex.lstrip('#')}")[:3]
    except ValueError:
        return None


def light(color) -> float:
    """Gives how light a colour looks, from 0 to 255."""
    return 0.299 * color[0] + 0.587 * color[1] + 0.114 * color[2]


def blend(color, other, part: float) -> tuple:
    """Gives a colour moved a part of the way to another."""
    return tuple(round(a + (b - a) * part) for a, b in zip(color[:3], other[:3]))


def readable(color, on, apart: int = 90) -> tuple:
    """Gives a colour made lighter or darker, keeping its hue, until it can be told apart from what it is drawn on."""
    import colorsys

    hue, lightness, depth = colorsys.rgb_to_hls(*(part / 255 for part in color[:3]))
    step = 0.04 if light(on) < 128 else -0.04
    for _ in range(25):
        if abs(light(color) - light(on)) >= apart or not 0 <= lightness + step <= 1:
            break
        lightness += step
        color = tuple(
            round(part * 255) for part in colorsys.hls_to_rgb(hue, lightness, depth)
        )
    return color


def bar_fill(accent) -> tuple:
    """Gives the colour a bar is filled with: the member's accent kept apart from the navy track and from the cream page."""
    fill = readable(accent or AMBER, NAVY)
    return blend(fill, AMBER, 0.6) if light(fill) > 205 else fill


@functools.lru_cache(maxsize=16)
def glyphs(path: str) -> frozenset:
    """Gives the characters a font file can draw, read from disk once."""
    from fontTools.ttLib import TTFont

    try:
        with TTFont(path, lazy=True, fontNumber=0) as file:
            return frozenset(file.getBestCmap() or ())
    except Exception:
        return frozenset()


SPARE_FONTS = ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",)


@functools.lru_cache(maxsize=1)
def spare_font() -> str | None:
    """Gives the path of a font with the accented Latin, Greek and Cyrillic letters the card's own lacks, or None when the machine has none."""
    return next((path for path in SPARE_FONTS if os.path.exists(path)), None)


@functools.lru_cache(maxsize=1)
def spare_glyphs() -> frozenset:
    """Gives the letters the spare font adds; scripts written right to left or joined, and accents that sit on another letter, are left out, since they would be drawn wrong."""
    path = spare_font()
    if not path:
        return frozenset()
    return frozenset(
        c for c in glyphs(path) if c < 0x590 and unicodedata.category(chr(c))[0] != "M"
    )


@functools.lru_cache(maxsize=1024)
def pieces(path: str, text: str) -> tuple:
    """Gives a text as (font file, part) pieces: the member's font where it has the character, the card's own where it does not, the spare one after that; a character none can draw is left out."""
    mine, own = glyphs(path), glyphs(FONT_PATH)
    if path == FONT_PATH or not mine:
        mine = mine or own
    parts = []
    for char in text:
        if char.isspace() or ord(char) in mine or not own:
            file = path
        elif ord(char) in own:
            file = FONT_PATH
        elif ord(char) in spare_glyphs():
            file = spare_font()
        else:
            continue
        if parts and parts[-1][0] == file:
            parts[-1][1] += char
        else:
            parts.append([file, char])
    return tuple((file, part) for file, part in parts)


async def download(url: str) -> bytes | None:
    """Gives what a link holds, or None when it cannot be had in five seconds."""
    try:
        async with aiohttp.ClientSession() as session, session.get(
            url, timeout=aiohttp.ClientTimeout(total=5)
        ) as answer:
            return await answer.read() if answer.status == 200 else None
    except Exception:
        return None


def keep_picture(data: bytes, path: str) -> None:
    """Saves a downloaded picture under assets/ as a PNG."""
    from PIL import Image

    os.makedirs(ASSETS_DIRECTORY, exist_ok=True)
    with Image.open(io.BytesIO(data)) as image:
        image.convert("RGBA").save(path)


async def ensure_emote_asset(emote_str: str, asset_name: str) -> str | None:
    """Gives the path of an emote's picture under assets/, downloading it from Discord the first time."""
    path = os.path.join(ASSETS_DIRECTORY, f"{asset_name}.png")
    if os.path.exists(path):
        return path
    match = EMOTE.search(emote_str or "")
    if not match:
        return None
    # The .png render has clean transparency even for animated emotes.
    link = f"https://cdn.discordapp.com/emojis/{match.group(1)}.png?size=128"
    return await kept(link, path)


async def kept(link: str, path: str) -> str | None:
    """Downloads a picture to a path off the event loop; gives the path, or None when it failed."""
    data = await download(link)
    if not data:
        return None
    try:
        await asyncio.to_thread(keep_picture, data, path)
    except Exception:
        return None
    return path


async def icon_path(emote: str) -> str | None:
    """Gives the picture of a custom emote or a standard emoji, kept on disk; None when it cannot be had."""
    if not emote:
        return None
    custom = EMOTE.search(emote)
    if custom:
        return await ensure_emote_asset(emote, f"emote_{custom.group(1)}")
    points = "-".join(f"{ord(char):x}" for char in emote.strip() if char != "\ufe0f")
    path = os.path.join(ASSETS_DIRECTORY, f"emoji_{points}.png")
    if os.path.exists(path):
        return path
    return await kept(TWEMOJI.format(points), path)


async def icon_paths(emotes) -> dict:
    """Gives the picture path of each emote, by the emote."""
    return {emote: await icon_path(emote) for emote in dict.fromkeys(emotes)}


@functools.lru_cache(maxsize=48)
def font(path: str, size: int):
    """Gives a font at a size, read from disk once."""
    from PIL import ImageFont

    return ImageFont.truetype(path, size * SCALE)


@functools.lru_cache(maxsize=96)
def icon(path: str, size: int):
    """Gives a picture at the size it is drawn, whole and in its own shape inside a square, read from disk once."""
    from PIL import Image, ImageOps

    with Image.open(path) as image:
        return ImageOps.pad(
            image.convert("RGBA"),
            (size * SCALE, size * SCALE),
            Image.LANCZOS,
            color=(0, 0, 0, 0),
        )


def first_frame(path: str | None):
    """Gives a background as one still RGB picture, the default one when it cannot be read."""
    from PIL import Image

    try:
        with Image.open(path) as image:
            return image.convert("RGB")
    except Exception:
        with Image.open(DEFAULT_BG_PATH) as image:
            return image.convert("RGB")


def round_avatar(avatar: bytes | None, size: int = AVATAR):
    """Gives the member's avatar cut to a circle at the size it is drawn, or the default icon for a member without one."""
    from PIL import Image, ImageDraw

    size *= SCALE
    try:
        picture = Image.open(io.BytesIO(avatar)).convert("RGBA")
    except Exception:
        picture = Image.open(DEFAULT_AVATAR).convert("RGBA")
    picture = picture.resize((size, size), Image.LANCZOS)
    mask = Image.new("L", (size * 2, size * 2), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size * 2 - 1, size * 2 - 1), fill=255)
    picture.putalpha(mask.resize((size, size), Image.LANCZOS))
    return picture


def worn(look: dict):
    """Gives what a member wears around their avatar, still and at the size it is drawn: their profile frame, else their avatar decoration, else None."""
    from PIL import Image

    try:
        if look.get("frame"):
            with Image.open(f"{FRAMES_DIRECTORY}/{look['frame']}") as image:
                ring = image.convert("RGBA")
            ratio = AVATAR * SCALE / FRAME_FOR
            size = (round(ring.width * ratio), round(ring.height * ratio))
            return ring.resize(size, Image.LANCZOS)
        if look.get("decoration"):
            ring = Image.open(io.BytesIO(look["decoration"])).convert("RGBA")
            side = round(AVATAR * WORN * SCALE)
            return ring.resize((side, side), Image.LANCZOS)
    except Exception:
        return None
    return None


def cover(image, width: int, height: int):
    """Gives a picture scaled and cut around its middle to fill a size in layout units."""
    from PIL import Image

    size = (width * SCALE, height * SCALE)
    ratio = max(size[0] / image.width, size[1] / image.height)
    image = image.resize(
        (
            max(size[0], round(image.width * ratio)),
            max(size[1], round(image.height * ratio)),
        ),
        Image.LANCZOS,
    )
    left, top = (image.width - size[0]) // 2, (image.height - size[1]) // 2
    return image.crop((left, top, left + size[0], top + size[1]))


def corners(x, y, w, h, cut: float) -> list:
    """Gives the points of a box with its four corners cut off."""
    return [
        (x + cut, y),
        (x + w - cut, y),
        (x + w, y + cut),
        (x + w, y + h - cut),
        (x + w - cut, y + h),
        (x + cut, y + h),
        (x, y + h - cut),
        (x, y + cut),
    ]


@functools.lru_cache(maxsize=24)
def tile_face(size: int, stars: int, bare: bool = False):
    """Gives the face of an item tile: the gradient of its stars with the curved corner, over its navy foot unless it is bare, the four corners cut off."""
    from PIL import Image, ImageDraw, ImageOps

    w, foot = size * SCALE, 0 if bare else round(size * 0.3) * SCALE
    big = (w * SMOOTH, (w + foot) * SMOOTH)
    top, bottom = RARITY[stars]
    shade = ImageOps.colorize(
        Image.linear_gradient("L").resize((w, w)), top, bottom
    ).convert("RGBA")
    curve = round(w * 0.24) * SMOOTH
    art = Image.new("L", big, 0)
    draw = ImageDraw.Draw(art)
    draw.rectangle([0, 0, big[0], w * SMOOTH - curve], fill=255)
    draw.rectangle([0, 0, big[0] - curve, w * SMOOTH], fill=255)
    draw.ellipse(
        [big[0] - 2 * curve, w * SMOOTH - 2 * curve, big[0] - 1, w * SMOOTH - 1],
        fill=255,
    )
    edge = corners(0, 0, big[0] - 1, big[1] - 1, 5 * SCALE * SMOOTH)
    whole = Image.new("L", big, 0)
    ImageDraw.Draw(whole).polygon(edge, fill=255)
    line = Image.new("L", big, 0)
    ImageDraw.Draw(line).line([*edge, edge[0]], fill=255, width=SCALE * SMOOTH + 1)
    size_px = (w, w + foot)
    face = Image.new("RGBA", size_px, (*NAVY, 255))
    face.paste(shade, (0, 0), art.resize(size_px, Image.LANCZOS).crop((0, 0, w, w)))
    face.paste((*GOLD, 255), (0, 0), line.resize(size_px, Image.LANCZOS))
    face.putalpha(whole.resize(size_px, Image.LANCZOS))
    return face


def px(*numbers) -> list:
    """Gives layout numbers in the pixels they are drawn in."""
    return [round(number * SCALE) for number in numbers]


def box(x, y, w, h) -> list:
    """Gives a laid-out box in the pixels it is drawn in."""
    return px(x, y, x + w, y + h)


class Card:
    """One drawn card: a parchment page, whose first `top` units are kept for a strip of the member's background."""

    def __init__(self, height: int, look: dict, top: int = 0):
        from PIL import Image, ImageDraw

        self.height, self.top, self.look, self.cut = height, top, look, False
        self.tone = look.get("tone") or GOLD
        self.font_path = look.get("font") or FONT_PATH
        self.accent = look.get("accent")
        self.fill = bar_fill(self.accent)
        self.image = Image.new("RGB", (WIDTH * SCALE, height * SCALE), PARCHMENT)
        self.draw = ImageDraw.Draw(self.image, "RGBA")
        if height > top:
            self.frame()

    @classmethod
    def page(cls, height: int, look: dict, title: str, who: tuple, tone=None):
        """Gives a page: a strip of the member's background with the page's name, whose it is and where, over parchment as tall as its content; `tone` is the colour of its tab."""
        card = cls(BANNER + height, {**look, "tone": tone}, BANNER)
        card.cut = bool(look.get("moving"))
        if not card.cut:
            card.banner(first_frame(look.get("bg")), title, who, worn(look))
        return card

    def banner(self, art, title: str, who: tuple, ring=None, closed: bool = True):
        """Draws the strip over a page on one frame of the member's background: their avatar with what they wear around it, the page's name, whose it is and where."""
        self.strip(art, BANNER)
        self.shade(0, 0, WIDTH, BANNER, (*NIGHT, 185))
        self.trim(BANNER, closed)
        middle = (BANNER - 4) / 2
        avatar = round_avatar(self.look.get("avatar"))
        self.ring(EDGE + AVATAR / 2, middle, AVATAR / 2)
        self.image.paste(avatar, tuple(px(EDGE, middle - AVATAR / 2)), avatar)
        if ring:
            at = (
                round((EDGE + AVATAR / 2) * SCALE - ring.width / 2),
                round(middle * SCALE - ring.height / 2),
            )
            self.image.paste(ring, at, ring)
        self.heading(title, who, BANNER)

    def named(self, text) -> str:
        """Gives a name as this card can draw it in the member's font or its own."""
        return named(text, self.font_path)

    def frame(self):
        """Draws the page's border: a gold line with a paler one inside it, and a diamond in each corner."""
        x, y, w, h = 8, self.top + 9, WIDTH - 16, self.height - self.top - 17
        self.draw.rectangle(box(x, y, w, h), outline=GOLD, width=SCALE)
        self.draw.rectangle(
            box(x + 4, y + 4, w - 8, h - 8),
            outline=blend(GOLD, PARCHMENT, 0.55),
            width=SCALE // 2,
        )
        for cx in (x, x + w):
            for cy in (y, y + h):
                self.diamond(cx, cy, 6, PARCHMENT, GOLD)
                self.diamond(cx, cy, 2.5, self.tone)

    def strip(self, art, tall: int, y: int = 0):
        """Pastes a background across the card, cut to a height."""
        self.image.paste(cover(art, WIDTH, tall), (0, y * SCALE))

    def shade(self, x, y, w, h, fill):
        """Darkens a box with a see-through colour."""
        self.draw.rectangle(box(x, y, w, h), fill=fill)

    def fade(self, y, h, color=NIGHT, most: int = 215):
        """Darkens a band of the card more and more towards its lower edge."""
        from PIL import Image

        size = (WIDTH * SCALE, round(h * SCALE))
        veil = Image.linear_gradient("L").resize(size).point(lambda v: v * most // 255)
        self.image.paste(Image.new("RGB", size, color), (0, round(y * SCALE)), veil)

    def trim(self, y, mark: bool = True):
        """Closes a strip with a navy line and a gold line, and a diamond in the middle unless another picture goes on under it."""
        self.draw.rectangle(box(0, y - 4, WIDTH, 4), fill=NAVY)
        self.draw.rectangle(box(0, y - 1.5 * (not mark), WIDTH, 1.5), fill=GOLD)
        if mark:
            self.diamond(WIDTH / 2, y - 1, 8, NAVY, GOLD)
            self.diamond(WIDTH / 2, y - 1, 3, self.tone)

    def heading(self, title: str, who: tuple, tall: int):
        """Writes a page's name on its strip beside a star, and whose it is and where on the right."""
        middle = (tall - 4) / 2
        name, place = self.named(who[0]) or "Member", self.named(who[1])
        left = EDGE + AVATAR + 18
        self.star(left + 11, middle, 11, self.tone)
        right = WIDTH - EDGE
        most = right - left - 32 - STRIP_GAP
        side = max(self.width(name, 17), self.width(place, 14))
        title, size = self.shrink(title, 30, most - min(side, NAME_ROOM), 20)
        self.text(left + 32, middle, title, size, CREAM, "lm", True, NIGHT)
        room = most - self.width(title, size)
        ink = readable(self.accent, (0, 0, 0), NAME_LIGHT) if self.accent else CREAM
        lift = 10 if place else 0
        self.text(
            right, middle - lift, self.fit(name, 17, room), 17, ink, "rm", True, NIGHT
        )
        self.text(
            right, middle + 12, self.fit(place, 14, room), 14, CREAM, "rm", True, NIGHT
        )

    def width(self, text: str, size: int) -> float:
        """Gives how wide a text is drawn."""
        return (
            sum(
                font(file, size).getlength(part)
                for file, part in pieces(self.font_path, str(text))
            )
            / SCALE
        )

    def fit(self, text: str, size: int, room: float) -> str:
        """Gives a text cut with an ellipsis to the room it has."""
        if self.width(text, size) <= room:
            return text
        while len(text) > 1 and self.width(text + "...", size) > room:
            text = text[:-1]
        return text.rstrip() + "..."

    def shrink(self, text: str, size: int, room: float, least: int = 14) -> tuple:
        """Gives a text and the largest size, down to the least, at which it fits a width; cut short if none does."""
        while size > least and self.width(text, size) > room:
            size -= 1
        return self.fit(text, size, room), size

    def count(self, text, size: int, room: float, least: int = 12) -> tuple:
        """Gives a value, its numbers written short from a million, and the largest size at which it fits a width; a number is never cut, words are as a last resort."""
        text = compact(text)
        while size > least and self.width(text, size) > room:
            size -= 1
        return (self.fit(text, size, room) if WORD.search(text) else text), size

    def wrap(self, text: str, size: int, room: float, limit: int = 2) -> list:
        """Gives a text broken into at most `limit` lines of the room it has."""
        lines, words = [], text.split()
        while words and len(lines) < limit:
            line = words.pop(0)
            while words and self.width(f"{line} {words[0]}", size) <= room:
                line += " " + words.pop(0)
            lines.append(line)
        if words:
            lines[-1] = self.fit(f"{lines[-1]} {' '.join(words)}", size, room)
        return [self.fit(line, size, room) for line in lines]

    def text(self, x, y, text, size=17, fill=INK, anchor="la", shadow=False, edge=None):
        """Writes a text; with a shadow under it where it sits on a picture, and a dark edge around it where the picture may be as light as the text."""
        parts = pieces(self.font_path, str(text))
        x -= self.width(text, size) * {"l": 0, "m": 0.5, "r": 1}[anchor[0]]
        for file, part in parts:
            at = (round(x * SCALE), round(y * SCALE))
            style = dict(font=font(file, size), anchor="l" + anchor[1])
            if edge:
                style.update(stroke_width=max(2, size * SCALE // 12), stroke_fill=edge)
            if shadow:
                under = dict(style, stroke_fill=(0, 0, 0, 170))
                self.draw.text(
                    (at[0], at[1] + SCALE), part, fill=(0, 0, 0, 170), **under
                )
            self.draw.text(at, part, fill=fill, **style)
            x += font(file, size).getlength(part) / SCALE

    def shape(self, points: list, fill=None, outline=None, width: float = 1):
        """Draws a filled or outlined shape with soft edges; points are in layout units."""
        from PIL import Image, ImageDraw

        pad = width + 1
        left = min(x for x, _ in points) - pad
        top = min(y for _, y in points) - pad
        right = max(x for x, _ in points) + pad
        bottom = max(y for _, y in points) + pad
        at = px(left, top)
        size = [max(1, value) for value in px(right - left, bottom - top)]
        big = (size[0] * SMOOTH, size[1] * SMOOTH)
        ratio = SCALE * SMOOTH
        spots = [((x - left) * ratio, (y - top) * ratio) for x, y in points]
        for color, closed in ((fill, True), (outline, False)):
            if not color:
                continue
            mask = Image.new("L", big, 0)
            pen = ImageDraw.Draw(mask)
            if closed:
                pen.polygon(spots, fill=255)
            else:
                pen.line(spots, fill=255, width=round(width * ratio), joint="curve")
            mask = mask.resize(size, Image.LANCZOS)
            if len(color) == 4:
                mask = mask.point(lambda v, a=color[3]: v * a // 255)
            self.image.paste(tuple(color[:3]), tuple(at), mask)

    def diamond(self, cx, cy, r, fill=None, outline=None, width: float = 1.5):
        """Draws a diamond around a point."""
        points = [(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)]
        self.shape(points, fill)
        if outline:
            self.shape([*points, points[0]], None, outline, width)

    def star(self, cx, cy, r, fill=GOLD):
        """Draws a four-point star around a point."""
        waist = r * 0.24
        points = []
        for dx, dy in ((0, -1), (1, 0), (0, 1), (-1, 0)):
            points.append((cx + dx * r, cy + dy * r))
            points.append((cx + (dx - dy) * waist, cy + (dy + dx) * waist))
        self.shape(points, fill)

    def plate(self, x, y, w, h, fill, cut: float = 6, outline=None):
        """Draws a box with its four corners cut off, the shape of headings and tags."""
        points = corners(x, y, w, h, cut)
        self.shape(points, fill)
        if outline:
            self.shape([*points, points[0]], None, outline, 1.5)

    def band(self, tone=None) -> tuple:
        """Gives the colour of a heading band: the page's tone, or another, darkened until cream reads on it."""
        return blend(tone or self.tone, NIGHT, BAND)

    def head(
        self, x, y, w, text: str, note: str = None, color=CREAM, tone=None
    ) -> float:
        """Draws a section's heading band in the page's tone, or another: a star on a tab of the full tone, a name in cream, a number or a note on the right; gives where the section's content starts."""
        tone = tone or self.tone
        self.plate(x, y, w, HEAD, self.band(tone))
        self.shape(
            [(x + 6, y), (x + 38, y), (x + 30, y + HEAD), (x, y + HEAD), (x, y + 6)],
            tone,
        )
        self.star(x + 17, y + HEAD / 2, 8, NIGHT)
        note, small = self.count(note or "", 15, w * 0.55)
        room = w - 60 - (self.width(note, small) + 16 if note else 0)
        self.text(x + 46, y + HEAD / 2, self.fit(text, 17, room), 17, CREAM, "lm")
        self.text(x + w - 14, y + HEAD / 2, note, small, color, "rm")
        return y + HEAD

    def section(
        self, x, y, w, h, text: str, note: str = None, color=CREAM, tone=None
    ) -> float:
        """Draws a section: its heading band over a box of paper tinted with its tone, edged in it; gives where its content starts."""
        tone = tone or self.tone
        self.draw.rectangle(
            box(x, y + HEAD / 2, w, h - HEAD / 2),
            fill=blend(tone, PAPER, TINT),
            outline=blend(tone, RULE, 0.55),
            width=SCALE,
        )
        return self.head(x, y, w, text, note, color, tone)

    def rule(self, x, y, w):
        """Draws the thin line between two rows."""
        self.draw.line(px(x, y, x + w, y), fill=RULE, width=SCALE)

    def divider(self, x, y, w):
        """Draws an ornamental line: gold, with a diamond in its middle."""
        middle = x + w / 2
        self.draw.line(px(x, y, middle - 12, y), fill=GOLD, width=SCALE)
        self.draw.line(px(middle + 12, y, x + w, y), fill=GOLD, width=SCALE)
        self.diamond(middle, y, 5, None, GOLD)
        self.diamond(middle, y, 2, GOLD)

    def stat(
        self, x, y, w, name: str, value: str, note: str = "", picture=None, sign=None
    ):
        """Draws one row of a name and its number: a small tile with a sign, or a diamond, the name, the number on the right with its picture before it, a quiet note before that."""
        middle = y + ROW / 2
        if sign:
            self.tile(x + 1, middle - 11, 22, sign[1], sign=sign[0], bare=True)
        else:
            self.diamond(x + 12, middle, 5, readable(self.tone, PAPER, 40))
        value, size = self.count(value, 19, w * 0.5)
        self.text(x + w - 2, middle, value, size, INK, "rm")
        end = x + w - 2 - self.width(value, size) - 8
        if picture:
            self.icon(picture, end - 20, middle - 10, 20)
            end -= 28
        name = self.fit(name, 16, end - x - 34)
        self.text(x + 34, middle, name, 16, SOFT, "lm")
        room = end - x - 34 - self.width(name, 16) - 10
        if note and self.width(note, 14) <= room:
            self.text(end, middle + 1, note, 14, SOFT, "rm")

    def cell(self, x, y, w, name: str, value: str, color=INK):
        """Draws a name over its number, centred in a column."""
        name, small = self.shrink(name, 14, w - 8, 12)
        self.text(x + w / 2, y + 2, name, small, SOFT, "ma")
        value, size = self.count(value, 21, w - 8)
        self.text(x + w / 2, y + 36, value, size, color, "mm")

    def bar(self, x, y, w, part: float, fill=None, h: float = 10):
        """Draws a progress bar: a pale slot with pointed ends and a navy edge, filled from a least length to its end by the part, with a diamond where it stands once there is room for one; an empty bar is only the slot."""
        middle, tip = y + h / 2, h / 2
        track = [
            (x, middle),
            (x + tip, y),
            (x + w - tip, y),
            (x + w, middle),
            (x + w - tip, y + h),
            (x + tip, y + h),
        ]
        self.shape(track, BAR_SLOT)
        part = max(0.0, min(1.0, part))
        if part > 0:
            least, most = h * 1.2, w - tip - 1
            end = x + (w if part == 1 else least + (most - least) * part)
            cut = min(end, x + w - tip)
            self.shape(
                [
                    (x, middle),
                    (x + tip, y),
                    (cut, y),
                    (end, middle) if end > cut else (cut, middle),
                    (cut, y + h),
                    (x + tip, y + h),
                ],
                fill or self.fill,
            )
        self.shape([*track, track[0]], None, NAVY, 1.5)
        if MARKED <= part < 1 and w * part >= h * 2:
            self.diamond(min(end, x + w - tip - 2), middle, h * 0.6, PAPER, NAVY)

    def icon(self, path: str | None, x, y, size: int):
        """Pastes a picture, or a gold star when there is none."""
        if path and os.path.exists(path):
            picture = icon(path, size)
            return self.image.paste(picture, tuple(px(x, y)), picture)
        self.star(x + size / 2, y + size / 2, size * 0.42, GOLD)

    def tile(
        self,
        x,
        y,
        size,
        stars=3,
        picture=None,
        foot="",
        locked=False,
        sign=None,
        bare=False,
    ):
        """Draws an item tile: a picture or a drawn sign on the colour of its stars, over a navy foot with a number unless it is bare; grey with a padlock when locked. Gives its height."""
        face = tile_face(size, 0 if locked else stars, bare)
        self.image.paste(face, tuple(px(x, y)), face)
        inner = round(size * 0.68)
        cx, cy = x + size / 2, y + size / 2
        if locked:
            self.lock(cx, cy, size * 0.42, TILE_FOOT)
        elif picture and os.path.exists(picture):
            self.icon(picture, cx - inner / 2, cy - inner / 2, inner)
        else:
            self.sign(sign, cx, cy, size * 0.3)
        if bare:
            return size
        tall = round(size * 0.3)
        foot, small = self.count(foot, max(13, round(size * 0.2)), size - 6, 10)
        self.text(cx, y + size + tall / 2, foot, small, MIST if locked else CREAM, "mm")
        return size + tall

    def sign(self, name, cx, cy, r, fill=TILE_FOOT):
        """Draws the sign of a kind of reward around a point: a ring, a pack, a ribbon, a picture, a letter, a drop of colour, a price tag, a heart, a chest, a coin, a tower, a spark; a star for any other."""
        if name == "frame":
            ring = [
                (cx + r * dx, cy + r * dy)
                for dx, dy in ((0, -1), (0.72, -0.72), (1, 0), (0.72, 0.72))
            ]
            ring += [(2 * cx - px_, 2 * cy - py) for px_, py in ring]
            self.shape([*ring, ring[0], ring[1]], None, fill, r * 0.24)
            self.diamond(cx, cy - r, r * 0.3, fill)
        elif name == "pack":
            self.plate(cx - r, cy - r * 0.45, 2 * r, r * 1.4, fill, r * 0.2)
            self.plate(cx - r * 1.1, cy - r * 0.95, 2.2 * r, r * 0.42, fill, r * 0.12)
            self.draw.rectangle(
                box(cx - r * 0.14, cy - r * 0.45, r * 0.28, r * 1.4), fill=(*NAVY, 110)
            )
        elif name == "title":
            w, h = r * 2.2, r * 0.9
            self.shape(
                [
                    (cx - w / 2, cy - h / 2),
                    (cx + w / 2, cy - h / 2),
                    (cx + w / 2 - h / 2, cy),
                    (cx + w / 2, cy + h / 2),
                    (cx - w / 2, cy + h / 2),
                    (cx - w / 2 + h / 2, cy),
                ],
                fill,
            )
            self.star(cx, cy, h * 0.36, (*NAVY, 150))
        elif name == "picture":
            self.plate(cx - r * 1.1, cy - r * 0.8, r * 2.2, r * 1.6, fill, r * 0.2)
            self.shape(
                [
                    (cx - r * 0.85, cy + r * 0.55),
                    (cx - r * 0.25, cy - r * 0.2),
                    (cx + r * 0.15, cy + r * 0.25),
                    (cx + r * 0.45, cy - r * 0.05),
                    (cx + r * 0.85, cy + r * 0.55),
                ],
                (*NAVY, 150),
            )
            self.diamond(cx + r * 0.55, cy - r * 0.42, r * 0.17, (*NAVY, 150))
        elif name == "font":
            for dx in (-0.62, 0.62):
                self.shape(
                    [(cx + dx * r, cy + r * 0.85), (cx, cy - r * 0.95)],
                    None,
                    fill,
                    r * 0.3,
                )
            self.shape(
                [(cx - r * 0.38, cy + r * 0.3), (cx + r * 0.38, cy + r * 0.3)],
                None,
                fill,
                r * 0.24,
            )
        elif name == "colour":
            self.shape(
                [
                    (cx, cy - r * 1.1),
                    (cx + r * 0.75, cy + r * 0.15),
                    (cx + r * 0.5, cy + r * 0.8),
                    (cx, cy + r * 1.05),
                    (cx - r * 0.5, cy + r * 0.8),
                    (cx - r * 0.75, cy + r * 0.15),
                ],
                fill,
            )
            self.diamond(cx, cy + r * 0.3, r * 0.3, (*NAVY, 150))
        elif name == "price":
            self.shape(
                [
                    (cx - r * 1.1, cy),
                    (cx - r * 0.45, cy - r * 0.7),
                    (cx + r * 1.05, cy - r * 0.7),
                    (cx + r * 1.05, cy + r * 0.7),
                    (cx - r * 0.45, cy + r * 0.7),
                ],
                fill,
            )
            self.diamond(cx - r * 0.5, cy, r * 0.2, (*NAVY, 170))
            self.shape(
                [(cx + r * 0.05, cy + r * 0.3), (cx + r * 0.65, cy - r * 0.3)],
                None,
                (*NAVY, 150),
                r * 0.18,
            )
        elif name == "heart":
            self.shape(
                [
                    (cx, cy + r),
                    (cx - r * 1.05, cy - r * 0.05),
                    (cx - r * 0.95, cy - r * 0.7),
                    (cx - r * 0.45, cy - r * 0.95),
                    (cx, cy - r * 0.5),
                    (cx + r * 0.45, cy - r * 0.95),
                    (cx + r * 0.95, cy - r * 0.7),
                    (cx + r * 1.05, cy - r * 0.05),
                ],
                fill,
            )
        elif name == "chest":
            self.plate(cx - r, cy - r * 0.85, 2 * r, r * 0.75, fill, r * 0.3)
            self.draw.rectangle(box(cx - r, cy + r * 0.05, 2 * r, r * 0.8), fill=fill)
            self.diamond(cx, cy, r * 0.3, (*NAVY, 170))
        elif name == "coin":
            self.draw.ellipse(box(cx - r, cy - r, 2 * r, 2 * r), fill=fill)
            self.diamond(cx, cy, r * 0.48, (*NAVY, 150))
        elif name == "tower":
            for dx in (-0.95, -0.25, 0.45):
                self.draw.rectangle(
                    box(cx + dx * r, cy - r, r * 0.5, r * 0.5), fill=fill
                )
            self.draw.rectangle(
                box(cx - r * 0.95, cy - r * 0.6, r * 1.9, r * 1.6), fill=fill
            )
            self.draw.rectangle(
                box(cx - r * 0.25, cy + r * 0.2, r * 0.5, r * 0.8), fill=(*NAVY, 150)
            )
        elif name == "spark":
            self.star(cx - r * 0.15, cy + r * 0.1, r * 0.85, fill)
            self.star(cx + r * 0.7, cy - r * 0.65, r * 0.4, fill)
        elif name != "blank":
            self.star(cx, cy, r * 0.95, fill)

    def mark(self, x, y, size, done: bool):
        """Draws the mark of something done or on: a green diamond with a tick, or a hollow diamond."""
        cx, cy, r = x + size / 2, y + size / 2, size / 2
        if not done:
            return self.diamond(cx, cy, r - 1, None, SOFT)
        self.diamond(cx, cy, r, GREEN)
        tick = [(-0.38, 0.02), (-0.1, 0.3), (0.4, -0.26)]
        self.shape(
            [(cx + px_ * r, cy + py * r) for px_, py in tick],
            None,
            (255, 255, 255),
            max(1.5, size * 0.11),
        )

    def lock(self, cx, cy, size, fill=SOFT):
        """Draws a padlock around a point."""
        w, h = size * 0.62, size * 0.46
        left, top = cx - w / 2, cy - h / 2 + size * 0.16
        self.plate(left, top, w, h, fill, size * 0.08)
        r = w * 0.3
        bow = [
            (cx - r, top + 1),
            (cx - r, top - r * 0.9),
            (cx - r * 0.5, top - r * 1.6),
        ]
        bow += [
            (cx + r * 0.5, top - r * 1.6),
            (cx + r, top - r * 0.9),
            (cx + r, top + 1),
        ]
        self.shape(bow, None, fill, size * 0.11)

    def tag(self, x, y, text: str, right=False, size=14, fill=NAVY):
        """Draws a small label on a cut-corner plate: cream on navy or on the colour given; night on the page's own colour when `fill` is True and on grey when it is False; gives its width."""
        w, h = self.width(text, size) + 20, size + 10
        x -= w * right
        pale = fill in (True, False)
        self.plate(x, y, w, h, (MIST, self.tone)[fill] if pale else fill, 5)
        self.text(x + w / 2, y + h / 2, text, size, NIGHT if pale else CREAM, "mm")
        return w

    def empty(self, x, y, w, h, text: str, hint: str = None):
        """Draws the empty state of a section: an ornamental line over a few quiet words, and a number or a time under them when there is one."""
        middle = y + h / 2 - (9 if hint else 0)
        self.divider(x + w / 2 - 70, middle - 14, 140)
        self.text(x + w / 2, middle + 8, self.fit(text, 17, w - 24), 17, SOFT, "mm")
        if hint:
            self.text(
                x + w / 2, middle + 31, self.fit(hint, 15, w - 24), 15, BROWN, "mm"
            )

    def strike(self, x, y, text: str, size: int, fill=SOFT, anchor="la"):
        """Writes a text crossed out, as a price that no longer applies; gives its width."""
        w = self.width(text, size)
        self.text(x, y, text, size, fill, anchor)
        left = x - w if anchor[0] == "r" else x
        line = y if anchor[1] == "m" else y + size * 0.62
        self.draw.line(px(left - 2, line, left + w + 2, line), fill=fill, width=SCALE)
        return w

    def price(self, right, middle, coin, cost: int, full: int = None, room=200):
        """Writes a price ending at a point: the coin and the amount, the full price crossed out before it when it is lower. Gives where it starts."""
        amount, old = number(cost), number(full) if full else ""
        if full and cost < 1_000_000:
            old = f"{full:,}"
        if self.width(amount, 19) + self.width(old, 15) + 40 > room:
            amount, old = short(cost), short(full) if full else ""
        self.text(right, middle, amount, 19, INK, "rm")
        left = right - self.width(amount, 19) - 28
        self.icon(coin, left, middle - 11, 22)
        if old:
            self.strike(left - 8, middle, old, 15, SOFT, "rm")
            left -= 8 + self.width(old, 15)
        return left

    def ring(self, cx, cy, r):
        """Draws the thin gold ring an avatar sits in."""
        self.draw.ellipse(
            px(cx - r - 3, cy - r - 3, cx + r + 3, cy + r + 3),
            fill=(*NIGHT, 150),
            outline=GOLD,
            width=SCALE,
        )

    def png(self, name: str) -> io.BytesIO:
        """Gives the finished card as a named in-memory PNG; without its strip when that is sent on its own as a moving picture."""
        image = self.image
        if self.cut:
            image = image.crop((0, self.top * SCALE, *image.size))
        return saved(image, name)


def saved(image, name: str) -> io.BytesIO:
    """Gives a picture as a named in-memory PNG."""
    data = io.BytesIO()
    image.save(data, "PNG", optimize=False, compress_level=PNG_EFFORT)
    data.name = f"{name}.png"
    data.seek(0)
    return data


async def render(draw, look: dict, data: dict):
    """Draws a card off the event loop, one drawing at a time."""
    async with DRAW_LOCK:
        return await asyncio.to_thread(draw, look, data)


async def setup(bot):
    pass
