"""The drawn cards of the balance command: each page and the moving strip over it, all built from the base in cardBase."""

import functools
import io
import os

from commands.Events.cardBase import (
    AMBER,
    ANEMO,
    AVATAR,
    BANNER,
    BROWN,
    CREAM,
    CRYO,
    DENDRO,
    EDGE,
    ELECTRO,
    FIRST_PLACE,
    FRAME_FOR,
    GAP,
    GEO,
    GOLD,
    GREEN,
    HEAD,
    HYDRO,
    INK,
    NAVY,
    PAPER,
    PYRO,
    RARITY,
    RED,
    ROW,
    RULE,
    SCALE,
    SECOND_PLACE,
    SOFT,
    THIRD_PLACE,
    TINT,
    WIDTH,
    Card,
    accent_of,
    blend,
    box,
    compact,
    named,
    number,
    plain,
    px,
    readable,
    short,
    worn,
)
from commands.Events.config import (
    DEFAULT_BG_PATH,
    FRAMES_DIRECTORY,
    GLOBAL_MORA_EMOTE,
    GLOBAL_SIGIL_EMOTE,
    GUILD_MORA_EMOTE,
    GUILD_SIGIL_EMOTE,
)

# The four currency pictures of the wallets, in the order they are drawn: this server, then every server.
CURRENCY_EMOTE_ASSETS = {
    "guild_mora": GUILD_MORA_EMOTE,
    "guild_sigils": GUILD_SIGIL_EMOTE,
    "global_mora": GLOBAL_MORA_EMOTE,
    "global_sigils": GLOBAL_SIGIL_EMOTE,
}
INNER = WIDTH - EDGE * 2
# The plate of a place: the first three have their own colour.
PLACES = {1: FIRST_PLACE, 2: SECOND_PLACE, 3: THIRD_PLACE}
# The colour of each tab's pages, by the state its button opens.
TONES = {
    "home": GEO,
    "graph": HYDRO,
    "track": ELECTRO,
    "domain": ANEMO,
    "settings": CRYO,
}
BAR = 96  # the bar of a quest
COUNT = 100  # the column of a quest's count
# The colour of each cycle of quests, by its name.
CYCLES = {"Daily": DENDRO, "Weekly": HYDRO, "Monthly": ELECTRO}
# The tile of a quest by a word of its key: the sign drawn on it and the stars that colour it.
QUEST_SIGNS = (
    ("gift", ("pack", 4)),
    ("hug", ("heart", 4)),
    ("chest", ("chest", 2)),
    ("mora", ("coin", 5)),
    ("purchase", ("price", 5)),
    ("pack", ("pack", 2)),
    ("building", ("tower", 2)),
    ("customize", ("colour", 4)),
    ("summon", ("spark", 4)),
    ("minigame", ("spark", 3)),
)
RANK_STEPS = (10, 50, 100, 150)  # the total levels a rank's band changes colour at
# The tile of a setting by a word of its name: the sign drawn on it and the stars that colour it.
SETTING_SIGNS = (
    ("chest", ("chest", 5)),
    ("minigame", ("spark", 4)),
    ("sigil", ("coin", 4)),
)
TITLE = 34  # the line a member's title is written on
WALLET = 58  # one currency of a wallet
LIST_ROWS = 12
GRAPH_POINTS = 400
MOVING = 1.5  # how much larger than its layout a moving strip is drawn
# The colour of each perk's number on Track, in the order they are drawn.
GRAPH_FILL = 120  # how solid the fill under a graph's line is at its top, of 255
# The tile of each record on Stats: the sign drawn on it and the stars that colour it.
RECORD_SIGNS = {
    "First played": ("title", 3),
    "Active days": ("colour", 5),
    "Minigame wins": ("spark", 4),
    "Average daily": ("coin", 5),
    "Largest day": ("coin", 4),
    "Chests opened": ("chest", 2),
}
LOST = (255, 190, 176)  # a note of something broken, on a heading band
FOOT = 22  # the room under the last section of a page
# What a track reward is drawn as, by the words its name starts with or holds: the stars of its tile and the sign on it.
REWARDS = (
    ("Prestige", 5, "prestige", ""),
    ("Drop Pack", 4, None, "pack"),
    ("Animated Background", 5, None, "picture"),
    ("Custom GIF", 5, None, "picture"),
    ("Animated Frame", 5, None, "frame"),
    ("Static Frame", 4, None, "frame"),
    ("Animated Title", 4, None, "title"),
    ("Server Title", 3, None, "title"),
    ("Custom Title", 5, None, "title"),
    ("Custom Card Font", 5, None, "font"),
    ("Custom", 5, None, "colour"),
    ("Express", 4, "chest", ""),
    ("Unlocks", 4, "mora", ""),
    ("Mora", 3, "mora", ""),
    ("Shop", 4, None, "price"),
    ("Kingdom", 4, None, "price"),
    ("Chest", 3, "chest", ""),
    ("Summon", 3, None, ""),
)
BIG = ("10", "30", "67", "69")  # the amounts that give a reward's tile one more star


def frames_of(path: str):
    """Gives every frame of a picture with how long and how each frame is shown; a still picture is one frame."""
    from PIL import Image, ImageSequence

    with Image.open(path) as image:
        if not path.lower().endswith(".gif"):
            return [image.convert("RGBA")], [100], [2]
        frames, durations, disposals = [], [], []
        for frame in ImageSequence.Iterator(image):
            frames.append(frame.convert("RGBA"))
            durations.append(frame.info.get("duration", 100))
            disposals.append(frame.info.get("disposal", 2))
        return frames, durations, disposals


def background_frames(path: str | None):
    """Gives the frames of a background, falling back to the default one when it cannot be read."""
    try:
        return frames_of(path)
    except Exception:
        return frames_of(DEFAULT_BG_PATH)


def amount(value) -> str:
    """Gives a count as every card writes it; a value that is not a plain count is written as it came."""
    if isinstance(value, (int, float)):
        return number(value)
    return number(int(value)) if str(value).isdigit() else str(value)


def wallet(card: Card, x, y, w, name: str, rows: list):
    """Draws one wallet: a heading over a row for each currency with its picture on a tile, the amount, in full while it fits at a smaller size, and the place."""
    top = card.section(x, y, w, HEAD + len(rows) * WALLET + 4, name)
    for spot, (picture, have, place) in enumerate(rows):
        middle = top + 2 + WALLET / 2 + spot * WALLET
        if spot:
            card.rule(x + 12, middle - WALLET / 2, w - 24)
        card.tile(x + 12, middle - 22, 44, 5 if spot == 0 else 4, picture, bare=True)
        ranked = 0
        if place not in (None, "N/A", ""):
            fill = PLACES.get(place, NAVY)
            ranked = card.tag(
                x + w - 12, middle - 12, f"#{amount(place)}", True, 14, fill
            )
        room = w - 90 - ranked
        whole = f"{int(str(have).replace(',', '')):,}"
        size = next((s for s in range(27, 18, -1) if card.width(whole, s) <= room), 0)
        text, size = (whole, size) if size else card.count(amount(have), 27, room, 17)
        card.text(x + 68, middle, text, size, INK, "lm")


def ring_frames(look: dict):
    """Gives the frames of a member's profile frame at the size a strip draws it, with how long and how each is shown; one None without a frame."""
    from PIL import Image

    path = f"{FRAMES_DIRECTORY}/{look['frame']}" if look.get("frame") else None
    if not path or not os.path.exists(path):
        return [worn(look)], [100], [2]
    rings, durations, disposals = frames_of(path)
    ratio = AVATAR * SCALE / FRAME_FOR
    size = (round(rings[0].width * ratio), round(rings[0].height * ratio))
    return [ring.resize(size, Image.LANCZOS) for ring in rings], durations, disposals


@functools.lru_cache(maxsize=256)
def moved(path: str, changed: float) -> bool:
    """Says whether a picture file has frames that differ; `changed` is when the file was last written, so a new upload is read again."""
    try:
        frames = frames_of(path)[0]
    except Exception:
        return False
    return any(frame.tobytes() != frames[0].tobytes() for frame in frames[1:])


def moves(background: str | None, frame: str | None) -> bool:
    """Says whether a member's strip moves: their background or their profile frame is a picture with frames that differ."""
    paths = [background, f"{FRAMES_DIRECTORY}/{frame}" if frame else None]
    return any(
        moved(path, os.path.getmtime(path))
        for path in paths
        if path and os.path.exists(path)
    )


def draw_strip(look: dict, data: dict) -> io.BytesIO:
    """Draws the strip over a page as a moving picture, for a member whose background or profile frame moves; the page is then sent without its own."""
    from PIL import Image

    backgrounds, durations, disposals = background_frames(look.get("bg"))
    rings, ring_durations, ring_disposals = ring_frames(look)
    if len(backgrounds) == 1:
        durations, disposals = ring_durations, ring_disposals
    total = len(backgrounds) if len(backgrounds) > 1 else len(rings)

    def strips():
        """Gives the strip of each frame, half again as large as it is laid out, in the 256 colours that keep its small bright parts."""
        for spot in range(total):
            card = Card(BANNER, {**look, "tone": data.get("tone")}, BANNER)
            art, ring = backgrounds[spot % len(backgrounds)], rings[spot % len(rings)]
            card.banner(art.convert("RGB"), data["title"], data["who"], ring, False)
            size = (round(WIDTH * MOVING), round(BANNER * MOVING))
            small = card.image.resize(size, Image.LANCZOS)
            yield small.quantize(
                256, Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE
            )

    strip, frames = io.BytesIO(), strips()
    strip.name = "strip.gif"
    next(frames).save(
        strip,
        format="GIF",
        save_all=True,
        append_images=frames,
        duration=durations,
        loop=0,
        disposal=disposals,
        optimize=False,
    )
    strip.seek(0)
    return strip


def draw_title(card: Card, y, title: str) -> None:
    """Writes a member's title across the page between two gold lines, a star on either side of it."""
    text, size = card.shrink(title, 21, INNER - 150, 15)
    half = card.width(text, size) / 2
    middle = y + TITLE / 2
    card.text(WIDTH / 2, middle, text, size, BROWN, "mm")
    for side in (-1, 1):
        at = WIDTH / 2 + side * (half + 18)
        card.star(at, middle, 7, GOLD)
        end = WIDTH / 2 + side * (INNER / 2 - 6)
        card.draw.line(px(at + side * 14, middle, end, middle), fill=GOLD, width=SCALE)
        card.diamond(end, middle, 3, GOLD)


def draw_balance(look: dict, data: dict) -> io.BytesIO:
    """Draws the Balance page: the member's title when they wear one, then what they hold in this server and in every server; a sample bar under it when the page previews a look."""
    title = named(data.get("wears") or "", look.get("font"))
    lead = TITLE + 6 if title else 0
    sample = (GAP + HEAD + 56) if data.get("sample") else 0
    card = Card.page(
        16 + lead + HEAD + 2 * WALLET + 4 + sample + FOOT,
        look,
        data["name"],
        data["who"],
        data.get("tone"),
    )
    y = BANNER + 18
    if title:
        draw_title(card, y, title)
    y += lead
    half = (INNER - GAP) / 2
    for spot, (name, rows) in enumerate(data["wallets"]):
        wallet(card, EDGE + spot * (half + GAP), y, half, name, rows)
    if sample:
        y += HEAD + 2 * WALLET + 4 + GAP
        top = card.section(EDGE, y, INNER, HEAD + 56, "Preview")
        card.text(EDGE + 16, top + 28, "Tier 12", 19, INK, "lm")
        card.text(WIDTH - EDGE - 16, top + 28, "Tier 13", 19, SOFT, "rm")
        card.bar(EDGE + 100, top + 21, INNER - 200, 0.62, h=14)
    return card.png(data.get("file", "balance"))


def grouped(rows: list, title: str) -> list:
    """Gives the rows of a list as (heading, rows) groups; rows before any heading go under the page's name."""
    groups = []
    for row in rows:
        if row.get("head"):
            groups.append((row, []))
            continue
        if not groups:
            groups.append(({"head": title}, []))
        groups[-1][1].append(row)
    return groups


def draw_row(card: Card, y, row: dict, wide: float, marked: bool) -> None:
    """Draws one row of a list: a mark, a small tile with the sign of what it is (gold with a star when pinned, grey when not earned), a tier, a name in its role's colour, a middle column, then a date or a bar before the number on the right, which every row of its group keeps in one column."""
    middle, x = y + ROW / 2, EDGE + 14
    color = SOFT if row.get("quiet") else INK
    if row.get("locked"):
        card.lock(x + 9, middle, 20)
        x, color = x + 30, SOFT
    elif row.get("done") is not None:
        card.mark(x, middle - 9, 18, row["done"])
        x += 30
    elif marked and not row.get("sign"):
        x += 30
    if row.get("sign"):
        sign, stars = row["sign"]
        if row.get("pinned"):
            sign, stars = None, 5
        elif row.get("done") is False:
            stars = 0
        card.tile(x - 2, middle - 12, 24, stars, sign=sign, bare=True)
        x += 32
    if row.get("lead"):
        card.text(x + 34, middle, row["lead"], 16, SOFT, "rm")
        x += 46
    if row.get("tiles"):
        stars, picture, sign = row["tiles"][0]
        card.tile(x, middle - 11, 22, stars, picture, sign=sign, bare=True)
        x += 30
    end = WIDTH - EDGE - 14
    if row.get("tag"):
        end -= card.tag(end, middle - 12, row["tag"], right=True) + 8
    note, size = card.count(plain(row.get("note", "")), 16, 230)
    card.text(end, middle, note, size, INK if row.get("strong") else SOFT, "rm")
    if row.get("middle") is not None:
        wide = card.width(note, size) if note else 0
    end -= wide + (14 if wide else 0)
    if "part" in row:
        card.bar(
            end - 150, middle - 5, 150, row["part"], GREEN if row.get("done") else None
        )
        end -= 162
    elif row.get("aside"):
        aside = card.fit(plain(row["aside"]), 15, 130)
        card.text(end, middle, aside, 15, SOFT, "rm")
        end -= card.width(aside, 15) + 14
    if row.get("middle") is not None:
        at = EDGE + INNER * 0.52
        owned = row.get("elite", True)
        if row.get("tiles"):
            stars, picture, sign = row["tiles"][1]
            card.tile(
                at,
                middle - 11,
                22,
                stars if owned else 0,
                picture,
                sign=sign,
                bare=True,
            )
            at += 30
        text = card.fit(plain(row["middle"]), 16, end - at)
        card.text(at, middle, text, 16, BROWN if owned else SOFT, "lm")
        at = EDGE + INNER * 0.52
        end = at - 12
    card.text(
        x,
        middle,
        card.fit(card.named(row["name"]) or "Unnamed", 17, end - x),
        17,
        (
            readable(row["color"], PAPER, 110)
            if row.get("color") and color == INK
            else color
        ),
        "lm",
    )


def draw_list(look: dict, data: dict) -> io.BytesIO:
    """Draws one page of a long list: each group of rows is a section under its heading."""
    groups = grouped(data["rows"], data["title"])
    tall = sum(HEAD + len(rows) * ROW + 6 + GAP for _, rows in groups) - GAP
    card = Card.page(
        16 + (tall if groups else HEAD + 84) + FOOT,
        look,
        data["title"],
        data["who"],
        data.get("tone"),
    )
    y = BANNER + 18
    if not groups:
        top = card.section(EDGE, y, INNER, HEAD + 84, data.get("head", data["title"]))
        card.empty(EDGE, top, INNER, 84, data.get("empty", "Nothing here yet"))
    marked = any(
        row.get("locked") or row.get("done") is not None for row in data["rows"]
    )
    for head, rows in groups:
        top = card.section(
            EDGE, y, INNER, HEAD + len(rows) * ROW + 6, "", head.get("note")
        )
        leads = any(row.get("lead") for row in rows)
        x = EDGE + (90 if leads else 46)
        end = EDGE + INNER - 14
        if head.get("note"):
            end -= card.width(card.count(head["note"], 15, INNER * 0.55)[0], 15) + 16
        if head.get("middle"):
            at = EDGE + INNER * 0.52
            text = card.fit(plain(head["middle"]), 17, end - at - 30)
            card.text(at, y + HEAD / 2, text, 17, GOLD, "lm")
            if not all(row.get("elite", True) for row in rows):
                card.lock(at + card.width(text, 17) + 16, y + HEAD / 2 - 2, 17, GOLD)
            end = at - 12
        name = card.fit(plain(head["head"]), 17, end - x)
        card.text(x, y + HEAD / 2, name, 17, CREAM, "lm")
        wide = max(
            (
                card.width(card.count(plain(row.get("note", "")), 16, 230)[0], 16)
                for row in rows
            ),
            default=0,
        )
        if head.get("middle"):
            card.draw.rectangle(
                box(at - 10, top, EDGE + INNER - at + 9, len(rows) * ROW + 5),
                fill=blend(GEO, PAPER, 0.8),
            )
        for spot, row in enumerate(rows):
            if spot:
                card.rule(EDGE + 12, top + 3 + spot * ROW, INNER - 24)
            draw_row(card, top + 3 + spot * ROW, row, wide, marked)
        y += HEAD + len(rows) * ROW + 6 + GAP
    return card.png("list")


def smooth(history: list) -> list:
    """Gives (time, running total) for each entry, oldest first, each averaged with up to three entries on either side; the ends are not averaged, so the line ends at the true total printed over it."""
    moments, totals, total = [], [], 0
    for moment, amount in sorted(history):
        total += amount
        moments.append(moment)
        totals.append(total)
    points = []
    for at, moment in enumerate(moments):
        reach = min(3, at, len(totals) - 1 - at)
        near = totals[at - reach : at + reach + 1]
        points.append((moment, sum(near) / len(near)))
    step = max(1, len(points) // GRAPH_POINTS)
    return points[::step] + points[-1:] if step > 1 else points


def scale(low: float, high: float, most: int = 4) -> list:
    """Gives the round amounts of an axis from the bottom up: steps of 1, 2, 2.5 or 5 times a power of ten, at most `most` of them, starting at or under `low`, zero included, and ending at or over `high`."""
    import math

    low, high = min(0, low), max(0, high)
    if high == low:
        high = low + 1
    rough = (high - low) / most
    power = 10 ** math.floor(math.log10(rough))
    whole = float(high).is_integer() and float(low).is_integer()
    for times in (1, 2, 2.5, 5, 10):
        step = times * power
        if whole and not float(step).is_integer():
            continue
        bottom, top = math.floor(low / step), math.ceil(high / step)
        if top - bottom <= most:
            break
    step = int(step) if whole else step
    return [
        round(step * at, 9) if not whole else step * at for at in range(bottom, top + 1)
    ]


def dates(start: float, end: float) -> list:
    """Gives the four dates under a graph, evenly spaced: the day, or the month and year over half a year; one that repeats the date before it is left out."""
    import datetime

    span = max(end - start, 1)
    moments = [
        datetime.datetime.fromtimestamp(start + span * step / 3, datetime.timezone.utc)
        for step in range(4)
    ]
    if span > 180 * 86400:
        names = [f"{mark:%b} {mark.year}" for mark in moments]
    else:
        names = [f"{mark:%b} {mark.day}" for mark in moments]
    return [
        name if not at or name != names[at - 1] else None
        for at, name in enumerate(names)
    ]


def draw_graph(card: Card, x, y, w, h, history: list, currency: str, total, coin):
    """Draws the line of a member's running total over time inside a section: round amounts up the side with a firmer line at zero, dates along the bottom, the line over a fill that fades down, and a diamond where it ends."""
    from PIL import Image

    top = card.section(x, y, w, h, f"{currency} Earned", total)
    total = card.count(total, 15, w * 0.55)[0]
    card.icon(coin, x + w - 14 - card.width(total, 15) - 26, y + HEAD / 2 - 10, 20)
    points = smooth(history)
    if not points:
        return card.empty(x, top, w, h - HEAD, f"No {currency} earned yet")
    left, up, right, bottom = x + 74, top + 18, x + w - 22, y + h - 34
    start, end = points[0][0], points[-1][0]
    amounts = scale(min(v for _, v in points), max(v for _, v in points))
    low, high = amounts[0], amounts[-1]
    span, tall = max(end - start, 1), high - low
    for amount in amounts:
        level = bottom - (bottom - up) * (amount - low) / tall
        if amount or not low:
            card.rule(left, level, right - left)
        else:
            card.draw.line(px(left, level, right, level), fill=SOFT, width=SCALE)
        card.text(left - 10, level, short(amount), 14, SOFT, "rm")
    for step, date in enumerate(dates(start, end)):
        at = left + (right - left) * step / 3
        if date:
            card.text(at, bottom + 8, date, 14, SOFT, ("la", "ma", "ma", "ra")[step])
    line = [
        (
            left + (right - left) * (moment - start) / span,
            bottom - (bottom - up) * (value - low) / tall,
        )
        for moment, value in points
    ]
    zero = bottom + (bottom - up) * low / tall
    if len(line) == 1:
        line = [(left, zero), (right, line[0][1])]
    ink = readable(card.accent or card.tone, PAPER, 110)
    shade = Image.new("L", card.image.size, 0)
    from PIL import ImageDraw

    ImageDraw.Draw(shade).polygon(
        [
            tuple(px(*point))
            for point in [(line[0][0], zero), *line, (line[-1][0], zero)]
        ],
        fill=255,
    )
    fade = Image.linear_gradient("L").resize(
        (card.image.width, round((bottom - up) * SCALE))
    )
    fade = fade.point(lambda value: round(GRAPH_FILL * (1 - value / 255 * 0.8)))
    depth = Image.new("L", card.image.size, 0)
    depth.paste(fade, (0, round(up * SCALE)))
    shade = Image.composite(depth, Image.new("L", card.image.size, 0), shade)
    card.image.paste(ink, (0, 0), shade)
    card.shape(line, None, ink, 3)
    card.diamond(*line[-1], 7, CREAM, ink, 2)


def chest_stars(spot: int, kinds: int) -> int:
    """Gives the stars of a chest's tile: the last kind has five, the ones before it one fewer each, never under one."""
    return max(1, 5 - (kinds - 1 - spot))


def draw_stats(look: dict, data: dict) -> io.BytesIO:
    """Draws the Stats page: the earnings graph, six numbers, the chests opened by kind, and the chest streak as tiles beside them: the days now, the best, and the price of a day when it is broken."""
    chests, streak = data["chests"], data["streak"]
    across = min(5, max(1, len(chests)))
    chest_rows = max(1, -(-len(chests) // across))
    named = any(len(chest) > 2 and chest[2] for chest in chests)
    step = 78 + (18 if named else 0)
    low = max(HEAD + 14 + chest_rows * step + 4, HEAD + 14 + 96 + 4)
    numbers = data["numbers"]
    grid = HEAD + -(-len(numbers) // 2) * ROW + 6
    graph = 236 if data["history"] else HEAD + 84
    card = Card.page(
        16 + graph + GAP + grid + GAP + low + FOOT,
        look,
        data["name"],
        data["who"],
        data.get("tone"),
    )
    y, coin = BANNER + 18, streak.get("coin")
    draw_graph(
        card,
        EDGE,
        y,
        INNER,
        graph,
        data["history"],
        data["currency"],
        data["total"],
        coin,
    )

    y += graph + GAP
    top = card.section(EDGE, y, INNER, grid, "Records")
    half = INNER / 2
    for spot, (name, value, note, *paid) in enumerate(numbers):
        x, row = EDGE + (spot % 2) * half, top + 3 + (spot // 2) * ROW
        if spot // 2:
            card.rule(x + 12, row, half - 24)
        card.stat(
            x + 12,
            row,
            half - 24,
            name,
            value,
            note,
            coin if any(paid) else None,
            RECORD_SIGNS.get(name),
        )

    y += grid + GAP
    wide = 396
    top = card.section(EDGE, y, wide, low, "Chests Opened", number(data["chest_total"]))
    cell = (wide - 20) / across
    start = top + (low - HEAD - chest_rows * step) / 2 + 3
    for spot, (path, count, *name) in enumerate(chests):
        left = EDGE + 10 + (spot % across) * cell
        at = start + (spot // across) * step
        card.tile(
            left + (cell - 52) / 2,
            at,
            52,
            chest_stars(spot, len(chests)),
            path,
            number(count),
        )
        label = name[0] if name and name[0] else f"Chest {spot + 1}"
        if named:
            text = card.fit(plain(label), 13, cell - 6)
            card.text(left + cell / 2, at + 72, text, 13, SOFT, "ma")
    if not chests:
        card.empty(EDGE, top, wide, low - HEAD, "No chests here")

    x, w = EDGE + wide + GAP, INNER - wide - GAP
    broken = bool(streak.get("restorable"))
    lost = f"{number(streak['restorable'], True)} lost" if broken else None
    top = card.section(x, y, w, low, "Chest Streak", lost, LOST)
    start = top + (low - HEAD - max(96, step)) / 2 + 3 if chest_rows == 1 else start
    alive = streak["current"] > 0 and not broken
    tiles = [
        (streak.get("icon"), 5 if alive else 1, streak["current"], "Current"),
        (streak.get("best"), 4, streak["longest"], "Best"),
    ]
    if broken:
        tiles.append((coin, 2, streak["price"], "Per Day"))
    cell = (w - 12) / len(tiles)
    for spot, (picture, stars, count, name) in enumerate(tiles):
        left = x + 6 + spot * cell
        card.tile(left + (cell - 52) / 2, start, 52, stars, picture, number(count))
        text, size = card.shrink(name, 13, cell - 2, 9)
        card.text(left + cell / 2, start + 72, text, size, SOFT, "ma")
    return card.png("stats")


def amount_of(reward: str) -> str:
    """Gives the amount in a reward's name, such as +5% or +3; nothing when it has none."""
    for part in reward.split():
        if part[0] in "+-" and part[1:2].isdigit():
            return part
    return ""


def reward_look(reward: str) -> tuple:
    """Gives how a track reward's tile is drawn: its stars, the picture on it and the sign on it without one."""
    for words, stars, picture, sign in REWARDS:
        if words in reward:
            more = stars == 3 and amount_of(reward).strip("+-%") in BIG
            return stars + more, picture, sign
    return 3, None, ""


def draw_lane(card: Card, x, y, w, name: str, rewards: list, locked: bool, icons):
    """Draws one lane of the track: its name, then a tile and a name for the reward of each tier ahead."""
    card.text(x + 14, y + 46, name, 16, SOFT, "lm")
    if locked:
        card.lock(x + 30, y + 72, 18)
    cell = (w - 70) / max(len(rewards), 1)
    for spot, reward in enumerate(rewards):
        stars, picture, sign = reward_look(reward)
        left, amount = x + 70 + spot * cell, amount_of(reward)
        at = left + (cell - 60) / 2
        card.tile(at, y + 8, 60, stars, icons.get(picture), amount, locked, sign)
        if not amount:
            card.diamond(at + 30, y + 8 + 60 + 9, 3, SOFT if locked else GOLD)
        words = plain(reward.replace(amount, "")) if amount else plain(reward)
        for row, line in enumerate(card.wrap(words, 14, cell - 8, 2)):
            color = SOFT if locked else INK
            card.text(left + cell / 2, y + 92 + row * 17, line, 14, color, "ma")


def draw_track(look: dict, data: dict) -> io.BytesIO:
    """Draws the season track: the season, tier and XP, the rewards ahead in a free and an elite lane, and the perks earned so far."""
    rows, perks = data["rewards"], data["perks"]
    if not data.get("season"):
        card = Card.page(
            16 + HEAD + 84 + FOOT, look, data["name"], data["who"], data.get("tone")
        )
        top = card.section(EDGE, BANNER + 18, INNER, HEAD + 84, "Season")
        card.empty(EDGE, top, INNER, 84, "No season")
        return card.png("track")
    lanes = HEAD + 34 + 2 * 128 + 4
    grid = HEAD + -(-len(perks) // 4) * 62 + 4
    card = Card.page(
        16 + 148 + GAP + lanes + GAP + grid + FOOT,
        look,
        data["name"],
        data["who"],
        data.get("tone"),
    )
    y = BANNER + 18
    elite = data["elite"]
    top = card.section(
        EDGE,
        y,
        INNER,
        148,
        card.fit(card.named(data["season"]) or "Season", 17, INNER - 120),
    )
    card.tag(WIDTH - EDGE - 12, y + 5, "Elite" if elite else "Free", True, 13, elite)
    cells = (("Ends in", data["ends"]), ("XP", number(data["xp"])))
    part = INNER / len(cells)
    for spot, (name, value) in enumerate(cells):
        if spot:
            at = EDGE + spot * part
            card.draw.line(px(at, top + 8, at, top + 50), fill=RULE, width=SCALE)
        card.cell(EDGE + spot * part, top + 6, part, name, value)
    card.rule(EDGE + 12, top + 58, INNER - 24)
    middle = top + 84
    tier, following = compact(data["tier"]), compact(data["next_tier"])
    left = EDGE + 16 + card.width(tier, 19) + 14
    right = WIDTH - EDGE - 16 - card.width(following, 19) - 14
    card.text(EDGE + 16, middle, tier, 19, INK, "lm")
    card.text(WIDTH - EDGE - 16, middle, following, 19, SOFT, "rm")
    card.bar(left, middle - 7, right - left, data["part"], h=14)
    words = card.count(data["progress"], 15, right - left)[0]
    card.text((left + right) / 2, middle + 20, words, 15, SOFT, "mm")

    y += 148 + GAP
    top = card.section(EDGE, y, INNER, lanes, "Rewards")
    cell = (INNER - 70) / max(len(rows), 1)
    for spot, (tier, done, _, _) in enumerate(rows):
        middle = EDGE + 70 + spot * cell + cell / 2
        label = f"Tier {tier}"
        card.mark(middle - card.width(label, 15) / 2 - 22, top + 9, 16, done)
        card.text(middle + 10, top + 17, label, 15, INK if done else SOFT, "mm")
    card.rule(EDGE + 12, top + 34, INNER - 24)
    card.rule(EDGE + 12, top + 34 + 128, INNER - 24)
    icons = data.get("icons") or {}
    free, paid = [row[2] for row in rows], [row[3] for row in rows]
    draw_lane(card, EDGE, top + 34, INNER, "Free", free, False, icons)
    draw_lane(card, EDGE, top + 162, INNER, "Elite", paid, not elite, icons)
    if not rows:
        card.empty(EDGE, top, INNER, lanes - HEAD, "Nothing ahead")

    y += lanes + GAP
    top = card.section(EDGE, y, INNER, grid, "Perks")
    quarter, tone = INNER / 4, readable(card.tone, PAPER, 105)
    for spot, (name, value) in enumerate(perks):
        x, row = EDGE + (spot % 4) * quarter, top + 6 + (spot // 4) * 62
        if spot % 4:
            card.draw.line(px(x, row + 2, x, row + 50), fill=RULE, width=SCALE)
        elif spot:
            card.rule(EDGE + 12, row - 3, INNER - 24)
        locked = value == "Not unlocked"
        none = value.strip("+-%") == "0" or value == "Not set"
        shade = accent_of(value) if len(value) == 6 and not none else None
        card.cell(
            x + (9 if shade else 0),
            row,
            quarter,
            name,
            "" if locked else value,
            SOFT if none else tone,
        )
        if shade:
            at = x + quarter / 2 - card.width(value, 21) / 2 - 6
            card.diamond(at, row + 36, 8, shade, NAVY)
        if locked:
            card.lock(x + quarter / 2, row + 34, 22)
    return card.png("track")


def tally(have: int, goal: int) -> str:
    """Gives how far a quest is, both numbers written the same way: in full, or both short when either is large, an unfinished one rounded down so it never reads as done."""
    if max(have, goal) < 10_000:
        return f"{have:,} / {goal:,}"
    return f"{short(have, have < goal)} / {short(goal)}"


def quest_sign(kind: str) -> tuple:
    """Gives the sign and the stars of a quest's tile from its key; a star on blue for one it does not know."""
    return next((look for word, look in QUEST_SIGNS if word in kind), (None, 3))


def draw_quests(look: dict, data: dict) -> io.BytesIO:
    """Draws the quests of the day, week and month, each a section: a row per quest with a mark, a name, a bar, a count and the XP it pays on a plate, then the bonus for finishing them all, with a diamond per quest. The bars, counts and plates of the whole page each share a column."""
    cycles = data["cycles"]
    tall = sum(HEAD + (len(cycle["quests"]) + 1) * ROW + 6 + GAP for cycle in cycles)
    card = Card.page(
        16 + (tall - GAP if cycles else HEAD + 84) + FOOT,
        look,
        data["name"],
        data["who"],
        data.get("tone"),
    )
    y = BANNER + 18
    if not cycles:
        top = card.section(EDGE, y, INNER, HEAD + 84, "Season")
        card.empty(EDGE, top, INNER, 84, data["empty"], data.get("hint"))
    end = WIDTH - EDGE - 12
    pays = [
        f"+{number(cycle[kind])} XP" for cycle in cycles for kind in ("xp", "bonus")
    ]
    plate = max([88, *(card.width(pay, 13) + 20 for pay in pays)])
    count = end - plate - 14
    bar = count - COUNT - BAR
    for cycle in cycles:
        quests = cycle["quests"]
        top = card.section(
            EDGE,
            y,
            INNER,
            HEAD + (len(quests) + 1) * ROW + 6,
            cycle["name"],
            cycle["reset"],
            tone=CYCLES.get(cycle["name"]),
        )
        each = f"+{number(cycle['xp'])} XP"
        open_ = card.band(CYCLES.get(cycle["name"]))
        for row, (name, have, goal, done, *kind) in enumerate(quests):
            line = top + 3 + row * ROW
            if row:
                card.rule(EDGE + 12, line, INNER - 24)
            middle = line + ROW / 2
            if done:
                card.mark(EDGE + 12, middle - 11, 22, done)
            else:
                sign, stars = quest_sign(kind[0] if kind else "")
                card.tile(EDGE + 11, middle - 12, 24, stars, sign=sign, bare=True)
            card.tag(end, middle - 11.5, each, True, 13, GREEN if done else open_)
            text, size = card.count(tally(have, goal), 16, COUNT - 6)
            card.text(count, middle, text, size, GREEN if done else INK, "rm")
            part = have / goal if goal else 1
            card.bar(bar, middle - 5, BAR, part, GREEN if done else None)
            text, size = card.shrink(plain(name), 17, bar - 10 - (EDGE + 44), 13)
            card.text(EDGE + 44, middle, text, size, SOFT if done else INK, "lm")
        line = top + 3 + len(quests) * ROW
        middle = line + ROW / 2
        claimed = cycle["bonus_claimed"]
        finished = sum(bool(quest[3]) for quest in quests)
        card.draw.rectangle(
            [*px(EDGE + 1, line), *px(EDGE + INNER - 1, line + ROW + 2)],
            fill=blend(GREEN if claimed else GOLD, PAPER, 0.78),
        )
        card.rule(EDGE + 12, line, INNER - 24)
        card.star(EDGE + 23, middle, 8, GREEN if claimed else BROWN)
        card.text(EDGE + 44, middle, "Bonus", 17, SOFT if claimed else INK, "lm")
        step = min(26, BAR / max(len(quests), 1))
        for spot in range(len(quests)):
            at = bar + BAR / 2 + (spot - (len(quests) - 1) / 2) * step
            if spot < finished:
                card.diamond(at, middle, 7, GREEN)
            else:
                card.diamond(at, middle, 6, None, SOFT)
        card.text(
            count,
            middle,
            f"{finished} / {len(quests)}",
            16,
            GREEN if claimed else INK,
            "rm",
        )
        bonus = f"+{number(cycle['bonus'])} XP"
        card.tag(end, middle - 11.5, bonus, True, 13, GREEN if claimed else AMBER)
        y += HEAD + (len(quests) + 1) * ROW + 6 + GAP
    return card.png("quests")


def level_stars(level: int) -> int:
    """Gives the stars of a building's tile by its level."""
    return 1 + sum(level >= step for step in (1, 10, 25, 50))


def level_text(level: int) -> str:
    """Gives a level as it is written: in full with commas, short only from a hundred thousand, where a tile has no room left."""
    return f"{level:,}" if level < 100_000 else short(level)


def rank_stars(level: int) -> int:
    """Gives the stars that colour a kingdom's rank band by its total level: the lowest takes the page's own colour, gold from 150."""
    return 1 + sum(level >= step for step in RANK_STEPS)


def draw_kingdom(look: dict, data: dict) -> io.BytesIO:
    """Draws the kingdom: rank, total level and the way to the next rank, then each building with its level, perk, progress to the cap and next price."""
    buildings = data["buildings"]
    tall = 96
    card = Card.page(
        16 + HEAD + 46 + GAP + len(buildings) * (tall + GAP) - GAP + FOOT,
        look,
        data["name"],
        data["who"],
        data.get("tone"),
    )
    y, stars = BANNER + 18, rank_stars(data["level"])
    ramp = RARITY[stars][1] if stars > 1 else card.tone
    top = card.section(
        EDGE,
        y,
        INNER,
        HEAD + 46,
        data["rank"],
        f"Lv. {level_text(data['level'])}",
        tone=ramp,
    )
    following = data.get("next") or "Highest rank"
    following = card.fit(following, 15, 260)
    card.text(WIDTH - EDGE - 14, top + 23, following, 15, SOFT, "rm")
    room = INNER - 28 - card.width(following, 15) - 14
    card.bar(EDGE + 14, top + 17, room, data.get("part", 1), ramp, h=12)
    y += HEAD + 46 + GAP
    for building in buildings:
        level = building["level"]
        shade = RARITY[level_stars(level)][1] if level else card.tone
        card.draw.rectangle(
            box(EDGE, y, INNER, tall),
            fill=blend(shade, PAPER, TINT),
            outline=blend(shade, RULE, 0.55),
            width=SCALE,
        )
        card.draw.rectangle(box(EDGE, y, 5, tall), fill=shade)
        foot = f"Lv. {level_text(level)}"
        card.tile(EDGE + 14, y + 9, 60, level_stars(level), building["icon"], foot)
        x, end = EDGE + 90, WIDTH - EDGE - 14
        capped, cap = building.get("capped"), building.get("cap")
        down = 0 if cap else 11
        priced = card.price(
            end,
            y + 26 + down,
            data["coin"],
            building["cost"],
            building.get("full"),
            230,
        )
        if capped:
            card.lock(end - 9, y + 54 + down, 18)
            words = card.fit(capped, 14, 200)
            card.text(end - 24, y + 54 + down, words, 14, SOFT, "rm")
        name = card.fit(building["name"], 21, priced - 16 - x)
        card.text(x, y + 26 + down, name, 21, INK, "lm")
        perk = card.fit(building["does"], 15, 230)
        card.text(x, y + 54 + down, perk, 15, SOFT, "lm")
        if building["perk"]:
            at = x + card.width(perk, 15) + 10
            room = end - (240 if capped else 0) - at
            words = card.fit(building["perk"], 15, room)
            card.text(at, y + 54 + down, words, 15, BROWN, "lm")
        if cap:
            card.bar(x, y + 72, INNER - 90 - 14 - 76, min(level, cap) / cap, shade)
            card.text(end, y + 77, f"{min(level, cap)} / {cap}", 14, SOFT, "rm")
        y += tall + GAP
    return card.png("kingdom")


def switch(card: Card, x, middle, on: bool) -> None:
    """Draws whether something is on around a point: a green plate with a tick and On, or a pale plate edged in red with a cross and Off."""
    left = x - 30
    if on:
        card.plate(left, middle - 12, 60, 24, GREEN, 5)
        card.shape(
            [(left + 10, middle), (left + 15, middle + 5), (left + 23, middle - 5)],
            None,
            CREAM,
            2.5,
        )
        return card.text(left + 40, middle, "On", 15, CREAM, "mm")
    card.plate(left, middle - 12, 60, 24, blend(RED, PAPER, 0.82), 5, RED)
    for way in (1, -1):
        card.shape(
            [(left + 11, middle - 5 * way), (left + 21, middle + 5 * way)],
            None,
            RED,
            2.5,
        )
    card.text(left + 40, middle, "Off", 15, RED, "mm")


def draw_settings(look: dict, data: dict) -> io.BytesIO:
    """Draws the settings as a table: each switch for the member, for this channel, and whether it is active here."""
    rows = data["rows"]
    card = Card.page(
        16 + HEAD + len(rows) * ROW + 6 + FOOT,
        look,
        data["name"],
        data["who"],
        data.get("tone"),
    )
    y = BANNER + 18
    card.section(EDGE, y, INNER, HEAD + len(rows) * ROW + 6, "Setting")
    columns = [WIDTH - EDGE - 300, WIDTH - EDGE - 168, WIDTH - EDGE - 50]
    heads = (
        card.shrink(card.named(data["you"]) or "You", 15, 126, 12),
        card.shrink(data["channel"], 15, 126, 12),
        ("Active", 15),
    )
    for x, (name, size) in zip(columns, heads):
        card.text(x, y + HEAD / 2, name, size, CREAM, "mm")
    y += HEAD + 3
    for spot, (name, *_, mine, channel) in enumerate(rows):
        top = y + spot * ROW
        middle = top + ROW / 2
        if spot:
            card.rule(EDGE + 12, top, INNER - 24)
        sign, stars = next(
            (look for word, look in SETTING_SIGNS if word in name.lower()), (None, 3)
        )
        card.tile(EDGE + 12, middle - 12, 24, stars, sign=sign, bare=True)
        room = columns[0] - 70 - EDGE - 46
        card.text(EDGE + 46, middle, card.fit(name, 17, room), 17, INK, "lm")
        for x, on in zip(columns, (mine, channel, mine and channel)):
            switch(card, x, middle, on)
    return card.png("settings")


async def setup(bot):
    pass
