"""The server shop: the /shop list with a Buy button on every item, and the private panel admins edit the items in."""

import functools
import re

import discord
from discord import app_commands
from discord.ext import commands
from discord.ui import (
    ActionRow,
    Button,
    Container,
    Section,
    Select,
    Separator,
    TextDisplay,
)

from commands.Events import buy
from commands.Events.config import (
    CURRENCY_INFO,
    SHOP_CURRENCY_FILTERS,
    SHOP_SORT_OPTIONS,
)
from commands.Events.helperFunctions import (
    add_pending_edit,
    add_shop_item,
    apply_discount,
    balance,
    get_shop_item_by_name,
    get_shop_items,
    get_user_inventory,
    process_pending_stock_edits,
    progression,
    remove_shop_item_by_name,
    update_shop_item_cost,
    update_shop_item_field,
    update_shop_item_stock_by_name,
)
from shared.Utility import panels, times
from utils.commands import SlashCommand
from utils.pagination import NEXT_EMOJI, PREV_EMOJI, SUPER_NEXT_EMOJI, SUPER_PREV_EMOJI
from utils.replies import NO, WENT_WRONG, YES, failed, listed, say

# An item is [name, description, cost, multiple, stock, currency, pending stock, pending time];
# the name is a title or a role ID, and a stock of -1 means unlimited.
EMOJIS = [emoji for _, emoji in SHOP_SORT_OPTIONS]
# Each way to order the list: what it sorts by, whether the largest comes first, its emoji.
SORTS = {
    "Cost, Low to High": ("amount", False, EMOJIS[0]),
    "Cost, High to Low": ("amount", True, EMOJIS[1]),
    "Name, A to Z": ("name", False, EMOJIS[2]),
    "Name, Z to A": ("name", True, EMOJIS[3]),
}
DEFAULT_SORT = "Cost, High to Low"
MULTIPLIERS = {"k": 10**3, "m": 10**6, "b": 10**9, "t": 10**12}
# What one message holds, the entries a page shows, and how long a name and a description are shown.
COMPONENT_LIMIT, TEXT_LIMIT, PER_PAGE = 40, 4000, 8
NAME_SHOWN, TEXT_SHOWN = 100, 200
# The longest name, description and cost an admin can type, and the largest number the database keeps.
NAME_LIMIT, DESCRIPTION_LIMIT, COST_LIMIT, LARGEST = 50, 150, 10, buy.LARGEST
QUIET = discord.AllowedMentions.none()
CHANGE = re.compile(r"([+-]?)\s*(\d{1,9})")
BAD_COST = (
    f"{NO} The cost must be a whole number from 1 to {LARGEST:,}. You can write it"
    " like `1500`, `1.5k` or `2m`."
)
BAD_STOCK = (
    f"{NO} The stock must be a whole number from 0 to {LARGEST:,}. Leave it empty for"
    " unlimited."
)
BAD_CHANGE = (
    f"{NO} A scheduled change needs a number, such as `20` to set the stock, `+5` to"
    " add or `-5` to take away."
)
BAD_NAME = f"{NO} A name can't be empty or start with `{buy.DRAFT}`."
NO_ROLE = (
    f"{NO} There is no role with that ID in this server. Pick the role under **Role**"
    " instead."
)
TAKEN = f"{NO} There is already an item with that name. Pick another name."
ITEM_GONE = f"{NO} That item is no longer in the shop."
KEEP_ROLE = (
    f"{NO} To turn this back into a title, type one with **Change Name**. Nothing was"
    " changed."
)
ADMINS_ONLY = f"{NO} You need the **Administrator** permission to edit this."


def get_currency_display(currency_type: str) -> str:
    """Gives the emoji of a currency, Mora's when the currency is unknown."""
    return CURRENCY_INFO.get(currency_type, CURRENCY_INFO["guild_mora"])["emoji"]


def parse_cost(cost_str: str) -> int:
    """Reads a cost such as `1500`, `1.5k` or `2m` as a whole number."""
    cost_lower = cost_str.lower().strip()
    if cost_lower[-1] in MULTIPLIERS:
        return int(float(cost_lower[:-1]) * MULTIPLIERS[cost_lower[-1]])
    return int(float(cost_lower))


def read_amount(text: str, largest: int = LARGEST):
    """Reads a typed cost or amount; None unless it is a whole number from 1 to `largest`."""
    try:
        amount = parse_cost(text)
    except (ValueError, IndexError, OverflowError):
        return None
    return amount if 1 <= amount <= largest else None


def currency_of(item) -> str:
    """Gives the currency a reward is paid in."""
    return buy.currency_of(item)


def is_role(name) -> bool:
    """Says whether a reward's name is a role ID."""
    return isinstance(name, int) or str(name).isdigit()


def clip(text, limit: int) -> str:
    """Gives a text short enough to show, ending before a mention or emoji it would break."""
    text = f"{text}"
    if len(text) <= limit:
        return text
    kept = text[: limit - 1]
    if kept.rfind("<") > kept.rfind(">"):
        kept = kept[: kept.rfind("<")]
    return f"{kept.rstrip()}…"


def shown_name(guild, name) -> str:
    """Gives a reward as members read it: the role's mention, or the title."""
    if not is_role(name):
        return clip(name, NAME_SHOWN)
    role = guild.get_role(int(name))
    return role.mention if role else "Unknown Role"


def plain_name(guild, name) -> str:
    """Gives a reward in plain words that ping nobody: the role's name, or the title."""
    if str(name).startswith(buy.DRAFT):
        return "Unfinished"
    if not is_role(name):
        return clip(name, NAME_SHOWN)
    role = guild.get_role(int(name))
    return f"@{clip(role.name, NAME_SHOWN)}" if role else "Unknown Role"


def sort_name(guild, name) -> str:
    """Gives what a reward is ordered by when the list is sorted by name."""
    if not is_role(name):
        return str(name).lower()
    role = guild.get_role(int(name))
    return role.name.lower() if role else ""


def wallet_line(funds: dict) -> str:
    """Gives a member's balances in words, or nothing when no currency is in use."""
    held = [
        f"{CURRENCY_INFO[currency]['emoji']} **{funds[currency]:,}**"
        for currency in CURRENCY_INFO
        if currency in funds
    ]
    return listed(held)


async def read_funds(pool, uid: int, gid: int, currencies) -> dict:
    """Gives the member's balance in each of these currencies that exists."""
    return {
        currency: await balance(pool, currency, uid, gid)
        for currency in CURRENCY_INFO
        if currency in currencies
    }


async def settle_stock(interaction) -> None:
    """Applies the scheduled stock changes that are due, in turn with purchases."""
    async with buy.purchase_lock(interaction.client, interaction.guild.id):
        await process_pending_stock_edits(interaction.client.pool, interaction.guild.id)


def is_admin(interaction) -> bool:
    """Says whether whoever pressed may edit the shop and the milestones."""
    return interaction.user.guild_permissions.administrator


def currency_menu(current, handler, panel) -> Select:
    """Gives the menu an admin picks an entry's currency from."""
    menu = Select(
        placeholder="Select a currency",
        options=[
            discord.SelectOption(
                label=info["label"],
                value=key,
                emoji=info["emoji"],
                default=key == current,
            )
            for key, info in CURRENCY_INFO.items()
        ],
    )

    async def chosen(interaction):
        await panel.act(handler, interaction, menu.values[0])

    menu.callback = chosen
    return menu


class Listing(panels.Panel):
    """A paged list members browse, sort and filter; someone else's press gives them a copy of their own, and admins get one more button."""

    apology = WENT_WRONG
    # The command that opens the list, its accent color, and the label of the button only admins get.
    command = ""
    color = discord.Color.gold()
    edit_label = ""
    sorts = SORTS
    default_sort = DEFAULT_SORT

    def __init__(self, interaction: discord.Interaction):
        super().__init__(interaction)
        self.pool = interaction.client.pool
        self.member = interaction.user
        self.admin = is_admin(interaction)
        self.sort = self.default_sort
        self.currency = "all"
        self.entries = []

    @classmethod
    async def open(cls, interaction: discord.Interaction, public=False, **state):
        """Answers with a fresh list: the command's own for everyone to see, or a copy only the member sees."""
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=not public, thinking=True)
        view = cls(interaction)
        vars(view).update(state)
        await view.load()
        view.draw()
        sent = await interaction.followup.send(
            view=view, ephemeral=not public, allowed_mentions=QUIET, wait=True
        )
        view.keep(sent.edit)
        return view

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        """Lets the member who opened the list use it; anyone else gets their own copy of the same page."""
        if interaction.user.id == self.owner_id:
            return await super().interaction_check(interaction)
        await type(self).open(
            interaction, sort=self.sort, currency=self.currency, page=self.page
        )
        return False

    async def hold(self, interaction: discord.Interaction) -> None:
        """Acknowledges a press and keeps the member as Discord sent them now, with their roles and permissions."""
        await super().hold(interaction)
        self.member = interaction.user
        self.admin = is_admin(interaction)

    def currency_of(self, entry) -> str:
        """Gives the currency of an entry."""
        raise NotImplementedError

    def amount_of(self, entry) -> int:
        """Gives the number an entry is ordered by: its cost or its threshold."""
        raise NotImplementedError

    def name_of(self, entry):
        """Gives the stored name of an entry: a title or a role ID."""
        raise NotImplementedError

    def heading(self) -> str:
        """Gives the title and what the member has."""
        raise NotImplementedError

    def nothing(self) -> str:
        """Gives the sentence shown in place of the entries when there are none."""
        raise NotImplementedError

    def row(self, entry):
        """Gives one entry as a component; without a control once the list has expired."""
        raise NotImplementedError

    def shown(self) -> list:
        """Gives the entries in the chosen currency, in the chosen order."""
        kept = [
            entry
            for entry in self.entries
            if self.currency in ("all", self.currency_of(entry))
        ]
        by, largest_first, _ = self.sorts.get(self.sort, self.sorts[self.default_sort])
        if by == "amount":
            return sorted(kept, key=self.amount_of, reverse=largest_first)
        return sorted(
            kept,
            key=lambda entry: sort_name(self.guild, self.name_of(entry)),
            reverse=largest_first,
        )

    def where(self) -> str:
        """Gives the small line saying the order, the filter and the page."""
        parts = [f"Sorted by {self.sort.lower()}."]
        if self.currency != "all":
            only = CURRENCY_INFO[self.currency]["filter_label"]
            parts.append(f"Showing {only} only.")
        parts.append(f"Page {self.page + 1} of {self.pages}.")
        return "-# " + " ".join(parts)

    def draw(self) -> None:
        """Builds the list from what `load` read; ValueError when Discord would refuse it."""
        self.clear_items()
        shown = self.shown()
        self.pages = max(1, -(-len(shown) // PER_PAGE))
        self.page = max(0, min(self.page, self.pages - 1))
        frame = Container(accent_color=self.color)
        top = self.heading()
        if shown:
            top += f"\n{self.where()}"
        frame.add_item(TextDisplay(top))
        for entry in shown[self.page * PER_PAGE : (self.page + 1) * PER_PAGE]:
            frame.add_item(self.row(entry))
        if not shown:
            frame.add_item(TextDisplay(self.nothing()))
        rows = [] if self.expired else self.controls()
        if rows or self.expired:
            frame.add_item(Separator())
        if self.expired:
            again = SlashCommand(self.command)
            frame.add_item(
                TextDisplay(f"-# These controls have timed out. Run {again} again.")
            )
        for one in rows:
            frame.add_item(one)
        self.add_item(frame)
        self.measure()

    def measure(self) -> None:
        """Raises ValueError when the list would not fit one message."""
        parts = list(self.walk_children())
        text = sum(len(one.content) for one in parts if isinstance(one, TextDisplay))
        if len(parts) > COMPONENT_LIMIT or text > TEXT_LIMIT:
            raise ValueError(
                f"{type(self).__name__} has {len(parts)} components and {text}"
                f" characters; Discord takes {COMPONENT_LIMIT} and {TEXT_LIMIT}."
            )

    def controls(self) -> list:
        """Gives the rows under the entries: the pages, the order, the currency, and the admins' button."""
        rows = []
        if self.pages > 1:
            rows.append(self.pager())
        if self.entries:
            rows.append(ActionRow(self.sort_menu()))
            rows.append(ActionRow(self.currency_filter()))
        if self.admin:
            rows.append(ActionRow(self.button(self.edit_label, self.edit)))
        return rows

    def pager(self) -> ActionRow:
        """Gives the row that goes to the first, previous, next and last page."""
        last = self.pages - 1
        steps = (
            (SUPER_PREV_EMOJI, 0, self.page == 0),
            (PREV_EMOJI, self.page - 1, self.page == 0),
            (NEXT_EMOJI, self.page + 1, self.page == last),
            (SUPER_NEXT_EMOJI, last, self.page == last),
        )
        return ActionRow(
            *(
                self.button(
                    None, functools.partial(self.go, page), emoji=emoji, disabled=off
                )
                for emoji, page, off in steps
            )
        )

    async def go(self, page: int, interaction: discord.Interaction) -> None:
        """Shows another page."""
        self.page = page

    def menu(self, placeholder, options, handler) -> Select:
        """Gives a menu that runs `handler(interaction, value)` and shows the list again."""
        made = Select(placeholder=placeholder, options=options)

        async def chosen(interaction):
            await self.act(handler, interaction, made.values[0])

        made.callback = chosen
        return made

    def sort_menu(self) -> Select:
        """Gives the menu that orders the list."""
        options = [
            discord.SelectOption(label=label, emoji=emoji, default=label == self.sort)
            for label, (_, _, emoji) in self.sorts.items()
        ]
        return self.menu("Sort the list", options, self.set_sort)

    def currency_filter(self) -> Select:
        """Gives the menu that keeps the entries of one currency."""
        options = [
            discord.SelectOption(
                label="All Currencies",
                value="all",
                emoji=dict(SHOP_CURRENCY_FILTERS).get("All currencies"),
                default=self.currency == "all",
            )
        ] + [
            discord.SelectOption(
                label=info["filter_label"],
                value=key,
                emoji=info["emoji"],
                default=self.currency == key,
            )
            for key, info in CURRENCY_INFO.items()
        ]
        return self.menu("Filter by currency", options, self.set_currency)

    async def set_sort(self, interaction, value) -> None:
        """Orders the list another way, from its first page."""
        self.sort, self.page = value, 0

    async def set_currency(self, interaction, value) -> None:
        """Keeps one currency, or all of them, from the first page."""
        self.currency, self.page = value, 0

    async def edit(self, interaction: discord.Interaction) -> None:
        """Opens the private panel admins edit the entries in."""
        raise NotImplementedError


class ShopView(Listing):
    """The /shop list: every item with a button that buys it."""

    command = "shop"
    edit_label = "Edit Shop"

    async def load(self) -> None:
        """Reads the items for sale and what the member has to spend."""
        pool, gid, uid = self.pool, self.guild.id, self.owner_id
        items = await get_shop_items(pool, gid)
        self.entries = [buy.read_item(item) for item in items if not buy.is_draft(item)]
        row = await progression(pool, gid, uid, "shop_discount")
        self.discount = min(50, (row["shop_discount"] or 0) if row else 0)
        self.owned = {held[0] for held in await get_user_inventory(pool, uid, gid)}
        used = {currency_of(item) for item in self.entries}
        self.funds = await read_funds(pool, uid, gid, used)

    @classmethod
    async def open(cls, interaction: discord.Interaction, public=False, **state):
        """Applies the stock changes that are due, then answers with a fresh shop."""
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=not public, thinking=True)
        await settle_stock(interaction)
        return await super().open(interaction, public, **state)

    def currency_of(self, entry) -> str:
        """Gives the currency an item is paid in."""
        return currency_of(entry)

    def amount_of(self, entry) -> int:
        """Gives an item's cost before any discount, nothing for one that cannot be read."""
        return buy.cost_of(entry) or 0

    def name_of(self, entry):
        """Gives an item's stored name."""
        return entry[0]

    def heading(self) -> str:
        """Gives the shop's title, the member's balances and their discount."""
        lines = [f"## {clip(self.guild.name, NAME_SHOWN)}'s Shop"]
        if self.funds:
            lines.append(f"{self.member.mention}, you have {wallet_line(self.funds)}.")
        if self.discount > 0 and self.entries:
            lines.append(f"Your {self.discount}% discount is already in the prices.")
        return "\n".join(lines)

    def nothing(self) -> str:
        """Says the shop is empty, or that the filter left nothing."""
        if self.entries:
            only = CURRENCY_INFO[self.currency]["filter_label"]
            return (
                f"Nothing here is paid in {only}. Pick another currency in the filter."
            )
        if self.admin and not self.expired:
            return (
                "There is nothing for sale yet. Add the first item with **Edit Shop**."
            )
        return "There is nothing for sale yet."

    def price(self, item) -> int:
        """Gives what this member pays for an item, or None for a price that cannot be charged."""
        cost = buy.cost_of(item)
        return None if cost is None else apply_discount(cost, self.discount)

    def details(self, item) -> str:
        """Gives the small line under an item: what is left, whether it can be bought again, the price before the discount."""
        parts = []
        if item[4] == 0:
            parts.append("sold out")
        elif item[4] > 0:
            parts.append(f"{item[4]:,} left")
        if item[3]:
            parts.append("can be bought more than once")
        if (self.price(item) or 0) < (buy.cost_of(item) or 0):
            parts.append(f"was {buy.cost_of(item):,}")
        text = ", ".join(parts)
        return f"\n-# {text[0].upper()}{text[1:]}" if text else ""

    def buy_button(self, item) -> Button:
        """Gives the button showing an item's price: green when the member can buy it, grey and off when they cannot."""
        name, cost = item[0], self.price(item)
        role = buy.role_of(self.guild, name)
        funds = self.funds.get(currency_of(item), -1)
        stopped = buy.blocker(item, role, self.member, self.owned, funds, cost)
        emoji, label = get_currency_display(currency_of(item)), f"{cost or 0:,}"
        if stopped == buy.BROKEN:
            emoji, label = None, "Unavailable"
        elif stopped == buy.OWNED and role is not None:
            stopped, emoji, label = None, None, "Restore Role"
        elif stopped in (buy.HELD, buy.OWNED):
            emoji, label = None, "Owned"
        elif stopped == buy.SOLD:
            emoji, label = None, "Sold Out"
        return self.button(
            label,
            functools.partial(self.buy_item, name),
            discord.ButtonStyle.secondary if stopped else discord.ButtonStyle.success,
            emoji=emoji,
            disabled=bool(stopped),
        )

    def row(self, item):
        """Gives one item with its Buy button, or with its price in words once the shop has expired."""
        text = f"**{shown_name(self.guild, item[0])}**"
        if f"{item[1]}".strip():
            text += f"\n{clip(item[1], TEXT_SHOWN)}"
        text += self.details(item)
        if self.expired:
            cost = self.price(item)
            price = f"{get_currency_display(currency_of(item))} **{cost or 0:,}**"
            if cost is None or (
                str(item[0]).isdigit() and buy.role_of(self.guild, item[0]) is None
            ):
                price = "Unavailable"
            return TextDisplay(f"{text}\n{price}")
        return Section(text, accessory=self.buy_button(item))

    async def buy_item(self, name, interaction: discord.Interaction) -> None:
        """Runs the purchase /buy runs; the shop stays usable while the question is open, and is drawn again after."""
        self.running -= 1
        try:
            await buy.checkout(interaction, name)
        finally:
            self.running += 1

    async def refresh(self, interaction: discord.Interaction = None) -> None:
        """Applies the stock changes that are due, then draws the shop again."""
        if interaction and not self.expired:
            await settle_stock(interaction)
        await super().refresh(interaction)

    async def edit(self, interaction: discord.Interaction) -> None:
        """Opens the admin panel for whoever may edit the shop."""
        if not is_admin(interaction):
            return await say(interaction, ADMINS_ONLY)
        await ShopAdmin.open(interaction)


def cost_box(item) -> str:
    """Gives the cost the Change Cost form starts with: the stored one, or nothing when it cannot be charged or does not fit the box."""
    cost = buy.cost_of(item)
    return "" if cost is None or len(f"{cost}") > COST_LIMIT else f"{cost}"


def cost_words(item) -> str:
    """Gives an item's stored cost in words, as it is stored when it is no number that can be charged."""
    cost = buy.cost_of(item)
    return f"`{clip(item[2], NAME_LIMIT)}`" if cost is None else f"**{cost:,}**"


def stock_words(item) -> str:
    """Gives an item's stock in words."""
    return "Unlimited" if item[4] == -1 else f"`{item[4]:,}` left"


def change_words(change: str) -> str:
    """Gives a scheduled stock change in words."""
    found = CHANGE.fullmatch(f"{change}".strip())
    if not found:
        return f"`{clip(change, NAME_LIMIT)}`"
    amount = int(found[2])
    if found[1] == "+":
        return f"`{amount:,}` more"
    if found[1] == "-":
        return f"`{amount:,}` fewer"
    return f"set to `{amount:,}`"


class ShopAdmin(panels.Panel):
    """The private panel admins edit the shop in: the list of items, and one item's settings once it is opened."""

    title = "Shop Items"
    intro = (
        f"Members buy these in {SlashCommand('shop')} or with {SlashCommand('buy')}."
    )
    apology = WENT_WRONG
    status = False

    def __init__(self, interaction: discord.Interaction):
        super().__init__(interaction)
        self.pool = interaction.client.pool
        # The stored name of the item whose settings are shown; None shows the list.
        self.opened = None

    @classmethod
    async def open(cls, interaction: discord.Interaction):
        """Applies the stock changes that are due, then opens the panel."""
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)
        await settle_stock(interaction)
        return await super().open(interaction)

    async def load(self) -> None:
        """Reads the server's items."""
        items = await get_shop_items(self.pool, self.guild.id)
        self.items = [buy.read_item(item) for item in items]
        self.item = next((one for one in self.items if one[0] == self.opened), None)
        if self.item is None:
            self.opened = None

    def settings(self) -> list:
        """Lists the items, or the settings of the opened one."""
        if self.item:
            return self.item_settings(self.item)
        boxes = [
            panels.box("Name", max_length=NAME_LIMIT),
            panels.box("Description", max_length=DESCRIPTION_LIMIT),
            panels.box("Cost", max_length=COST_LIMIT),
            panels.box("Stock, empty for unlimited", required=False, max_length=10),
        ]
        rows = [
            panels.Setting(
                "Add Item",
                f"A new item is a title paid in {CURRENCY_INFO['guild_mora']['label']}"
                " and bought once per member. Open it afterwards to sell a role or to"
                " change the rest.",
                self.form("Add Item", "Add Item", boxes, self.create),
            )
        ]
        for item in self.items:
            hidden = ", hidden from members until it has a name"
            rows.append(
                panels.Setting(
                    plain_name(self.guild, item[0]),
                    f"{get_currency_display(currency_of(item))} {cost_words(item)},"
                    f" {stock_words(item).lower()}"
                    f"{hidden if buy.is_draft(item) else ''}",
                    self.button(
                        "Edit Item", functools.partial(self.open_item, item[0])
                    ),
                )
            )
        return rows

    def item_settings(self, item) -> list:
        """Lists one item's name, role, description, cost, currency, stock and repeat purchases, and the ways out."""
        name, role = str(item[0]), None
        if is_role(name):
            role = self.guild.get_role(int(name))
        draft = buy.is_draft(item)
        typed = "" if draft or is_role(name) else name
        stock = "" if item[4] == -1 else str(item[4])
        when = [
            panels.box(
                "Stock, empty for unlimited", stock, required=False, max_length=10
            ),
            panels.box("Change On, empty for now", required=False, max_length=40),
        ]
        scheduled = ""
        if len(item) > 7 and item[6] is not None and item[7] is not None:
            scheduled = (
                f"\nScheduled, {change_words(item[6])} <t:{int(item[7])}:F>"
                f" (<t:{int(item[7])}:R>)"
            )
        return [
            panels.Setting(
                "Name",
                "Not set" if draft else f"**{shown_name(self.guild, name)}**",
                self.form(
                    "Change Name",
                    "Name",
                    [panels.box("Name", typed, max_length=NAME_LIMIT)],
                    self.rename,
                ),
            ),
            panels.Setting(
                "Role",
                (
                    "Members who buy this get the role."
                    if is_role(name)
                    else "Members get the name as a title. Pick a role to sell the"
                    " role instead."
                ),
                self.role_select(self.set_role, role and role.id),
            ),
            panels.Setting(
                "Description",
                clip(item[1], TEXT_SHOWN) if f"{item[1]}".strip() else "Not set",
                self.form(
                    "Change Description",
                    "Description",
                    [
                        panels.box(
                            "Description",
                            f"{item[1]}"[:DESCRIPTION_LIMIT],
                            max_length=DESCRIPTION_LIMIT,
                        )
                    ],
                    self.set_description,
                ),
            ),
            panels.Setting(
                "Cost",
                f"{get_currency_display(currency_of(item))} {cost_words(item)}",
                self.form(
                    "Change Cost",
                    "Cost",
                    [panels.box("Cost", cost_box(item), max_length=COST_LIMIT)],
                    self.set_cost,
                ),
            ),
            panels.Setting(
                "Currency",
                CURRENCY_INFO.get(currency_of(item), {}).get("label", "Not set"),
                currency_menu(currency_of(item), self.set_currency, self),
            ),
            panels.Setting(
                "Stock",
                f"{stock_words(item)}{scheduled}\n-# To change it later, also fill in"
                " a date such as `tomorrow 18:00` or `in 3 days`. Dates are read in"
                " UTC.",
                self.form("Change Stock", "Stock", when, self.set_stock),
            ),
            panels.Setting(
                "Repeat Purchases",
                (
                    "A member can buy this more than once."
                    if item[3]
                    else "A member can buy this once."
                ),
                self.button(
                    "Allow Once" if item[3] else "Allow Repeats", self.toggle_repeat
                ),
            ),
            panels.Setting(
                "Remove Item",
                "Deletes this item from the shop. Members keep what they bought.",
                self.button("Remove Item", self.remove, discord.ButtonStyle.danger),
            ),
            panels.Setting(
                "All Items",
                "Go back to the list of items.",
                self.button("Show Items", self.close_item),
            ),
        ]

    async def open_item(self, name, interaction) -> None:
        """Shows one item's settings."""
        self.opened = name

    async def close_item(self, interaction) -> None:
        """Shows the list of items again."""
        self.opened = None

    async def current(self, interaction):
        """Gives the opened item as stored now, or says it is gone and gives None."""
        item = self.opened is not None and buy.read_item(
            await get_shop_item_by_name(self.pool, self.guild.id, self.opened)
        )
        if not item:
            await say(interaction, ITEM_GONE)
            return None
        return item

    async def name_problem(self, name: str, current=None):
        """Gives why a typed name cannot be used, or None."""
        if not name or name.startswith(buy.DRAFT):
            return BAD_NAME
        if name.isdigit() and not self.guild.get_role(int(name)):
            return NO_ROLE
        if name != current and await get_shop_item_by_name(
            self.pool, self.guild.id, name
        ):
            return TAKEN
        return None

    @staticmethod
    def read_stock(text: str):
        """Reads a typed stock: -1 for unlimited, a number from 0, or None when it cannot be read."""
        text = text.strip()
        if text in ("", "-1"):
            return -1
        try:
            stock = int(text)
        except ValueError:
            return None
        return stock if 0 <= stock <= LARGEST else None

    async def create(self, interaction, name, description, cost, stock) -> None:
        """Adds a complete item and shows its settings."""
        name, description = name.strip(), description.strip()
        problem = await self.name_problem(name)
        amount, left = read_amount(cost), self.read_stock(stock)
        if not problem and not description:
            problem = f"{NO} The description can't be empty."
        if not problem and amount is None:
            problem = BAD_COST
        if not problem and left is None:
            problem = BAD_STOCK
        if problem:
            return await say(interaction, problem)
        await add_shop_item(
            self.pool, self.guild.id, name, description, str(amount), False, left
        )
        self.opened = name

    async def rename(self, interaction, typed) -> None:
        """Saves a new name: a title, or the ID of a role of this server."""
        typed = typed.strip()
        item = await self.current(interaction)
        if not item:
            return
        problem = await self.name_problem(typed, item[0])
        if problem:
            return await say(interaction, problem)
        await update_shop_item_field(self.pool, self.guild.id, item[0], "name", typed)
        self.opened = typed

    async def set_role(self, interaction, role) -> None:
        """Sells the picked role in place of the title."""
        item = await self.current(interaction)
        if not item:
            return
        if role is None:
            if is_role(item[0]):
                await say(interaction, KEEP_ROLE)
            return
        await self.rename(interaction, str(role.id))

    async def set_description(self, interaction, typed) -> None:
        """Saves the description."""
        item = await self.current(interaction)
        if not item:
            return
        if not typed.strip():
            return await say(interaction, f"{NO} The description can't be empty.")
        await update_shop_item_field(
            self.pool, self.guild.id, item[0], "description", typed.strip()
        )

    async def set_cost(self, interaction, typed) -> None:
        """Saves the cost, as text the way it is stored."""
        item = await self.current(interaction)
        if not item:
            return
        amount = read_amount(typed)
        if amount is None:
            return await say(interaction, BAD_COST)
        await update_shop_item_cost(self.pool, self.guild.id, item[0], str(amount))

    async def set_currency(self, interaction, value) -> None:
        """Saves the currency the item is paid in."""
        item = await self.current(interaction)
        if item and value in CURRENCY_INFO:
            await update_shop_item_field(
                self.pool, self.guild.id, item[0], "currency_type", value
            )

    async def set_stock(self, interaction, typed, when) -> None:
        """Sets the stock now, or schedules the change when a date is given."""
        item = await self.current(interaction)
        if not item:
            return
        typed = typed.strip()
        if not when.strip():
            stock = self.read_stock(typed)
            if stock is None:
                return await say(interaction, BAD_STOCK)
            return await update_shop_item_stock_by_name(
                self.pool, self.guild.id, item[0], stock
            )
        if not CHANGE.fullmatch(typed):
            return await say(interaction, BAD_CHANGE)
        try:
            due = times.parse_when(when, future=True)
        except times.Unreadable as error:
            return await say(interaction, str(error))
        await add_pending_edit(
            self.pool, self.guild.id, item[0], typed, int(due.timestamp())
        )

    async def toggle_repeat(self, interaction) -> None:
        """Switches whether the item can be bought more than once."""
        item = await self.current(interaction)
        if item:
            await update_shop_item_field(
                self.pool, self.guild.id, item[0], "multiple", not item[3]
            )

    async def remove(self, interaction) -> None:
        """Asks, then deletes the item and shows the list."""
        item = await self.current(interaction)
        if not item:
            return
        shown = plain_name(self.guild, item[0])
        press = await self.ask(
            interaction,
            f"Remove **{shown}** from the shop? Members keep what they already bought.",
            "Remove Item",
        )
        if press is None:
            return
        await press.response.defer()
        await remove_shop_item_by_name(self.pool, self.guild.id, item[0])
        self.opened = None
        await press.edit_original_response(content=f"{YES} Item removed.", view=None)


class Shop(commands.Cog):
    """The /shop command."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(name="shop", description="Browse the server shop and buy")
    async def shop(self, interaction: discord.Interaction) -> None:
        await ShopView.open(interaction, public=True)

    @shop.error
    async def shop_error(self, interaction: discord.Interaction, error):
        """Tells the member the shop could not be opened."""
        await failed(interaction, error)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Shop(bot))
