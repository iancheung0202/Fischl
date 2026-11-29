"""Role, channel and color pickers under shared/Utility/pickers.py."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import discord
import pytest

from shared.Utility import pickers
from shared.Utility.replies import NO

SERVER = SimpleNamespace(id=5)


def role(position, managed=False, role_id=None, guild=SERVER):
    """A role of server 5 at a place in the role list; position 0 is @everyone."""
    data = {"id": role_id or 100 + position, "name": "r", "position": position}
    made = discord.Role(guild=guild, state=None, data={**data, "managed": managed})
    if position == 0:
        made.id = guild.id
    return made


def me(top=5, manage_roles=True):
    """The bot's member, with its highest role at `top`."""
    allowed = discord.Permissions(manage_roles=manage_roles)
    return SimpleNamespace(top_role=role(top), guild_permissions=allowed, guild=SERVER)


def channel(**allowed):
    """A text channel in which the bot has these permissions."""
    made = MagicMock(spec=discord.TextChannel, mention="<#30>")
    made.permissions_for.return_value = discord.Permissions(**allowed)
    return made


def thread(kind=discord.Thread, **allowed):
    """A thread, as the server knows it or as Discord sends one it has not loaded, under a channel with these permissions."""
    made = MagicMock(spec=kind, mention="<#40>")
    made.parent = channel(**allowed)
    return made


@pytest.mark.parametrize(
    "text, number",
    [
        ("red", 0xED4245),
        ("  Teal ", 0x1ABC9C),
        ("DARK_BLUE", 0x206694),
        ("dark-green", 0x1F8B4C),
        ("gray", 0x95A5A6),
        ("Dark  Gray", 0x607D8B),
        ("magenta", 0xEB459F),
        ("#5865F2", 0x5865F2),
        ("5865f2", 0x5865F2),
        ("0xFF0000", 0xFF0000),
        ("#f0a", 0xFF00AA),
        ("abc", 0xAABBCC),
        ("#000000", 0),
    ],
)
def test_colors_are_read_from_names_and_hex_codes(text, number):
    assert pickers.read_color(text) == number


@pytest.mark.parametrize(
    "text", ["", "reddish", "#12", "#12345", "#1234567", "16711680", "#ggg", "red blue"]
)
def test_an_unknown_color_says_what_to_type(text):
    with pytest.raises(pickers.Unreadable) as raised:
        pickers.read_color(text)
    shown = f"`{text}`" if text else "that"
    assert str(raised.value) == (
        f"{NO} I can't read {shown} as a color. Use a name like `red` or `teal`, or"
        " a hex code like `#5865F2`."
    )


def test_colors_are_named_when_they_have_a_name():
    assert pickers.color_name(0x1ABC9C) == "Teal"
    assert pickers.color_name(0x206694) == "Dark Blue"
    assert pickers.color_name(0x00A1B2) == "#00a1b2"
    for name, number in pickers.COLORS.items():
        assert pickers.read_color(pickers.color_name(number)) == number
    assert len(set(pickers.COLORS.values())) == len(pickers.COLORS) <= 22


@pytest.mark.parametrize("value", [-1, 0x1000000, None, "red", 1.5, True])
def test_what_is_no_color_number_is_named_no_color(value):
    assert pickers.color_name(value) == "No color"


def test_a_role_select_shows_the_role_set_now_and_can_be_cleared():
    select = pickers.role_select(current=70)
    sent = select.to_component_dict()
    assert sent["default_values"] == [{"id": 70, "type": "role"}]
    assert (sent["min_values"], sent["max_values"]) == (0, 1)
    assert sent["placeholder"] == "Select a role"
    by_object = pickers.role_select(SimpleNamespace(id=71), "Pick", clearable=False)
    sent = by_object.to_component_dict()
    assert sent["default_values"] == [{"id": 71, "type": "role"}]
    assert (sent["min_values"], sent["placeholder"]) == (1, "Pick")
    assert "default_values" not in pickers.role_select().to_component_dict()


def test_a_select_that_takes_several_shows_all_that_are_set_and_gives_a_list():
    select = pickers.role_select(current=[70, SimpleNamespace(id=71)], max_values=5)
    sent = select.to_component_dict()
    assert sent["default_values"] == [
        {"id": 70, "type": "role"},
        {"id": 71, "type": "role"},
    ]
    assert (sent["min_values"], sent["max_values"]) == (0, 5)
    it = MagicMock()
    it.guild.get_role.side_effect = lambda role_id: f"role {role_id}"
    select._values = [SimpleNamespace(id=70), SimpleNamespace(id=72)]
    assert pickers.picked(it, select) == ["role 70", "role 72"]
    select._values = []
    assert pickers.picked(it, select) == []
    several = pickers.channel_select(current=(30, 31), max_values=3)
    assert [one.id for one in several.default_values] == [30, 31]
    it.guild.get_channel_or_thread.side_effect = lambda channel_id: None
    several._values = [SimpleNamespace(id=30)]
    assert pickers.picked(it, several) == several.values


def test_a_channel_select_filters_by_type_and_shows_the_channel_set_now():
    sent = pickers.channel_select(current=30).to_component_dict()
    assert sent["default_values"] == [{"id": 30, "type": "channel"}]
    assert sent["channel_types"] == [discord.ChannelType.text.value]
    assert (sent["min_values"], sent["placeholder"]) == (0, "Select a channel")
    kinds = (discord.ChannelType.category, discord.ChannelType.news)
    sent = pickers.channel_select(types=kinds, clearable=False).to_component_dict()
    assert sent["channel_types"] == [4, 5] and sent["min_values"] == 1
    assert "default_values" not in sent


def test_no_more_are_shown_as_picked_than_the_select_takes():
    """Review B round 2, item 3: Discord refuses more defaults than `max_values`."""
    stored = [70, 71, 72, 73]
    assert [one.id for one in pickers.role_select(stored).default_values] == [70]
    three = pickers.role_select(stored, max_values=3)
    assert [one.id for one in three.default_values] == [70, 71, 72]
    assert [one.id for one in pickers.channel_select(stored).default_values] == [70]
    wide = pickers.channel_select(stored, max_values=25)
    assert [one.id for one in wide.default_values] == stored


def test_the_pick_is_the_servers_own_role_or_channel_or_none():
    it = MagicMock()
    known = it.guild.get_role.return_value
    select = pickers.role_select()
    select._values = [SimpleNamespace(id=70)]
    assert pickers.picked(it, select) is known
    it.guild.get_role.assert_called_once_with(70)
    it.guild.get_role.return_value = None
    assert pickers.picked(it, select) is select.values[0]
    select._values = ["70"]
    it.guild.get_role.return_value = known
    assert pickers.picked(it, select) is known
    it.guild.get_role.assert_called_with(70)
    select._values = []
    assert pickers.picked(it, select) is None
    select = pickers.channel_select()
    select._values = [SimpleNamespace(id=30)]
    assert pickers.picked(it, select) is it.guild.get_channel_or_thread.return_value
    it.guild.get_channel_or_thread.assert_called_once_with(30)
    it.guild.get_channel_or_thread.return_value = None
    assert pickers.picked(it, select) is select.values[0]


def test_a_role_the_bot_can_give_has_no_problem():
    assert pickers.role_problem(role(4), me(top=5)) is None


def test_roles_the_bot_cannot_give_are_refused_in_plain_words():
    assert pickers.role_problem(role(0), me()) == (
        f"{NO} @everyone can't be given as a role. Pick another role."
    )
    assert pickers.role_problem(role(2, managed=True), me()) == (
        f"{NO} <@&102> is managed by Discord or by another app, so I can't give it"
        " to members. Pick another role."
    )
    assert pickers.role_problem(role(2), me(manage_roles=False)) == (
        f"{NO} I need the **Manage Roles** permission to give <@&102>."
    )
    assert pickers.role_problem(role(2), None) == (
        f"{NO} I couldn't find that role. Pick another one."
    )
    elsewhere = role(2, guild=SimpleNamespace(id=6))
    assert pickers.role_problem(elsewhere, me()) == pickers.ROLE_GONE
    assert pickers.role_problem(SimpleNamespace(id=70), me()) == pickers.ROLE_GONE
    bot = me(top=5)
    for too_high in (bot.top_role, role(6)):
        assert pickers.role_problem(too_high, bot) == (
            f"{NO} I can't give or remove {too_high.mention} because it is not below"
            " my highest role. Move my role above it in the server's role list."
        )


def test_a_channel_the_bot_can_post_in_has_no_problem():
    bot = me()
    open_channel = channel(view_channel=True, send_messages=True)
    assert pickers.channel_problem(open_channel, bot) is None
    open_channel.permissions_for.assert_called_once_with(bot)


def test_channels_the_bot_cannot_use_are_refused_with_what_is_missing():
    assert pickers.channel_problem(channel(view_channel=True), me()) == (
        f"{NO} I can't use <#30>. I need the **Send Messages** permission there."
    )
    assert pickers.channel_problem(channel(), me()) == (
        f"{NO} I can't use <#30>. I need the **View Channel, Send Messages**"
        " permission there."
    )
    needs = ("view_channel", "manage_channels")
    assert pickers.channel_problem(channel(view_channel=True), me(), needs) == (
        f"{NO} I can't use <#30>. I need the **Manage Channels** permission there."
    )
    assert pickers.channel_problem(SimpleNamespace(id=30), me()) == (
        f"{NO} I couldn't find that channel. Pick another one."
    )
    open_channel = channel(view_channel=True, send_messages=True)
    assert pickers.channel_problem(open_channel, None) == pickers.CHANNEL_GONE


@pytest.mark.parametrize(
    "kind", [discord.Thread, discord.app_commands.AppCommandThread]
)
def test_a_thread_is_judged_by_its_parent_and_needs_to_send_in_threads(kind):
    bot = me()
    posts = thread(kind, view_channel=True, send_messages_in_threads=True)
    assert pickers.channel_problem(posts, bot) is None
    posts.parent.permissions_for.assert_called_once_with(bot)
    only_channels = thread(kind, view_channel=True, send_messages=True)
    assert pickers.channel_problem(only_channels, bot) == (
        f"{NO} I can't use <#40>. I need the **Send Messages In Threads** permission"
        " there."
    )
    orphan = MagicMock(spec=kind, mention="<#40>")
    orphan.parent = None
    assert pickers.channel_problem(orphan, bot) == pickers.CHANNEL_GONE


async def test_the_file_loads_as_an_extension():
    assert await pickers.setup(None) is None
