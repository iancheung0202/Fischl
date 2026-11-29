"""The /shop list with its Buy buttons, and the private panel admins edit the items in."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord.ui import Button, RoleSelect, Section, Select, TextDisplay

from commands.Events import buy, config, shop
from shared.Utility import panels, pickers
from shared.Utility import replies as shared_replies
from shared.Utility import times
from tests.pressing import AMY, BEN, GUILD, control, press, typed, use
from utils import replies
from utils.pagination import NEXT_EMOJI, PREV_EMOJI, SUPER_NEXT_EMOJI, SUPER_PREV_EMOJI

INFO = config.CURRENCY_INFO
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
    assert texts(view) == ["## Mondstadt's Shop", "There is nothing for sale yet."]
    assert controls(view) == []
    view, it = await opened(store, admin=True)
    assert texts(view)[1] == (
        "There is nothing for sale yet. Add the first item with **Edit Shop**."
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
        "## Mondstadt's Shop\n"
        f"<@{AMY}>, you have {MORA} **1,000** and {SIGILS} **7**.\n"
        "-# Sorted by cost, high to low. Page 1 of 1.",
        "**Sword**\nA sharp title\n-# 3 left",
        "**<@&500>**\nKnights only\n-# Can be bought more than once",
        "**Unknown Role**\n-# Sold out",
        "**Gem**\nShiny",
    ]
    assert buttons(view) == [
        ("1,500", MORA, False, True),
        ("200", MORA, True, False),
        ("Unavailable", None, False, True),
        ("7", SIGILS, True, False),
    ]
    assert [one.placeholder for one in controls(view) if isinstance(one, Select)] == [
        "Sort the list",
        "Filter by currency",
    ]


async def test_owned_items_and_held_roles_cannot_be_bought_again(store):
    store.add("Sword", cost=10)
    store.add("Shield", cost=9, multiple=True)
    store.add("500", cost=8)
    store.inventory = ["Sword", "Shield"]
    view, it = await opened(store, roles=[KNIGHT])
    assert buttons(view) == [
        ("Owned", None, False, True),
        ("9", MORA, True, False),
        ("Owned", None, False, True),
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
    assert texts(view)[0].splitlines()[2] == (
        "Your 10% discount is already in the prices."
    )
    assert texts(view)[1] == "**Sword**\nperk\n-# Was 995"
    assert buttons(view) == [("896", MORA, True, False)]
    store.discount = 90
    view, it = await opened(store)
    assert buttons(view) == [("498", MORA, True, False)]


async def test_the_list_holds_eight_items_a_page(store):
    for number in range(1, 20):
        store.add(f"Item {number:02}", cost=number)
    view, it = await opened(store)
    assert len(buttons(view)) == 8
    assert texts(view)[0].endswith("Page 1 of 3.")
    pager = [one for one in controls(view) if isinstance(one, Button)][8:12]
    assert [(str(one.emoji), one.disabled) for one in pager] == [
        (SUPER_PREV_EMOJI, True),
        (PREV_EMOJI, True),
        (NEXT_EMOJI, False),
        (SUPER_NEXT_EMOJI, False),
    ]
    await use(view, pager[3], member())
    assert texts(view)[0].endswith("Page 3 of 3.")
    assert [label for label, *_ in buttons(view)] == ["3", "2", "1"]
    pager = [one for one in controls(view) if isinstance(one, Button)][3:7]
    assert [one.disabled for one in pager] == [False, False, True, True]
    await use(view, pager[1], member())
    assert texts(view)[0].endswith("Page 2 of 3.")
    await use(view, pager[0], member())
    assert texts(view)[0].endswith("Page 1 of 3.")
    pager = [one for one in controls(view) if isinstance(one, Button)][8:12]
    await use(view, pager[2], member())
    assert texts(view)[0].endswith("Page 2 of 3.")


@pytest.mark.parametrize(
    "choice, names",
    [
        ("Cost, Low to High", ["**apple**", "**<@&500>**", "**Zebra**"]),
        ("Cost, High to Low", ["**Zebra**", "**<@&500>**", "**apple**"]),
        ("Name, A to Z", ["**apple**", "**<@&500>**", "**Zebra**"]),
        ("Name, Z to A", ["**Zebra**", "**<@&500>**", "**apple**"]),
    ],
)
async def test_sorting_reorders_the_list(store, choice, names):
    store.add("Zebra", cost=300)
    store.add("apple", cost=100)
    store.add("500", cost=200)
    view, it = await opened(store)
    menu = control(view, "Sort the list")
    assert [(o.label, str(o.emoji), o.default) for o in menu.options] == [
        ("Cost, Low to High", config.PRICE_UP_EMOTE, False),
        ("Cost, High to Low", config.PRICE_DOWN_EMOTE, True),
        ("Name, A to Z", config.NAME_UP_EMOTE, False),
        ("Name, Z to A", config.NAME_DOWN_EMOTE, False),
    ]
    view.page = 5
    await pick(view, "Sort the list", choice)
    assert [text.split("\n")[0] for text in texts(view)[1:]] == names
    assert f"Sorted by {choice.lower()}. Page 1 of 1." in texts(view)[0]
    assert (
        control(view, "Sort the list").options[list(shop.SORTS).index(choice)].default
    )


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
    assert texts(view)[1:] == ["**Gem**\nperk"]
    assert "Showing Server Sigils only." in texts(view)[0]
    await pick(view, "Filter by currency", "global_mora")
    assert texts(view)[1] == (
        "Nothing here is paid in Global Mora. Pick another currency in the filter."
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
    assert f"you have {MORA} **900**." in texts(view)[0]
    assert texts(view)[1] == "**Sword**\nperk\n-# 1 left"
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
    assert f"<@{BEN}>, you have" in texts(copy)[0]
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


async def test_an_expired_shop_has_no_controls_and_names_the_command(store):
    for number in range(1, 12):
        store.add(f"Item {number:02}", cost=number)
    view, it = await opened(store, admin=True)
    view.retire()
    view.draw()
    assert controls(view) == []
    assert texts(view)[1] == f"**Item 11**\nperk\n{MORA} **11**"
    assert texts(view)[-1] == "-# These controls have timed out. Run `/shop` again."
    assert shared_replies.EXPIRED not in texts(view)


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
    assert max(parts for parts, _ in sizes) == 38
    assert max(text for _, text in sizes) < 3900
    for one in view.walk_children():
        assert len(getattr(one, "label", None) or "") <= 80


async def test_a_shop_too_large_raises_when_drawn(store, monkeypatch):
    store.add("Sword")
    view, it = await opened(store)
    monkeypatch.setattr(shop, "TEXT_LIMIT", 10)
    with pytest.raises(ValueError, match="ShopView has 10 components and"):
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
    """Gives the Edit Item button of the item with this name in the list."""
    found = [
        section.accessory
        for section in panel.walk_children()
        if isinstance(section, Section)
        and section.children[0].content.startswith(f"**{name}**")
    ]
    return found[0]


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
    found = {}
    for text in texts(panel)[1:]:
        name, _, value = text.partition("\n")
        found[name.strip("*")] = value
    return found


async def test_the_panel_is_private_and_lists_every_item(store):
    store.add("Sword", cost=1500, stock=3)
    store.add("500", cost=200)
    store.add("_new_1700000000", "", 0)
    panel, it = await editing(store)
    it.response.defer.assert_awaited_once_with(ephemeral=True)
    assert it.followup.send.await_args.kwargs["ephemeral"] is True
    assert texts(panel)[0] == (
        "## Shop Items\nMembers buy these in `/shop` or with `/buy`."
    )
    assert lines(panel) == {
        "Add Item": "A new item is a title paid in Server Mora and bought once per"
        " member. Open it afterwards to sell a role or to change the rest.",
        "Sword": f"{MORA} **1,500**, `3` left",
        "@Knight": f"{MORA} **200**, unlimited",
        "Unfinished": f"{MORA} **0**, unlimited, hidden from members until it has a name",
    }
    assert [one.label for one in controls(panel)] == ["Add Item"] + ["Edit Item"] * 3
    assert ("process", GUILD) in store.calls


async def test_only_its_admin_can_use_the_panel(store):
    store.add("Sword")
    panel, it = await editing(store)
    other = member(BEN, admin=True)
    await use(panel, control(panel, "Edit Item"), other)
    other.response.send_message.assert_awaited_once_with(
        replies.NOT_YOURS, ephemeral=True
    )
    assert panel.opened is None


async def test_many_items_are_paged(store):
    for number in range(30):
        store.add(f"Item {number:02}")
    panel, it = await editing(store)
    assert panel.pages == 4
    assert control(panel, "Page 1 of 4").disabled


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
        "All Items",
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
    assert lines(panel)["Role"] == "Members who buy this get the role."
    assert control(panel, "Select a role").default_values[0].id == 500


async def test_an_opened_item_shows_every_setting(store):
    store.add("Sword", "Sharp", 1500, stock=3)
    store.rows[0][6:8] = ["+5", 1767225600]
    panel, it = await editing(store, "Sword")
    assert lines(panel) == {
        "Name": "**Sword**",
        "Role": "Members get the name as a title. Pick a role to sell the role instead.",
        "Description": "Sharp",
        "Cost": f"{MORA} **1,500**",
        "Currency": "Server Mora",
        "Stock": "`3` left\nScheduled, `5` more <t:1767225600:F> (<t:1767225600:R>)\n"
        "-# To change it later, also fill in a date such as `tomorrow 18:00` or"
        " `in 3 days`. Dates are read in UTC.",
        "Repeat Purchases": "A member can buy this once.",
        "Remove Item": "Deletes this item from the shop. Members keep what they bought.",
        "All Items": "Go back to the list of items.",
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
        "Show Items",
    ]
    assert isinstance(control(panel, "Select a role"), RoleSelect)
    await use(panel, control(panel, "Show Items"), member(admin=True))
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
    assert "Scheduled, " in lines(panel)["Stock"]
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
    assert lines(panel)["Repeat Purchases"] == "A member can buy this more than once."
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
        ("Unavailable", None, False, True),
        ("Unavailable", None, False, True),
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
    shown = texts(view)
    assert "**Unknown Role**\nperk\nUnavailable" in shown
    assert "**Sword**\nperk\nUnavailable" in shown
    assert f"**Gem**\nperk\n{MORA} **100**" in shown
    assert not any("**0**" in text for text in shown)
