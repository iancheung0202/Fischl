"""The drawn cards of the balance command and of /customize: the profile card and each page, all built from the base in cardBase."""

import io
import os

from commands.Events.cardBase import (
    BANNER,
    BROWN,
    CREAM,
    EDGE,
    GAP,
    GOLD,
    GREEN,
    HEAD,
    INK,
    NIGHT,
    PAPER,
    RED,
    ROW,
    RULE,
    SCALE,
    SOFT,
    WIDTH,
    Card,
    accent_of,
    blend,
    compact,
    ensure_emote_asset,
    light,
    number,
    plain,
    px,
    readable,
    render,
    resolve_font_path,
    short,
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
PROFILE_BANNER = 256  # the height a member's background is made for
DEFAULT_AVATAR = "assets/DefaultIcon.png"
AVATAR_AT = (40, 30)
AVATAR_SIZE = 128
LIST_ROWS = 12
GRAPH_POINTS = 400
FOOT = 22  # the room under the last section of a page
ITEMS = 128  # the row of tiles of the profile's inventory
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


def round_avatar(avatar: bytes | None):
    """Gives the member's avatar cut to a circle at the size it is drawn, or the default icon for a member without one."""
    from PIL import Image, ImageDraw

    size = AVATAR_SIZE * SCALE
    try:
        picture = Image.open(io.BytesIO(avatar)).convert("RGBA")
    except Exception:
        picture = Image.open(DEFAULT_AVATAR).convert("RGBA")
    picture = picture.resize((size, size), Image.LANCZOS)
    mask = Image.new("L", (size * 2, size * 2), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size * 2 - 1, size * 2 - 1), fill=255)
    picture.putalpha(mask.resize((size, size), Image.LANCZOS))
    return picture


def draw_banner(card: Card, data: dict, art, avatar, ring, closed=True) -> None:
    """Draws the top of the profile card on one frame of the member's background: avatar, frame, names and title."""
    from PIL import Image

    card.strip(art.convert("RGB"), PROFILE_BANNER)
    title = card.named(data.get("title") or "")
    x = AVATAR_AT[0] + AVATAR_SIZE + 32
    behind = card.image.crop(px(x, 30, WIDTH, 130)).resize((1, 1), Image.BOX)
    bright = light(behind.getpixel((0, 0)))
    card.shade(0, 0, WIDTH, PROFILE_BANNER, (*NIGHT, min(190, 50 + int(bright * 0.55))))
    card.fade(120, PROFILE_BANNER - 120, most=215 if title else 150)
    card.image.paste(avatar, tuple(px(*AVATAR_AT)), avatar)
    room = WIDTH - x - EDGE
    name, size = card.shrink(card.named(data["name"]) or "Member", 45, room, 26)
    color = readable(card.accent, NIGHT, 100) if card.accent else (255, 255, 255)
    card.text(x, 82, name, size, color, "ls", True, NIGHT)
    tint = blend(color, (232, 232, 232), 0.5)
    username = card.fit(card.named(data["username"]), 24, room)
    card.text(x, 118, username, 24, tint, "ls", True, NIGHT)
    if title:
        card.star(AVATAR_AT[0] + 10, 214, 9, GOLD)
        text, size = card.shrink(title, 23, WIDTH - AVATAR_AT[0] - 30 - EDGE, 16)
        card.text(
            AVATAR_AT[0] + 30, 214, text, size, (247, 232, 196), "lm", True, NIGHT
        )
    card.trim(PROFILE_BANNER, closed)
    if ring:
        ring = ring.resize((ring.width * SCALE, ring.height * SCALE), Image.LANCZOS)
        at = (
            AVATAR_AT[0] * SCALE + (avatar.width - ring.width) // 2,
            AVATAR_AT[1] * SCALE + (avatar.height - ring.height) // 2,
        )
        card.image.paste(ring, at, ring)


def amount(value) -> str:
    """Gives a count as every card writes it; a value that is not a plain count is written as it came."""
    if isinstance(value, (int, float)):
        return number(value)
    return number(int(value)) if str(value).isdigit() else str(value)


def wallet(card: Card, x, y, w, name: str, rows: list):
    """Draws one wallet: a heading over a row for each currency with its picture, amount and place."""
    top = card.section(x, y, w, HEAD + len(rows) * 44 + 4, name)
    for spot, (picture, have, place) in enumerate(rows):
        middle = top + 24 + spot * 44
        if spot:
            card.rule(x + 12, middle - 22, w - 24)
        card.icon(picture, x + 14, middle - 15, 30)
        place = f"#{amount(place)}" if place not in (None, "N/A", "") else ""
        ranked = card.tag(x + w - 12, middle - 12, place, right=True) if place else 0
        text, size = card.count(amount(have), 24, w - 70 - ranked, 17)
        card.text(x + 54, middle, text, size, INK, "lm")


def progress(card: Card, x, y, w, h, name, big, small, part, note):
    """Draws a small section with one number, what it counts, a bar and a note under it."""
    top = card.section(x, y, w, h, name)
    small, least = card.count(small, 14, w * 0.45)
    room = w - 24 - card.width(small, least) - 8
    text, size = card.count(big, 22, room, 14)
    text = card.fit(text, size, room)
    card.text(x + 12, top + 24, text, size, INK, "lm")
    card.text(x + w - 12, top + 26, small, least, SOFT, "rm")
    card.bar(x + 12, top + 46, w - 24, part or 0)
    card.text(x + 12, top + 74, card.fit(note, 14, w - 24), 14, SOFT, "lm")


def draw_items(card: Card, y, items: list, owned: int) -> None:
    """Draws what the member bought as a row of tiles: pinned ones in gold, how many under each, and how many more there are on the last."""
    note = f"{number(owned)} owned" if items else None
    tall = HEAD + (ITEMS if items else 84)
    top = card.section(EDGE, y, INNER, tall, "Inventory", note)
    if not items:
        return card.empty(EDGE, top, INNER, 84, "Nothing bought yet")
    cell = (INNER - 16) / 6
    for spot, (name, count, pinned) in enumerate(items[:6]):
        left = EDGE + 8 + spot * cell
        x, more = left + (cell - 56) / 2, len(items) - 5
        if spot == 5 and len(items) > 6:
            card.tile(x, top + 10, 56, 1, sign="blank")
            card.text(x + 28, top + 38, f"+{number(more)}", 19, CREAM, "mm")
            card.text(left + cell / 2, top + 88, "more", 13, SOFT, "ma")
            continue
        foot = f"x{number(count)}" if count > 1 else ""
        card.tile(x, top + 10, 56, 5 if pinned else 3, None, foot)
        if count <= 1:
            card.diamond(x + 28, top + 10 + 56 + 8.5, 3, GOLD)
        for row, line in enumerate(
            card.wrap(card.named(name) or "Item", 13, cell - 8, 2)
        ):
            card.text(left + cell / 2, top + 88 + row * 16, line, 13, INK, "ma")


def draw_more(card: Card, y, more: dict) -> None:
    """Draws the lower half of the profile page: kingdom, milestones and sigils side by side, then what the member bought."""
    wide = (INNER - GAP * 2) / 3
    kingdom, goals, sigils = more["kingdom"], more["milestones"], more["sigils"]
    progress(
        card,
        EDGE,
        y,
        wide,
        122,
        more["kingdom_name"],
        kingdom["rank"],
        f"Lv. {level_text(kingdom['level'])}",
        kingdom.get("part", 1),
        kingdom.get("next") or "Highest rank",
    )
    x = EDGE + wide + GAP
    following = goals.get("next")
    if following:
        name, have, need = following
        count = f"{number(have, have < need)} / {number(need)}"
        note, part = card.named(name) or "Reward", have / need if need else 1
    elif goals["total"]:
        count, note, part = "", "Every one earned", 1
    else:
        count, note, part = "", "None in this server", 0
    progress(
        card,
        x,
        y,
        wide,
        122,
        "Milestones",
        f"{goals['earned']:,} / {goals['total']:,}",
        count,
        part,
        note,
    )
    x += wide + GAP
    progress(
        card,
        x,
        y,
        wide,
        122,
        f"{more['sigil_name']} Today",
        number(sigils["today"], sigils["today"] < sigils["cap"]),
        f"of {number(sigils['cap'])}",
        sigils["today"] / sigils["cap"] if sigils["cap"] else 0,
        f"Resets in {sigils['reset']}",
    )
    draw_items(card, y + 122 + GAP, more["items"], more["owned"])


def profile_height(data: dict) -> int:
    """Gives how tall the page under the profile's banner is."""
    more = data.get("more")
    tall = 16 + HEAD + 92 + FOOT
    if more:
        tall += GAP * 2 + 122 + HEAD + (ITEMS if more["items"] else 84)
    return tall


def draw_page(card: Card, y, data: dict) -> None:
    """Draws the page under the profile's banner: the two wallets, and the rest of the profile when it is given."""
    half = (INNER - GAP) / 2
    for spot, (name, rows) in enumerate(data["wallets"]):
        wallet(card, EDGE + spot * (half + GAP), y + 18, half, name, rows)
    if data.get("more"):
        draw_more(card, y + 18 + HEAD + 92 + GAP, data["more"])


def draw_profile(look: dict, data: dict) -> list:
    """Draws the profile card and gives its pictures: one PNG, or a moving banner as a GIF over the page as a PNG when the background or the frame moves."""
    from PIL import Image

    avatar = round_avatar(data.get("avatar"))
    backgrounds, durations, disposals = background_frames(look.get("bg"))
    ring_path = f"{FRAMES_DIRECTORY}/{look['frame']}" if look.get("frame") else None
    rings, ring_durations, ring_disposals = [None], [100], [2]
    if ring_path and os.path.exists(ring_path):
        rings, ring_durations, ring_disposals = frames_of(ring_path)
    if len(backgrounds) == 1:
        durations, disposals = ring_durations, ring_disposals
    total = len(backgrounds) if len(backgrounds) > 1 else len(rings)
    moving = total > 1 and any(
        frame.tobytes() != frames[0].tobytes()
        for frames in (backgrounds, rings)
        for frame in frames[1:]
    )
    tall = profile_height(data)
    if not moving:
        card = Card(PROFILE_BANNER + tall, look, PROFILE_BANNER)
        draw_banner(card, data, backgrounds[0], avatar, rings[0])
        draw_page(card, PROFILE_BANNER, data)
        return [card.png("profile")]

    def banners():
        """Gives the banner of each frame at the size the background is stored in."""
        for spot in range(total):
            card = Card(PROFILE_BANNER, look, PROFILE_BANNER)
            art, ring = backgrounds[spot % len(backgrounds)], rings[spot % len(rings)]
            draw_banner(card, data, art, avatar, ring, closed=False)
            yield card.image.resize((WIDTH, PROFILE_BANNER), Image.LANCZOS)

    banner, frames = io.BytesIO(), banners()
    banner.name = "profile.gif"
    next(frames).save(
        banner,
        format="GIF",
        save_all=True,
        append_images=frames,
        duration=durations,
        loop=0,
        disposal=disposals,
        optimize=False,
    )
    banner.seek(0)
    page = Card(tall, look)
    draw_page(page, 0, data)
    return [banner, page.png("page")]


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
    """Draws one row of a list: a mark, a tier, a name, a middle column, then a date or a bar before the number on the right, which every row of its group keeps in one column."""
    middle, x = y + ROW / 2, EDGE + 14
    color = SOFT if row.get("quiet") else INK
    if row.get("locked"):
        card.lock(x + 9, middle, 20)
        x, color = x + 30, SOFT
    elif row.get("done") is not None:
        card.mark(x, middle - 9, 18, row["done"])
        x += 30
    elif marked:
        if row.get("pinned"):
            card.star(x + 9, middle, 8, BROWN)
        x += 30
    if row.get("lead"):
        card.text(x + 34, middle, row["lead"], 16, SOFT, "rm")
        x += 46
    end = WIDTH - EDGE - 14
    if row.get("tag"):
        end -= card.tag(end, middle - 12, row["tag"], right=True) + 8
    note, size = card.count(plain(row.get("note", "")), 16, 230)
    card.text(end, middle, note, size, INK if row.get("strong") else SOFT, "rm")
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
        text = card.fit(plain(row["middle"]), 16, end - at)
        card.text(at, middle, text, 16, BROWN if row.get("elite", True) else SOFT, "lm")
        end = at - 12
    card.text(
        x,
        middle,
        card.fit(card.named(row["name"]) or "Unnamed", 17, end - x),
        17,
        color,
        "lm",
    )


def draw_list(look: dict, data: dict) -> io.BytesIO:
    """Draws one page of a long list: each group of rows is a section under its heading."""
    groups = grouped(data["rows"], data["title"])
    tall = sum(HEAD + len(rows) * ROW + 6 + GAP for _, rows in groups) - GAP
    card = Card.page(
        16 + (tall if groups else HEAD + 84) + FOOT, look, data["title"], data["who"]
    )
    y = BANNER + 18
    if not groups:
        top = card.section(EDGE, y, INNER, HEAD + 84, data.get("head", data["title"]))
        card.empty(EDGE, top, INNER, 84, data.get("empty", "Nothing here yet"))
    marked = any(
        row.get("locked") or row.get("pinned") or row.get("done") is not None
        for row in data["rows"]
    )
    for head, rows in groups:
        top = card.section(
            EDGE, y, INNER, HEAD + len(rows) * ROW + 6, "", head.get("note")
        )
        leads = any(row.get("lead") for row in rows)
        x = EDGE + (90 if leads else 44 if marked else 32)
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


def ticks(labels: list) -> list:
    """Gives the labels of an axis with the ones that would say the same thing twice left out: all of them, or only the first and the last, or only the first."""
    if len(set(labels)) == len(labels):
        return labels
    if labels[0] != labels[-1]:
        return [labels[0], *[None] * (len(labels) - 2), labels[-1]]
    return [labels[0], *[None] * (len(labels) - 1)]


def draw_graph(card: Card, x, y, w, h, history: list, currency: str, total, coin):
    """Draws the line of a member's running total over time inside a section."""
    import datetime

    top = card.section(x, y, w, h, f"{currency} Earned", total)
    total = card.count(total, 15, w * 0.55)[0]
    card.icon(coin, x + w - 14 - card.width(total, 15) - 26, y + HEAD / 2 - 10, 20)
    points = smooth(history)
    if not points:
        return card.empty(x, top, w, h - HEAD, f"No {currency} earned yet")
    left, up, right, bottom = x + 74, top + 18, x + w - 22, y + h - 34
    start, end = points[0][0], points[-1][0]
    low, high = min(0, min(v for _, v in points)), max(v for _, v in points)
    span, tall = max(end - start, 1), max(high - low, 1)
    moments = [
        datetime.datetime.fromtimestamp(start + span * step / 3, datetime.timezone.utc)
        for step in range(4)
    ]
    if span > 180 * 86400:
        days = [f"{mark:%b} {mark.year}" for mark in moments]
    else:
        days = [f"{mark:%b} {mark.day}" for mark in moments]
    amounts = ticks([short(low + tall * step / 3) for step in range(4)])
    if end - start < 86400:
        amounts = [amounts[0], None, None, amounts[-1]]
    for step, (count, date) in enumerate(zip(amounts, ticks(days))):
        level = bottom - (bottom - up) * step / 3
        card.rule(left, level, right - left)
        if count:
            card.text(left - 10, level, count, 14, SOFT, "rm")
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
    if len(line) == 1:
        line = [(left, line[0][1]), (right, line[0][1])]
    ink = readable(card.accent, PAPER, 110) if card.accent else BROWN
    card.shape([(line[0][0], bottom), *line, (line[-1][0], bottom)], (*ink, 46))
    card.shape(line, None, ink, 3)
    card.diamond(*line[-1], 7, CREAM, ink, 2)


def chest_stars(spot: int, kinds: int) -> int:
    """Gives the stars of a chest's tile: the last kind has five, the ones before it one fewer each, never under one."""
    return max(1, 5 - (kinds - 1 - spot))


def draw_stats(look: dict, data: dict) -> io.BytesIO:
    """Draws the Stats page: the earnings graph, six numbers, the chests opened by kind and the chest streak."""
    chests, streak = data["chests"], data["streak"]
    across = min(5, max(1, len(chests)))
    chest_rows = max(1, -(-len(chests) // across))
    named = any(len(chest) > 2 and chest[2] for chest in chests)
    step = 78 + (18 if named else 0)
    low = HEAD + 14 + chest_rows * step + 4
    low = max(low, HEAD + (148 if streak.get("restorable") else 104))
    numbers = data["numbers"]
    grid = HEAD + -(-len(numbers) // 2) * ROW + 6
    graph = 236 if data["history"] else HEAD + 84
    card = Card.page(
        16 + graph + GAP + grid + GAP + low + FOOT, look, "Statistics", data["who"]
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
            x + 12, row, half - 24, name, value, note, coin if any(paid) else None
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
        if name and name[0]:
            text = card.fit(plain(name[0]), 13, cell - 6)
            card.text(left + cell / 2, at + 72, text, 13, SOFT, "ma")
    if not chests:
        card.empty(EDGE, top, wide, low - HEAD, "No chests here")

    x, w = EDGE + wide + GAP, INNER - wide - GAP
    broken = bool(streak.get("restorable"))
    top = card.section(
        x, y, w, low, "Chest Streak", "Broken" if broken else None, (240, 150, 130)
    )
    top += 0 if broken else (low - HEAD - 104) / 2
    card.icon(streak.get("icon"), x + 14, top + 12, 36)
    count, size = card.count(number(streak["current"]), 34, 110, 20)
    card.text(x + 58, top + 31, count, size, RED if broken else INK, "lm")
    unit = "day" if streak["current"] == 1 else "days"
    card.text(x + 64 + card.width(count, size), top + 37, unit, 15, SOFT, "lm")
    card.rule(x + 12, top + 58, w - 24)
    card.icon(streak.get("best"), x + 14, top + 64, 30)
    card.text(x + 54, top + 79, "Best", 15, SOFT, "lm")
    best, size = card.count(number(streak["longest"]), 19, w - 110)
    card.text(x + w - 14, top + 79, best, size, INK, "rm")
    if broken:
        card.rule(x + 12, top + 100, w - 24)
        card.text(x + 14, top + 122, "Restore", 15, SOFT, "lm")
        days = f"x {number(streak['restorable'])}"
        card.text(x + w - 14, top + 123, days, 15, SOFT, "rm")
        card.price(
            x + w - 22 - card.width(days, 15),
            top + 122,
            coin,
            streak["price"],
            room=w - 100 - card.width(days, 15),
        )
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
        card = Card.page(16 + HEAD + 84 + FOOT, look, "Season Track", data["who"])
        top = card.section(EDGE, BANNER + 18, INNER, HEAD + 84, "Season")
        card.empty(EDGE, top, INNER, 84, "No season")
        return card.png("track")
    lanes = HEAD + 34 + 2 * 128 + 4
    grid = HEAD + -(-len(perks) // 4) * 62 + 4
    card = Card.page(
        16 + 148 + GAP + lanes + GAP + grid + FOOT, look, "Season Track", data["who"]
    )
    y = BANNER + 18
    elite = data["elite"]
    top = card.section(
        EDGE,
        y,
        INNER,
        148,
        card.named(data["season"]) or "Season",
        "Elite" if elite else "Free",
    )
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
    top = card.section(EDGE, y, INNER, lanes, "Rewards Ahead")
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
    quarter = INNER / 4
    for spot, (name, value) in enumerate(perks):
        x, row = EDGE + (spot % 4) * quarter, top + 6 + (spot // 4) * 62
        if spot % 4:
            card.draw.line(px(x, row + 2, x, row + 50), fill=RULE, width=SCALE)
        elif spot:
            card.rule(EDGE + 12, row - 3, INNER - 24)
        locked = value == "Not unlocked"
        none = value.strip("+-%") == "0" or value == "Not set"
        card.cell(x, row, quarter, name, "" if locked else value, SOFT if none else INK)
        if locked:
            card.lock(x + quarter / 2, row + 34, 22)
    return card.png("track")


def tally(have: int, goal: int) -> str:
    """Gives how far a quest is, both numbers written the same way: in full, or both short when either is large, an unfinished one rounded down so it never reads as done."""
    if max(have, goal) < 100_000:
        return f"{have:,} / {goal:,}"
    return f"{short(have, have < goal)} / {short(goal)}"


def draw_quests(look: dict, data: dict) -> io.BytesIO:
    """Draws the quests of the day, week and month, each a section of rows with a mark, a name, a bar and a count, the bars of the whole page in one column."""
    cycles = data["cycles"]
    tall = sum(HEAD + (len(cycle["quests"]) + 1) * ROW + 6 + GAP for cycle in cycles)
    card = Card.page(
        16 + (tall - GAP if cycles else HEAD + 84) + FOOT, look, "Quests", data["who"]
    )
    y = BANNER + 18
    if not cycles:
        top = card.section(EDGE, y, INNER, HEAD + 84, "Quests")
        card.empty(EDGE, top, INNER, 84, data["empty"], data.get("hint"))
    end = WIDTH - EDGE - 14
    counts = [
        tally(have, goal) for cycle in cycles for _, have, goal, _ in cycle["quests"]
    ]
    bar = end - max([96, *(card.width(count, 16) + 16 for count in counts)]) - 150
    for cycle in cycles:
        quests = cycle["quests"]
        note = f"+{number(cycle['xp'])} XP, {cycle['reset']}"
        top = card.section(
            EDGE, y, INNER, HEAD + (len(quests) + 1) * ROW + 6, cycle["name"], note
        )
        for row, (name, have, goal, done) in enumerate(quests):
            line = top + 3 + row * ROW
            if row:
                card.rule(EDGE + 12, line, INNER - 24)
            middle = line + ROW / 2
            card.mark(EDGE + 14, middle - 9, 18, done)
            card.text(end, middle, tally(have, goal), 16, GREEN if done else INK, "rm")
            card.bar(
                bar,
                middle - 5,
                150,
                have / goal if goal else 1,
                GREEN if done else None,
            )
            text = card.fit(plain(name), 17, bar - 14 - (EDGE + 44))
            card.text(EDGE + 44, middle, text, 17, SOFT if done else INK, "lm")
        line = top + 3 + len(quests) * ROW
        card.rule(EDGE + 12, line, INNER - 24)
        claimed = cycle["bonus_claimed"]
        card.star(EDGE + 23, line + ROW / 2, 8, GREEN if claimed else GOLD)
        card.text(EDGE + 44, line + ROW / 2, "All done", 16, SOFT, "lm")
        bonus = f"+{number(cycle['bonus'])} XP"
        card.text(end, line + ROW / 2, bonus, 17, GREEN if claimed else BROWN, "rm")
        y += HEAD + (len(quests) + 1) * ROW + 6 + GAP
    return card.png("quests")


def level_stars(level: int) -> int:
    """Gives the stars of a building's tile by its level."""
    return 1 + sum(level >= step for step in (1, 10, 25, 50))


def level_text(level: int) -> str:
    """Gives a level as it is written: in full with commas, short only from a hundred thousand, where a tile has no room left."""
    return f"{level:,}" if level < 100_000 else short(level)


def draw_kingdom(look: dict, data: dict) -> io.BytesIO:
    """Draws the kingdom: rank, total level and the way to the next rank, then each building with its level, perk, progress to the cap and next price."""
    buildings = data["buildings"]
    tall = 96
    card = Card.page(
        16 + HEAD + 46 + GAP + len(buildings) * (tall + GAP) - GAP + FOOT,
        look,
        data["name"],
        data["who"],
    )
    y = BANNER + 18
    top = card.section(
        EDGE, y, INNER, HEAD + 46, data["rank"], f"Lv. {level_text(data['level'])}"
    )
    following = data.get("next") or "Highest rank"
    following = card.fit(following, 15, 260)
    card.text(WIDTH - EDGE - 14, top + 23, following, 15, SOFT, "rm")
    room = INNER - 28 - card.width(following, 15) - 14
    card.bar(EDGE + 14, top + 17, room, data.get("part", 1), h=12)
    y += HEAD + 46 + GAP
    for building in buildings:
        card.draw.rectangle(
            [*px(EDGE, y), *px(EDGE + INNER, y + tall)],
            fill=PAPER,
            outline=RULE,
            width=SCALE,
        )
        level = building["level"]
        foot = f"Lv. {level_text(level)}"
        card.tile(EDGE + 10, y + 9, 60, level_stars(level), building["icon"], foot)
        x, end = EDGE + 86, WIDTH - EDGE - 14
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
            card.bar(x, y + 72, INNER - 86 - 14 - 76, min(level, cap) / cap)
            card.text(end, y + 77, f"{min(level, cap)} / {cap}", 14, SOFT, "rm")
        y += tall + GAP
    return card.png("kingdom")


def draw_settings(look: dict, data: dict) -> io.BytesIO:
    """Draws the settings as a table: each switch for the member, for this channel, and whether it is active here."""
    rows = data["rows"]
    card = Card.page(
        16 + HEAD + len(rows) * ROW + 6 + FOOT, look, "Settings", data["who"]
    )
    y = BANNER + 18
    card.section(EDGE, y, INNER, HEAD + len(rows) * ROW + 6, "Setting")
    columns = [WIDTH - EDGE - 280, WIDTH - EDGE - 165, WIDTH - EDGE - 55]
    heads = (
        card.fit(card.named(data["you"]) or "You", 15, 104),
        card.fit(data["channel"], 15, 104),
        "Active",
    )
    for x, name in zip(columns, heads):
        card.text(x, y + HEAD / 2, name, 15, CREAM, "mm")
    y += HEAD + 3
    for spot, (name, *_, mine, channel) in enumerate(rows):
        top = y + spot * ROW
        if spot:
            card.rule(EDGE + 12, top, INNER - 24)
        room = columns[0] - 62 - EDGE - 14
        card.text(EDGE + 14, top + ROW / 2, card.fit(name, 17, room), 17, INK, "lm")
        for x, on in zip(columns, (mine, channel, mine and channel)):
            card.mark(x - 30, top + ROW / 2 - 10, 20, on)
            card.text(
                x + 2,
                top + ROW / 2,
                "On" if on else "Off",
                16,
                INK if on else SOFT,
                "lm",
            )
    return card.png("settings")


async def profile_card(
    user,
    numbers,
    bg=None,
    profile_frame=None,
    accent_color_hex=None,
    font_name=None,
    title=None,
    more=None,
) -> list:
    """Gives a member's profile card as named in-memory pictures, drawn off the event loop; `numbers` are the amount and place in the server's Mora and Sigils, then in the global ones."""
    avatar = None
    if user.avatar is not None:
        avatar = await user.avatar.with_static_format("png").with_size(256).read()
    paths = [
        await ensure_emote_asset(emote, name)
        for name, emote in CURRENCY_EMOTE_ASSETS.items()
    ]
    rows = list(zip(paths, numbers[::2], numbers[1::2]))
    look = {
        "bg": bg,
        "frame": profile_frame,
        "accent": accent_of(accent_color_hex),
        "font": resolve_font_path(font_name),
    }
    data = {
        "name": user.display_name,
        "username": user.name,
        "avatar": avatar,
        "title": title,
        "wallets": [("This Server", rows[:2]), ("All Servers", rows[2:])],
        "more": more,
    }
    return await render(draw_profile, look, data)


async def setup(bot):
    pass
