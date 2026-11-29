"""/mora and its drawn pages (profile, stats with the chest streak, track and quests, kingdom, settings, and the long lists under them), and /gift."""

import asyncio
import contextlib
import datetime
import functools
import os
import time

import discord
from discord import app_commands
from discord.ext import commands
from discord.ui import (
    ActionRow,
    Button,
    Container,
    LayoutView,
    MediaGallery,
    Modal,
    Select,
    TextDisplay,
    TextInput,
)

from commands.Events.cardBase import (
    accent_of,
    day,
    icon_paths,
    number,
    plain,
    render,
    resolve_font_path,
    until,
)
from commands.Events.config import (
    ANIMATED_INVENTORY_BG_PATH,
    BALANCE_COMMAND,
    CURRENCY_NAME,
    DEFAULT_CHAT_MAX_CAP,
    DEFAULT_CHAT_MSG_RANGE,
    DOMAIN_NAME,
    EMOTE_MAX_STREAK,
    EMOTE_STREAK,
    INVENTORY_BG_PATH,
    KINGDOM_NAME,
    MORA_CHEST_TIERS,
    MORA_EMOTE,
    NO_EMOTE,
    PRESTIGE_EMOTE,
    SEASONS,
    SIGIL_CURRENCY_NAME,
    YES_EMOTE,
    PurchaseEliteTrack,
    ThanksEliteTrack,
    perk_info,
    profile_link_button,
)
from commands.Events.domain import (
    BUILDINGS,
    calculate_cost,
    get_rank_title,
    upgrade_building,
)
from commands.Events.helperFunctions import (
    addMora,
    apply_discount,
    get_channel_settings,
    get_chest_counts,
    get_chest_streaks,
    get_cosmetics,
    get_daily_sigils,
    get_domain_discount,
    get_guild_mora,
    get_guild_settings,
    get_kingdom_buildings,
    get_milestones_list,
    get_mora_stats,
    get_progression_data,
    get_sigils_balance,
    get_user_inventory,
    get_user_minigame_settings,
    get_user_mora_history,
    get_user_stats,
    gift_mora,
    parse_boosted_roles,
    spend_mora_with,
    upsert_chest_streaks,
    upsert_user_minigame_setting,
)
from commands.Events.moraCards import (
    LIST_ROWS,
    draw_kingdom,
    draw_list,
    draw_quests,
    draw_settings,
    draw_stats,
    draw_track,
    profile_card,
)
from commands.Events.quests import (
    QUEST_BONUS_XP,
    QUEST_DESCRIPTIONS,
    QUEST_XP_REWARDS,
    get_quest_data,
    update_quest,
)
from commands.Events.seasons import get_current_season
from commands.Events.shop import is_role
from commands.Events.trackData import get_current_track, is_elite_active
from shared.Utility import panels
from utils.commands import HOME, SlashCommand
from utils.replies import CANCELLED, NOT_YOURS, WENT_WRONG, Confirm, log, say

FIXSTREAK_OWNER_ID = 692254240290242601
STREAK_RESTORE_COST_PER_DAY = 10000
# Images are sent here so a message can show them by link.
IMAGE_CHANNEL = 1026968305208131645
LAST_TIER = 31
# The first building, which the others cannot outgrow, and the level a building's perk stops growing at.
CASTLE = next(iter(BUILDINGS))
PERK_CAP = 50
BONUS_TIER_XP = 2500
# Seconds the tabs stay usable after the last press; Discord lets a message be edited for 900.
LIFETIME = 840
# The pages in order, by the state they open: the label and emoji of each button.
TABS = {
    "home": ("Profile", "🎒"),
    "graph": ("Stats", "📊"),
    "track": ("Track", "🎖️"),
    "domain": (KINGDOM_NAME, "🏰"),
    "settings": ("Settings", "⚙️"),
}
# The pages inside a page, by the page: the state and the name of each choice of its menu.
SUBS = {
    "home": {
        "home": "Overview",
        "items": "Items",
        "milestones": "Milestones",
        "sigils": SIGIL_CURRENCY_NAME,
    },
    "track": {"track": "Track and Quests", "tiers": "Every Tier"},
}
# The page each state belongs to, and the name of each long list.
PARENTS = {state: page for page, states in SUBS.items() for state in states}
LISTS = {
    state: name
    for page, states in SUBS.items()
    for state, name in states.items()
    if state != page
}
# The most choices a menu holds, and the choice that asks for a number instead.
OPTIONS = 25
ANOTHER = "another"
# What each settings choice turns on or off: its column, the channel setting it also needs, its name in the menu and in the answer, and what it does.
SETTINGS = {
    "toggle_chest_spawn": (
        "chest_disabled",
        "chests_enabled",
        "Daily Chest Spawning",
        "Daily chest spawning",
        "Your messages count towards your daily chest.",
    ),
    "toggle_minigame_spawn": (
        "minigame_disabled",
        "minigames_enabled",
        "Minigame Spawning",
        "Minigame spawning",
        "Your messages can make a random minigame appear in chat.",
    ),
    "toggle_sigils_spawn": (
        "sigils_disabled",
        "chat_enabled",
        f"{SIGIL_CURRENCY_NAME} Chat Earning",
        f"{SIGIL_CURRENCY_NAME} chat earning",
        f"Chatting earns you {SIGIL_CURRENCY_NAME}.",
    ),
}
UNPAID = f"{NO_EMOTE} Something went wrong on our side, so nothing was sent and no {CURRENCY_NAME} was taken. Please try again in a moment."
GIFT_STAR = "<a:2_star:1366158196213022800>"
RANK = """
    SELECT total, place FROM (
        SELECT uid, SUM({amount}) AS total,
               ROW_NUMBER() OVER (ORDER BY SUM({amount}) DESC, uid) AS place
        FROM {table} {where} GROUP BY uid
    ) ranked WHERE uid = $1
"""
# The members, by server, whose streak restore or upgrade is being paid; a second one at once is turned away.
PAYING = set()


def days(count: int) -> str:
    """Gives a number of days as members read it, such as `3` days."""
    return f"`{count}` day{'s' if count != 1 else ''}"


def streak_state(saved: dict) -> tuple[int, int, bool]:
    """Gives the streak as it counts today, the longest streak, and whether the streak is broken."""
    last = saved.get("last_claimed") if saved else None
    if isinstance(last, str):
        last = datetime.datetime.fromisoformat(last).date()
    elif isinstance(last, datetime.datetime):
        last = last.date()
    elif not isinstance(last, datetime.date):
        last = None
    today = datetime.datetime.now(datetime.timezone.utc).date()
    broken = not (last and (today - last).days <= 1)
    stored = saved.get("streak", 0) if saved else 0
    longest = saved.get("max_streak", stored) if saved else 0
    return (0 if broken else stored), longest, broken


async def standing(pool, table: str, amount: str, user_id: int, guild_id: int = None):
    """Gives a member's total in a table and their place among everyone; 0 and "N/A" with no entries."""
    scope = ("WHERE gid = $2", guild_id) if guild_id else ("",)
    statement = RANK.format(table=table, amount=amount, where=scope[0])
    row = await pool.fetchrow(statement, user_id, *scope[1:])
    return (row["total"] or 0, row["place"]) if row else (0, "N/A")


async def image_link(client, file: discord.File) -> str:
    """Posts an image in the image channel and gives its link."""
    message = await client.get_channel(IMAGE_CHANNEL).send(file=file)
    return message.attachments[0].proxy_url


def tier_reached(track: list, xp: int) -> int:
    """Gives the highest tier of a track that this much XP reaches."""
    reached = 0
    for tier in track:
        if xp < tier["cumulative_xp"]:
            break
        reached = tier["tier"]
    return reached


def who(member: discord.Member) -> tuple:
    """Gives the corner of a card: the member, and the server under them."""
    return member.display_name, member.guild.name


def rank_progress(level: int) -> tuple:
    """Gives how far a kingdom's total level is between its rank and the next, and the next rank with its level; 1 and nothing at the last rank."""
    rank = get_rank_title(level)
    start = next(
        (low + 1 for low in range(level, -1, -1) if get_rank_title(low) != rank), 0
    )
    for following in range(level + 1, level + 301):
        title = get_rank_title(following)
        if title != rank:
            part = (level - start) / (following - start)
            return part, f"{title} at Lv. {following}"
    return 1, ""


def named(guild: discord.Guild, name) -> str:
    """Gives a reward's name as a card draws it; a role by its name."""
    if not is_role(name):
        return str(name)
    role = guild.get_role(int(name))
    return f"@{role.name}" if role else "Deleted role"


def chosen_title(cosmetics: dict):
    """Gives the title a member picked, or None."""
    if cosmetics.get("selected_custom_title"):
        return cosmetics["selected_custom_title"]
    key = cosmetics.get("selected_title")
    for entry in (cosmetics.get("titles") or []) if key else []:
        if len(entry) >= 2 and entry[0] == key:
            return entry[1]
    return None


def bought(items: list) -> list:
    """Gives what a member bought as (name, count, first bought, pinned), pinned first."""
    groups = {True: {}, False: {}}
    for name, _, cost, _, timestamp, pinned, *_ in items:
        if cost == 0:
            continue
        count, since = groups[bool(pinned)].get(name, (0, timestamp))
        groups[bool(pinned)][name] = (count + 1, min(since, timestamp))
    return [
        (name, count, since, pinned)
        for pinned in (True, False)
        for name, (count, since) in groups[pinned].items()
    ]


async def look_of(pool, member: discord.Member) -> dict:
    """Gives how a member's cards look: background, frame, accent colour and font, their embed colour, Elite and whether they customized."""
    cosmetics = await get_cosmetics(pool, member.guild.id, member.id) or {}
    elite = await is_elite_active(pool, member.id, member.guild.id)
    color_hex = cosmetics.get("selected_embed_color_hex") if elite else None
    animated = cosmetics.get("selected_animated_background") if elite else None
    frame = cosmetics.get("selected_profile_frame")
    still = f"{INVENTORY_BG_PATH}/{member.id}.png"
    background = still if os.path.isfile(still) else None
    if animated:
        background = f"{ANIMATED_INVENTORY_BG_PATH}/{animated}"
        if not os.path.exists(background) and not animated.lower().endswith(".gif"):
            background = f"{background}.gif"
    font_name = cosmetics.get("selected_font") if elite else None
    return {
        "bg": background,
        "frame": frame or None,
        "accent": accent_of(color_hex),
        "font": resolve_font_path(font_name),
        "font_name": font_name,
        "color_hex": color_hex,
        "color": discord.Color(int(color_hex, 16)) if color_hex else None,
        "elite": elite,
        "customized": bool(background or frame),
        "title": chosen_title(cosmetics),
    }


async def sigil_numbers(pool, member: discord.Member, channel) -> dict:
    """Gives a member's sigils earned today, the most they can earn, when that resets, the messages a batch takes and the roles that raise the cap."""
    guild = member.guild
    now = datetime.datetime.now(datetime.timezone.utc)
    today = await get_daily_sigils(pool, member.id, guild.id, now.strftime("%Y-%m-%d"))
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    reset = midnight + datetime.timedelta(days=1)
    guild_settings = await get_guild_settings(pool, guild.id)
    cap = int(guild_settings.get("chat_max_cap", DEFAULT_CHAT_MAX_CAP))
    settings = await get_channel_settings(pool, channel.id) if channel else {}
    bonuses = []
    for role_id, bonus in await parse_boosted_roles(
        settings.get("chat_boosted_roles", [])
    ):
        role = guild.get_role(role_id)
        if not role:
            continue
        has = role in member.roles
        if has and str(bonus).startswith("+"):
            cap += int(str(bonus).lstrip("+"))
        elif has:
            cap = max(cap, int(bonus))
        bonuses.append((f"@{role.name}", str(bonus), has))
    messages = settings.get("chat_msg_range", list(DEFAULT_CHAT_MSG_RANGE))
    return {
        "today": today.get("earnings", 0),
        "cap": cap,
        "reset": until(reset.timestamp(), now.timestamp()),
        "messages": "-".join(str(count) for count in messages[:2]),
        "bonuses": bonuses,
    }


async def standings(pool, member: discord.Member) -> dict:
    """Gives a member's total and place in each currency, by the currency."""
    return {
        "guild_mora": await standing(
            pool, "minigame_mora", "count", member.id, member.guild.id
        ),
        "guild_sigils": await standing(
            pool, "minigame_sigils", "earnings", member.id, member.guild.id
        ),
        "global_mora": await standing(pool, "minigame_mora", "count", member.id),
        "global_sigils": await standing(pool, "minigame_sigils", "earnings", member.id),
    }


def milestone_numbers(milestones: list, items: list, totals: dict) -> dict:
    """Gives how many milestones a member earned of how many, and the next one with how far they are."""
    earned = {name for name, _, cost, *_ in items if cost == 0}
    ahead = sorted(
        (entry for entry in milestones if entry[1] not in earned),
        key=lambda entry: entry[2],
    )
    following = None
    if ahead:
        _, reward, threshold, currency = ahead[0]
        have = int(totals.get(currency, totals["guild_mora"])[0])
        following = (reward, min(have, threshold), threshold)
    return {
        "earned": len(milestones) - len(ahead),
        "total": len(milestones),
        "next": following,
    }


async def profile_page(client, member: discord.Member, channel, look: dict) -> list:
    """Gives the links of the Profile page's pictures: the profile card, as one picture or as a moving banner over the rest."""
    pool, guild = client.pool, member.guild
    totals = await standings(pool, member)
    numbers = [
        value
        for total, place in totals.values()
        for value in (f"{int(total):,}", place)
    ]
    items = await get_user_inventory(pool, member.id, guild.id)
    owned = bought(items)
    milestones = await get_milestones_list(pool, guild.id)
    level = sum((await get_kingdom_buildings(pool, guild.id, member.id)).values())
    part, following = rank_progress(level)
    more = {
        "kingdom_name": KINGDOM_NAME,
        "sigil_name": SIGIL_CURRENCY_NAME,
        "items": [
            (named(guild, name), count, pinned) for name, count, _, pinned in owned
        ],
        "owned": sum(count for _, count, _, _ in owned),
        "milestones": milestone_numbers(
            [[d, named(guild, n), t, c] for d, n, t, c in milestones],
            [[named(guild, item[0]), *item[1:]] for item in items],
            totals,
        ),
        "kingdom": {
            "rank": get_rank_title(level),
            "level": level,
            "part": part,
            "next": following,
        },
        "sigils": await sigil_numbers(pool, member, channel),
    }
    pictures = await profile_card(
        member,
        numbers,
        bg=look["bg"],
        profile_frame=look["frame"],
        accent_color_hex=look["color_hex"],
        font_name=look["font_name"],
        title=look["title"],
        more=more,
    )
    return [
        await image_link(client, discord.File(picture, filename=picture.name))
        for picture in pictures
    ]


async def item_rows(client, member: discord.Member, channel) -> dict:
    """Gives the Items list: everything a member bought, pinned first, with how many and since when."""
    guild = member.guild
    owned = bought(await get_user_inventory(client.pool, member.id, guild.id))
    rows = [{"head": "Inventory", "note": f"{sum(o[1] for o in owned):,} owned"}]
    for name, count, since, pinned in owned:
        row = {
            "name": named(guild, name),
            "note": f"x{count:,}" if count > 1 else "",
            "aside": day(since),
            "pinned": bool(pinned),
        }
        rows.append(row)
    if not owned:
        return {
            "rows": [],
            "head": "Inventory",
            "empty": "Nothing bought yet",
        }
    return {"rows": rows}


async def milestone_rows(client, member: discord.Member, channel) -> dict:
    """Gives the Milestones list: each of the server's milestones, lowest first, whether it is earned and how far the next one is."""
    pool, guild = client.pool, member.guild
    items = await get_user_inventory(pool, member.id, guild.id)
    earned = {name: when for name, _, cost, _, when, *_ in items if cost == 0}
    milestones = sorted(await get_milestones_list(pool, guild.id), key=lambda m: m[2])
    if not milestones:
        return {"rows": [], "head": "Rewards", "empty": "No milestones"}
    totals = await standings(pool, member)
    reached = sum(1 for entry in milestones if entry[1] in earned)
    rows = [{"head": "Rewards", "note": f"{reached} / {len(milestones)} earned"}]
    ahead = False
    for _, reward, threshold, *rest in milestones:
        done = reward in earned
        row = {"name": named(guild, reward), "note": f"{threshold:,}", "done": done}
        if done:
            row["aside"] = day(earned[reward])
        elif not ahead:
            have = int(totals.get(rest[0] if rest else None, totals["guild_mora"])[0])
            row["part"], ahead = (
                min(have, threshold) / threshold if threshold else 1
            ), True
        rows.append(row)
    return {"rows": rows}


async def sigil_rows(client, member: discord.Member, channel) -> dict:
    """Gives the Sigils list: the balance, what chat earned today of the cap, and the roles that raise the cap."""
    pool, guild = client.pool, member.guild
    sigils = await sigil_numbers(pool, member, channel)
    balance = await get_sigils_balance(pool, member.id, guild.id)
    cap = sigils["cap"]
    rows = [
        {"head": SIGIL_CURRENCY_NAME},
        {"name": "Balance", "note": f"{balance:,}", "strong": True},
        {"name": "Messages per Payout", "note": sigils["messages"]},
        {"head": "Today", "note": f"Resets in {sigils['reset']}"},
        {
            "name": "Earned from chat",
            "note": f"{sigils['today']:,} / {cap:,}",
            "part": sigils["today"] / cap if cap else 0,
        },
    ]
    if sigils["bonuses"]:
        rows.append({"head": "Boosted Roles", "note": "Daily Cap"})
    for name, bonus, has in sigils["bonuses"]:
        note = bonus if bonus.startswith("+") else f"to {bonus}"
        rows.append({"name": name, "note": note, "done": has})
    return {"rows": rows}


async def stats_page(pool, member: discord.Member, own: bool) -> tuple[dict, int]:
    """Gives what the Stats card shows, and how many days of a broken streak the member may buy back."""
    guild = member.guild
    history = await get_user_mora_history(pool, member.id, guild.id)
    numbers = await get_mora_stats(pool, member.id, guild.id) if history else None
    settings = await get_guild_settings(pool, guild.id)
    names = settings.get("chests_tier_names", MORA_CHEST_TIERS)
    emotes = [*settings.get("chests_emotes", []), *[None] * len(names)]
    counts = await get_chest_counts(pool, guild.id, member.id)
    counts = [*counts, *[0] * len(names)][: max(len(names), 1)]
    icons = await icon_paths([*emotes, EMOTE_STREAK, EMOTE_MAX_STREAK, MORA_EMOTE])
    current, longest, broken = streak_state(
        await get_chest_streaks(pool, guild.id, member.id)
    )
    restorable = max(0, longest - current) if broken and own else 0
    tiles = [
        ("First played", "Not yet", ""),
        ("Active days", "0", ""),
        ("Minigame wins", "0", ""),
        ("Average daily", "0", "", True),
        ("Largest day", "0", "", True),
        ("Chests opened", f"{sum(counts):,}", ""),
    ]
    if numbers:
        tiles[:5] = [
            ("First played", day(numbers["first_played"]), ""),
            ("Active days", f"{numbers['days_active']:,}", ""),
            ("Minigame wins", f"{max(0, numbers['entry_count'] - sum(counts)):,}", ""),
            ("Average daily", f"{numbers['average_daily']:,}", "", True),
            (
                "Largest day",
                f"{numbers['largest_daily']:,}",
                day(numbers["largest_daily_date"]),
                True,
            ),
        ]
    data = {
        "who": who(member),
        "currency": CURRENCY_NAME,
        "history": history or [],
        "total": f"{sum(amount for _, amount in history or []):,}",
        "numbers": tiles,
        "chests": [
            (icons.get(emote), count, name)
            for emote, count, name in zip(emotes, counts, [*names, *[""] * len(counts)])
        ],
        "chest_total": sum(counts),
        "streak": {
            "icon": icons.get(EMOTE_STREAK),
            "best": icons.get(EMOTE_MAX_STREAK),
            "coin": icons.get(MORA_EMOTE),
            "current": current,
            "longest": longest,
            "restorable": restorable,
            "price": STREAK_RESTORE_COST_PER_DAY,
        },
    }
    return data, restorable


def reward_name(text: str) -> str:
    """Gives the name of a tier's reward without what follows its bar."""
    return text.split("|")[0].strip()


async def track_page(pool, member: discord.Member) -> tuple[dict, list]:
    """Gives what the Track card shows, and every tier as a row of the full list."""
    guild = member.guild
    saved = await get_progression_data(pool, guild.id, member.id)
    xp, track = saved["xp"], get_current_track()
    reached = tier_reached(track, xp)
    start = track[reached - 1]["cumulative_xp"] if reached > 0 else 0
    need = track[reached]["xp_req"] if reached < len(track) else 0
    tier, following = f"Tier {reached}", f"Tier {reached + 1}"
    part = (xp - start) / need if need else 0
    have = xp - start
    if reached == LAST_TIER or not need:
        have, need = (xp - track[-1]["cumulative_xp"]) % BONUS_TIER_XP, BONUS_TIER_XP
        tier = f"Tier {reached} + {saved.get('bonus_tier', 0)} Bonus"
        following, part = "Bonus", have / need
    stats = await get_user_stats(pool, guild.id, member.id)
    tax = stats.get("gift_tax", "Not unlocked")
    cosmetics = await get_cosmetics(pool, guild.id, member.id)
    color = "Not unlocked"
    if cosmetics and cosmetics["embed_color"]:
        color = cosmetics.get("selected_embed_color_hex") or "Not set"
    season = get_current_season()
    ahead = [t for t in track if reached <= t["tier"] <= reached + 3]
    elite = await is_elite_active(pool, member.id, guild.id)
    chest = [*(await get_guild_settings(pool, guild.id)).get("chests_emotes", []), None]
    icons = await icon_paths([MORA_EMOTE, PRESTIGE_EMOTE, chest[-2:][0]])
    data = {
        "who": who(member),
        "season": f"Season {season.id}: {season.name}",
        "elite": elite,
        "icons": {
            "mora": icons.get(MORA_EMOTE),
            "prestige": icons.get(PRESTIGE_EMOTE),
            "chest": icons.get(chest[-2:][0]),
        },
        "ends": until(season.end_ts, time.time()),
        "xp": xp,
        "prestige": saved.get("prestige", 0),
        "tier": tier,
        "next_tier": following,
        "part": part,
        "progress": f"{have:,} / {need:,} XP",
        "rewards": [
            (
                t["tier"],
                t["tier"] <= reached,
                reward_name(t["free"]),
                reward_name(t["elite"]),
            )
            for t in ahead
        ],
        "perks": [
            (f"{CURRENCY_NAME} boost", f"+{stats.get('mora_boost', 0)}%"),
            ("Upgrade Tries", str(stats.get("chest_upgrades", 4))),
            (
                "Gift tax",
                "Not unlocked" if tax in (None, "Not unlocked") else f"{tax}%",
            ),
            ("Summons", str(stats.get("minigame_summons", 0))),
            ("Shop discount", f"{stats.get('shop_discount', 0)}%"),
            (f"{KINGDOM_NAME} discount", f"{stats.get('domain_discount', 0)}%"),
            ("Accent color", color),
            ("Prestige", str(saved.get("prestige", 0))),
        ],
    }
    rows = [{"head": "Free", "middle": "Elite", "repeat": True}]
    rows += [
        {
            "lead": str(t["tier"]),
            "name": reward_name(t["free"]),
            "middle": reward_name(t["elite"]),
            "elite": elite,
            "done": t["tier"] <= reached,
        }
        for t in track
    ]
    rows.append(
        {
            "lead": f"{LAST_TIER}+",
            "name": "Bonus Drop Pack",
            "note": f"{BONUS_TIER_XP:,} XP",
            "quiet": True,
        }
    )
    return data, rows


async def quests_page(client, member: discord.Member, channel_id: int) -> dict:
    """Gives what the Quests card shows: each cycle's quests, renewed first when they ran out."""
    guild = member.guild
    await update_quest(member.id, guild.id, channel_id, 0, client, refresh_only=True)
    saved = await get_quest_data(client.pool, guild.id, member.id)
    now, cycles = time.time(), []
    for duration in ["daily", "weekly", "monthly"]:
        cycle = saved.get(duration, {})
        if not cycle.get("quests"):
            continue
        end = cycle.get("end_time", 0)
        cycles.append(
            {
                "name": duration.capitalize(),
                "xp": QUEST_XP_REWARDS[duration],
                "reset": until(end, now) if end else "unknown",
                "bonus": QUEST_BONUS_XP[duration],
                "bonus_claimed": bool(cycle.get("bonus_awarded")),
                "quests": [
                    (
                        QUEST_DESCRIPTIONS.get(quest, quest),
                        progress["current"],
                        progress["goal"],
                        quest in cycle.get("completed", {}),
                    )
                    for quest, progress in cycle["quests"].items()
                ],
            }
        )
    starts = [s.start_ts for s in SEASONS if s.start_ts > now]
    hint = f"Next season in {until(min(starts), now)}" if starts else None
    return {"who": who(member), "empty": "No quests", "hint": hint, "cycles": cycles}


async def kingdom_page(pool, member: discord.Member) -> dict:
    """Gives what the Kingdom card shows: rank, and each building's level, perk and next price."""
    guild = member.guild
    levels = await get_kingdom_buildings(pool, guild.id, member.id)
    discount = await get_domain_discount(pool, guild.id, member.id)
    icons = await icon_paths(
        [MORA_EMOTE, *[info["emoji"] for info in BUILDINGS.values()]]
    )
    total = sum(levels.get(key, 0) for key in BUILDINGS)
    part, following = rank_progress(total)
    castle = levels.get(CASTLE, 0)
    buildings = []
    for key, info in BUILDINGS.items():
        level = levels.get(key, 0)
        capped = key != CASTLE and level >= castle
        cost = calculate_cost(level)
        lower = apply_discount(cost, discount)
        does, perk = perk_info(key, level)
        buildings.append(
            {
                "icon": icons.get(info["emoji"]),
                "name": info["name"],
                "level": level,
                "does": does,
                "perk": plain(perk).strip("()"),
                "cost": lower if discount > 0 and lower < cost else cost,
                "full": cost if discount > 0 and lower < cost else None,
                "cap": None if key == CASTLE else PERK_CAP,
                "capped": (
                    f"Needs {BUILDINGS[CASTLE]['name']} Lv. {level + 1}"
                    if capped
                    else None
                ),
            }
        )
    return {
        "who": who(member),
        "name": DOMAIN_NAME,
        "rank": get_rank_title(total),
        "level": total,
        "part": part,
        "next": following,
        "coin": icons.get(MORA_EMOTE),
        "buildings": buildings,
    }


async def settings_page(pool, member: discord.Member, channel) -> dict:
    """Gives what the Settings card shows: what a member has on beside what the channel has on."""
    guild = member.guild
    own = await get_user_minigame_settings(pool, guild.id, member.id)
    here = await get_channel_settings(pool, channel.id) if channel else {}
    shown = guild.get_channel(channel.id) if channel else None
    return {
        "who": who(member),
        "you": member.display_name,
        "channel": f"#{shown.name}" if shown else "This channel",
        "rows": [
            (name, not own[off], bool(here.get(on, False)))
            for off, on, name, _, _ in SETTINGS.values()
        ],
    }


class RestoreStreak(Modal, title="Restore Your Streak"):
    """Asks how many days of a broken streak to buy back."""

    def __init__(self, panel: "MoraView", most: int):
        super().__init__(timeout=LIFETIME)
        self.panel, self.most = panel, most
        self.days = TextInput(label=f"Days to Restore (1 to {most})", max_length=5)
        self.add_item(self.days)

    async def on_submit(self, interaction: discord.Interaction):
        """Checks the number typed, restores the streak for Mora, and shows the panel again."""
        await interaction.response.defer()
        raw = str(self.days.value).strip().replace(",", "")
        if not raw.isdigit():
            return await say(interaction, f"{NO_EMOTE} Enter a whole number of days.")
        restored = int(raw)
        if restored <= 0:
            return await say(
                interaction, f"{NO_EMOTE} You need to restore at least `1` day."
            )
        if restored > self.most:
            return await say(
                interaction, f"{NO_EMOTE} You can restore up to {days(self.most)}."
            )
        await self.panel.pay_restore(interaction, restored)

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        """Answers with the apology and logs."""
        await self.panel.on_error(interaction, error, None)


async def one_payment(interaction: discord.Interaction, payment) -> str:
    """Runs a member's payment unless another of theirs is running in this server; gives what to tell them."""
    key = (interaction.guild.id, interaction.user.id)
    if key in PAYING:
        payment.close()
        return panels.STILL_WORKING
    PAYING.add(key)
    try:
        return await payment
    finally:
        PAYING.discard(key)


async def restore_streak(interaction: discord.Interaction, restored: int) -> str:
    """Buys back days of the member's broken streak; gives what to tell them."""
    pool, client = interaction.client.pool, interaction.client
    guild_id, user_id = interaction.guild.id, interaction.user.id
    cost = restored * STREAK_RESTORE_COST_PER_DAY
    balance = await get_guild_mora(pool, user_id, guild_id)
    short = (
        f"{NO_EMOTE} Restoring {days(restored)} costs {MORA_EMOTE} `{cost:,}`, "
        f"but you only have {MORA_EMOTE} `{int(balance):,}`."
    )
    if balance < cost:
        return short

    current, longest, broken = streak_state(
        await get_chest_streaks(pool, guild_id, user_id)
    )
    if not broken or longest <= current:
        return f"{NO_EMOTE} Your streak isn't broken anymore, so there's nothing to restore."

    streak = min(current + restored, longest)
    today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()

    async def save(conn):
        """Saves the streak in the transaction that takes the Mora."""
        await upsert_chest_streaks(conn, guild_id, user_id, streak, longest, today)

    if not await spend_mora_with(
        pool, user_id, cost, interaction.channel.id, guild_id, client, save
    ):
        return short
    return (
        f"{YES_EMOTE} Your streak is back at {days(streak)}."
        f" You paid {MORA_EMOTE} `{cost:,}`."
    )


def restore_options(most: int) -> list:
    """Gives one choice per number of days a member may buy back, with its price; past what a menu holds, the last choice asks for a number."""
    counts = range(1, most + 1) if most <= OPTIONS else range(1, OPTIONS)
    options = [
        discord.SelectOption(
            label=f"Restore {count} Day{'s' * (count != 1)}",
            description=f"Costs {count * STREAK_RESTORE_COST_PER_DAY:,} {CURRENCY_NAME}",
            value=str(count),
        )
        for count in counts
    ]
    if most > OPTIONS:
        options.append(
            discord.SelectOption(
                label="Another Amount",
                description=f"Type a number of days, up to {most:,}",
                value=ANOTHER,
            )
        )
    return options


def paged(rows: list, size: int = LIST_ROWS) -> list:
    """Cuts the rows of a long list into pages; a heading is never left last on a page, and one that names the columns leads every page."""
    pages, rows = [], list(rows)
    kept = [row for row in rows[:1] if row.get("repeat")]
    while rows:
        cut = size - 1 if len(rows) > size and rows[size - 1].get("head") else size
        pages.append(rows[:cut])
        rows = rows[cut:] and kept + rows[cut:]
    return pages or [[]]


# What draws the rows of each long list under Profile, by its state.
ROWS = {"items": item_rows, "milestones": milestone_rows, "sigils": sigil_rows}


class MoraView(LayoutView):
    """The pages under /mora, each a drawn card; `member` is whose data is shown, and the member who ran the command uses them."""

    def __init__(self, member: discord.Member, viewer_id: int, look: dict):
        super().__init__(timeout=None)
        self.member, self.viewer_id, self.look = member, viewer_id, look
        self.state, self.closed = "home", False
        self.home = None  # the links of the Profile pictures, kept until a payment
        self.links, self.page, self.pages = [], 0, 1
        self.restorable, self.elite_id = 0, None
        self._edit = self._timer = None

    @property
    def own(self) -> bool:
        """Says whether the member using the pages is the one they show."""
        return self.viewer_id == self.member.id

    async def open(self, interaction: discord.Interaction, state="home", **where):
        """Sends the pages, opened on one, as the answer to an interaction that was already acknowledged."""
        files = await self.arrange(interaction, state)
        sent = await interaction.followup.send(
            view=self, files=files, wait=True, **where
        )
        self.keep(sent.edit)

    async def show(self, interaction: discord.Interaction, state: str):
        """Shows a page after a press that was already acknowledged."""
        if self.closed:
            return
        files = await self.arrange(interaction, state)
        if self.closed:  # the pages closed while this one was drawn
            return
        await interaction.edit_original_response(view=self, attachments=files)
        self.keep(interaction.edit_original_response)

    async def cards(self, interaction: discord.Interaction, state: str) -> list:
        """Gives what a page draws, as pairs of the drawing and its data."""
        client, pool = interaction.client, interaction.client.pool
        member, channel = self.member, interaction.channel
        if state == "graph":
            data, self.restorable = await stats_page(pool, member, self.own)
            return [(draw_stats, data)]
        if state == "track":
            data, _ = await track_page(pool, member)
            quests = await quests_page(client, member, channel.id)
            return [(draw_track, data), (draw_quests, quests)]
        if state == "tiers":
            data, rows = await track_page(pool, member)
            if state != self.state:  # opens on the page of the member's tier
                tier = data["rewards"][0][0] if data["rewards"] else 1
                self.page = (tier - 1) // (LIST_ROWS - 1)
            return [(draw_list, self.listed(state, {"rows": rows}))]
        if state in ROWS:
            listing = await ROWS[state](client, member, channel)
            return [(draw_list, self.listed(state, listing))]
        if state == "domain":
            return [(draw_kingdom, await kingdom_page(pool, member))]
        return [(draw_settings, await settings_page(pool, member, channel))]

    def listed(self, state: str, listing: dict) -> dict:
        """Gives the page of a long list that is open, and remembers how many pages it has."""
        pages = paged(listing["rows"])
        self.pages = len(pages)
        self.page = max(0, min(self.page, self.pages - 1))
        return {
            **listing,
            "who": who(self.member),
            "title": LISTS[state],
            "rows": pages[self.page],
        }

    async def arrange(self, interaction: discord.Interaction, state: str) -> list:
        """Draws a page and puts its pictures, the page buttons and its own controls in the message; gives the files to attach."""
        if interaction.user.id == self.member.id:
            self.member = interaction.user
        self.restorable, self.pages, files = 0, 1, []
        if state != self.state:
            self.page = 0
        if state == "home":
            if self.home is None:
                self.home = await profile_page(
                    interaction.client, self.member, interaction.channel, self.look
                )
            self.links = self.home
        else:
            for spot, (draw, data) in enumerate(await self.cards(interaction, state)):
                picture = await render(draw, self.look, data)
                files.append(discord.File(picture, filename=f"{state}{spot + 1}.png"))
            self.links = [f"attachment://{file.filename}" for file in files]
        self.state = state
        self.clear_items()
        rows = [self.tabs(), self.extras()]
        control = await self.control(interaction.client.pool)
        if control:
            rows.append(ActionRow(control))
        self.add_item(
            Container(*galleries(self.links), *rows, accent_color=self.look["color"])
        )
        return files

    def tabs(self) -> ActionRow:
        """Gives the row of page buttons; the open page is blurple and the others grey."""
        row = ActionRow()
        opened = PARENTS.get(self.state, self.state)
        for name, (label, emoji) in TABS.items():
            tab = Button(
                label=label,
                emoji=emoji,
                style=(
                    discord.ButtonStyle.primary
                    if name == opened
                    else discord.ButtonStyle.secondary
                ),
                custom_id=f"mora:{name}",
            )
            tab.callback = functools.partial(self.turn, name)
            row.add_item(tab)
        return row

    def extras(self) -> ActionRow:
        """Gives the second row: the two links, then the buttons that turn the pages of a long list."""
        row = ActionRow(profile_link_button())
        elite = ThanksEliteTrack() if self.look["elite"] else PurchaseEliteTrack()
        self.elite_id = elite.custom_id
        row.add_item(elite)
        if self.pages > 1:
            for button in self.pager():
                row.add_item(button)
        return row

    def pager(self) -> list:
        """Gives the buttons that turn the pages of a long list: back, where the member is, ahead; the middle one asks for a page to jump to."""
        last = self.pages - 1
        steps = (
            (panels.PREVIOUS_EMOJI, "prev", self.page - 1),
            (None, "page", None),
            (panels.NEXT_EMOJI, "next", self.page + 1),
        )
        buttons = []
        for emoji, name, page in steps:
            if emoji:
                button = Button(
                    emoji=emoji,
                    custom_id=f"mora:{name}",
                    disabled=not 0 <= page <= last,
                )
                button.callback = functools.partial(self.leaf, page)
            else:
                button = Button(
                    label=panels.page_of(self.page, self.pages),
                    custom_id=f"mora:{name}",
                )
                button.callback = self.jump
            buttons.append(button)
        return buttons

    async def jump(self, interaction: discord.Interaction):
        """Asks for a page of the long list to jump to."""
        await interaction.response.send_modal(
            panels.Jump(self.page, self.pages, self.land)
        )

    async def land(self, page: int, interaction: discord.Interaction):
        """Shows the page typed in the form, unless the pages have timed out since."""
        if self.closed:
            return await interaction.response.defer()
        await self.leaf(page, interaction)

    async def control(self, pool):
        """Gives the open page's menu: the pages inside Profile and Track, the days to restore on Stats, upgrades on Kingdom, switches on Settings, greyed out for someone looking at another member; or None."""
        page = PARENTS.get(self.state)
        if page:
            menu = Select(
                placeholder="Select what to look at",
                options=[
                    discord.SelectOption(
                        label=name, value=state, default=state == self.state
                    )
                    for state, name in SUBS[page].items()
                ],
                custom_id="mora:sub",
            )
            menu.callback = functools.partial(self.pick, menu)
            return menu
        if self.state == "graph" and self.restorable:
            menu = Select(
                placeholder="Select how many days of your streak to restore",
                options=restore_options(self.restorable),
                custom_id="mora:restore",
            )
            menu.callback = functools.partial(self.restore, menu)
            return menu
        if self.state == "domain" and not self.own:
            return locked_select(
                f"Viewing {KINGDOM_NAME} (Read Only)", "Only the owner can upgrade."
            )
        if self.state == "settings" and not self.own:
            return locked_select(
                "Viewing Settings (Read Only)", "Only the owner can edit."
            )
        if self.state == "domain":
            menu = Select(
                placeholder="Select a building to upgrade",
                options=await self.upgrade_options(pool),
                custom_id="mora:upgrade",
            )
            menu.callback = functools.partial(self.upgrade, menu)
            return menu
        if self.state == "settings":
            menu = Select(
                placeholder="Select a setting to turn on or off",
                options=[
                    discord.SelectOption(label=name, value=key, description=does)
                    for key, (_, _, name, _, does) in SETTINGS.items()
                ],
                custom_id="mora:toggle",
            )
            menu.callback = functools.partial(self.toggle, menu)
            return menu
        return None

    async def pick(self, menu: Select, interaction: discord.Interaction):
        """Opens the page chosen in the menu of the pages inside a page."""
        await self.turn(menu.values[0], interaction)

    async def restore(self, menu: Select, interaction: discord.Interaction):
        """Buys back the days chosen, or asks for a number when the member wants another amount."""
        if menu.values[0] == ANOTHER:
            return await interaction.response.send_modal(
                RestoreStreak(self, self.restorable)
            )
        await interaction.response.defer()
        await self.pay_restore(interaction, int(menu.values[0]))

    async def pay_restore(self, interaction: discord.Interaction, restored: int):
        """Restores days of the streak for Mora, one payment at a time, and shows Stats again."""
        said = await one_payment(interaction, restore_streak(interaction, restored))
        self.home = None  # the Profile page shows the balance
        await self.show(interaction, "graph")
        await say(interaction, said)

    async def upgrade_options(self, pool) -> list:
        """Gives one choice per building with its next level and price."""
        guild_id = self.member.guild.id
        levels = await get_kingdom_buildings(pool, guild_id, self.viewer_id)
        discount = await get_domain_discount(pool, guild_id, self.viewer_id)
        options = []
        for key, info in BUILDINGS.items():
            level = levels.get(key, 0)
            cost = calculate_cost(level)
            lower = apply_discount(cost, discount)
            price = number(cost)
            if discount > 0 and lower < cost:
                price = f"{number(lower)}, was {number(cost)}"
            options.append(
                discord.SelectOption(
                    label=info["name"],
                    description=f"Lv. {level:,} ➜ Lv. {level + 1:,}, Cost: {price}"[
                        :100
                    ],
                    value=f"upgrade_{key}",
                    emoji=info["emoji"],
                )
            )
        return options

    async def upgrade(self, menu: Select, interaction: discord.Interaction):
        """Buys the next level of the chosen building, one upgrade at a time for a member."""
        await interaction.response.defer()
        building = menu.values[0].replace("upgrade_", "")
        said = await one_payment(interaction, self.buy_level(interaction, building))
        await self.show(interaction, "domain")
        await say(interaction, said)

    async def buy_level(self, interaction: discord.Interaction, building: str) -> str:
        """Pays for a building's next level; gives what to tell the member."""
        success, said = await upgrade_building(
            interaction.user.id, interaction.guild.id, building, interaction
        )
        if success:
            self.home = None  # the Profile page shows the balance and the rank
        return f"{YES_EMOTE if success else NO_EMOTE} {said}"

    async def toggle(self, menu: Select, interaction: discord.Interaction):
        """Turns the chosen feature on or off for the member."""
        await interaction.response.defer()
        pool, guild_id, user_id = (
            interaction.client.pool,
            interaction.guild.id,
            self.viewer_id,
        )
        column, _, _, label, _ = SETTINGS[menu.values[0]]
        own = await get_user_minigame_settings(pool, guild_id, user_id)
        off = not own[column]
        await upsert_user_minigame_setting(pool, guild_id, user_id, column, off)
        chests = interaction.client.get_cog("TheEventItself")
        if chests and hasattr(chests, "chest_system"):
            chests.chest_system.invalidate_flag_cache(guild_id, user_id)
        await self.show(interaction, "settings")
        await say(
            interaction,
            f"{YES_EMOTE} {label} is now turned **{'off' if off else 'on'}** for you.",
        )

    async def turn(self, state: str, interaction: discord.Interaction):
        """Acknowledges a press on a page button, then draws and shows the page."""
        await interaction.response.defer()
        await self.show(interaction, state)

    async def leaf(self, page: int, interaction: discord.Interaction):
        """Acknowledges a press on a page button, then shows that page of the long list."""
        await interaction.response.defer()
        self.page = page
        await self.show(interaction, self.state)

    def keep(self, edit) -> None:
        """Remembers how to edit the message and restarts the time the pages stay usable."""
        if self.closed:
            return
        self._edit = edit
        if self._timer:
            self._timer.cancel()
        self._timer = asyncio.create_task(self.close_later())

    async def close_later(self) -> None:
        """Waits out the lifetime, then switches every control off."""
        await asyncio.sleep(LIFETIME)
        self.closed = True
        self.stop()
        panels.switch_off(self)
        with contextlib.suppress(discord.HTTPException):
            await self._edit(view=self)

    async def copy(self, interaction: discord.Interaction, state: str) -> None:
        """Sends whoever pressed a page button under someone else's command their own private pages, opened on that one."""
        await interaction.response.defer(ephemeral=True, thinking=True)
        own = MoraView(self.member, interaction.user.id, self.look)
        own.home = self.home
        await own.open(interaction, state, ephemeral=True)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        """Lets the member who ran the command use the pages; anyone may open the Elite offer, and a page button gives anyone else their own copy."""
        pressed = interaction.data.get("custom_id")
        if interaction.user.id == self.viewer_id or pressed == self.elite_id:
            return True
        name = f"{pressed}".removeprefix("mora:")
        if pressed == "mora:sub":
            name = (interaction.data.get("values") or [None])[0]
        if name in TABS or name in PARENTS:
            await self.copy(interaction, name)
        else:
            await say(interaction, NOT_YOURS)
        return False

    async def on_error(self, interaction: discord.Interaction, error: Exception, item):
        """Answers a failed press with the apology and keeps the details in the log."""
        log.error("The /%s pages failed", BALANCE_COMMAND, exc_info=error)
        with contextlib.suppress(discord.HTTPException):
            await say(interaction, WENT_WRONG)


def galleries(links: list) -> list:
    """Gives one picture row per link, so the pictures stack at full width."""
    return [MediaGallery(discord.MediaGalleryItem(link)) for link in links]


def locked_select(placeholder: str, reason: str) -> Select:
    """Gives the greyed-out menu shown to someone looking at another member."""
    return Select(
        placeholder=placeholder,
        options=[discord.SelectOption(label=reason, value="dummy")],
        disabled=True,
        custom_id="mora:locked",
    )


def gift_notice(donor, user, amount: int, tax_rate, tax: int) -> LayoutView:
    """Gives the one public message of a gift: who gave what to whom, and what the giver paid."""
    notice = LayoutView(timeout=None)
    notice.add_item(
        Container(
            TextDisplay(
                f"### {GIFT_STAR} Gift Sent\n"
                f"{donor.mention} gifted {user.mention} {MORA_EMOTE} `{amount:,}`.\n"
                f"{donor.display_name} paid {MORA_EMOTE} `{amount + tax:,}`: the gift"
                f" plus {tax_rate}% gift tax of {MORA_EMOTE} `{tax:,}`."
            ),
            accent_color=0x2ECC71,
        )
    )
    return notice


class Mora(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(
        name=BALANCE_COMMAND, description=f"Check a member's {CURRENCY_NAME} inventory"
    )
    @app_commands.guild_only()
    @app_commands.describe(user="The member to look at (yourself if left empty)")
    async def mora(self, interaction: discord.Interaction, user: discord.Member = None):
        await interaction.response.defer(thinking=True)
        user = user or interaction.user
        look = await look_of(interaction.client.pool, user)
        await MoraView(user, interaction.user.id, look).open(interaction)
        if user == interaction.user and not look["customized"]:
            await say(
                interaction,
                f"💡 Tip: Give your inventory a custom background, profile frame and titles with {SlashCommand('customize')}.",
            )

    @app_commands.command(
        name="gift", description=f"Gift {CURRENCY_NAME} to another member"
    )
    @app_commands.guild_only()
    @app_commands.describe(
        user=f"The member to gift {CURRENCY_NAME} to",
        amount=f"The amount of {CURRENCY_NAME} to gift (tax is added on top)",
    )
    async def gift(
        self, interaction: discord.Interaction, user: discord.Member, amount: int
    ):
        await interaction.response.defer(ephemeral=True)
        client, pool = interaction.client, interaction.client.pool
        guild_id, channel_id = interaction.guild.id, interaction.channel.id
        donor = interaction.user

        stats = await get_user_stats(pool, guild_id, donor.id)
        problem = None
        if stats.get("gift_tax") is None:
            problem = f"{NO_EMOTE} You haven't unlocked gifting this season yet. It unlocks at Tier `5` of the Free Track."
        elif amount <= 0:
            problem = f"{NO_EMOTE} The amount must be more than zero."
        elif amount < 100:
            problem = f"{NO_EMOTE} The smallest gift is {MORA_EMOTE} `100`."
        elif donor == user:
            problem = f"{NO_EMOTE} You can't gift {MORA_EMOTE} to yourself."
        elif user.bot:
            problem = f"{NO_EMOTE} You can't gift {MORA_EMOTE} to a bot."
        if problem:
            return await say(interaction, problem)

        tax_rate = stats["gift_tax"]
        tax = int(amount * tax_rate / 100)
        total_cost = amount + tax
        price = (
            f"{MORA_EMOTE} `{total_cost:,}`, which is the gift plus your"
            f" {tax_rate}% gift tax of {MORA_EMOTE} `{tax:,}`"
        )

        def short(balance) -> str:
            """Gives the refusal for a balance that does not cover the gift and its tax."""
            return f"{NO_EMOTE} This gift costs {price}, but you only have {MORA_EMOTE} `{int(balance):,}`."

        donor_mora = await get_guild_mora(pool, donor.id, guild_id)
        if donor_mora < total_cost:
            return await say(interaction, short(donor_mora))

        offer = Confirm(donor.id, "Send Gift")
        offer.yes.style = discord.ButtonStyle.success
        asked = await interaction.followup.send(
            f"**Gift {MORA_EMOTE} `{amount:,}` to {user.mention}?**\n"
            f"You pay {price}.\n"
            f"{user.mention} receives {MORA_EMOTE} `{amount:,}`.",
            view=offer,
            ephemeral=True,
            wait=True,
        )
        await offer.wait()
        press = offer.interaction
        if not offer.confirmed:
            unsent = f"{NO_EMOTE} You didn't confirm in time, so nothing was sent. Run {SlashCommand('gift')} again to send it."
            with contextlib.suppress(discord.HTTPException):
                if press:
                    await press.response.edit_message(content=CANCELLED, view=None)
                else:
                    for button in offer.children:
                        button.disabled = True
                    await asked.edit(content=unsent, view=offer)
            return

        await press.response.defer()
        donor_mora = await get_guild_mora(pool, donor.id, guild_id)
        recipient_mora = await get_guild_mora(pool, user.id, guild_id)
        try:
            sent = await gift_mora(
                pool,
                donor.id,
                user.id,
                client.user.id,
                amount,
                tax,
                channel_id,
                guild_id,
                client,
            )
        except Exception as error:
            log.error("A gift could not be paid", exc_info=error)
            return await press.edit_original_response(content=UNPAID, view=None)
        if not sent:
            return await press.edit_original_response(
                content=short(donor_mora), view=None
            )

        await press.edit_original_response(
            content=f"{YES_EMOTE} Your gift was sent.", view=None
        )
        await press.followup.send(
            view=gift_notice(donor, user, amount, tax_rate, tax),
            allowed_mentions=discord.AllowedMentions(
                everyone=False, roles=False, users=[user]
            ),
        )

        quests = {"gift_mora": amount, "gift_mora_unique": user.id}
        if recipient_mora < donor_mora:
            quests["gift_mora_poorer"] = 1
        await update_quest(donor.id, guild_id, channel_id, quests, client)

    @app_commands.command(
        name="fixstreak", description="Fix a member's chest streak by hand"
    )
    @app_commands.guilds(HOME)
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(
        user="The member whose streak to fix",
        new_streak="The new current streak to set",
        new_max_streak="The new max streak to set",
        mora_to_deduct=f"Optional amount of {CURRENCY_NAME} to deduct from the member",
    )
    async def fixstreak(
        self,
        interaction: discord.Interaction,
        user: discord.Member,
        new_streak: int,
        new_max_streak: int,
        mora_to_deduct: int = None,
    ):
        if interaction.user.id != FIXSTREAK_OWNER_ID:
            return await interaction.response.send_message(
                f"{NO_EMOTE} Only the bot owner can use this command.", ephemeral=True
            )
        await interaction.response.defer(ephemeral=True)
        pool, guild_id = interaction.client.pool, interaction.guild.id

        if new_streak < 0 or new_max_streak < 0:
            return await interaction.followup.send(
                f"{NO_EMOTE} Streak values can't be negative.", ephemeral=True
            )
        if mora_to_deduct is not None and mora_to_deduct < 0:
            return await interaction.followup.send(
                f"{NO_EMOTE} The Mora to deduct can't be negative.", ephemeral=True
            )
        if mora_to_deduct:
            balance = await get_guild_mora(pool, user.id, guild_id)
            if balance < mora_to_deduct:
                return await interaction.followup.send(
                    f"{NO_EMOTE} {user.mention} only has {MORA_EMOTE} `{int(balance):,}`, "
                    f"so I can't deduct {MORA_EMOTE} `{mora_to_deduct:,}`.",
                    ephemeral=True,
                )
            await addMora(
                pool,
                user.id,
                -mora_to_deduct,
                interaction.channel.id,
                guild_id,
                interaction.client,
                bypass_boost=True,
            )

        today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
        await upsert_chest_streaks(
            pool, guild_id, user.id, new_streak, new_max_streak, today
        )

        deducted = ""
        if mora_to_deduct:
            deducted = f"\n{MORA_EMOTE} **Mora Deducted:** `{mora_to_deduct:,}`"
        embed = discord.Embed(
            title=f"{YES_EMOTE} Streak Fixed",
            description=(
                f"**Member:** {user.mention}\n"
                f"{EMOTE_STREAK} **New Streak:** {days(new_streak)}\n"
                f"{EMOTE_MAX_STREAK} **New Max Streak:** {days(new_max_streak)}{deducted}"
            ),
            color=discord.Color.green(),
        )
        await interaction.followup.send(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Mora(bot))
