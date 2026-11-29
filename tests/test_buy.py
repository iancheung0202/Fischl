"""The one purchase path: /buy, and what the Buy buttons of /shop call."""

import asyncio
import datetime
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord import app_commands

from commands.Events import buy, config, helperFunctions, quests, trackData
from commands.Events.games import common
from tests.pressing import lost, press
from utils import replies

GUILD = 10
USER = 555
MORA = config.CURRENCY_INFO["guild_mora"]["emoji"]
SIGILS = config.CURRENCY_INFO["guild_sigils"]["emoji"]


class Shop:
    """Stands in for the shop, balances and inventory; `calls` lists what was asked."""

    def __init__(self):
        self.items = []
        self.calls = []
        self.discount = 0
        self.balance = 10**6
        self.inventory = []
        self.history = []
        self.later = 0
        self.queries = []
        self.pays = True

    def add(self, name, cost=100, multiple=True, stock=-1, currency="guild_mora"):
        self.items.append([name, "about", cost, multiple, stock, currency, None, None])

    async def get_shop_items(self, pool, gid):
        return [list(item) for item in self.items]

    async def get_shop_item_by_name(self, pool, gid, name):
        return next((list(item) for item in self.items if item[0] == name), None)

    async def get_shop_discount(self, pool, gid, uid):
        return self.discount

    async def balance_of(self, pool, currency, uid, gid):
        self.calls.append(("balance", currency, uid, gid))
        return self.balance

    async def sell(
        self, pool, uid, gid, cid, name, description, cost, currency, at, grant=None
    ):
        """Stands in for the one transaction: what it would pay, lower and save, and nothing when it is undone."""
        item = next((item for item in self.items if item[0] == name), None)
        if item is None:
            return None, "gone"
        if item[4] == 0:
            return None, "sold"
        if not self.pays:
            return None, "short"
        if grant is not None and not await grant():
            return None, "role"
        self.calls.append(("pay", (uid, cost, cid, gid, currency)))
        if item[4] is not None and item[4] > 0:
            self.calls.append(("stock", name, item[4] - 1))
        self.calls.append(("item", (uid, gid, name, description, cost, at)))
        return at + self.later, None

    async def get_user_inventory(self, pool, uid, gid):
        return self.inventory

    async def process_pending_stock_edits(self, pool, gid):
        self.calls.append(("pending", gid))
        return 0

    async def update_quest(self, uid, gid, channel, progress, client):
        self.calls.append(("quest", progress))

    async def add_xp(self, uid, gid, xp, client):
        self.calls.append(("xp", xp))
        return 1, 5, 5 + xp

    async def check_tier_rewards(self, **kwargs):
        self.calls.append(("tiers", kwargs["old_xp"], kwargs["new_xp"]))
        return discord.Embed(title="free"), None

    def did(self, kind):
        return [call for call in self.calls if call[0] == kind]


class Conn:
    def __init__(self, shop):
        self.shop = shop

    async def fetch(self, query, *args):
        self.shop.queries.append((query, args))
        return self.shop.history

    async def execute(self, query, *args):
        self.shop.queries.append((query, args))
        self.shop.calls.append(("link", args))

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class TierView(discord.ui.View):
    def __init__(self, free, elite):
        super().__init__()
        self.embeds = (free, elite)


@pytest.fixture
def shop(monkeypatch):
    shop = Shop()
    for name in (
        "get_shop_items",
        "get_shop_item_by_name",
        "get_shop_discount",
        "get_user_inventory",
        "process_pending_stock_edits",
    ):
        monkeypatch.setattr(buy, name, getattr(shop, name))
    monkeypatch.setattr(buy, "balance", shop.balance_of)
    monkeypatch.setattr(buy, "sell_shop_item", shop.sell)
    monkeypatch.setattr(buy, "TierRewardsView", TierView)
    monkeypatch.setattr(quests, "update_quest", shop.update_quest)
    monkeypatch.setattr(common, "add_xp", shop.add_xp)
    monkeypatch.setattr(trackData, "check_tier_rewards", shop.check_tier_rewards)
    return shop


KNIGHT = SimpleNamespace(id=777, name="Knight", mention="<@&777>")


def member(shop=None, user_id=USER, guild_id=GUILD, age=0, pool=None, client=None, done=True):  # fmt: skip
    """A member's command or press, acknowledged unless `done` is off, in a server with one role."""
    it = press(user_id)
    if done:
        it.response.is_done.side_effect = None
        it.response.is_done.return_value = True
    it.user = MagicMock(id=user_id, roles=[], display_name="Bob")
    it.user.name = "bob"
    it.user.display_avatar.url = "http://avatar"
    it.user.add_roles = AsyncMock(side_effect=lambda role: it.user.roles.append(role))
    it.user.remove_roles = AsyncMock(
        side_effect=lambda role: it.user.roles.remove(role)
    )
    it.guild = MagicMock(id=guild_id)
    it.guild.name = "G"
    it.guild.get_role = {777: KNIGHT}.get
    it.guild.fetch_member = AsyncMock(side_effect=lambda uid: it.user)
    it.channel = SimpleNamespace(id=42)
    pool = pool or MagicMock(acquire=lambda: Conn(shop), execute=AsyncMock())
    it.client = client or SimpleNamespace(pool=pool)
    it.created_at = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(
        seconds=age
    )
    it.followup.send = AsyncMock(
        return_value=MagicMock(edit=AsyncMock(), jump_url="http://jump")
    )
    return it


async def purchase(shop, item, **kwargs):
    """Makes the purchase itself, without the question, and gives the interaction and the outcome."""
    it = member(shop, **kwargs)
    return it, await buy.purchase(it, item)


def notice(outcome):
    return outcome.embed.title, outcome.embed.description


# The command


def test_the_command_is_unchanged():
    command = buy.Buy.buy
    assert command.name == "buy"
    assert command.description == "Buy an item from the server shop"
    (option,) = command.parameters
    assert (option.name, option.description) == ("item", "The item you want to buy")
    assert option.required and option.type is discord.AppCommandOptionType.string
    assert option.autocomplete
    assert command.checks


def test_a_discount_strikes_the_old_price():
    assert buy.format_discounted_price(100, 100, 0) == f"{MORA} **100**"
    assert buy.format_discounted_price(100, 100, 10) == f"{MORA} **100**"
    assert (
        buy.format_discounted_price(1000, 900, 10, "guild_sigils")
        == f"{SIGILS} ~~**1,000**~~ ➜ **900** (-10%)"
    )


async def test_autocomplete_matches_item_and_role_names(shop):
    shop.add("Sword", 50)
    shop.add("777", 20, currency="guild_sigils")
    shop.add("888", 30)
    shop.add("_new_1700000000", 0)
    it = member(shop)
    found = await buy.purchase_autocomplete(it, "")
    assert [(choice.name, choice.value) for choice in found] == [
        ("Sword (50 Server Mora)", "Sword"),
        ("Role: Knight (20 Server Sigils)", "777"),
        ("Unknown Role (30 Server Mora)", "888"),
    ]
    found = await buy.purchase_autocomplete(it, "kni")
    assert [choice.value for choice in found] == ["777"]
    found = await buy.purchase_autocomplete(it, "SWO")
    assert [choice.value for choice in found] == ["Sword"]


async def test_autocomplete_gives_25_short_choices(shop):
    for number in range(30):
        shop.add(f"{number}-" + "x" * 150)
    found = await buy.purchase_autocomplete(member(shop), "")
    assert len(found) == 25
    assert all(len(choice.name) == 100 for choice in found)


async def test_buy_runs_the_checkout_privately(shop, monkeypatch):
    checkout = AsyncMock()
    monkeypatch.setattr(buy, "checkout", checkout)
    it = press()
    await buy.Buy.buy.callback(buy.Buy(SimpleNamespace()), it, "Sword")
    it.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
    checkout.assert_awaited_once_with(it, "Sword")


async def test_cooldown_and_other_errors_are_answered(shop, caplog):
    cog = buy.Buy(SimpleNamespace())
    it = press()
    it.command = SimpleNamespace(qualified_name="buy")
    await cog.buy_error(it, app_commands.CommandOnCooldown(None, 4.2))
    said = it.response.send_message.await_args
    assert said.args[0].startswith(f"{replies.NO} You can use this again <t:")
    assert said.kwargs == {"ephemeral": True}
    with caplog.at_level(logging.ERROR, logger="shared"):
        await cog.buy_error(it, RuntimeError("secret"))
    assert it.followup.send.await_args.args == (replies.WENT_WRONG,)
    assert "/buy failed" in caplog.text


async def test_buy_can_be_used_once_in_ten_seconds(shop):
    (check,) = buy.Buy.buy.checks
    it = member(shop, user_id=31337)
    assert await check(it)
    with pytest.raises(app_commands.CommandOnCooldown) as error:
        await check(it)
    assert 9.9 < error.value.retry_after <= 10
    assert await check(member(shop, user_id=31338))


def test_the_lock_is_kept_on_the_bot():
    bot = SimpleNamespace()
    lock = buy.purchase_lock(bot, GUILD)
    assert lock is buy.purchase_lock(bot, GUILD) is bot.purchase_locks[GUILD]
    assert buy.purchase_lock(bot, 999) is not lock
    assert buy.purchase_lock(SimpleNamespace(), GUILD) is not lock


# What stops a purchase


def test_what_stands_in_the_way_is_checked_in_order():
    holder = SimpleNamespace(roles=[KNIGHT])
    nobody = SimpleNamespace(roles=[])
    item = ["777", "", 100, False, 0, "guild_mora"]
    assert buy.blocker(item, KNIGHT, holder, {"777"}, 0, 100) == buy.HELD
    assert buy.blocker(item, KNIGHT, nobody, {"777"}, 0, 100) == buy.SOLD
    item[4] = 3
    assert buy.blocker(item, KNIGHT, nobody, {"777"}, 99, 100) == buy.SHORT
    assert buy.blocker(item, KNIGHT, nobody, {"777"}, 100, 100) == buy.OWNED
    assert buy.blocker(item, KNIGHT, nobody, set(), 100, 100) is None
    item[3] = True
    assert buy.blocker(item, KNIGHT, nobody, {"777"}, 100, 100) is None
    assert buy.blocker(["Sword", "", 100], None, nobody, set(), 100, 100) is None
    assert buy.blocker(item, None, nobody, set(), 100, 100) == buy.BROKEN
    assert buy.blocker(item, KNIGHT, nobody, set(), 100, None) == buy.BROKEN
    assert buy.blocker(item, KNIGHT, holder, set(), 100, None) == buy.HELD


@pytest.mark.parametrize(
    "stored, cost",
    [
        ("250", 250),
        (0, 0),
        (" 7 ", 7),
        (2**31 - 1, 2**31 - 1),
        (2**31, None),
        ("99999999999", None),
        (-1, None),
        ("free", None),
        (None, None),
    ],
)
def test_a_cost_is_a_number_the_inventory_can_keep(stored, cost):
    assert buy.cost_of(["Sword", "", stored]) == cost


def test_a_missing_stock_is_read_as_unlimited():
    assert buy.read_item(["Sword", "", 1, False, None])[4] == -1
    assert buy.read_item(["Sword", "", 1, False, 0])[4] == 0
    assert buy.read_item(None) is None and buy.read_item(["Sword"]) == ["Sword"]


async def test_a_purchase_gives_the_item_takes_payment_and_pays_xp(shop):
    shop.add("Sword", 995, stock=3)
    shop.discount = 10
    it, outcome = await purchase(shop, "Sword")
    assert outcome.bought
    embed = outcome.embed
    assert embed.title == f"{config.HAPPY_EMOTE} Purchase Complete"
    assert embed.description == (
        f"**Sword** for {MORA} **896**\n{config.REPLY_EMOTE} *Earned `8` XP from this purchase.*"
    )
    assert embed.color == discord.Color.green()
    assert (embed.author.name, embed.author.icon_url) == ("Bob", "http://avatar")
    assert str(USER) not in embed.description
    assert outcome.view.embeds[0].title == "free"
    kinds = [call[0] for call in shop.calls]
    assert kinds == [
        "pending",
        "balance",
        "pay",
        "stock",
        "item",
        "quest",
        "xp",
        "tiers",
    ]
    (item,) = shop.did("item")
    assert item[1][:5] == (USER, GUILD, "Sword", "about", 896)
    assert outcome.timestamp == item[1][5]
    assert shop.did("pay") == [("pay", (USER, 896, 42, GUILD, "guild_mora"))]
    assert shop.did("stock") == [("stock", "Sword", 2)]
    assert shop.did("quest") == [("quest", {"purchase_items": 1})]
    assert shop.did("xp") == [("xp", 8)]
    assert shop.did("tiers") == [("tiers", 5, 13)]


@pytest.mark.parametrize(
    "currency, xp",
    [
        ("guild_mora", 1),
        ("global_mora", 1),
        ("guild_sigils", 100000),
        ("global_sigils", 100000),
    ],
)
async def test_each_currency_is_checked_and_paid(shop, currency, xp):
    shop.add("Sword", 100, currency=currency)
    it, outcome = await purchase(shop, "Sword")
    assert outcome.bought
    assert shop.did("balance") == [("balance", currency, USER, GUILD)]
    assert shop.did("pay") == [("pay", (USER, 100, 42, GUILD, currency))]
    assert shop.did("xp") == [("xp", xp)]


async def test_an_unknown_currency_cannot_pay(shop):
    shop.add("Sword", 100, currency="gems")
    it, outcome = await purchase(shop, "Sword")
    assert not outcome.bought
    assert outcome.embed.title == f"{config.SHRUG_EMOTE} Not Enough {MORA}"
    assert not shop.did("item") and not shop.did("pay")
    assert await helperFunctions.sell_shop_item(
        None, 1, 2, 3, "Sword", "", 4, "gems", 5
    ) == (None, "short")


async def test_a_role_item_gives_the_role(shop):
    shop.add("777", 100)
    it, outcome = await purchase(shop, "777")
    assert outcome.bought
    it.user.add_roles.assert_awaited_once_with(KNIGHT)
    assert "**<@&777>** for" in outcome.embed.description


async def test_a_role_that_cannot_be_given_costs_nothing(shop):
    shop.add("777", 100)
    it = member(shop)
    it.user.add_roles = AsyncMock(
        side_effect=discord.Forbidden(MagicMock(status=403), "no")
    )
    outcome = await buy.purchase(it, "777")
    assert notice(outcome) == (
        "Role Not Given",
        "I couldn't give you the <@&777> role, so you were not charged. Ask an admin to move my role above it.",
    )
    assert not shop.did("item") and not shop.did("pay") and not shop.did("stock")


async def test_a_role_already_held_is_refused(shop):
    shop.add("777", 100)
    it = member(shop)
    it.user.roles.append(KNIGHT)
    for stocked in (True, False):
        outcome = await buy.purchase(it, "777")
        assert notice(outcome) == (
            f"{config.HMM_EMOTE} Already Owned",
            "You already have the <@&777> role. Unlike some titles, a role can only be bought **once**.",
        )
        shop.items.clear()
    assert not shop.did("item") and not shop.did("pay")


@pytest.mark.parametrize("name", ["Sword", "_new_1700000000"])
async def test_an_item_that_is_not_for_sale_is_refused(shop, name):
    shop.add("_new_1700000000", 0)
    it, outcome = await purchase(shop, name)
    assert notice(outcome) == (
        "Item Not Found",
        f"**{name}** isn't in this server's shop. Open `/shop` to see what is.",
    )
    assert outcome.embed.color == discord.Color.red()
    assert not shop.did("item") and not shop.did("pay")


async def test_an_item_out_of_stock_is_refused(shop):
    shop.add("Sword", 100, stock=0)
    it, outcome = await purchase(shop, "Sword")
    assert notice(outcome) == (
        f"{config.NO_STOCK_EMOTE} Out of Stock",
        "**Sword** is out of stock. Ask an admin to restock it.",
    )
    assert not shop.did("item") and not shop.did("pay")


async def test_too_little_balance_is_refused(shop):
    shop.add("777", 100)
    shop.balance = 99
    it, outcome = await purchase(shop, "777")
    assert notice(outcome) == (
        f"{config.SHRUG_EMOTE} Not Enough {MORA}",
        f"You don't have enough {MORA} for **<@&777>**. Check your balance with `/mora`.",
    )
    it.user.add_roles.assert_not_awaited()
    assert not shop.did("item") and not shop.did("pay")


@pytest.mark.parametrize("currency", list(config.CURRENCY_INFO))
async def test_an_exact_balance_is_enough(shop, currency):
    shop.add("Sword", 100, currency=currency)
    shop.balance = 100
    it, outcome = await purchase(shop, "Sword")
    assert outcome.bought


async def test_a_single_purchase_title_cannot_be_bought_twice(shop):
    shop.add("Sword", 100, multiple=False)
    shop.inventory = [("Sword", "", 100, GUILD, 1, False, None)]
    it, outcome = await purchase(shop, "Sword")
    assert notice(outcome) == (
        f"{config.HMM_EMOTE} Already Owned",
        "You already own **Sword**, and this title can only be bought once. If you think this is a mistake, contact a server admin.",
    )
    assert not shop.did("item") and not shop.did("pay")
    shop.items[0][3] = True
    it, outcome = await purchase(shop, "Sword")
    assert outcome.bought


async def test_a_bought_role_that_was_lost_is_given_back_for_free(shop):
    shop.add("777", 100, multiple=False)
    shop.inventory = [("777", "", 100, GUILD, 1, False, None)]
    it, outcome = await purchase(shop, "777")
    assert notice(outcome) == (
        f"{config.HMM_EMOTE} Already Owned",
        "You already bought <@&777>, so I gave you the role back at no cost.",
    )
    it.user.add_roles.assert_awaited_once_with(KNIGHT)
    assert not shop.did("item") and not shop.did("pay")


async def test_stock_is_only_lowered_when_limited(shop):
    shop.add("Sword", 100, stock=-1)
    await purchase(shop, "Sword")
    assert not shop.did("stock")
    shop.items[0][4] = 1
    await purchase(shop, "Sword")
    assert shop.did("stock") == [("stock", "Sword", 0)]


async def test_an_old_press_expires_without_a_charge(shop):
    shop.add("Sword", 100)
    it, outcome = await purchase(shop, "Sword", age=buy.EXPIRES_AFTER + 1)
    assert notice(outcome) == (
        "Purchase Expired",
        "Your purchase request timed out, so you were not charged. Please try again.",
    )
    assert shop.calls == []
    it, outcome = await purchase(shop, "Sword", age=buy.EXPIRES_AFTER - 5)
    assert outcome.bought


async def test_a_payment_that_fails_gives_nothing(shop):
    shop.add("777", 100, stock=4)
    shop.pays = False
    it, outcome = await purchase(shop, "777")
    assert not outcome.bought
    assert outcome.embed.title == f"{config.SHRUG_EMOTE} Not Enough {MORA}"
    it.user.add_roles.assert_not_awaited()
    assert it.user.roles == []
    assert not shop.did("item") and not shop.did("stock") and not shop.did("xp")


@pytest.mark.parametrize(
    "problem, title",
    [
        ("gone", "Item Not Found"),
        ("sold", f"{config.NO_STOCK_EMOTE} Out of Stock"),
        ("short", f"{config.SHRUG_EMOTE} Not Enough {MORA}"),
    ],
)
async def test_a_sale_the_database_turns_down_is_explained(
    shop, monkeypatch, problem, title
):
    shop.add("Sword", 100)
    monkeypatch.setattr(buy, "sell_shop_item", AsyncMock(return_value=(None, problem)))
    it, outcome = await purchase(shop, "Sword")
    assert not outcome.bought and outcome.embed.title == title
    assert not shop.did("xp") and not shop.did("quest")


async def test_a_purchase_stands_when_its_xp_fails(shop, monkeypatch, caplog):
    shop.add("Sword", 100, stock=2)
    monkeypatch.setattr(buy, "reward_purchase", AsyncMock(side_effect=RuntimeError()))
    with caplog.at_level(logging.ERROR, logger="fischl"):
        it, outcome = await purchase(shop, "Sword")
    assert outcome.bought and outcome.view is None
    assert outcome.embed.description == f"**Sword** for {MORA} **100**"
    assert shop.did("stock") == [("stock", "Sword", 1)]
    assert "A purchase was paid but its XP was not" in caplog.text


async def test_a_price_stored_as_text_is_read_as_a_number(shop):
    shop.add("Sword", "250")
    it, outcome = await purchase(shop, "Sword")
    assert shop.did("pay") == [("pay", (USER, 250, 42, GUILD, "guild_mora"))]
    assert shop.did("xp") == [("xp", 2)]


# The Xianyun rule


async def test_xianyun_limits_how_often_a_prize_is_bought(shop):
    shop.add("Welkin", 100)
    bought = int(datetime.datetime.now().timestamp()) - 1000
    shop.history = [
        {"title": "Welkin", "description": "A WELKIN moon", "timestamp": bought}
    ]
    it, outcome = await purchase(shop, "Welkin", guild_id=buy.XIANYUN)
    assert notice(outcome) == (
        "<:keksweat:1381225834110652497> Miss Xianyun wants to give someone else a chance!",
        f"You bought **Welkin** recently. You can buy it again <t:{buy.REBUY_WAIT + bought}:R>.",
    )
    assert not shop.did("item")
    when = datetime.datetime.fromtimestamp(bought)
    shop.history = [{"title": "Welkin", "description": "nitro", "timestamp": when}]
    it, outcome = await purchase(shop, "Welkin", guild_id=buy.XIANYUN)
    assert not outcome.bought
    it, outcome = await purchase(shop, "Welkin")
    assert outcome.bought


@pytest.mark.parametrize(
    "description, age", [("a sword", 1000), (None, 1000), ("pass", buy.REBUY_WAIT + 5)]
)
async def test_xianyun_allows_other_and_older_purchases(shop, description, age):
    shop.add("Welkin", 100)
    bought = int(datetime.datetime.now().timestamp()) - age
    shop.history = [
        {"title": "Welkin", "description": description, "timestamp": bought}
    ]
    it, outcome = await purchase(shop, "Welkin", guild_id=buy.XIANYUN)
    assert outcome.bought


@pytest.mark.parametrize("word", ["welkin", "pass", "voucher", "nitro"])
async def test_xianyun_limited_words(shop, word):
    assert word in buy.LIMITED_WORDS
    shop.history = [{"title": "x", "description": f"a {word}!", "timestamp": 2**40}]
    assert await buy.next_rebuy_time(member(shop), "x") == buy.REBUY_WAIT + 2**40


async def test_the_statements_sent_to_the_database(shop):
    shop.add("Welkin", 100)
    it = member(shop, guild_id=buy.XIANYUN)
    outcome = await buy.purchase(it, "Welkin")
    await buy.save_link(it, "http://jump", "Welkin", outcome.timestamp)
    assert shop.queries == [
        (
            "SELECT title, description, timestamp FROM minigame_inventory WHERE uid = $1 AND gid = $2 AND title = $3 ORDER BY timestamp DESC LIMIT 10",
            (USER, buy.XIANYUN, "Welkin"),
        ),
        (
            "UPDATE minigame_inventory SET link = $3 WHERE uid = $1 AND gid = $2 AND title = $4 AND timestamp = $5",
            (USER, buy.XIANYUN, "http://jump", "Welkin", outcome.timestamp),
        ),
    ]


async def test_a_failed_link_save_does_not_fail_the_purchase(shop, caplog):
    it = member(shop)
    it.client.pool.acquire = MagicMock(side_effect=RuntimeError("down"))
    with caplog.at_level(logging.ERROR, logger="fischl"):
        await buy.save_link(it, "http://jump", "Sword", 5)
    assert "Could not save the link of a purchase" in caplog.text


# One question, one result


async def answered(it, yes=True, by=USER):
    """Waits for the question, presses Buy Item or Cancel, and gives the press and the view."""
    for _ in range(100):
        if it.followup.send.await_count:
            break
        await asyncio.sleep(0)
    view = it.followup.send.await_args.kwargs["view"]
    pressed = member(user_id=by, client=it.client, done=False)
    pressed.user = it.user if by == it.user.id else pressed.user
    if await view.interaction_check(pressed):
        await (view.yes if yes else view.no).callback(pressed)
    return pressed, view


async def test_the_question_names_the_price_and_what_is_left(shop):
    shop.add("777", 1000)
    shop.discount, shop.balance = 10, 5000
    it = member(shop)
    task = asyncio.create_task(buy.checkout(it, "777"))
    pressed, view = await answered(it, yes=False)
    assert await task is False
    asked = it.followup.send.await_args.kwargs
    assert asked["ephemeral"] is True and asked["wait"] is True
    embed = asked["embed"]
    assert embed.title == f"{config.THINK_EMOTE} Confirm Purchase"
    assert embed.description == "**<@&777>**\nabout"
    assert [(one.name, one.value, one.inline) for one in embed.fields] == [
        ("Price", f"{MORA} ~~**1,000**~~ ➜ **900** (-10%)", True),
        ("Balance After", f"{MORA} **4,100**", True),
    ]
    assert embed.footer.text == "A purchase can't be undone."
    buttons = [(one.label, one.style) for one in view.children]
    assert buttons == [
        ("Buy Item", discord.ButtonStyle.success),
        ("Cancel", discord.ButtonStyle.secondary),
    ]
    pressed.response.edit_message.assert_awaited_once_with(
        content=replies.CANCELLED, embed=None, view=None
    )
    assert not shop.did("item") and not shop.did("pay")


async def test_only_the_buyer_can_answer_the_question(shop):
    shop.add("Sword", 100)
    it = member(shop)
    task = asyncio.create_task(buy.checkout(it, "Sword"))
    other, view = await answered(it, by=USER + 1)
    other.response.send_message.assert_awaited_once_with(
        replies.NOT_YOURS, ephemeral=True
    )
    assert not task.done()
    await answered(it, yes=False)
    assert await task is False


async def test_a_question_left_alone_keeps_its_buttons_turned_off(shop, monkeypatch):
    shop.add("Sword", 100)
    it = member(shop)
    task = asyncio.create_task(buy.checkout(it, "Sword"))
    for _ in range(20):
        await asyncio.sleep(0)
    view = it.followup.send.await_args.kwargs["view"]
    view.stop()
    assert await task is False
    it.followup.send.return_value.edit.assert_awaited_once_with(
        content=buy.UNANSWERED, view=view
    )
    assert [(one.label, one.disabled) for one in view.children] == [
        ("Buy Item", True),
        ("Cancel", True),
    ]
    assert not shop.did("item")


async def test_what_cannot_be_bought_is_refused_before_the_question(shop):
    shop.add("Sword", 100, stock=0)
    it = member(shop)
    assert await buy.checkout(it, "Sword") is False
    sent = it.followup.send.await_args
    assert sent.kwargs["ephemeral"] is True and "view" not in sent.kwargs
    assert sent.kwargs["embed"].title == f"{config.NO_STOCK_EMOTE} Out of Stock"
    assert not shop.did("pending")


async def test_buying_posts_one_public_receipt_and_keeps_its_link(shop, capsys):
    shop.add("Sword", 100, stock=1)
    it = member(shop)
    task = asyncio.create_task(buy.checkout(it, "Sword"))
    pressed, view = await answered(it)
    assert await task is True
    pressed.response.edit_message.assert_awaited_once_with(view=None)
    pressed.delete_original_response.assert_awaited_once_with()
    pressed.edit_original_response.assert_not_awaited()
    (receipt,) = pressed.followup.send.await_args_list
    assert set(receipt.kwargs) == {"embed", "wait", "view"}
    assert receipt.kwargs["embed"].title == f"{config.HAPPY_EMOTE} Purchase Complete"
    assert isinstance(receipt.kwargs["view"], TierView)
    assert it.followup.send.await_count == 1
    (link,) = shop.did("link")
    assert link[1][:4] == (USER, GUILD, "http://jump", "Sword")
    assert capsys.readouterr().out == (
        f"bob ({USER}) bought Sword in G ({GUILD}) → http://jump\n"
    )
    assert len(shop.did("pay")) == 1 and len(shop.did("item")) == 1


async def test_a_refusal_after_the_question_replaces_it(shop):
    shop.add("Sword", 100, stock=1)
    it = member(shop)
    task = asyncio.create_task(buy.checkout(it, "Sword"))
    for _ in range(20):
        await asyncio.sleep(0)
    shop.items[0][4] = 0
    pressed, view = await answered(it)
    assert await task is False
    edit = pressed.edit_original_response.await_args.kwargs
    assert edit["view"] is None
    assert edit["embed"].title == f"{config.NO_STOCK_EMOTE} Out of Stock"
    pressed.followup.send.assert_not_awaited()
    assert not shop.did("pay")


async def test_a_purchase_that_breaks_apologises_on_the_question(shop, monkeypatch, caplog):  # fmt: skip
    shop.add("Sword", 100)
    monkeypatch.setattr(buy, "purchase", AsyncMock(side_effect=RuntimeError("secret")))
    it = member(shop)
    task = asyncio.create_task(buy.checkout(it, "Sword"))
    pressed, view = await answered(it)
    with caplog.at_level(logging.ERROR, logger="fischl"):
        assert await task is False
    pressed.edit_original_response.assert_awaited_once_with(
        content=buy.NOT_CHARGED, embed=None, view=None
    )
    assert buy.NOT_CHARGED == (
        f"{replies.NO} Something went wrong on our side, so your purchase didn't go through and "
        f"you were not charged. Please try again; if it keeps happening, tell us in the [support server]({replies.SUPPORT})."
    )
    assert not buy.purchase_lock(it.client, GUILD).locked()


async def test_a_receipt_that_cannot_be_posted_is_logged(shop, caplog):
    shop.add("Sword", 100)
    it = member(shop)
    outcome = await buy.purchase(it, "Sword")
    it.followup.send = AsyncMock(side_effect=lost())
    it.edit_original_response = AsyncMock(side_effect=lost())
    with caplog.at_level(logging.ERROR, logger="fischl"):
        await buy.announce(it, "Sword", outcome)
    assert "Could not post the receipt" in caplog.text
    assert not shop.did("link")


async def test_purchases_wait_their_turn(shop, monkeypatch):
    shop.add("Sword", 100)
    order = []

    async def slow(pressed, name):
        order.append(("start", pressed.user.id))
        await asyncio.sleep(0.01)
        order.append(("end", pressed.user.id))
        return buy.refusal("x", "y")

    monkeypatch.setattr(buy, "purchase", slow)
    client = SimpleNamespace(pool=MagicMock(acquire=lambda: Conn(shop)))
    first, second = (member(shop, user_id=uid, client=client) for uid in (1, 2))
    tasks = [asyncio.create_task(buy.checkout(it, "Sword")) for it in (first, second)]
    await answered(first, by=1)
    await answered(second, by=2)
    await asyncio.gather(*tasks)
    assert [step for step, _ in order] == ["start", "end", "start", "end"]


# Against a real database: money, stock and two presses at once


async def stocked(pool, monkeypatch, **item):
    """Creates the tables and one shop item; gives the bot the purchases are made on."""
    await helperFunctions.create_tables(pool)
    monkeypatch.setattr(buy, "reward_purchase", AsyncMock(return_value=None))
    values = {"cost": "100", "multiple": True, "stock": -1, "currency": "guild_mora"}
    values.update(item)
    await helperFunctions.add_shop_item(pool, GUILD, "Sword", "about", *values.values())
    return SimpleNamespace(pool=pool)


async def pay_in(pool, uid, amount, gid=GUILD):
    await pool.execute(helperFunctions.MORA_ENTRY, uid, gid, 1, 1, amount)


async def locked_purchase(it, name="Sword"):
    async with buy.purchase_lock(it.client, GUILD):
        return await buy.purchase(it, name)


async def state(pool, uid=USER):
    """Gives the member's balance here, their items and the stock of the item."""
    return (
        await helperFunctions.get_guild_mora(pool, uid, GUILD),
        [
            tuple(row)
            for row in await pool.fetch(
                "SELECT title, description, cost, pinned, link FROM minigame_inventory WHERE uid = $1 ORDER BY timestamp",
                uid,
            )
        ],
        await pool.fetchval("SELECT stock FROM minigame_rewards WHERE name = 'Sword'"),
    )


async def test_a_purchase_writes_what_it_always_wrote(pool, monkeypatch):
    bot = await stocked(pool, monkeypatch, cost="995", stock=5)
    await pay_in(pool, USER, 1000)
    await helperFunctions.set_progression(pool, GUILD, USER, "shop_discount", 10)
    it = member(pool=pool, client=bot)
    outcome = await locked_purchase(it)
    assert outcome.bought
    assert await state(pool) == (104, [("Sword", "about", 896, False, None)], 4)
    await buy.save_link(it, "http://jump", "Sword", outcome.timestamp)
    assert (await state(pool))[1] == [("Sword", "about", 896, False, "http://jump")]
    spent = await pool.fetch(
        "SELECT gid, cid, count FROM minigame_mora WHERE uid = $1 AND count < 0", USER
    )
    assert [tuple(row) for row in spent] == [(GUILD, 42, -896)]


async def test_two_presses_at_once_charge_once_when_money_is_for_one(pool, monkeypatch):  # fmt: skip
    bot = await stocked(pool, monkeypatch)
    await pay_in(pool, USER, 150)
    presses = [member(pool=pool, client=bot) for _ in range(5)]
    outcomes = await asyncio.gather(*(locked_purchase(it) for it in presses))
    assert sorted(outcome.bought for outcome in outcomes) == [False] * 4 + [True]
    assert await state(pool) == (50, [("Sword", "about", 100, False, None)], -1)


async def test_two_presses_at_once_never_oversell(pool, monkeypatch):
    bot = await stocked(pool, monkeypatch, stock=2)
    buyers = range(1, 7)
    for uid in buyers:
        await pay_in(pool, uid, 500)
    presses = [member(user_id=uid, pool=pool, client=bot) for uid in buyers]
    outcomes = await asyncio.gather(*(locked_purchase(it) for it in presses))
    assert sum(outcome.bought for outcome in outcomes) == 2
    refused = {o.embed.title for o in outcomes if not o.bought}
    assert refused == {f"{config.NO_STOCK_EMOTE} Out of Stock"}
    states = [await state(pool, uid) for uid in buyers]
    assert sorted(balance for balance, _, _ in states) == [400, 400, 500, 500, 500, 500]
    assert sum(len(items) for _, items, _ in states) == 2
    assert states[0][2] == 0


async def test_a_single_purchase_title_bought_twice_at_once_is_charged_once(pool, monkeypatch):  # fmt: skip
    bot = await stocked(pool, monkeypatch, multiple=False)
    await pay_in(pool, USER, 1000)
    presses = [member(pool=pool, client=bot) for _ in range(4)]
    outcomes = await asyncio.gather(*(locked_purchase(it) for it in presses))
    assert sum(outcome.bought for outcome in outcomes) == 1
    assert await state(pool) == (900, [("Sword", "about", 100, False, None)], -1)


async def test_the_whole_checkout_twice_at_once_charges_once(pool, monkeypatch):
    bot = await stocked(pool, monkeypatch, stock=1)
    await pay_in(pool, USER, 1000)
    first, second = member(pool=pool, client=bot), member(pool=pool, client=bot)
    tasks = [asyncio.create_task(buy.checkout(it, "Sword")) for it in (first, second)]
    for it in (first, second):
        for _ in range(200):
            if it.followup.send.await_count:
                break
            await asyncio.sleep(0.01)
    pressed = [(await answered(it))[0] for it in (first, second)]
    assert sorted(await asyncio.gather(*tasks)) == [False, True]
    assert await state(pool) == (
        900,
        [("Sword", "about", 100, False, "http://jump")],
        0,
    )
    assert sum(one.followup.send.await_count for one in pressed) == 1


async def test_money_spent_elsewhere_in_between_leaves_nothing_behind(pool, monkeypatch):  # fmt: skip
    bot = await stocked(pool, monkeypatch, stock=3)
    await pay_in(pool, USER, 100)
    seen = buy.funds_of

    async def then_spent(*args):
        funds = await seen(*args)
        await helperFunctions.subtractGuildMora(pool, USER, 60, 1, GUILD)
        return funds

    monkeypatch.setattr(buy, "funds_of", then_spent)
    outcome = await locked_purchase(member(pool=pool, client=bot))
    assert not outcome.bought
    assert outcome.embed.title == f"{config.SHRUG_EMOTE} Not Enough {MORA}"
    assert await state(pool) == (40, [], 3)


async def test_a_due_stock_change_is_applied_before_the_purchase(pool, monkeypatch):
    bot = await stocked(pool, monkeypatch, stock=0)
    await pay_in(pool, USER, 100)
    await helperFunctions.add_pending_edit(pool, GUILD, "Sword", "+2", 1)
    outcome = await locked_purchase(member(pool=pool, client=bot))
    assert outcome.bought
    assert (await state(pool))[2] == 1


async def test_two_items_in_one_second_are_both_kept(pool):
    await helperFunctions.create_tables(pool)
    for title in ("first", "second", "third"):
        await helperFunctions.add_inventory_item(pool, 1, 2, title, "", 0, 100)
    rows = await pool.fetch(
        "SELECT title, timestamp FROM minigame_inventory ORDER BY timestamp"
    )
    assert [tuple(row) for row in rows] == [
        ("first", 100),
        ("second", 101),
        ("third", 102),
    ]
    assert await helperFunctions.add_inventory_item(pool, 1, 2, "x", "", 0, 100) == 103
    assert await helperFunctions.add_inventory_item(pool, 1, 3, "x", "", 0, 100) == 100


async def test_item_is_refused_after_ten_in_one_second(pool, monkeypatch):
    await helperFunctions.create_tables(pool)
    monkeypatch.setattr(helperFunctions, "SAME_SECOND_ITEMS", 2)
    for title in ("first", "second"):
        await helperFunctions.add_inventory_item(pool, 1, 2, title, "", 0, 100)
    with pytest.raises(helperFunctions.asyncpg.UniqueViolationError):
        await helperFunctions.add_inventory_item(pool, 1, 2, "third", "", 0, 100)


# What a failure midway, a missing stock and a stuck Discord call do to a purchase


async def role_item(pool, monkeypatch, **item):
    """Creates a shop whose one item is the role 777."""
    bot = await stocked(pool, monkeypatch, **item)
    await pool.execute("UPDATE minigame_rewards SET name = '777'")
    return bot


async def held(pool, uid=USER):
    rows = await pool.fetch("SELECT title FROM minigame_inventory WHERE uid = $1", uid)
    return [row["title"] for row in rows]


async def state_of_role_item(pool):
    """Gives the balance, the items and the stock as another connection sees them."""
    balance = await helperFunctions.get_guild_mora(pool, USER, GUILD)
    return balance, await held(pool), await stock_of(pool)


async def stock_of(pool):
    return await pool.fetchval("SELECT stock FROM minigame_rewards")


async def test_a_payment_that_raises_gives_nothing_for_free(pool, monkeypatch):
    bot = await role_item(pool, monkeypatch, stock=3)
    await pay_in(pool, USER, 1000)
    monkeypatch.setattr(
        helperFunctions, "take", AsyncMock(side_effect=OSError("connection lost"))
    )
    it = member(pool=pool, client=bot)
    with pytest.raises(OSError):
        await locked_purchase(it, "777")
    assert await helperFunctions.get_guild_mora(pool, USER, GUILD) == 1000
    assert (await held(pool), it.user.roles, await stock_of(pool)) == ([], [], 3)
    it.user.remove_roles.assert_awaited_once_with(KNIGHT)


async def test_an_item_that_cannot_be_stored_is_not_charged(pool, monkeypatch):
    bot = await role_item(pool, monkeypatch, stock=3)
    await pay_in(pool, USER, 1000)
    monkeypatch.setattr(
        helperFunctions,
        "save_bought_item",
        AsyncMock(side_effect=OSError("connection lost")),
    )
    it = member(pool=pool, client=bot)
    with pytest.raises(OSError):
        await locked_purchase(it, "777")
    assert await helperFunctions.get_guild_mora(pool, USER, GUILD) == 1000
    assert (await held(pool), it.user.roles, await stock_of(pool)) == ([], [], 3)


async def test_a_purchase_cancelled_midway_gives_nothing_for_free(pool, monkeypatch):
    bot = await stocked(pool, monkeypatch, stock=3)
    await pay_in(pool, USER, 1000)
    reached = asyncio.Event()

    async def hang(*args):
        reached.set()
        await asyncio.sleep(60)

    monkeypatch.setattr(helperFunctions, "save_bought_item", hang)
    it = member(pool=pool, client=bot)
    task = asyncio.create_task(locked_purchase(it))
    await reached.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not buy.purchase_lock(bot, GUILD).locked()
    assert await state(pool) == (1000, [], 3)


async def test_a_role_cancelled_while_it_is_given_is_taken_back(pool, monkeypatch):
    bot = await role_item(pool, monkeypatch)
    await pay_in(pool, USER, 1000)
    reached = asyncio.Event()
    it = member(pool=pool, client=bot)

    async def given_then_stuck(role):
        it.user.roles.append(role)
        reached.set()
        await asyncio.sleep(60)

    it.user.add_roles = given_then_stuck
    task = asyncio.create_task(locked_purchase(it, "777"))
    await reached.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await helperFunctions.get_guild_mora(pool, USER, GUILD) == 1000
    assert (await held(pool), it.user.roles) == ([], [])


async def test_a_role_discord_refuses_undoes_the_whole_sale(pool, monkeypatch):
    bot = await role_item(pool, monkeypatch, stock=3)
    await pay_in(pool, USER, 1000)
    it = member(pool=pool, client=bot)
    it.user.add_roles = AsyncMock(side_effect=lost())
    outcome = await locked_purchase(it, "777")
    assert not outcome.bought and outcome.embed.title == "Role Not Given"
    assert await helperFunctions.get_guild_mora(pool, USER, GUILD) == 1000
    assert (await held(pool), it.user.roles, await stock_of(pool)) == ([], [], 3)


async def test_a_role_that_takes_too_long_undoes_the_whole_sale(pool, monkeypatch):
    bot = await role_item(pool, monkeypatch, stock=3)
    await pay_in(pool, USER, 1000)
    monkeypatch.setattr(buy, "ROLE_WAIT", 0.05)
    it = member(pool=pool, client=bot)

    async def given_then_stuck(role):
        it.user.roles.append(role)
        await asyncio.sleep(60)

    it.user.add_roles = given_then_stuck
    with pytest.raises(asyncio.TimeoutError):
        await locked_purchase(it, "777")
    assert await helperFunctions.get_guild_mora(pool, USER, GUILD) == 1000
    assert (await held(pool), it.user.roles, await stock_of(pool)) == ([], [], 3)


async def test_a_role_is_given_before_anything_is_written(pool, monkeypatch):
    bot = await role_item(pool, monkeypatch, stock=3)
    await pay_in(pool, USER, 1000)
    it = member(pool=pool, client=bot)
    saved = helperFunctions.save_bought_item
    order = []

    async def save(*args):
        order.append("item")
        return await saved(*args)

    async def give(role):
        order.append("role")
        assert await state_of_role_item(pool) == (1000, [], 3)
        it.user.roles.append(role)

    monkeypatch.setattr(helperFunctions, "save_bought_item", save)
    it.user.add_roles = give
    outcome = await locked_purchase(it, "777")
    assert outcome.bought and order == ["role", "item"]
    assert await helperFunctions.get_guild_mora(pool, USER, GUILD) == 900
    assert (await held(pool), it.user.roles, await stock_of(pool)) == (
        ["777"],
        [KNIGHT],
        2,
    )


@pytest.mark.parametrize("cost", ["2147483648", "99999999999", "-5", "free"])
async def test_a_cost_that_cannot_be_charged_is_refused_before_anything(
    pool, monkeypatch, cost
):
    bot = await role_item(pool, monkeypatch, cost=cost)
    await pay_in(pool, USER, 1000)
    it = member(pool=pool, client=bot)
    task = asyncio.create_task(buy.checkout(it, "777"))
    assert await task is False
    refused = it.followup.send.await_args.kwargs
    assert "view" not in refused and refused["embed"].title == "Item Not Available"
    assert "price I can't charge" in refused["embed"].description
    outcome = await locked_purchase(it, "777")
    assert not outcome.bought and outcome.embed.title == "Item Not Available"
    assert (await held(pool), it.user.roles) == ([], [])
    assert await helperFunctions.get_guild_mora(pool, USER, GUILD) == 1000
    it.user.add_roles.assert_not_awaited()


async def test_an_item_whose_role_is_gone_is_refused_before_the_question(
    pool, monkeypatch
):
    bot = await stocked(pool, monkeypatch)
    await pool.execute("UPDATE minigame_rewards SET name = '888'")
    await pay_in(pool, USER, 1000)
    it = member(pool=pool, client=bot)
    assert await buy.checkout(it, "888") is False
    refused = it.followup.send.await_args.kwargs
    assert "view" not in refused and notice(SimpleNamespace(**refused)) == (
        "Item Not Available",
        "The role this item gives no longer exists, so it can't be bought. Ask an admin to fix it in `/shop`.",
    )
    outcome = await locked_purchase(it, "888")
    assert not outcome.bought and outcome.embed.title == "Item Not Available"
    assert await helperFunctions.get_guild_mora(pool, USER, GUILD) == 1000
    assert await held(pool) == []


async def test_a_paid_purchase_is_reported_when_what_follows_fails(
    pool, monkeypatch, caplog
):
    bot = await stocked(pool, monkeypatch, stock=3)
    await pay_in(pool, USER, 1000)
    monkeypatch.setattr(buy, "reward_purchase", AsyncMock(side_effect=OSError("lost")))
    monkeypatch.setattr(buy, "save_link", AsyncMock(side_effect=OSError("lost")))
    it = member(pool=pool, client=bot)
    task = asyncio.create_task(buy.checkout(it, "Sword"))
    for _ in range(200):
        if it.followup.send.await_count:
            break
        await asyncio.sleep(0.01)
    pressed, _ = await answered(it)
    with caplog.at_level(logging.ERROR, logger="fischl"):
        assert await task is True
    assert await state(pool) == (900, [("Sword", "about", 100, False, None)], 2)
    receipt = pressed.followup.send.await_args.kwargs["embed"]
    assert receipt.title == f"{config.HAPPY_EMOTE} Purchase Complete"
    said = pressed.edit_original_response.await_args
    assert said is None or said.kwargs.get("content") != replies.WENT_WRONG
    assert "A purchase was made but not announced" in caplog.text


async def test_an_old_row_with_no_stock_value_can_be_bought(pool, monkeypatch):
    bot = await stocked(pool, monkeypatch)
    await pool.execute("UPDATE minigame_rewards SET stock = NULL")
    await pay_in(pool, USER, 1000)
    it = member(pool=pool, client=bot)
    outcome = await locked_purchase(it)
    assert outcome.bought
    assert await state(pool) == (900, [("Sword", "about", 100, False, None)], None)


async def test_a_restock_during_a_purchase_is_not_overwritten(pool, monkeypatch):
    bot = await stocked(pool, monkeypatch, stock=1)
    await pay_in(pool, USER, 1000)
    reviewed = buy.review

    async def then_restocked(*args):
        result = await reviewed(*args)
        await helperFunctions.update_shop_item_stock_by_name(pool, GUILD, "Sword", 50)
        return result

    monkeypatch.setattr(buy, "review", then_restocked)
    outcome = await locked_purchase(member(pool=pool, client=bot))
    assert outcome.bought
    assert await state(pool) == (900, [("Sword", "about", 100, False, None)], 49)


async def test_stock_emptied_after_the_check_sells_nothing(pool, monkeypatch):
    bot = await stocked(pool, monkeypatch, stock=1)
    await pay_in(pool, USER, 1000)
    reviewed = buy.review

    async def then_emptied(*args):
        result = await reviewed(*args)
        await helperFunctions.update_shop_item_stock_by_name(pool, GUILD, "Sword", 0)
        return result

    monkeypatch.setattr(buy, "review", then_emptied)
    outcome = await locked_purchase(member(pool=pool, client=bot))
    assert not outcome.bought
    assert outcome.embed.title == f"{config.NO_STOCK_EMOTE} Out of Stock"
    assert await state(pool) == (1000, [], 0)


async def test_an_item_removed_after_the_check_sells_nothing(pool, monkeypatch):
    bot = await stocked(pool, monkeypatch)
    await pay_in(pool, USER, 1000)
    reviewed = buy.review

    async def then_removed(*args):
        result = await reviewed(*args)
        await helperFunctions.remove_shop_item_by_name(pool, GUILD, "Sword")
        return result

    monkeypatch.setattr(buy, "review", then_removed)
    outcome = await locked_purchase(member(pool=pool, client=bot))
    assert not outcome.bought and outcome.embed.title == "Item Not Found"
    assert await helperFunctions.get_guild_mora(pool, USER, GUILD) == 1000
    assert await held(pool) == []


@pytest.mark.parametrize(
    "currency, here, elsewhere, bought, left",
    [
        ("guild_mora", 60, 500, False, (60, 500)),
        ("global_mora", 60, 500, True, (0, 460)),
        ("guild_sigils", 60, 500, False, (60, 500)),
        ("global_sigils", 60, 500, True, (0, 460)),
        ("guild_sigils", 100, 0, True, (0, 0)),
    ],
)
async def test_each_currency_is_taken_from_where_it_always_was(
    pool, monkeypatch, currency, here, elsewhere, bought, left
):
    bot = await stocked(pool, monkeypatch, currency=currency)
    sigils = currency.endswith("sigils")
    for gid, amount in ((GUILD, here), (999, elsewhere)):
        if sigils:
            await helperFunctions.add_sigils(pool, USER, gid, amount)
        else:
            await pay_in(pool, USER, amount, gid=gid)
    outcome = await locked_purchase(member(pool=pool, client=bot))
    assert outcome.bought is bought
    assert len(await held(pool)) == int(bought)
    kind = "guild_sigils" if sigils else "guild_mora"
    now = tuple(
        [await helperFunctions.balance(pool, kind, USER, gid) for gid in (GUILD, 999)]
    )
    assert now == left


async def test_two_servers_selling_for_one_shared_wallet_charge_once(pool, monkeypatch):
    bot = await stocked(pool, monkeypatch, currency="global_mora")
    await helperFunctions.add_shop_item(
        pool, 999, "Sword", "about", "100", True, -1, "global_mora"
    )
    await pay_in(pool, USER, 150)
    here = member(pool=pool, client=bot)
    there = member(guild_id=999, pool=pool, client=bot)

    async def buy_in(it):
        async with buy.purchase_lock(bot, it.guild.id):
            return await buy.purchase(it, "Sword")

    outcomes = await asyncio.gather(buy_in(here), buy_in(there))
    assert sorted(outcome.bought for outcome in outcomes) == [False, True]
    assert await helperFunctions.get_total_mora(pool, USER) == 50
    assert len(await held(pool)) == 1


async def test_a_stuck_role_call_in_one_server_does_not_stop_another(pool, monkeypatch):
    from commands.Events import shop

    bot = await role_item(pool, monkeypatch)
    await helperFunctions.add_shop_item(
        pool, 999, "Sword", "about", "100", True, -1, "guild_mora"
    )
    await pay_in(pool, USER, 1000)
    await pay_in(pool, 2, 1000, gid=999)
    reached = asyncio.Event()
    it = member(pool=pool, client=bot)

    async def stuck(role):
        reached.set()
        await asyncio.sleep(60)

    it.user.add_roles = stuck
    task = asyncio.create_task(locked_purchase(it, "777"))
    await reached.wait()
    elsewhere = member(guild_id=999, user_id=2, pool=pool, client=bot)
    try:
        await asyncio.wait_for(shop.settle_stock(elsewhere), timeout=2)
        async with buy.purchase_lock(bot, 999):
            outcome = await asyncio.wait_for(buy.purchase(elsewhere, "Sword"), 2)
        assert outcome.bought
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert await helperFunctions.get_guild_mora(pool, USER, GUILD) == 1000


async def test_the_receipt_is_posted_before_the_question_is_removed(shop):
    shop.add("Sword", 100)
    it = member(shop)
    outcome = await buy.purchase(it, "Sword")
    order = []
    sent = MagicMock(jump_url="http://jump")
    it.followup.send = AsyncMock(side_effect=lambda **_: order.append("send") or sent)
    it.delete_original_response = AsyncMock(side_effect=lambda: order.append("delete"))
    await buy.announce(it, "Sword", outcome)
    assert order == ["send", "delete"]
    it.edit_original_response.assert_not_awaited()
    assert len(shop.did("link")) == 1


async def test_a_buyer_whose_receipt_cannot_be_posted_is_told_privately(shop):
    shop.add("Sword", 100)
    it = member(shop)
    outcome = await buy.purchase(it, "Sword")
    it.followup.send = AsyncMock(side_effect=lost())
    await buy.announce(it, "Sword", outcome)
    it.delete_original_response.assert_not_awaited()
    it.edit_original_response.assert_awaited_once_with(
        content=f"{replies.YES} Your purchase went through. I couldn't post the receipt in this channel, so here it is.",
        embed=outcome.embed,
        view=None,
    )
    assert not shop.did("link")


def snapshots(pool, bot, count):
    """Gives presses by one member that each carry the roles they had when pressed, in a server that knows the roles they have now."""
    now = []
    presses = [member(pool=pool, client=bot) for _ in range(count)]

    def fresh(uid):
        current = MagicMock(id=uid, roles=list(now), display_name="Bob")
        current.display_avatar.url = "http://avatar"
        current.add_roles = presses[0].user.add_roles
        current.remove_roles = AsyncMock(side_effect=now.remove)
        return current

    for it in presses:
        it.guild.fetch_member = AsyncMock(side_effect=fresh)
    return presses, now


async def test_a_repeatable_role_confirmed_twice_at_once_is_charged_once(
    pool, monkeypatch
):
    bot = await role_item(pool, monkeypatch, multiple=True, stock=5)
    await pay_in(pool, USER, 1000)
    presses, now = snapshots(pool, bot, 2)
    grants = []

    async def slow(role):
        grants.append(role)
        await asyncio.sleep(0.2)
        now.append(role)

    presses[0].user.add_roles = slow
    tasks = [asyncio.create_task(buy.checkout(it, "777")) for it in presses]
    for it in presses:
        for _ in range(200):
            if it.followup.send.await_count:
                break
            await asyncio.sleep(0.01)
    pressed = []
    for it in presses:
        press, _ = await answered(it)
        press.guild.fetch_member = it.guild.fetch_member
        pressed.append(press)
    assert all(press.user.roles == [] for press in pressed)
    assert sorted(await asyncio.gather(*tasks)) == [False, True]
    assert await helperFunctions.get_guild_mora(pool, USER, GUILD) == 900
    assert (await held(pool), await stock_of(pool)) == (["777"], 4)
    assert grants == [KNIGHT] and now == [KNIGHT]
    refused = [
        press.edit_original_response.await_args.kwargs["embed"]
        for press in pressed
        if press.edit_original_response.await_count
    ]
    assert [embed.title for embed in refused] == [f"{config.HMM_EMOTE} Already Owned"]


async def test_a_role_held_now_is_not_sold_to_a_press_that_did_not_see_it(
    pool, monkeypatch
):
    bot = await role_item(pool, monkeypatch, multiple=True)
    await pay_in(pool, USER, 1000)
    (it,), now = snapshots(pool, bot, 1)
    now.append(KNIGHT)
    outcome = await locked_purchase(it, "777")
    assert not outcome.bought
    assert outcome.embed.title == f"{config.HMM_EMOTE} Already Owned"
    assert await state_of_role_item(pool) == (1000, [], -1)
    it.user.add_roles.assert_not_awaited()


async def test_roles_that_cannot_be_read_again_sell_nothing(pool, monkeypatch):
    bot = await role_item(pool, monkeypatch)
    await pay_in(pool, USER, 1000)
    it = member(pool=pool, client=bot)
    it.guild.fetch_member = AsyncMock(side_effect=lost())
    with pytest.raises(discord.HTTPException):
        await locked_purchase(it, "777")
    assert await state_of_role_item(pool) == (1000, [], -1)
    it.user.add_roles.assert_not_awaited()


async def test_a_title_is_sold_without_reading_the_member_again(pool, monkeypatch):
    bot = await stocked(pool, monkeypatch)
    await pay_in(pool, USER, 1000)
    it = member(pool=pool, client=bot)
    assert (await locked_purchase(it)).bought
    it.guild.fetch_member.assert_not_awaited()


async def test_an_earning_does_not_wait_for_a_slow_role_call(pool, monkeypatch):
    bot = await role_item(pool, monkeypatch)
    await pay_in(pool, USER, 1000)
    monkeypatch.setattr(helperFunctions.time, "time", lambda: 1700000000)
    reached, go = asyncio.Event(), asyncio.Event()
    it = member(pool=pool, client=bot)

    async def slow(role):
        reached.set()
        await go.wait()
        it.user.roles.append(role)

    it.user.add_roles = slow
    task = asyncio.create_task(locked_purchase(it, "777"))
    await reached.wait()
    earning = pool.execute(helperFunctions.MORA_ENTRY, USER, GUILD, 42, 1700000000, 5)
    await asyncio.wait_for(earning, timeout=2)
    go.set()
    assert (await task).bought
    assert await helperFunctions.get_guild_mora(pool, USER, GUILD) == 905


async def test_money_gone_while_the_role_was_given_takes_the_role_back(
    pool, monkeypatch
):
    bot = await role_item(pool, monkeypatch, stock=3)
    await pay_in(pool, USER, 100)
    it = member(pool=pool, client=bot)

    async def give_then_fined(role):
        it.user.roles.append(role)
        await pool.execute(helperFunctions.MORA_ENTRY, USER, GUILD, 7, 7, -60)

    it.user.add_roles = give_then_fined
    outcome = await locked_purchase(it, "777")
    assert not outcome.bought
    assert outcome.embed.title == f"{config.SHRUG_EMOTE} Not Enough {MORA}"
    assert await state_of_role_item(pool) == (40, [], 3)
    assert it.user.roles == []


async def test_a_role_that_cannot_be_taken_back_is_logged(caplog):
    """Discord refuses to remove the role of an unpaid sale: the log names the role and the member."""
    response = SimpleNamespace(status=500, reason="no")
    user = SimpleNamespace(
        id=USER,
        remove_roles=AsyncMock(side_effect=discord.HTTPException(response, "no")),
    )
    with caplog.at_level(logging.ERROR, logger="fischl"):
        await buy.take_back(user, SimpleNamespace(id=777))
    assert f"Unpaid role 777 stayed with member {USER}" in caplog.text


async def test_role_sales_at_once_are_limited_for_the_whole_bot():
    """Every file gets the same limit, below the size of the database pool."""
    bot = SimpleNamespace()
    slots = buy.role_slots(bot)
    assert buy.role_slots(bot) is slots and slots._value == buy.ROLE_SALES < 10
