import asyncio
import json
import logging
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord.ui import Button, TextDisplay

from commands.Events import chat, config, eventSystem, helperFunctions
from shared.Utility import panels
from tests import wire
from tests.pressing import control, press, typed, use
from utils import replies
from utils.replies import NO, YES

GUILD, CHANNEL, OTHER, MEMBER = 10, 30, 31, 42
ROLE, SECOND = 501, 502
SIGILS, SIGIL = config.SIGIL_CURRENCY_NAME, config.SIGIL_EMOTE
MORA = config.MORA_EMOTE
LETTERS = config.LETTER_LIST
# What a channel and a server have before anything is saved, as the tables' own defaults give it.
CHANNEL_DEFAULTS = {
    "mora_multiplier": Decimal("1.00"),
    "minigames_enabled": True,
    "minigames_list": [],
    "minigames_frequency": 50,
    "chests_enabled": False,
    "chat_enabled": False,
    "chat_range": [19, 25],
    "chat_boosted_roles": [],
    "chat_msg_range": [15, 20],
}
SERVER_DEFAULTS = {
    "chests_base_upgrade_chances": 4,
    "chests_tier_names": ["Common", "Exquisite", "Precious", "Luxurious"],
    "chests_tier_rewards": [2500, 7500, 15000, 30000],
    "chests_upgrade_chances": [Decimal("0.30"), Decimal("0.15"), Decimal("0.20")],
    "chests_streak_bonus": 100,
    "chests_max_streak_bonus": 10000,
    "chests_spawn_req": [4, 6],
    "chests_emotes": helperFunctions.GUILD_SETTINGS_FALLBACK["chests_emotes"],
    "chests_icons": helperFunctions.GUILD_SETTINGS_FALLBACK["chests_icons"],
    "chat_max_cap": 60,
}
OTHERS = {
    "minigames": ("Minigames", "Show Minigames"),
    "chests": ("Chests", "Show Chests"),
    "sigils": (SIGILS, f"Show {SIGILS}"),
}
HIGHEST = "Highest (leave empty for an exact number)"


@pytest.fixture
async def server(pool):
    """A server whose bot has the minigame tables on the throwaway database; `cleared` counts cache resets."""
    await helperFunctions.create_tables(pool)
    found = SimpleNamespace(pool=pool, cleared=0)

    def clear():
        found.cleared += 1

    cache = SimpleNamespace(invalidate_all=clear)
    found.bot = MagicMock(pool=pool)
    found.bot.get_cog = lambda name: SimpleNamespace(cache=cache)
    found.guild = MagicMock(id=GUILD)
    roles = {
        number: MagicMock(id=number, mention=f"<@&{number}>")
        for number in (ROLE, SECOND)
    }
    found.guild.get_role = roles.get
    found.cog = eventSystem.EventSystem(found.bot)
    return found


def staff(server, member=MEMBER, channel=CHANNEL):
    """A press by an admin in a channel of the server."""
    return press(
        member, guild=server.guild, client=server.bot, extras={}, channel_id=channel
    )


async def opened(server, channel=None, **more):
    """Runs /events settings, with a channel when one is given, and gives the panel."""
    it = staff(server, **more)
    picked = channel and SimpleNamespace(id=channel)
    await eventSystem.EventSystem.events_settings.callback(server.cog, it, picked)
    return it.followup.send.await_args.kwargs["view"]


def look(panel) -> list:
    """Gives a panel as it reads from top to bottom: its texts, [buttons] and <selects>."""
    lines = []
    for item in panel.walk_children():
        if isinstance(item, TextDisplay):
            lines.append(item.content)
        elif isinstance(item, Button):
            lines.append(f"[{item.label}]")
        elif hasattr(item, "placeholder"):
            lines.append(f"<{item.placeholder}>")
    return lines


def selects(panel) -> list:
    return [item for item in panel.walk_children() if hasattr(item, "placeholder")]


def told(it) -> list:
    """Gives what a press was told privately after it was acknowledged."""
    return [call.args[0] for call in it.followup.send.await_args_list if call.args]


def answering(server, yes=True):
    """Gives a press whose member presses the confirming button or Cancel as soon as they are asked."""
    it = staff(server)
    it.pressed = staff(server)

    async def asked(text=None, **more):
        if isinstance(more.get("view"), replies.Confirm):
            it.question, it.button = text, more["view"].yes.label
            await more["view"].settle(it.pressed, yes)
        return MagicMock(edit=AsyncMock())

    it.followup.send = AsyncMock(side_effect=asked)
    return it


async def push(server, panel, label):
    await use(panel, control(panel, label), it := staff(server))
    return it


async def fill(server, panel, label, *values):
    """Presses a button that opens a form, types the values and sends it; gives the form and the sending."""
    it = await push(server, panel, label)
    form = typed(it.response.send_modal.await_args.args[0], *values)
    await form.on_submit(sent := staff(server))
    return form, sent


async def choose(server, panel, number, *values):
    """Picks values in the panel's menu with this number."""
    menu = selects(panel)[number]
    menu._values = list(values)
    await use(panel, menu, it := staff(server))
    return it


async def pick_role(server, panel, role):
    select = selects(panel)[-1]
    select._values = [] if role is None else [SimpleNamespace(id=role)]
    await use(panel, select, it := staff(server))
    return it


async def row(server, channel=CHANNEL):
    """Gives a channel's saved row without its key, None when it has none."""
    found = await server.pool.fetchrow(
        "SELECT * FROM minigame_settings WHERE channel_id = $1", channel
    )
    return found and {key: value for key, value in dict(found).items() if key != "channel_id"}  # fmt: skip


async def server_row(server):
    found = await server.pool.fetchrow(
        "SELECT * FROM minigame_guild_settings WHERE gid = $1", GUILD
    )
    return found and {key: value for key, value in dict(found).items() if key != "gid"}  # fmt: skip


async def saved(server, **values):
    """Saves a channel's settings the way the old panel did, and resets the counter."""
    await helperFunctions.upsert_channel_settings(server.pool, CHANNEL, **values)


def nav(*sections):
    """Gives the lines that lead to the other sections, as (key, "on" or "off")."""
    lines = []
    for key, state in sections:
        title, label = OTHERS[key]
        lines += [f"**{title}**\nTurned {state} in this channel.", f"[{label}]"]
    return lines


def game_lines(first=13, second=13):
    hint = "-# Only the selected games start in this channel."
    return [
        f"**Games 1 to 13**\n{first} of 13 selected\n{hint}",
        "<Select games>",
        f"**Games 14 to 26**\n{second} of 13 selected\n{hint}",
        "<Select games>",
    ]


def games(state, rate="Uncommon, about 1 in 50 messages", times="x1", picked=(0, 0)):
    switch = "[Turn Off]" if state == "on" else "[Turn On]"
    return [
        f"## Minigames\nGames start in <#{CHANNEL}> as members chat, and the winners earn Mora.",
        f"**Status**\nTurned {state}",
        switch,
        f"**Spawn Rate**\n{rate}\n-# How often a game starts while members chat.",
        "<Select a spawn rate>",
        f"**Mora Multiplier**\n{times}\n-# Mora earned from games in this channel is multiplied by this.",
        "[Change Multiplier]",
        *game_lines(*picked),
    ]


# The command


async def test_the_command_is_for_managers_and_reports_its_error(caplog):
    command = eventSystem.EventSystem.events_settings
    cog = eventSystem.EventSystem(SimpleNamespace())
    assert (command.name, cog.app_command.name) == ("settings", "events")
    assert cog.events_settings.qualified_name == "events settings"
    assert command.description == "Set up minigames, chests and Sigils for a channel"
    assert [(one.name, one.required, one.type) for one in command.parameters] == [
        ("channel", False, discord.AppCommandOptionType.channel)
    ]
    assert command.parameters[0].channel_types == [
        discord.ChannelType.text,
        discord.ChannelType.news,
    ]
    assert command.parameters[0].description == (
        "The channel to set up (this channel if left empty)"
    )
    assert cog.app_command.guild_only
    allowed = discord.Permissions.none()
    it = SimpleNamespace(permissions=allowed)
    for name in ("manage_guild", "manage_channels"):
        with pytest.raises(discord.app_commands.MissingPermissions):
            command.checks[0](it)
        setattr(allowed, name, True)
    assert command.checks[0](it)

    it = press()
    it.command = None
    with caplog.at_level(logging.ERROR):
        await cog.events_settings_error(it, Exception("secret detail"))
    it.response.send_message.assert_awaited_once_with(
        replies.WENT_WRONG, ephemeral=True
    )
    assert "secret detail" in caplog.text
    missing = discord.app_commands.MissingPermissions(["manage_guild"])
    await cog.events_settings_error(it := press(), missing)
    it.response.send_message.assert_awaited_once_with(
        f"{NO} You need the **Manage Server** permission to use this.", ephemeral=True
    )


# Minigames


async def test_a_new_channel_opens_turned_off_and_nothing_is_saved_by_looking(server):
    panel = await opened(server)
    assert isinstance(panel, eventSystem.MinigamePanel)
    assert look(panel) == games("off") + nav(("chests", "off"), ("sigils", "off"))
    for label in ("Show Chests", f"Show {SIGILS}", "Show Minigames"):
        await push(server, panel, label)
    assert await row(server) is None and await server_row(server) is None
    assert server.cleared == 0


async def test_the_channel_option_picks_the_channel_else_it_is_where_the_command_ran(
    server,
):
    assert (await opened(server)).channel_id == CHANNEL
    panel = await opened(server, OTHER)
    assert panel.channel_id == OTHER and f"<#{OTHER}>" in look(panel)[0]
    await push(server, panel, "Turn On")
    assert await row(server) is None
    assert (await row(server, OTHER))["minigames_enabled"] is True


async def test_turn_on_starts_with_every_game_and_turn_off_asks_and_keeps_them(server):
    panel = await opened(server)
    it = await push(server, panel, "Turn On")
    assert told(it) == []
    assert await row(server) == {
        **CHANNEL_DEFAULTS,
        "minigames_enabled": True,
        "minigames_list": LETTERS,
    }
    assert server.cleared == 1
    assert look(panel) == games("on", picked=(13, 13)) + nav(
        ("chests", "off"), ("sigils", "off")
    )

    await choose(server, panel, 1, "A", "C")
    await choose(server, panel, 2)
    kept = await row(server)
    assert kept["minigames_list"] == ["A", "C"]
    await use(panel, control(panel, "Turn Off"), it := answering(server, False))
    assert (it.question, it.button) == (
        f"⚠️ Turn off minigames in <#{CHANNEL}>? No more games start there. Nothing is "
        "deleted, and the selected games, the spawn rate and the multiplier are kept.",
        "Turn Off",
    )
    assert it.pressed.response.edit_message.await_args.kwargs == {
        "content": replies.CANCELLED,
        "view": None,
    }
    assert await row(server) == kept

    await use(panel, control(panel, "Turn Off"), it := answering(server))
    assert it.pressed.edit_original_response.await_args.kwargs == {
        "content": f"{YES} Minigames turned off.",
        "view": None,
    }
    assert await row(server) == {**kept, "minigames_enabled": False}
    assert look(panel)[1:3] == ["**Status**\nTurned off", "[Turn On]"]
    await push(server, panel, "Turn On")
    assert await row(server) == kept


async def test_games_are_selected_by_name_in_two_menus(server):
    await saved(server, minigames_enabled=True, minigames_list=["Z", "B", "?", "A"])
    panel = await opened(server)
    first, second = selects(panel)[1:3]
    for menu in (first, second):
        assert (menu.min_values, menu.max_values, len(menu.options)) == (0, 13, 13)
    shown = [(one.label, one.value) for one in first.options + second.options]
    assert shown == list(zip(config.MINIGAME_TITLES, LETTERS))
    assert [one.value for one in first.options + second.options if one.default] == [
        "A",
        "B",
        "Z",
    ]
    assert look(panel)[7:11] == game_lines(2, 1)

    await choose(server, panel, 1, "C", "A")
    assert (await row(server))["minigames_list"] == ["A", "C", "Z", "?"]
    await choose(server, panel, 2, "Z", "N", "Y")
    assert (await row(server))["minigames_list"] == ["A", "C", "N", "Y", "Z", "?"]
    await choose(server, panel, 1)
    assert (await row(server))["minigames_list"] == ["N", "Y", "Z", "?"]
    assert look(panel)[7:11] == game_lines(0, 3)
    assert server.cleared == 3
    assert type((await row(server))["minigames_list"]) is list


@pytest.mark.parametrize(
    "every, shown",
    [
        (2, "Constant, about 1 in 2 messages"),
        (30, "Occasional, about 1 in 30 messages"),
        (200, "Very Rare, about 1 in 200 messages"),
    ],
)
async def test_the_spawn_rate_menu_saves_how_many_messages_apart_games_start(
    server, every, shown
):
    panel = await opened(server)
    menu = selects(panel)[0]
    assert [(one.label, one.value, one.default) for one in menu.options] == [
        ("Constant, about 1 in 2 messages", "2", False),
        ("Very Frequent, about 1 in 10 messages", "10", False),
        ("Frequent, about 1 in 20 messages", "20", False),
        ("Occasional, about 1 in 30 messages", "30", False),
        ("Uncommon, about 1 in 50 messages", "50", True),
        ("Rare, about 1 in 100 messages", "100", False),
        ("Very Rare, about 1 in 200 messages", "200", False),
    ]
    await choose(server, panel, 0, f"{every}")
    assert (await row(server))["minigames_frequency"] == every
    assert look(panel)[3].split("\n")[1] == shown
    assert [one.value for one in selects(panel)[0].options if one.default] == [
        f"{every}"
    ]


async def test_a_spawn_rate_the_menu_does_not_have_is_shown_and_not_saved(server):
    await saved(server, minigames_frequency=7, mora_multiplier=2.5)
    panel = await opened(server)
    assert look(panel)[3].split("\n")[1] == "About 1 in 7 messages"
    assert look(panel)[5].split("\n")[1] == "x2.5"
    assert not any(one.default for one in selects(panel)[0].options)
    await choose(server, panel, 0, "7")
    assert (await row(server))["minigames_frequency"] == 7 and server.cleared == 0
    await saved(server, minigames_frequency=0)
    await panel.refresh()
    assert look(panel)[3].split("\n")[1] == "Never"


# Every typed setting

FORMS = [
    # section, button, title, [(label, filled with)], typed, table, saved
    ("minigames", "Change Multiplier", "Mora Multiplier", [("Multiplier from 0.01 to 99.99", "1")], ["2.5"], "channel", {"mora_multiplier": Decimal("2.50")}),
    ("chests", "Change Messages", "Messages for a Chest", [("Lowest", "4"), (HIGHEST, "6")], ["5", ""], "server", {"chests_spawn_req": [5]}),
    ("chests", "Change Messages", "Messages for a Chest", [("Lowest", "4"), (HIGHEST, "6")], [" 2 ", "9"], "server", {"chests_spawn_req": [2, 9]}),
    ("chests", "Change Tries", "Upgrade Tries", [("Upgrade Tries", "4")], ["0"], "server", {"chests_base_upgrade_chances": 0}),
    ("chests", "Change Bonus", "Streak Bonus", [("Bonus per Day", "100"), ("Highest Bonus", "10000")], ["150", "0"], "server", {"chests_streak_bonus": 150, "chests_max_streak_bonus": 0}),
    ("chests", "Change Names", "Tier Names", [("Tier Names, separated by commas", "Common, Exquisite, Precious, Luxurious")], [" A ,B,, "], "server", {"chests_tier_names": ["A", "B"]}),
    ("chests", "Change Rewards", "Tier Rewards", [("Mora per Tier, separated by commas", "2500, 7500, 15000, 30000")], ["1, 2"], "server", {"chests_tier_rewards": [1, 2]}),
    ("chests", "Change Chances", "Tier Upgrade Chances", [("Chances from 0 to 1, separated by commas", "0.30, 0.15, 0.20")], ["0.5,1"], "server", {"chests_upgrade_chances": [Decimal("0.50"), Decimal("1.00")]}),
    ("chests", "Change Emotes", "Tier Emotes", [("Emotes, separated by commas", ", ".join(SERVER_DEFAULTS["chests_emotes"]))], ["x, y"], "server", {"chests_emotes": ["x", "y"]}),
    ("chests", "Change Icons", "Tier Icons", [("Image Links, separated by commas", ", ".join(SERVER_DEFAULTS["chests_icons"]))], ["https://a/1.png, http://b/2.png"], "server", {"chests_icons": ["https://a/1.png", "http://b/2.png"]}),
    ("sigils", f"Change {SIGILS}", f"{SIGILS} per Payout", [("Lowest", "19"), (HIGHEST, "25")], ["3", "9"], "channel", {"chat_range": [3, 9]}),
    ("sigils", f"Change {SIGILS}", f"{SIGILS} per Payout", [("Lowest", "19"), (HIGHEST, "25")], ["4", "4"], "channel", {"chat_range": [4, 4]}),
    ("sigils", "Change Messages", "Messages per Payout", [("Lowest", "15"), (HIGHEST, "20")], ["8", " "], "channel", {"chat_msg_range": [8]}),
    ("sigils", "Change Cap", "Daily Cap", [("Daily Cap", "60")], ["1"], "server", {"chat_max_cap": 1}),
]  # fmt: skip


async def at(server, section):
    """Opens the panel on one of its sections."""
    panel = await opened(server)
    if section != "minigames":
        await push(server, panel, OTHERS[section][1])
    return panel


@pytest.mark.parametrize("section, button, title, boxes, values, table, kept", FORMS)
async def test_each_typed_setting_opens_a_filled_form_and_saves(
    server, section, button, title, boxes, values, table, kept
):
    panel = await at(server, section)
    before = look(panel)
    form, sent = await fill(server, panel, button, *values)
    assert form.title == title
    assert [(box.label, box.default or "") for box in form.children] == boxes
    assert told(sent) == [] and server.cleared == 1
    if table == "channel":
        assert await row(server) == {
            **CHANNEL_DEFAULTS,
            "minigames_enabled": False,
            **kept,
        }
        assert await server_row(server) is None
    else:
        assert await server_row(server) == {**SERVER_DEFAULTS, **kept}
        assert await row(server) is None
    after = look(panel)
    assert after != before and after[0] == before[0]  # the same section, redrawn
    assert button in [line.strip("[]") for line in after]


REFUSALS = [
    ("minigames", "Change Multiplier", ["x"], "The multiplier must be a number such as `1.5`."),
    ("minigames", "Change Multiplier", ["0.001"], "The multiplier must be between 0.01 and 99.99."),
    ("minigames", "Change Multiplier", ["100"], "The multiplier must be between 0.01 and 99.99."),
    ("minigames", "Change Multiplier", ["99.995"], "The multiplier must be between 0.01 and 99.99."),
    ("minigames", "Change Multiplier", ["nan"], "The multiplier must be between 0.01 and 99.99."),
    ("chests", "Change Tries", ["x"], "The number of tries must be a whole number."),
    ("chests", "Change Tries", ["-1"], "The number of tries can't be below 0."),
    ("chests", "Change Tries", ["2147483648"], "The number of tries can't be above 2,147,483,647."),
    ("chests", "Change Bonus", ["-1", "5"], "The bonus per day can't be below 0."),
    ("chests", "Change Bonus", ["1", "1.5"], "The highest bonus must be a whole number."),
    ("chests", "Change Messages", ["a", ""], "The lowest must be a whole number."),
    ("chests", "Change Messages", ["1, 2", ""], "The lowest must be a whole number."),
    ("chests", "Change Messages", ["0", ""], "The lowest can't be below 1."),
    ("chests", "Change Messages", ["6", "4"], "The highest can't be below the lowest."),
    ("chests", "Change Messages", ["6", "x"], "The highest must be a whole number."),
    ("chests", "Change Names", ["One"], "Enter at least 2 tier names, separated by commas."),
    ("chests", "Change Rewards", ["1, x"], "Each reward must be a whole number."),
    ("chests", "Change Rewards", ["1"], "Enter at least 2 rewards, separated by commas."),
    ("chests", "Change Rewards", ["1, -2"], "Each reward can't be below 0."),
    ("chests", "Change Rewards", ["1, 3000000000"], "Each reward can't be above 2,147,483,647."),
    ("chests", "Change Chances", ["x"], "Each chance must be a number from 0 to 1, such as `0.30`."),
    ("chests", "Change Chances", ["0.5, 1.1"], "Each chance must be between 0 and 1."),
    ("chests", "Change Chances", ["0.5, nan"], "Each chance must be between 0 and 1."),
    ("chests", "Change Chances", ["-0.1"], "Each chance must be between 0 and 1."),
    ("chests", "Change Emotes", ["x"], "Enter at least 2 emotes, separated by commas."),
    ("chests", "Change Icons", ["https://a/1.png"], "Enter at least 2 image links, separated by commas."),
    ("chests", "Change Icons", ["https://a/1.png, b"], "Each image link must start with `https://`."),
    ("sigils", f"Change {SIGILS}", ["9", "3"], "The highest can't be below the lowest."),
    ("sigils", "Change Messages", ["", ""], "The lowest must be a whole number."),
    ("sigils", "Change Cap", ["0"], "The daily cap can't be below 1."),
]  # fmt: skip


@pytest.mark.parametrize("section, button, values, problem", REFUSALS)
async def test_a_bad_value_is_refused_and_not_saved(
    server, section, button, values, problem
):
    panel = await at(server, section)
    _, sent = await fill(server, panel, button, *values)
    assert told(sent) == [f"{NO} {problem}"]
    assert await row(server) is None and await server_row(server) is None
    assert server.cleared == 0


# Chests and Sigils


async def test_the_chests_section_shows_the_servers_settings_in_every_channel(server):
    await helperFunctions.upsert_guild_settings(
        server.pool,
        GUILD,
        chests_spawn_req=[5],
        chests_tier_names=["A", "B", "C"],
        chests_upgrade_chances=[0.5],
    )
    panel = await at(server, "chests")
    emotes, icons = SERVER_DEFAULTS["chests_emotes"], SERVER_DEFAULTS["chests_icons"]
    assert look(panel) == [
        f"## Chests\nA member who chats in <#{CHANNEL}> earns a chest of Mora once a day. Everything below Status applies to the whole server.",
        "**Status**\nTurned off",
        "[Turn On]",
        "**Messages for a Chest**\n5 messages\n-# How many effortful messages a member sends before their chest appears.",
        "[Change Messages]",
        "**Upgrade Tries**\n4\n-# How many chances every chest gets to upgrade to the next tier.",
        "[Change Tries]",
        f"**Streak Bonus**\n{MORA} +100 for each day of a streak, up to 10,000\n-# Added to the chest of a member who claims one every day.",
        "[Change Bonus]",
        "**Tier Names**\nA, B, C\n-# The tiers a chest goes through, from the first to the best.",
        "[Change Names]",
        "**Tier Rewards**\n2500, 7500, 15000, 30000\n-# The Mora in a chest of each tier, in the order of the names.",
        "[Change Rewards]",
        "**Tier Upgrade Chances**\n0.50\n-# The chance, from 0 to 1, that a chest of each tier upgrades to the next.",
        "[Change Chances]",
        f"**Tier Emotes**\n{', '.join(emotes)}\n-# The emote shown for each tier.",
        "[Change Emotes]",
        f"**Tier Icons**\n{', '.join(icons)}\n-# The picture shown on a chest of each tier.",
        "[Change Icons]",
        *nav(("minigames", "off"), ("sigils", "off")),
    ]
    other = await opened(server, OTHER)
    await push(server, other, "Show Chests")
    assert look(other)[3:19] == look(panel)[3:19]


@pytest.mark.parametrize(
    "section, column, question, done",
    [
        (
            "chests",
            "chests_enabled",
            f"⚠️ Turn off chests in <#{CHANNEL}>? Messages there no longer count toward a member's daily chest. Nothing is deleted, and the server's chest settings are kept.",
            "Chests turned off.",
        ),
        (
            "sigils",
            "chat_enabled",
            f"⚠️ Turn off {SIGILS} in <#{CHANNEL}>? Members no longer earn {SIGILS} for chatting there. Nothing is deleted, and the amounts and boosted roles are kept.",
            f"{SIGILS} turned off.",
        ),
    ],
)
async def test_chests_and_sigils_turn_on_alone_and_off_after_a_question(
    server, section, column, question, done
):
    panel = await at(server, section)
    await push(server, panel, "Turn On")
    on = {**CHANNEL_DEFAULTS, "minigames_enabled": False, column: True}
    assert await row(server) == on
    assert await server_row(server) is None
    assert look(panel)[1:3] == ["**Status**\nTurned on", "[Turn Off]"]
    assert look(panel)[-4] == "**Minigames**\nTurned off in this channel."

    await use(panel, control(panel, "Turn Off"), it := answering(server))
    assert (it.question, it.button) == (question, "Turn Off")
    assert it.pressed.edit_original_response.await_args.kwargs == {
        "content": f"{YES} {done}",
        "view": None,
    }
    assert await row(server) == {**on, column: False}
    assert server.cleared == 2


async def test_a_channel_set_up_before_keeps_its_row_as_it_is(server):
    await saved(server, chests_enabled=True)
    assert (await row(server))["minigames_enabled"] is True  # the column's default
    panel = await at(server, "sigils")
    await push(server, panel, "Turn On")
    await fill(server, panel, "Change Messages", "3", "")
    assert await row(server) == {
        **CHANNEL_DEFAULTS,
        "chests_enabled": True,
        "chat_enabled": True,
        "chat_msg_range": [3],
    }
    await push(server, panel, "Show Minigames")
    assert look(panel)[1] == "**Status**\nTurned on"
    assert look(panel)[7:11] == game_lines(0, 0)


def sigils(state, *boosts):
    switch = "[Turn Off]" if state == "on" else "[Turn On]"
    return [
        f"## {SIGILS}\nMembers earn {SIGILS} for chatting in <#{CHANNEL}>, up to a daily cap.",
        f"**Status**\nTurned {state}",
        switch,
        f"**{SIGILS} per Payout**\n7 {SIGIL} {SIGILS}\n-# What a member earns each time they have chatted enough in this channel.",
        f"[Change {SIGILS}]",
        "**Messages per Payout**\n15 to 20 messages\n-# How many effortful messages in this channel earn one payout.",
        "[Change Messages]",
        f"**Daily Cap**\n{SIGIL} 60 {SIGILS}\n-# The most a member earns in a day. It applies to the whole server.",
        "[Change Cap]",
        "**Boosted Roles**\n" + "\n".join(boosts or ["None"]),
        "<Select a role to set or remove its boost>",
        *nav(("minigames", "off"), ("chests", "off")),
    ]


async def test_the_sigils_section_shows_amounts_cap_and_boosted_roles(server):
    await saved(
        server,
        minigames_enabled=False,
        chat_enabled=True,
        chat_range=[7],
        chat_boosted_roles=["501:102", "502:+5", "odd", "503:lots"],
    )
    panel = await at(server, "sigils")
    assert look(panel) == sigils(
        "on", "<@&501> raises to 102", "<@&502> adds 5", "<@&503> `lots`"
    )
    select = selects(panel)[0]
    assert isinstance(select, discord.ui.RoleSelect)
    assert (select.min_values, select.max_values) == (0, 1)
    assert select.default_values == []


def boost_page(role, value, remove=True):
    lines = [
        f"## {SIGILS[:-1]} Boost\nMembers with <@&{role}> can earn more {SIGILS} a day in <#{CHANNEL}>.",
        f"**Boost**\n{value}\n-# A boost adds to the server's daily cap, or raises it to a number.",
        "[Change Boost]",
    ]
    if remove:
        lines += [
            "**Remove Boost**\nDeletes this role's boost in this channel.",
            "[Remove Boost]",
        ]
    return lines + [
        f"**All {SIGILS[:-1]} Settings**\nGo back to the {SIGILS[:-1]} settings of this channel.",
        f"[Show {SIGILS}]",
    ]


async def test_a_roles_boost_is_set_changed_and_removed(server):
    await saved(
        server, minigames_enabled=False, chat_range=[7], chat_boosted_roles=["502:+5"]
    )
    panel = await at(server, "sigils")
    it = await pick_role(server, panel, ROLE)
    it.response.send_modal.assert_not_awaited()
    assert look(panel) == boost_page(ROLE, "No boost", remove=False)

    for values, problem in (
        (["", " "], "Fill in one of the two boxes. To delete the boost, press **Remove Boost**."),
        (["5", "80"], "Fill in only one of the two boxes."),
        (["lots", ""], "What is added must be a whole number."),
        (["0", ""], "What is added can't be below 1."),
        (["", "+80"], "The daily cap must be a whole number."),
        (["", "0"], "The daily cap can't be below 1."),
        (["", "2147483648"], "The daily cap can't be above 2,147,483,647."),
    ):  # fmt: skip
        form, sent = await fill(server, panel, "Change Boost", *values)
        assert told(sent) == [f"{NO} {problem}"]
    assert form.title == "Boost"
    assert [(box.label, box.default, box.required) for box in form.children] == [
        ("Add to the Daily Cap", None, False),
        ("Or Raise the Daily Cap To", None, False),
    ]
    assert (await row(server))["chat_boosted_roles"] == ["502:+5"]
    assert server.cleared == 0

    await fill(server, panel, "Change Boost", " +20 ", "")
    assert (await row(server))["chat_boosted_roles"] == ["502:+5", "501:+20"]
    assert look(panel) == boost_page(ROLE, "Adds 20 to the daily cap")

    form, _ = await fill(server, panel, "Change Boost", "", "80")
    assert [box.default for box in form.children] == ["20", None]
    assert (await row(server))["chat_boosted_roles"] == ["502:+5", "501:80"]
    assert look(panel) == boost_page(ROLE, "Raises the daily cap to 80")
    it = await push(server, panel, "Change Boost")
    form = it.response.send_modal.await_args.args[0]
    assert [box.default for box in form.children] == [None, "80"]

    await push(server, panel, f"Show {SIGILS}")
    assert look(panel) == sigils("off", "<@&502> adds 5", "<@&501> raises to 80")
    await pick_role(server, panel, ROLE)
    kept = await row(server)
    await use(panel, control(panel, "Remove Boost"), it := answering(server, False))
    assert (it.question, it.button) == (
        f"⚠️ Remove the boost of <@&{ROLE}> in <#{CHANNEL}>? This deletes the boost. "
        "Members with the role keep what they earned.",
        "Remove Boost",
    )
    assert await row(server) == kept
    assert look(panel) == boost_page(ROLE, "Raises the daily cap to 80")

    await use(panel, control(panel, "Remove Boost"), it := answering(server))
    it.pressed.response.defer.assert_awaited_once()
    assert it.pressed.edit_original_response.await_args.kwargs == {
        "content": f"{YES} The boost of <@&{ROLE}> was removed.",
        "view": None,
    }
    assert await row(server) == {**kept, "chat_boosted_roles": ["502:+5"]}
    assert look(panel) == sigils("off", "<@&502> adds 5")
    await pick_role(server, panel, None)
    assert look(panel) == sigils("off", "<@&502> adds 5")


async def test_what_the_panel_saves_is_what_the_chat_and_the_chests_read(server):
    panel = await at(server, "sigils")
    await fill(server, panel, f"Change {SIGILS}", "7", "")
    await fill(server, panel, "Change Messages", "2", "2")
    for role, values in ((ROLE, ("20", "")), (SECOND, ("", "90"))):
        await pick_role(server, panel, role)
        await fill(server, panel, "Change Boost", *values)
        await push(server, panel, f"Show {SIGILS}")
    read = await helperFunctions.get_channel_settings(server.pool, CHANNEL)
    assert chat.between(read["chat_range"], config.DEFAULT_CHAT_RANGE) == 7
    assert chat.between(read["chat_msg_range"], config.DEFAULT_CHAT_MSG_RANGE) == 2
    payer = chat.DailySigilSystem(server.pool)
    for roles, cap in (([ROLE], 80), ([SECOND], 90), ([ROLE, SECOND], 90), ([], 60)):
        member = SimpleNamespace(roles=[SimpleNamespace(id=role) for role in roles])
        assert await payer.calculate_max_sigils(member, 60, read) == cap

    await push(server, panel, "Show Chests")
    await fill(server, panel, "Change Messages", "3", "")
    chests = await helperFunctions.get_channel_chest_config(server.pool, GUILD, CHANNEL)
    assert chests["chests_spawn_req"] == [3] and chests["chests_enabled"] is False


async def test_the_tables_keep_their_columns_and_types(server):
    panel = await opened(server)
    await push(server, panel, "Turn On")
    await push(server, panel, "Show Chests")
    await fill(server, panel, "Change Tries", "5")
    columns = await server.pool.fetch(
        "SELECT table_name, column_name, udt_name FROM information_schema.columns"
        " WHERE table_name IN ('minigame_settings', 'minigame_guild_settings')"
        " ORDER BY table_name, ordinal_position"
    )
    assert [tuple(one) for one in columns] == [
        ("minigame_guild_settings", "gid", "int8"),
        ("minigame_guild_settings", "chests_base_upgrade_chances", "int4"),
        ("minigame_guild_settings", "chests_tier_names", "_text"),
        ("minigame_guild_settings", "chests_tier_rewards", "_int4"),
        ("minigame_guild_settings", "chests_upgrade_chances", "_numeric"),
        ("minigame_guild_settings", "chests_streak_bonus", "int4"),
        ("minigame_guild_settings", "chests_max_streak_bonus", "int4"),
        ("minigame_guild_settings", "chests_spawn_req", "_int4"),
        ("minigame_guild_settings", "chests_emotes", "_text"),
        ("minigame_guild_settings", "chests_icons", "_text"),
        ("minigame_guild_settings", "chat_max_cap", "int4"),
        ("minigame_settings", "channel_id", "int8"),
        ("minigame_settings", "mora_multiplier", "numeric"),
        ("minigame_settings", "minigames_enabled", "bool"),
        ("minigame_settings", "minigames_list", "_text"),
        ("minigame_settings", "minigames_frequency", "int4"),
        ("minigame_settings", "chests_enabled", "bool"),
        ("minigame_settings", "chat_enabled", "bool"),
        ("minigame_settings", "chat_range", "_int4"),
        ("minigame_settings", "chat_boosted_roles", "_text"),
        ("minigame_settings", "chat_msg_range", "_int4"),
    ]


# Presses


async def test_another_member_cannot_use_the_panel(server):
    panel = await opened(server)
    await use(panel, control(panel, "Turn On"), it := staff(server, member=8))
    it.response.send_message.assert_awaited_once_with(replies.NOT_YOURS, ephemeral=True)
    it.response.defer.assert_not_awaited()
    assert await row(server) is None


async def test_a_second_press_while_the_first_saves_is_dropped(server, monkeypatch):
    panel = await at(server, "sigils")
    await pick_role(server, panel, ROLE)
    gate, waiting = asyncio.Event(), asyncio.Event()
    real, writes = helperFunctions.upsert_channel_settings, []

    async def slow(pool, channel_id, **values):
        writes.append(values)
        waiting.set()
        await gate.wait()
        await real(pool, channel_id, **values)

    monkeypatch.setattr(eventSystem, "upsert_channel_settings", slow)
    it = await push(server, panel, "Change Boost")
    form = typed(it.response.send_modal.await_args.args[0], "20", "")
    first = asyncio.create_task(form.on_submit(staff(server)))
    await waiting.wait()
    await form.on_submit(second := staff(server))
    second.response.send_message.assert_awaited_once_with(
        panels.STILL_WORKING, ephemeral=True
    )
    await use(panel, control(panel, f"Show {SIGILS}"), third := staff(server))
    third.response.send_message.assert_awaited_once_with(
        panels.STILL_WORKING, ephemeral=True
    )
    gate.set()
    await first
    assert writes == [{"chat_boosted_roles": ["501:+20"]}]
    assert (await row(server))["chat_boosted_roles"] == ["501:+20"]
    await fill(server, panel, "Change Boost", "20", "")
    assert (await row(server))["chat_boosted_roles"] == ["501:+20"]


async def test_two_admins_turning_on_at_once_leave_one_row(server):
    first, second = await at(server, "chests"), await at(server, "sigils")
    await asyncio.gather(
        push(server, first, "Turn On"),
        push(server, second, "Turn On"),
        *[push(server, await opened(server), "Turn On") for _ in range(3)],
    )
    assert await server.pool.fetchval("SELECT COUNT(*) FROM minigame_settings") == 1
    assert await row(server) == {
        **CHANNEL_DEFAULTS,
        "minigames_list": LETTERS,
        "chests_enabled": True,
        "chat_enabled": True,
    }


async def test_an_expired_panel_says_so_and_a_late_form_opens_it_where_it_was(
    server, monkeypatch
):
    panel = await at(server, "sigils")
    await pick_role(server, panel, SECOND)
    it = await push(server, panel, "Change Boost")
    form = typed(it.response.send_modal.await_args.args[0], "", "70")
    panel.retire()
    panel.draw()
    assert look(panel)[-1] == replies.EXPIRED
    assert all(
        item.disabled for item in panel.walk_children() if hasattr(item, "disabled")
    )
    await form.on_submit(late := staff(server, channel=OTHER))
    assert (await row(server))["chat_boosted_roles"] == ["502:70"]
    fresh = late.followup.send.await_args.kwargs["view"]
    assert fresh is not panel and not fresh.expired
    assert (fresh.channel_id, fresh.tab, fresh.role) == (CHANNEL, "sigils", SECOND)
    assert look(fresh) == boost_page(SECOND, "Raises the daily cap to 70")


async def test_a_failed_save_is_logged_and_never_shown(server, monkeypatch, caplog):
    panel = await opened(server)
    failing = AsyncMock(side_effect=RuntimeError("secret detail"))
    monkeypatch.setattr(eventSystem, "upsert_channel_settings", failing)
    with caplog.at_level(logging.ERROR):
        it = await push(server, panel, "Turn On")
    assert told(it) == [replies.WENT_WRONG]
    assert "secret detail" in caplog.text


# What Discord takes


def measured(panel):
    """Gives a drawn panel's number of components and characters of text as Discord counts them."""
    count, text = 0, 0
    waiting = list(panel.to_components())
    while waiting:
        part = waiting.pop()
        count += 1
        text += len(part.get("content", ""))
        waiting += part.get("components", [])
        waiting += [part["accessory"]] if "accessory" in part else []
    return count, text


async def sized(panel):
    """Gives a panel's size as it is and as it is once it has expired."""
    await panel.refresh()
    assert panel.pages == 1
    json.dumps(panel.to_components())
    wire.check({"components": panel.to_components(), "flags": wire.V2})
    size = measured(panel)
    panel.expired = True
    panel.draw()
    wire.check({"components": panel.to_components(), "flags": wire.V2})
    expired = measured(panel)
    panel.expired = False
    await panel.refresh()
    return max(size[0], expired[0]), max(size[1], expired[1])


async def test_every_page_fits_one_message_with_the_longest_real_data(server):
    long, most = "W" * 6000, 2_147_483_647
    await saved(
        server,
        minigames_enabled=True,
        minigames_list=LETTERS,
        minigames_frequency=most,
        mora_multiplier=99.99,
        chests_enabled=True,
        chat_enabled=True,
        chat_range=[most - 1, most],
        chat_msg_range=[most - 1, most],
        chat_boosted_roles=[f"{2**64 - 1 - n}:+{most}" for n in range(300)],
    )
    await helperFunctions.upsert_guild_settings(
        server.pool,
        GUILD,
        chests_base_upgrade_chances=most,
        chests_tier_names=[long] * 30,
        chests_tier_rewards=[most] * 30,
        chests_upgrade_chances=[0.99] * 30,
        chests_streak_bonus=most,
        chests_max_streak_bonus=most,
        chests_spawn_req=[most - 1, most],
        chests_emotes=["<a:luxurious:1371641841338023976>"] * 30,
        chests_icons=[f"https://i.imgur.com/{long}.png"] * 30,
        chat_max_cap=most,
    )
    panel = await opened(server, member=2**64 - 1)
    sizes = {"minigames": await sized(panel)}
    for menu in selects(panel):
        assert len(menu.options) <= 25 and menu.max_values <= len(menu.options)
        for option in menu.options:
            assert len(option.label) <= 100 and len(option.value) <= 100
    it = staff(server, member=2**64 - 1)
    await use(panel, control(panel, "Show Chests"), it)
    sizes["chests"] = await sized(panel)
    await use(panel, control(panel, f"Show {SIGILS}"), it)
    sizes["sigils"] = await sized(panel)
    boosted = look(panel)[9].split("\n")
    assert len(boosted) == 7 and boosted[-1] == "And 295 more."
    assert boosted[1] == f"<@&{2**64 - 1}> adds 2,147,483,647"
    select = selects(panel)[-1]
    select._values = [SimpleNamespace(id=2**64 - 1)]
    await use(panel, select, it)
    sizes["boost"] = await sized(panel)

    assert all(count <= 40 and text <= 4000 for count, text in sizes.values())
    assert sizes == {
        "minigames": (26, 594),
        "chests": (38, 2209),
        "sigils": (26, 911),
        "boost": (14, 397),
    }


async def test_every_form_fits_what_discord_takes(server):
    await helperFunctions.upsert_guild_settings(
        server.pool, GUILD, chests_tier_names=["W" * 3000, "W" * 3000]
    )
    await saved(server, chat_boosted_roles=[f"{ROLE}:+{'9' * 5000}"])
    forms, labels = [], []
    panel = await opened(server)
    for section in ("minigames", "chests", "sigils"):
        if section != "minigames":
            await push(server, panel, OTHERS[section][1])
        for item in list(panel.walk_children()):
            if isinstance(item, Button):
                labels.append(item.label)
                it = staff(server)
                if item.label.startswith("Change"):
                    await use(panel, item, it)
                    forms.append(it.response.send_modal.await_args.args[0])
    await pick_role(server, panel, ROLE)
    it = await push(server, panel, "Change Boost")
    forms.append(it.response.send_modal.await_args.args[0])
    assert len(forms) == 13
    for form in forms:
        wire.check_modal(form.to_dict())
        assert len(form.title) <= 45 and 1 <= len(form.children) <= 5
        for box in form.children:
            assert len(box.label) <= 45 and ":" not in box.label
            assert box.placeholder is None and len(box.default or "") <= 4000
    names = next(form for form in forms if form.title == "Tier Names")
    assert names.children[0].default is None  # too long for a box, so it opens empty
    assert [box.default for box in forms[-1].children] == [None, None]
    assert all(len(label) <= 80 for label in labels)
    command = eventSystem.EventSystem.events_settings
    assert len(command.description) <= 100
    assert len(command.parameters[0].description) <= 100


def test_the_games_split_into_menus_of_at_most_25():
    assert [len(part) for part in eventSystem.GAMES] == [13, 13]
    for count in (1, 25, 26, 51, 75, 76):
        split = eventSystem.halves(list(range(count)))
        assert sum(split, []) == list(range(count))
        assert max(map(len, split)) <= 25
        assert len(split) == -(-count // 25)
        assert max(map(len, split)) - min(map(len, split)) <= 1 or count % 25


async def test_the_panel_works_through_discord_py_at_the_wire(server, monkeypatch):
    """Real interactions go in and every request that comes out is one Discord takes."""
    made = wire.Wire(monkeypatch)
    made.client.pool = server.pool
    command = made.command()
    panel = await eventSystem.MinigamePanel.open(command)
    message = made.originals[command.token]
    assert made.messages[message]["flags"] == wire.V2 | wire.EPHEMERAL

    async def answered(mark, requests):
        """Waits for the requests a press leads to, which follow the database."""
        for _ in range(500):
            if len(made.requests) >= mark + requests:
                break
            await asyncio.sleep(0.01)
        await made.settle()
        return made.sent(mark)

    async def step(label, values=None, requests=2, **more):
        mark = len(made.requests)
        await made.press(message, label, values, **more)
        return await answered(mark, requests)

    async def choose(label, *values):
        """Picks in a menu of texts, for which Discord sends no resolved part."""
        mark, one = len(made.requests), made.find(message, label)
        data = {"custom_id": one["custom_id"], "component_type": 3, "values": values}
        made.interaction(3, data, wire.AMY, message)
        return await answered(mark, 2)

    try:
        redrawn = [("POST", "callback", 6), ("PATCH", "@original", None)]
        assert await step("Turn On") == redrawn
        assert await choose("Select games", "A", "C") == redrawn
        assert (await row(server))["minigames_list"] == ["A", "C", *LETTERS[13:]]
        picked = [o["value"] for o in made.find(message, "Select games")["options"] if o.get("default")]  # fmt: skip
        assert picked == ["A", "C"]
        assert await choose("Select a spawn rate", "10") == redrawn
        assert (await row(server))["minigames_frequency"] == 10
        assert await step(f"Show {SIGILS}") == redrawn

        low = {"roles": {f"{wire.LOW_ROLE}": wire.role(wire.LOW_ROLE, 1)}}
        select = "Select a role to set or remove its boost"
        assert await step(select, [wire.LOW_ROLE], resolved=low) == redrawn
        assert await step("Change Boost", requests=1) == [("POST", "callback", 9)]
        assert [
            box["components"][0]["label"] for box in made.modal()["components"]
        ] == [  # fmt: skip
            "Add to the Daily Cap",
            "Or Raise the Daily Cap To",
        ]
        mark = len(made.requests)
        await made.submit(message, "", "80")
        assert await answered(mark, 2) == redrawn
        assert (await row(server))["chat_boosted_roles"] == [f"{wire.LOW_ROLE}:80"]

        asked = await step("Remove Boost")
        assert asked == [("POST", "callback", 6), ("POST", "{webhook_token}", None)]
        question = max(made.messages)
        assert made.messages[question]["content"].startswith("⚠️ Remove the boost of")
        mark = len(made.requests)
        await made.press(question, "Remove Boost")
        await answered(mark, 3)
        assert (await row(server))["chat_boosted_roles"] == []
        assert made.messages[question]["content"] == (
            f"{YES} The boost of <@&{wire.LOW_ROLE}> was removed."
        )
        assert made.messages[question]["components"] == []
        made.find(message, select)
    finally:
        panel.retire()
