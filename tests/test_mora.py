import asyncio
import datetime
import io
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
import pytest
from discord.ext import commands
from discord.ui import Button, Select, TextDisplay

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
        self.id, self.mention, self.name = id, f"<@&{id}>", f"role{id}"


class Picture:
    """A member's avatar or avatar decoration on Discord."""

    def __init__(self, url, data=b"picture"):
        self.url, self.data, self.reads = url, data, 0

    def with_size(self, size):
        return self

    def with_static_format(self, kind):
        return self

    async def read(self):
        self.reads += 1
        if self.data is None:
            raise discord.NotFound(MagicMock(status=404), "gone")
        return self.data


class Member:
    def __init__(self, guild, id, roles=(), bot=False):
        self.guild, self.id, self.bot = guild, id, bot
        self.display_name, self.mention = f"Name{id}", f"<@{id}>"
        self.roles = list(roles)
        self.display_avatar = Picture(f"avatar/{id}")
        self.avatar_decoration = None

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
    bot.drawn = []

    async def render(draw, look, data):
        bot.drawn.append((draw.__name__, look, data))
        return io.BytesIO(b"png")

    async def no_icons(emotes):
        return {emote: None for emote in emotes}

    monkeypatch.setattr(mora, "render", render)
    monkeypatch.setattr(mora, "icon_paths", no_icons)
    monkeypatch.setattr(mora, "ensure_emote_asset", AsyncMock(return_value=None))
    mora.DECORATIONS.clear()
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
    if choice:
        sent.data["values"] = [choice]
    if await view.interaction_check(sent):
        if choice:
            item._values = [choice]
        await item.callback(sent)
    return sent


def notice(view):
    """Gives each text block of a components-v2 message, top to bottom."""
    return [
        item.content for item in view.walk_children() if isinstance(item, TextDisplay)
    ]


def labels(view):
    """Gives the labels of the buttons row by row, with a star on the one of the open page; an arrow is named by its ID."""
    return [
        [
            f"{item.label or item.custom_id}{'*' if item.style is discord.ButtonStyle.primary else ''}"
            for item in row.children
        ]
        for row in view.children[0].children
        if isinstance(row, discord.ui.ActionRow) and isinstance(row.children[0], Button)
    ]


def pictures(view):
    """Gives the link of each picture of a message, top to bottom."""
    return [
        item.media.url
        for gallery in view.walk_children()
        if isinstance(gallery, discord.ui.MediaGallery)
        for item in gallery.items
    ]


def drawn(game, name):
    """Gives what the last card of this kind was drawn from."""
    return [data for draw, _, data in game.drawn if draw == name][-1]


def rows(game):
    """Gives the rows of the last long list drawn, as (heading or name, note) pairs."""
    return [
        (row.get("head") or row["name"], row.get("note"))
        for row in drawn(game, "draw_list")["rows"]
    ]


TABS = ["Profile", "Stats", "XP", config.KINGDOM_NAME, "Settings"]
LINKS = ["Earn Daily Rewards", "Elite Track"]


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


def test_streak_state_breaks_after_a_missed_day():
    day = datetime.timedelta(days=1)
    saved = {"streak": 4, "max_streak": 9, "last_claimed": (TODAY - day).isoformat()}
    assert mora.streak_state(saved) == (4, 9, False)
    saved["last_claimed"] = TODAY - 2 * day
    assert mora.streak_state(saved) == (0, 9, True)
    assert mora.streak_state({}) == (0, 0, True)
    assert mora.days(0) == "`0` days" and mora.days(1) == "`1` day"


async def test_two_restores_at_once_are_paid_once(game):
    await chests(game.pool, 3, 8, LONG_AGO)
    await earn(game.pool, USER, 100_000)
    _, view = await open_mora(game)
    await press(game, view, "mora:graph")
    sents = await asyncio.gather(
        *(press(game, view, "mora:restore", choice="3") for _ in range(2))
    )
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
    form = mora.RestoreStreak(view, 8)
    form.days._value = "3"
    again = Sent(game, game.me)
    await form.on_submit(again)
    assert again.said == [
        f"{NO} Your streak isn't broken anymore, so there's nothing to restore."
    ]
    assert await balance(game.pool, USER) == 70_000


async def test_two_upgrades_at_once_are_paid_once(game, monkeypatch):
    monkeypatch.setattr(domain, "update_quest", AsyncMock())
    price = mora.calculate_cost(0)
    await earn(game.pool, USER, 10 * price)
    _, view = await open_mora(game)
    await press(game, view, "mora:domain")
    _, second = await open_mora(game)
    await press(game, second, "mora:domain")
    sents = await asyncio.gather(
        press(game, view, "mora:upgrade", choice="upgrade_schloss"),
        press(game, second, "mora:upgrade", choice="upgrade_schloss"),
    )
    said = sorted(sent.said[0] for sent in sents)
    assert panels.STILL_WORKING in said and len(said) == 2
    assert await balance(game.pool, USER) == 9 * price
    levels = await helperFunctions.get_kingdom_buildings(game.pool, GUILD, USER)
    assert levels["schloss"] == 1


async def test_each_press_gives_the_tabs_another_fourteen_minutes(game):
    sent, view = await open_mora(game)
    first = view._timer
    pressed = await press(game, view, "mora:domain")
    await asyncio.sleep(0)
    assert first.cancelled() and not view._timer.done()
    assert view._edit == pressed.edit_original_response
    view._timer.cancel()


async def test_a_press_that_fails_is_answered_with_the_apology(game):
    _, view = await open_mora(game)
    sent = Sent(game, game.me)
    await sent.defer()
    await view.on_error(sent, RuntimeError("x"), None)
    assert sent.said == [replies.WENT_WRONG]


async def worst_case(game, monkeypatch):
    """Fills the server with the longest names and lists a member can have, and gives that member."""
    pool = game.pool
    game.guild.name = "S" * 100
    game.guild.get_channel = lambda id: SimpleNamespace(name="c" * 100)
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
    assert notice(public["view"]) == [
        f"### {mora.GIFT_STAR} Gift Sent\n"
        f"<@{USER}> gifted <@{OTHER}> {MORA} `500`.\n"
        f"Name20 paid {MORA} `600`: the gift plus 20% gift tax of {MORA} `100`."
    ]
    allowed = public["allowed_mentions"].to_dict()
    assert (allowed["parse"], allowed["users"]) == (
        [],
        [OTHER],
    )  # only the recipient is pinged
    assert len(list(public["view"].walk_children())) == 2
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
    offer = sent.followup.send.await_args.kwargs["view"]
    message.edit.assert_awaited_once_with(
        content=f"{NO} You didn't confirm in time, so nothing was sent. Run `/gift` again to send it.",
        view=offer,
    )
    assert all(button.disabled for button in offer.children)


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
    await press(game, view, "mora:graph")
    with pytest.raises(Exception, match="broken"):
        await press(game, view, "mora:restore", choice="2")
    assert await entries(game.pool) == [(USER, 25_000)]
    assert mora.PAYING == set()
    helperFunctions.delayed_check_milestones.assert_not_called()


async def test_an_upgrade_whose_level_cannot_be_saved_takes_nothing(game, monkeypatch):
    monkeypatch.setattr(domain, "update_quest", AsyncMock())
    await earn(game.pool, USER, 50_000)
    _, view = await open_mora(game)
    await press(game, view, "mora:domain")
    await break_writes(game.pool, "minigame_progression", "NEW.kingdom_schloss > 0")
    with pytest.raises(Exception, match="broken"):
        await press(game, view, "mora:upgrade", choice="upgrade_schloss")
    assert await entries(game.pool) == [(USER, 50_000)]
    assert mora.PAYING == set()
    domain.update_quest.assert_not_awaited()


async def test_the_commands_registered_are_mora_gift_and_fixstreak():
    bot = commands.Bot(command_prefix="-", intents=discord.Intents.none())
    await mora.setup(bot)
    everywhere = {command.name: command for command in bot.tree.get_commands()}
    assert set(everywhere) == {"mora", "gift"}
    assert all(command.guild_only for command in everywhere.values())
    options = {
        name: [(option.name, option.required) for option in command.parameters]
        for name, command in everywhere.items()
    }
    assert options == {
        "mora": [("user", False)],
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
    assert embed.description.endswith(
        "`100` and earned **<@&501>**.\n<:reply:1036792837821435976> *See every milestone with `/milestones`.*"
    )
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


async def test_mora_of_a_new_member_opens_on_the_balance_card(game):
    sent, view = await open_mora(game)
    assert sent.deferred == {"thinking": True}  # acknowledged before anything is drawn
    assert [file.filename for file in sent.followups[0][1]["files"]] == ["home1.png"]
    assert pictures(view) == ["attachment://home1.png"]
    assert notice(view) == []  # the picture carries everything
    assert labels(view) == [
        ["Profile*", "Stats", "XP", config.KINGDOM_NAME, "Settings"],
        LINKS,
    ]
    menu = find(view, "mora:sub")
    assert [(o.label, o.value, o.default) for o in menu.options] == [
        ("Balance", "home", True),
        ("Items", "items", False),
        ("Milestones", "milestones", False),
        (config.SIGIL_CURRENCY_NAME, "sigils", False),
    ]
    nothing = [(None, "0", "N/A"), (None, "0", "N/A")]
    assert drawn(game, "draw_balance") == {
        "name": "Balance",
        "tone": mora.TONES["home"],
        "who": ("Name20", "Server"),
        "wears": None,
        "wallets": [("This Server", nothing), ("All Servers", nothing)],
    }
    look = game.drawn[-1][1]
    assert look["avatar"] == b"picture" and look["decoration"] is None
    assert look["moving"] is False and look["bg"] is None and look["frame"] is None
    tip = sent.followups[1]
    assert tip[0].startswith("💡 Tip:") and tip[1] == {"ephemeral": True}
    assert "**Settings**, then **Customize**" in tip[0]


async def test_the_strip_gets_the_avatar_and_what_the_member_wears_around_it(game):
    worn = Picture("decoration/stars")
    game.me.avatar_decoration = game.friend.avatar_decoration = worn
    game.friend.display_avatar = Picture("avatar/gone", None)
    _, view = await open_mora(game)
    assert view.look["avatar"] == b"picture"
    assert view.look["decoration"] == b"picture"
    _, other = await open_mora(game, game.friend)
    # An avatar that cannot be read is left out, and a decoration two members wear is read once.
    assert other.look["avatar"] is None and other.look["decoration"] == b"picture"
    assert worn.reads == 1 and list(mora.DECORATIONS) == ["decoration/stars"]
    for spot in range(mora.DECORATIONS_KEPT):
        game.me.avatar_decoration = Picture(f"decoration/{spot}")
        await mora.decoration_of(game.me)
    assert len(mora.DECORATIONS) == mora.DECORATIONS_KEPT
    assert "decoration/stars" not in mora.DECORATIONS


def test_rank_progress_runs_from_one_rank_to_the_next():
    assert mora.rank_progress(0) == (0, "Baron at Lv. 10")
    assert mora.rank_progress(15) == (1 / 3, "Viscount at Lv. 25")
    assert mora.rank_progress(87) == (12 / 25, "Duke at Lv. 100")
    assert mora.rank_progress(300) == (1, "") and mora.rank_progress(9999) == (1, "")


async def test_a_look_that_moves_sends_the_strip_as_its_own_picture_on_every_page(
    game, monkeypatch
):
    monkeypatch.setattr(mora, "moves", lambda background, frame: True)
    sent, view = await open_mora(game)
    files = [file.filename for file in sent.followups[0][1]["files"]]
    assert files == ["strip.gif", "home1.png"]
    assert pictures(view) == ["attachment://strip.gif", "attachment://home1.png"]
    strip = drawn(game, "draw_strip")
    assert (strip["title"], strip["who"]) == ("Balance", ("Name20", "Server"))
    assert strip["tone"] == mora.TONES["home"]
    sent = await press(game, view, "mora:graph")
    files = [file.filename for file in sent.edits[0]["attachments"]]
    assert files == ["strip.gif", "graph1.png"]
    assert drawn(game, "draw_strip")["title"] == "Stats"
    assert drawn(game, "draw_strip")["tone"] == mora.TONES["graph"]
    await press(game, view, "mora:home")
    await press(game, view, "mora:graph")
    # The strip of a page is drawn once while the pages are open.
    assert [draw for draw, _, _ in game.drawn].count("draw_strip") == 2


async def test_balance_shows_only_the_title_and_the_totals_and_the_lists_the_rest(game):
    pool = game.pool
    await earn(pool, USER, 5_000)
    await earn(pool, USER, 2_000, guild=11)
    await earn(pool, OTHER, 9_000)
    add = helperFunctions.add_inventory_item
    await add(pool, USER, GUILD, "Sword", "about", 5, 100, False)
    await add(pool, USER, GUILD, "Sword", "about", 5, 200, False)
    await add(pool, USER, GUILD, "501", "about", 5, 300, True)
    await add(pool, USER, GUILD, "First Steps", "about", 0, 400, False)
    for name, threshold in (("First Steps", 1_000), ("Big Spender", 10_000)):
        await pool.execute(
            "INSERT INTO minigame_rewards (gid, item_type, name, description, threshold) VALUES ($1, 'milestone', $2, 'd', $3)",
            GUILD,
            name,
            threshold,
        )
    await pool.execute(
        "INSERT INTO minigame_cosmetics (gid, uid, selected_custom_title) VALUES ($1, $2, 'The Brave')",
        GUILD,
        USER,
    )
    await progress(pool, kingdom_schloss=3, kingdom_garten=2)
    _, view = await open_mora(game)
    shown = drawn(game, "draw_balance")
    assert shown["wallets"] == [
        ("This Server", [(None, "5,000", 2), (None, "0", "N/A")]),
        ("All Servers", [(None, "7,000", 2), (None, "0", "N/A")]),
    ]
    assert shown["wears"] == "The Brave"
    # Nothing else is under the balance: no items, milestone, rank or sigils of today.
    assert set(shown) == {"name", "tone", "who", "wears", "wallets"}

    sent = await press(game, view, "mora:sub", choice="items")
    assert sent.deferred == {}  # acknowledged before the page is drawn
    assert view.state == "items" and pictures(view) == ["attachment://items1.png"]
    assert labels(view) == [
        ["Profile*", "Stats", "XP", config.KINGDOM_NAME, "Settings"],
        LINKS,  # one page, so nothing to leaf through
    ]
    assert [o.default for o in find(view, "mora:sub").options] == [
        False,
        True,
        False,
        False,
    ]
    assert drawn(game, "draw_list")["title"] == "Items"
    assert rows(game) == [
        ("Inventory", "3 owned"),
        ("@role501", ""),
        ("Sword", "x2"),
    ]
    pinned, sword = drawn(game, "draw_list")["rows"][1:]
    assert pinned["pinned"] is True and "tag" not in pinned
    assert (pinned["aside"], sword["aside"]) == (mora.day(300), mora.day(100))
    assert drawn(game, "draw_list")["rows"][2]["pinned"] is False

    await press(game, view, "mora:sub", choice="milestones")
    assert view.state == "milestones" and labels(view)[0][0] == "Profile*"
    assert rows(game) == [
        ("Rewards", "1 / 2 earned"),
        ("First Steps", "1,000"),
        ("Big Spender", "10K"),
    ]
    earned, ahead = drawn(game, "draw_list")["rows"][1:]
    assert earned["done"] is True and "part" not in earned
    assert earned["aside"] == mora.day(400) and "aside" not in ahead
    assert ahead["done"] is False and ahead["part"] == 0.5

    await press(game, view, "mora:sub", choice="sigils")
    listed = rows(game)
    assert listed[:3] == [
        ("Wallet", None),
        ("Balance", "0"),
        ("Messages per Payout", "15-20"),
    ]
    assert listed[3][0] == "Today" and listed[3][1].startswith("Resets in ")
    assert listed[4] == ("Earned from chat", "0 / 60")
    await press(game, view, "mora:sub", choice="home")
    assert view.state == "home" and pictures(view) == ["attachment://home1.png"]


async def test_the_lists_of_a_member_with_nothing_say_so(game):
    _, view = await open_mora(game)
    await press(game, view, "mora:sub", choice="items")
    empty = drawn(game, "draw_list")
    assert empty["rows"] == [] and empty["empty"] == "Nothing bought yet"
    assert "hint" not in empty
    await press(game, view, "mora:sub", choice="milestones")
    empty = drawn(game, "draw_list")
    assert empty["rows"] == [] and empty["empty"] == "No milestones"


async def test_an_elite_members_cards_use_their_colour_font_and_background(
    game, monkeypatch, tmp_path
):
    monkeypatch.setattr(mora, "is_elite_active", AsyncMock(return_value=True))
    monkeypatch.setattr(mora, "ANIMATED_INVENTORY_BG_PATH", str(tmp_path))
    (tmp_path / "waves.gif").write_bytes(b"gif")
    await game.pool.execute(
        "INSERT INTO minigame_cosmetics (gid, uid, selected_embed_color_hex, selected_font, selected_animated_background, selected_profile_frame) VALUES ($1, $2, 'ff0000', 'Serif', 'waves', 'gold')",
        GUILD,
        USER,
    )
    sent, view = await open_mora(game)
    look = view.look
    assert look["bg"] == f"{tmp_path}/waves.gif" and look["frame"] == "gold"
    assert look["accent"] == mora.accent_of("ff0000")
    assert look["font"] == mora.resolve_font_path("Serif")
    assert look["avatar"] == b"picture" and look["moving"] is False
    assert view.to_components()[0]["accent_color"] == 0xFF0000
    assert find(view, "Elite Patron") and not find(view, "Elite Track")
    assert len(sent.followups) == 1  # no tip for a member who customized
    await press(game, view, "mora:graph")
    assert game.drawn[-1][1] is look  # every page is drawn with the same look


async def test_the_five_pages_sit_in_one_row_and_the_open_one_is_blurple(game):
    _, view = await open_mora(game)
    for state, label in zip(mora.TABS, TABS):
        sent = await press(game, view, f"mora:{state}")
        assert sent.deferred == {}  # acknowledged before the page is drawn
        assert len(sent.edits) == 1 and sent.edits[0]["view"] is view
        assert labels(view)[0] == [name + "*" * (name == label) for name in TABS]
        assert not any(find(view, name).disabled for name in TABS)
        files = [file.filename for file in sent.edits[0]["attachments"]]
        assert files and pictures(view) == [f"attachment://{name}" for name in files]
        assert notice(view) == []
        assert view.state == mora.FIRST[state]


async def test_someone_elses_press_on_a_page_gives_them_a_private_copy(game):
    _, view = await open_mora(game)
    sent = await press(game, view, "mora:track", user=game.friend)
    assert sent.deferred == {"ephemeral": True, "thinking": True}
    assert sent.edits == [] and view.state == "home"
    copy = sent.followups[0][1]
    assert copy["ephemeral"] and copy["view"] is not view
    assert copy["view"].state == "quests" and not copy["view"].own
    assert [file.filename for file in copy["files"]] == ["quests1.png"]
    await press(game, view, "mora:domain")
    refused = await press(
        game, view, "mora:upgrade", user=game.friend, choice="upgrade_schloss"
    )
    assert refused.said == [NOT_YOURS]


async def test_the_member_shown_gets_their_own_controls_in_a_private_copy(game):
    _, view = await open_mora(game, game.friend)
    assert not view.own
    sent = await press(game, view, "mora:settings", user=game.friend)
    copy = sent.followups[0][1]["view"]
    assert copy.own and find(copy, "mora:toggle") and not find(copy, "mora:locked")


async def test_stats_card_has_the_graph_numbers_chests_and_streak(game):
    _, view = await open_mora(game)
    await press(game, view, "mora:graph")
    empty = drawn(game, "draw_stats")
    assert empty["history"] == [] and empty["chest_total"] == 0
    assert empty["numbers"][0] == ("First played", "Not yet", "")
    assert empty["streak"]["current"] == 0 and empty["streak"]["restorable"] == 0
    assert labels(view)[1] == LINKS  # nothing to restore before a first chest

    await earn(game.pool, USER, 3_000, when=1_700_000_000)
    await earn(game.pool, USER, 1_000, when=1_700_100_000)
    await chests(game.pool, 4, 9, TODAY.isoformat())
    await press(game, view, "mora:graph")
    stats = drawn(game, "draw_stats")
    assert stats["history"] == [(1_700_000_000, 3_000), (1_700_100_000, 1_000)]
    assert [count for _, count, _ in stats["chests"]] == [3, 1, 0, 0]
    assert stats["chest_total"] == 4
    assert dict((name, value) for name, value, *_ in stats["numbers"]) == {
        "First played": mora.day(1_700_000_000),
        "Active days": "2",
        "Minigame wins": "0",
        "Average daily": stats["numbers"][3][1],
        "Largest day": "3,000",
        "Chests opened": "4",
    }
    assert stats["total"] == "4,000"
    assert stats["streak"]["current"] == 4 and stats["streak"]["longest"] == 9
    assert stats["streak"]["restorable"] == 0 and not find(view, "mora:restore")
    assert pictures(view) == ["attachment://graph1.png"]


async def test_the_streak_is_on_stats_and_not_with_the_quests(game):
    await chests(game.pool, 3, 8, LONG_AGO)
    _, view = await open_mora(game)
    await press(game, view, "mora:track")
    assert not find(view, "mora:restore")
    assert "streak" not in drawn(game, "draw_quests")
    await press(game, view, "mora:sub", choice="tiers")
    assert not find(view, "mora:restore")
    assert "streak" not in drawn(game, "draw_track")
    await press(game, view, "mora:graph")
    assert drawn(game, "draw_stats")["streak"]["restorable"] == 8
    assert labels(view)[1] == LINKS and find(view, "mora:restore")
    # Someone looking at another member sees the streak but cannot restore it.
    _, other = await open_mora(game, game.me, user=game.friend)
    await press(game, other, "mora:graph", user=game.friend)
    streak = drawn(game, "draw_stats")["streak"]
    assert (streak["current"], streak["longest"], streak["restorable"]) == (0, 8, 0)
    assert not find(other, "mora:restore")


async def test_a_broken_streak_is_restored_for_mora_from_stats(game):
    await chests(game.pool, 3, 8, LONG_AGO)
    await earn(game.pool, USER, 25_000)
    _, view = await open_mora(game)
    await press(game, view, "mora:graph")
    menu = find(view, "mora:restore")
    assert menu.placeholder == "Select how many days of your streak to restore"
    assert [(o.label, o.description, o.value) for o in menu.options] == [
        (
            f"Restore {n} Day{'s' * (n != 1)}",
            f"Costs {n * 10_000:,} {config.CURRENCY_NAME}",
            str(n),
        )
        for n in range(1, 9)
    ]
    refused = await press(game, view, "mora:restore", choice="3")
    assert refused.deferred == {}  # acknowledged before the payment
    assert refused.said == [
        f"{NO} Restoring `3` days costs {MORA} `30,000`, but you only have {MORA} `25,000`."
    ]
    assert await balance(game.pool, USER) == 25_000
    modal = mora.RestoreStreak(view, 8)
    assert modal.days.label == "Days to Restore (1 to 8)"

    async def submit(typed):
        modal.days._value = typed
        sent = Sent(game, game.me)
        await modal.on_submit(sent)
        assert sent.deferred == {}  # acknowledged before the payment
        return sent

    assert (await submit("two")).said == [f"{NO} Enter a whole number of days."]
    assert (await submit("0")).said == [f"{NO} You need to restore at least `1` day."]
    assert (await submit("9")).said == [f"{NO} You can restore up to `8` days."]
    done = await press(game, view, "mora:restore", choice="2")
    assert done.said == [
        f"{YES} Your streak is back at `2` days. You paid {MORA} `20,000`."
    ]
    assert len(done.edits) == 1 and done.edits[0]["view"] is view
    assert view.state == "graph" and not find(view, "mora:restore")
    streak = drawn(game, "draw_stats")["streak"]
    assert (streak["current"], streak["longest"], streak["restorable"]) == (2, 8, 0)
    assert await balance(game.pool, USER) == 5_000
    # The Balance page is drawn again after a payment, so it shows what is left.
    await press(game, view, "mora:home")
    assert drawn(game, "draw_balance")["wallets"][0][1][0][1] == "5,000"
    saved = await helperFunctions.get_chest_streaks(game.pool, GUILD, USER)
    assert saved == {"streak": 2, "max_streak": 8, "last_claimed": TODAY.isoformat()}
    await earn(game.pool, USER, 10_000, when=7)
    assert (await submit("1")).said == [
        f"{NO} Your streak isn't broken anymore, so there's nothing to restore."
    ]
    assert await balance(game.pool, USER) == 15_000


async def test_xp_has_quests_and_track_as_two_pages_and_every_tier_behind_track(game):
    await progress(game.pool, xp=1_500, prestige=2)
    _, view = await open_mora(game)
    await press(game, view, "mora:track")
    assert view.state == "quests" and labels(view)[0][2] == "XP*"
    assert pictures(view) == ["attachment://quests1.png"]
    assert labels(view)[1] == LINKS
    assert [(o.label, o.value, o.default) for o in find(view, "mora:sub").options] == [
        ("Quests", "quests", True),
        ("Track", "tiers", False),
    ]
    cycles = drawn(game, "draw_quests")["cycles"]
    assert [cycle["name"] for cycle in cycles] == ["Daily", "Weekly", "Monthly"]
    assert all(cycle["quests"] and cycle["reset"] for cycle in cycles)
    assert "draw_track" not in [draw for draw, _, _ in game.drawn]

    await press(game, view, "mora:sub", choice="tiers")
    assert view.state == "tiers" and labels(view)[0][2] == "XP*"
    assert pictures(view) == ["attachment://tiers1.png"]
    assert game.drawn[-1][0] == "draw_track" and view.page == 0 and view.pages == 4
    track, real = drawn(game, "draw_track"), mora.get_current_track()
    reached = mora.tier_reached(real, 1_500)
    assert track["tier"] == f"Tier {reached}" and track["xp"] == 1_500
    assert track["prestige"] == 2 and 0 <= track["part"] <= 1
    assert [tier for tier, *_ in track["rewards"]] == [
        entry["tier"] for entry in real[reached - 1 : reached + 3]
    ]
    assert [done for _, done, *_ in track["rewards"]] == [True, False, False, False]
    assert [name for name, _ in track["perks"]] == [
        f"{config.CURRENCY_NAME} boost",
        "Upgrade Tries",
        "Gift tax",
        "Summons",
        "Shop discount",
        f"{config.KINGDOM_NAME} discount",
        "Accent color",
        "Prestige",
    ]
    assert set(track["icons"]) == {"mora", "prestige", "chest"}
    assert track["name"] == "Track"

    # Every tier is behind the Track card, on the pages the arrows turn.
    assert labels(view)[1:] == [[*LINKS, "mora:prev", "1 / 4", "mora:next"]]
    assert find(view, "mora:prev").disabled
    await press(game, view, "mora:next")
    assert view.page == 1 and game.drawn[-1][0] == "draw_list"
    assert drawn(game, "draw_list")["title"] == "Track"
    assert pictures(view) == ["attachment://tiers1.png"]
    pager = view.children[0].children[-2]
    assert isinstance(view.children[0].children[-1].children[0], discord.ui.Select)
    assert [(str(one.emoji), one.style) for one in pager.children[2:]] == [
        (mark, discord.ButtonStyle.secondary)
        for mark in (panels.PREVIOUS_EMOJI, "None", panels.NEXT_EMOJI)
    ]
    assert not find(view, "mora:page").disabled
    for answer, page in (("4", 3), ("9", 3), ("x", 3), ("1", 0)):
        asked = await press(game, view, "mora:page")
        assert asked.modals[0].title == "Jump to Page"
        assert asked.modals[0].box.default == f"{view.page + 1}"
        asked.modals[0].box._value = answer
        await asked.modals[0].on_submit(Sent(game, game.me, "mora:page"))
        assert view.page == page
        assert find(view, "mora:next").disabled is (page == 3)
        assert find(view, "mora:prev").disabled is (page == 0)
    form, view.closed = panels.Jump(0, 4, view.land), True
    form.box._value = "3"
    await form.on_submit(late := Sent(game, game.me, "mora:page"))
    assert view.page == 0 and late.edits == []
    view.closed = False
    await press(game, view, "mora:next")
    while not find(view, "mora:prev").disabled:
        sent = await press(game, view, "mora:prev")
        assert sent.deferred == {} and sent.edits[0]["view"] is view
    assert view.page == 0 and labels(view)[1][3] == "1 / 4"
    await press(game, view, "mora:next")
    assert rows(game)[0] == ("Free", None)
    assert drawn(game, "draw_list")["rows"][0]["middle"] == "Elite"
    seen = []
    for page in range(1, view.pages):
        listed = drawn(game, "draw_list")["rows"]
        assert listed[0] == {"head": "Free", "middle": "Elite", "repeat": True}
        seen += [row["lead"] for row in listed if row.get("lead")]
        if page < view.pages - 1:
            await press(game, view, "mora:next")
    assert find(view, "mora:next").disabled and not find(view, "mora:prev").disabled
    assert seen[-1] == f"{mora.LAST_TIER}+"  # the bonus row keeps the tier column
    assert seen[:-1] == [str(entry["tier"]) for entry in real]  # no tier is left out
    assert rows(game)[-1] == ("Bonus Drop Pack", "2,500 XP")


async def test_quests_card_without_quests_says_so(game, monkeypatch):
    monkeypatch.setattr(mora, "update_quest", AsyncMock())
    monkeypatch.setattr(mora, "get_quest_data", AsyncMock(return_value={}))
    _, view = await open_mora(game)
    await press(game, view, "mora:track")
    quests_card = drawn(game, "draw_quests")
    assert quests_card["cycles"] == []
    assert quests_card["empty"] == "No quests"


async def test_the_full_list_counts_a_role_gained_since_the_command(game):
    await game.pool.execute(
        "INSERT INTO minigame_settings (channel_id, chat_boosted_roles) VALUES ($1, $2)",
        CHANNEL,
        ["501:+20", "502:+50"],
    )
    await game.pool.execute(
        "INSERT INTO minigame_sigils VALUES ($1, $2, $3, 12)",
        OTHER,
        GUILD,
        TODAY.isoformat(),
    )
    _, view = await open_mora(game, game.friend)
    presser = Member(game.guild, USER, roles=[game.roles[501]])
    await press(game, view, "mora:sub", user=presser, choice="sigils")
    listed = dict(rows(game))
    assert listed["Balance"] == "12" and listed["Earned from chat"] == "12 / 60"
    assert listed["Boosted Roles"] == "Daily Cap"
    assert listed["@role501"] == "+20" and listed["@role502"] == "+50"
    assert [row.get("done") for row in drawn(game, "draw_list")["rows"][-2:]] == [
        False,
        False,
    ]  # the roles of the member shown, not of who pressed


async def test_someone_elses_kingdom_and_settings_are_read_only(game):
    _, view = await open_mora(game, game.friend)
    await press(game, view, "mora:domain")
    assert find(view, "mora:upgrade") is None
    menu = find(view, "mora:locked")
    assert menu.disabled
    assert menu.placeholder == f"Viewing {config.KINGDOM_NAME} (Read Only)"
    await press(game, view, "mora:settings")
    menu = find(view, "mora:locked")
    assert menu.disabled and menu.placeholder == "Viewing Settings (Read Only)"
    assert find(view, "mora:toggle") is None
    assert drawn(game, "draw_settings")["you"] == "Name21"


async def test_kingdom_card_lists_buildings_and_the_menu_has_the_discount(game):
    await progress(game.pool, kingdom_schloss=2, domain_discount=10)
    _, view = await open_mora(game)
    await press(game, view, "mora:domain")
    kingdom = drawn(game, "draw_kingdom")
    assert kingdom["rank"] == domain.get_rank_title(2) and kingdom["level"] == 2
    assert [b["name"] for b in kingdom["buildings"]] == [
        info["name"] for info in config.BUILDINGS.values()
    ]
    first, cost = kingdom["buildings"][0], mora.calculate_cost(2)
    lower = mora.apply_discount(cost, 10)
    assert (first["level"], first["cost"], first["full"]) == (2, lower, cost)
    options = find(view, "mora:upgrade").options
    assert len(options) == len(config.BUILDINGS)
    assert options[0].description == f"Lv. 2 ➜ Lv. 3, Cost: {lower:,}, was {cost:,}"
    first = mora.calculate_cost(0)
    assert (
        options[1].description
        == f"Lv. 0 ➜ Lv. 1, Cost: {mora.apply_discount(first, 10):,}, was {first:,}"
    )
    assert not any("|" in option.description for option in options)


async def test_an_upgrade_is_paid_and_drawn(game, monkeypatch):
    monkeypatch.setattr(domain, "update_quest", AsyncMock())
    price = mora.calculate_cost(0)
    await earn(game.pool, USER, price + 100)
    _, view = await open_mora(game)
    await press(game, view, "mora:domain")
    sent = await press(game, view, "mora:upgrade", choice="upgrade_schloss")
    assert sent.deferred == {} and sent.said[0].startswith(YES)
    assert len(sent.edits) == 1 and sent.edits[0]["view"] is view
    assert drawn(game, "draw_kingdom")["buildings"][0]["level"] == 1
    assert await balance(game.pool, USER) == 100
    again = await press(game, view, "mora:upgrade", choice="upgrade_schloss")
    assert again.said[0].startswith(NO) and await balance(game.pool, USER) == 100
    await press(game, view, "mora:home")
    assert drawn(game, "draw_balance")["wallets"][0][1][0][1] == "100"


async def test_settings_card_shows_each_choice_and_the_menu_turns_it(game):
    await game.pool.execute(
        "INSERT INTO minigame_settings (channel_id, chests_enabled) VALUES ($1, TRUE)",
        CHANNEL,
    )
    _, view = await open_mora(game)
    await press(game, view, "mora:settings")
    card = drawn(game, "draw_settings")
    assert card["you"] == "Name20" and card["channel"] == "#general"
    assert card["rows"] == [
        ("Daily Chest Spawning", True, True),
        ("Minigame Spawning", True, True),
        (f"{config.SIGIL_CURRENCY_NAME} Chat Earning", True, False),
    ]
    menu = find(view, "mora:toggle")
    assert [(o.label, o.description) for o in menu.options] == [
        (name, does) for _, _, name, _, does in mora.SETTINGS.values()
    ]
    cleared = MagicMock()
    game.get_cog = lambda name: SimpleNamespace(chest_system=cleared)
    sent = await press(game, view, "mora:toggle", choice="toggle_chest_spawn")
    assert sent.deferred == {} and sent.edits[0]["view"] is view
    assert sent.said == [f"{YES} Daily chest spawning is now turned **off** for you."]
    cleared.invalidate_flag_cache.assert_called_once_with(GUILD, USER)
    assert drawn(game, "draw_settings")["rows"][0][1] is False
    saved = await helperFunctions.get_user_minigame_settings(game.pool, GUILD, USER)
    assert saved["chest_disabled"] is True
    sent = await press(game, view, "mora:toggle", choice="toggle_chest_spawn")
    assert sent.said == [f"{YES} Daily chest spawning is now turned **on** for you."]


async def test_pages_left_alone_keep_their_controls_switched_off_and_name_the_command(
    game, monkeypatch
):
    _, view = await open_mora(game)
    monkeypatch.setattr(mora, "LIFETIME", 0.05)
    sent = await press(game, view, "mora:domain")
    before = labels(view)
    await asyncio.sleep(0.2)
    assert view.closed and view.is_finished()
    assert list(sent.edits[-1]) == ["view"]  # the picture attached stays
    left = sent.edits[-1]["view"]
    assert pictures(left) == ["attachment://domain1.png"]
    assert notice(left) == []
    assert labels(left) == before
    controls = [
        item
        for item in left.walk_children()
        if isinstance(item, (Button, Select)) and not getattr(item, "url", None)
    ]
    assert any(isinstance(item, Select) for item in controls)
    assert len(controls) >= 6 and all(item.disabled for item in controls)
    assert len(list(left.walk_children())) <= 40
    late = await press(game, view, "mora:track")
    assert late.edits == [] and view.state == "domain"


def rows_of(game, state):
    """Gives the rows of the long list a state drew last, or nothing for a page that is no list."""
    return drawn(game, "draw_list")["rows"] if state in mora.LISTS else []


def payload(view):
    """Gives a message as Discord receives it."""
    return {"flags": 32768, "components": view.to_components()}


def count(parts):
    """Counts the components of a message, the nested ones too."""
    return sum(1 + count(part.get("components", [])) for part in parts)


async def test_every_page_fits_one_message_with_the_longest_real_data(
    game, monkeypatch
):
    game.me = await worst_case(game, monkeypatch)
    _, view = await open_mora(game)
    seen = []
    for state in ["graph", "domain", *(s for s in mora.PARENTS if s != "look")]:
        if state in mora.TABS:
            await press(game, view, f"mora:{state}")
        else:
            await press(game, view, f"mora:{mora.PARENTS[state]}")
            await press(game, view, "mora:sub", choice=state)
        assert view.state == state
        while find(view, "mora:prev") and not find(view, "mora:prev").disabled:
            await press(game, view, "mora:prev")
        for _ in range(view.pages):
            sent = payload(view)
            assert count(sent["components"]) <= 40
            assert len(json.dumps(sent)) < 6000
            assert len(pictures(view)) <= 2 and notice(view) == []
            parts = sent["components"][0]["components"]
            for part in parts:
                assert len(part.get("components", part.get("items"))) <= 5
            # Always the page buttons, then the links with the arrows, then the pages inside the page and what it does, each a menu.
            kinds = [
                [one["type"] for one in part["components"]]
                for part in parts
                if "components" in part
            ]
            assert kinds[0] == [2] * 5 and kinds[1] in ([2] * 2, [2] * 5)
            assert kinds[2:] in ([], [[3]], [[3], [3]])
            assert all(
                str(one["emoji"]["name"]) for one in parts[-len(kinds)]["components"]
            )
            for menu in view.walk_children():
                if isinstance(menu, Select):
                    assert len(menu.options) <= 25
                    assert all(len(o.label) <= 100 for o in menu.options)
                    assert all(len(o.description or "") <= 100 for o in menu.options)
                    if menu.custom_id in ("mora:sub", "mora:restore", "mora:toggle"):
                        assert all(o.emoji for o in menu.options)
            seen.append(
                (state, view.page, [r.get("name") for r in rows_of(game, state)])
            )
            if find(view, "mora:next") and not find(view, "mora:next").disabled:
                await press(game, view, "mora:next")
    assert len([page for state, page, _ in seen if state == "items"]) > 5
    # Every item, milestone and role of the worst case is on some page of its list.
    names = [name for _, _, page in seen for name in page if name]
    assert len([name for name in names if name.startswith("Milestone ")]) == 60
    assert len([name for name in names if name.startswith("@role1000")]) == 60 + 25
    # A streak of 99,999 days offers what one menu holds, the last choice asking for a number.
    await press(game, view, "mora:graph")
    options = find(view, "mora:restore").options
    assert len(options) == 25 and options[-1].value == mora.ANOTHER
    asked = await press(game, view, "mora:restore", choice=mora.ANOTHER)
    assert asked.modals[0].days.label == "Days to Restore (1 to 99999)"


async def test_pages_that_close_while_a_page_is_drawn_stay_closed(game, monkeypatch):
    _, view = await open_mora(game)

    async def slow(draw, look, data):
        view.closed = True
        return io.BytesIO(b"png")

    monkeypatch.setattr(mora, "render", slow)
    late = await press(game, view, "mora:graph")
    assert late.edits == []


def test_every_icon_is_set_in_one_place_and_falls_back_until_it_is_uploaded():
    """Every tab, page and switch has an emoji; one without an id shows its plain one, one with an id shows the uploaded one."""
    needed = set(mora.TABS) | {"balance", "restore", "another"}
    needed |= {state for states in mora.SUBS.values() for state in states} - {"home"}
    assert needed <= set(mora.EMOJIS) == set(mora.ICONS)
    names = [name for name, _, _ in mora.EMOJIS.values()]
    assert len(set(names)) == len(names)
    for name, uid, plain in mora.EMOJIS.values():
        assert 2 <= len(name) <= 32 and name.replace("_", "").isalnum()
        assert plain and (uid == 0 or uid > 10**17)
    for key, (name, uid, plain) in mora.EMOJIS.items():
        shown = mora.ICONS[key]
        assert shown == (discord.PartialEmoji(name=name, id=uid) if uid else plain)


def test_the_kingdom_page_is_named_as_its_tab():
    assert (
        mora.TABS["domain"] == mora.NAMES["domain"] == config.KINGDOM_NAME == "Kingdom"
    )


async def test_a_place_everywhere_comes_from_one_count_kept_for_a_while(game):
    await earn(game.pool, USER, 100)
    await earn(game.pool, 5, 300)
    assert await mora.standing(game.pool, "minigame_mora", "count", USER) == (100, 2)
    await earn(game.pool, USER, 500, when=1_700_000_001)
    with patch.object(mora, "count_everyone", wraps=mora.count_everyone) as count:
        again = await mora.standing(game.pool, "minigame_mora", "count", USER)
    assert again == (600, 1)  # the total is read now; the place needs no new count
    assert not count.called


async def test_an_old_count_is_given_at_once_and_made_again_behind(game):
    await earn(game.pool, USER, 100)
    await mora.standing(game.pool, "minigame_mora", "count", USER)
    await earn(game.pool, 5, 300)
    when, totals = mora.TOTALS["minigame_mora"]
    mora.TOTALS["minigame_mora"] = (when - mora.TOTALS_LAST - 1, totals)
    assert await mora.standing(game.pool, "minigame_mora", "count", USER) == (100, 1)
    await mora.COUNTING["minigame_mora"]
    assert await mora.standing(game.pool, "minigame_mora", "count", USER) == (100, 2)
    assert mora.COUNTING == {}


async def test_the_first_balance_uses_the_totals_read_with_the_look(game):
    await earn(game.pool, USER, 100)
    with patch.object(mora, "standings", wraps=mora.standings) as read:
        sent, view = await open_mora(game)
        assert read.call_count == 1
        await view.lay("home")
    assert read.call_count == 2  # a later Balance reads them again


def test_every_emoji_has_a_fallback_no_other_shares():
    shown = [fallback for _, _, fallback in mora.EMOJIS.values()]
    assert len(set(shown)) == len(shown)
    assert mora.NAMES["graph"] == "Stats" and mora.NAMES["switches"] == "Preferences"


async def test_two_presses_at_once_draw_one_page_after_the_other(game, monkeypatch):
    _, view = await open_mora(game)
    controls, inside, most = mora.MoraView.controls, [], []

    async def slow(self, pool):
        inside.append(1)
        most.append(len(inside))
        await asyncio.sleep(0.02)
        made = await controls(self, pool)
        inside.pop()
        return made

    monkeypatch.setattr(mora.MoraView, "controls", slow)
    first, second = await asyncio.gather(
        press(game, view, "mora:graph"), press(game, view, "mora:domain")
    )
    assert max(most) == 1
    assert len(first.edits) == len(second.edits) == 1
    assert len(view.children) == 1 and view.state == "domain"
    assert pictures(view) == ["attachment://domain1.png"]


async def test_a_total_of_any_number_kind_or_none_is_counted(game):
    from decimal import Decimal

    pool = MagicMock()
    pool.fetchval = AsyncMock(return_value=[None, Decimal(5), 7])
    assert list(await mora.count_everyone(pool, "minigame_mora", "count")) == [0, 5, 7]
    pool.fetchval = AsyncMock(return_value=None)  # nobody has an entry
    assert list(await mora.count_everyone(pool, "minigame_mora", "count")) == []
    statement = pool.fetchval.call_args.args[0]
    assert "COALESCE(count, 0)" in statement and "::bigint" in statement
    assert await mora.standing(game.pool, "minigame_mora", "count", USER) == (0, "N/A")


async def test_a_count_that_fails_is_logged_once_and_the_old_one_stays(game, caplog):
    await earn(game.pool, USER, 100)
    await mora.standing(game.pool, "minigame_mora", "count", USER)
    when, totals = mora.TOTALS["minigame_mora"]
    mora.TOTALS["minigame_mora"] = (when - mora.TOTALS_LAST - 1, totals)
    broken = MagicMock()
    broken.fetchrow = game.pool.fetchrow
    broken.fetchval = AsyncMock(side_effect=RuntimeError("down"))
    with caplog.at_level("ERROR"):
        assert await mora.standing(broken, "minigame_mora", "count", USER) == (100, 1)
        await asyncio.sleep(0.05)
    failed = [one for one in caplog.records if "Counting every" in one.getMessage()]
    assert len(failed) == 1 and failed[0].exc_info[0] is RuntimeError
    assert mora.COUNTING == {}


async def test_opening_the_pages_reads_two_things_at_a_time_at_most(game, monkeypatch):
    await earn(game.pool, USER, 100)
    reading, most = [], []

    def counted(read):
        async def one(*given, **named):
            reading.append(1)
            most.append(len(reading))
            try:
                await asyncio.sleep(0.01)
                return await read(*given, **named)
            finally:
                reading.pop()

        return one

    for name in ("get_cosmetics", "is_elite_active", "standing"):
        monkeypatch.setattr(mora, name, counted(getattr(mora, name)))
    await open_mora(game)
    assert len(most) == 6 and max(most) == mora.OPEN_READS == 2


async def test_a_members_entries_are_found_through_an_index_on_the_member(game):
    found = await game.pool.fetchval(
        "SELECT indexdef FROM pg_indexes WHERE indexname = 'idx_minigame_mora_uid'"
    )
    assert found.endswith("ON public.minigame_mora USING btree (uid)")


def test_a_group_cut_by_a_page_goes_on_under_its_own_heading():
    rows = [{"head": "Today"}, {"name": "a"}, {"head": "Roles"}]
    rows += [{"name": str(spot)} for spot in range(5)]
    first, second, third = mora.paged(rows, 4)
    assert first == rows[:3] + rows[3:4]
    assert second[0] == {"head": "Roles"} and len(second) == 4
    assert third == [{"head": "Roles"}, {"name": "4"}]
    # a page that starts on a heading gets no other one before it
    split = [{"head": "A"}, {"name": "a"}, {"head": "B"}, {"name": "b"}]
    assert mora.paged(split, 2) == [split[:2], split[2:]]
