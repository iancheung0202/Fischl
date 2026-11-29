import asyncio
import datetime
import io
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord.ext import commands
from discord.ui import Button, MediaGallery, Select, TextDisplay

from commands.Events import config, domain, helperFunctions, mora, quests
from shared.Utility import panels
from utils import replies

GUILD, USER, OTHER, CHANNEL = 10, 20, 21, 30
NO, YES = config.NO_EMOTE, config.YES_EMOTE
NOT_YOURS = replies.NOT_YOURS
MORA = config.MORA_EMOTE
BLANK = config.EMOTE_BLANK
TODAY = datetime.datetime.now(datetime.timezone.utc).date()
LONG_AGO = (TODAY - datetime.timedelta(days=5)).isoformat()


class Role:
    def __init__(self, id):
        self.id, self.mention = id, f"<@&{id}>"


class Member:
    def __init__(self, guild, id, roles=(), bot=False):
        self.guild, self.id, self.bot = guild, id, bot
        self.display_name, self.mention = f"Name{id}", f"<@{id}>"
        self.roles = list(roles)

    def __eq__(self, other):
        return self.id == other.id


class Sent:
    """What one interaction answered with."""

    def __init__(self, game, user, custom_id=None, options=None):
        self.user, self.guild, self.client = user, game.guild, game
        self.channel = SimpleNamespace(id=CHANNEL)
        self.data = {"custom_id": custom_id}
        self.namespace = SimpleNamespace(**(options or {}))
        self._state = SimpleNamespace()
        self.said, self.edits, self.modals, self.followups = [], [], [], []
        self.deferred = None
        self.response = SimpleNamespace(
            defer=self.defer,
            send_message=self.say,
            edit_message=self.edit,
            send_modal=self.open,
            is_done=lambda: self.deferred is not None,
        )
        self.followup = SimpleNamespace(send=self.follow)
        self.edit_original_response = self.edit

    async def defer(self, **how):
        assert self.deferred is None
        self.deferred = how

    async def say(self, text=None, ephemeral=False, **shown):
        assert self.deferred is None and ephemeral
        self.deferred = {}
        self.said.append(text)

    async def edit(self, **shown):
        self.edits.append(shown)

    async def open(self, modal):
        self.deferred = {}
        self.modals.append(modal)

    async def follow(self, content=None, **shown):
        self.followups.append((content, shown))
        if content and "view" not in shown:
            assert shown.get("ephemeral")
            self.said.append(content)
        return SimpleNamespace(edit=AsyncMock())


@pytest.fixture
async def game(pool, monkeypatch, tmp_path):
    """A bot on an empty database with the minigame tables, one server and two members."""
    bot = MagicMock(pool=pool)
    bot.add_cog = AsyncMock()
    await helperFunctions.setup(bot)
    await quests.setup(bot)
    monkeypatch.setattr(helperFunctions, "delayed_check_milestones", AsyncMock())
    bot.roles = {501: Role(501), 502: Role(502)}
    bot.guild = SimpleNamespace(
        id=GUILD,
        name="Server",
        get_role=bot.roles.get,
        get_channel=lambda id: SimpleNamespace(name="general"),
    )
    bot.me = Member(bot.guild, USER)
    bot.friend = Member(bot.guild, OTHER)
    bot.user = SimpleNamespace(id=999)
    bot.images = []

    async def send(file):
        bot.images.append(file)
        return SimpleNamespace(
            attachments=[SimpleNamespace(proxy_url=f"link/{file.filename}")]
        )

    bot.get_channel = lambda id: SimpleNamespace(send=send)
    bot.get_cog = lambda name: None
    bot.cards = []

    async def draw(user, *numbers, **look):
        bot.cards.append((numbers, look))
        card = io.BytesIO(b"card")
        card.name = "card.png"
        return card

    monkeypatch.setattr(mora, "createProfileCard", draw)
    monkeypatch.setattr(
        mora, "draw_earnings", lambda history, name: io.BytesIO(b"graph")
    )
    mora.PAYING.clear()
    bot.cog = mora.Mora(bot)
    return bot


async def earn(pool, user, amount, guild=GUILD, when=1_700_000_000):
    await pool.execute(
        "INSERT INTO minigame_mora (uid, gid, cid, timestamp, count) VALUES ($1, $2, $3, $4, $5)",
        user,
        guild,
        CHANNEL,
        when,
        amount,
    )


async def balance(pool, user):
    return await helperFunctions.get_guild_mora(pool, user, GUILD)


async def chests(pool, streak, longest, last, user=USER):
    await pool.execute(
        "INSERT INTO minigame_chests (gid, uid, streak, max_streak, last_claimed, counts) VALUES ($1, $2, $3, $4, $5, $6)",
        GUILD,
        user,
        streak,
        longest,
        last,
        [3, 1],
    )


async def progress(pool, user=USER, **columns):
    await helperFunctions.ensure_progression_user(pool, GUILD, user)
    for column, value in columns.items():
        await pool.execute(
            f"UPDATE minigame_progression SET {column} = $1 WHERE gid = $2 AND uid = $3",
            value,
            GUILD,
            user,
        )


async def open_mora(game, target=None, user=None):
    """Runs /mora and gives the interaction and the panel it answered with."""
    sent = Sent(game, user or game.me)
    await game.cog.mora.callback(game.cog, sent, target)
    return sent, sent.followups[0][1]["view"]


def find(view, custom_id):
    """Gives the control of a panel with this ID or label, or None."""
    for item in view.walk_children():
        if custom_id in (getattr(item, "custom_id", None), getattr(item, "label", 0)):
            return item


async def press(game, view, custom_id, user=None, choice=None):
    """Presses a button or picks from a menu of a panel, as Discord would."""
    item = find(view, custom_id)
    sent = Sent(game, user or game.me, item.custom_id)
    if await view.interaction_check(sent):
        if choice:
            item._values = [choice]
        await item.callback(sent)
    return sent


def texts(view):
    """Gives each text block of a panel, top to bottom."""
    return [
        item.content for item in view.walk_children() if isinstance(item, TextDisplay)
    ]


def text(view):
    return "\n".join(texts(view))


def pictures(view):
    """Gives the links of the pictures a panel shows."""
    return [
        item.items[0].media.url
        for item in view.walk_children()
        if isinstance(item, MediaGallery)
    ]


def labels(view):
    """Gives the labels of a panel's buttons, with a star on the ones that cannot be pressed."""
    return [
        f"{item.label}{'*' if item.disabled else ''}"
        for item in view.walk_children()
        if isinstance(item, Button)
    ]


def payload(view):
    """Gives how many components and characters of text Discord is sent for a panel."""
    sent = json.dumps(view.to_components())
    count, characters = 0, 0

    def walk(part):
        nonlocal count, characters
        count += 1
        characters += len(part.get("content", ""))
        for child in part.get("components", []):
            walk(child)
        if "accessory" in part:
            walk(part["accessory"])

    for part in json.loads(sent):
        walk(part)
    return count, characters


async def test_standing_counts_a_members_total_and_place(game):
    await earn(game.pool, USER, 500)
    await earn(game.pool, USER, 200, when=5)
    await earn(game.pool, USER, 1000, guild=11)
    await earn(game.pool, OTHER, 900)
    assert await mora.standing(game.pool, "minigame_mora", "count", USER) == (1700, 1)
    assert await mora.standing(game.pool, "minigame_mora", "count", USER, GUILD) == (
        700,
        2,
    )
    assert await mora.standing(game.pool, "minigame_mora", "count", 5) == (0, "N/A")
    assert await mora.standing(game.pool, "minigame_sigils", "earnings", USER) == (
        0,
        "N/A",
    )


async def test_mora_of_a_new_member_opens_on_the_profile(game):
    sent, view = await open_mora(game)
    assert sent.deferred == {"thinking": True} and len(sent.followups) == 1
    assert texts(view) == [
        f"## Name20\n{MORA} **`0`** Mora {BLANK}{config.SIGIL_EMOTE} **`0`** Sigils\n-# Server",
        "### Inventory\nNothing bought yet. Browse the `/shop` and buy with `/buy`.",
        "### Milestones\nNo `/milestones` earned yet. Keep earning Mora to reach one.",
        texts(view)[3],
        "-# Give your profile a background, frame and title with `/customize`.\n"
        "-# Choose what includes you in this server with `/mora-settings`.",
    ]
    assert texts(view)[3].startswith(
        "### Sigils From Chat\n`0/60` Sigils earned today. The count resets <t:"
    )
    assert texts(view)[3].endswith(
        "-# Send 15-20 messages in a channel that has Sigils on to earn a batch."
    )
    assert pictures(view) == ["link/card.png"]
    assert game.cards == [
        (
            ("0", "N/A", "0", "N/A", "0", "N/A", "0", "N/A"),
            {"accent_color_hex": None, "font_name": None},
        )
    ]
    assert labels(view) == [
        "Profile*",
        "Progress",
        config.KINGDOM_NAME,
        "Earn Daily Rewards",
        "Elite Track",
    ]
    assert view.children[0].accent_color == discord.Color.gold()


async def test_mora_shows_totals_items_milestones_title_and_kingdom(game):
    pool = game.pool
    await earn(pool, USER, 2500)
    await earn(pool, OTHER, 9000)
    await pool.execute(
        "INSERT INTO minigame_sigils VALUES ($1, $2, '2026-01-01', 40)", USER, GUILD
    )
    for title, cost, when, pinned in (
        ("501", 100, 50, False),
        ("501", 100, 40, False),
        ("Hat", 300, 60, True),
        ("Winner", 0, 70, False),
    ):
        await helperFunctions.add_inventory_item(
            pool, USER, GUILD, title, "about", cost, when, pinned
        )
    await pool.execute(
        "INSERT INTO minigame_rewards (gid, item_type, name, description, threshold) VALUES ($1, 'milestone', 'Winner', 'd', 2000), ($1, 'milestone', 'Later', 'd', 9999)",
        GUILD,
    )
    await pool.execute(
        "INSERT INTO minigame_cosmetics (gid, uid, titles, selected_title, selected_profile_frame, selected_font, selected_embed_color_hex) VALUES ($1, $2, $3, '7', 'gold', 'Fancy', 'ff0000')",
        GUILD,
        USER,
        [["7", "Liyue Harbor"]],
    )
    await progress(pool, kingdom_schloss=2)

    sent, view = await open_mora(game, game.me, user=game.friend)

    shown = texts(view)
    assert shown[0] == (
        "## Name20\n### <:rank:1364439165189488854>Liyue Harbor\n"
        f"{MORA} **`2,500`** Mora {BLANK}{config.SIGIL_EMOTE} **`40`** Sigils\n-# Server"
    )
    assert shown[1] == (
        f"**All Servers**\n{config.GLOBAL_MORA_EMOTE} **`2,500`** Mora {BLANK}"
        f"{config.GLOBAL_SIGIL_EMOTE} **`40`** Sigils"
    )
    assert shown[2] == (
        "### Inventory\n📌 **Pinned:** Hat - *Acquired <t:60:R>*\n"
        "- <@&501> **(x2)** - *First acquired <t:40:R>*"
    )
    assert shown[3] == f"### Milestones\n- Winner - *Earned at {MORA} `2,000` <t:70:R>*"
    # Someone else's profile has no tips for the one looking, only the kingdom rank.
    assert shown[5] == f"-# {config.KINGDOM_NAME} Rank Subject (Lv. 2)"
    assert view.children[0].accent_color == discord.Color.gold()  # colour is Elite only
    numbers, look = game.cards[0]
    assert numbers == ("2,500", 2, "40", 1, "2,500", 2, "40", 1)
    assert look == {
        "accent_color_hex": None,
        "font_name": None,
        "bg": f"{config.INVENTORY_BG_PATH}/{USER}.png",
        "profile_frame": "gold",
    }
    assert len(sent.followups) == 1


async def test_mora_of_an_elite_member_uses_their_colour_and_font(game):
    await game.pool.execute(
        "INSERT INTO minigame_cosmetics (gid, uid, selected_font, selected_embed_color_hex) VALUES ($1, $2, 'Fancy', 'ff0000')",
        GUILD,
        USER,
    )
    await game.pool.execute(
        "INSERT INTO minigame_elite (user_id, guild_id, expires_at) VALUES ($1, $2, 99999999999)",
        USER,
        GUILD,
    )
    _, view = await open_mora(game)
    assert view.children[0].accent_color.value == 0xFF0000
    assert game.cards[0][1] == {"accent_color_hex": "ff0000", "font_name": "Fancy"}
    assert labels(view)[-1] == "Elite Patron*"


def test_inventory_text_is_cut_to_one_list():
    items = [(f"Item {n:03}", "", 5, GUILD, n, False, None) for n in range(60)]
    text = mora.inventory_text(items)
    assert len(text) <= 1024
    shown = text.count("Acquired")
    assert text.endswith(f"*({60 - shown} more...)*")
    assert text.startswith("- Item 000 - *Acquired <t:0:R>*\n- Item 001")


def test_milestones_text_is_cut_to_one_list():
    """It was not cut before, and 20 milestones made a field Discord refused."""
    milestones = [(GUILD, f"Milestone {n:03}", n * 1000) for n in range(40)]
    items = [(f"Milestone {n:03}", "", 0, GUILD, n, False, None) for n in range(40)]
    text = mora.milestones_text(milestones, items)
    assert len(text) <= 1024
    assert text.endswith(f"*({40 - text.count('Earned at')} more...)*")


def test_title_line_prefers_the_custom_title():
    titles = [["1", "Plain"], ["2", "<a:x:1> Moving"]]
    assert mora.title_line({}) is None
    assert mora.title_line({"selected_custom_title": "Mine"}) == "### Mine"
    assert (
        mora.title_line({"titles": titles, "selected_title": "1"})
        == "### <:rank:1364439165189488854>Plain"
    )
    assert (
        mora.title_line({"titles": titles, "selected_title": "2"})
        == "### <a:x:1> Moving"
    )
    assert mora.title_line({"titles": titles, "selected_title": "9"}) is None
    assert mora.title_line({"titles": None, "selected_title": "9"}) is None


def test_streak_state_breaks_after_a_missed_day():
    day = datetime.timedelta(days=1)
    saved = {"streak": 4, "max_streak": 9, "last_claimed": (TODAY - day).isoformat()}
    assert mora.streak_state(saved) == (4, 9, False)
    saved["last_claimed"] = TODAY - 2 * day
    assert mora.streak_state(saved) == (0, 9, True)
    assert mora.streak_state({}) == (0, 0, True)
    assert mora.days(0) == "`0` days" and mora.days(1) == "`1` day"


async def test_tabs_light_the_open_one_and_progress_has_three_pages(game):
    _, view = await open_mora(game)
    sent = await press(game, view, "mora:progress")
    assert sent.deferred == {} and sent.edits == [{"view": view}]
    assert view.page == "quests"
    assert labels(view) == [
        "Quests*",
        "Track",
        "Stats",
        "Profile",
        "Progress*",
        config.KINGDOM_NAME,
        "Earn Daily Rewards",
        "Elite Track",
    ]
    assert find(view, "mora:progress").style == discord.ButtonStyle.primary
    await press(game, view, "mora:track")
    assert "+ Current Tier: 0 (0 total XP)" in text(view)
    assert labels(view)[:3] == ["Quests", "Track*", "Stats"]
    await press(game, view, "mora:kingdom")
    assert labels(view)[:3] == ["Profile", "Progress", f"{config.KINGDOM_NAME}*"]
    await press(game, view, "mora:profile")
    assert labels(view)[0] == "Profile*" and pictures(view) == ["link/card.png"]
    assert len(game.cards) == 1  # the card is drawn once for a panel


async def test_someone_elses_press_on_a_tab_gives_them_a_private_panel(game):
    await chests(game.pool, 3, 8, LONG_AGO)
    _, view = await open_mora(game)
    await press(game, view, "mora:progress")

    sent = await press(game, view, "mora:kingdom", user=game.friend)
    assert sent.deferred == {"ephemeral": True, "thinking": True}
    content, shown = sent.followups[0]
    own = shown["view"]
    assert shown["ephemeral"] and own is not view
    assert (own.member, own.viewer_id, own.page) == (game.me, OTHER, "kingdom")
    assert find(own, "mora:upgrade") is None  # it is not their kingdom
    assert view.page == "quests" and len(game.cards) == 1  # the card is not redrawn

    sent = await press(game, view, "mora:track", user=game.friend)
    assert sent.followups[0][1]["view"].page == "track"
    sent = await press(game, view, "mora:restore", user=game.friend)
    assert sent.said == [NOT_YOURS] and sent.modals == []

    buy = find(view, "Elite Track")
    buy.callback = AsyncMock()
    await press(game, view, buy.custom_id, user=game.friend)
    buy.callback.assert_awaited_once()


async def test_the_member_shown_gets_their_own_controls_in_a_private_copy(game):
    await chests(game.pool, 3, 8, LONG_AGO, user=OTHER)
    _, view = await open_mora(game, game.friend)
    await press(game, view, "mora:progress")
    assert find(view, "mora:restore") is None
    sent = await press(game, view, "mora:quests", user=game.friend)
    assert find(sent.followups[0][1]["view"], "mora:restore")


async def test_stats_page_needs_earnings_then_shows_the_graph(game, monkeypatch):
    _, view = await open_mora(game)
    sent = await press(game, view, "mora:progress")
    sent = await press(game, view, "mora:stats")
    assert sent.deferred == {} and sent.said == [mora.NO_STATS]
    assert sent.edits == [] and view.page == "quests"

    await earn(game.pool, USER, 500)
    await chests(game.pool, 0, 0, None)
    acknowledged = []
    pressed = Sent(game, game.me, "mora:stats")

    def draw(history, name):
        acknowledged.append(pressed.deferred)
        return io.BytesIO(b"graph")

    monkeypatch.setattr(mora, "draw_earnings", draw)
    monkeypatch.setattr(
        mora.asyncio, "to_thread", lambda work, *given: asyncio.sleep(0, work(*given))
    )
    await find(view, "mora:stats").callback(pressed)
    assert acknowledged == [{}]  # the press is acknowledged before anything is drawn
    assert pictures(view) == [f"link/{USER}.png"]
    assert game.images[-1].fp.read() == b"graph"
    assert "`✌️` Minigame Wins `-3` total wins" in texts(view)[1]
    assert texts(view)[1].startswith(
        "### Statistics\n`📅` First Played <t:1700000000:D>"
    )
    assert labels(view)[:3] == ["Quests", "Track", "Stats*"]


async def test_the_graph_is_drawn_in_a_thread(game, monkeypatch):
    await earn(game.pool, USER, 500)
    threads = []

    async def to_thread(work, *given):
        threads.append(work)
        return work(*given)

    monkeypatch.setattr(mora.asyncio, "to_thread", to_thread)
    await mora.generate_mora_graph(game.pool, USER, GUILD, "Me")
    assert threads == [mora.draw_earnings]


def test_draw_earnings_gives_a_png():
    image = mora.draw_earnings([(1_700_000_000, 50), (1_700_090_000, 2_000_000)], "Me")
    assert image.read(8) == b"\x89PNG\r\n\x1a\n"


def tiers(count):
    return [
        {
            "tier": n,
            "xp_req": 100,
            "cumulative_xp": 100 * n,
            "free": f"F{n}",
            "elite": "Title | x",
        }
        for n in range(1, count + 1)
    ]


async def test_track_page_shows_tier_progress_and_perks(game, monkeypatch):
    season = SimpleNamespace(id=6, name="Test", end_ts=99)
    monkeypatch.setattr(mora, "get_current_track", lambda: tiers(6))
    monkeypatch.setattr(mora, "get_current_season", lambda: season)
    await progress(game.pool, xp=250, prestige=2, gift_tax=15)
    shown = await mora.track_text(game.pool, game.me)
    assert (
        "+ Current Tier: 2 (250 total XP)\n- Status: Free Track Only\n\n Next Tier: 50 / 100 XP\n"
        in shown
    )
    assert f" 𝟐 {'━' * 10}{'-' * 10} 𝟑\n" in shown
    assert "\u001b[1;37m 2\u001b[0m  ✅  F2" in shown
    assert "\u001b[1;37m 3\u001b[0m  🔄  F3" in shown
    assert "\u001b[1;37m 5\u001b[0m  🔐  F5" in shown
    assert "... (1 more)\n```" in shown
    assert "\u001b[1;2m\u001b[1;36mTitle\u001b[0m\u001b[0m" in shown
    assert "### Perks\n" in shown
    assert "\n:gift: Gift Tax `15%`\n" in shown
    assert f"\n{config.PRESTIGE_EMOTE} Prestige `2`\n" in shown
    assert "\n🎨 Custom Accent Color `Not unlocked`\n" in shown
    assert mora.tier_reached(tiers(6), 99) == 0
    assert mora.tier_reached(tiers(6), 9999) == 6


def test_track_table_leaves_out_the_earliest_tiers_when_room_is_short():
    whole = mora.track_table(tiers(31), 31)
    assert "earlier" not in whole and whole.count("✅") == 31
    short = mora.track_table(tiers(31), 31, room=1000)
    assert len(short) <= 1000
    hidden = 31 - short.count("✅")
    assert hidden > 0 and f"... ({hidden} earlier)\n" in short
    assert "\u001b[1;37m31\u001b[0m  ✅" in short and short.endswith("```")


async def test_quests_page_without_quests_names_no_past_season(game, monkeypatch):
    monkeypatch.setattr(mora, "update_quest", AsyncMock())
    monkeypatch.setattr(mora, "SEASONS", [SimpleNamespace(start_ts=5)])
    assert await mora.quests_text(game, game.me, CHANNEL) == "No active quests."
    monkeypatch.setattr(mora, "SEASONS", [SimpleNamespace(start_ts=9_999_999_999)])
    assert (
        await mora.quests_text(game, game.me, CHANNEL)
        == "No active quests. The next season starts <t:9999999999:R>."
    )


async def test_quests_page_lists_each_cycle(game, monkeypatch):
    monkeypatch.setattr(mora, "update_quest", AsyncMock())
    saved = {
        "daily": {
            "quests": {"earn_mora": {"current": 5, "goal": 9}},
            "completed": {},
            "end_time": 77,
        },
        "weekly": {
            "quests": {"gift_mora": {"current": 2, "goal": 2}},
            "completed": {"gift_mora": True},
            "bonus_awarded": True,
        },
    }
    monkeypatch.setattr(mora, "get_quest_data", AsyncMock(return_value=saved))
    shown = await mora.quests_text(game, game.me, CHANNEL)
    daily, weekly = mora.QUEST_XP_REWARDS["daily"], mora.QUEST_XP_REWARDS["weekly"]
    assert shown.split("\n") == [
        f"### Daily Quests - `{daily}` XP each *(resets <t:77:R>)*",
        f"- {mora.QUEST_DESCRIPTIONS['earn_mora']}: `5/9`",
        f"-# {config.REPLY_EMOTE} *Complete all for `+{mora.QUEST_BONUS_XP['daily']}` XP bonus! {config.UNRESOLVED_EMOTE}*",
        f"### Weekly Quests - `{weekly}` XP each *(resets Unknown)*",
        f"- {mora.QUEST_DESCRIPTIONS['gift_mora']}: `2/2` {YES}",
        f"-# {config.REPLY_EMOTE} *`{mora.QUEST_BONUS_XP['weekly']}` XP bonus already claimed! {config.RESOLVED_EMOTE}*",
    ]
    mora.update_quest.assert_awaited_once_with(
        USER, GUILD, CHANNEL, 0, game, refresh_only=True
    )


async def test_sigils_on_the_profile_are_about_the_member_shown(game):
    pool = game.pool
    game.friend.roles = [game.roles[501], game.roles[502]]
    await pool.execute(
        "INSERT INTO minigame_settings (channel_id, chat_boosted_roles, chat_msg_range) VALUES ($1, $2, $3)",
        CHANNEL,
        ["501:102", "502:+5", "777:900"],
        [7],
    )
    await pool.execute(
        "INSERT INTO minigame_sigils VALUES ($1, $2, $3, 12)",
        OTHER,
        GUILD,
        TODAY.isoformat(),
    )
    _, view = await open_mora(game, game.friend)
    assert texts(view)[0].startswith(
        f"## Name21\n{MORA} **`0`** Mora {BLANK}{config.SIGIL_EMOTE} **`12`** Sigils"
    )
    shown = texts(view)[4]
    assert "`12/107` Sigils earned today." in shown
    assert (
        "**Roles That Raise the Daily Limit**\n"
        f"{config.DOT_EMOTE} <@&501> `102` {YES}\n"
        f"{config.DOT_EMOTE} <@&502> `+5` {YES}\n"
    ) in shown
    assert shown.endswith(
        "-# Send 7 messages in a channel that has Sigils on to earn a batch."
    )


async def test_sigils_count_a_role_gained_since_the_command(game):
    await game.pool.execute(
        "INSERT INTO minigame_settings (channel_id, chat_boosted_roles) VALUES ($1, $2)",
        CHANNEL,
        ["501:+10"],
    )
    _, view = await open_mora(game, game.me)
    assert "`0/60` Sigils earned today." in text(view)
    assert f"-# {config.DOT_EMOTE} <@&501> `+10`" in text(view)
    await press(game, view, "mora:kingdom")
    now = Member(game.guild, USER, roles=[game.roles[501]])
    await press(game, view, "mora:profile", user=now)
    assert "`0/70` Sigils earned today." in text(view)


async def test_a_streak_that_holds_shows_in_progress_with_nothing_to_restore(game):
    await chests(game.pool, 3, 8, TODAY.isoformat())
    _, view = await open_mora(game)
    await press(game, view, "mora:progress")
    chest = texts(view)[2]
    assert chest.split("\n") == [
        f"### {config.MORA_CHEST_NAME}",
        f"{config.EMOTE_STREAK} **Streak** `3` days {BLANK}{config.EMOTE_MAX_STREAK} **Best** `8` days",
        chest.split("\n")[2],
        "**Opened** `4`",
        "-# Claim your chest every day to keep your streak.",
    ]
    assert chest.split("\n")[2].count("`3`") == 1
    assert find(view, "mora:restore") is None
    assert texts(view)[1].endswith("-# Quests reset at the same time chests do.")


async def test_a_broken_streak_is_restored_for_mora(game):
    await chests(game.pool, 3, 8, LONG_AGO)
    await earn(game.pool, USER, 25_000)
    _, view = await open_mora(game)
    await press(game, view, "mora:progress")
    assert (
        f"💔 Your streak broke. You can restore up to `8` days towards your best streak for {MORA} `10,000` a day."
        in texts(view)[2]
    )
    assert "**Streak** `0` days" in texts(view)[2]
    opened = await press(game, view, "mora:restore")
    modal = opened.modals[0]
    assert modal.days.label == "Days to Restore (1 to 8)"
    assert modal.days.placeholder is None

    async def submit(typed):
        modal.days._value = typed
        sent = Sent(game, game.me)
        await modal.on_submit(sent)
        assert sent.deferred == {}  # acknowledged before the payment
        return sent

    assert (await submit("two")).said == [f"{NO} Enter a whole number of days."]
    assert (await submit("0")).said == [f"{NO} You need to restore at least `1` day."]
    assert (await submit("9")).said == [f"{NO} You can restore up to `8` days."]
    refused = await submit("3")
    assert refused.said == [
        f"{NO} Restoring `3` days costs {MORA} `30,000`, but you only have {MORA} `25,000`."
    ]
    assert await balance(game.pool, USER) == 25_000

    done = await submit("2")
    assert done.said == [
        f"{YES} Your streak is back at `2` days. You paid {MORA} `20,000`."
    ]
    assert done.edits == [{"view": view}]
    assert "**Streak** `2` days" in texts(view)[2] and "💔" not in text(view)
    assert find(view, "mora:restore") is None
    assert f"{MORA} **`5,000`** Mora" in texts(view)[0]
    assert await balance(game.pool, USER) == 5_000
    saved = await helperFunctions.get_chest_streaks(game.pool, GUILD, USER)
    assert saved == {"streak": 2, "max_streak": 8, "last_claimed": TODAY.isoformat()}
    await earn(game.pool, USER, 10_000, when=7)
    assert (await submit("1")).said == [
        f"{NO} Your streak isn't broken anymore, so there's nothing to restore."
    ]
    assert await balance(game.pool, USER) == 15_000


async def test_two_restores_at_once_are_paid_once(game):
    await chests(game.pool, 3, 8, LONG_AGO)
    await earn(game.pool, USER, 100_000)
    _, view = await open_mora(game)
    await press(game, view, "mora:progress")
    forms = [(await press(game, view, "mora:restore")).modals[0] for _ in range(2)]
    sents = [Sent(game, game.me), Sent(game, game.me)]
    for form in forms:
        form.days._value = "3"
    await asyncio.gather(*(f.on_submit(s) for f, s in zip(forms, sents)))
    said = sorted(sent.said[0] for sent in sents)
    assert said == sorted(
        [
            panels.STILL_WORKING,
            f"{YES} Your streak is back at `3` days. You paid {MORA} `30,000`.",
        ]
    )
    assert await balance(game.pool, USER) == 70_000
    assert mora.PAYING == set()
    # A restore that follows the first one finds the streak mended and takes nothing.
    again = Sent(game, game.me)
    await forms[1].on_submit(again)
    assert again.said == [
        f"{NO} Your streak isn't broken anymore, so there's nothing to restore."
    ]
    assert await balance(game.pool, USER) == 70_000


async def test_someone_elses_kingdom_is_read_only(game):
    _, view = await open_mora(game, game.friend)
    await press(game, view, "mora:kingdom")
    assert find(view, "mora:upgrade") is None
    assert texts(view)[1].endswith(
        f"-# Only Name21 can upgrade this {config.KINGDOM_NAME}."
    )
    assert texts(view)[1].startswith(f"### 🏰 Name21's {config.DOMAIN_NAME}\n**Rank**")


async def test_kingdom_tab_lists_upgrades_with_the_discount(game):
    await progress(game.pool, kingdom_schloss=1, domain_discount=10)
    _, view = await open_mora(game)
    await press(game, view, "mora:kingdom")
    menu = find(view, "mora:upgrade")
    assert isinstance(menu, Select) and len(menu.options) == len(config.BUILDINGS)
    first = menu.options[0]
    cost = mora.calculate_cost(1)
    assert (first.value, first.label) == ("upgrade_schloss", "Schloss")
    assert (
        first.description
        == f"Lv. 1 ➜ Lv. 2 | Cost: {mora.apply_discount(cost, 10):,} (discounted)"
    )
    assert (
        menu.options[1].description
        == f"Lv. 0 ➜ Lv. 1 | Cost: {mora.apply_discount(mora.calculate_cost(0), 10):,} (discounted)"
    )
    assert "**🏰 Schloss `Lv. 1`**" in texts(view)[1]
    assert texts(view)[1].endswith("-# +1% per level • Max rewards capped at Lv. 50")


async def test_an_upgrade_is_paid_and_shown(game, monkeypatch):
    monkeypatch.setattr(domain, "update_quest", AsyncMock())
    price = mora.calculate_cost(0)
    await earn(game.pool, USER, price + 5)
    _, view = await open_mora(game)
    await press(game, view, "mora:kingdom")
    sent = await press(game, view, "mora:upgrade", choice="upgrade_schloss")
    assert sent.deferred == {} and sent.edits == [{"view": view}]
    assert sent.said == [
        f"{YES} **Schloss** is now Level 1.\nYou have {MORA} `5` left."
    ]
    assert "**🏰 Schloss `Lv. 1`**" in texts(view)[1]
    assert f"{MORA} **`5`** Mora" in texts(view)[0]
    sent = await press(game, view, "mora:upgrade", choice="upgrade_schloss")
    assert sent.said == [
        f"{NO} You need {MORA} `{mora.calculate_cost(1):,}` for this upgrade."
    ]
    assert await balance(game.pool, USER) == 5


async def test_two_upgrades_at_once_are_paid_once(game, monkeypatch):
    monkeypatch.setattr(domain, "update_quest", AsyncMock())
    price = mora.calculate_cost(0)
    await earn(game.pool, USER, 10 * price)
    _, view = await open_mora(game)
    await press(game, view, "mora:kingdom")
    _, second = await open_mora(game)
    await press(game, second, "mora:kingdom")
    sents = await asyncio.gather(
        press(game, view, "mora:upgrade", choice="upgrade_schloss"),
        press(game, second, "mora:upgrade", choice="upgrade_schloss"),
    )
    said = sorted(sent.said[0] for sent in sents)
    assert panels.STILL_WORKING in said and len(said) == 2
    assert await balance(game.pool, USER) == 9 * price
    levels = await helperFunctions.get_kingdom_buildings(game.pool, GUILD, USER)
    assert levels["schloss"] == 1


async def test_a_panel_left_alone_loses_its_controls_and_names_the_command(
    game, monkeypatch
):
    await chests(game.pool, 3, 8, LONG_AGO)
    sent, view = await open_mora(game)
    await press(game, view, "mora:progress")
    view._timer.cancel()
    monkeypatch.setattr(mora.asyncio, "sleep", AsyncMock())
    edit = AsyncMock()
    view._edit = edit
    await view.close_later()
    mora.asyncio.sleep.assert_awaited_once_with(mora.LIFETIME)
    edit.assert_awaited_once_with(view=view)
    assert view.is_finished()
    assert labels(view) == ["Earn Daily Rewards"]  # a link never stops working
    assert texts(view)[-1] == (
        "-# This panel has closed. Run `/mora` to open a new one."
    )
    assert texts(view)[2].startswith(f"### {config.MORA_CHEST_NAME}")
    # A form that was still open is answered, and the closed panel is left alone.
    edit.reset_mock()
    await view.show(Sent(game, game.me), "profile")
    assert view.page == "quests" and labels(view) == ["Earn Daily Rewards"]


async def test_each_press_gives_the_panel_another_fourteen_minutes(game):
    sent, view = await open_mora(game)
    first = view._timer
    pressed = await press(game, view, "mora:kingdom")
    await asyncio.sleep(0)
    assert first.cancelled() and not view._timer.done()
    assert view._edit == pressed.edit_original_response
    view._timer.cancel()


async def worst_case(game, monkeypatch):
    """Fills the server with the longest names and lists a member can have, and gives that member."""
    pool = game.pool
    game.guild.name = "S" * 100
    game.roles.update({600 + n: Role(10**18 + n) for n in range(25)})
    game.guild.get_role = lambda id: game.roles.get(id) or Role(id)
    member = Member(game.guild, USER)
    member.display_name = "N" * 32
    await earn(pool, USER, 2_000_000_000)
    await pool.execute(
        "INSERT INTO minigame_sigils VALUES ($1, $2, $3, 999999999)",
        USER,
        GUILD,
        TODAY.isoformat(),
    )
    for n in range(60):
        await helperFunctions.add_inventory_item(
            pool, USER, GUILD, f"{10**18 + n}", "about", 5, n, False
        )
        await helperFunctions.add_inventory_item(
            pool, USER, GUILD, f"Milestone {n} {'m' * 60}", "about", 0, 1000 + n, False
        )
        await pool.execute(
            "INSERT INTO minigame_rewards (gid, item_type, name, description, threshold) VALUES ($1, 'milestone', $2, 'd', $3)",
            GUILD,
            f"Milestone {n} {'m' * 60}",
            10**12 + n,
        )
    await pool.execute(
        "INSERT INTO minigame_cosmetics (gid, uid, selected_custom_title, selected_profile_frame) VALUES ($1, $2, $3, 'gold')",
        GUILD,
        USER,
        "T" * 400,
    )
    await pool.execute(
        "INSERT INTO minigame_settings (channel_id, chat_boosted_roles) VALUES ($1, $2)",
        CHANNEL,
        [f"{10**18 + n}:+{10**6}" for n in range(25)],
    )
    await helperFunctions.upsert_guild_settings(
        pool,
        GUILD,
        chests_tier_names=[f"Tier {n}" for n in range(20)],
        chests_emotes=[f"<a:luxurious:{10**18 + n}>" for n in range(20)],
    )
    await chests(pool, 3, 99999, LONG_AGO)
    await progress(
        pool,
        xp=10**7,
        prestige=99,
        gift_tax=15,
        kingdom_schloss=300,
        kingdom_theater=300,
        kingdom_bibliothek=300,
        kingdom_garten=300,
    )
    long = {
        "tier": 0,
        "xp_req": 100,
        "cumulative_xp": 0,
        "free": "Custom Server Title Reward",
        "elite": "Prestige And Custom Title",
    }
    track = [{**long, "tier": n, "cumulative_xp": 100 * n} for n in range(1, 32)]
    monkeypatch.setattr(mora, "get_current_track", lambda: track)
    monkeypatch.setattr(mora, "update_quest", AsyncMock())
    cycle = {
        "quests": {
            name: {"current": 10**6, "goal": 10**6} for name in config.QUEST_TYPES
        },
        "completed": {name: True for name in config.QUEST_TYPES},
        "end_time": 1_700_000_000,
        "bonus_awarded": True,
    }
    saved = {"daily": cycle, "weekly": cycle, "monthly": cycle}
    monkeypatch.setattr(mora, "get_quest_data", AsyncMock(return_value=saved))
    return member


async def test_every_page_fits_one_message_with_the_longest_real_data(
    game, monkeypatch
):
    """Discord takes 40 components and 4,000 characters; a menu takes 25 choices."""
    member = await worst_case(game, monkeypatch)
    sizes = {}
    for viewer in (member, game.friend):
        sent = Sent(game, viewer)
        await game.cog.mora.callback(game.cog, sent, member)
        view = sent.followups[0][1]["view"]
        for page in ("profile", "quests", "track", "stats", "kingdom"):
            await view.show(Sent(game, viewer), page)
            assert view.page == page
            sizes[viewer.id, page] = payload(view)
            menu = find(view, "mora:upgrade")
            assert menu is None or len(menu.options) <= 25
            view.closed = True
            view.draw()
            sizes[viewer.id, page, "closed"] = payload(view)
            view.closed = False
        view._timer.cancel()
    assert max(count for count, _ in sizes.values()) <= 40
    assert max(characters for _, characters in sizes.values()) <= 4000
    # The fullest pages come close, so the cuts are what keeps them inside.
    assert sizes[USER, "profile"][1] > 3000 and sizes[USER, "track"][1] > 3800


async def test_the_full_track_is_shown_with_everyday_names(game, monkeypatch):
    monkeypatch.setattr(mora, "update_quest", AsyncMock())
    await progress(game.pool, xp=10**7)
    _, view = await open_mora(game)
    await press(game, view, "mora:progress")
    await press(game, view, "mora:track")
    assert "earlier" not in text(view) and text(view).count("✅") == 31 + 1
    assert payload(view)[1] <= 4000


async def open_settings(game, user=None, target=None):
    """Runs /mora-settings and gives the interaction and the panel it answered with."""
    sent = Sent(game, user or game.me, options={"user": target})
    await game.cog.settings.callback(game.cog, sent, target)
    return sent, sent.followups[0][1]["view"]


async def test_settings_say_what_each_switch_does_and_turn_it(game):
    flags = []
    game.get_cog = lambda name: SimpleNamespace(
        chest_system=SimpleNamespace(
            invalidate_flag_cache=lambda guild, user: flags.append((guild, user))
        )
    )
    await game.pool.execute(
        "INSERT INTO minigame_settings (channel_id, chests_enabled, minigames_enabled, chat_enabled) VALUES ($1, TRUE, FALSE, TRUE)",
        CHANNEL,
    )
    sent, panel = await open_settings(game)
    assert sent.deferred == {"ephemeral": True}
    assert sent.followups[0][1]["ephemeral"]
    assert texts(panel) == [
        "## Your Minigame Settings\nChoose what includes you in this server. A change here is only for you.",
        f"**{config.MORA_CHEST_NAME}**\nOn. Your messages count towards your daily chest.",
        "**Minigames**\nOn. Your messages can make a random minigame appear in chat.",
        "**Sigils From Chat**\nOn. Chatting earns you Sigils.",
        f"**This Channel**\n{config.MORA_CHEST_NAME} and Sigils From Chat are on in <#{CHANNEL}>."
        " Each one works only in channels where an admin has it on, with `/events settings`.",
    ]
    assert labels(panel) == ["Turn Off", "Turn Off", "Turn Off"]

    pressed = Sent(game, game.me)
    await [i for i in panel.walk_children() if isinstance(i, Button)][2].callback(
        pressed
    )
    assert pressed.said == [] and pressed.deferred == {}
    own = await helperFunctions.get_user_minigame_settings(game.pool, GUILD, USER)
    assert own == {
        "chest_disabled": False,
        "minigame_disabled": False,
        "sigils_disabled": True,
    }
    assert flags == [(GUILD, USER)]
    assert texts(panel)[3] == "**Sigils From Chat**\nOff. Chatting earns you no Sigils."
    assert labels(panel) == ["Turn Off", "Turn Off", "Turn On"]

    await [i for i in panel.walk_children() if isinstance(i, Button)][2].callback(
        Sent(game, game.me)
    )
    own = await helperFunctions.get_user_minigame_settings(game.pool, GUILD, USER)
    assert not own["sigils_disabled"] and flags == [(GUILD, USER)] * 2
    for button, wording in zip(range(2), mora.SWITCHES):
        await [i for i in panel.walk_children() if isinstance(i, Button)][
            button
        ].callback(Sent(game, game.me))
        assert texts(panel)[button + 1].endswith(f"Off. {wording[4]}")
    count, characters = payload(panel)
    assert count <= 40 and characters + len(replies.EXPIRED) <= 4000
    panel._timer.cancel()


async def test_someone_elses_settings_are_shown_without_switches(game):
    await helperFunctions.upsert_user_minigame_setting(
        game.pool, GUILD, OTHER, "chest_disabled", True
    )
    sent, panel = await open_settings(game, target=game.friend)
    assert sent.followups[0][1]["ephemeral"]
    assert texts(panel) == [
        "## Name21's Minigame Settings\nWhat this member has on for themselves in this server.",
        f"**{config.MORA_CHEST_NAME}**\nOff",
        "**Minigames**\nOn",
        "**Sigils From Chat**\nOn",
        f"**This Channel**\nNone of these is on in <#{CHANNEL}>."
        " Each one works only in channels where an admin has it on, with `/events settings`.",
    ]
    assert labels(panel) == []
    panel._timer.cancel()


async def gift(game, target, amount, answer="yes", presses=1):
    """Runs /gift, answers its question when it asks one, and gives the command's and the answer's interactions."""
    sent = Sent(game, game.me)
    task = asyncio.create_task(game.cog.gift.callback(game.cog, sent, target, amount))
    while not task.done() and not sent.followups:
        await asyncio.sleep(0.01)
    pressed = Sent(game, game.me)
    if not task.done():
        offer = sent.followups[0][1]["view"]
        if answer == "timeout":
            await offer.on_timeout()
            offer.stop()
        else:
            await asyncio.gather(
                *(getattr(offer, answer).callback(pressed) for _ in range(presses))
            )
    await task
    return sent, pressed


async def test_gift_refuses_what_cannot_be_given_privately(game):
    async def refusal(target, amount):
        sent, _ = await gift(game, target, amount)
        assert sent.deferred == {"ephemeral": True} and len(sent.followups) == 1
        return sent.said[0]

    assert (await refusal(game.friend, 500)).startswith(
        f"{NO} You haven't unlocked gifting"
    )
    await progress(game.pool, gift_tax=20)
    assert await refusal(game.friend, 0) == f"{NO} The amount must be more than zero."
    assert await refusal(game.friend, 99) == f"{NO} The smallest gift is {MORA} `100`."
    assert await refusal(game.me, 500) == f"{NO} You can't gift {MORA} to yourself."
    robot = Member(game.guild, 77, bot=True)
    assert await refusal(robot, 500) == f"{NO} You can't gift {MORA} to a bot."
    await earn(game.pool, USER, 599)
    assert await refusal(game.friend, 500) == (
        f"{NO} This gift costs {MORA} `600`, which is the gift plus your 20% gift tax of {MORA} `100`, but you only have {MORA} `599`."
    )
    assert (
        await balance(game.pool, OTHER) == 0 and await balance(game.pool, USER) == 599
    )


async def test_gift_asks_first_with_the_tax_then_sends_one_message(game, monkeypatch):
    counted = AsyncMock()
    monkeypatch.setattr(mora, "update_quest", counted)
    await progress(game.pool, gift_tax=20)
    await progress(game.pool, user=OTHER, mora_boost=50)
    await earn(game.pool, USER, 1000)
    sent, pressed = await gift(game, game.friend, 500)

    question, asked = sent.followups[0]
    assert question == (
        f"**Gift {MORA} `500` to <@{OTHER}>?**\n"
        f"You pay {MORA} `600`, which is the gift plus your 20% gift tax of {MORA} `100`.\n"
        f"<@{OTHER}> receives {MORA} `500`."
    )
    assert asked["ephemeral"] and len(sent.followups) == 1
    offer = asked["view"]
    assert [(b.label, b.style) for b in offer.children] == [
        ("Send Gift", discord.ButtonStyle.success),
        ("Cancel", discord.ButtonStyle.secondary),
    ]

    assert pressed.deferred == {}
    assert pressed.edits == [{"content": f"{YES} Your gift was sent.", "view": None}]
    ((content, public),) = pressed.followups
    assert content is None and "ephemeral" not in public and "embed" not in public
    assert texts(public["view"]) == [
        f"### {mora.GIFT_STAR} Gift Sent\n"
        f"<@{USER}> gifted <@{OTHER}> {MORA} `500`.\n"
        f"-# Name20 paid {MORA} `600`, which is the gift plus 20% gift tax of {MORA} `100`."
    ]
    allowed = public["allowed_mentions"].to_dict()
    assert (allowed["parse"], allowed["users"]) == (
        [],
        [OTHER],
    )  # only the recipient is pinged
    assert payload(public["view"])[0] == 2
    assert await balance(game.pool, USER) == 400
    assert await balance(game.pool, OTHER) == 500  # a gift is not boosted
    assert await balance(game.pool, 999) == 100
    counted.assert_awaited_once_with(
        USER,
        GUILD,
        CHANNEL,
        {"gift_mora": 500, "gift_mora_unique": OTHER, "gift_mora_poorer": 1},
        game,
    )


async def test_a_gift_cancelled_or_left_alone_takes_nothing(game, monkeypatch):
    counted = AsyncMock()
    monkeypatch.setattr(mora, "update_quest", counted)
    await progress(game.pool, gift_tax=20)
    await earn(game.pool, USER, 1000)
    sent, pressed = await gift(game, game.friend, 500, answer="no")
    assert pressed.edits == [{"content": replies.CANCELLED, "view": None}]
    assert pressed.followups == []

    sent, pressed = await gift(game, game.friend, 500, answer="timeout")
    asked = sent.followups[0][1]["view"]
    assert asked.is_finished()
    assert (
        await balance(game.pool, USER) == 1000 and await balance(game.pool, OTHER) == 0
    )
    counted.assert_not_awaited()


async def test_a_gift_left_alone_loses_its_buttons_and_names_the_command(game):
    await progress(game.pool, gift_tax=20)
    await earn(game.pool, USER, 1000)
    sent = Sent(game, game.me)
    message = SimpleNamespace(edit=AsyncMock())
    sent.followup.send = AsyncMock(return_value=message)
    task = asyncio.create_task(game.cog.gift.callback(game.cog, sent, game.friend, 500))
    while not sent.followup.send.await_count:
        await asyncio.sleep(0.01)
    sent.followup.send.await_args.kwargs["view"].stop()
    await task
    message.edit.assert_awaited_once_with(
        content=f"{NO} You didn't confirm in time, so nothing was sent. Run `/gift` again to send it.",
        view=None,
    )


async def test_a_gift_confirmed_after_the_mora_was_spent_is_refused(game, monkeypatch):
    monkeypatch.setattr(mora, "update_quest", AsyncMock())
    await progress(game.pool, gift_tax=20)
    await earn(game.pool, USER, 1000)
    sent = Sent(game, game.me)
    task = asyncio.create_task(game.cog.gift.callback(game.cog, sent, game.friend, 500))
    while not sent.followups:
        await asyncio.sleep(0.01)
    await earn(game.pool, USER, -700, when=9)
    pressed = Sent(game, game.me)
    await sent.followups[0][1]["view"].yes.callback(pressed)
    await task
    assert pressed.edits == [
        {
            "content": f"{NO} This gift costs {MORA} `600`, which is the gift plus your 20% gift tax of {MORA} `100`, but you only have {MORA} `300`.",
            "view": None,
        }
    ]
    assert pressed.followups == []
    assert (
        await balance(game.pool, USER) == 300 and await balance(game.pool, OTHER) == 0
    )


async def test_two_presses_on_send_gift_pay_once(game, monkeypatch):
    monkeypatch.setattr(mora, "update_quest", AsyncMock())
    await progress(game.pool, gift_tax=0)
    await earn(game.pool, USER, 1000)
    sent, pressed = await gift(game, game.friend, 300, presses=2)
    assert len(pressed.followups) == 1
    assert await balance(game.pool, USER) == 700
    assert await balance(game.pool, OTHER) == 300


async def test_two_gifts_at_once_cannot_spend_the_same_mora(game, monkeypatch):
    monkeypatch.setattr(mora, "update_quest", AsyncMock())
    await progress(game.pool, gift_tax=0)
    await earn(game.pool, USER, 1000)
    asked = [Sent(game, game.me), Sent(game, game.me)]
    tasks = [
        asyncio.create_task(game.cog.gift.callback(game.cog, sent, game.friend, 700))
        for sent in asked
    ]
    while not all(sent.followups for sent in asked):
        await asyncio.sleep(0.01)
    answers = [Sent(game, game.me), Sent(game, game.me)]
    await asyncio.gather(
        *(
            sent.followups[0][1]["view"].yes.callback(pressed)
            for sent, pressed in zip(asked, answers)
        )
    )
    await asyncio.gather(*tasks)
    refused = [
        pressed
        for pressed in answers
        if "This gift costs" in pressed.edits[0]["content"]
    ]
    assert len(refused) == 1 and refused[0].followups == []
    assert await balance(game.pool, USER) == 300
    assert await balance(game.pool, OTHER) == 700


async def break_writes(pool, table, when, how="RAISE EXCEPTION 'broken'"):
    """Makes Postgres itself fail, or stall, each write to a table that matches `when`."""
    await pool.execute(
        f"CREATE FUNCTION broken_{table}() RETURNS trigger AS $$ BEGIN"
        f" IF {when} THEN {how}; END IF; RETURN NEW; END $$ LANGUAGE plpgsql"
    )
    await pool.execute(
        f"CREATE TRIGGER broken BEFORE INSERT OR UPDATE ON {table}"
        f" FOR EACH ROW EXECUTE FUNCTION broken_{table}()"
    )


async def entries(pool):
    """Gives every Mora row of the server as (member, amount), in member order."""
    rows = await pool.fetch(
        "SELECT uid, count FROM minigame_mora WHERE gid = $1 ORDER BY uid, count", GUILD
    )
    return [tuple(row) for row in rows]


async def test_a_gift_writes_the_same_three_rows_as_before(game, monkeypatch):
    monkeypatch.setattr(mora, "update_quest", AsyncMock())
    await progress(game.pool, gift_tax=0)
    await earn(game.pool, USER, 1000)
    await gift(game, game.friend, 300)
    assert await entries(game.pool) == [
        (USER, -300),
        (USER, 1000),
        (OTHER, 300),
        (999, 0),
    ]
    checked = helperFunctions.delayed_check_milestones.call_args_list
    assert [call.args[1] for call in checked] == [USER, OTHER, 999]


async def test_a_big_gift_still_counts_the_recipients_big_earning(game, monkeypatch):
    counted = AsyncMock()
    monkeypatch.setattr(quests, "update_quest", counted)
    monkeypatch.setattr(mora, "update_quest", AsyncMock())
    await progress(game.pool, gift_tax=50)
    await earn(game.pool, USER, 40_000)
    await gift(game, game.friend, 20_002)
    assert [call.args[:4] for call in counted.await_args_list] == [
        (OTHER, GUILD, CHANNEL, {"earn_big_mora": 1}),
        (999, GUILD, CHANNEL, {"earn_big_mora": 1}),
    ]
    assert await balance(game.pool, USER) == 40_000 - 30_003


async def test_a_gift_whose_payment_fails_takes_nothing_and_says_so(game, monkeypatch):
    counted = AsyncMock()
    monkeypatch.setattr(mora, "update_quest", counted)
    await progress(game.pool, gift_tax=20)
    await earn(game.pool, USER, 1000)
    await break_writes(game.pool, "minigame_mora", f"NEW.uid = {OTHER}")
    sent, pressed = await gift(game, game.friend, 500)
    assert pressed.edits == [{"content": mora.UNPAID, "view": None}]
    assert mora.UNPAID == (
        f"{NO} Something went wrong on our side, so nothing was sent and no Mora was taken. Please try again in a moment."
    )
    assert pressed.followups == []  # nothing is announced
    assert await entries(game.pool) == [(USER, 1000)]
    counted.assert_not_awaited()
    helperFunctions.delayed_check_milestones.assert_not_called()

    # The tax row failing after the recipient's row was written undoes both.
    await game.pool.execute("DROP TRIGGER broken ON minigame_mora")
    await game.pool.execute("DROP FUNCTION broken_minigame_mora")
    await break_writes(game.pool, "minigame_mora", "NEW.uid = 999")
    sent, pressed = await gift(game, game.friend, 500)
    assert pressed.edits == [{"content": mora.UNPAID, "view": None}]
    assert await entries(game.pool) == [(USER, 1000)]


async def test_a_gift_cancelled_while_it_is_paid_takes_nothing(game, monkeypatch):
    counted = AsyncMock()
    monkeypatch.setattr(mora, "update_quest", counted)
    await progress(game.pool, gift_tax=20)
    await earn(game.pool, USER, 1000)
    await break_writes(
        game.pool, "minigame_mora", f"NEW.uid = {OTHER}", "PERFORM pg_sleep(30)"
    )
    sent = Sent(game, game.me)
    task = asyncio.create_task(game.cog.gift.callback(game.cog, sent, game.friend, 500))
    while not sent.followups:
        await asyncio.sleep(0.01)
    pressed = Sent(game, game.me)
    await sent.followups[0][1]["view"].yes.callback(pressed)

    async def stalled():
        return await game.pool.fetchval(
            "SELECT count(*) FROM pg_stat_activity WHERE query LIKE '%INSERT INTO minigame_mora%' AND wait_event = 'PgSleep'"
        )

    while not await stalled():  # the donor's row is written, the recipient's is not
        await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await entries(game.pool) == [(USER, 1000)]
    assert pressed.followups == [] and pressed.edits == []
    counted.assert_not_awaited()
    helperFunctions.delayed_check_milestones.assert_not_called()
    # The donor's wallet is free again, so the next spend does not wait.
    await game.pool.execute("DROP TRIGGER broken ON minigame_mora")
    assert await helperFunctions.spend_mora(game.pool, USER, 1000, CHANNEL, GUILD)


async def test_a_restore_whose_streak_cannot_be_saved_takes_nothing(game):
    await chests(game.pool, 3, 8, LONG_AGO)
    await earn(game.pool, USER, 25_000)
    await break_writes(game.pool, "minigame_chests", "TRUE")
    _, view = await open_mora(game)
    await press(game, view, "mora:progress")
    modal = (await press(game, view, "mora:restore")).modals[0]
    modal.days._value = "2"
    with pytest.raises(Exception, match="broken"):
        await modal.on_submit(Sent(game, game.me))
    assert await entries(game.pool) == [(USER, 25_000)]
    assert mora.PAYING == set()
    helperFunctions.delayed_check_milestones.assert_not_called()


async def test_an_upgrade_whose_level_cannot_be_saved_takes_nothing(game, monkeypatch):
    monkeypatch.setattr(domain, "update_quest", AsyncMock())
    await earn(game.pool, USER, 50_000)
    _, view = await open_mora(game)
    await press(game, view, "mora:kingdom")
    await break_writes(game.pool, "minigame_progression", "NEW.kingdom_schloss > 0")
    with pytest.raises(Exception, match="broken"):
        await press(game, view, "mora:upgrade", choice="upgrade_schloss")
    assert await entries(game.pool) == [(USER, 50_000)]
    assert mora.PAYING == set()
    domain.update_quest.assert_not_awaited()


async def test_the_commands_registered_are_mora_its_settings_gift_and_fixstreak():
    bot = commands.Bot(command_prefix="-", intents=discord.Intents.none())
    await mora.setup(bot)
    everywhere = {command.name: command for command in bot.tree.get_commands()}
    assert set(everywhere) == {"mora", "mora-settings", "gift"}
    assert all(command.guild_only for command in everywhere.values())
    options = {
        name: [(option.name, option.required) for option in command.parameters]
        for name, command in everywhere.items()
    }
    assert options == {
        "mora": [("user", False)],
        "mora-settings": [("user", False)],
        "gift": [("user", True), ("amount", True)],
    }
    home = bot.tree.get_commands(guild=discord.Object(id=mora.HOME))
    assert [command.name for command in home] == ["fixstreak"]


async def test_fixstreak_is_for_the_owner(game):
    await earn(game.pool, USER, 500)
    stranger = Sent(game, game.friend)
    await game.cog.fixstreak.callback(game.cog, stranger, game.me, 5, 9, 100)
    assert stranger.said == [f"{NO} Only the bot owner can use this command."]
    assert stranger.followups == [] and await balance(game.pool, USER) == 500

    owner = SimpleNamespace(id=mora.FIXSTREAK_OWNER_ID)

    async def fix(*values):
        sent = Sent(game, owner)
        await game.cog.fixstreak.callback(game.cog, sent, game.me, *values)
        return sent.followups[0]

    assert (await fix(-1, 2))[0] == f"{NO} Streak values can't be negative."
    assert (await fix(1, 2, -5))[0] == f"{NO} The Mora to deduct can't be negative."
    assert (await fix(1, 2, 501))[0].startswith(f"{NO} <@{USER}> only has {MORA} `500`")
    _, shown = await fix(5, 9, 100)
    assert shown["embed"].description == (
        f"**Member:** <@{USER}>\n"
        f"{config.EMOTE_STREAK} **New Streak:** `5` days\n"
        f"{config.EMOTE_MAX_STREAK} **New Max Streak:** `9` days\n"
        f"{MORA} **Mora Deducted:** `100`"
    )
    assert await balance(game.pool, USER) == 400
    saved = await helperFunctions.get_chest_streaks(game.pool, GUILD, USER)
    assert (saved["streak"], saved["max_streak"]) == (5, 9)


async def test_two_earnings_in_one_second_are_both_kept(game, monkeypatch):
    monkeypatch.setattr(helperFunctions.time, "time", lambda: 1_700_000_000)
    await helperFunctions.addMora(game.pool, USER, 30, CHANNEL, GUILD)
    await helperFunctions.addMora(game.pool, USER, 12, CHANNEL, GUILD)
    assert await balance(game.pool, USER) == 42


async def test_spending_rechecks_milestones_and_refuses_too_much(game):
    await earn(game.pool, USER, 100)
    spend = helperFunctions.spend_mora
    assert await spend(game.pool, USER, 101, CHANNEL, GUILD, game) is False
    helperFunctions.delayed_check_milestones.assert_not_called()
    assert await spend(game.pool, USER, 100, CHANNEL, GUILD, game) is True
    helperFunctions.delayed_check_milestones.assert_called_once_with(
        game.pool, USER, GUILD, CHANNEL, game
    )
    assert await balance(game.pool, USER) == 0


async def test_server_spend_gives_what_is_left(game):
    await earn(game.pool, USER, 100)
    await earn(game.pool, USER, 900, guild=11)
    take = helperFunctions.subtractGuildMora
    assert await take(game.pool, USER, 101, CHANNEL, GUILD) is False
    assert await take(game.pool, USER, 100, CHANNEL, GUILD) == 0
    assert await helperFunctions.get_total_mora(game.pool, USER) == 900


async def test_global_spend_empties_this_server_first(game):
    await earn(game.pool, USER, 100)
    await earn(game.pool, USER, 900, guild=11)
    await earn(game.pool, USER, -50, guild=12)
    take = helperFunctions.subtract_global_mora
    assert await take(game.pool, USER, 951, CHANNEL, GUILD) is False
    assert await helperFunctions.get_total_mora(game.pool, USER) == 950
    assert await take(game.pool, USER, 400, CHANNEL, GUILD) is True
    assert await balance(game.pool, USER) == 0
    assert await helperFunctions.get_guild_mora(game.pool, USER, 11) == 600
    assert await helperFunctions.get_guild_mora(game.pool, USER, 12) == -50


async def test_sigils_are_spent_here_first_and_never_twice(game):
    await helperFunctions.add_sigils(game.pool, USER, GUILD, 10)
    assert await helperFunctions.add_sigils(game.pool, USER, GUILD, 5) == 15
    await helperFunctions.add_sigils(game.pool, USER, 11, 20)
    here, everywhere = (
        helperFunctions.subtract_guild_sigils,
        helperFunctions.subtract_global_sigils,
    )
    assert await here(game.pool, USER, GUILD, 16) is False
    paid = await asyncio.gather(*(here(game.pool, USER, GUILD, 10) for _ in range(2)))
    assert sorted(paid) == [False, True]
    assert await everywhere(game.pool, USER, GUILD, 26) is False
    assert await everywhere(game.pool, USER, GUILD, 15) is True
    assert await helperFunctions.get_sigils_balance(game.pool, USER, GUILD) == 0
    assert await helperFunctions.get_sigils_balance(game.pool, USER, 11) == 10


async def test_a_spend_waits_for_the_member_and_only_for_them(game):
    await earn(game.pool, USER, 100)
    await earn(game.pool, OTHER, 100)
    spend = helperFunctions.subtractGuildMora
    async with game.pool.acquire() as held, held.transaction():
        await held.execute("SELECT pg_advisory_xact_lock($1)", USER)
        waiting = asyncio.create_task(spend(game.pool, USER, 60, CHANNEL, GUILD))
        assert await spend(game.pool, OTHER, 60, CHANNEL, GUILD) == 40
        await asyncio.sleep(0.2)
        assert not waiting.done()
    assert await waiting == 40


def test_a_scheduled_stock_change_adds_takes_or_sets():
    changed = helperFunctions.changed_stock
    assert [changed(5, "+3"), changed(5, "-9"), changed(5, "- 2")] == [8, 0, 3]
    assert [changed(-1, "+3"), changed(-1, "7"), changed(5, "+")] == [3, 7, 5]
    assert changed(5, "soon") is None


async def test_members_with_the_same_amount_are_ranked_by_id(game):
    for member in (30, 10, 20):
        await earn(game.pool, member, 500)
    await earn(game.pool, 40, 900)
    assert await helperFunctions.get_guild_leaderboard(game.pool, GUILD, 3) == [
        (40, 900),
        (10, 500),
        (20, 500),
    ]
    assert [uid for uid, _ in await helperFunctions.get_global_leaderboard(game.pool)] == [40, 10, 20, 30]  # fmt: skip
    over = await helperFunctions.get_users_by_currency_threshold(game.pool, GUILD, 600, "guild_mora")  # fmt: skip
    assert over == [(40, 900)]


async def test_mora_numbers_come_from_the_days_played(game):
    assert (await helperFunctions.get_mora_stats(game.pool, USER, GUILD))["days_active"] == 0  # fmt: skip
    day = 86400
    for when, amount in ((10 * day, 100), (10 * day + 5, 300), (12 * day, -50), (12 * day + 1, 250)):  # fmt: skip
        await game.pool.execute("INSERT INTO minigame_mora VALUES ($1, $2, $3, $4, $5)", USER, GUILD, CHANNEL, when, amount)  # fmt: skip
    numbers = await helperFunctions.get_mora_stats(game.pool, USER, GUILD)
    assert (numbers["first_played"], numbers["days_active"]) == (10 * day, 2)
    assert (numbers["largest_daily"], numbers["largest_single"]) == (400, 300)
    assert numbers["entry_count"] == 3
    assert numbers["average_daily"] == 600 // numbers["total_days"]


async def test_a_milestone_is_still_announced_when_the_member_left(game, monkeypatch):
    from commands.Events.games import common

    monkeypatch.setattr(common, "user_and_title", AsyncMock(return_value="<@1>"))
    await helperFunctions.add_milestone(game.pool, GUILD, "501", "Rich", 100)
    await earn(game.pool, USER, 150)
    gone = discord.NotFound(MagicMock(status=404), "Unknown Member")
    game.guild.fetch_member = AsyncMock(side_effect=gone)
    game.get_guild = lambda id: game.guild
    channel = SimpleNamespace(send=AsyncMock())
    game.get_channel = lambda id: channel
    await helperFunctions.check_milestones(game.pool, USER, GUILD, CHANNEL, game)
    held = await helperFunctions.get_user_inventory(game.pool, USER, GUILD)
    assert [item[0] for item in held] == ["501"]
    embed = channel.send.call_args.kwargs["embed"]
    assert embed.title == "🏆 Milestone Achieved!"
    assert embed.description.endswith("`100` and earned **<@&501>**\n")
    await helperFunctions.check_milestones(game.pool, USER, GUILD, CHANNEL, game)
    assert channel.send.call_count == 1


async def test_two_members_gifting_each_other_at_once_both_send(pool, monkeypatch):
    """Both gifts lock both members in id order, so neither waits on the other's rows."""
    monkeypatch.setattr(helperFunctions, "delayed_check_milestones", AsyncMock())
    await helperFunctions.create_tables(pool)
    for uid in (USER, OTHER):
        await pool.execute(helperFunctions.MORA_ENTRY, uid, GUILD, 1, 1, 1000)
    for _ in range(3):
        sent = await asyncio.gather(
            helperFunctions.gift_mora(pool, USER, OTHER, 9, 100, 10, CHANNEL, GUILD),
            helperFunctions.gift_mora(pool, OTHER, USER, 9, 100, 10, CHANNEL, GUILD),
            return_exceptions=True,
        )
        assert sent == [True, True]
