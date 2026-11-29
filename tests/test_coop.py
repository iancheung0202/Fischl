import asyncio
import datetime
import inspect
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord.ext import commands
from discord.ui import Button, TextDisplay

from commands.CoOp import coOpSettings
from commands.CoOp import coOpStore as store
from commands.CoOp import coOpSystem, coOpTexts, reputationStore
from commands.Help import help as help_page
from shared.Utility import designer, panels
from tests import wire as wires
from tests.pressing import AMY, BEN, control
from tests.pressing import press as pressing
from tests.pressing import typed, use
from utils import replies
from utils.replies import CANCELLED, NO, NOT_YOURS, YES

GUILD, CHANNEL, OTHER_CHANNEL, MEMBER, REQUESTER = 10, 20, 21, 50, 99
CLAIM_CLOSE, CLOSE_COPY = ("accepthelp", "closehelp"), ("closehelp", "copyrawuid")
NA, EU, ASIA, SAR = 1, 2, 3, 4
LIYUE, CARRY = 1073116154798809098, 1145946099270549535


@pytest.fixture
async def cog(pool):
    bot = MagicMock()
    bot.pool = pool
    found = coOpSystem.CoOp(bot)
    await found.cog_load()
    return found


def role(role_id):
    found = MagicMock()
    found.id = role_id
    found.mention = f"<@&{role_id}>"
    return found


def interaction(pool, guild=GUILD, roles=(), user=MEMBER, client=None):
    """A press or a sent form by a member; `response.is_done()` turns true once it is answered."""
    found = MagicMock()
    if client is not None:
        found.client = client
    found.client.pool = pool
    found.user.id = user
    found.user.name = "fischl"
    found.user.mention = f"<@{user}>"
    found.user.roles = [role(role_id) for role_id in roles]
    found.guild.id = guild
    found.guild.name = "Teyvat"
    found.guild.get_role = role
    found.guild.fetch_channel = AsyncMock()
    found.channel.id = CHANNEL
    found.channel.send = AsyncMock()
    found.channel.fetch_message = AsyncMock()
    answered = []
    found.response.is_done = MagicMock(side_effect=lambda: bool(answered))
    for name in ("defer", "send_message", "send_modal", "edit_message"):
        done = AsyncMock(side_effect=lambda *_, **__: answered.append(True))
        setattr(found.response, name, done)
    found.followup.send = AsyncMock()
    found.edit_original_response = AsyncMock()
    found.original_response = AsyncMock()
    found.message.edit = AsyncMock()
    found.message.edit.return_value.edited_at = None
    found.message.edited_at = None
    return found


def answer(found):
    """Gives the last thing a member was told and whether only they see it."""
    call = found.followup.send.await_args or found.response.send_message.await_args
    said = call.kwargs.get("embed") or call.kwargs.get("content") or call.args[0]
    return said, call.kwargs.get("ephemeral", False)


async def enable(pool, guild=GUILD):
    return await store.enable(pool, guild, CHANNEL, NA, EU, ASIA, SAR)


def server(channels=(CHANNEL, OTHER_CHANNEL), roles=(NA, EU, ASIA, SAR, 70, 71)):
    """A server called Teyvat with these channels and roles, in which the bot may do anything."""
    guild = MagicMock(id=GUILD, threads=[])
    guild.name = "Teyvat"
    guild.icon.url = "https://cdn/icon.png"
    guild.me.guild = guild
    guild.me.guild_permissions = discord.Permissions.all()
    places, known = {}, {}
    for channel_id in channels:
        place = MagicMock(spec=discord.TextChannel, id=channel_id)
        place.mention = f"<#{channel_id}>"
        place.permissions_for.return_value = discord.Permissions.all()
        places[channel_id] = place
    for role_id in roles:
        found = MagicMock(id=role_id, managed=False, guild=guild)
        found.mention = f"<@&{role_id}>"
        found.is_default.return_value = False
        found.__ge__ = lambda self, other: False
        known[role_id] = found
    guild.channels = list(places.values())
    guild.get_channel = guild.get_channel_or_thread = places.get
    guild.get_role = known.get
    return guild


def admin(pool, guild=None, user=AMY):
    """A press by a member of the server, on the bot whose database is `pool`."""
    it = pressing(user, guild=guild or server())
    it.client.pool = pool
    it.channel.id = CHANNEL
    it.channel.send = AsyncMock()
    it.channel.fetch_message = AsyncMock()
    return it


def answering(it, yes=True):
    """Makes the member press Turn Off, Remove or Cancel as soon as they are asked."""
    it.pressed = pressing()

    async def asked(text=None, **more):
        if isinstance(more.get("view"), replies.Confirm):
            it.question, it.button = text, more["view"].yes.label
            await more["view"].settle(it.pressed, yes)
        return MagicMock(edit=AsyncMock())

    it.followup.send = AsyncMock(side_effect=asked)
    return it


def told(it):
    """Gives what a press was told privately after it was acknowledged."""
    return [call.args[0] for call in it.followup.send.await_args_list if call.args]


def look(panel) -> list:
    """Gives a panel as it reads from top to bottom: its title with On or Off, then its lines without the headings, [buttons] and <selects>."""
    lines = []
    for item in panel.walk_children():
        if isinstance(item, TextDisplay) and not lines:
            lines.append(item.content)
        elif isinstance(item, TextDisplay):
            lines += [
                one for one in item.content.split("\n") if not one.startswith("### ")
            ]
        elif isinstance(item, Button):
            lines.append(f"[{item.label}]")
        elif hasattr(item, "placeholder"):
            lines.append(f"<{item.placeholder}>")
    return lines


def selects(panel) -> list:
    """Gives a panel's selects from top to bottom."""
    return [item for item in panel.walk_children() if hasattr(item, "placeholder")]


async def pick(panel, number, chosen, it):
    """Picks a role or channel by its ID in the panel's select with this number; None clears it."""
    select = selects(panel)[number]
    select._values = [] if chosen is None else [SimpleNamespace(id=chosen)]
    await use(panel, select, it)
    return it


async def send_form(panel, label, it, *values):
    """Presses a button that opens a form, types the values and sends it."""
    await use(panel, control(panel, label), it)
    modal = typed(it.response.send_modal.await_args.args[0], *values)
    sent = admin(it.client.pool, it.guild)
    await modal.on_submit(sent)
    return sent


@pytest.fixture(autouse=True)
async def no_timers_left(monkeypatch):
    """Ends the panels and the designers a test opened, so no expiry timer outlives it."""
    opened, drafts = [], []
    panel_init, draft_init = panels.Panel.__init__, designer.Draft.__init__

    def remember_panel(self, interaction):
        panel_init(self, interaction)
        opened.append(self)

    def remember_draft(self, *args):
        draft_init(self, *args)
        drafts.append(self)

    monkeypatch.setattr(panels.Panel, "__init__", remember_panel)
    monkeypatch.setattr(designer.Draft, "__init__", remember_draft)
    yield
    for panel in opened:
        panel.retire()
    for draft in drafts:
        draft.rest()


async def row(pool, guild=GUILD):
    """Gives a server's stored co-op row without its serial number."""
    found = await store.server(pool, guild)
    return found and tuple(found)[1:]


async def legacy_panel(guild, **options):
    """Gives the content and embed `/co-op panel` posted while it took the design as arguments."""
    try:
        color = await commands.ColorConverter().convert(None, options["color"])
    except (KeyError, commands.BadArgument):
        color = discord.Color.default()
    embed = None
    if "title" in options or "description" in options:
        embed = discord.Embed(
            title=options.get("title"),
            description=options.get("description"),
            color=color,
        )
        if "thumbnail" in options:
            embed.set_thumbnail(url=options["thumbnail"])
        if "image" in options:
            embed.set_image(url=options["image"])
        if "footer" in options:
            icon = guild.icon.url if "footer_icon" in options else None
            embed.set_footer(text=options["footer"], icon_url=icon)
        if options.get("footer_time"):
            embed.timestamp = datetime.datetime.now(datetime.timezone.utc)
    return {"content": options.get("message", ""), "embed": embed}


def test_commands():
    assert coOpSystem.CoOp.__cog_group_name__ == "co-op"
    found = {
        command.name: (
            command.description,
            [(option.name, option.description) for option in command.parameters],
        )
        for command in coOpSystem.CoOp.__cog_app_commands__
    }
    assert found == {
        "settings": (
            "Set up and manage co-op requests and reputation in this server",
            [],
        ),
        "panel": (
            "Design a co-op request panel and send it to this channel",
            [("is_sticky_panel", "Keep the panel as the last message in this channel")],
        ),
    }


# The custom IDs the Celestial and Wuwa variants posted before they were removed.
RETIRED = (
    [f"{region}coopcelestial" for region in ("na", "eu", "asia", "sar")]
    + [f"{region}coopwuwa" for region in ("na", "eu", "asia", "sea", "hmt")]
    + ["repsystemcoopcelestial", "repsystemcoopwuwa"]
    + [
        f"{action}{name}"
        for name in ("celestial", "wuwa")
        for action in ("accepthelp", "closehelp", "copyrawuid", "unclaim")
    ]
)
OPEN = f"**<:yae_hi:1> <@{REQUESTER}> is requesting co-op help** - <@&2>"
REPLY = "<:reply:1036792837821435976>"
STEPS = (
    f"{REPLY} *Talk in the **thread** below.*\n"
    f"{REPLY} *Press **Claim** if you are going to help.*\n"
    f"{REPLY} *Made this request and don't need help now? Press **Close Request**.*"
)


def find(view, custom_id):
    """Gives the button with this custom ID."""
    return next(item for item in view.children if item.custom_id == custom_id)


def level_shown(modal) -> str:
    """Gives the World Level a request form shows as picked, or nothing."""
    options = modal.level.component.options
    return "".join(one.value for one in options if one.default)


def form(region, uid="", level="", runs="", request=""):
    """Gives the request form as a member filled it in."""
    modal = coOpSystem.RequestForm(region)
    modal.uid._value, modal.level.component._values = uid, [level] if level else []
    modal.runs._value, modal.request._value = runs, request
    return modal


def posting(pool, **more):
    """Gives a form submit whose request channel takes the request."""
    found = interaction(pool, **more)
    channel = MagicMock()
    channel.send = AsyncMock()
    channel.send.return_value.jump_url = "https://jump"
    channel.send.return_value.create_thread = AsyncMock()
    found.client.get_channel.return_value = channel
    return found, channel


def request(pool, guild, roles, region="EU", **more):
    """Gives a press on an open request for a region, by a member with these roles."""
    found = interaction(pool, guild, roles, **more)
    found.message.id = 300
    found.message.content = f"**hi <@{REQUESTER}> is requesting for co-op** - <@&2>"
    found.message.embeds = [
        discord.Embed(description=f"### {region} Region Co-op Request\n-# - x")
    ]
    found.guild.fetch_channel.return_value.send = AsyncMock()
    return found


class Posted:
    """A posted request that behaves like Discord: a press sees it as it was then, an edit takes a moment."""

    def __init__(self, description="### EU Region Co-op Request\n-# - x"):
        self.id, self.content, self.description = 300, OPEN, description
        self.view, self.edits, self.thread = "open", 0, AsyncMock()

    def seen(self):
        """Gives the request as it reads now, as a press or a fetch sees it."""
        return SimpleNamespace(
            id=self.id,
            content=self.content,
            embeds=[discord.Embed(description=self.description)],
            edited_at=self.edits or None,
            edit=self.edit,
        )

    async def edit(self, **changes):
        await asyncio.sleep(0)
        self.edits += 1
        self.content = changes.get("content", self.content)
        if "embed" in changes:
            self.description = changes["embed"].description
        if "view" in changes:
            self.view = changes["view"].children[0].label
        return self.seen()

    def press(self, pool, client, user, roles=(EU,), admin=False):
        """Gives a press on this request by a member, holding the request as it is now."""
        found = interaction(pool, GUILD, roles, user=user, client=client)
        found.message = self.seen()
        self.fetches = getattr(self, "fetches", 0)

        async def fetch_message(message_id):
            self.fetches += 1
            await asyncio.sleep(0)
            return self.seen()

        found.channel.fetch_message = fetch_message
        found.guild.fetch_channel.return_value = self.thread
        found.user.guild_permissions.administrator = admin
        return found


async def test_buttons_keep_their_ids():
    ids = lambda view: [
        (item.custom_id, item.label, item.style, item.disabled)
        for item in view.children
    ]
    style = discord.ButtonStyle
    assert ids(coOpSystem.panel_view()) == [
        ("nasystem", "NA", style.blurple, False),
        ("eusystem", "EU", style.blurple, False),
        ("asiasystem", "Asia", style.blurple, False),
        ("sarsystem", "SAR", style.blurple, False),
    ]
    assert ids(coOpSystem.request_view()) == [
        ("accepthelpsystem", "Claim", style.green, False),
        ("closehelpsystem", "Close Request", style.red, False),
        ("copyrawuidsystem", "Copy UID", style.grey, False),
    ]
    assert ids(coOpSystem.unclaim_view()) == [
        ("unclaimsystem", "Unclaim", style.red, False)
    ]
    assert ids(coOpSystem.closed_view()) == [
        ("closehelpsystem", "Request Closed", style.grey, True)
    ]


async def test_every_button_already_posted_is_registered_at_startup():
    from utils import persistent

    registered = set()
    for make in persistent.views:
        view = make()
        assert view.is_persistent()
        registered |= {item.custom_id for item in view.children}
    wanted = {f"{region}system" for region in ("na", "eu", "asia", "sar")}
    wanted |= {"accepthelpsystem", "closehelpsystem", "copyrawuidsystem"}
    assert wanted | {"unclaimsystem"} <= registered
    assert not registered & set(RETIRED)


async def test_request_form_reads_as_before():
    modal = coOpSystem.RequestForm("SAR")
    assert modal.title == "Request Co-op Help - SAR"
    assert [
        (item.text, box.placeholder, getattr(box, "max_length", None), box.required)
        for item in modal.children
        for box in [item.component]
    ] == [
        ("Your UID", "Your in-game UID", 10, True),
        ("Your World Level", None, None, True),
        ("Number of Runs", "How many runs you need, 1 to 99", 2, True),
        ("Your Help Request", "What do you need help with?", 1000, True),
    ]
    assert [(one.value, one.label) for one in modal.level.component.options] == [
        (f"{level}", f"World Level {level}") for level in range(10)
    ]


async def test_the_celestial_and_wuwa_variants_are_gone():
    import importlib.util

    for name in ("coOpCelestial", "coOpWuwaJinhsi"):
        assert importlib.util.find_spec(f"commands.CoOp.{name}") is None
    source = inspect.getsource(coOpSystem) + inspect.getsource(coOpTexts)
    for word in ("celestial", "wuwa", "-cooppanel", "thanks @", "union level"):
        assert word not in source.lower()


async def test_a_press_on_a_retired_celestial_or_wuwa_button_does_nothing(
    pool, monkeypatch, caplog
):
    from utils import persistent

    wire = wires.Wire(monkeypatch)
    wire.client.pool = pool
    http = Http(wire)
    monkeypatch.setattr(wire.client.http, "request", http.request)
    for make in persistent.views:
        if "CoOp" in getattr(make, "__module__", ""):
            wire.client.add_view(make())
    errors = []
    wire.client.loop.set_exception_handler(lambda loop, context: errors.append(context))
    caplog.set_level("DEBUG")
    caplog.clear()
    for custom_id in RETIRED:
        row = {"type": 2, "style": 1, "label": "Old", "custom_id": custom_id}
        old = wire.store(None, {"components": [{"type": 1, "components": [row]}]})
        data = {"custom_id": custom_id, "component_type": 2}
        wire.interaction(3, data, wires.AMY, int(old["id"]))
    await quiet()
    assert (wire.requests, http.calls, errors) == ([], [], [])
    assert [record for record in caplog.records if record.levelname != "DEBUG"] == []


async def test_store_keeps_one_of_each(pool):
    await store.create(pool)
    assert await store.server(pool, GUILD) is None
    assert await enable(pool)
    assert not await store.enable(pool, GUILD, 9, 9, 9, 9, 9)
    assert tuple(await store.server(pool, GUILD))[1:] == (GUILD, CHANNEL, 1, 2, 3, 4)
    assert await store.disable(pool, GUILD)
    assert not await store.disable(pool, GUILD)

    assert await store.take_panel(pool, CHANNEL) is None
    await store.stick_panel(pool, CHANNEL, 7)
    await store.stick_panel(pool, CHANNEL, 8)
    assert await store.take_panel(pool, CHANNEL) == 8
    assert await store.take_panel(pool, CHANNEL) is None

    assert await store.uid(pool, MEMBER) is None
    await store.save_uid(pool, MEMBER, "800000001")
    await store.save_uid(pool, MEMBER, "not a uid")
    assert await store.uid(pool, MEMBER) == "not a uid"


INTRO = (
    "Members press their region on a request panel, and their request "
    "is posted for that region's helpers to claim."
)
NO_PANELS = "**Sticky Panels:** None. Send a panel with `/co-op panel`."
REP_OFF = [f"**Reputation:** {NO} Off", "[Manage Reputation]"]
REGIONS = ("NA", "EU", "Asia", "SAR")
ROLE_SELECTS = [f"<Select the {region} helper role>" for region in REGIONS]


def lines(status, channel, *roles):
    """Gives the co-op panel's lines down to the helper roles named, before their selects."""
    mark = f"{YES} **On**" if status == "on" else f"{NO} **Off**"
    found = [f"## 🤝 Co-op\n{mark}"]
    found += ["[Turn Off]" if status == "on" else "[Turn On]", INTRO]
    found += [f"**Request Channel:** {channel}", "<Select the request channel>"]
    return found + [f"**{region}:** {role}" for region, role in zip(REGIONS, roles)]


async def settings(pool, guild=None, user=AMY):
    """Runs /co-op settings; gives the panel and the interaction it was opened with."""
    await store.create(pool)
    await reputationStore.create(pool)
    it = admin(pool, guild, user)
    await coOpSystem.CoOp.coop_settings.callback(MagicMock(), it)
    return it.followup.send.await_args.kwargs["view"], it


def defaults(panel):
    """Gives what each select of a panel shows as picked."""
    return [[one.id for one in select.default_values] for select in selects(panel)]


async def test_settings_needs_only_manage_server_as_disable_and_reputation_did():
    checks = coOpSystem.CoOp.coop_settings.checks
    assert len(checks) == 1
    it = MagicMock()
    it.permissions = discord.Permissions(manage_messages=True)
    with pytest.raises(discord.app_commands.MissingPermissions) as error:
        checks[0](it)
    assert error.value.missing_permissions == ["manage_guild"]
    it.permissions = discord.Permissions(manage_guild=True)
    assert checks[0](it)


async def test_a_new_server_selects_everything_and_turns_on(pool):
    panel, it = await settings(pool)
    it.response.defer.assert_awaited_once_with(ephemeral=True)
    assert isinstance(panel, coOpSettings.CoOpPanel)
    not_set = ["Not set"] * 5
    rest = ROLE_SELECTS + [NO_PANELS] + REP_OFF
    assert look(panel) == lines("off", *not_set) + rest
    assert defaults(panel) == [[]] * 5

    pressed = admin(pool, it.guild)
    await use(panel, control(panel, "Turn On"), pressed)
    assert told(pressed) == [
        f"{NO} Select the request channel and all four helper roles first."
    ]
    assert await row(pool) is None

    for number, chosen in enumerate((CHANNEL, NA, EU, ASIA), 0):
        assert told(await pick(panel, number, chosen, admin(pool, it.guild))) == []
    assert look(panel)[:8] == lines("off", "<#20>", "<@&1>", "<@&2>", "<@&3>")
    assert look(panel)[8] == "**SAR:** Not set"
    assert defaults(panel) == [[CHANNEL], [NA], [EU], [ASIA], []]
    assert await row(pool) is None
    pressed = admin(pool, it.guild)
    await use(panel, control(panel, "Turn On"), pressed)
    assert len(told(pressed)) == 1 and await row(pool) is None

    await pick(panel, 4, SAR, admin(pool, it.guild))
    await pick(panel, 4, None, admin(pool, it.guild))
    assert defaults(panel)[4] == []
    await pick(panel, 4, SAR, admin(pool, it.guild))
    pressed = admin(pool, it.guild)
    await use(panel, control(panel, "Turn On"), pressed)
    assert told(pressed) == []
    assert await row(pool) == (GUILD, CHANNEL, NA, EU, ASIA, SAR)
    assert look(panel)[:9] == lines("on", "<#20>", "<@&1>", "<@&2>", "<@&3>", "<@&4>")
    assert panel.draft == {}


async def test_turn_on_needs_manage_channels_as_setup_did(pool):
    panel, it = await settings(pool)
    for number, chosen in enumerate((CHANNEL, NA, EU, ASIA, SAR), 0):
        await pick(panel, number, chosen, admin(pool, it.guild))
    it.guild.me.guild_permissions = discord.Permissions(manage_channels=False)
    pressed = admin(pool, it.guild)
    await use(panel, control(panel, "Turn On"), pressed)
    assert told(pressed) == [
        f"{NO} I need the **Manage Channels** permission to do this."
    ]
    assert await row(pool) is None
    assert defaults(panel) == [[CHANNEL], [NA], [EU], [ASIA], [SAR]]


async def test_a_server_set_up_with_the_old_command_opens_as_it_is(pool):
    await store.create(pool)
    await enable(pool)
    await store.stick_panel(pool, OTHER_CHANNEL, 100)
    await store.stick_panel(pool, 999, 101)
    await reputationStore.create(pool)
    await reputationStore.enable(pool, GUILD, 5)
    await reputationStore.add_reward(pool, GUILD, 70, 25)
    before = await pool.fetch("SELECT * FROM coop_servers")
    panel, _ = await settings(pool)
    assert look(panel) == lines("on", "<#20>", "<@&1>", "<@&2>", "<@&3>", "<@&4>") + [
        *ROLE_SELECTS,
        "**Sticky Panels:** <#21>",
        f"**Reputation:** {YES} On, up to 5 rep points at once, 1 role reward",
        "[Manage Reputation]",
    ]
    assert defaults(panel) == [[CHANNEL], [NA], [EU], [ASIA], [SAR]]
    assert [select.min_values for select in selects(panel)] == [1] * 5
    assert await pool.fetch("SELECT * FROM coop_servers") == before


@pytest.mark.parametrize("number", range(5))
async def test_each_setting_is_changed_from_the_panel_and_read_by_a_request(
    pool, number
):
    await store.create(pool)
    await enable(pool)
    serial = await pool.fetchval("SELECT id FROM coop_servers")
    panel, it = await settings(pool)
    new = OTHER_CHANNEL if number == 0 else 70
    assert told(await pick(panel, number, new, admin(pool, it.guild))) == []
    expected = [CHANNEL, NA, EU, ASIA, SAR]
    expected[number] = new
    assert tuple(await store.server(pool, GUILD)) == (serial, GUILD, *expected)
    assert defaults(panel) == [[value] for value in expected]
    shown = f"<#{new}>" if number == 0 else f"<@&{new}>"
    assert look(panel)[3 if number == 0 else 4 + number].endswith(f" {shown}")

    found = interaction(pool)
    found.guild.get_role = it.guild.get_role
    posted = found.client.get_channel.return_value
    posted.send = AsyncMock()
    posted.send.return_value.create_thread = AsyncMock()
    region = ("NA", "NA", "EU", "Asia", "SAR")[number]
    await form(region).on_submit(found)
    found.client.get_channel.assert_called_once_with(expected[0])
    role = expected[max(number, 1)]
    assert posted.send.await_args.kwargs["content"].endswith(f" - <@&{role}>")


async def test_a_changed_role_is_the_one_that_may_claim(pool):
    await store.create(pool)
    await enable(pool)
    panel, it = await settings(pool)
    await pick(panel, 2, 70, admin(pool, it.guild))
    claim = find(coOpSystem.request_view(), "accepthelpsystem").callback
    found = request(pool, GUILD, [EU])
    await claim(found)
    assert answer(found)[0] == coOpTexts.NO_ROLE
    found = request(pool, GUILD, [70])
    await claim(found)
    assert answer(found) == (f"{YES} Request claimed. Coordinate in <#300>.", True)


async def test_a_channel_i_cannot_post_requests_in_is_refused(pool):
    await store.create(pool)
    await enable(pool)
    panel, it = await settings(pool)
    closed = it.guild.get_channel(OTHER_CHANNEL)
    closed.permissions_for.return_value = discord.Permissions(
        view_channel=True, send_messages=True, embed_links=True
    )
    pressed = await pick(panel, 0, OTHER_CHANNEL, admin(pool, it.guild))
    assert told(pressed) == [
        f"{NO} I can't use <#21>. I need the **Create Public Threads, Send Messages "
        "In Threads** permission there."
    ]
    assert await row(pool) == (GUILD, CHANNEL, NA, EU, ASIA, SAR)
    assert defaults(panel)[0] == [CHANNEL]

    await store.disable(pool, GUILD)
    await panel.refresh()
    pressed = await pick(panel, 0, OTHER_CHANNEL, admin(pool, it.guild))
    assert len(told(pressed)) == 1 and panel.draft == {}


async def test_a_helper_role_is_only_mentioned_so_any_role_is_taken(pool):
    await store.create(pool)
    await enable(pool)
    panel, it = await settings(pool)
    it.guild.get_role(70).managed = True
    it.guild.me.guild_permissions = discord.Permissions.none()
    assert told(await pick(panel, 1, 70, admin(pool, it.guild))) == []
    assert (await row(pool))[2] == 70


async def test_a_setting_cannot_be_emptied_while_co_op_is_on(pool):
    await store.create(pool)
    await enable(pool)
    panel, it = await settings(pool)
    for number in range(5):
        pressed = await pick(panel, number, None, admin(pool, it.guild))
        assert told(pressed) == [
            f"{NO} Co-op needs this while it is on. Select another one instead."
        ]
    assert await row(pool) == (GUILD, CHANNEL, NA, EU, ASIA, SAR)


async def test_another_member_cannot_use_the_panel(pool):
    panel, it = await settings(pool)
    other = await pick(panel, 0, CHANNEL, admin(pool, it.guild, BEN))
    other.response.send_message.assert_awaited_once_with(NOT_YOURS, ephemeral=True)
    other = admin(pool, it.guild, BEN)
    await use(panel, control(panel, "Turn On"), other)
    other.response.send_message.assert_awaited_once_with(NOT_YOURS, ephemeral=True)
    assert panel.draft == {} and await row(pool) is None


async def test_a_deleted_channel_or_role_is_said_and_can_be_replaced(pool):
    await store.create(pool)
    await store.enable(pool, GUILD, 888, NA, 889, ASIA, SAR)
    panel, it = await settings(pool)
    assert look(panel)[:9] == lines(
        "on",
        "The saved channel no longer exists. Select a new one.",
        "<@&1>",
        "The saved role no longer exists. Select a new one.",
        "<@&3>",
        "<@&4>",
    )
    assert defaults(panel) == [[], [NA], [], [ASIA], [SAR]]
    await pick(panel, 0, CHANNEL, admin(pool, it.guild))
    await pick(panel, 2, EU, admin(pool, it.guild))
    assert await row(pool) == (GUILD, CHANNEL, NA, EU, ASIA, SAR)
    assert look(panel)[:9] == lines("on", "<#20>", "<@&1>", "<@&2>", "<@&3>", "<@&4>")


async def test_turn_off_asks_first_and_deletes_what_disable_deleted(pool):
    await store.create(pool)
    await enable(pool)
    await enable(pool, GUILD + 1)
    await store.stick_panel(pool, OTHER_CHANNEL, 100)
    await store.save_uid(pool, MEMBER, "800000001")
    panel, it = await settings(pool)

    pressed = answering(admin(pool, it.guild), yes=False)
    await use(panel, control(panel, "Turn Off"), pressed)
    assert (pressed.question, pressed.button) == (
        "⚠️ Turn off co-op in this server? This deletes the saved request channel "
        f"(<#{CHANNEL}>) and the four helper roles. Panels already posted will stop "
        "taking requests.",
        "Turn Off",
    )
    pressed.pressed.response.edit_message.assert_awaited_once_with(
        content=CANCELLED, view=None
    )
    assert await row(pool) == (GUILD, CHANNEL, NA, EU, ASIA, SAR)

    pressed = answering(admin(pool, it.guild))
    await use(panel, control(panel, "Turn Off"), pressed)
    pressed.pressed.edit_original_response.assert_awaited_once_with(
        content=f"{YES} Co-op turned off.", view=None
    )
    assert await row(pool) is None
    assert await row(pool, GUILD + 1) is not None
    assert await pool.fetchval("SELECT message_id FROM coop_panels") == 100
    assert await store.uid(pool, MEMBER) == "800000001"
    not_set = ["Not set"] * 5
    assert look(panel)[:9] == lines("off", *not_set)
    assert look(panel)[13] == "**Sticky Panels:** <#21>"

    found = interaction(pool)
    await find(coOpSystem.panel_view(), "nasystem").callback(found)
    assert answer(found) == (coOpSystem.not_set_up(), True)


async def test_the_panel_names_the_reputation_settings_and_opens_them(pool):
    panel, it = await settings(pool)
    await reputationStore.enable(pool, GUILD, 1)
    await panel.refresh()
    assert look(panel)[-2] == (
        f"**Reputation:** {YES} On, up to 1 rep point at once, 0 role rewards"
    )
    pressed = admin(pool, it.guild)
    await use(panel, control(panel, "Manage Reputation"), pressed)
    pressed.followup.send.assert_not_awaited()
    opened = pressed.edit_original_response.await_args.kwargs["view"]
    assert isinstance(opened, coOpSettings.ReputationPanel)
    assert opened.origin is panel and look(opened)[-1] == "[Back]"
    back = admin(pool, it.guild)
    await use(opened, control(opened, "Back"), back)
    assert back.edit_original_response.await_args.kwargs["view"] is panel
    assert opened.expired and not panel.expired


@pytest.mark.parametrize("name", ["settings", "panel"])
async def test_command_errors_are_put_in_plain_words(cog, pool, name, caplog):
    handler = getattr(cog, f"coop_{name}_error")
    found = interaction(pool)
    await handler(found, discord.app_commands.MissingPermissions(["manage_guild"]))
    assert answer(found) == (
        f"{NO} You need the **Manage Server** permission to use this.",
        True,
    )
    found = interaction(pool)
    await handler(found, RuntimeError("secret detail"))
    assert answer(found) == (replies.WENT_WRONG, True)
    assert "secret detail" not in answer(found)[0]
    assert caplog.records[-1].exc_info[1].args == ("secret detail",)


async def design(pool, sticky=False, guild=None):
    """Runs /co-op panel; gives the designer's first screen and the interaction."""
    await store.create(pool)
    it = admin(pool, guild)
    await coOpSystem.CoOp.coop_panel.callback(MagicMock(), it, sticky)
    return it.response.send_message.await_args.kwargs["view"], it


async def save(screen, it):
    """Presses Save in the designer; gives the press."""
    pressed = admin(it.client.pool, it.guild)
    await use(screen, control(screen, "Save"), pressed)
    return pressed


async def test_panel_opens_the_designer_on_an_empty_panel(pool):
    screen, it = await design(pool)
    shown = it.response.send_message.await_args.kwargs
    assert shown["ephemeral"] is True and shown["content"] is None
    (note,) = shown["embeds"]
    assert note.title == "Co-op Panel"
    assert note.description == (
        "Nothing is written yet. Use the buttons below, then press **Save**."
    )
    labels = [getattr(item, "label", "menu") for item in screen.children]
    assert labels == ["Edit Text", "Edit Images", "Show Time", "menu", "Save", "Cancel"]
    draft = screen.editor
    assert draft.parts == designer.COOP_PANEL.parts
    assert draft.embed_data["color"] is None
    assert draft.embed_data["footer"]["icon_url"] == "https://cdn/icon.png"
    it.channel.send.assert_not_awaited()

    guild = server()
    guild.icon = None
    screen, it = await design(pool, guild=guild)
    assert screen.editor.embed_data["footer"]["icon_url"] == ""


async def test_a_panel_with_only_its_buttons_can_still_be_sent(pool):
    screen, it = await design(pool)
    pressed = await save(screen, it)
    sent = it.channel.send.await_args.kwargs
    assert (sent["content"], sent["embed"]) == ("", None)
    assert find(sent["view"], "nasystem").label == "NA"
    pressed.delete_original_response.assert_awaited_once()
    assert told(pressed) == [
        f"{YES} Co-op panel sent. Wrong channel? Delete the panel and run "
        "`/co-op panel` in the right one. Co-op is off, so turn it on with "
        "`/co-op settings` first."
    ]
    assert await pool.fetchval("SELECT count(*) FROM coop_panels") == 0


async def test_a_designed_panel_is_sent_as_previewed_and_reads_back_the_same(pool):
    await store.create(pool)
    await enable(pool)
    screen, it = await design(pool, sticky=True)
    it.channel.send.return_value.id = 100
    draft = screen.editor
    draft.message_content = "Ask here"
    draft.embed_data.update(
        title="Co-op",
        description="Press your region",
        color=0x1ABC9C,
        thumbnail="https://t/a.png",
        image="https://i/b.png",
        timestamp=True,
    )
    draft.embed_data["footer"]["text"] = "Have fun"
    message = designer.message_of(draft)
    pressed = await save(screen, it)
    assert told(pressed) == [
        f"{YES} Co-op panel sent. It will stay the last message in this channel. "
        "Wrong channel? Delete the panel and run `/co-op panel` in the right one."
    ]
    sent = it.channel.send.await_args.kwargs
    embed = sent["embed"]
    assert sent["content"] == "Ask here"
    assert (embed.title, embed.description) == ("Co-op", "Press your region")
    assert (embed.color.value, embed.footer.text) == (0x1ABC9C, "Have fun")
    assert embed.footer.icon_url == "https://cdn/icon.png"
    assert (embed.thumbnail.url, embed.image.url) == (
        "https://t/a.png",
        "https://i/b.png",
    )
    assert embed.timestamp is not None
    assert [
        tuple(found) for found in await pool.fetch("SELECT * FROM coop_panels")
    ] == [(CHANNEL, 100)]
    posted = SimpleNamespace(
        content=sent["content"], embeds=[discord.Embed.from_dict(embed.to_dict())]
    )
    assert designer.COOP_PANEL.load(posted) == message
    again = designer.COOP_PANEL.dump(designer.COOP_PANEL.load(posted), posted)
    assert again["embed"].to_dict() == embed.to_dict()


async def test_a_panel_without_a_color_is_sent_without_one(pool):
    screen, it = await design(pool)
    screen.editor.embed_data["title"] = "Co-op"
    await save(screen, it)
    embed = it.channel.send.await_args.kwargs["embed"]
    assert (embed.title, embed.color, embed.footer.text) == ("Co-op", None, None)


@pytest.mark.parametrize(
    "extra",
    [
        {"thumbnail": "https://t/a.png"},
        {"image": "https://i/b.png"},
        {"timestamp": True},
        {"footer": {"text": "Have fun", "icon_url": ""}},
    ],
)
async def test_images_footer_and_time_need_a_title_or_a_description(pool, extra):
    screen, it = await design(pool)
    screen.editor.embed_data.update(extra)
    pressed = await save(screen, it)
    assert told(pressed) == [
        f"{NO} Give the panel a title or a description to use the images, the "
        "footer and the time."
    ]
    it.channel.send.assert_not_awaited()
    pressed.delete_original_response.assert_not_awaited()
    screen.editor.embed_data["description"] = "Press your region"
    pressed = await save(screen, it)
    it.channel.send.assert_awaited_once()
    assert told(pressed)[0].startswith(f"{YES} Co-op panel sent.")


async def test_cancel_sends_nothing(pool):
    screen, it = await design(pool, sticky=True)
    screen.editor.embed_data["title"] = "Co-op"
    pressed = admin(pool, it.guild)
    await use(screen, control(screen, "Cancel"), pressed)
    it.channel.send.assert_not_awaited()
    assert told(pressed) == [CANCELLED]
    assert await pool.fetchval("SELECT count(*) FROM coop_panels") == 0


async def test_a_channel_i_cannot_post_in_keeps_the_designer_open(pool):
    screen, it = await design(pool, sticky=True)
    it.channel.send.side_effect = discord.Forbidden(MagicMock(status=403), "no")
    pressed = await save(screen, it)
    assert told(pressed) == [
        f"{NO} I don't have permission to send messages in this channel."
    ]
    pressed.delete_original_response.assert_not_awaited()
    assert await pool.fetchval("SELECT count(*) FROM coop_panels") == 0
    assert screen.editor.screen is not None


async def test_another_member_cannot_use_the_designer(pool):
    screen, it = await design(pool)
    other = admin(pool, it.guild, BEN)
    await use(screen, control(screen, "Save"), other)
    other.response.send_message.assert_awaited_once_with(NOT_YOURS, ephemeral=True)
    it.channel.send.assert_not_awaited()


async def test_sticky_panel_replaces_the_old_one(pool):
    screen, it = await design(pool, sticky=True)
    it.channel.send.return_value.id = 100
    await save(screen, it)
    it.channel.fetch_message.assert_not_awaited()
    assert await pool.fetchval("SELECT message_id FROM coop_panels") == 100

    screen, it = await design(pool, sticky=True)
    it.channel.send.return_value.id = 101
    it.channel.fetch_message.side_effect = discord.NotFound(
        MagicMock(status=404), "gone"
    )
    await save(screen, it)
    it.channel.fetch_message.assert_awaited_once_with(100)
    assert [
        tuple(found) for found in await pool.fetch("SELECT * FROM coop_panels")
    ] == [(CHANNEL, 101)]

    screen, it = await design(pool, sticky=True)
    it.channel.send.return_value.id = 102
    old = it.channel.fetch_message.return_value
    old.delete = AsyncMock()
    await save(screen, it)
    old.delete.assert_awaited_once()
    assert await pool.fetchval("SELECT message_id FROM coop_panels") == 102

    screen, it = await design(pool)
    it.channel.send.return_value.id = 103
    await save(screen, it)
    assert await pool.fetchval("SELECT message_id FROM coop_panels") == 102


async def test_the_store_changes_one_column_of_a_server_that_is_on(pool):
    await store.create(pool)
    assert not await store.change(pool, GUILD, "channel_id", 5)
    await enable(pool)
    await enable(pool, GUILD + 1)
    assert await store.change(pool, GUILD, "eu_role_id", 9)
    assert await row(pool) == (GUILD, CHANNEL, NA, 9, ASIA, SAR)
    assert await row(pool, GUILD + 1) == (GUILD + 1, CHANNEL, NA, EU, ASIA, SAR)
    with pytest.raises(ValueError):
        await store.change(pool, GUILD, "server_id", 9)
    await store.stick_panel(pool, 30, 1)
    await store.stick_panel(pool, 31, 2)
    assert await store.sticky_in(pool, [31, 32]) == {31}
    assert await store.sticky_in(pool, []) == set()


@pytest.mark.parametrize(
    "label, helper, colour",
    [("NA", NA, 0x6161F9), ("EU", EU, 0x50C450), ("Asia", ASIA, 0xF96262)]
    + [("SAR", SAR, 0xF7D31A)],
)
async def test_request_goes_to_the_region_helpers(cog, pool, label, helper, colour):
    await enable(pool)
    await store.stick_panel(pool, CHANNEL, 100)
    found, channel = posting(pool)
    panel = found.channel.fetch_message.return_value
    panel.delete = AsyncMock()
    panel.content, panel.embeds = "panel", [discord.Embed(title="old")]
    found.channel.send.return_value.id = 200

    modal = form(label, " 800000001 ", "8", "2", "boss")
    await modal.on_submit(found)

    found.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
    found.client.get_channel.assert_called_once_with(CHANNEL)
    sent = channel.send.await_args.kwargs
    assert sent["content"].endswith(
        f" <@{MEMBER}> is requesting co-op help** - <@&{helper}>"
    )
    embed = sent["embed"]
    assert embed.colour.value == colour
    assert embed.description == f"### {label} Region Co-op Request\n{STEPS}"
    assert [(field.name, field.value) for field in embed.fields] == [
        ("UID", "> 800000001"),
        ("World Level", "> WL8"),
        ("Runs", "> 2 runs"),
        ("Request", "> boss"),
    ]
    assert find(sent["view"], "accepthelpsystem").label == "Claim"
    assert answer(found) == (
        f"{YES} Your co-op request was sent. [View it](https://jump).",
        True,
    )
    channel.send.return_value.create_thread.assert_awaited_once_with(
        name=f"fischl - {label} Region Co-op Request", auto_archive_duration=1440
    )
    assert await store.uid(pool, MEMBER) == "800000001"

    found.channel.fetch_message.assert_awaited_once_with(100)
    panel.delete.assert_awaited_once()
    again = found.channel.send.await_args
    assert again.args == ("panel",) and again.kwargs["embeds"][0].title == "old"
    assert find(again.kwargs["view"], "nasystem").label == "NA"
    assert await pool.fetchval("SELECT message_id FROM coop_panels") == 200


async def test_a_sticky_panel_without_an_embed_is_sent_again_too(cog, pool):
    await enable(pool)
    await store.stick_panel(pool, CHANNEL, 100)
    found, _ = posting(pool)
    panel = found.channel.fetch_message.return_value
    panel.delete = AsyncMock(side_effect=discord.NotFound(MagicMock(status=404), "x"))
    panel.content, panel.embeds = "", []
    found.channel.send.return_value.id = 200
    await form("NA", "1", "8", "1", "boss").on_submit(found)
    again = found.channel.send.await_args
    assert again.args == ("",) and again.kwargs["embeds"] == []
    assert await pool.fetchval("SELECT message_id FROM coop_panels") == 200


async def test_request_with_a_lost_panel_forgets_it(cog, pool):
    await enable(pool)
    await store.stick_panel(pool, CHANNEL, 100)
    found, channel = posting(pool)
    found.channel.fetch_message.side_effect = discord.NotFound(
        MagicMock(status=404), "gone"
    )
    await form("NA").on_submit(found)
    channel.send.assert_awaited_once()
    found.channel.send.assert_not_awaited()
    assert await pool.fetchval("SELECT count(*) FROM coop_panels") == 0
    assert await pool.fetchval("SELECT count(*) FROM coop_uids") == 0


async def test_request_without_a_channel_or_with_co_op_off_says_so(cog, pool):
    found = interaction(pool)
    await form("NA").on_submit(found)
    assert answer(found) == (
        f"{NO} Co-op isn't set up in this server yet. An admin can turn it on with "
        "`/co-op settings`.",
        True,
    )
    await enable(pool)
    found = interaction(pool)
    found.client.get_channel.return_value = None
    await form("NA").on_submit(found)
    assert answer(found) == (
        f"{NO} The co-op channel no longer exists. An admin can select a new one "
        "with `/co-op settings`.",
        True,
    )


@pytest.mark.parametrize(
    "error, said",
    [
        (
            discord.Forbidden(MagicMock(status=403), "no"),
            f"{NO} I don't have permission to send messages in the co-op channel.",
        ),
        (discord.HTTPException(MagicMock(status=500), "x"), replies.shared.WENT_WRONG),
    ],
)
async def test_a_request_i_cannot_post_says_why(cog, pool, error, said):
    await enable(pool)
    found, channel = posting(pool)
    channel.send.side_effect = error
    await form("NA", "1", "8", "1", "boss").on_submit(found)
    assert answer(found) == (said, True)
    found.channel.send.assert_not_awaited()


async def test_a_thread_that_cannot_be_opened_still_sends_the_panel_again(cog, pool):
    await enable(pool)
    await store.stick_panel(pool, CHANNEL, 100)
    found, channel = posting(pool)
    channel.send.return_value.create_thread.side_effect = discord.Forbidden(
        MagicMock(status=403), "no"
    )
    panel = found.channel.fetch_message.return_value
    panel.delete = AsyncMock()
    panel.content, panel.embeds = "panel", []
    found.channel.send.return_value.id = 200
    await form("NA", "1", "8", "1", "boss").on_submit(found)
    assert answer(found)[0].startswith(f"{YES} Your co-op request was sent.")
    assert await pool.fetchval("SELECT message_id FROM coop_panels") == 200


async def test_a_server_without_an_icon_can_still_post(cog, pool):
    await enable(pool)
    found, channel = posting(pool)
    found.guild.icon = None
    await form("NA", "1", "8", "1", "boss").on_submit(found)
    embed = channel.send.await_args.kwargs["embed"]
    assert (embed.footer.text, embed.footer.icon_url) == ("Teyvat", None)


async def test_region_button_opens_the_form_with_the_saved_uid(cog, pool, monkeypatch):
    view = coOpSystem.panel_view()
    found = interaction(pool)
    await find(view, "eusystem").callback(found)
    assert answer(found) == (
        f"{NO} Co-op isn't set up in this server yet. An admin can turn it on with "
        "`/co-op settings`.",
        True,
    )
    found.response.send_modal.assert_not_awaited()

    await enable(pool)
    asked = []

    async def level(uid):
        asked.append(uid)
        return 8

    monkeypatch.setattr(coOpSystem, "world_level", level)
    await store.save_uid(pool, MEMBER, "800000001")
    found = interaction(pool)
    await find(view, "eusystem").callback(found)
    modal = found.response.send_modal.await_args.args[0]
    assert modal.title == "Request Co-op Help - EU"
    assert modal.region == "EU"
    assert (modal.uid.default, level_shown(modal)) == ("800000001", "8")
    assert asked == [800000001]

    await store.save_uid(pool, MEMBER, "my uid")
    found = interaction(pool)
    await find(view, "sarsystem").callback(found)
    modal = found.response.send_modal.await_args.args[0]
    assert modal.title == "Request Co-op Help - SAR"
    assert (modal.uid.default, level_shown(modal)) == ("", "")
    assert asked == [800000001]


class Enka:
    """Stands in for aiohttp's session: one answer, or a wait longer than the form allows."""

    def __init__(self, answer=None, status=200, wait=0):
        self.answer, self.status, self.wait, self.asked = answer, status, wait, []

    def __call__(self, **options):
        self.options = options
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *error):
        return False

    def get(self, url):
        self.asked.append(url)
        return self

    def raise_for_status(self):
        if self.status != 200:
            raise RuntimeError(self.status)

    async def json(self, content_type=None):
        return self.answer


async def test_world_level_comes_from_enka_and_never_holds_the_form(monkeypatch):
    enka = Enka({"playerInfo": {"nickname": "x", "worldLevel": 8}})
    monkeypatch.setattr(coOpSystem.aiohttp, "ClientSession", enka)
    assert await coOpSystem.world_level(1800000001) == 8
    assert enka.asked == ["https://enka.network/api/uid/1800000001?info"]
    assert enka.options["timeout"].total == 1.5 < 3
    for broken in (Enka({"playerInfo": {}}), Enka(status=424), Enka(None)):
        monkeypatch.setattr(coOpSystem.aiohttp, "ClientSession", broken)
        assert await coOpSystem.world_level(800000001) is None


@pytest.mark.parametrize(
    "guild, roles, region, claimed",
    [
        (GUILD, [EU], "EU", True),
        (GUILD, [NA, ASIA, SAR], "EU", False),
        (GUILD, [SAR], "SAR", True),
        (GUILD, [CARRY], "EU", False),
        (LIYUE, [CARRY], "EU", True),
        (LIYUE, [], "Asia", False),
        (GUILD, [EU], "Other", False),
        (GUILD, [], "Other", False),
    ],
)
async def test_claim_needs_the_region_role(cog, pool, guild, roles, region, claimed):
    await enable(pool, guild)
    found = request(pool, guild, roles, region)
    await find(coOpSystem.request_view(), "accepthelpsystem").callback(found)
    found.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
    if claimed:
        found.guild.fetch_channel.return_value.send.assert_awaited_once_with(
            f"<@{MEMBER}> claimed this request."
        )
        assert answer(found) == (f"{YES} Request claimed. Coordinate in <#300>.", True)
        edit = found.message.edit.await_args.kwargs
        assert list(edit) == ["embed"]
        assert edit["embed"].description.startswith(
            f"<:yes:1036811164891480194> *Claimed by <@{MEMBER}>* \n### "
        )
    else:
        assert answer(found) == (
            f"{NO} You need this region's co-op helper role to claim this request. "
            "You can still help in the thread.",
            True,
        )
        found.message.edit.assert_not_awaited()
        found.guild.fetch_channel.assert_not_awaited()


async def test_claim_replies(pool):
    name, helper = "system", EU
    await store.create(pool)
    await enable(pool)
    claim = find(coOpSystem.request_view(), f"accepthelp{name}").callback

    found = request(pool, GUILD, [helper])
    found.message.content = f"**hi <@{MEMBER}> is requesting co-op help** - <@&2>"
    await claim(found)
    assert answer(found) == (f"{NO} You can't claim your own request.", True)

    found = request(pool, GUILD, [])
    await claim(found)
    text = (
        f"{NO} You need this region's co-op helper role to claim this request. "
        "You can still help in the thread."
    )
    assert answer(found) == (text, True)

    found = request(pool, GUILD, [helper])
    await claim(found)
    assert answer(found) == (f"{YES} Request claimed. Coordinate in <#300>.", True)
    assert "ID" not in answer(found)[0] and "`" not in answer(found)[0]
    (unclaim,) = found.followup.send.await_args.kwargs["view"].children
    assert (unclaim.custom_id, unclaim.label) == (f"unclaim{name}", "Unclaim")
    claimed = found.message.edit.await_args.kwargs["embed"]
    assert claimed.description.startswith(f"{YES} *Claimed by <@{MEMBER}>* \n### EU")

    found.message.embeds = [claimed]
    found.followup.send.reset_mock()
    await claim(found)
    assert answer(found) == (
        "You already claimed this request in <#300>. Press **Unclaim** if you can "
        "no longer help.",
        True,
    )
    (unclaim,) = found.followup.send.await_args.kwargs["view"].children
    assert unclaim.custom_id == f"unclaim{name}"

    full = request(pool, GUILD, [helper])
    full.message.embeds[0].description = "Claimed by " * 3 + "### EU"
    await claim(full)
    assert answer(full) == (
        f"{NO} Three helpers have already claimed this request.",
        True,
    )

    shut = request(pool, GUILD, [helper])
    shut.message.content = f"{YES} <@{REQUESTER}> no longer needs co-op help."
    await claim(shut)
    assert answer(shut) == (f"{NO} This request is closed.", True)

    gone = request(pool, GUILD, [helper])
    gone.message.edit.side_effect = discord.NotFound(MagicMock(status=404), "x")
    await claim(gone)
    assert answer(gone) == (f"{NO} This request no longer exists.", True)


async def test_a_claim_stands_when_the_thread_is_gone(cog, pool):
    await enable(pool)
    found = request(pool, GUILD, [EU])
    found.guild.fetch_channel.side_effect = discord.NotFound(MagicMock(status=404), "x")
    await find(coOpSystem.request_view(), "accepthelpsystem").callback(found)
    found.message.edit.assert_awaited_once()
    assert answer(found) == (f"{YES} Request claimed. Coordinate in <#300>.", True)


async def test_general_claim_with_co_op_turned_off_says_so(cog, pool):
    found = request(pool, GUILD, [EU])
    await find(coOpSystem.request_view(), "accepthelpsystem").callback(found)
    assert answer(found)[0].startswith(f"{NO} Co-op isn't set up in this server yet.")
    found.message.edit.assert_not_awaited()


@pytest.mark.parametrize(
    "reply, line",
    [
        (
            f"{YES} Request claimed. Coordinate in <#300>.",
            f"{YES} *Claimed by <@50>* \n",
        ),
        (
            "**Request claimed.** Start in <#300>.\nID: `300`",
            ":star: *Claimed by <@50>* \n",
        ),
        (
            "You already claimed the request.\n**ID:** `300`",
            f"{YES} *Claimed by <@50>* \n",
        ),
    ],
)
async def test_unclaim_works_on_new_and_old_replies(pool, reply, line):
    name = "system"
    press_unclaim = find(coOpSystem.unclaim_view(), f"unclaim{name}").callback
    found = interaction(pool)
    found.message.content = reply
    posted = found.channel.fetch_message.return_value
    posted.edit = AsyncMock()
    posted.embeds = [discord.Embed(description=f"{line}### EU Region Co-op Request")]
    found.guild.fetch_channel.return_value.send = AsyncMock()
    await press_unclaim(found)
    found.response.defer.assert_awaited_once_with()
    found.channel.fetch_message.assert_awaited_once_with(300)
    edit = posted.edit.await_args.kwargs
    assert list(edit) == ["embed"]
    assert edit["embed"].description == "### EU Region Co-op Request"
    found.guild.fetch_channel.return_value.send.assert_awaited_once_with(
        f"<@{MEMBER}> unclaimed this request."
    )
    found.edit_original_response.assert_awaited_once_with(
        content=f"{YES} Request unclaimed.", view=None
    )

    found = interaction(pool)
    found.message.content = reply
    found.channel.fetch_message.return_value.embeds = [
        discord.Embed(description="### EU Region Co-op Request")
    ]
    found.original_response.return_value.content = reply
    await press_unclaim(found)
    found.edit_original_response.assert_awaited_once_with(
        content=f"{NO} You haven't claimed this request.", view=None
    )
    found.guild.fetch_channel.assert_not_awaited()

    found = interaction(pool)
    found.message.content = reply
    found.channel.fetch_message.side_effect = discord.NotFound(
        MagicMock(status=404), "x"
    )
    await press_unclaim(found)
    found.edit_original_response.assert_awaited_once_with(
        content=f"{NO} This request no longer exists.", view=None
    )


@pytest.mark.parametrize(
    "asking", ["is requesting co-op help", "is requesting for co-op"]
)
async def test_close_and_copy(pool, asking):
    name = "system"
    view = coOpSystem.request_view()
    close, copy = (find(view, f"{word}{name}").callback for word in CLOSE_COPY)
    found = request(pool, GUILD, [])
    found.message.content = f"**<:yae_hi:1> <@{MEMBER}> {asking}** - <@&2>"
    found.user.guild_permissions.administrator = False
    await close(found)
    found.response.defer.assert_awaited_once_with()
    closed = found.message.edit.await_args.kwargs
    assert list(closed) == ["content", "view"]
    assert closed["content"] == (
        f"{YES} <@{MEMBER}> no longer needs co-op help. "
        "<:resolved:1364813186028797984>"
    )
    (button,) = closed["view"].children
    assert (button.label, button.disabled) == ("Request Closed", True)
    assert button.custom_id == f"closehelp{name}"

    found = request(pool, GUILD, [])
    found.user.guild_permissions.administrator = False
    await close(found)
    assert answer(found) == (
        f"{NO} Only the member who made this request or an admin can close it.",
        True,
    )
    found.message.edit.assert_not_awaited()

    found = request(pool, GUILD, [])
    found.user.guild_permissions.administrator = True
    await close(found)
    assert found.message.edit.await_args.kwargs["content"].startswith(
        f"hi <@{REQUESTER}> no"
    )

    found = request(pool, GUILD, [])
    found.message.embeds[0].add_field(name="UID", value="> 800000001")
    await copy(found)
    assert answer(found) == ("800000001", True)
    found.message.embeds[0].set_field_at(0, name="UID", value="> none")
    await copy(found)
    assert answer(found) == (f"{NO} This request has no UID to copy.", True)
    found.message.embeds = []
    await copy(found)
    assert answer(found) == (f"{NO} This request has no UID to copy.", True)


async def test_two_helpers_claiming_at_once_both_get_their_line(cog, pool):
    await enable(pool)
    posted, client = Posted(), MagicMock()
    claim = find(coOpSystem.request_view(), "accepthelpsystem").callback
    presses = [posted.press(pool, client, user) for user in (61, 62)]
    await asyncio.gather(*(claim(press) for press in presses))
    assert posted.description == (
        f"{YES} *Claimed by <@62>* \n{YES} *Claimed by <@61>* \n"
        "### EU Region Co-op Request\n-# - x"
    )
    assert [answer(press)[0] for press in presses] == [
        f"{YES} Request claimed. Coordinate in <#300>."
    ] * 2
    assert posted.thread.send.await_count == 2 and posted.view == "open"


async def test_one_helper_pressing_claim_twice_claims_once(cog, pool):
    await enable(pool)
    posted, client = Posted(), MagicMock()
    claim = find(coOpSystem.request_view(), "accepthelpsystem").callback
    presses = [posted.press(pool, client, 61) for _ in range(4)]
    await asyncio.gather(*(claim(press) for press in presses))
    assert posted.description.count("Claimed by <@61>") == 1 and posted.edits == 1
    posted.thread.send.assert_awaited_once_with("<@61> claimed this request.")
    said = [answer(press)[0] for press in presses]
    assert said[0] == f"{YES} Request claimed. Coordinate in <#300>."
    assert set(said[1:]) == {coOpTexts.already_claimed(300)}


async def test_five_helpers_at_once_fill_a_request_with_three(cog, pool):
    await enable(pool)
    posted, client = Posted(), MagicMock()
    claim = find(coOpSystem.request_view(), "accepthelpsystem").callback
    presses = [posted.press(pool, client, user) for user in range(61, 66)]
    await asyncio.gather(*(claim(press) for press in presses))
    assert posted.description.count("Claimed by") == 3 and posted.edits == 3
    assert posted.thread.send.await_count == 3
    said = [answer(press)[0] for press in presses]
    assert said.count(coOpTexts.FULL) == 2


async def test_close_pressed_twice_closes_once_and_a_late_claim_is_refused(cog, pool):
    await enable(pool)
    posted, client = Posted(), MagicMock()
    view = coOpSystem.request_view()
    close, claim = (find(view, f"{word}system").callback for word in CLAIM_CLOSE[::-1])
    closes = [posted.press(pool, client, REQUESTER, ()) for _ in range(3)]
    late = posted.press(pool, client, 61)
    await asyncio.gather(*(close(press) for press in closes), claim(late))
    assert posted.edits == 1 and posted.view == "Request Closed"
    assert posted.content == (
        f"{YES} <@{REQUESTER}> no longer needs co-op help. "
        "<:resolved:1364813186028797984>"
    )
    assert "Claimed by" not in posted.description
    assert answer(late) == (f"{NO} This request is closed.", True)
    posted.thread.send.assert_not_awaited()


async def test_unclaim_pressed_twice_unclaims_once_and_keeps_a_closed_request_closed(
    cog, pool
):
    await enable(pool)
    posted = Posted(f"{YES} *Claimed by <@61>* \n### EU Region Co-op Request")
    client = MagicMock()
    posted.content, posted.view = f"{YES} <@{REQUESTER}> no longer needs", "closed"
    unclaim = find(coOpSystem.unclaim_view(), "unclaimsystem").callback
    presses = [posted.press(pool, client, 61) for _ in range(3)]
    shown = []
    for press in presses:
        press.message.content = coOpTexts.claimed(300)
        press.edit_original_response = AsyncMock(
            side_effect=lambda content, view: shown.append(content)
        )
        press.original_response = AsyncMock(
            side_effect=lambda: SimpleNamespace(content=shown[-1])
        )
    await asyncio.gather(*(unclaim(press) for press in presses))
    assert posted.description == "### EU Region Co-op Request"
    assert posted.edits == 1 and posted.view == "closed"
    posted.thread.send.assert_awaited_once_with("<@61> unclaimed this request.")
    assert shown == [f"{YES} Request unclaimed."]


async def test_requests_at_once_leave_one_sticky_panel(cog, pool):
    await enable(pool)
    await store.stick_panel(pool, CHANNEL, 100)
    client, place, sent = MagicMock(), MagicMock(id=CHANNEL), []
    panel = MagicMock(content="panel", embeds=[])
    panel.delete = AsyncMock()

    async def fetch_message(message_id):
        await asyncio.sleep(0)
        return panel

    async def send(content, embeds, view):
        await asyncio.sleep(0)
        sent.append(content)
        return MagicMock(id=200 + len(sent))

    place.fetch_message, place.send = fetch_message, send
    submits = []
    for _ in range(4):
        found, _ = posting(pool, client=client)
        found.channel = place
        submits.append(found)
    forms = [form("NA", "1", "8", "1", "boss") for _ in submits]
    await asyncio.gather(*(one.on_submit(it) for one, it in zip(forms, submits)))
    assert len(sent) == panel.delete.await_count and 1 <= len(sent) <= 4
    assert [tuple(row) for row in await pool.fetch("SELECT * FROM coop_panels")] == [
        (CHANNEL, 200 + len(sent))
    ]


async def test_a_slow_database_or_enka_never_holds_the_form(cog, pool, monkeypatch):
    await enable(pool)
    await store.save_uid(pool, MEMBER, "800000001")
    monkeypatch.setattr(coOpSystem, "FORM_WAIT", 0.05)

    async def slow(uid):
        await asyncio.sleep(30)

    monkeypatch.setattr(coOpSystem, "world_level", slow)
    found = interaction(pool)
    await find(coOpSystem.panel_view(), "nasystem").callback(found)
    modal = found.response.send_modal.await_args.args[0]
    assert (modal.title, modal.uid.default, level_shown(modal)) == (
        "Request Co-op Help - NA",
        "",
        "",
    )

    async def stuck(interaction):
        await asyncio.sleep(30)

    monkeypatch.setattr(coOpSystem, "place", stuck)
    found = interaction(pool)
    await find(coOpSystem.panel_view(), "nasystem").callback(found)
    assert found.response.send_modal.await_args.args[0].uid.default == ""


async def test_a_hung_call_does_not_keep_a_request_locked(cog, pool, monkeypatch):
    await enable(pool)
    monkeypatch.setattr(coOpSystem, "HOLD", 0.05)
    posted, client = Posted(), MagicMock()
    view = coOpSystem.request_view()
    claim = find(view, "accepthelpsystem").callback
    edit = posted.edit

    async def hung(**changes):
        await asyncio.sleep(30)

    stuck = posted.press(pool, client, 61)
    stuck.message.edit = hung
    with pytest.raises(asyncio.TimeoutError):
        await claim(stuck)
    await view.on_error(stuck, asyncio.TimeoutError(), view.children[0])
    assert answer(stuck) == (replies.WENT_WRONG, True)
    stuck.guild.fetch_channel.assert_not_awaited()

    after = posted.press(pool, client, 62)
    assert after.message.edit == edit
    await claim(after)
    assert answer(after) == (f"{YES} Request claimed. Coordinate in <#300>.", True)
    assert posted.description.count("Claimed by") == 1
    assert not vars(client)["coop_turns"]


async def test_a_failed_press_or_form_apologises(pool, caplog):
    view = coOpSystem.request_view()
    found = interaction(pool)
    await view.on_error(found, RuntimeError("secret"), view.children[0])
    assert answer(found) == (replies.WENT_WRONG, True)
    found = interaction(pool)
    modal = coOpSystem.RequestForm("NA")
    await modal.on_error(found, RuntimeError("secret"))
    assert answer(found) == (replies.WENT_WRONG, True)
    assert "co-op button accepthelpsystem failed" in caplog.text


async def test_what_is_sent_fits_discord_with_the_longest_real_data():
    for region in coOpSystem.COLOURS:
        modal = form(region, "9" * 10, "9", "99", "W" * 1000)
        wires.check_modal(modal.to_dict())
        assert len(modal.to_dict()["components"]) == 4
        guild = MagicMock()
        guild.name, guild.icon.url = "W" * 100, "https://cdn/icon.png"
        embed = coOpSystem.request_embed(guild, modal)
        lines = "".join(
            coOpTexts.claim_line(MagicMock(mention=f"<@{2**64 - 1}>"))
            for _ in range(coOpSystem.HELPERS)
        )
        embed.description = lines + embed.description
        member = MagicMock(mention=f"<@{2**64 - 1}>")
        hello = max(coOpSystem.HELLOS, key=len)
        content = coOpTexts.asking(hello, member, 2**64 - 1)
        for text in (content, coOpTexts.closed(content)):
            for view in (coOpSystem.request_view(), coOpSystem.closed_view()):
                wires.check(
                    {
                        "content": text,
                        "embeds": [embed.to_dict()],
                        "components": view.to_components(),
                    }
                )
        assert len(embed.description) <= 4096 and len(embed) <= 6000
        assert max(len(field.value) for field in embed.fields) == 1002 <= 1024
        thread = f"{'W' * 32} - {coOpTexts.request_title(region)}"
        assert len(thread) <= 100
    for make in (coOpSystem.panel_view, coOpSystem.unclaim_view):
        wires.check({"components": make().to_components()})
    for said in (
        coOpTexts.claimed(2**64 - 1),
        coOpTexts.already_claimed(2**64 - 1),
        coOpTexts.sent("https://discord.com/channels/" + "/".join(["9" * 20] * 3)),
        coOpTexts.NO_ROLE,
        coOpSystem.not_set_up(),
        coOpSystem.no_channel(),
    ):
        assert len(said) <= 2000


def test_help_reads_the_store():
    import inspect

    source = inspect.getsource(help_page)
    assert "coOpStore.server(pool" in source
    assert '"/Co-Op"' not in source


async def test_setting_co_op_up_needs_manage_messages_as_setup_did(pool):
    panel, it = await settings(pool)
    without = admin(pool, it.guild)
    without.permissions = discord.Permissions(manage_guild=True)
    needs = (
        f"{NO} You need the **Manage Messages** permission to set up co-op requests."
    )
    assert told(await pick(panel, 0, CHANNEL, without)) == [needs]
    assert panel.draft == {}
    for number, chosen in enumerate((CHANNEL, NA, EU, ASIA, SAR), 0):
        await pick(panel, number, chosen, admin(pool, it.guild))
    without = admin(pool, it.guild)
    without.permissions = discord.Permissions(manage_guild=True)
    await use(panel, control(panel, "Turn On"), without)
    assert told(without) == [needs] and await row(pool) is None


async def test_turning_off_needs_no_manage_messages_as_disable_did(pool):
    await store.create(pool)
    await enable(pool)
    panel, _ = await settings(pool)
    without = answering(admin(pool, panel.guild))
    without.permissions = discord.Permissions(manage_guild=True)
    await use(panel, control(panel, "Turn Off"), without)
    assert await row(pool) is None


class Http:
    """Answers the bot's own requests (send, fetch, edit, thread) from the wire's messages, as Discord would."""

    def __init__(self, wire):
        self.wire, self.calls, self.threads = wire, [], {}

    async def request(self, route, **more):
        payload, parts = more.get("json"), route.url.split("/")
        self.calls.append((route.method, route.path))
        await asyncio.sleep(0)
        if route.path == "/channels/{channel_id}/messages":
            wires.check(payload)
            return {**self.wire.store(None, payload), "channel_id": parts[-2]}
        if route.path == "/channels/{channel_id}/messages/{message_id}/threads":
            thread = {
                "id": parts[-2],
                "guild_id": str(wires.GUILD),
                "parent_id": str(wires.CHANNEL),
                "owner_id": str(wires.BOT),
                "type": 11,
                "name": payload["name"],
                "message_count": 0,
                "member_count": 1,
                "thread_metadata": {
                    "archived": False,
                    "auto_archive_duration": payload["auto_archive_duration"],
                    "archive_timestamp": "2024-01-02T00:00:00+00:00",
                    "locked": False,
                },
            }
            self.threads[int(parts[-2])] = thread
            return thread
        if route.path == "/channels/{channel_id}":
            return self.threads[int(parts[-1])]
        key = int(parts[-1])
        if route.method == "GET":
            return self.wire.messages[key]
        if route.method == "DELETE":
            return self.wire.messages.pop(key)
        wires.check(payload)
        self.edits = getattr(self, "edits", 0) + 1
        stamp = f"2024-01-02T00:00:{self.edits:02}+00:00"
        return self.wire.store(key, {**payload, "edited_timestamp": stamp}, True)


def said_privately(wire, token):
    """Gives the texts sent privately through one interaction."""
    return [
        (payload.get("data") or payload)["content"]
        for (_, _, payload), url in zip(wire.requests, wire.urls)
        if token in url.split("/")
        and ((payload.get("data") or payload).get("flags") or 0) & wires.EPHEMERAL
        and (payload.get("data") or payload).get("content")
    ]


async def quiet():
    """Waits until every press and form discord.py is handling has run to its end."""
    me = asyncio.current_task()

    def working():
        """Gives the tasks still handling something, leaving out the 15 minute timers of private buttons."""
        tasks = asyncio.all_tasks() - {me}
        return [task for task in tasks if "timeout_task" not in repr(task.get_coro())]

    while working():
        await asyncio.wait(working(), timeout=5)


async def test_the_whole_flow_through_discord_py_from_a_panel_posted_before(
    pool, monkeypatch
):
    """A member requests, helpers claim at once, one unclaims, the member closes, all as real interactions."""
    from utils import persistent

    await store.create(pool)
    wire = wires.Wire(monkeypatch)
    wire.client.pool = pool
    http = Http(wire)
    monkeypatch.setattr(wire.client.http, "request", http.request)
    monkeypatch.setattr(coOpSystem, "world_level", AsyncMock(return_value=7))
    for make in persistent.views:
        if "CoOp" in getattr(make, "__module__", ""):
            wire.client.add_view(make())
    helper = wires.LOW_ROLE
    await store.enable(pool, wires.GUILD, wires.CHANNEL, helper, helper, helper, 4)
    await store.save_uid(pool, wires.AMY, "800000001")

    def press(custom_id, message, who, roles=()):
        data = {"custom_id": custom_id, "component_type": 2}
        payload = wire.payload(3, data, who, message)
        payload["member"] = wires.member(who, roles)
        wire.state.parse_interaction_create(payload)
        return payload["token"]

    old_button = {"type": 2, "style": 1, "label": "North America", "custom_id": "x"}
    row = {"type": 1, "components": [{**old_button, "custom_id": "eusystem"}]}
    panel = int(wire.store(None, {"content": "old panel", "components": [row]})["id"])
    await store.stick_panel(pool, wires.CHANNEL, panel)

    press("eusystem", panel, wires.AMY)
    await quiet()
    modal = wire.modal()
    assert modal["title"] == "Request Co-op Help - EU"
    assert all(row["type"] == 18 for row in modal["components"])
    level = modal["components"][1]["component"]
    assert level["type"] == wires.MENU and level["required"] is True
    picked = [one["value"] for one in level["options"] if one.get("default")]
    assert [
        (row["label"], row["component"].get("value")) for row in modal["components"]
    ] == [
        ("Your UID", "800000001"),
        ("Your World Level", None),
        ("Number of Runs", None),
        ("Your Help Request", None),
    ]
    assert picked == ["7"]
    token = await wire.submit(panel, "800000001", "7", "3", "W" * 1000)
    await quiet()
    assert said_privately(wire, token)[-1].startswith(
        f"{YES} Your co-op request was sent. [View it]("
    )
    assert panel not in wire.messages
    (request_id,) = http.threads
    posted = wire.messages[request_id]
    assert posted["content"].endswith(f"is requesting co-op help** - <@&{helper}>")
    assert http.threads[request_id]["name"] == "u7 - EU Region Co-op Request"
    ids = [
        one["custom_id"]
        for one in wires.flat(posted["components"])
        if "custom_id" in one
    ]
    assert ids == ["accepthelpsystem", "closehelpsystem", "copyrawuidsystem"]
    new_panel = await pool.fetchval("SELECT message_id FROM coop_panels")
    assert wire.messages[new_panel]["content"] == "old panel" and new_panel != panel

    tokens = [
        press("accepthelpsystem", request_id, who, [helper])
        for who in (wires.BEN, 11, wires.BEN)
    ]
    outsider = press("accepthelpsystem", request_id, 12)
    own = press("accepthelpsystem", request_id, wires.AMY, [helper])
    await quiet()
    description = wire.messages[request_id]["embeds"][0]["description"]
    assert description.startswith(
        f"{YES} *Claimed by <@11>* \n{YES} *Claimed by <@{wires.BEN}>* \n### EU"
    )
    claimed = f"{YES} Request claimed. Coordinate in <#{request_id}>."
    assert [said_privately(wire, token)[-1] for token in tokens] == [
        claimed,
        claimed,
        coOpTexts.already_claimed(request_id),
    ]
    assert said_privately(wire, outsider) == [coOpTexts.NO_ROLE]
    assert said_privately(wire, own) == [coOpTexts.OWN_REQUEST]
    thread_posts = [
        payload["content"]
        for payload in wire.messages.values()
        if payload["content"].endswith("claimed this request.")
    ]
    assert sorted(thread_posts) == sorted(
        f"<@{who}> claimed this request." for who in (wires.BEN, 11)
    )

    reply = next(
        key for key, payload in wire.messages.items() if payload["content"] == claimed
    )
    unclaims = [press("unclaimsystem", reply, wires.BEN) for _ in range(2)]
    await quiet()
    description = wire.messages[request_id]["embeds"][0]["description"]
    assert description.startswith(f"{YES} *Claimed by <@11>* \n### EU")
    assert wire.messages[reply]["content"] == f"{YES} Request unclaimed."
    assert wire.messages[reply]["components"] == [] and len(unclaims) == 2

    copied = press("copyrawuidsystem", request_id, 12)
    refused = press("closehelpsystem", request_id, 12)
    await quiet()
    assert said_privately(wire, copied) == ["800000001"]
    assert said_privately(wire, refused) == [coOpTexts.NOT_REQUESTER]
    for _ in range(2):
        press("closehelpsystem", request_id, wires.AMY)
    late = press("accepthelpsystem", request_id, 13, [helper])
    await quiet()
    closed = wire.messages[request_id]
    assert closed["content"] == (
        f"{YES} <@{wires.AMY}> no longer needs co-op help. "
        "<:resolved:1364813186028797984>"
    )
    (button,) = wires.flat(closed["components"])[1:]
    assert (button["label"], button["disabled"]) == ("Request Closed", True)
    assert closed["embeds"][0]["description"].startswith(f"{YES} *Claimed by <@11>*")
    assert said_privately(wire, late) == [coOpTexts.ALREADY_CLOSED]
    edits = [call for call in http.calls if call[0] == "PATCH"]
    assert len(edits) == 4
    for view in list(wire.state._view_store._synced_message_views.values()):
        view.stop()
