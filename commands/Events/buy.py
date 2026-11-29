"""Buying from the server shop: the one purchase path that /buy and the Buy buttons of /shop both go through."""

import asyncio
import contextlib
import dataclasses
import datetime
import logging
import time

import discord
from discord import app_commands
from discord.ext import commands

from commands.Events.config import (
    BALANCE_COMMAND,
    CURRENCY_INFO,
    HAPPY_EMOTE,
    HMM_EMOTE,
    MORA_TO_XP_RATIO,
    NO_STOCK_EMOTE,
    REPLY_EMOTE,
    SHRUG_EMOTE,
    SIGILS_TO_XP_RATIO,
    THINK_EMOTE,
)
from commands.Events.helperFunctions import (
    DRAFT,
    TierRewardsView,
    apply_discount,
    balance,
    get_shop_discount,
    get_shop_item_by_name,
    get_shop_items,
    get_user_inventory,
    process_pending_stock_edits,
    sell_shop_item,
)
from utils.commands import SlashCommand
from utils.replies import CANCELLED, NO, SUPPORT, YES, Confirm, failed, say

XIANYUN = 1344543366372655164
REBUY_WAIT = 60 * 60 * 24 * 45
LIMITED_WORDS = ("welkin", "pass", "voucher", "nitro")
EXPIRES_AFTER = 15 * 60 - 30
# How many seconds Discord gets to give a role before the sale is undone.
ROLE_WAIT = 15
ROLE_SALES = 4
# The largest cost the inventory keeps.
LARGEST = 2**31 - 1
# How much of an item's description the question shows.
ABOUT_SHOWN = 200
# What stands in the way of a purchase, in the order it is checked.
HELD, BROKEN, SOLD, SHORT, OWNED = "held", "broken", "sold", "short", "owned"

NOT_CHARGED = (
    f"{NO} Something went wrong on our side, so your purchase didn't go through and "
    f"you were not charged. Please try again; if it keeps happening, tell us in the [support server]({SUPPORT})."
)
UNPOSTED = f"{YES} Your purchase went through. I couldn't post the receipt in this channel, so here it is."
UNANSWERED = f"{NO} This timed out, so nothing was bought. Press the price again or run {SlashCommand('buy')} to try again."
log = logging.getLogger("fischl")


@dataclasses.dataclass
class Offer:
    """A purchase that can go ahead: the item, what this member pays for it and what they have."""

    item: list
    cost: int
    currency: str
    funds: int
    discount: int
    role: discord.Role = None


@dataclasses.dataclass
class Outcome:
    """How a purchase ended: the embed to show, and the Earned Tiers view when it went through."""

    embed: discord.Embed
    bought: bool = False
    view: discord.ui.View = None
    timestamp: int = None


def get_currency_display(currency_type: str) -> str:
    """Gives the emoji of a currency, Mora's when the currency is unknown."""
    return CURRENCY_INFO.get(currency_type, CURRENCY_INFO["guild_mora"])["emoji"]


def format_discounted_price(
    original_cost: int,
    discounted_cost: int,
    discount_percent: int,
    currency_type: str = "guild_mora",
) -> str:
    """Writes a price, with the old one struck through when a discount lowers it."""
    currency_display = get_currency_display(currency_type)
    if discount_percent <= 0 or discounted_cost >= original_cost:
        return f"{currency_display} **{original_cost:,}**"
    return f"{currency_display} ~~**{original_cost:,}**~~ ➜ **{discounted_cost:,}** (-{discount_percent}%)"


def mention(name: str) -> str:
    """Writes an item as a role mention when its name is a role ID."""
    return f"<@&{name}>" if str(name).isdigit() else str(name)


def is_draft(item) -> bool:
    """Says whether an item is an unnamed leftover of the old editor."""
    return str(item[0]).startswith(DRAFT)


def currency_of(item) -> str:
    """Gives the currency an item is paid in."""
    return item[5] if len(item) > 5 else "guild_mora"


def role_of(guild, name):
    """Gives the role an item stands for, or None when it is a title or the role is gone."""
    return guild.get_role(int(name)) if str(name).isdigit() else None


def cost_of(item):
    """Gives an item's cost before any discount, or None when it is no number the inventory can keep."""
    try:
        cost = int(item[2])
    except (TypeError, ValueError):
        return None
    return cost if 0 <= cost <= LARGEST else None


def read_item(item):
    """Gives a stored item with a missing stock read as unlimited; None stays None."""
    if item is not None and len(item) > 4 and item[4] is None:
        item[4] = -1
    return item


def purchase_lock(bot, guild_id: int) -> asyncio.Lock:
    """Gives the lock every purchase in one server is made under; the locks are kept on the bot so every file sees the same ones."""
    locks = vars(bot).setdefault("purchase_locks", {})
    return locks.setdefault(guild_id, asyncio.Lock())


def role_slots(bot) -> asyncio.Semaphore:
    """Gives the limit on role sales made at once in the whole bot; each holds a database connection while Discord answers, and the rest of the pool stays free for everything else."""
    return vars(bot).setdefault("role_slots", asyncio.Semaphore(ROLE_SALES))


def blocker(item, role, member, owned, funds: int, cost):
    """Gives what stops this member from buying the item (HELD, BROKEN, SOLD, SHORT or OWNED), or None; `cost` is None for a price that cannot be charged."""
    if role is not None and role in member.roles:
        return HELD
    if cost is None or (role is None and str(item[0]).isdigit()):
        return BROKEN
    if len(item) > 4 and item[4] == 0:
        return SOLD
    if funds < cost:
        return SHORT
    if item[0] in owned and not (len(item) > 3 and item[3]):
        return OWNED
    return None


async def purchase_autocomplete(
    interaction: discord.Interaction,
    current: str,
):
    """Suggests shop items whose name, or role name, contains what was typed."""
    choices = []
    for reward in await get_shop_items(interaction.client.pool, interaction.guild.id):
        name = str(reward[0])
        if is_draft(reward):
            continue
        role = interaction.guild.get_role(int(name)) if name.isdigit() else None
        if name.isdigit():
            display_name = f"Role: {role.name}" if role else "Unknown Role"
        else:
            display_name = name
        label = CURRENCY_INFO.get(reward[5], CURRENCY_INFO["guild_mora"])["label"]
        if current.lower() in name.lower() or (
            role and current.lower() in role.name.lower()
        ):
            choices.append(
                app_commands.Choice(
                    name=f"{display_name} ({reward[2]} {label})"[:100], value=name
                )
            )
    return choices[:25]


async def funds_of(pool, uid, gid, currency_type) -> int:
    """Gives how much of a currency the member has; less than nothing for a currency that does not exist."""
    if currency_type not in CURRENCY_INFO:
        return -1
    return await balance(pool, currency_type, uid, gid)


def refusal(title, description) -> Outcome:
    """Gives the red notice that a purchase did not happen."""
    return Outcome(
        discord.Embed(title=title, description=description, color=discord.Color.red())
    )


def not_found(name) -> Outcome:
    """Gives the notice that the shop has no such item."""
    return refusal(
        "Item Not Found",
        f"**{mention(name)}** isn't in this server's shop. Open {SlashCommand('shop')} to see what is.",
    )


def sold_out(name) -> Outcome:
    """Gives the notice that none is left."""
    return refusal(
        f"{NO_STOCK_EMOTE} Out of Stock",
        f"**{mention(name)}** is out of stock. Ask an admin to restock it.",
    )


def short(name, currency_type) -> Outcome:
    """Gives the notice that the member cannot pay."""
    currency_display = get_currency_display(currency_type)
    return refusal(
        f"{SHRUG_EMOTE} Not Enough {currency_display}",
        f"You don't have enough {currency_display} for **{mention(name)}**. Check your balance with {SlashCommand(BALANCE_COMMAND)}.",
    )


async def next_rebuy_time(interaction, name):
    """Gives when a limited Xianyun item can be bought again, None when it can be now."""
    async with interaction.client.pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT title, description, timestamp FROM minigame_inventory WHERE uid = $1 AND gid = $2 AND title = $3 ORDER BY timestamp DESC LIMIT 10",
            interaction.user.id,
            interaction.guild.id,
            name,
        )
    current_time = time.time()
    for row in rows:
        desc = (row["description"] or "").lower()
        if not any(keyword in desc for keyword in LIMITED_WORDS):
            continue
        bought = row["timestamp"]
        bought = int(bought.timestamp() if hasattr(bought, "timestamp") else bought)
        if current_time - bought < REBUY_WAIT:
            return REBUY_WAIT + bought
    return None


async def give_role(member, role) -> bool:
    """Gives the member a role; False when Discord refuses."""
    try:
        await member.add_roles(role)
    except discord.HTTPException:
        return False
    return True


def no_role(role) -> Outcome:
    """Gives the notice that the role could not be given, so nothing was charged."""
    return refusal(
        "Role Not Given",
        f"I couldn't give you the {role.mention} role, so you were not charged. Ask an admin to move my role above it.",
    )


def unsold(problem, name, currency_type, role) -> Outcome:
    """Gives the notice for a sale the database or Discord turned down; nothing was charged."""
    if problem == "role":
        return no_role(role)
    if problem == "sold":
        return sold_out(name)
    if problem == "short":
        return short(name, currency_type)
    return not_found(name)


async def review(interaction, name, buyer=None):
    """Checks a purchase against the shop, the member's roles, items and balance; gives (Offer, None) or (None, the refusal). `buyer` is the member as Discord has them now, when their roles were read again."""
    pool, guild = interaction.client.pool, interaction.guild
    user = buyer or interaction.user
    if guild.id == XIANYUN:
        again = await next_rebuy_time(interaction, name)
        if again is not None:
            return None, refusal(
                "<:keksweat:1381225834110652497> Miss Xianyun wants to give someone else a chance!",
                f"You bought **{name}** recently. You can buy it again <t:{again}:R>.",
            )

    role = role_of(guild, name)
    item = read_item(await get_shop_item_by_name(pool, guild.id, name))
    held = role is not None and role in user.roles
    if not held and (item is None or is_draft(item)):
        return None, not_found(name)
    if held:
        return None, refusal(
            f"{HMM_EMOTE} Already Owned",
            f"You already have the {role.mention} role. Unlike some titles, a role can only be bought **once**.",
        )

    if role is None and str(name).isdigit():
        return None, refusal(
            "Item Not Available",
            f"The role this item gives no longer exists, so it can't be bought. Ask an admin to fix it in {SlashCommand('shop')}.",
        )
    if cost_of(item) is None:
        return None, refusal(
            "Item Not Available",
            f"**{mention(name)}** has a price I can't charge, so it can't be bought. Ask an admin to change its cost in {SlashCommand('shop')}.",
        )
    currency_type = currency_of(item)
    discount = await get_shop_discount(pool, guild.id, user.id)
    cost = apply_discount(cost_of(item), discount)
    funds = await funds_of(pool, user.id, guild.id, currency_type)
    owned = {row[0] for row in await get_user_inventory(pool, user.id, guild.id)}
    stopped = blocker(item, role, user, owned, funds, cost)
    if stopped == SOLD:
        return None, sold_out(name)
    if stopped == SHORT:
        return None, short(name, currency_type)
    if stopped == OWNED and role is None:
        return None, refusal(
            f"{HMM_EMOTE} Already Owned",
            f"You already own **{mention(name)}**, and this title can only be bought once. If you think this is a mistake, contact a server admin.",
        )
    if stopped == OWNED:
        if not await give_role(user, role):
            return None, no_role(role)
        return None, refusal(
            f"{HMM_EMOTE} Already Owned",
            f"You already bought {role.mention}, so I gave you the role back at no cost.",
        )
    return Offer(item, cost, currency_type, funds, discount, role), None


async def save_link(interaction, link, name, timestamp):
    """Stores the purchase message's link with the bought item."""
    try:
        async with interaction.client.pool.acquire() as conn:
            await conn.execute(
                "UPDATE minigame_inventory SET link = $3 WHERE uid = $1 AND gid = $2 AND title = $4 AND timestamp = $5",
                interaction.user.id,
                interaction.guild.id,
                link,
                name,
                timestamp,
            )
    except Exception as error:
        log.error("Could not save the link of a purchase", exc_info=error)


async def reward_purchase(interaction, xp):
    """Counts the purchase for quests and pays its XP; gives the view that shows the tiers it earned."""
    from commands.Events.games.common import add_xp
    from commands.Events.quests import update_quest
    from commands.Events.trackData import check_tier_rewards

    await update_quest(
        interaction.user.id,
        interaction.guild.id,
        interaction.channel.id,
        {"purchase_items": 1},
        interaction.client,
    )
    _, old_xp, new_xp = await add_xp(
        interaction.user.id, interaction.guild.id, xp, interaction.client
    )
    free_embed, elite_embed = await check_tier_rewards(
        guild_id=interaction.guild.id,
        user_id=interaction.user.id,
        old_xp=old_xp,
        new_xp=new_xp,
        channel=interaction.channel,
        client=interaction.client,
        pool=interaction.client.pool,
    )
    return TierRewardsView(free_embed, elite_embed)


def receipt(user, name, cost, currency_type, xp) -> discord.Embed:
    """Gives the public notice of a finished purchase."""
    embed = discord.Embed(
        title=f"{HAPPY_EMOTE} Purchase Complete",
        description=f"**{mention(name)}** for {get_currency_display(currency_type)} **{cost:,}**",
        color=discord.Color.green(),
    )
    if xp is not None:
        embed.description += f"\n{REPLY_EMOTE} *Earned `{xp:,}` XP from this purchase.*"
    embed.set_author(name=user.display_name, icon_url=user.display_avatar.url)
    return embed


async def take_back(user, role) -> None:
    """Removes the role of a sale that was not paid; one that stays is logged so it can be removed by hand."""
    try:
        await asyncio.wait_for(user.remove_roles(role), ROLE_WAIT)
    except BaseException as error:
        log.exception("Unpaid role %s stayed with member %s", role.id, user.id)
        if not isinstance(error, Exception):
            raise


async def purchase(interaction, name) -> Outcome:
    """Checks the purchase again against the roles the member has now, then gives the role and writes the payment, the item and the stock in one transaction; a sale that fails takes the role back. Call it under `purchase_lock`."""
    pool, user, guild = interaction.client.pool, interaction.user, interaction.guild
    age = datetime.datetime.now(datetime.timezone.utc) - interaction.created_at
    if age.total_seconds() > EXPIRES_AFTER:
        return refusal(
            "Purchase Expired",
            "Your purchase request timed out, so you were not charged. Please try again.",
        )
    await process_pending_stock_edits(pool, guild.id)
    if role_of(guild, name) is not None:
        user = await asyncio.wait_for(guild.fetch_member(user.id), ROLE_WAIT)
    offer, refused = await review(interaction, name, user)
    if refused:
        return refused
    item, cost, role = offer.item, offer.cost, offer.role

    given = []

    async def grant():
        given.append(role)
        return await asyncio.wait_for(give_role(user, role), ROLE_WAIT)

    timestamp = int(time.mktime(datetime.datetime.now().timetuple()))
    slots = contextlib.nullcontext()
    if role is not None:
        slots = role_slots(interaction.client)
    try:
        async with slots:
            timestamp, problem = await sell_shop_item(
                pool,
                user.id,
                guild.id,
                interaction.channel.id,
                item[0],
                item[1],
                cost,
                offer.currency,
                timestamp,
                grant if role is not None else None,
            )
    except BaseException:
        if given:
            await take_back(user, role)
        raise
    if problem:
        if given and problem != "role":
            await take_back(user, role)
        return unsold(problem, name, offer.currency, role)

    mora = offer.currency in ("guild_mora", "global_mora")
    ratio = MORA_TO_XP_RATIO if mora else SIGILS_TO_XP_RATIO
    xp, view = int(cost * ratio), None
    try:
        view = await reward_purchase(interaction, xp)
    except Exception as error:
        log.error("A purchase was paid but its XP was not", exc_info=error)
        xp = None
    return Outcome(receipt(user, name, cost, offer.currency, xp), True, view, timestamp)


def question(offer: Offer) -> discord.Embed:
    """Gives the one question asked before a purchase."""
    name = offer.item[0]
    price = format_discounted_price(
        int(offer.item[2]), offer.cost, offer.discount, offer.currency
    )
    left = f"{get_currency_display(offer.currency)} **{offer.funds - offer.cost:,}**"
    about = f"{offer.item[1]}".strip()
    embed = discord.Embed(
        title=f"{THINK_EMOTE} Confirm Purchase",
        description=f"**{mention(name)}**"
        + (f"\n{about[:ABOUT_SHOWN]}" if about else ""),
        color=discord.Color.gold(),
    )
    embed.add_field(name="Price", value=price)
    embed.add_field(name="Balance After", value=left)
    embed.set_footer(text="A purchase can't be undone.")
    return embed


async def ask(interaction, offer: Offer):
    """Asks the member privately to confirm; gives the press on Buy Item, or None when they backed out. A question left unanswered keeps its buttons, turned off."""
    view = Confirm(interaction.user.id, "Buy Item")
    view.yes.style = discord.ButtonStyle.success
    asked = await interaction.followup.send(
        embed=question(offer), view=view, ephemeral=True, wait=True
    )
    await view.wait()
    if view.confirmed:
        return view.interaction
    with contextlib.suppress(discord.HTTPException):
        if view.interaction:
            await view.interaction.response.edit_message(
                content=CANCELLED, embed=None, view=None
            )
        else:
            view.yes.disabled = view.no.disabled = True
            await asked.edit(content=UNANSWERED, view=view)
    return None


async def announce(press, name, outcome: Outcome) -> None:
    """Posts the receipt where everyone sees it and keeps its link with the item, then removes the question; a receipt that cannot be posted is shown to the buyer alone."""
    options = {} if outcome.view is None else {"view": outcome.view}
    try:
        sent = await press.followup.send(embed=outcome.embed, wait=True, **options)
    except Exception as error:
        log.error("Could not post the receipt of a purchase", exc_info=error)
        with contextlib.suppress(discord.HTTPException):
            await press.edit_original_response(
                content=UNPOSTED, embed=outcome.embed, view=None
            )
        return
    with contextlib.suppress(discord.HTTPException):
        await press.delete_original_response()
    user, guild = press.user, press.guild
    print(
        f"{user.name} ({user.id}) bought {mention(name)} in {guild.name} ({guild.id}) → {sent.jump_url}"
    )
    await save_link(press, sent.jump_url, name, outcome.timestamp)


async def checkout(interaction, name) -> bool:
    """Runs a whole purchase on an acknowledged interaction: one question, the purchase, one result; True when the item was bought."""
    offer, refused = await review(interaction, name)
    if refused:
        await say(interaction, embed=refused.embed)
        return False
    press = await ask(interaction, offer)
    if press is None:
        return False
    await press.response.edit_message(view=None)
    try:
        async with purchase_lock(interaction.client, interaction.guild.id):
            outcome = await purchase(press, name)
    except Exception as error:
        log.error("A purchase failed", exc_info=error)
        with contextlib.suppress(discord.HTTPException):
            await press.edit_original_response(
                content=NOT_CHARGED, embed=None, view=None
            )
        return False
    if outcome.bought:
        try:
            await announce(press, name, outcome)
        except Exception as error:
            log.error("A purchase was made but not announced", exc_info=error)
    else:
        await press.edit_original_response(embed=outcome.embed, view=None)
    return outcome.bought


class Buy(commands.Cog):
    """The /buy command."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(name="buy", description="Buy an item from the server shop")
    @app_commands.describe(item="The item you want to buy")
    @app_commands.autocomplete(item=purchase_autocomplete)
    @app_commands.checks.cooldown(1, 10.0, key=lambda interaction: interaction.user.id)
    async def buy(self, interaction: discord.Interaction, item: str) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        await checkout(interaction, item)

    @buy.error
    async def buy_error(self, interaction: discord.Interaction, error):
        """Tells the member about the cooldown, or that the purchase failed."""
        await failed(interaction, error)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Buy(bot))
