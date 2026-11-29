"""The drawn cards of /mora, and the base they are all built from."""

import asyncio
import io
import os
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from commands.Events import cardBase as base
from commands.Events import config
from commands.Events import moraCards as cards

ROOT = Path(__file__).parent.parent
FONT = str(ROOT / "web/static/world/ja-jp.ttf")
RED, BLUE = (200, 0, 0), (0, 0, 200)
LONG = "Prinzessin der Verurteilung Fischl von Luftschloss Narfidort " * 3
WHO = ("Fischl", "Server")


@pytest.fixture
def art(tmp_path, monkeypatch):
    """Stand-in assets: a red default background, a blue one of the member, a moving one, frames, an icon and a real font."""
    Image.new("RGB", (720, 256), RED).save(tmp_path / "default.png")
    Image.new("RGB", (300, 900), BLUE).save(tmp_path / "own.png")
    Image.new("RGB", (720, 256), (255, 255, 255)).save(tmp_path / "white.png")
    Image.new("RGBA", (64, 64), (0, 255, 0, 255)).save(tmp_path / "icon.png")
    Image.new("RGBA", (256, 256), (90, 90, 90, 255)).save(tmp_path / "DefaultIcon.png")
    frames = [Image.new("RGB", (720, 256), color) for color in (RED, BLUE, RED)]
    frames[0].save(
        tmp_path / "waves.gif", save_all=True, append_images=frames[1:], duration=80
    )
    Image.new("RGBA", (160, 160), (255, 215, 0, 120)).save(tmp_path / "ring.png")
    rings = [Image.new("RGBA", (160, 160), (v, 215, 0, 255)) for v in (0, 250)]
    rings[0].save(
        tmp_path / "spin.gif", save_all=True, append_images=rings[1:], duration=70
    )
    for module in (base, cards):
        monkeypatch.setattr(module, "DEFAULT_BG_PATH", str(tmp_path / "default.png"))
    monkeypatch.setattr(base, "FONT_PATH", FONT)
    for module in (base, cards):
        monkeypatch.setattr(module, "FRAMES_DIRECTORY", str(tmp_path))
    monkeypatch.setattr(base, "DEFAULT_AVATAR", str(tmp_path / "DefaultIcon.png"))
    kept = (base.font, base.icon, base.tile_face, base.glyphs, base.pieces, cards.moved)
    for cached in kept:
        cached.cache_clear()
    yield tmp_path
    for cached in kept:
        cached.cache_clear()


def look(art, **changed):
    """Gives how a member's cards look, with their own background."""
    return {
        "bg": str(art / "own.png"),
        "accent": None,
        "font": None,
        "frame": None,
        "avatar": None,
        "decoration": None,
        "moving": False,
        **changed,
    }


def opened(data, name=None):
    """Opens a drawn card and checks it is a PNG of the cards' width that Discord shows whole."""
    assert data.getvalue().startswith(b"\x89PNG") and data.name.endswith(".png")
    assert name is None or data.name == f"{name}.png"
    image = Image.open(data)
    assert image.width == base.WIDTH * base.SCALE and image.mode == "RGB"
    assert image.height <= 1100 * base.SCALE
    assert len(data.getvalue()) < 1_500_000
    return image


def pages(art, name=WHO, text="Sword", big=1):
    """Gives the data of every card for a member with something of everything."""
    icon = str(art / "icon.png")
    quest = (text, 2 * big, 5 * big, False)
    cycle = {"xp": 250, "reset": "5h 12m", "bonus": 500, "bonus_claimed": False}
    wallet = [(icon, f"{1_234 * big:,}", 3 * big), (None, f"{big:,}", "N/A")]
    return {
        "balance": {
            "name": "Balance",
            "who": name,
            "wears": text,
            "wallets": [("This Server", wallet), ("All Servers", wallet)],
        },
        "stats": {
            "name": "Statistics",
            "tone": base.HYDRO,
            "who": name,
            "currency": "Mora",
            "history": [(1_700_000_000 + n * 9_000, 500 * big) for n in range(900)],
            "total": f"{450_000 * big:,}",
            "numbers": [
                (f"Number {n}", f"{1_234 * big:,}", text, n > 3) for n in range(6)
            ],
            "chests": [(icon, 12 * big, text), (None, 3, "")] * 2,
            "chest_total": 30 * big,
            "streak": {
                "icon": icon,
                "best": None,
                "coin": icon,
                "current": 0,
                "longest": 41 * big,
                "restorable": 41 * big,
                "price": 10_000,
            },
        },
        "track": {
            "name": "Track",
            "who": name,
            "season": f"Season 4: {text}",
            "elite": True,
            "ends": "12d 4h",
            "xp": 18_250 * big,
            "prestige": 2,
            "tier": "Tier 14",
            "next_tier": "Tier 15",
            "part": 0.64,
            "progress": "640 / 1,000 XP",
            "icons": {"mora": icon, "chest": None, "prestige": icon},
            "rewards": [(14 + n, n == 0, text, "Prestige +1") for n in range(4)],
            "perks": [(f"Perk {n}", text) for n in range(7)]
            + [("Gift tax", "Not unlocked")],
        },
        "quests": {
            "name": "Quests",
            "who": name,
            "empty": "No active quests.",
            "cycles": [
                {**cycle, "name": name, "quests": [quest, (text, 5, 5, True), quest]}
                for name in ("Daily", "Weekly", "Monthly")
            ],
        },
        "kingdom": {
            "who": name,
            "name": "Immernachtreich Kingdom",
            "rank": "Marquess",
            "level": 87 * big,
            "part": 0.5,
            "next": text,
            "coin": icon,
            "buildings": [
                {
                    "icon": icon if n else None,
                    "name": text,
                    "level": 40 * big,
                    "does": text,
                    "perk": text,
                    "cost": 5_000 * big,
                    "full": 6_000 * big if n else None,
                    "cap": 50 if n else None,
                    "capped": text if n > 1 else None,
                }
                for n in range(4)
            ],
        },
        "settings": {
            "name": "Settings",
            "who": name,
            "you": name[0],
            "channel": f"#{text}",
            "rows": [(text, text, n > 0, n < 2) for n in range(3)],
        },
        "list": {
            "who": name,
            "title": "Items",
            "rows": [
                {"head": text, "note": "3 owned", "middle": "Elite"},
                {"name": text, "note": text, "aside": text, "pinned": True},
                {"name": text, "middle": text, "elite": False, "done": True},
                {"name": text, "note": "1,000", "done": False, "part": 0.4},
                {"name": text, "note": f"{big:,}", "strong": True},
                {"name": text, "locked": True},
                {"name": text, "quiet": True},
            ]
            * 2,
        },
    }


DRAWINGS = {
    "balance": cards.draw_balance,
    "stats": cards.draw_stats,
    "track": cards.draw_track,
    "quests": cards.draw_quests,
    "kingdom": cards.draw_kingdom,
    "settings": cards.draw_settings,
    "list": cards.draw_list,
}
EMPTY = {
    "balance": {"name": "Balance", "who": WHO, "wears": None, "wallets": []},
    "stats": {
        "name": "Statistics",
        "who": WHO,
        "currency": "Mora",
        "history": [],
        "total": "0",
        "numbers": [("First played", "Not yet", "")] * 6,
        "chests": [],
        "chest_total": 0,
        "streak": {"current": 0, "longest": 0, "restorable": 0, "price": 10_000},
    },
    "track": {
        "name": "Track",
        "who": WHO,
        "season": None,
        "rewards": [],
        "perks": [],
    },
    "quests": {
        "name": "Quests",
        "who": WHO,
        "empty": "No active quests. " * 9,
        "cycles": [],
    },
    "kingdom": {
        "who": WHO,
        "name": "Kingdom",
        "rank": "Subject",
        "level": 0,
        "part": 0,
        "next": "",
        "coin": None,
        "buildings": [],
    },
    "settings": {
        "name": "Settings",
        "who": WHO,
        "you": "Fischl",
        "channel": "This channel",
        "rows": [],
    },
    "list": {"who": WHO, "title": "Items", "rows": [], "empty": "None", "hint": LONG},
}


def paper(image, x, y):
    """Says whether a point of a card, in layout units, is parchment or the lighter paper of a section."""
    return image.getpixel((x * base.SCALE, y * base.SCALE)) in (
        base.PARCHMENT,
        base.PAPER,
    )


@pytest.mark.parametrize("name", DRAWINGS)
@pytest.mark.parametrize(
    "who, text, big",
    [(WHO, "Sword", 1), ((LONG, LONG), LONG, 1), (WHO, "Sword", 10**12)],
    ids=["usual", "long names", "huge numbers"],
)
def test_every_page_draws_with_usual_long_and_huge_data(art, name, who, text, big):
    data = pages(art, who, text, big)[name]
    image = opened(DRAWINGS[name](look(art), data), name)
    # The strip on top is the member's own background under a navy tint, and nothing is drawn into the page's margin.
    r, g, b = image.getpixel((700, 20))
    assert b > r and b > 40
    for y in range(base.BANNER + 16, image.height // base.SCALE - 16, 9):
        assert paper(image, 3, y) and paper(image, base.WIDTH - 4, y)


@pytest.mark.parametrize("name", DRAWINGS)
def test_every_page_draws_with_nothing_to_show(art, name):
    image = opened(DRAWINGS[name](look(art), EMPTY[name]), name)
    assert image.height < 300 * base.SCALE or name == "stats"


@pytest.mark.parametrize("accent", [(255, 255, 255), (0, 0, 0), (59, 66, 85), None])
def test_any_accent_colour_and_font_still_draws_bars_that_show(art, accent):
    card = base.Card(60, look(art, accent=accent, font=FONT))
    assert abs(base.light(card.fill) - base.light(base.NAVY)) >= 90
    card.bar(20, 20, 300, 0.5)
    filled = card.image.getpixel((100 * base.SCALE, 25 * base.SCALE))
    assert filled == tuple(card.fill)
    for name in DRAWINGS:
        opened(DRAWINGS[name](look(art, accent=accent), pages(art)[name]))


def test_a_background_that_cannot_be_read_falls_back_to_the_default(art):
    for missing in (None, str(art / "gone.png")):
        image = opened(cards.draw_stats(look(art, bg=missing), pages(art)["stats"]))
        r, g, b = image.getpixel((700, 20))
        assert r > b


def test_a_page_grows_with_what_it_shows(art):
    row = {"name": "Sword", "note": "x2"}
    short = opened(cards.draw_list(look(art), {**EMPTY["list"], "rows": [row] * 4}))
    full = opened(
        cards.draw_list(look(art), {**EMPTY["list"], "rows": [row] * cards.LIST_ROWS})
    )
    assert full.height == short.height + (cards.LIST_ROWS - 4) * base.ROW * base.SCALE
    few = pages(art)["stats"]
    many = {**few, "chests": few["chests"] * 5}
    assert (
        opened(cards.draw_stats(look(art), many)).height
        > opened(cards.draw_stats(look(art), few)).height
    )


def test_the_balance_card_is_the_title_over_the_two_wallets_and_nothing_else(art):
    data = pages(art)["balance"]
    titled = opened(cards.draw_balance(look(art), data), "balance")
    plain = opened(cards.draw_balance(look(art), {**data, "wears": None}))
    assert titled.height == plain.height + (cards.TITLE + 6) * base.SCALE
    # A title no font can draw is left out with its line.
    emoji = opened(cards.draw_balance(look(art), {**data, "wears": "🌙✨"}))
    assert emoji.height == plain.height
    assert plain.height == (base.BANNER + 190) * base.SCALE
    # The card on Customize adds one bar in the member's accent colour.
    sample = opened(cards.draw_balance(look(art), {**data, "sample": True}))
    assert sample.height > titled.height


def test_an_amount_on_the_balance_is_written_in_full_while_it_fits(art, monkeypatch):
    written = []
    text = base.Card.text

    def spy(card, x, y, words, *more, **how):
        written.append(words)
        return text(card, x, y, words, *more, **how)

    monkeypatch.setattr(base.Card, "text", spy)
    rows = [(None, "1,284,650", 3), (None, f"{987_654_321_012_345:,}", 104_233)]
    data = {"name": "Balance", "who": WHO, "wallets": [("This Server", rows)]}
    cards.draw_balance(look(art), data)
    assert "1,284,650" in written and "988T" in written
    assert not any("..." in words for words in written)


def colour(width, height, fill):
    """Gives a picture of one colour as PNG bytes."""
    data = io.BytesIO()
    Image.new("RGBA", (width, height), fill).save(data, "PNG")
    return data.getvalue()


def test_the_strip_shows_the_avatar_and_what_the_member_wears_around_it(art):
    data = pages(art)["stats"]
    green, pink = (0, 255, 0, 255), (255, 0, 255, 255)
    middle = (base.BANNER - 4) / 2
    centre = (int((base.EDGE + base.AVATAR / 2) * 2), int(middle * 2))
    rim = (int((base.EDGE + base.AVATAR / 2) * 2), int((middle - 35) * 2))
    bare = opened(cards.draw_stats(look(art), data))
    assert bare.getpixel(centre) == (90, 90, 90)  # the default icon
    faced = look(art, avatar=colour(64, 64, green))
    assert opened(cards.draw_stats(faced, data)).getpixel(centre) == green[:3]
    assert opened(cards.draw_stats(faced, data)).getpixel(rim) != pink[:3]
    worn = look(art, avatar=colour(64, 64, green), decoration=colour(96, 96, pink))
    image = opened(cards.draw_stats(worn, data))
    assert image.getpixel(rim) == pink[:3]  # drawn wider than the avatar, over it
    # A profile frame is worn in place of the avatar decoration.
    framed = opened(cards.draw_stats({**worn, "frame": "spin.gif"}, data))
    assert framed.getpixel(rim) == (0, 215, 0)
    # A decoration that cannot be read is left out.
    broken = opened(cards.draw_stats({**faced, "decoration": b"nope"}, data))
    assert broken.getpixel(centre) == green[:3]


@pytest.mark.parametrize(
    "changed, frames, lasts",
    [({"bg": "waves.gif"}, 3, 80), ({"frame": "spin.gif"}, 2, 70)],
    ids=["moving background", "moving frame"],
)
def test_a_moving_background_or_frame_gives_a_gif_strip_over_a_page_without_one(
    art, changed, frames, lasts
):
    changed = dict(changed)
    if "bg" in changed:
        changed["bg"] = str(art / changed["bg"])
    assert cards.moves(changed.get("bg"), changed.get("frame"))
    moving = look(art, **changed, moving=True)
    data = pages(art)["stats"]
    strip = cards.draw_strip(moving, {"title": "Statistics", "who": WHO})
    assert strip.name == "strip.gif"
    shown = Image.open(strip)
    assert shown.size == (base.WIDTH * 3 // 2, base.BANNER * 3 // 2)
    assert shown.n_frames == frames and shown.info["duration"] == lasts
    whole = opened(cards.draw_stats(look(art), data))
    page = opened(cards.draw_stats(moving, data))
    assert page.height == whole.height - base.BANNER * base.SCALE
    assert paper(page, 3, 30)  # it starts with parchment, not with a strip


def test_a_gif_whose_frames_are_all_the_same_does_not_move(art):
    same = [Image.new("RGB", (720, 256), BLUE)] * 3
    same[0].save(art / "still.gif", save_all=True, append_images=same[1:])
    assert not cards.moves(str(art / "still.gif"), "ring.png")
    assert not cards.moves(None, None) and not cards.moves("gone.gif", "gone.png")
    (art / "broken.gif").write_bytes(b"not a picture")
    assert not cards.moves(str(art / "broken.gif"), None)


def test_a_text_is_cut_shrunk_or_wrapped_to_its_room(art):
    card = base.Card(40, look(art))
    assert card.fit("Sword", 17, 500) == "Sword"
    cut = card.fit(LONG, 17, 200)
    assert cut.endswith("...") and card.width(cut, 17) <= 200
    text, size = card.shrink("Fischl von Luftschloss", 30, 200)
    assert 14 <= size < 30 and card.width(text, size) <= 200
    lines = card.wrap(LONG, 14, 150, 2)
    assert len(lines) == 2 and all(card.width(line, 14) <= 150 for line in lines)
    assert lines[1].endswith("...")


def test_every_reward_of_every_season_has_a_tile(art):
    names = {
        reward.split("|")[0].strip()
        for season in config.SEASONS
        for tier in season.track_data
        for reward in (tier["free"], tier["elite"])
    }
    known = [
        name for name in names if any(name.startswith(k) for k in config.REWARD_TYPES)
    ]
    assert len(known) > 20
    for name in known:
        stars, picture, sign = cards.reward_look(name)
        assert 3 <= stars <= 5 and (picture or sign or "Summon" in name), name
    assert cards.reward_look("Mora Gain Boost +5%") == (3, "mora", "")
    assert cards.reward_look("Mora Gain Boost +10%") == (4, "mora", "")
    assert cards.reward_look("Prestige +1") == (5, "prestige", "")
    assert cards.amount_of("Mora Gift Tax -5%") == "-5%"
    assert cards.amount_of("Drop Pack") == ""
    assert [cards.chest_stars(spot, 4) for spot in range(4)] == [2, 3, 4, 5]
    assert [cards.chest_stars(spot, 7) for spot in range(7)] == [1, 1, 1, 2, 3, 4, 5]
    assert [cards.level_stars(level) for level in (0, 1, 10, 25, 50)] == [1, 2, 3, 4, 5]


async def test_render_draws_in_a_thread_one_card_at_a_time(monkeypatch):
    from commands.Events import customize, mora

    assert mora.render is base.render and customize.DRAW_LOCK is base.DRAW_LOCK
    # a lock waited on belongs to this test's loop, so the shared one is not used
    monkeypatch.setattr(base, "DRAW_LOCK", asyncio.Lock())
    seen = []

    def draw(look, data):
        seen.append((threading.current_thread(), base.DRAW_LOCK.locked()))
        return io.BytesIO(b"png")

    cards_drawn = await asyncio.gather(
        base.render(draw, {}, {}), base.render(draw, {}, {})
    )
    assert [card.getvalue() for card in cards_drawn] == [b"png", b"png"]
    assert all(
        thread is not threading.main_thread() and locked for thread, locked in seen
    )
    assert not base.DRAW_LOCK.locked()


def test_text_is_made_drawable_and_numbers_short():
    assert base.plain("</gift:12> **Mora** to <@5> <a:x:1> 🏰 `now`") == (
        "/gift Mora to now"
    )
    assert [base.short(n) for n in (300, 20_000, 1_500_000)] == ["300", "20K", "1.5M"]
    assert [base.short(n) for n in (20_400_000_000, 3 * 10**12)] == ["20.4B", "3T"]
    assert [base.until(t, 0) for t in (59, 720, 18_720, 270_000, -5)] == [
        "0m",
        "12m",
        "5h 12m",
        "3d 3h",
        "0m",
    ]
    assert base.day(1_700_000_000) == "14 Nov 2023"
    assert base.accent_of("ff0000") == (255, 0, 0) and base.accent_of("#0f0") == (
        0,
        255,
        0,
    )
    assert base.accent_of(None) is None and base.accent_of("zzz") is None
    assert base.resolve_font_path("Nope") == base.FONT_PATH
    assert base.resolve_font_path(None) == base.FONT_PATH


async def test_an_emote_picture_is_kept_on_disk_and_a_missing_one_is_none(
    tmp_path, monkeypatch
):
    asked = []
    picture = io.BytesIO()
    Image.new("RGBA", (8, 8), (255, 0, 0, 255)).save(picture, "PNG")

    async def download(link):
        asked.append(link)
        if "1f3ad" in link:
            return None
        return b"broken" if "88" in link else picture.getvalue()

    monkeypatch.setattr(base, "download", download)
    monkeypatch.setattr(base, "ASSETS_DIRECTORY", str(tmp_path))
    (tmp_path / "emoji_1f3f0.png").write_bytes(b"png")
    paths = await base.icon_paths(["<a:coin:77>", "<:bad:88>", "🏰", "🎭", None, "🏰"])
    assert paths == {
        "<a:coin:77>": str(tmp_path / "emote_77.png"),
        "<:bad:88>": None,
        "🏰": str(tmp_path / "emoji_1f3f0.png"),
        "🎭": None,
        None: None,
    }
    assert Image.open(tmp_path / "emote_77.png").size == (8, 8)
    assert asked == [
        "https://cdn.discordapp.com/emojis/77.png?size=128",
        "https://cdn.discordapp.com/emojis/88.png?size=128",
        base.TWEMOJI.format("1f3ad"),
    ]
    # Asked again, the kept picture is used and nothing is downloaded.
    assert await base.icon_path("<a:coin:77>") == str(tmp_path / "emote_77.png")
    assert len(asked) == 3
    assert await base.ensure_emote_asset("no emote", "none") is None


async def test_a_download_that_fails_gives_none(monkeypatch):
    class Offline:
        def __init__(self, *args, **kwargs):
            raise OSError("offline")

    monkeypatch.setattr(base.aiohttp, "ClientSession", Offline)
    assert await base.download("https://example.invalid/x.png") is None


def test_the_cards_load_no_drawing_library_until_one_is_drawn():
    code = (
        "import sys; sys.path.insert(0, 'tests'); import conftest;"
        "import commands.Events.cardBase, commands.Events.moraCards, commands.Events.mora;"
        "heavy = {'PIL', 'pandas', 'matplotlib', 'numpy'} & set(sys.modules);"
        "assert not heavy, heavy"
    )
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True)
    assert done.returncode == 0, done.stderr.decode()


def test_no_card_or_control_joins_things_with_a_dot_or_uses_a_plain_circle():
    for name in ("mora", "moraCards", "cardBase"):
        source = (ROOT / "commands/Events" / f"{name}.py").read_text()
        for mark in "·•●🟢🔴":
            assert mark not in source, (name, mark)
        assert "matplotlib" not in source and "pandas" not in source
    drawing = (ROOT / "commands/Events/moraCards.py").read_text()
    assert "rounded_rectangle" not in drawing and "ellipse(" not in drawing
    # Only the avatar, the ring it sits in, the curved corner of a tile and the coin sign are round.
    assert (ROOT / "commands/Events/cardBase.py").read_text().count("ellipse(") == 4


@pytest.mark.parametrize(
    "amount, written",
    [
        (999, "999"),
        (1_000, "1K"),
        (1_050, "1.1K"),
        (1_500, "1.5K"),
        (2_500, "2.5K"),
        (99_949, "99.9K"),
        (99_950, "100K"),
        (999_500, "1M"),
        (999_950_000, "1B"),
        (12 * 10**9, "12B"),
        (10**15, "1Q"),
        (-1_500, "-1.5K"),
    ],
)
def test_a_short_number_rounds_to_one_decimal_and_never_ends_in_zero(amount, written):
    assert base.short(amount) == written


def test_a_number_is_written_one_way_and_never_cut(art):
    assert [base.number(n) for n in (1_934, 999_999, 1_300_000, 2 * 10**6)] == [
        "1,934",
        "999,999",
        "1.3M",
        "2M",
    ]
    assert base.compact("Tier 31 + 7,300,000,000 Bonus") == "Tier 31 + 7.3B Bonus"
    assert base.compact("+6,700,000,000%") == "+6.7B%"
    card = base.Card(60, look(art))
    for text in ("369,300,000,000,000", "18,450,000,000,000 / 20,000,000,000,000"):
        for room in (40, 90, 200):
            fitted, size = card.count(text, 21, room)
            assert "..." not in fitted and fitted == base.compact(text)
            assert card.width(fitted, size) <= room or size == 12
    words, size = card.count(LONG, 21, 90)
    assert words.endswith("...") and card.width(words, size) <= 90


def test_graph_dates_never_say_the_same_thing_twice():
    day = 86400
    assert cards.dates(1_700_000_000, 1_700_000_000 + 9 * day) == [
        "Nov 14",
        "Nov 17",
        "Nov 20",
        "Nov 23",
    ]
    assert cards.dates(1_700_000_000, 1_700_000_900) == ["Nov 14", None, None, None]
    assert cards.dates(1_700_000_000, 1_700_000_000 + 400 * day)[0] == "Nov 2023"


@pytest.mark.parametrize(
    "low, high, marks",
    [
        (0, 2_500, [0, 1_000, 2_000, 3_000]),
        (0, 525_000, [0, 200_000, 400_000, 600_000]),
        (0, 9, [0, 5, 10]),
        (0, 1, [0, 1]),
        (0, 3, [0, 1, 2, 3]),
        (0, 0, [0, 1]),
        (0, 1_284_650, [0, 500_000, 1_000_000, 1_500_000]),
        (-300, 900, [-500, 0, 500, 1_000]),
        (-5_000, -100, [-6_000, -4_000, -2_000, 0]),
        (0, 7 * 10**17, [0, 2 * 10**17, 4 * 10**17, 6 * 10**17, 8 * 10**17]),
    ],
)
def test_a_graph_axis_is_round_holds_zero_and_ends_over_the_most(low, high, marks):
    made = cards.scale(low, high)
    assert made == marks
    assert 0 in made and made[0] <= low and made[-1] >= high and len(made) <= 5
    written = [base.short(mark) for mark in made]
    assert len(set(written)) == len(written)


def test_a_history_that_went_under_zero_draws(art):
    history = [(1_700_000_000 + at * 86400, amount) for at, amount in enumerate((50, -300, -120, 900))]  # fmt: skip
    opened(cards.draw_stats(look(art), {**pages(art)["stats"], "history": history}))


def bar_pixels(part: float, w: int = 300) -> tuple:
    """Gives a drawn bar's row of pixels through its middle and the card it is on."""
    card = base.Card(60, {})
    card.bar(20, 20, w, part, h=10)
    y = 25 * base.SCALE
    return [
        card.image.getpixel((x * base.SCALE, y))[:3] for x in range(20, 20 + w)
    ], card


def test_an_empty_bar_is_an_open_slot_and_a_started_one_shows_its_fill():
    empty, card = bar_pixels(0)
    assert empty[5] == empty[150] == empty[290] == base.BAR_SLOT
    low, _ = bar_pixels(0.01)
    assert low[5] == card.fill and low[30] == base.BAR_SLOT
    full, _ = bar_pixels(1)
    assert full[5] == full[150] == full[294] == card.fill
    # the slot is nothing like the fill, so an empty bar never reads as a full one
    assert abs(base.light(base.BAR_SLOT) - base.light(base.NAVY)) > 120


@pytest.mark.parametrize("part", [0.02, 0.15, 0.5, 0.97, 0.999])
def test_a_bars_fill_and_diamond_stay_inside_it(part):
    from PIL import ImageChops

    card, blank = base.Card(60, {}), base.Card(60, {})
    card.bar(300, 20, 96, part, h=10)
    left, top, right, bottom = ImageChops.difference(
        card.image.convert("RGB"), blank.image.convert("RGB")
    ).getbbox()
    unit = base.SCALE
    assert left >= 300 * unit - 4 and right <= 396 * unit + 4
    assert top >= 20 * unit - 6 and bottom <= 30 * unit + 6


@pytest.mark.parametrize(
    "accent",
    [(0, 0, 0), (20, 20, 40), (59, 66, 85), (255, 255, 255), (236, 229, 216), (255, 0, 80)],
)  # fmt: skip
def test_an_extreme_accent_stays_readable_everywhere(art, accent):
    ink = base.readable(accent, base.NIGHT, 100)
    assert abs(base.light(ink) - base.light(base.NIGHT)) >= 100
    fill = base.bar_fill(accent)
    assert abs(base.light(fill) - base.light(base.NAVY)) >= 90
    assert abs(base.light(fill) - base.light(base.PAPER)) >= 25
    # the name on a strip is never the raw accent on the member's picture
    data = pages(art)["balance"]
    card = cards.draw_balance(look(art, accent=accent, bg=str(art / "white.png")), data)
    image = opened(card, "balance")
    strip = image.crop((1000, 20, 1400, 80)).convert("L")
    assert strip.getextrema()[1] - strip.getextrema()[0] > 110
    # the kingdom's rank band is coloured by its level, never by the accent
    kingdom = opened(
        cards.draw_kingdom(look(art, accent=accent), pages(art)["kingdom"])
    )
    at = ((base.EDGE + 60) * base.SCALE, (base.BANNER + 18 + 4) * base.SCALE)
    stars = cards.rank_stars(pages(art)["kingdom"]["level"])
    assert kingdom.getpixel(at)[:3] == base.blend(
        base.RARITY[stars][1], base.NIGHT, base.BAND
    )


def test_a_bright_picture_is_shaded_behind_the_name(art):
    data = pages(art)["balance"]
    card = cards.draw_balance(look(art, bg=str(art / "white.png")), data)
    r, g, b = opened(card, "balance").getpixel((700, 20))
    assert max(r, g, b) < 190


def test_a_font_without_a_character_borrows_it_from_the_cards_own(art):
    from fontTools import subset

    path = str(art / "few.ttf")
    options = subset.Options()
    font = subset.load_font(FONT, options)
    picker = subset.Subsetter(options)
    picker.populate(text="ab")
    picker.subset(font)
    subset.save_font(font, path, options)
    assert base.pieces(path, "abc d") == (
        (path, "ab"),
        (FONT, "c"),
        (path, " "),
        (FONT, "d"),
    )
    assert base.pieces(FONT, "abc") == ((FONT, "abc"),)
    assert base.pieces(path, "a\U0010ffff") == ((path, "a"),)  # nobody can draw it
    mine, own = base.Card(60, look(art, font=path)), base.Card(60, look(art))
    assert mine.width("cd", 20) == own.width("cd", 20) > 0
    mine.text(10, 30, "abcd", 20, base.INK, "lm")
    inked = mine.image.crop((0, 0, 400, 120)).convert("L").getextrema()
    assert inked[0] < 100


def test_every_list_is_sections_with_a_band_of_the_pages_tone(art):
    rows = [
        {"head": "Today", "note": "Resets in 5h"},
        {"name": "Earned", "note": "1 / 2", "part": 0.5},
        {"head": "Boosted Roles", "note": "Daily Cap"},
        {"name": "@Role", "note": "+40", "done": True},
    ]
    image = opened(cards.draw_list(look(art), {**EMPTY["list"], "rows": rows}))
    x, top = (base.EDGE + 200) * base.SCALE, base.BANNER + 18
    second = top + base.HEAD + base.ROW + 6 + base.GAP
    band = base.blend(base.GOLD, base.NIGHT, base.BAND)
    paper = base.blend(base.GOLD, base.PAPER, base.TINT)
    for y in (top, second):
        assert image.getpixel((x, (y + 3) * base.SCALE))[:3] == band
        assert image.getpixel((x, (y + base.HEAD + 6) * base.SCALE))[:3] == paper
    # cream reads on every tab's band
    for tone in cards.TONES.values():
        dark = base.blend(tone, base.NIGHT, base.BAND)
        assert base.light(base.CREAM) - base.light(dark) >= 100
    assert image.getpixel((x, (second - 5) * base.SCALE)) == base.PARCHMENT
    assert cards.grouped([{"name": "Sword"}], "Items")[0][0] == {"head": "Items"}


def test_quest_counts_are_written_one_way_and_bars_share_a_column():
    assert cards.tally(3, 5) == "3 / 5"
    assert cards.tally(9_999, 9_999) == "9,999 / 9,999"
    assert cards.tally(25_000, 25_000) == "25K / 25K"
    assert cards.tally(19_999, 20_000) == "19.9K / 20K"
    assert cards.tally(274_999, 275_000) == "274K / 275K"
    assert cards.tally(100_000, 250_000) == "100K / 250K"
    assert cards.tally(5, 12 * 10**9) == "5 / 12B"


def test_nothing_on_a_card_is_joined_with_a_dot_or_explained_in_a_sentence():
    import inspect

    for module in (base, cards):
        source = inspect.getsource(module)
        assert "\u00b7" not in source and "\u2022" not in source
        assert "Construct your eternal" not in source


def test_a_name_of_only_emoji_is_member_in_the_page_corner(art, monkeypatch):
    """A page names its member even when the display name has nothing the card can draw."""
    seen = []
    monkeypatch.setattr(
        base.Card,
        "text",
        lambda self, x, y, text, *a, **k: seen.append(text),
    )
    base.Card.page(40, {}, "Statistics", ("🔥🔥", "Mondstadt"))
    assert "Member" in seen


@pytest.mark.parametrize(
    "have, goal, written",
    [
        (99_999, 100_000, "99.9K / 100K"),
        (999_999, 1_000_000, "999K / 1M"),
        (149_960, 150_000, "149K / 150K"),
        (100_000, 100_000, "100K / 100K"),
        (3, 5, "3 / 5"),
    ],
)
def test_an_unfinished_tally_never_reads_as_finished(have, goal, written):
    assert cards.tally(have, goal) == written
    reached, _, wanted = written.partition(" / ")
    assert (reached == wanted) == (have >= goal)


def test_a_reached_amount_in_a_text_is_rounded_down():
    assert base.compact("999,999,999 / 1,000,000,000") == "999M / 1B"
    assert base.compact("1,999,999 of 2,000,000") == "1.9M of 2M"
    assert base.number(1_999_999, True) == "1.9M"
    assert base.short(999, True) == "999"


@pytest.mark.parametrize("name", ["fischl_von_luftschloss", "a_b", "x_X|pipe~name"])
def test_a_name_keeps_every_character_the_card_can_draw(name):
    assert base.named(name) == name


def test_a_name_loses_only_what_no_font_can_draw(art):
    assert base.named("x_X <:a:1> <@5> 🔥 夜") == "x_X 夜"


def test_a_name_with_an_underscore_is_drawn_whole(art, monkeypatch):
    seen = []
    monkeypatch.setattr(
        base.Card,
        "text",
        lambda self, x, y, text, *a, **k: seen.append(text),
    )
    base.Card.page(40, {}, "Statistics", ("a_b", "Mond_stadt"))
    assert "a_b" in seen and "Mond_stadt" in seen


@pytest.mark.parametrize(
    "history",
    [
        [(at, 1000) for at in range(1, 9)],
        [(1, 500), (2, -1000)],
        [(at, at * 37 - 900) for at in range(1, 400)],
        [(1, 7)],
    ],
)
def test_the_graph_ends_at_the_total_printed_over_it(history):
    assert cards.smooth(history)[-1] == (history[-1][0], sum(a for _, a in history))


def test_a_level_is_written_with_commas_not_mora_units():
    assert cards.level_text(12_300) == "12,300"
    assert cards.level_text(99_999) == "99,999"
    assert cards.level_text(1_234_567) == "1.2M"


@pytest.mark.parametrize(
    "name, stand_in",
    [("list", "Unnamed"), ("settings", "You")],
)
def test_a_label_no_font_can_draw_gets_a_stand_in(art, monkeypatch, name, stand_in):
    seen = []
    plain = base.Card.text
    monkeypatch.setattr(
        base.Card,
        "text",
        lambda self, x, y, text, *a, **k: (
            seen.append(text),
            plain(self, x, y, text, *a, **k),
        )[1],
    )
    DRAWINGS[name](look(art), pages(art, ("🔥", "🔥"), "🔥")[name])
    assert stand_in in seen


def uncached():
    """Forgets which spare font was found."""
    for cached in (base.spare_font, base.spare_glyphs, base.pieces):
        cached.cache_clear()


def test_an_accented_name_is_drawn_whole_with_the_spare_font(art, monkeypatch):
    import matplotlib

    spare = os.path.join(matplotlib.get_data_path(), "fonts/ttf/DejaVuSans.ttf")
    monkeypatch.setattr(base, "SPARE_FONTS", (spare,))
    uncached()
    try:
        name = "Łukasz Čapek İbrahim Yıldız"
        assert base.named(name) == name
        drawn = "".join(part for _, part in base.pieces(base.FONT_PATH, name))
        assert drawn == name
        assert base.named("שלום مرحبا") == ""
        assert base.named("Jose\u0301 Zoe\u0308") == "José Zoë"
        assert base.named("z\u0489\u0353a") == "za"
        assert base.named("Ｆｉｓｃｈｌ 𝐅𝐢𝐬𝐜𝐡𝐥") == "Fischl Fischl"
        data = pages(art, (name, name), name)["settings"]
        opened(DRAWINGS["settings"](look(art), data), "settings")
    finally:
        uncached()


def test_no_spare_font_leaves_names_as_the_cards_own_font_draws_them(art, monkeypatch):
    monkeypatch.setattr(base, "SPARE_FONTS", ())
    uncached()
    try:
        assert base.spare_font() is None
        assert base.named("a_b Łuk") == "a_b uk"
    finally:
        uncached()


def test_a_letter_keeps_its_place_when_its_accent_cannot_be_drawn(art):
    assert base.named("\u0141uk\u0301asz Fisch\u0308l").endswith("ukasz Fischl")


def test_names_on_a_strip_run_up_to_the_name_of_the_page(art, monkeypatch):
    """A long name is cut only where it would reach the page's name, and a short page name leaves it more room."""
    seen = []
    text = base.Card.text

    def spy(self, x, y, words, *rest, **more):
        seen.append(words)
        return text(self, x, y, words, *rest, **more)

    monkeypatch.setattr(base.Card, "text", spy)
    long = "Prinzessin der Verurteilung Fischl von Luftschloss Narfidort"
    base.Card.page(40, {}, "XP", (long, "Mondstadt"))
    short_page = next(one for one in seen if one.startswith("Prinzessin"))
    seen.clear()
    card = base.Card.page(40, {}, "Statistics", (long, "Mondstadt"))
    long_page = next(one for one in seen if one.startswith("Prinzessin"))
    assert len(short_page) > len(long_page) > len("Prinzessin der Verurteil...")
    assert long_page.endswith("...") and "Statistics" in seen
    left = base.EDGE + base.AVATAR + 18 + 32 + card.width("Statistics", 30)
    right = base.WIDTH - base.EDGE - card.width(long_page, 17)
    assert right - left >= base.STRIP_GAP - 1
    seen.clear()
    base.Card.page(40, {}, "Statistics", ("Amy", "Mondstadt"))
    assert "Amy" in seen and "Mondstadt" in seen


def test_a_name_in_any_accent_is_light_on_its_strip():
    import colorsys

    for accent in [(0, 0, 0), (20, 24, 60), (255, 0, 80), (255, 255, 255)]:
        ink = base.readable(accent, (0, 0, 0), base.NAME_LIGHT)
        assert base.light(ink) >= base.NAME_LIGHT
    pink = base.readable((255, 0, 80), (0, 0, 0), base.NAME_LIGHT)
    assert colorsys.rgb_to_hls(*(part / 255 for part in pink))[2] > 0.9


def test_every_quest_setting_and_rank_has_a_tile_of_its_own_colour():
    assert cards.quest_sign("gift_mora") == ("pack", 4)
    assert cards.quest_sign("open_chests") == ("chest", 2)
    assert cards.quest_sign("something_new") == (None, 3)
    assert [cards.rank_stars(level) for level in (0, 10, 50, 100, 150, 900)] == [1, 2, 3, 4, 5, 5]  # fmt: skip
    assert len({sign for _, sign in cards.SETTING_SIGNS}) == len(cards.SETTING_SIGNS)
    # the three cycles and the five tabs each have a colour no other has
    assert len(set(cards.CYCLES.values())) == 3 and len(set(cards.TONES.values())) == 5


def test_a_roles_colour_on_a_list_row_stays_readable(art):
    rows = [{"name": "@Pale", "color": (255, 255, 240), "sign": ("title", 4)}]
    image = opened(cards.draw_list(look(art), {**EMPTY["list"], "rows": rows}))
    paper = base.blend(base.GOLD, base.PAPER, base.TINT)
    darkest = min(image.crop((80, 190, 400, 260)).getdata(), key=base.light)
    assert base.light(paper) - base.light(darkest[:3]) >= 90


def written(monkeypatch, draw, look, data) -> list:
    """Gives every text a card writes, with the colour it is written in."""
    seen, text = [], base.Card.text

    def note(self, x, y, words, size=16, ink=None, *more, **named):
        seen.append((words, ink))
        return text(self, x, y, words, size, ink, *more, **named)

    monkeypatch.setattr(base.Card, "text", note)
    draw(look, data)
    return seen


def test_an_amount_past_quadrillions_has_a_unit_of_its_own():
    assert base.short(10**18) == "1Qi" and base.short(25 * 10**20) == "2.5Sx"
    assert base.short(999 * 10**15) == "999Q"


def test_a_bars_fill_grows_with_its_part():
    def filled(part):
        row, card = bar_pixels(part)
        return sum(pixel == card.fill for pixel in row)

    lengths = [filled(part) for part in (0.01, 0.1, 0.3, 0.6, 0.99)]
    assert lengths == sorted(set(lengths)) and lengths[0] >= 10
    assert lengths[-1] < filled(1)


def test_a_lost_streak_is_never_rounded_over_the_best_one(art, monkeypatch):
    data = pages(art)["stats"]
    data["streak"] = {**data["streak"], "longest": 99_999, "restorable": 99_999}
    seen = [
        words for words, _ in written(monkeypatch, cards.draw_stats, look(art), data)
    ]
    assert "99,999 lost" in seen and "100K lost" not in seen


def test_a_chest_kind_without_a_name_is_numbered(art, monkeypatch):
    data = pages(art)["stats"]
    seen = [
        words for words, _ in written(monkeypatch, cards.draw_stats, look(art), data)
    ]
    assert "Chest 2" in seen and "Chest 4" in seen and "Sword" in seen


def test_a_day_of_history_is_a_line_up_from_zero(art):
    one = {**pages(art)["stats"], "history": [(1_700_000_000, 500)], "total": "500"}
    two = {**one, "history": [(1_700_000_000, 500), (1_700_090_000, 0)]}
    drawn, flat = (opened(cards.draw_stats(look(art), each)) for each in (one, two))
    assert drawn.size == flat.size and drawn.tobytes() != flat.tobytes()


def test_perks_are_written_in_the_pages_tone_and_only_an_unset_one_in_grey(
    art, monkeypatch
):
    data = pages(art)["track"]
    data["perks"] = [("Mora boost", "+35%"), ("Gift tax", "15%"), ("Summons", "0")]
    seen = dict(written(monkeypatch, cards.draw_track, look(art), data))
    assert seen["+35%"] == seen["15%"] != base.SOFT == seen["0"]
    assert base.light(seen["+35%"]) < base.light(base.PAPER) - 100


def test_a_quests_reward_plate_takes_its_cycles_tone(art, monkeypatch):
    tones = []
    tag = base.Card.tag

    def note(self, x, y, text, right=False, size=14, fill=base.NAVY):
        tones.append((text, fill))
        return tag(self, x, y, text, right, size, fill)

    monkeypatch.setattr(base.Card, "tag", note)
    cards.draw_quests(look(art), pages(art)["quests"])
    open_ = {fill for text, fill in tones if text == "+250 XP" and fill != base.GREEN}
    assert len(open_) == 3 and True not in open_  # one for each of the three cycles


def test_a_new_kingdom_takes_the_pages_colour_not_grey(art):
    data = {**EMPTY["kingdom"], "tone": cards.TONES["domain"]}
    new = opened(cards.draw_kingdom(look(art), data))
    x, y = (base.EDGE + 200) * base.SCALE, (base.BANNER + 18 + 3) * base.SCALE
    band = new.getpixel((x, y))[:3]
    assert band == base.blend(cards.TONES["domain"], base.NIGHT, base.BAND)


def test_the_last_tiers_keep_their_names_whole(art, monkeypatch):
    long = "Kingdom Discount +10%"
    rows = [
        {"name": "Tier 31+", "middle": "Every 2,500 XP", "note": "2,500 XP"},
        {"name": long, "note": "Elite"},
    ]
    data = {**EMPTY["list"], "rows": [{"head": "Elite"}] + rows}
    seen = [
        words for words, _ in written(monkeypatch, cards.draw_list, look(art), data)
    ]
    assert long in seen


def test_a_name_without_a_server_sits_in_the_middle_of_the_strip(art, monkeypatch):
    spots = {}
    monkeypatch.setattr(
        base.Card,
        "text",
        lambda self, x, y, text, *a, **k: spots.setdefault(text, y),
    )
    base.Card.page(40, {}, "Statistics", ("Amy", ""))
    base.Card.page(40, {}, "Statistics", ("Bea", "Mondstadt"))
    assert spots["Amy"] - spots["Bea"] == 10
