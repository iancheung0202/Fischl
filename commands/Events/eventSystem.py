"""/events settings: the panel where admins set a channel's minigames, chests and Sigils."""

import contextlib
import dataclasses
import functools
import re

import discord
from discord import app_commands
from discord.ext import commands

from commands.Events.config import (
    DEFAULT_CHAT_MAX_CAP,
    DEFAULT_CHAT_MSG_RANGE,
    DEFAULT_CHAT_RANGE,
    LETTER_LIST,
    MINIGAME_TITLES,
    MORA_CHEST_MAX_STREAK_BONUS,
    MORA_CHEST_REWARDS,
    MORA_CHEST_SPAWN_REQ,
    MORA_CHEST_STREAK_BONUS,
    MORA_CHEST_TIERS,
    MORA_CHEST_UPGRADE_CHANCES,
    MORA_CHEST_UPGRADE_TIMES,
    MORA_EMOTE,
    SIGIL_CURRENCY_NAME,
    SIGIL_EMOTE,
)
from commands.Events.helperFunctions import (
    GUILD_SETTINGS_FALLBACK,
    get_channel_settings,
    get_guild_settings,
    parse_boosted_roles,
    serialize_boosted_roles,
    upsert_channel_settings,
    upsert_guild_settings,
)
from shared.Utility import panels
from utils.replies import NO, WENT_WRONG, YES, failed, say

# How many messages apart games start for each spawn rate in the menu.
FREQUENCIES = {
    2: "Constant",
    10: "Very Frequent",
    20: "Frequent",
    30: "Occasional",
    50: "Uncommon",
    100: "Rare",
    200: "Very Rare",
}
# The most options Discord takes in one menu, boxes in one form and characters in one box.
MENU, BOX = 25, 4000
# The largest number a Postgres integer column holds.
LARGEST = 2_147_483_647
# How many boosted roles the Sigils section lists; each of the others shows once it is selected.
LISTED = 5
EVERYWHERE = "These settings apply to every channel of the server."
CAP_EVERYWHERE = "The daily cap applies to every channel of the server."
NO_BOOSTS = "No role has a boost in this channel."
# Where an interaction carries the channel, section and role a panel is opened on.
AT = "minigame_settings"
# A channel's first row starts with games off; the column's own default would turn them on with chests or Sigils.
NEW_ROW = (
    "INSERT INTO minigame_settings (channel_id, minigames_enabled) VALUES ($1, FALSE)"
    " ON CONFLICT (channel_id) DO NOTHING"
)


@dataclasses.dataclass
class Section:
    """One page of the panel: the column that turns it on, its title, its emoji, what it does and what turning it off means."""

    column: str
    title: str
    emoji: str
    intro: str
    off: str


SECTIONS = {
    "minigames": Section(
        "minigames_enabled",
        "Minigames",
        "🎮",
        "Games start in this channel as members chat, and the winners earn Mora.",
        "Turn off minigames in {channel}? No more games start there. Nothing is"
        " deleted, and the selected games, the spawn rate and the multiplier are kept.",
    ),
    "chests": Section(
        "chests_enabled",
        "Chests",
        "🎁",
        "A member who chats in this channel earns a chest of Mora once a day.",
        "Turn off chests in {channel}? Messages there no longer count toward a"
        " member's daily chest. Nothing is deleted, and the server's chest settings"
        " are kept.",
    ),
    "sigils": Section(
        "chat_enabled",
        SIGIL_CURRENCY_NAME,
        SIGIL_EMOTE,
        f"Members earn {SIGIL_CURRENCY_NAME} for chatting in this channel, up to a"
        " daily cap.",
        f"Turn off {SIGIL_CURRENCY_NAME} in {{channel}}? Members no longer earn"
        f" {SIGIL_CURRENCY_NAME} for chatting there. Nothing is deleted, and the"
        " amounts and boosted roles are kept.",
    ),
}


WHOLE = re.compile(r"-?[0-9]+")


class Refused(Exception):
    """What was typed cannot be saved; the text is what to tell the admin."""


def whole(text: str, what: str, least: int = 0) -> int:
    """Reads one whole number from `least` up to what the database holds."""
    if not WHOLE.fullmatch(text.strip()):
        raise Refused(f"{what} must be a whole number.")
    value = int(text)
    if value < least:
        raise Refused(f"{what} can't be below {least}.")
    if value > LARGEST:
        raise Refused(f"{what} can't be above {LARGEST:,}.")
    return value


def span(lowest: str, highest: str) -> list:
    """Reads a lowest and a highest number above zero; one number when no highest was typed."""
    low = whole(lowest, "The lowest", 1)
    if not highest.strip():
        return [low]
    high = whole(highest, "The highest", 1)
    if high < low:
        raise Refused("The highest can't be below the lowest.")
    return [low, high]


def parts(text: str) -> list:
    """Splits what was typed at its commas, dropping the empty parts."""
    return [part.strip() for part in text.split(",") if part.strip()]


def words(what: str):
    """Gives a reader of comma-separated texts that asks for at least two."""

    def read(text: str) -> list:
        found = parts(text)
        if len(found) < 2:
            raise Refused(f"Enter at least 2 {what}, separated by commas.")
        return found

    return read


def links(text: str) -> list:
    """Reads at least two comma-separated links."""
    found = words("image links")(text)
    if not all(link.startswith(("https://", "http://")) for link in found):
        raise Refused("Each image link must start with `https://`.")
    return found


def multiplier(text: str) -> float:
    """Reads a Mora multiplier the column can hold."""
    try:
        value = float(text.strip())
    except ValueError:
        raise Refused("The multiplier must be a number such as `1.5`.")
    if not 0.01 <= value <= 99.99:
        raise Refused("The multiplier must be between 0.01 and 99.99.")
    return value


def rewards(text: str) -> list:
    """Reads at least two comma-separated amounts of Mora."""
    found = parts(text)
    if len(found) < 2:
        raise Refused("Enter at least 2 rewards, separated by commas.")
    return [whole(part, "Each reward") for part in found]


def chances(text: str) -> list:
    """Reads comma-separated chances from 0 to 1."""
    try:
        values = [float(part) for part in parts(text)]
    except ValueError:
        raise Refused("Each chance must be a number from 0 to 1, such as `0.30`.")
    if not all(0 <= value <= 1 for value in values):
        raise Refused("Each chance must be between 0 and 1.")
    return values


def boost(added: str, raised: str) -> str:
    """Reads a role's boost from its two boxes into what is saved: "+20" adds to the daily cap, "80" raises it."""
    if added.strip() and raised.strip():
        raise Refused("Fill in only one of the two boxes.")
    if added.strip():
        return f"+{whole(added.lstrip().removeprefix('+'), 'What is added', 1)}"
    if raised.strip():
        return f"{whole(raised, 'The daily cap', 1)}"
    raise Refused(
        "Fill in one of the two boxes. To delete the boost, press **Remove Boost**."
    )


def column(name: str, read):
    """Gives a reader of a form that saves what `read` gives in this column."""
    return lambda *typed: {name: read(*typed)}


def streak(daily: str, highest: str) -> dict:
    """Reads the streak bonus of a day and the most it grows to."""
    return {
        "chests_streak_bonus": whole(daily, "The bonus per day"),
        "chests_max_streak_bonus": whole(highest, "The highest bonus"),
    }


def joined(values) -> str:
    """Writes a saved list the way it is typed."""
    return ", ".join(f"{value}" for value in values or [])


def decimals(values) -> str:
    """Writes saved chances with two decimals, the way they are typed."""
    return ", ".join(f"{float(value):.2f}" for value in values or [])


def spaced(values) -> str:
    """Writes a saved list of emotes side by side."""
    return " ".join(f"{value}" for value in values or [])


def pictures(values) -> str:
    """Writes saved image links as numbered links, or as their count when they are too long to list."""
    values = list(values or [])
    links = ", ".join(f"[{at}]({link})" for at, link in enumerate(values, 1))
    return links if len(links) <= panels.VALUE_LIMIT else f"{len(values):,} pictures"


def chips(values) -> str:
    """Writes a saved list of numbers as one small box each, with thousands apart."""
    return " ".join(
        f"`{value:,}`" if isinstance(value, int) else f"`{value}`"
        for value in values or []
    )


def chance_chips(values) -> str:
    """Writes saved chances as one small box each, the way they are typed."""
    return " ".join(f"`{float(value):.2f}`" for value in values or [])


def spread(values, unit: str) -> str:
    """Writes a saved range as "4 to 6 messages", or "5 messages" for one number."""
    values = list(values or [])
    if not values:
        return "Not set"
    if len(values) == 1 or values[0] == values[-1]:
        return f"{values[0]:,} {unit}".strip()
    return f"{values[0]:,} to {values[-1]:,} {unit}".strip()


def boost_words(saved, short: bool = False) -> str:
    """Says what a saved boost does, in a few words for a list."""
    saved = f"{saved}"
    amount = saved.removeprefix("+")
    if not amount.isdigit() or len(amount) > 10:
        return f"`{saved[:20]}`"
    if saved.startswith("+"):
        return f"adds {int(amount):,}" + ("" if short else " to the daily cap")
    return f"raises {'' if short else 'the daily cap '}to {int(amount):,}"


def filled(text: str) -> str:
    """Gives a saved value to fill a box with, nothing when it is longer than a box takes."""
    return text if len(text) <= BOX else ""


def halves(items: list, most: int = MENU) -> list:
    """Splits a list into the fewest even parts of at most `most`."""
    count = -(-len(items) // most)
    size = -(-len(items) // count)
    return [items[start : start + size] for start in range(0, len(items), size)]


GAMES = halves(list(zip(LETTER_LIST, MINIGAME_TITLES)))


class MinigamePanel(panels.Panel):
    """The /events settings panel of one channel: its minigames, chests or Sigils, or one role's Sigil boost."""

    apology = WENT_WRONG

    def __init__(self, interaction):
        super().__init__(interaction)
        at = interaction.extras.get(AT) or {}
        self.client = interaction.client
        self.channel_id = at.get("channel") or interaction.channel_id
        self.place = f"<#{self.channel_id}>"
        self.scope = f"in {self.place}"
        self.section = at.get("tab", "minigames")
        # The role whose Sigil boost is shown; None shows the section.
        self.role = at.get("role")

    async def load(self):
        """Reads the channel's and the server's settings, and titles the panel for what it shows."""
        pool = self.client.pool
        self.saved = await get_channel_settings(pool, self.channel_id)
        self.server = await get_guild_settings(pool, self.guild.id)
        self.boosts = await parse_boosted_roles(self.saved.get("chat_boosted_roles"))
        section = SECTIONS[self.section]
        self.on = bool(self.saved.get(section.column))
        self.status = not self.role
        self.title, self.emoji, self.intro = section.title, section.emoji, section.intro
        if self.role:
            self.title = f"{SIGIL_CURRENCY_NAME[:-1]} Boost"
            self.intro = (
                f"Members with <@&{self.role}> can earn more {SIGIL_CURRENCY_NAME} a"
                f" day in {self.place}."
            )

    async def refresh(self, interaction=None):
        """Redraws the panel; one sent again after it expired opens on the same channel, section and role."""
        if interaction:
            interaction.extras[AT] = {
                "channel": self.channel_id,
                "tab": self.section,
                "role": self.role,
            }
        await super().refresh(interaction)

    def settings(self):
        """Lists one role's boost, or the settings of the page shown."""
        if self.role:
            return self.role_settings()
        return {
            "minigames": self.game_settings,
            "chests": self.chest_settings,
            "sigils": self.sigil_settings,
        }[self.section]()

    def tabs(self):
        """Gives the way back from a role's boost, or the three pages, each with a dot for on or off in this channel."""
        if self.role:
            return [self.back(self.close_role)]
        return [
            self.tab(
                section.title,
                functools.partial(self.show, key),
                key == self.section,
                panels.ON_DOT if self.saved.get(section.column) else panels.OFF_DOT,
            )
            for key, section in SECTIONS.items()
        ]

    async def show(self, tab, interaction):
        """Shows another page."""
        self.section, self.role, self.page = tab, None, 0

    def typed(self, name, value, hint, label, boxes, save, read, title=None):
        """Gives the line of a setting that is typed into a form, which explains it."""
        handler = functools.partial(self.set_typed, save, read)
        form = self.form(label, title or name, boxes, handler, hint=hint)
        return panels.Setting(name, value, form)

    def range_line(self, name, key, fallback, unit, hint, label, save, emote=""):
        """Gives the line of a lowest and a highest number, or of one number."""
        values = list(self.source(save).get(key) or fallback)
        boxes = [
            panels.box("Lowest", f"{values[0]}"),
            panels.box(
                "Highest (leave empty for an exact number)",
                f"{values[1]}" if len(values) > 1 else "",
                required=False,
            ),
        ]
        value = f"{emote} {spread(values, unit)}".strip()
        return self.typed(name, value, hint, label, boxes, save, column(key, span))

    def source(self, save) -> dict:
        """Gives what is saved now where `save` writes: the server's settings or the channel's."""
        return self.server if save == self.save_server else self.saved

    # Minigames

    def game_settings(self):
        """Lists the spawn rate, the multiplier and the games, a menu for each part of them."""
        rate = self.saved.get("minigames_frequency", 50)
        named = f"{FREQUENCIES[rate]}, about" if rate in FREQUENCIES else "About"
        times = float(self.saved.get("mora_multiplier", 1.0))
        on = set(self.saved.get("minigames_list") or [])
        count = sum(letter in on for letter in LETTER_LIST)
        return [
            panels.Setting(
                "Spawn Rate",
                f"{named} 1 in {rate:,} messages" if rate else "Never",
                self.choice(
                    self.set_rate,
                    {
                        f"{every}": f"{name}, about 1 in {every} messages"
                        for every, name in FREQUENCIES.items()
                    },
                    f"{rate}",
                    placeholder="Select a spawn rate",
                ),
            ),
            self.typed(
                "Mora Multiplier",
                f"x{times:g}",
                "Mora earned from games in this channel is multiplied by this.",
                "Change Multiplier",
                [panels.box("Multiplier from 0.01 to 99.99", f"{times:g}")],
                self.save_channel,
                column("mora_multiplier", multiplier),
            ),
            panels.Setting(
                "Games",
                f"{count} of {len(LETTER_LIST)} selected",
                [self.game_menu(part, on) for part in GAMES],
            ),
        ]

    def game_menu(self, part, on):
        """Gives the menu of one part of the games, with the ones that are on selected."""
        first = sum(len(one) for one in GAMES[: GAMES.index(part)]) + 1
        menu = discord.ui.Select(
            placeholder=f"Select games {first} to {first + len(part) - 1}",
            min_values=0,
            max_values=len(part),
            options=[
                discord.SelectOption(label=title, value=letter, default=letter in on)
                for letter, title in part
            ],
        )
        letters = [letter for letter, _ in part]

        async def chosen(interaction):
            handler = functools.partial(self.set_games, letters)
            await self.act(handler, interaction, menu.values)

        menu.callback = chosen
        return menu

    async def set_rate(self, interaction, value):
        """Saves how many messages apart games start."""
        if int(value) in FREQUENCIES:
            await self.save_channel(minigames_frequency=int(value))

    async def set_games(self, letters, interaction, picked):
        """Saves which games of one menu are on, leaving the games of the other menus as they are."""
        saved = await get_channel_settings(self.client.pool, self.channel_id)
        on = [one for one in saved.get("minigames_list") or [] if one not in letters]
        on += [letter for letter in letters if letter in picked]
        known = [letter for letter in LETTER_LIST if letter in on]
        others = [one for one in on if one not in LETTER_LIST]
        await self.save_channel(minigames_list=known + others)

    # Chests

    def chest_settings(self):
        """Lists what earns a chest, how it upgrades and the streak bonus, then the five lists of the tiers."""
        server, save = self.server, self.save_server
        tries = server.get("chests_base_upgrade_chances", MORA_CHEST_UPGRADE_TIMES)
        daily = server.get("chests_streak_bonus", MORA_CHEST_STREAK_BONUS)
        most = server.get("chests_max_streak_bonus", MORA_CHEST_MAX_STREAK_BONUS)
        return [
            self.range_line(
                "Messages for a Chest",
                "chests_spawn_req",
                MORA_CHEST_SPAWN_REQ,
                "messages",
                "How many effortful messages a member sends before their chest appears.",
                "Change Messages",
                save,
            ),
            self.typed(
                "Upgrade Tries",
                f"{tries:,}",
                "How many chances every chest gets to upgrade to the next tier.",
                "Change Tries",
                [panels.box("Upgrade Tries", f"{tries}")],
                save,
                column(
                    "chests_base_upgrade_chances",
                    functools.partial(whole, what="The number of tries"),
                ),
            ),
            self.typed(
                "Streak Bonus",
                f"{MORA_EMOTE} +{daily:,} a day, up to {most:,}",
                "Added to the chest of a member who claims one every day.",
                "Change Bonus",
                [
                    panels.box("Bonus per Day", f"{daily}"),
                    panels.box("Highest Bonus", f"{most}"),
                ],
                save,
                streak,
            ),
            panels.Note(EVERYWHERE),
            panels.Heading("Chest Tiers"),
            *(self.tier_line(*tier) for tier in TIERS),
        ]

    def tier_line(
        self, name, key, fallback, shown, typed, hint, label, box, read, long
    ):
        """Gives the line of one comma-separated list of the chest tiers."""
        values = self.server.get(key, fallback)
        return self.typed(
            name.removeprefix("Tier "),
            shown(values) or "None",
            hint,
            label,
            [panels.box(box, filled(typed(values)), long=long)],
            self.save_server,
            column(key, read),
            title=name,
        )

    # Sigils

    def sigil_settings(self):
        """Lists what a payout is, how many messages earn one and the server's daily cap, then the boosted roles."""
        cap = self.server.get("chat_max_cap", DEFAULT_CHAT_MAX_CAP)
        return [
            self.range_line(
                f"{SIGIL_CURRENCY_NAME} per Payout",
                "chat_range",
                DEFAULT_CHAT_RANGE,
                "",
                "What a member earns each time they have chatted enough in this channel.",
                f"Change {SIGIL_CURRENCY_NAME}",
                self.save_channel,
                SIGIL_EMOTE,
            ),
            self.range_line(
                "Messages per Payout",
                "chat_msg_range",
                DEFAULT_CHAT_MSG_RANGE,
                "messages",
                "How many effortful messages in this channel earn one payout.",
                "Change Messages",
                self.save_channel,
            ),
            self.typed(
                "Daily Cap",
                f"{SIGIL_EMOTE} {cap:,}",
                "The most a member earns in a day. It applies to the whole server.",
                "Change Cap",
                [panels.box("Daily Cap", f"{cap}")],
                self.save_server,
                column(
                    "chat_max_cap",
                    functools.partial(whole, what="The daily cap", least=1),
                ),
            ),
            panels.Note(CAP_EVERYWHERE),
            panels.Heading("Boosted Roles"),
            panels.Setting(
                "",
                self.boost_list(),
                self.role_select(
                    self.open_role,
                    assignable=False,
                    placeholder="Select a role to set or remove its boost",
                ),
            ),
        ]

    def boost_list(self) -> str:
        """Lists the first boosted roles of the channel and says how many more there are."""
        lines = [
            f"<@&{role}> {boost_words(saved, short=True)}"
            for role, saved in self.boosts[:LISTED]
        ]
        more = len(self.boosts) - len(lines)
        if more > 0:
            lines.append(f"*And {more:,} more.*")
        return "\n".join(lines or [NO_BOOSTS])

    def role_settings(self):
        """Lists the opened role's boost, with the way to change it and, when it has one, to delete it."""
        saved = next((one for role, one in self.boosts if role == self.role), None)
        added = saved[1:] if saved and f"{saved}".startswith("+") else ""
        raised = f"{saved}" if saved and not added else ""
        boxes = [
            panels.box("Add to the Daily Cap", filled(added), required=False),
            panels.box("Or Raise the Daily Cap To", filled(raised), required=False),
        ]
        line = self.typed(
            "Boost",
            boost_words(saved).capitalize() if saved else "No boost",
            "A boost adds to the server's daily cap, or raises it to a number.",
            "Change Boost",
            boxes,
            functools.partial(self.save_boost, self.role),
            boost,
        )
        if saved:
            remove = self.button(
                "Remove Boost",
                functools.partial(self.remove_boost, self.role),
                discord.ButtonStyle.danger,
            )
            line.control = [line.control, remove]
        return [line]

    async def open_role(self, interaction, role):
        """Shows the boost of the selected role."""
        self.role = role and role.id

    async def close_role(self, interaction):
        """Shows the Sigils section again."""
        self.role = None

    async def other_boosts(self, role: int) -> list:
        """Gives the boosts of the channel's other roles as they are saved now."""
        saved = await get_channel_settings(self.client.pool, self.channel_id)
        boosts = await parse_boosted_roles(saved.get("chat_boosted_roles"))
        return [one for one in boosts if one[0] != role]

    async def save_boost(self, role: int, value: str):
        """Saves one role's boost next to the boosts of the other roles."""
        boosts = await self.other_boosts(role) + [[role, value]]
        await self.save_channel(
            chat_boosted_roles=await serialize_boosted_roles(boosts)
        )

    async def remove_boost(self, role: int, interaction):
        """Deletes one role's boost once the admin confirms, and shows the Sigils section again."""
        press = await self.ask(
            interaction,
            f"Remove the boost of <@&{role}> in {self.place}? This deletes the boost."
            " Members with the role keep what they earned.",
            "Remove Boost",
        )
        if press is None:
            return
        await press.response.defer()
        boosts = await self.other_boosts(role)
        await self.save_channel(
            chat_boosted_roles=await serialize_boosted_roles(boosts)
        )
        self.role = None
        with contextlib.suppress(discord.HTTPException):
            await press.edit_original_response(
                content=f"{YES} The boost of <@&{role}> was removed.", view=None
            )

    # Saving

    async def set_typed(self, save, read, interaction, *typed):
        """Saves what a form's boxes read as, or says why what was typed cannot be used."""
        try:
            values = read(*typed)
        except Refused as problem:
            return await say(interaction, f"{NO} {problem}")
        await (save(**values) if isinstance(values, dict) else save(values))

    async def save_channel(self, **values):
        """Saves settings of the channel and has the running games read them again."""
        pool = self.client.pool
        await pool.execute(NEW_ROW, self.channel_id)
        await upsert_channel_settings(pool, self.channel_id, **values)
        self.changed()

    async def save_server(self, **values):
        """Saves settings of the server and has the running games read them again."""
        await upsert_guild_settings(self.client.pool, self.guild.id, **values)
        self.changed()

    def changed(self):
        """Makes the running games read the settings again."""
        cog = self.client.get_cog("TheEventItself")
        if cog:
            cog.cache.invalidate_all()

    def off_warning(self):
        """Says what turning the section off stops, and that nothing is deleted."""
        return SECTIONS[self.section].off.format(channel=self.place)

    async def turn_on(self, interaction):
        """Turns the section on in the channel; minigames start with every game when none was selected."""
        changes = {SECTIONS[self.section].column: True}
        if self.section == "minigames":
            saved = await get_channel_settings(self.client.pool, self.channel_id)
            if not saved.get("minigames_list"):
                changes["minigames_list"] = list(LETTER_LIST)
        await self.save_channel(**changes)

    async def turn_off(self, interaction):
        """Turns the section off in the channel and keeps its settings."""
        await self.save_channel(**{SECTIONS[self.section].column: False})


# The five lists of the chest tiers: name, column, default, how it is shown, how it is typed, hint, button, box, reader, long box.
TIERS = [
    (
        "Tier Names",
        "chests_tier_names",
        MORA_CHEST_TIERS,
        joined,
        joined,
        "The tiers a chest goes through, from the first to the best.",
        "Change Names",
        "Tier Names, separated by commas",
        words("tier names"),
        False,
    ),
    (
        "Tier Rewards",
        "chests_tier_rewards",
        MORA_CHEST_REWARDS,
        chips,
        joined,
        "The Mora in a chest of each tier, in the order of the names.",
        "Change Rewards",
        "Mora per Tier, separated by commas",
        rewards,
        False,
    ),
    (
        "Tier Upgrade Chances",
        "chests_upgrade_chances",
        MORA_CHEST_UPGRADE_CHANCES,
        chance_chips,
        decimals,
        "The chance, from 0 to 1, that a chest of each tier upgrades to the next.",
        "Change Chances",
        "Chances from 0 to 1, separated by commas",
        chances,
        False,
    ),
    (
        "Tier Emotes",
        "chests_emotes",
        GUILD_SETTINGS_FALLBACK["chests_emotes"],
        spaced,
        joined,
        "The emote shown for each tier.",
        "Change Emotes",
        "Emotes, separated by commas",
        words("emotes"),
        True,
    ),
    (
        "Tier Icons",
        "chests_icons",
        GUILD_SETTINGS_FALLBACK["chests_icons"],
        pictures,
        joined,
        "The picture shown on a chest of each tier.",
        "Change Icons",
        "Image Links, separated by commas",
        links,
        True,
    ),
]


@app_commands.guild_only()
class EventSystem(commands.GroupCog, name="events"):
    """The /events commands."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        super().__init__()

    @app_commands.command(
        name="settings",
        description="Set up minigames, chests and Sigils for a channel",
    )
    @app_commands.describe(
        channel="The channel to set up (this channel if left empty)",
    )
    @app_commands.checks.has_permissions(manage_guild=True, manage_channels=True)
    async def events_settings(
        self, interaction: discord.Interaction, channel: discord.TextChannel = None
    ) -> None:
        """Opens the settings panel of a channel."""
        interaction.extras[AT] = {"channel": channel.id if channel else None}
        await MinigamePanel.open(interaction)

    @events_settings.error
    async def events_settings_error(
        self, interaction: discord.Interaction, error: Exception
    ):
        """Tells the member why the command did not run."""
        await failed(interaction, error)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(EventSystem(bot))
