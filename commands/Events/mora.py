"""/mora and its Profile, Progress and Kingdom tabs, /mora-settings, /gift, and chest streaks."""

import asyncio
import contextlib
import datetime
import functools
import io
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
    Separator,
    TextDisplay,
    TextInput,
)

from commands.Events.config import (
    ANIMATED_INVENTORY_BG_PATH,
    BALANCE_COMMAND,
    CURRENCY_NAME,
    DEFAULT_CHAT_MAX_CAP,
    DEFAULT_CHAT_MSG_RANGE,
    DOT_EMOTE,
    EMOTE_BLANK,
    EMOTE_MAX_STREAK,
    EMOTE_STREAK,
    GLOBAL_MORA_EMOTE,
    GLOBAL_SIGIL_EMOTE,
    GUILD_MORA_EMOTE,
    GUILD_SIGIL_EMOTE,
    INVENTORY_BG_PATH,
    KINGDOM_NAME,
    MORA_CHEST_NAME,
    MORA_CHEST_TIERS,
    MORA_EMOTE,
    NO_EMOTE,
    PRESTIGE_EMOTE,
    REPLY_EMOTE,
    RESOLVED_EMOTE,
    SEASONS,
    SIGIL_CURRENCY_NAME,
    TRACK_EMOTE,
    UNRESOLVED_EMOTE,
    VIEW_FULL_TRACK,
    YES_EMOTE,
    PurchaseEliteTrack,
    ThanksEliteTrack,
    profile_link_button,
)
from commands.Events.createProfileCard import createProfileCard
from commands.Events.domain import (
    BUILDINGS,
    calculate_cost,
    get_kingdom_embed,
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
from utils.replies import CANCELLED, NOT_YOURS, WENT_WRONG, Confirm, listed, log, say

SETTINGS_COMMAND = f"{BALANCE_COMMAND}-settings"
FIXSTREAK_OWNER_ID = 692254240290242601
STREAK_RESTORE_COST_PER_DAY = 10000
# Images are sent here so a message can show them by link.
IMAGE_CHANNEL = 1026968305208131645
LAST_TIER = 31
BONUS_TIER_XP = 2500
# The most text one list on a page takes, and the room kept in it for the "(n more...)" line.
FIELD_LIMIT = 1024
MORE_LINE_ROOM = 15
SHORT_LIST, TITLE_LIMIT, COUNTS_LIMIT = 500, 150, 600
# Seconds a panel stays open after its last press; Discord lets a message be edited for 900.
LIFETIME = 840
CLOSED = (
    f"-# This panel has closed. Run {SlashCommand(BALANCE_COMMAND)} to open a new one."
)
# What Discord takes as the text of one components-v2 message, less the closing note.
TEXT_ROOM = 4000 - len(CLOSED)
# The pages of the panel by the tab that holds them; a tab opens on its first page.
TABS = {
    "profile": ("profile",),
    "progress": ("quests", "track", "stats"),
    "kingdom": ("kingdom",),
}
LABELS = {
    "profile": "Profile",
    "progress": "Progress",
    "kingdom": KINGDOM_NAME,
    "quests": "Quests",
    "track": "Track",
    "stats": "Stats",
}
# What a member can turn off for themselves: its column, the channel setting it also needs, its name, and what it does when on and when off.
SWITCHES = (
    (
        "chest_disabled",
        "chests_enabled",
        MORA_CHEST_NAME,
        "Your messages count towards your daily chest.",
        "Your messages don't count, so you get no daily chest and your streak breaks.",
    ),
    (
        "minigame_disabled",
        "minigames_enabled",
        "Minigames",
        "Your messages can make a random minigame appear in chat.",
        "Your messages never make a minigame appear. You can still play the ones that do.",
    ),
    (
        "sigils_disabled",
        "chat_enabled",
        f"{SIGIL_CURRENCY_NAME} From Chat",
        f"Chatting earns you {SIGIL_CURRENCY_NAME}.",
        f"Chatting earns you no {SIGIL_CURRENCY_NAME}.",
    ),
)
STREAK_TIP = "-# Claim your chest every day to keep your streak."
NO_STATS = (
    f"{NO_EMOTE} There are no stats to show yet. Win a minigame or claim a chest first."
)
UNPAID = f"{NO_EMOTE} Something went wrong on our side, so nothing was sent and no {CURRENCY_NAME} was taken. Please try again in a moment."
GIFT_STAR = "<a:2_star:1366158196213022800>"
BOLD_DIGITS = dict(zip("0123456789", "𝟎𝟏𝟐𝟑𝟒𝟓𝟔𝟕𝟖𝟗"))
RANK = """
    SELECT total, place FROM (
        SELECT uid, SUM({amount}) AS total,
               ROW_NUMBER() OVER (ORDER BY SUM({amount}) DESC, uid) AS place
        FROM {table} {where} GROUP BY uid
    ) ranked WHERE uid = $1
"""
# pyplot draws one figure at a time.
GRAPH_LOCK = asyncio.Lock()
# The members, by server, whose streak restore or upgrade is being paid; a second one at once is turned away.
PAYING = set()


class Picture(str):
    """An image link a page shows as a picture; a plain string is shown as text."""


def fitted(lines: list, room: int = FIELD_LIMIT) -> str:
    """Joins as many lines as fit in `room` characters and says how many were left out."""
    text, shown = "", 0
    for line in lines:
        if len(text) + len(line) + MORE_LINE_ROOM > room:
            break
        text += line + "\n"
        shown += 1
    if shown < len(lines):
        text += f"*({len(lines) - shown} more...)*"
    return text.strip()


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


async def chest_counts_text(pool, guild_id: int, user_id: int) -> tuple[str, int]:
    """Gives the line of chests a member opened per tier, and how many in all."""
    settings = await get_guild_settings(pool, guild_id)
    names = settings.get("chests_tier_names", MORA_CHEST_TIERS)
    emotes = dict(zip(names, settings.get("chests_emotes", [])))
    counts = await get_chest_counts(pool, guild_id, user_id)
    text = ""
    for index, name in enumerate(names):
        count = counts[index] if index < len(counts) else 0
        shown = f"{emotes.get(name, EMOTE_BLANK)} `{count}` {EMOTE_BLANK}"
        if len(text) + len(shown) > COUNTS_LIMIT:
            break
        text += shown
    return text, sum(counts)


async def standing(pool, table: str, amount: str, user_id: int, guild_id: int = None):
    """Gives a member's total in a table and their place among everyone; 0 and "N/A" with no entries."""
    scope = ("WHERE gid = $2", guild_id) if guild_id else ("",)
    statement = RANK.format(table=table, amount=amount, where=scope[0])
    row = await pool.fetchrow(statement, user_id, *scope[1:])
    return (row["total"] or 0, row["place"]) if row else (0, "N/A")


def short_amount(value, _) -> str:
    """Writes an axis value as 1.5M, 20K or 300."""
    if value >= 1_000_000:
        return f"{value/1_000_000:.1f}M"
    if value >= 1_000:
        return f"{value/1_000:.0f}K"
    return f"{value:.0f}"


def draw_earnings(history: list, display_name: str) -> io.BytesIO:
    """Draws a member's running Mora total over time as a PNG."""
    import matplotlib.pyplot as plt
    import pandas as pd
    from matplotlib.dates import DateFormatter

    timestamps, amounts = zip(*history)
    df = pd.DataFrame(
        {"timestamp": pd.to_datetime(list(timestamps), unit="s"), "mora": list(amounts)}
    ).sort_values("timestamp")

    plt.style.use("seaborn-v0_8-darkgrid")
    fig, ax = plt.subplots(figsize=(10, 6))
    df["cumulative"] = df["mora"].cumsum()
    df["smooth"] = df["cumulative"].rolling(7, min_periods=1).mean()
    ax.plot(
        df["timestamp"],
        df["smooth"],
        color="#FFD700",
        linewidth=3,
        solid_capstyle="round",
    )
    ax.yaxis.set_major_formatter(plt.FuncFormatter(short_amount))
    ax.set_title(
        f"{display_name}'s {CURRENCY_NAME} Earnings History",
        fontsize=20,
        pad=20,
        fontweight="bold",
        color="#f5d8ff",
    )
    ax.set_ylabel(f"Total {CURRENCY_NAME}", fontsize=14, labelpad=16, color="white")
    ax.xaxis.set_major_formatter(DateFormatter("%b %d"))
    ax.tick_params(axis="both", which="major", labelsize=15, colors="white")
    ax.grid(True, alpha=1, linestyle="--")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)

    plt.tight_layout()
    image = io.BytesIO()
    plt.savefig(image, format="png", bbox_inches="tight", dpi=120, transparent=True)
    plt.close()
    image.seek(0)
    return image


async def generate_mora_graph(pool, user_id: int, guild_id: int, display_name: str):
    """Gives a member's earnings graph and the lines of their statistics, or None with no earnings."""
    history = await get_user_mora_history(pool, user_id, guild_id)
    if not history:
        return None

    numbers = await get_mora_stats(pool, user_id, guild_id)
    total_chests = sum(await get_chest_counts(pool, guild_id, user_id))
    stats = {
        "`📅` First Played": f"<t:{numbers['first_played']}:D>",
        "`💰` Largest Day Earning": f"<t:{numbers['largest_daily_date']}:D> ({MORA_EMOTE} `{numbers['largest_daily']:,}`)",
        f"`📈` Average Daily {CURRENCY_NAME}": f"{MORA_EMOTE} `{numbers['average_daily']:,}`",
        "`✌️` Minigame Wins": f"`{numbers['entry_count'] - total_chests}` total wins",
        "`😎` Active Days": f"`{numbers['days_active']}` different day(s)",
    }
    async with GRAPH_LOCK:
        image = await asyncio.to_thread(draw_earnings, history, display_name)
    return discord.File(image, filename=f"{user_id}.png"), stats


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


def reward_text(text: str) -> str:
    """Colours a track reward: cosmetics cyan, prestige red."""
    lower = text.lower()
    if any(k in lower for k in ["title", "frame", "background", "custom", "express"]):
        return f"\u001b[1;2m\u001b[1;36m{text}\u001b[0m\u001b[0m"
    if "prestige" in lower:
        return f"\u001b[1;2m\u001b[1;31m{text}\u001b[0m\u001b[0m"
    return text


def track_table(track: list, current_tier: int, room: int = TEXT_ROOM) -> str:
    """Gives the code block listing the tiers up to two past the member's own; the earliest are left out when `room` is short."""
    head = "```ansi\n\u001b[2;34mTier    Free Track\u001b[0m              \u001b[2;33mElite Track (Patrons)\u001b[0m\n"
    head += "------------------------------------------------------\n"
    last_shown = min(len(track), current_tier + 2)
    visible = track[: last_shown + 1]
    rows = []
    for tier in visible:
        if tier["tier"] <= current_tier:
            status = "✅"
        elif tier["tier"] == current_tier + 1:
            status = "🔄"
        else:
            status = "🔐"
        free = reward_text(tier["free"].split("|")[0].strip()[:22].ljust(24))
        elite = reward_text(tier["elite"].split("|")[0].strip()[:22])
        rows.append(
            f"\u001b[1;37m{tier['tier']:2d}\u001b[0m  {status.ljust(2)} {free}{elite}\n"
        )
    tail = ""
    if last_shown < len(track) - 1:
        tail += f"... ({len(track) - (last_shown + 1)} more)\n"
    if any(tier["tier"] == LAST_TIER for tier in visible):
        tail += f"Earn Bonus Drop Packs for every {BONUS_TIER_XP} XP gained!"
    tail += "```"
    hidden = 0
    while rows and len(head) + sum(map(len, rows)) + len(tail) > room - MORE_LINE_ROOM:
        hidden += 1
        del rows[0]
    earlier = f"... ({hidden} earlier)\n" if hidden else ""
    return f"{head}{earlier}{''.join(rows)}{tail}"


def progress_bar(fraction: float) -> str:
    """Gives a 20-character bar filled to a fraction."""
    filled = int(max(0, min(fraction, 1)) * 20)
    return "━" * filled + "-" * (20 - filled)


def bold_number(number: int) -> str:
    """Writes a number in bold digits."""
    return "".join(BOLD_DIGITS[digit] for digit in str(number))


async def track_text(pool, member: discord.Member, room: int = TEXT_ROOM) -> str:
    """Gives a member's season track in `room` characters: tier, progress, the tiers ahead and their perks."""
    guild = member.guild
    data = await get_progression_data(pool, guild.id, member.id)
    xp = data["xp"]
    track = get_current_track()
    current_tier = tier_reached(track, xp)
    start_xp = track[current_tier - 1]["cumulative_xp"] if current_tier > 0 else 0
    xp_in_tier = xp - start_xp
    tier_xp = track[current_tier]["xp_req"] if current_tier < len(track) else 0

    if current_tier == LAST_TIER:
        tier_display = f"{LAST_TIER} + {data.get('bonus_tier', 0)} Bonus"
        past_last = (xp - track[-1]["cumulative_xp"]) % BONUS_TIER_XP
        next_tier = f"Next Bonus Tier: {past_last} / {BONUS_TIER_XP} XP"
    else:
        tier_display = str(current_tier)
        next_tier = f"\n Next Tier: {xp_in_tier} / {tier_xp} XP"
    bar = ""
    if current_tier < LAST_TIER:
        bar = f" {bold_number(current_tier)} {progress_bar(xp_in_tier / tier_xp if tier_xp else 0)} {bold_number(current_tier + 1)}\n"
    elite = await is_elite_active(pool, member.id, guild.id)

    season = get_current_season()
    above = (
        f"### [Season {season.id}: **{season.name}**](https://fischl.app/profile) {TRACK_EMOTE}\n-# <a:clock:1382887924273774754> *Season ends <t:{int(season.end_ts)}:R>* {VIEW_FULL_TRACK}\n-# {REPLY_EMOTE} **Earn XP** by purchasing in the shop and completing quests.\n"
        f"```diff\n"
        f"+ Current Tier: {tier_display} ({xp} total XP)\n"
        f"- Status: {'Elite Track Activated' if elite else 'Free Track Only'}\n"
        f"{next_tier}\n"
        f"{bar}"
        f"```\n"
    )

    stats = await get_user_stats(pool, guild.id, member.id)
    gift_tax = stats.get("gift_tax", "Not unlocked")
    percent = "%" if gift_tax != "Not unlocked" and gift_tax is not None else ""
    cosmetics = await get_cosmetics(pool, guild.id, member.id)
    color = "`Not unlocked`"
    if cosmetics and cosmetics["embed_color"]:
        chosen = cosmetics.get("selected_embed_color_hex")
        color = f"`{chosen}`" if chosen else "`Unlocked but not set`"
    perks = {
        f"{MORA_EMOTE} {CURRENCY_NAME} Boost": f"`+{stats.get('mora_boost', 0)}%`",
        ":arrow_up_small: Daily Chest Upgrades": f"`{stats.get('chest_upgrades', 4)}`",
        ":gift: Gift Tax": f"`{gift_tax}{percent}`",
        "🧲 Minigame Summons": f"`{stats.get('minigame_summons', 0)}`",
        "🏷️ Shop Discount": f"`{stats.get('shop_discount', 0)}%`",
        f"🏰 {KINGDOM_NAME} Discount": f"`{stats.get('domain_discount', 0)}%`",
        "🎨 Custom Accent Color": color,
        f"{PRESTIGE_EMOTE} Prestige": f"`{data.get('prestige', 0)}`",
    }
    below = (
        "\n`✅` = Tier reached     `🔄` = In progress     `🔐` = Locked\n"
        "### Perks\n"
        + "\n".join(f"{name} {value}" for name, value in perks.items())
        + "\n-# XP and perks are counted separately in each server."
    )
    table = track_table(track, current_tier, room - len(above) - len(below))
    return f"{above}{table}{below}"


async def quests_text(
    client, member: discord.Member, channel_id: int, room: int = TEXT_ROOM
) -> str:
    """Gives a member's daily, weekly and monthly quests in `room` characters, renewed first when they ran out."""
    guild = member.guild
    await update_quest(member.id, guild.id, channel_id, 0, client, refresh_only=True)
    saved = await get_quest_data(client.pool, guild.id, member.id)

    lines = []
    for duration in ["daily", "weekly", "monthly"]:
        cycle = saved.get(duration, {})
        quests = cycle.get("quests", {})
        if not quests:
            continue
        end_time = cycle.get("end_time", 0)
        reset = f"<t:{end_time}:R>" if end_time else "Unknown"
        lines.append(
            f"### {duration.capitalize()} Quests - `{QUEST_XP_REWARDS[duration]}` XP each *(resets {reset})*"
        )
        for quest, progress in quests.items():
            status = f"`{progress['current']}/{progress['goal']}`"
            if quest in cycle.get("completed", {}):
                status += f" {YES_EMOTE}"
            lines.append(f"- {QUEST_DESCRIPTIONS.get(quest, quest)}: {status}")
        if cycle.get("bonus_awarded"):
            lines.append(
                f"-# {REPLY_EMOTE} *`{QUEST_BONUS_XP[duration]}` XP bonus already claimed! {RESOLVED_EMOTE}*"
            )
        else:
            lines.append(
                f"-# {REPLY_EMOTE} *Complete all for `+{QUEST_BONUS_XP[duration]}` XP bonus! {UNRESOLVED_EMOTE}*"
            )
    if lines:
        return fitted(lines, room)
    starts = [s.start_ts for s in SEASONS if s.start_ts > time.time()]
    if starts:
        return f"No active quests. The next season starts <t:{int(min(starts))}:R>."
    return "No active quests."


async def chest_text(pool, member: discord.Member, own: bool) -> tuple[str, int]:
    """Gives a member's chest streak and the chests they opened, and how many days of a broken streak they may buy back."""
    guild_id = member.guild.id
    current, longest, broken = streak_state(
        await get_chest_streaks(pool, guild_id, member.id)
    )
    chests, total_chests = await chest_counts_text(pool, guild_id, member.id)
    lines = [
        f"### {MORA_CHEST_NAME}",
        f"{EMOTE_STREAK} **Streak** {days(current)} {EMOTE_BLANK}"
        f"{EMOTE_MAX_STREAK} **Best** {days(longest)}",
        f"{chests}\n**Opened** `{total_chests}`",
    ]
    restorable = max(0, longest - current) if broken and own else 0
    if restorable:
        lines.append(
            f"💔 Your streak broke. You can restore up to {days(restorable)} towards"
            f" your best streak for {MORA_EMOTE} `{STREAK_RESTORE_COST_PER_DAY:,}` a day."
        )
    return "\n".join([*lines, STREAK_TIP]), restorable


async def sigils_text(pool, member: discord.Member, channel) -> str:
    """Gives what a member earned from chat today, the limit, and the roles that raise the limit in this channel."""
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
        if role not in member.roles:
            bonuses.append(f"-# {DOT_EMOTE} {role.mention} `{bonus}`")
            continue
        if str(bonus).startswith("+"):
            cap += int(str(bonus).lstrip("+"))
        else:
            cap = max(cap, int(bonus))
        bonuses.append(f"{DOT_EMOTE} {role.mention} `{bonus}` {YES_EMOTE}")

    lines = [
        f"### {SIGIL_CURRENCY_NAME} From Chat",
        f"`{today.get('earnings', 0)}/{cap}` {SIGIL_CURRENCY_NAME} earned today."
        f" The count resets <t:{int(reset.timestamp())}:R>.",
    ]
    if bonuses:
        lines += ["**Roles That Raise the Daily Limit**", fitted(bonuses, SHORT_LIST)]
    messages = settings.get("chat_msg_range", list(DEFAULT_CHAT_MSG_RANGE))
    lines.append(
        f"-# Send {'-'.join(str(count) for count in messages[:2])} messages in a"
        f" channel that has {SIGIL_CURRENCY_NAME} on to earn a batch."
    )
    return "\n".join(lines)


def kingdom_text(embed: discord.Embed) -> str:
    """Gives the kingdom embed as text: its title, description, one line pair per building, and its footer."""
    lines = [f"### {embed.title}", embed.description]
    lines += [f"**{field.name}**\n{field.value}" for field in embed.fields]
    return "\n".join([*lines, f"-# {embed.footer.text}"])


def owned_line(name, count: int, since: int, pinned: bool) -> str:
    """Gives the inventory line of one item or role a member bought."""
    prefix = "📌 **Pinned:** " if pinned else "- "
    shown = f"<@&{name}>" if is_role(name) else name
    if count > 1:
        return f"{prefix}{shown} **(x{count})** - *First acquired <t:{since}:R>*"
    return f"{prefix}{shown} - *Acquired <t:{since}:R>*"


def inventory_text(items: list) -> str:
    """Lists what a member bought, pinned first, cut to the room one list has."""
    groups = {True: {}, False: {}}
    for name, _, cost, _, timestamp, pinned, *_ in items:
        if cost == 0:
            continue
        count, since = groups[bool(pinned)].get(name, (0, timestamp))
        groups[bool(pinned)][name] = (count + 1, min(since, timestamp))
    lines = [
        owned_line(name, count, since, pinned)
        for pinned in (True, False)
        for name, (count, since) in groups[pinned].items()
    ]
    if not lines:
        return f"Nothing bought yet. Browse the {SlashCommand('shop')} and buy with {SlashCommand('buy')}."

    return fitted(lines)


def milestones_text(milestones: list, items: list) -> str:
    """Lists the milestones a member earned, lowest first, cut to the room one list has."""
    earned = {name: timestamp for name, _, cost, _, timestamp, *_ in items if cost == 0}
    reached = sorted(
        (milestone for milestone in milestones if milestone[1] in earned),
        key=lambda milestone: milestone[2],
    )
    if not reached:
        return f"No {SlashCommand('milestones')} earned yet. Keep earning {CURRENCY_NAME} to reach one."
    return fitted(
        [
            f"- {f'<@&{reward}>' if is_role(reward) else reward} - *Earned at {MORA_EMOTE} `{threshold:,}` <t:{earned[reward]}:R>*"
            for _, reward, threshold, *_ in reached
        ]
    )


def title_line(cosmetics: dict):
    """Gives the heading showing the title a member picked, or None."""
    if cosmetics.get("selected_custom_title"):
        return f"### {cosmetics['selected_custom_title']}"
    key = cosmetics.get("selected_title")
    if not key:
        return None
    for entry in cosmetics.get("titles") or []:
        if len(entry) >= 2 and entry[0] == key:
            pin = "<:rank:1364439165189488854>" if "<a:" not in entry[1] else ""
            return f"### {pin}{entry[1]}"
    return None


async def profile_look(client, member: discord.Member) -> dict:
    """Gives what stays as it is while a panel is open: a member's totals, title, colour and drawn card."""
    pool, guild = client.pool, member.guild
    global_total, global_rank = await standing(
        pool, "minigame_mora", "count", member.id
    )
    global_sigils, global_sigils_rank = await standing(
        pool, "minigame_sigils", "earnings", member.id
    )
    guild_total, guild_rank = await standing(
        pool, "minigame_mora", "count", member.id, guild.id
    )
    guild_sigils, guild_sigils_rank = await standing(
        pool, "minigame_sigils", "earnings", member.id, guild.id
    )

    cosmetics = await get_cosmetics(pool, guild.id, member.id) or {}
    elite = await is_elite_active(pool, member.id, guild.id)
    color_hex = cosmetics.get("selected_embed_color_hex") if elite else None

    animated = cosmetics.get("selected_animated_background") if elite else None
    frame = cosmetics.get("selected_profile_frame")
    customized = (
        os.path.isfile(f"{INVENTORY_BG_PATH}/{member.id}.png")
        or bool(frame)
        or bool(animated)
    )
    look = {}
    if customized:
        background = f"{INVENTORY_BG_PATH}/{member.id}.png"
        if animated:
            background = f"{ANIMATED_INVENTORY_BG_PATH}/{animated}"
            if not os.path.exists(background) and not animated.lower().endswith(".gif"):
                background = f"{background}.gif"
        look = {"bg": background, "profile_frame": frame or None}
    card = await createProfileCard(
        member,
        f"{int(guild_total):,}",
        guild_rank,
        f"{int(guild_sigils):,}",
        guild_sigils_rank,
        f"{int(global_total):,}",
        global_rank,
        f"{int(global_sigils):,}",
        global_sigils_rank,
        accent_color_hex=color_hex,
        font_name=cosmetics.get("selected_font") if elite else None,
        **look,
    )
    everywhere = None
    if global_rank != "N/A" or global_sigils_rank != "N/A":
        everywhere = (
            f"**All Servers**\n"
            f"{GLOBAL_MORA_EMOTE} **`{int(global_total):,}`** {CURRENCY_NAME} {EMOTE_BLANK}"
            f"{GLOBAL_SIGIL_EMOTE} **`{int(global_sigils):,}`** {SIGIL_CURRENCY_NAME}"
        )
    return {
        "color": discord.Color(int(color_hex, 16)) if color_hex else None,
        "elite": elite,
        "title": title_line(cosmetics),
        "customized": customized,
        "everywhere": everywhere,
        "card": Picture(await image_link(client, discord.File(card))),
    }


class RestoreStreak(Modal, title="Restore Your Streak"):
    """Asks how many days of a broken streak to buy back."""

    def __init__(self, panel: "MoraPanel", most: int):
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
        said = await one_payment(interaction, restore_streak(interaction, restored))
        await self.panel.show(interaction, "quests")
        await say(interaction, said)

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


class MoraPanel(LayoutView):
    """The /mora panel: the Profile, Progress and Kingdom of `member`, for the member who opened it."""

    def __init__(self, member: discord.Member, viewer_id: int, look: dict):
        super().__init__(timeout=None)
        self.member, self.viewer_id, self.look = member, viewer_id, look
        self.page, self.closed = "profile", False
        self.header, self.blocks, self.controls = "", [], []
        self.elite_id = None
        self._state = self._edit = self._timer = None

    @property
    def own(self) -> bool:
        """Says whether the member using the panel is the one it shows."""
        return self.viewer_id == self.member.id

    async def open(self, interaction: discord.Interaction, page="profile", **where):
        """Sends the panel, opened on a page, as the answer to an interaction that was already acknowledged."""
        self._state = interaction._state
        if not await self.load(interaction, page):
            return await say(interaction, NO_STATS)
        sent = await interaction.followup.send(view=self, wait=True, **where)
        self.keep(sent.edit)

    async def show(self, interaction: discord.Interaction, page: str):
        """Shows a page on the panel after a press that was already acknowledged."""
        if self.closed:
            return
        if not await self.load(interaction, page):
            return await say(interaction, NO_STATS)
        await interaction.edit_original_response(view=self)
        self.keep(interaction.edit_original_response)

    async def load(self, interaction: discord.Interaction, page: str) -> bool:
        """Reads a page and draws it; False, with the panel left as it was, when the page has nothing to show."""
        pool, member = interaction.client.pool, self.member
        if interaction.user.id == member.id:
            member = self.member = interaction.user
        mora = await get_guild_mora(pool, member.id, member.guild.id)
        sigils = await get_sigils_balance(pool, member.id, member.guild.id)
        header = self.heading(int(mora), int(sigils))
        found = await getattr(self, page)(interaction, TEXT_ROOM - len(header))
        if found is None:
            return False
        self.page, self.header = page, header
        self.blocks, self.controls = found
        self.draw()
        return True

    def heading(self, mora: int, sigils: int) -> str:
        """Gives the top of every page: the member's name, title, and balance in this server."""
        title = self.look["title"]
        lines = [
            f"## {self.member.display_name}",
            f"{GUILD_MORA_EMOTE} **`{mora:,}`** {CURRENCY_NAME} {EMOTE_BLANK}"
            f"{GUILD_SIGIL_EMOTE} **`{sigils:,}`** {SIGIL_CURRENCY_NAME}",
            f"-# {self.member.guild.name}",
        ]
        if title:
            lines.insert(1, title[:TITLE_LIMIT])
        return "\n".join(lines)

    async def profile(self, interaction: discord.Interaction, room: int):
        """Gives the Profile tab: the card, totals everywhere, what was bought and earned, and Sigils from chat."""
        pool, member, look = interaction.client.pool, self.member, self.look
        guild = member.guild
        items = await get_user_inventory(pool, member.id, guild.id)
        milestones = await get_milestones_list(pool, guild.id)
        levels = await get_kingdom_buildings(pool, guild.id, member.id)
        level = sum(levels.values())
        notes = []
        if level > 0:
            notes.append(
                f"-# {KINGDOM_NAME} Rank {get_rank_title(level)} (Lv. {level})"
            )
        if self.own and not look["customized"]:
            notes.append(
                f"-# Give your profile a background, frame and title with {SlashCommand('customize')}."
            )
        if self.own:
            notes.append(
                f"-# Choose what includes you in this server with {SlashCommand(SETTINGS_COMMAND)}."
            )
        blocks = [
            look["card"],
            look["everywhere"],
            f"### Inventory\n{inventory_text(items)}",
            f"### Milestones\n{milestones_text(milestones, items)}",
            await sigils_text(pool, member, interaction.channel),
            "\n".join(notes),
        ]
        return [block for block in blocks if block], []

    async def quests(self, interaction: discord.Interaction, room: int):
        """Gives the first Progress page: the quests, then the chest streak with its restore button."""
        chest, restorable = await chest_text(
            interaction.client.pool, self.member, self.own
        )
        tip = "-# Quests reset at the same time chests do."
        quests = await quests_text(
            interaction.client,
            self.member,
            interaction.channel.id,
            room - len(chest) - len(tip) - 1,
        )
        controls = []
        if restorable:
            restore = Button(
                label="Restore Streak",
                style=discord.ButtonStyle.success,
                emoji="✨",
                custom_id="mora:restore",
            )
            restore.callback = functools.partial(self.ask_days, restorable)
            controls.append(ActionRow(restore))
        return [f"{quests}\n{tip}", chest], controls

    async def track(self, interaction: discord.Interaction, room: int):
        """Gives the Track page of Progress."""
        return [await track_text(interaction.client.pool, self.member, room)], []

    async def stats(self, interaction: discord.Interaction, room: int):
        """Gives the Stats page of Progress with its graph, or None when the member earned nothing yet."""
        member = self.member
        result = await generate_mora_graph(
            interaction.client.pool, member.id, member.guild.id, member.display_name
        )
        if not result:
            return None
        graph, stats = result
        text = "\n".join(f"{name} {value}" for name, value in stats.items())
        link = Picture(await image_link(interaction.client, graph))
        return [f"### Statistics\n{text}", link], []

    async def kingdom(self, interaction: discord.Interaction, room: int):
        """Gives the Kingdom tab, with the upgrade menu when it is the member's own."""
        pool, member = interaction.client.pool, self.member
        embed = await get_kingdom_embed(member, member.guild.id, None, pool)
        if not self.own:
            note = f"-# Only {member.display_name} can upgrade this {KINGDOM_NAME}."
            return [f"{kingdom_text(embed)}\n{note}"], []
        menu = Select(
            placeholder="Choose a building to upgrade",
            options=await self.upgrade_options(pool),
            custom_id="mora:upgrade",
        )
        menu.callback = functools.partial(self.upgrade, menu)
        return [kingdom_text(embed)], [ActionRow(menu)]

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
            price = f"{cost:,}"
            if discount > 0 and lower < cost:
                price = f"{lower:,} (discounted)"
            options.append(
                discord.SelectOption(
                    label=info["name"],
                    description=f"Lv. {level} ➜ Lv. {level+1} | Cost: {price}",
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
        await self.show(interaction, "kingdom")
        await say(interaction, said)

    async def buy_level(self, interaction: discord.Interaction, building: str) -> str:
        """Pays for a building's next level; gives what to tell the member."""
        success, said = await upgrade_building(
            interaction.user.id, interaction.guild.id, building, interaction
        )
        return f"{YES_EMOTE if success else NO_EMOTE} {said}"

    async def ask_days(self, most: int, interaction: discord.Interaction):
        """Opens the box that asks how many days of the streak to restore."""
        await interaction.response.send_modal(RestoreStreak(self, most))

    async def turn(self, page: str, interaction: discord.Interaction):
        """Acknowledges a press on a tab, then shows its page; the Stats graph is drawn after that."""
        await interaction.response.defer()
        await self.show(interaction, page)

    def tab(self, name: str, page: str, opened: bool) -> Button:
        """Gives the button that opens a page; the one already open is lit and cannot be pressed."""
        style = discord.ButtonStyle.primary if opened else discord.ButtonStyle.secondary
        made = Button(
            label=LABELS[name], style=style, disabled=opened, custom_id=f"mora:{name}"
        )
        made.callback = functools.partial(self.turn, page)
        return made

    def navigation(self) -> list:
        """Gives the rows under a page: the pages of the open tab when it has several, the tabs, and the links."""
        here = next(tab for tab, pages in TABS.items() if self.page in pages)
        rows = []
        if len(TABS[here]) > 1:
            rows.append(
                ActionRow(
                    *(self.tab(page, page, page == self.page) for page in TABS[here])
                )
            )
        rows.append(
            ActionRow(*(self.tab(tab, TABS[tab][0], tab == here) for tab in TABS))
        )
        elite = ThanksEliteTrack() if self.look["elite"] else PurchaseEliteTrack()
        self.elite_id = elite.custom_id
        return [*rows, ActionRow(profile_link_button(), elite)]

    def draw(self) -> None:
        """Builds the message from the page last read: the header, its sections, then the controls or the closing note."""
        self.clear_items()
        frame = Container(accent_color=self.look["color"] or discord.Color.gold())
        frame.add_item(TextDisplay(self.header))
        for block in self.blocks:
            if isinstance(block, Picture):
                frame.add_item(MediaGallery(discord.MediaGalleryItem(block)))
                continue
            frame.add_item(Separator())
            frame.add_item(TextDisplay(block))
        frame.add_item(Separator())
        if self.closed:
            frame.add_item(TextDisplay(CLOSED))
            rows = [ActionRow(profile_link_button())]
        else:
            rows = [*self.controls, *self.navigation()]
        for row in rows:
            frame.add_item(row)
        self.add_item(frame)

    def keep(self, edit) -> None:
        """Remembers how to edit the panel's message and restarts the time the panel stays open."""
        if self.closed:
            return
        self._edit = edit
        if self._timer:
            self._timer.cancel()
        self._timer = asyncio.create_task(self.close_later())

    async def close_later(self) -> None:
        """Waits out the panel's lifetime, then takes its controls away and names the command that opens a new one."""
        await asyncio.sleep(LIFETIME)
        self.closed = True
        self.stop()
        store = getattr(self._state, "_view_store", None)
        getattr(store, "_views", {}).pop(getattr(self, "_cache_key", None), None)
        self.draw()
        with contextlib.suppress(discord.HTTPException):
            await self._edit(view=self)

    async def copy(self, interaction: discord.Interaction, page: str) -> None:
        """Sends whoever pressed a tab of someone else's panel their own private panel, opened on that page."""
        await interaction.response.defer(ephemeral=True, thinking=True)
        panel = MoraPanel(self.member, interaction.user.id, self.look)
        await panel.open(interaction, page, ephemeral=True)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        """Lets the member who opened the panel use it; anyone may open the Elite offer, and a tab gives anyone else their own copy."""
        pressed = interaction.data.get("custom_id")
        if interaction.user.id == self.viewer_id or pressed == self.elite_id:
            return True
        name = f"{pressed}".removeprefix("mora:")
        if name in TABS:
            await self.copy(interaction, TABS[name][0])
        elif name in LABELS:
            await self.copy(interaction, name)
        else:
            await say(interaction, NOT_YOURS)
        return False

    async def on_error(self, interaction: discord.Interaction, error: Exception, item):
        """Answers a failed press with the apology and keeps the details in the log."""
        log.error("The /%s panel failed", BALANCE_COMMAND, exc_info=error)
        with contextlib.suppress(discord.HTTPException):
            await say(interaction, WENT_WRONG)


class SettingsPanel(panels.Panel):
    """The /mora-settings panel: what a member turned on and off for themselves in this server."""

    title = "Your Minigame Settings"
    intro = "Choose what includes you in this server. A change here is only for you."
    apology = WENT_WRONG
    status = False

    def __init__(self, interaction: discord.Interaction):
        super().__init__(interaction)
        self.channel, self.pool = interaction.channel, interaction.client.pool
        self.member = getattr(interaction.namespace, "user", None) or interaction.user
        if self.member.id != self.owner_id:
            self.title = f"{self.member.display_name}'s Minigame Settings"
            self.intro = "What this member has on for themselves in this server."

    async def load(self) -> None:
        """Reads what the member turned off and what this channel has on."""
        self.off = await get_user_minigame_settings(
            self.pool, self.guild.id, self.member.id
        )
        self.here = await get_channel_settings(self.pool, self.channel.id) or {}

    def settings(self) -> list:
        """Lists each switch with what it does as it stands, then what this channel has on."""
        own = self.member.id == self.owner_id
        rows, on_here = [], []
        for column, needed, name, when_on, when_off in SWITCHES:
            off = self.off[column]
            switch = None
            if own:
                switch = self.button(
                    "Turn On" if off else "Turn Off",
                    functools.partial(self.flip, column),
                    discord.ButtonStyle.success if off else discord.ButtonStyle.danger,
                )
            does = when_off if off else when_on
            value = (
                f"{'Off' if off else 'On'}. {does}" if own else "Off" if off else "On"
            )
            rows.append(panels.Setting(name, value, switch))
            if self.here.get(needed, False):
                on_here.append(name)
        return [*rows, panels.Setting("This Channel", self.channel_line(on_here))]

    def channel_line(self, on_here: list) -> str:
        """Says which of the three an admin has on in this channel."""
        has = (
            f"{listed(on_here)} {'is' if len(on_here) == 1 else 'are'} on"
            if on_here
            else "None of these is on"
        )
        return (
            f"{has} in <#{self.channel.id}>. Each one works only in channels where"
            f" an admin has it on, with {SlashCommand('events settings')}."
        )

    async def flip(self, column: str, interaction: discord.Interaction) -> None:
        """Turns one switch the other way for the member."""
        guild_id, user_id = self.guild.id, self.owner_id
        own = await get_user_minigame_settings(self.pool, guild_id, user_id)
        await upsert_user_minigame_setting(
            self.pool, guild_id, user_id, column, not own[column]
        )
        chests = interaction.client.get_cog("TheEventItself")
        if chests and hasattr(chests, "chest_system"):
            chests.chest_system.invalidate_flag_cache(guild_id, user_id)


def gift_notice(donor, user, amount: int, tax_rate, tax: int) -> LayoutView:
    """Gives the one public message of a gift: who gave what to whom, and what the giver paid."""
    notice = LayoutView(timeout=None)
    notice.add_item(
        Container(
            TextDisplay(
                f"### {GIFT_STAR} Gift Sent\n"
                f"{donor.mention} gifted {user.mention} {MORA_EMOTE} `{amount:,}`.\n"
                f"-# {donor.display_name} paid {MORA_EMOTE} `{amount + tax:,}`, which is"
                f" the gift plus {tax_rate}% gift tax of {MORA_EMOTE} `{tax:,}`."
            ),
            accent_color=0x2ECC71,
        )
    )
    return notice


class Mora(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(
        name=BALANCE_COMMAND,
        description=f"See a member's {CURRENCY_NAME}, progress and {KINGDOM_NAME}",
    )
    @app_commands.guild_only()
    @app_commands.describe(user="The member to look at (yourself if left empty)")
    async def mora(self, interaction: discord.Interaction, user: discord.Member = None):
        await interaction.response.defer(thinking=True)
        user = user or interaction.user
        look = await profile_look(interaction.client, user)
        await MoraPanel(user, interaction.user.id, look).open(interaction)

    @app_commands.command(
        name=SETTINGS_COMMAND,
        description="Choose which chat minigame features include you in this server",
    )
    @app_commands.guild_only()
    @app_commands.describe(
        user="The member whose settings to look at (your own if left empty)"
    )
    async def settings(
        self, interaction: discord.Interaction, user: discord.Member = None
    ):
        await SettingsPanel.open(interaction)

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
                    await asked.edit(content=unsent, view=None)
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
