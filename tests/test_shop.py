"""The /shop list with its Buy buttons, and the private panel admins edit the items in."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord.ui import (
    ActionRow,
    Button,
    RoleSelect,
    Section,
    Select,
    Separator,
    TextDisplay,
)

from commands.Events import buy, config, shop
from shared.Utility import panels, pickers, times
from tests.pressing import AMY, BEN, GUILD, control, press, typed, use
from utils import replies

INFO = config.CURRENCY_INFO
REPLY, OUT = config.REPLY_EMOTE, config.NO_STOCK_EMOTE
MORA = INFO["guild_mora"]["emoji"]
SIGILS = INFO["guild_sigils"]["emoji"]
NO, YES = replies.NO, replies.YES
PLACES = {"name": 0, "description": 1, "multiple": 3, "currency_type": 5}
KNIGHT = MagicMock(id=500, mention="<@&500>")
KNIGHT.name = "Knight"


class Store:
    """Stands in for the stored items and what a member has; `calls` lists every write that was asked for."""

    def __init__(self):
        self.rows = []
        self.calls = []
        self.balances = {"guild_mora": 1000}
        self.inventory = []
        self.discount = None

    def add(self, name, description="perk", cost=100, multiple=False, stock=-1, **more):
        currency = more.get("currency", "guild_mora")
        self.rows.append(
            [name, description, cost, multiple, stock, currency, None, None]
        )

    def row(self, name):
        return next((row for row in self.rows if str(row[0]) == name), None)

    async def get_shop_items(self, pool, gid):
        return [list(row) for row in self.rows]

    async def get_shop_item_by_name(self, pool, gid, name):
        row = self.row(name)
        return list(row) if row else None

    async def add_shop_item(self, pool, gid, *values):
        self.calls.append(("add", gid, *values))
        self.rows.append([*values, "guild_mora", None, None][:8])

    async def update_shop_item_field(self, pool, gid, name, field, value):
        self.calls.append(("field", gid, name, field, value))
        self.row(name)[PLACES[field]] = value

    async def update_shop_item_cost(self, pool, gid, name, value):
        self.calls.append(("cost", gid, name, value))
        self.row(name)[2] = value

    async def update_shop_item_stock_by_name(self, pool, gid, name, value):
        self.calls.append(("stock", gid, name, value))
        self.row(name)[4] = value

    async def add_pending_edit(self, pool, gid, name, change, when):
        self.calls.append(("pending", gid, name, change, when))
        self.row(name)[6:8] = [change, when]

    async def remove_shop_item_by_name(self, pool, gid, name):
        self.calls.append(("remove", gid, name))
        self.rows = [row for row in self.rows if str(row[0]) != name]

    async def process_pending_stock_edits(self, pool, gid):
        self.calls.append(("process", gid))
        return 0

    async def balance(self, pool, currency, uid, gid):
        return self.balances.get(currency, 0)

    async def get_user_inventory(self, pool, uid, gid):
        return [(title, "", 0, gid, 1, False, None) for title in self.inventory]

    async def progression(self, pool, gid, uid, columns):
        assert columns == "shop_discount"
        return None if self.discount is None else {"shop_discount": self.discount}

    def wrote(self):
        return [call for call in self.calls if call[0] != "process"]


@pytest.fixture
async def store(monkeypatch):
    store = Store()
    for name in dir(Store):
        if not name.startswith("_") and hasattr(shop, name):
            monkeypatch.setattr(shop, name, getattr(store, name))
    opened = []
    original = panels.Panel.__init__

    def remember(self, interaction):
        original(self, interaction)
        opened.append(self)

    monkeypatch.setattr(panels.Panel, "__init__", remember)
    yield store
    for panel in opened:
        panel.retire()


def member(user=AMY, admin=False, roles=()):
    """A press or command by a member of a server that has the Knight role."""
    it = press(user)
    it.user = MagicMock(id=user, roles=list(roles), mention=f"<@{user}>")
    it.user.guild_permissions.administrator = admin
    it.guild.name = "Mondstadt"
    it.guild.get_role = lambda role_id: KNIGHT if role_id == 500 else None
    it.client = SimpleNamespace(pool="pool")
    return it


async def opened(store, **who):
    """Runs /shop; gives the view and the interaction."""
    it = member(**who)
    cog = shop.Shop(MagicMock())
    await cog.shop.callback(cog, it)
    return it.followup.send.await_args.kwargs["view"], it


def texts(view) -> list:
    return [i.content for i in view.walk_children() if isinstance(i, TextDisplay)]


def controls(view) -> list:
    return [i for i in view.walk_children() if hasattr(i, "disabled")]


def labels(view) -> list:
    """Gives the label of every button and the placeholder of every menu, top to bottom."""
    return [
        getattr(one, "label", None) or getattr(one, "placeholder", None)
        for one in controls(view)
    ]


def buttons(view) -> list:
    """Gives the Buy buttons from top to bottom as (label, emoji, green, off)."""
    return [
        (
            section.accessory.label,
            section.accessory.emoji and str(section.accessory.emoji),
            section.accessory.style is discord.ButtonStyle.success,
            section.accessory.disabled,
        )
        for section in view.walk_children()
        if isinstance(section, Section)
    ]


def measured(view):
    """Gives a drawn view's number of components and characters of text as Discord counts them."""
    parts, text = 0, 0
    waiting = list(view.to_components())
    while waiting:
        part = waiting.pop()
        parts += 1
        text += len(part.get("content", ""))
        waiting += part.get("components", [])
        waiting += [part["accessory"]] if "accessory" in part else []
    return parts, text


def told(it) -> list:
    """Gives the private sentences an interaction was answered with."""
    return [call.args[0] for call in it.followup.send.await_args_list if call.args]


async def pick(view, placeholder, value, it=None):
    """Picks a value in a menu the way Discord sends it."""
    it = it or member(view.owner_id)
    menu = control(view, placeholder)
    menu._values = [value]
    await use(view, menu, it)
    return it


# Reading what admins type


@pytest.mark.parametrize(
    "text, cost",
    [("1500", 1500), ("1.5k", 1500), (" 2M ", 2000000), ("1b", 10**9), ("0.5", 0)],
)
def test_a_cost_is_read_with_its_letter(text, cost):
    assert shop.parse_cost(text) == cost


@pytest.mark.parametrize(
    "text", ["", "k", "abc", "0", "-5", "0.4", "nan", "1e999", "3b", "2147483648"]
)
def test_a_cost_that_cannot_be_kept_is_not_read(text):
    assert shop.read_amount(text) is None


def test_the_largest_cost_is_what_the_inventory_column_holds():
    assert shop.read_amount("2147483647") == shop.LARGEST == 2**31 - 1
    assert shop.read_amount("1t", 2**63 - 1) == 10**12


def test_an_unknown_currency_shows_as_mora():
    assert shop.get_currency_display("gems") == MORA
    assert shop.get_currency_display("guild_sigils") == SIGILS


def test_long_text_is_cut_before_an_emoji_it_would_break():
    assert shop.clip("short", 10) == "short"
    assert shop.clip("x" * 20, 10) == "x" * 9 + "…"
    assert shop.clip("abcdef <:MORA:1364030973611610205> tail", 12) == "abcdef…"


def test_a_scheduled_change_is_put_in_words():
    assert shop.change_words("+5") == "`5` more"
    assert shop.change_words("- 1000") == "`1,000` fewer"
    assert shop.change_words("20") == "set to `20`"
    assert shop.change_words("soon") == "`soon`"


def test_role_ids_are_told_from_titles():
    assert shop.is_role(500) and shop.is_role("500") and not shop.is_role("Sword")


# The command


def test_the_command_keeps_its_name_and_has_no_options():
    command = shop.Shop.shop
    assert command.name == "shop"
    assert command.description == "Browse the server shop and buy"
    assert command.parameters == []


async def test_the_shop_is_posted_for_everyone_and_pings_nobody(store):
    store.add("Sword")
    view, it = await opened(store)
    it.response.defer.assert_awaited_once_with(ephemeral=False, thinking=True)
    sent = it.followup.send.await_args.kwargs
    assert sent["ephemeral"] is False
    assert sent["allowed_mentions"].to_dict() == {"parse": []}
    assert ("process", GUILD) in store.calls


async def test_an_error_while_opening_is_answered(store, caplog):
    it = member()
    it.command = SimpleNamespace(qualified_name="shop")
    await shop.Shop(MagicMock()).shop_error(it, RuntimeError("secret"))
    assert it.response.send_message.await_args.args == (replies.WENT_WRONG,)


# What members see


async def test_an_empty_shop_says_so(store):
    view, it = await opened(store)
    assert texts(view) == [
        "## Mondstadt's Server Shop",
        "### This Shop Is Empty\nAn admin can add the first item.",
    ]
    assert controls(view) == []
    view, it = await opened(store, admin=True)
    assert texts(view)[1] == (
        "### This Shop Is Empty\nAdd the first item with **Edit Shop**."
    )
    assert [one.label for one in controls(view)] == ["Edit Shop"]


async def test_each_item_shows_its_name_perk_stock_and_price(store):
    store.add("Sword", "A sharp title", 1500, stock=3)
    store.add("500", "Knights only", 200, multiple=True)
    store.add("404", "", 50, stock=0)
    store.add("Gem", "Shiny", 7, currency="guild_sigils")
    store.add("_new_1700000000", "", 0)
    store.balances = {"guild_mora": 1000, "guild_sigils": 7}
    view, it = await opened(store)
    assert texts(view) == [
        "## Mondstadt's Server Shop\n"
        f"{REPLY} *<@{AMY}>, you have {MORA} **1,000** and {SIGILS} **7**. To check"
        " your inventory, use `/mora`.*\n"
        f"{REPLY} *To buy an item, press its price or use `/buy`.*\n"
        f"{REPLY} *A 🔄 means the item can be bought more than once.*",
        "**1ㅤ Sword**\n> **Description:** A sharp title\n> **Remaining:** `3`\n"
        "> **Missing:** `500`",
        "**2ㅤ Knight 🔄**\n> **Role:** <@&500>\n> **Description:** Knights only",
        f"**3ㅤ Unknown Role**\n> **Role:** Unknown Role\n> **Remaining:** {OUT} `0`",
        "**4ㅤ Gem**\n> **Description:** Shiny",
        "*Sorted by Cost in Descending order*",
    ]
    assert buttons(view) == [
        ("1,500", MORA, False, True),
        ("200", MORA, True, False),
        ("Unavailable", NO, False, True),
        ("7", SIGILS, True, False),
    ]
    assert [one.placeholder for one in controls(view) if isinstance(one, Select)] == [
        "Sort by",
        "Filter by currency",
    ]


async def test_owned_items_and_held_roles_cannot_be_bought_again(store):
    store.add("Sword", cost=10)
    store.add("Shield", cost=9, multiple=True)
    store.add("500", cost=8)
    store.inventory = ["Sword", "Shield"]
    view, it = await opened(store, roles=[KNIGHT])
    assert buttons(view) == [
        ("Owned", YES, False, True),
        ("9", MORA, True, False),
        ("Owned", YES, False, True),
    ]


async def test_a_bought_role_that_was_lost_can_be_restored(store):
    store.add("500", cost=8)
    store.inventory = ["500"]
    view, it = await opened(store)
    assert buttons(view) == [("Restore Role", None, True, False)]


async def test_a_discount_lowers_the_prices_shown(store):
    store.add("Sword", cost=995)
    store.discount = 10
    view, it = await opened(store)
    assert texts(view)[0].splitlines()[3] == (
        f"{REPLY} *Your `10%` discount is already in the prices.*"
    )
    assert (
        texts(view)[1]
        == "**1ㅤ Sword**\n> **Description:** perk\n> **Before Discount:** `995`"
    )
    assert buttons(view) == [("896", MORA, True, False)]
    store.discount = 90
    view, it = await opened(store)
    assert buttons(view) == [("498", MORA, True, False)]


async def test_the_list_holds_eight_items_a_page(store):
    for number in range(1, 20):
        store.add(f"Item {number:02}", cost=number)
    view, it = await opened(store)
    assert len(buttons(view)) == 8
    pager = [one for one in controls(view) if isinstance(one, Button)][8:]
    assert [(one.label, str(one.emoji), one.disabled) for one in pager] == [
        (None, panels.FIRST_EMOJI, True),
        (None, panels.PREVIOUS_EMOJI, True),
        ("1 / 3", "None", False),
        (None, panels.NEXT_EMOJI, False),
        (None, panels.LAST_EMOJI, False),
    ]
    await use(view, pager[4], member())
    assert not control(view, "3 / 3").disabled
    pager = [one for one in controls(view) if isinstance(one, Button)][3:]
    await use(view, pager[0], member())
    assert not control(view, "1 / 3").disabled
    await use(view, control(view, panels.NEXT_EMOJI), member())
    await use(view, control(view, panels.NEXT_EMOJI), member())
    assert control(view, "3 / 3") and control(view, panels.NEXT_EMOJI).disabled
    assert [label for label, *_ in buttons(view)] == ["3", "2", "1"]
    await use(view, control(view, panels.PREVIOUS_EMOJI), member())
    assert not control(view, "2 / 3").disabled
    assert (
        not control(view, panels.PREVIOUS_EMOJI).disabled
        and not control(view, panels.NEXT_EMOJI).disabled
    )


@pytest.mark.parametrize(
    "choice, names",
    [
        ("Cost, Low to High", ["apple**", "Knight**", "Zebra**"]),
        ("Cost, High to Low", ["Zebra**", "Knight**", "apple**"]),
        ("Name, A to Z", ["apple**", "Knight**", "Zebra**"]),
        ("Name, Z to A", ["Zebra**", "Knight**", "apple**"]),
    ],
)
async def test_sorting_reorders_the_list(store, choice, names):
    store.add("Zebra", cost=300)
    store.add("apple", cost=100)
    store.add("500", cost=200)
    view, it = await opened(store)
    menu = control(view, "Sort by")
    assert [(o.label, str(o.emoji), o.default) for o in menu.options] == [
        ("Cost, Low to High", config.PRICE_UP_EMOTE, False),
        ("Cost, High to Low", config.PRICE_DOWN_EMOTE, True),
        ("Name, A to Z", config.NAME_UP_EMOTE, False),
        ("Name, Z to A", config.NAME_DOWN_EMOTE, False),
    ]
    view.page = 5
    await pick(view, "Sort by", choice)
    assert [text.split("\n")[0][5:] for text in texts(view)[1:-1]] == names
    order = "Descending" if choice.endswith(("to Low", "Z to A")) else "Ascending"
    assert texts(view)[-1] == f"*Sorted by {choice.split(',')[0]} in {order} order*"
    chosen = [o.label for o in control(view, "Sort by").options if o.default]
    assert chosen == [choice] and view.page == 0
    assert control(view, "Sort by").options[list(shop.SORTS).index(choice)].default


async def test_filtering_keeps_one_currency(store):
    store.add("Sword", cost=300)
    store.add("Gem", cost=5, currency="guild_sigils")
    view, it = await opened(store)
    menu = control(view, "Filter by currency")
    assert [(o.label, o.value, o.default) for o in menu.options] == [
        ("All Currencies", "all", True),
        ("Server Mora", "guild_mora", False),
        ("Global Mora", "global_mora", False),
        ("Server Sigils", "guild_sigils", False),
        ("Global Sigils", "global_sigils", False),
    ]
    await pick(view, "Filter by currency", "guild_sigils")
    assert texts(view)[1:-1] == [
        "**1ㅤ Gem**\n> **Description:** perk\n> **Missing:** `5`"
    ]
    assert control(view, "Filter by currency").options[3].default
    await pick(view, "Filter by currency", "global_mora")
    assert texts(view)[1] == (
        f"### No Items Found\nNothing in this shop costs {INFO['global_mora']['emoji']}."
        " Pick another currency in the filter."
    )
    assert control(view, "Filter by currency").options[2].default
    await pick(view, "Filter by currency", "all")
    assert len(buttons(view)) == 2


# Buying from the list


async def test_a_buy_button_runs_the_same_checkout_as_buy(store, monkeypatch):
    store.add("Sword", cost=100, stock=2)
    view, it = await opened(store)
    seen = []

    async def checkout(interaction, name):
        seen.append((interaction, name, view.busy))
        store.row("Sword")[4] = 1
        store.balances["guild_mora"] = 900
        return True

    monkeypatch.setattr(buy, "checkout", checkout)
    pressed = member()
    await use(view, control(view, "100"), pressed)
    assert seen == [(pressed, "Sword", False)]
    pressed.response.defer.assert_awaited_once_with()
    assert f"<@{AMY}>, you have {MORA} **900**." in texts(view)[0]
    assert (
        texts(view)[1] == "**1ㅤ Sword**\n> **Description:** perk\n> **Remaining:** `1`"
    )
    pressed.edit_original_response.assert_awaited_once_with(view=view)
    assert not view.busy


async def test_a_checkout_that_breaks_is_apologised_for(store, monkeypatch):
    store.add("Sword")
    view, it = await opened(store)
    monkeypatch.setattr(buy, "checkout", AsyncMock(side_effect=RuntimeError("secret")))
    pressed = member()
    await use(view, control(view, "100"), pressed)
    assert told(pressed) == [replies.WENT_WRONG]
    assert not view.busy


async def test_due_stock_changes_are_applied_under_the_purchase_lock(store, monkeypatch):  # fmt: skip
    held = []

    async def process(pool, gid):
        held.append(buy.purchase_lock(it.client, GUILD).locked())
        return 1

    it = member()
    monkeypatch.setattr(shop, "process_pending_stock_edits", process)
    await shop.settle_stock(it)
    assert held == [True]
    assert not buy.purchase_lock(it.client, GUILD).locked()


# Someone else's press, and the end of a shop


async def test_someone_else_gets_their_own_copy_of_the_same_page(store):
    for number in range(1, 20):
        store.add(f"Item {number:02}", cost=number)
    view, it = await opened(store)
    view.page, view.sort = 1, "Name, A to Z"
    view.draw()
    other = member(BEN)
    await use(view, controls(view)[0], other)
    other.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
    sent = other.followup.send.await_args.kwargs
    copy = sent["view"]
    assert sent["ephemeral"] is True and copy is not view
    assert (copy.owner_id, copy.page, copy.sort) == (BEN, 1, "Name, A to Z")
    assert f"<@{BEN}>, you have {MORA}" in texts(copy)[0]
    assert texts(copy)[1:] == texts(view)[1:]
    assert it.edit_original_response.await_count == 0


async def test_admins_get_the_edit_button_and_members_do_not(store):
    store.add("Sword")
    view, it = await opened(store)
    assert "Edit Shop" not in labels(view)
    view, it = await opened(store, admin=True)
    pressed = member(admin=True)
    await use(view, control(view, "Edit Shop"), pressed)
    panel = pressed.followup.send.await_args.kwargs
    assert isinstance(panel["view"], shop.ShopAdmin) and panel["ephemeral"] is True


async def test_someone_who_is_no_longer_admin_cannot_open_the_editor(store):
    store.add("Sword")
    view, it = await opened(store, admin=True)
    pressed = member(admin=False)
    await use(view, control(view, "Edit Shop"), pressed)
    assert told(pressed) == [shop.ADMINS_ONLY]
    assert "Edit Shop" not in labels(view)


async def test_an_expired_shop_keeps_every_control_turned_off(store):
    for number in range(1, 12):
        store.add(f"Item {number:02}", cost=number, currency=list(INFO)[number % 2])
    view, it = await opened(store, admin=True)
    live = (labels(view), texts(view), measured(view))
    assert not all(one.disabled for one in controls(view))
    view.retire()
    view.draw()
    assert labels(view) == live[0] and len(live[0]) == 16
    assert all(one.disabled for one in controls(view))
    assert live[1][-1] == "*Sorted by Cost in Descending order*"
    assert texts(view) == live[1]
    assert measured(view)[0] == live[2][0] == 40
    json.dumps(view.to_components())


async def test_an_expired_empty_shop_says_so_under_its_text(store):
    view, it = await opened(store, admin=True)
    view.retire()
    view.draw()
    assert texts(view)[-1] == (
        "### This Shop Is Empty\nAdd the first item with **Edit Shop**."
    )
    assert [(one.label, one.disabled) for one in controls(view)] == [
        ("Edit Shop", True)
    ]


# What Discord takes


async def test_the_fullest_shop_fits_one_message(store):
    long = "W" * 5000
    for number in range(40):
        store.add(f"{number} {long}", long, 2**31 - 1, True, 2**31 - 1)
    store.rows[0][0] = "500"
    store.balances = {key: 10**15 for key in INFO}
    for number, key in enumerate(INFO):
        store.rows[number][5] = key
    store.discount = 49
    view, it = await opened(store, admin=True)
    it.guild.name = long[:100]
    KNIGHT.name = long[:100]
    sizes = []
    for page in range(view.pages):
        view.page = page
        await view.refresh()
        json.dumps(view.to_components())
        sizes.append(measured(view))
    view.currency, view.page = "guild_sigils", 0
    await view.refresh()
    sizes.append(measured(view))
    view.currency = "all"
    view.retire()
    view.draw()
    sizes.append(measured(view))
    KNIGHT.name = "Knight"
    assert view.pages == 5
    assert max(parts for parts, _ in sizes) == 40
    assert max(text for _, text in sizes) < 3900
    for one in view.walk_children():
        assert len(getattr(one, "label", None) or "") <= 80


async def test_a_shop_too_large_raises_when_drawn(store, monkeypatch):
    store.add("Sword")
    view, it = await opened(store)
    monkeypatch.setattr(panels, "TEXT_LIMIT", 10)
    with pytest.raises(ValueError, match="ShopView has 6 components and"):
        view.draw()


# The admin panel


async def editing(store, name=None):
    """Opens the admin panel, on one item when it is named; gives the panel and the interaction."""
    it = member(admin=True)
    panel = await shop.ShopAdmin.open(it)
    if name:
        await use(panel, entry(panel, name), member(admin=True))
    return panel, it


def entry(panel, name):
    """Gives the Edit button of the item with this name in the list: the one beside it, or the only one when the list has one item."""
    found = [
        section.accessory
        for section in panel.walk_children()
        if isinstance(section, Section)
        and section.children[0].content.startswith(f"**{name}:**")
    ]
    return found[0] if found else control(panel, "Edit")


async def fill(panel, label, *values, it=None):
    """Opens the form behind a button, types the values and sends it; gives the interaction it was sent with."""
    first = member(admin=True)
    await use(panel, control(panel, label), first)
    modal = first.response.send_modal.await_args.args[0]
    sent = it or member(admin=True)
    await typed(modal, *values).on_submit(sent)
    return sent, modal


def lines(panel) -> dict:
    """Gives the panel's settings as {name: value}."""
    found, name = {}, None
    for line in "\n".join(texts(panel)[1:]).split("\n"):
        if line.startswith("**") and ":** " in line:
            name, _, value = line.removeprefix("**").partition(":** ")
            found[name] = value
        else:
            found[name] = f"{found[name]}\n{line}"
    return found


async def test_the_panel_is_private_and_lists_every_item(store):
    store.add("Sword", cost=1500, stock=3)
    store.add("500", cost=200)
    store.add("_new_1700000000", "", 0)
    panel, it = await editing(store)
    it.response.defer.assert_awaited_once_with(ephemeral=True)
    assert it.followup.send.await_args.kwargs["ephemeral"] is True
    assert texts(panel)[0] == (
        "## 🛒 Shop Items\nMembers buy these in `/shop` or with `/buy`."
    )
    assert lines(panel) == {
        "Add Item": "A title for Server Mora, once per member\n"
        "*Edit an item to sell a role or change the rest.*",
        "Sword": f"{MORA} **1,500**, `3` left",
        "@Knight": f"{MORA} **200**",
        "Unfinished": f"{MORA} **0**, hidden until it has a name",
    }
    assert [one.label for one in controls(panel)] == ["Add Item"] + ["Edit"] * 3
    assert ("process", GUILD) in store.calls


async def test_only_its_admin_can_use_the_panel(store):
    store.add("Sword")
    panel, it = await editing(store)
    other = member(BEN, admin=True)
    await use(panel, control(panel, "Edit"), other)
    other.response.send_message.assert_awaited_once_with(
        replies.NOT_YOURS, ephemeral=True
    )
    assert panel.opened is None


async def test_many_items_are_paged(store):
    for number in range(30):
        store.add(f"Item {number:02}")
    panel, it = await editing(store)
    assert panel.pages == 4
    assert not control(panel, "1 / 4").disabled


async def test_adding_an_item_stores_it_whole_and_opens_it(store):
    panel, it = await editing(store)
    sent, modal = await fill(panel, "Add Item", " Sword ", " Sharp ", "1.5k", "")
    assert modal.title == "Add Item"
    boxes = [(box.label, box.required, box.max_length) for box in modal.children]
    assert boxes == [
        ("Name", True, 50),
        ("Description", True, 150),
        ("Cost", True, 10),
        ("Stock, empty for unlimited", False, 10),
    ]
    assert store.wrote() == [("add", GUILD, "Sword", "Sharp", "1500", False, -1)]
    assert panel.opened == "Sword" and told(sent) == []
    assert list(lines(panel)) == [
        "Name",
        "Role",
        "Description",
        "Cost",
        "Currency",
        "Stock",
        "Repeat Purchases",
        "Remove Item",
    ]


@pytest.mark.parametrize(
    "values, reason",
    [
        (("  ", "d", "5", ""), shop.BAD_NAME),
        (("_new_1", "d", "5", ""), shop.BAD_NAME),
        (("Sword", "d", "5", ""), shop.TAKEN),
        (("12345", "d", "5", ""), shop.NO_ROLE),
        (("Axe", "  ", "5", ""), f"{NO} The description can't be empty."),
        (("Axe", "d", "0", ""), shop.BAD_COST),
        (("Axe", "d", "free", ""), shop.BAD_COST),
        (("Axe", "d", "3b", ""), shop.BAD_COST),
        (("Axe", "d", "5", "-2"), shop.BAD_STOCK),
        (("Axe", "d", "5", "many"), shop.BAD_STOCK),
    ],
)
async def test_an_item_that_is_not_complete_is_not_added(store, values, reason):
    store.add("Sword")
    panel, it = await editing(store)
    sent, modal = await fill(panel, "Add Item", *values)
    assert told(sent) == [reason]
    assert store.wrote() == [] and panel.opened is None


async def test_a_role_id_typed_as_a_name_adds_a_role_item(store):
    panel, it = await editing(store)
    await fill(panel, "Add Item", "500", "Knights", "20", "4")
    assert store.wrote() == [("add", GUILD, "500", "Knights", "20", False, 4)]
    assert lines(panel)["Name"] == "**<@&500>**"
    assert lines(panel)["Role"] == "<@&500>"
    assert control(panel, "Select a role").default_values[0].id == 500


async def test_an_opened_item_shows_every_setting(store):
    store.add("Sword", "Sharp", 1500, stock=3)
    store.rows[0][6:8] = ["+5", 1767225600]
    panel, it = await editing(store, "Sword")
    assert lines(panel) == {
        "Name": "**Sword**",
        "Role": "None, the name is the title",
        "Description": "Sharp",
        "Cost": f"{MORA} **1,500**",
        "Currency": "Server Mora",
        "Stock": "`3` left, `5` more on <t:1767225600:f>",
        "Repeat Purchases": "Once per member",
        "Remove Item": "Members keep what they bought",
    }
    assert labels(panel) == [
        "Change Name",
        "Select a role",
        "Change Description",
        "Change Cost",
        "Select a currency",
        "Change Stock",
        "Allow Repeats",
        "Remove Item",
        "Back",
    ]
    assert isinstance(control(panel, "Select a role"), RoleSelect)
    await use(panel, control(panel, "Back"), member(admin=True))
    assert panel.opened is None and "Add Item" in lines(panel)


async def test_renaming_an_item(store):
    store.add("Sword")
    store.add("Axe")
    panel, it = await editing(store, "Sword")
    sent, modal = await fill(panel, "Change Name", " Blade ")
    assert (modal.title, modal.children[0].default) == ("Name", "Sword")
    assert store.wrote() == [("field", GUILD, "Sword", "name", "Blade")]
    assert panel.opened == "Blade" and lines(panel)["Name"] == "**Blade**"
    for bad, reason in (
        ("Axe", shop.TAKEN),
        ("_new_5", shop.BAD_NAME),
        ("999", shop.NO_ROLE),
    ):
        sent, modal = await fill(panel, "Change Name", bad)
        assert told(sent) == [reason]
    sent, modal = await fill(panel, "Change Name", "Blade")
    assert told(sent) == []
    assert len(store.wrote()) == 2 and panel.opened == "Blade"


async def test_picking_a_role_sells_the_role(store):
    store.add("Sword")
    panel, it = await editing(store, "Sword")
    select = control(panel, "Select a role")
    role = MagicMock(spec=discord.Role, id=500, guild=it.guild)
    picked = member(admin=True)
    select._values = [role]
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(pickers, "role_problem", lambda role, me: None)
        await use(panel, select, picked)
    assert store.wrote() == [("field", GUILD, "Sword", "name", "500")]
    assert panel.opened == "500"
    cleared = member(admin=True)
    select = control(panel, "Select a role")
    select._values = []
    await use(panel, select, cleared)
    assert told(cleared) == [shop.KEEP_ROLE]
    assert len(store.wrote()) == 1


async def test_a_role_i_cannot_give_is_refused(store):
    store.add("Sword")
    panel, it = await editing(store, "Sword")
    select = control(panel, "Select a role")
    select._values = [MagicMock(spec=discord.Role, id=500)]
    picked = member(admin=True)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(pickers, "role_problem", lambda role, me: "No.")
        await use(panel, select, picked)
    assert told(picked) == ["No."] and store.wrote() == []


async def test_the_description_and_cost_are_saved(store):
    store.add("Sword")
    panel, it = await editing(store, "Sword")
    sent, modal = await fill(panel, "Change Description", " Sharper ")
    assert modal.children[0].max_length == 150
    sent, modal = await fill(panel, "Change Cost", "2k")
    assert (modal.children[0].default, modal.children[0].max_length) == ("100", 10)
    assert store.wrote() == [
        ("field", GUILD, "Sword", "description", "Sharper"),
        ("cost", GUILD, "Sword", "2000"),
    ]
    for bad in ("0", "-1", "abc", "nan", "1e999", "2147483648"):
        sent, modal = await fill(panel, "Change Cost", bad)
        assert told(sent) == [shop.BAD_COST]
    sent, modal = await fill(panel, "Change Description", "   ")
    assert told(sent) == [f"{NO} The description can't be empty."]
    assert len(store.wrote()) == 2


async def test_the_currency_menu_saves_the_choice(store):
    store.add("Sword")
    panel, it = await editing(store, "Sword")
    menu = control(panel, "Select a currency")
    assert [(o.label, o.value, str(o.emoji), o.default) for o in menu.options] == [
        (info["label"], key, info["emoji"], key == "guild_mora")
        for key, info in INFO.items()
    ]
    await pick(panel, "Select a currency", "global_sigils")
    assert store.wrote() == [
        ("field", GUILD, "Sword", "currency_type", "global_sigils")
    ]
    assert lines(panel)["Currency"] == "Global Sigils"


@pytest.mark.parametrize("text, stock", [("", -1), ("-1", -1), ("0", 0), (" 25 ", 25)])
async def test_stock_is_set_at_once_without_a_date(store, text, stock):
    store.add("Sword", stock=7)
    panel, it = await editing(store, "Sword")
    sent, modal = await fill(panel, "Change Stock", text, "")
    boxes = [(box.label, box.required, box.default) for box in modal.children]
    assert boxes == [
        ("Stock, empty for unlimited", False, "7"),
        ("Change On, empty for now", False, None),
    ]
    assert store.wrote() == [("stock", GUILD, "Sword", stock)]


@pytest.mark.parametrize("text", ["-2", "many", "1.5", "2147483648"])
async def test_a_bad_stock_is_turned_down(store, text):
    store.add("Sword")
    panel, it = await editing(store, "Sword")
    sent, modal = await fill(panel, "Change Stock", text, "")
    assert told(sent) == [shop.BAD_STOCK] and store.wrote() == []


@pytest.mark.parametrize("change", ["+5", "-5", "20", "- 3"])
async def test_stock_with_a_date_is_scheduled_as_typed(store, change):
    store.add("Sword")
    panel, it = await editing(store, "Sword")
    sent, modal = await fill(panel, "Change Stock", f" {change} ", "in 3 days")
    ((kind, gid, name, stored, when),) = store.wrote()
    assert (kind, gid, name, stored) == ("pending", GUILD, "Sword", change)
    assert isinstance(when, int)
    assert abs(when - (discord.utils.utcnow().timestamp() + 3 * 86400)) < 5
    assert " on <t:" in lines(panel)["Stock"]
    from commands.Events.helperFunctions import changed_stock

    assert changed_stock(10, stored) is not None


async def test_a_date_is_read_as_text_in_utc(store):
    store.add("Sword")
    panel, it = await editing(store, "Sword")
    await fill(panel, "Change Stock", "20", "2099-12-24 18:00")
    assert store.wrote() == [("pending", GUILD, "Sword", "20", 4101818400)]
    await fill(panel, "Change Stock", "20", "<t:4101818400:F>")
    assert store.wrote()[1] == store.wrote()[0]


@pytest.mark.parametrize(
    "change, when, reason",
    [
        ("", "tomorrow", shop.BAD_CHANGE),
        ("lots", "tomorrow", shop.BAD_CHANGE),
        ("5", "1767225600", None),
        ("5", "someday", None),
        ("5", "2001-01-01", times.PASSED),
    ],
)
async def test_a_bad_scheduled_change_is_turned_down(store, change, when, reason):
    store.add("Sword")
    panel, it = await editing(store, "Sword")
    sent, modal = await fill(panel, "Change Stock", change, when)
    (said,) = told(sent)
    assert said == reason if reason else "I can't read" in said
    assert store.wrote() == []


async def test_repeat_purchases_are_switched(store):
    store.add("Sword")
    panel, it = await editing(store, "Sword")
    await use(panel, control(panel, "Allow Repeats"), member(admin=True))
    assert lines(panel)["Repeat Purchases"] == "🔄 Any number of times"
    await use(panel, control(panel, "Allow Once"), member(admin=True))
    assert store.wrote() == [
        ("field", GUILD, "Sword", "multiple", True),
        ("field", GUILD, "Sword", "multiple", False),
    ]


async def removing(store, panel, yes=True):
    """Presses Remove Item and answers the question; gives the press on the panel and the answer."""
    import asyncio

    pressed = member(admin=True)
    task = asyncio.create_task(use(panel, control(panel, "Remove Item"), pressed))
    for _ in range(50):
        await asyncio.sleep(0)
        if pressed.followup.send.await_count:
            break
    asked = pressed.followup.send.await_args
    question = asked.kwargs["view"]
    answer = member(admin=True)
    await (question.yes if yes else question.no).callback(answer)
    await task
    return pressed, answer, asked


async def test_removing_asks_first(store):
    store.add("500")
    panel, it = await editing(store, "@Knight")
    pressed, answer, asked = await removing(store, panel, yes=False)
    assert asked.args == (
        "⚠️ Remove **@Knight** from the shop? Members keep what they already bought.",
    )
    assert asked.kwargs["view"].yes.label == "Remove Item"
    assert store.wrote() == [] and panel.opened == "500"
    pressed, answer, asked = await removing(store, panel)
    assert store.wrote() == [("remove", GUILD, "500")]
    answer.edit_original_response.assert_awaited_once_with(
        content=f"{YES} Item removed.", view=None
    )
    assert panel.opened is None and list(lines(panel)) == ["Add Item"]


async def test_an_edit_to_an_item_that_is_gone_says_so(store):
    store.add("Sword")
    panel, it = await editing(store, "Sword")
    store.rows.clear()
    sent, modal = await fill(panel, "Change Cost", "5")
    assert told(sent) == [shop.ITEM_GONE]
    assert store.wrote() == [] and panel.opened is None


async def test_an_unfinished_item_of_the_old_editor_can_be_finished(store):
    store.add("_new_1700000000", "", 0)
    panel, it = await editing(store, "Unfinished")
    assert lines(panel)["Name"] == "Not set"
    assert lines(panel)["Description"] == "Not set"
    sent, modal = await fill(panel, "Change Name", "Sword")
    assert modal.children[0].default is None
    assert store.wrote() == [("field", GUILD, "_new_1700000000", "name", "Sword")]


async def test_the_fullest_admin_panel_fits_one_message(store):
    long = "W" * 5000
    for number in range(60):
        store.add(f"{number} {long}", long, 2**31 - 1, True, 2**31 - 1)
    store.rows[0][6:8] = [long, 4101818400]
    panel, it = await editing(store)
    sizes = []
    for page in range(panel.pages):
        panel.page = page
        await panel.refresh()
        json.dumps(panel.to_components())
        sizes.append(measured(panel))
    panel.opened = store.rows[0][0]
    await panel.refresh()
    sizes.append(measured(panel))
    panel.expired = True
    panel.draw()
    sizes.append(measured(panel))
    panel.expired = False
    assert max(parts for parts, _ in sizes) <= 40
    assert max(text for _, text in sizes) <= 4000


@pytest.mark.parametrize(
    "stored, shown, prefilled",
    [
        ("250", "**250**", "250"),
        (2**31 - 1, "**2,147,483,647**", "2147483647"),
        ("99999999999", "`99999999999`", None),
        ("2147483648", "`2147483648`", None),
        ("free", "`free`", None),
    ],
)
async def test_the_cost_form_starts_empty_for_a_cost_that_cannot_be_charged(
    store, stored, shown, prefilled
):
    store.add("Sword", cost=stored)
    panel, it = await editing(store, "Sword")
    assert f"{MORA} {shown}" in " ".join(texts(panel))
    sent, modal = await fill(panel, "Change Cost", "5")
    assert modal.children[0].default == prefilled
    assert store.wrote() == [("cost", GUILD, "Sword", "5")]


async def test_an_item_that_cannot_be_sold_is_shown_unavailable(store):
    store.add("404", cost=300)
    store.add("Sword", cost="99999999999")
    store.add("Old", cost=100, stock=None)
    store.balances = {"guild_mora": 1000}
    view, it = await opened(store)
    assert sorted(buttons(view), key=str) == [
        ("100", MORA, True, False),
        ("Unavailable", NO, False, True),
        ("Unavailable", NO, False, True),
    ]
    assert json.dumps(view.to_components())


async def test_an_expired_shop_shows_what_cannot_be_sold_as_unavailable(store):
    store.add("404", cost=300)
    store.add("Sword", cost="99999999999")
    store.add("Gem", cost=100)
    store.balances = {"guild_mora": 1000}
    view, it = await opened(store)
    view.retire()
    view.draw()
    assert buttons(view) == [
        ("Unavailable", NO, False, True),
        ("100", MORA, True, True),
        ("Unavailable", NO, False, True),
    ]


async def test_the_pages_sit_over_the_heavy_line_and_the_rest_under_it(store):
    for number in range(1, 20):
        store.add(f"Item {number:02}", cost=number, currency=list(INFO)[number % 2])
    view, it = await opened(store, admin=True)
    frame = view.children[0]
    line = [one for one in frame.children if isinstance(one, Separator)][-1]
    assert line.spacing is discord.SeparatorSpacing.large
    at = frame.children.index(line)
    after = frame.children[at + 1 :]
    assert all(isinstance(one, ActionRow) for one in after)
    firsts = [one.children[0] for one in after]
    assert [getattr(one, "placeholder", None) or one.label for one in firsts] == [
        "Sort by",
        "Filter by currency",
        "Edit Shop",
    ]
    assert [one.label for one in frame.children[at - 1].children] == [
        None,
        None,
        "1 / 3",
        None,
        None,
    ]


async def test_a_short_shop_has_no_controls_it_does_not_need(store):
    store.add("Sword")
    view, it = await opened(store)
    assert [one.label for one in controls(view)] == ["100"]
    store.add("Gem")
    view, it = await opened(store)
    assert [one.placeholder for one in controls(view) if isinstance(one, Select)] == [
        "Sort by"
    ]


async def test_an_item_reads_at_a_glance(store):
    store.add("Sword", "Sharp", 1500, True, 3)
    store.add("Gem", "Shiny", 100, stock=0)
    store.discount = 10
    store.balances = {"guild_mora": 1000}
    view, it = await opened(store)
    assert texts(view)[1:-1] == [
        "**1ㅤ Sword 🔄**\n> **Description:** Sharp\n> **Remaining:** `3`\n"
        "> **Before Discount:** `1,500`\n> **Missing:** `350`",
        f"**2ㅤ Gem**\n> **Description:** Shiny\n> **Remaining:** {OUT} `0`\n"
        "> **Before Discount:** `100`",
    ]
    assert [label for label, *_ in buttons(view)] == ["1,350", "Sold Out"]


def test_no_separator_characters_are_left_in_the_code():
    for name in ("shop", "buy", "milestones"):
        with open(f"commands/Events/{name}.py", encoding="utf-8") as file:
            source = file.read()
        for mark in ("·", "•", "—", "∙", "‧", "｜", '" | "', "' | '"):
            assert mark not in source, (name, mark)


async def test_no_view_shows_a_separator_character(store):
    store.add("Sword", "Sharp", 1500, True, 3)
    store.add("500", "Knights", 100, stock=0)
    store.add("Gem", "Shiny", 7, currency="guild_sigils")
    store.rows[0][6:8] = ["+5", 1767225600]
    store.discount = 10
    store.balances = {"guild_mora": 1000, "guild_sigils": 1}
    view, it = await opened(store, admin=True)
    shown = texts(view)
    view.retire()
    view.draw()
    panel, it = await editing(store)
    item, it = await editing(store, "Sword")
    every = shown + texts(view) + texts(panel) + texts(item)
    offer = buy.Offer(store.rows[0], 1350, "guild_mora", 5000, 10)
    every.append(buy.question(offer).description)
    every.append(buy.receipt(MagicMock(), "Sword", 1350, "guild_mora", 13).description)
    for text in every:
        assert not set("·•—|") & set(text), text


async def test_nothing_is_written_in_small_text(store):
    store.add("Sword", "Sharp", 1500, True, 3)
    store.add("500", "Knights", 100, stock=0)
    store.rows[0][6:8] = ["+5", 1767225600]
    store.discount = 10
    view, it = await opened(store, admin=True)
    shown = texts(view)
    view.retire()
    view.draw()
    panel, it = await editing(store)
    item, it = await editing(store, "Sword")
    small = [
        line
        for text in shown + texts(view) + texts(panel) + texts(item)
        for line in text.splitlines()
        if "-# " in line
    ]
    assert small == []
    for name in ("shop", "buy", "milestones"):
        with open(f"commands/Events/{name}.py", encoding="utf-8") as file:
            assert '"-# ' not in file.read(), name


async def test_buttons_that_show_a_state_carry_its_emote(store):
    store.add("Sword", cost=10)
    store.add("Gem", cost=20, stock=0)
    store.add("404", cost=30)
    store.inventory = ["Sword"]
    view, it = await opened(store)
    assert {label: emoji for label, emoji, *_ in buttons(view)} == {
        "Unavailable": NO,
        "Sold Out": OUT,
        "Owned": YES,
    }


async def test_the_controls_of_an_older_drawing_of_the_shop_stay_answered(store):
    store.add("Sword", "A sharp title", 1500, stock=3)
    view, _ = await opened(store)
    old = [one for one in view.walk_children() if isinstance(one, (Button, Select))]
    view.draw()
    assert old and not set(old) & set(view.walk_children())
    assert all(one.view is view for one in old)
    assert view._get_snapshot_diff() is None and view._get_snapshot_diff() is None
