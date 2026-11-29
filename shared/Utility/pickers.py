"""Pickers for settings: role and channel selects that say when the bot cannot use the choice, and colors by name or hex."""

import re

import discord
from discord.ui import ChannelSelect, RoleSelect

from .replies import NO, permissions
from .times import Unreadable, quoted

# What the bot needs in a channel to post there.
SEND = ("view_channel", "send_messages")
TEXT = (discord.ChannelType.text,)
POSTABLE = (discord.ChannelType.text, discord.ChannelType.news)
# The colors offered by name, in the order a menu shows them.
COLORS = {
    "red": 0xED4245,
    "dark red": 0x992D22,
    "orange": 0xE67E22,
    "gold": 0xF1C40F,
    "yellow": 0xFEE75C,
    "green": 0x57F287,
    "dark green": 0x1F8B4C,
    "teal": 0x1ABC9C,
    "blue": 0x3498DB,
    "dark blue": 0x206694,
    "blurple": 0x5865F2,
    "purple": 0x9B59B6,
    "fuchsia": 0xEB459F,
    "pink": 0xFF73FA,
    "white": 0xFFFFFF,
    "gray": 0x95A5A6,
    "dark gray": 0x607D8B,
    "black": 0x23272A,
}
OTHER_NAMES = {"grey": "gray", "dark grey": "dark gray", "magenta": "fuchsia"}
HEX = re.compile(r"(?:#|0x)?([0-9a-f]{6}|[0-9a-f]{3})")
# The permission a thread asks for where a channel asks for another.
IN_THREADS = {"send_messages": "send_messages_in_threads"}
BAD_COLOR = (
    f"{NO} I can't read {{}} as a color. Use a name like `red` or `teal`, or a hex"
    " code like `#5865F2`."
)
ROLE_GONE = f"{NO} I couldn't find that role. Pick another one."
ROLE_EVERYONE = f"{NO} @everyone can't be given as a role. Pick another role."
ROLE_MANAGED = (
    f"{NO} {{}} is managed by Discord or by another app, so I can't give it to"
    " members. Pick another role."
)
ROLE_NO_PERMISSION = f"{NO} I need the **Manage Roles** permission to give {{}}."
ROLE_TOO_HIGH = (
    f"{NO} I can't give or remove {{}} because it is not below my highest role. Move"
    " my role above it in the server's role list."
)
CHANNEL_GONE = f"{NO} I couldn't find that channel. Pick another one."
CHANNEL_CLOSED = f"{NO} I can't use {{}}. I need the **{{}}** permission there."


def read_color(text: str) -> int:
    """Reads a color name like "teal" or a hex code like "#5865F2" or "#f0a" into its number; raises Unreadable."""
    name = " ".join(re.split(r"[\s_-]+", f"{text}".strip().lower()))
    name = OTHER_NAMES.get(name, name)
    if name in COLORS:
        return COLORS[name]
    code = HEX.fullmatch(name)
    if not code:
        raise Unreadable(BAD_COLOR.format(quoted(text)))
    digits = code[1] if len(code[1]) == 6 else "".join(d * 2 for d in code[1])
    return int(digits, 16)


def color_name(value: int) -> str:
    """Gives a color as words when it has a name here, else as its hex code; "No color" for what is no color number."""
    for name, number in COLORS.items():
        if number == value:
            return name.title()
    if isinstance(value, bool) or not isinstance(value, int):
        return "No color"
    return f"#{value:06x}" if 0 <= value <= 0xFFFFFF else "No color"


def chosen_now(current, kind, most: int = 1) -> list:
    """Gives the defaults of a select for what is set now: an ID, a role or channel, or a list of them, cut to the `most` the select takes."""
    several = isinstance(current, (list, tuple, set, frozenset))
    made = [
        discord.SelectDefaultValue(id=getattr(one, "id", one), type=kind)
        for one in (current if several else [current])
        if one
    ]
    return made[:most]


def role_select(
    current=None, placeholder: str = "Select a role", clearable: bool = True, **options
) -> RoleSelect:
    """Gives a role select showing what is set now; clearing it picks none, and `max_values` above 1 picks a list."""
    return RoleSelect(
        placeholder=placeholder,
        min_values=0 if clearable else 1,
        default_values=chosen_now(
            current, discord.SelectDefaultValueType.role, options.get("max_values", 1)
        ),
        **options,
    )


def channel_select(
    current=None,
    types=TEXT,
    placeholder: str = "Select a channel",
    clearable: bool = True,
    **options,
) -> ChannelSelect:
    """Gives a select of the channels of these types showing what is set now; clearing it picks none, and `max_values` above 1 picks a list."""
    return ChannelSelect(
        placeholder=placeholder,
        channel_types=list(types),
        min_values=0 if clearable else 1,
        default_values=chosen_now(
            current,
            discord.SelectDefaultValueType.channel,
            options.get("max_values", 1),
        ),
        **options,
    )


def known(guild, select, chosen):
    """Gives a picked role or channel as the server knows it, or as Discord sent it when the server has not loaded it."""
    chosen_id = int(getattr(chosen, "id", chosen))
    if isinstance(select, RoleSelect):
        return guild.get_role(chosen_id) or chosen
    return guild.get_channel_or_thread(chosen_id) or chosen


def picked(interaction: discord.Interaction, select):
    """Gives what a member picked: one role or channel, or None when they cleared the select; a list for a select that takes several."""
    found = [known(interaction.guild, select, one) for one in select.values]
    if select.max_values > 1:
        return found
    return found[0] if found else None


def role_problem(role: discord.Role, me: discord.Member):
    """Gives the sentence for a role the bot cannot give to members, or None when it can."""
    if me is None or getattr(role, "guild", None) != me.guild:
        return ROLE_GONE
    if role.is_default():
        return ROLE_EVERYONE
    if role.managed:
        return ROLE_MANAGED.format(role.mention)
    if not me.guild_permissions.manage_roles:
        return ROLE_NO_PERMISSION.format(role.mention)
    if role >= me.top_role:
        return ROLE_TOO_HIGH.format(role.mention)
    return None


def channel_problem(channel, me: discord.Member, needs=SEND):
    """Gives the sentence for a channel the bot lacks these permissions in, or None when it has them; a thread is judged by its parent channel."""
    threaded = not isinstance(channel, discord.abc.GuildChannel)
    place = getattr(channel, "parent", None) if threaded else channel
    if place is None or me is None:
        return CHANNEL_GONE
    if threaded:
        needs = [IN_THREADS.get(name, name) for name in needs]
    allowed = place.permissions_for(me)
    missing = [name for name in needs if not getattr(allowed, name)]
    if missing:
        return CHANNEL_CLOSED.format(channel.mention, permissions(missing))
    return None


async def setup(bot) -> None:
    """Nothing to load; every file under `shared/` is loaded as an extension."""
