import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord.ext import commands
from discord.ui import Button, TextDisplay

from commands.CoOp import coOpCelestial, coOpSettings
from commands.CoOp import coOpStore as store
from commands.CoOp import coOpSystem, coOpTexts, coOpWuwaJinhsi, reputationStore
from commands.Help import help as help_page
from shared.Utility import designer, panels
from tests.pressing import AMY, BEN, control
from tests.pressing import press as pressing
from tests.pressing import typed, use
from utils import replies
from utils.replies import CANCELLED, NO, NOT_YOURS, YES

GUILD, CHANNEL, OTHER_CHANNEL, MEMBER = 10, 20, 21, 50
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


def interaction(pool, guild=GUILD, roles=()):
    found = MagicMock()
    found.client.pool = pool
    found.user.id = MEMBER
    found.user.name = "fischl"
    found.user.mention = f"<@{MEMBER}>"
    found.user.roles = [role(role_id) for role_id in roles]
    found.guild.id = guild
    found.guild.name = "Teyvat"
    found.guild.get_role = role
    found.guild.fetch_channel = AsyncMock()
    found.channel.id = CHANNEL
    found.channel.send = AsyncMock()
    found.channel.fetch_message = AsyncMock()
    found.response.send_message = AsyncMock()
    found.response.send_modal = AsyncMock()
    found.response.edit_message = AsyncMock()
    found.response.is_done = MagicMock(return_value=False)
    found.message.edit = AsyncMock()
    return found


def answer(found):
    call = found.response.send_message.await_args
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


async def test_buttons_keep_their_ids():
    ids = lambda view: [(item.custom_id, item.label) for item in view.children]
    assert ids(coOpSystem.CoOpButtonViewSystem()) == [
        ("nasystem", "NA"),
        ("eusystem", "EU"),
        ("asiasystem", "Asia"),
        ("sarsystem", "SAR"),
    ]
    labels = ["Claim", "Close Request", "Copy UID"]
    for view, ending in (
        (coOpSystem.CoOpView(), "system"),
        (coOpCelestial.CoOpView(), "celestial"),
        (coOpWuwaJinhsi.CoOpViewWuwa(), "wuwa"),
    ):
        assert ids(view) == list(
            zip([f"{name}{ending}" for name in ("accepthelp", "closehelp")], labels)
        ) + [(f"copyrawuid{ending}", "Copy UID")]
    for view, custom_id in (
        (coOpSystem.UnClaimButton(), "unclaimsystem"),
        (coOpCelestial.UnClaimButton(), "unclaimcelestial"),
        (coOpWuwaJinhsi.UnClaimButtonWuwa(), "unclaimwuwa"),
    ):
        assert ids(view) == [(custom_id, "Unclaim")]
    for view, custom_id in (
        (coOpSystem.CoOpViewResolved(), "closehelpsystem"),
        (coOpCelestial.CoOpViewResolved(), "closehelpcelestial"),
        (coOpWuwaJinhsi.CoOpViewResolved(), "closehelpwuwa"),
    ):
        assert ids(view) == [(custom_id, "Request Closed")]
    assert ids(coOpCelestial.CoOpButtonView()) == [
        ("nacoopcelestial", "NA"),
        ("eucoopcelestial", "EU"),
        ("asiacoopcelestial", "Asia"),
        ("sarcoopcelestial", "SAR"),
        ("repsystemcoopcelestial", "What Are Rep Points?"),
    ]
    assert ids(coOpWuwaJinhsi.CoOpButtonViewWuwa()) == [
        ("nacoopwuwa", "NA"),
        ("eucoopwuwa", "EU"),
        ("asiacoopwuwa", "Asia"),
        ("seacoopwuwa", "SEA"),
        ("hmtcoopwuwa", "HMT"),
        ("repsystemcoopwuwa", "What Are Rep Points?"),
    ]


async def test_request_forms_read_the_same():
    system, celestial = coOpSystem.CoOpHelpModal(), coOpCelestial.CoOpHelpModal()
    wuwa = coOpWuwaJinhsi.CoOpHelpModalWuwa()
    words = lambda modal: [(item.label, item.placeholder) for item in modal.children]
    assert system.title == celestial.title == wuwa.title == "Request Co-op Help"
    assert (
        words(system)
        == words(celestial)
        == [
            ("Your UID", "Your in-game UID"),
            ("Your World Level", "Your World Level, 0 to 9"),
            ("Number of Runs", "How many runs you need, 1 to 99"),
            ("Your Help Request", "What do you need help with?"),
        ]
    )
    assert words(wuwa) == [
        ("Your UID", "Your in-game UID"),
        ("Your Union Level", "Your Union Level, 1 to 80"),
        ("Your Help Request", "What do you need help with?"),
    ]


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
    "## Co-op\nMembers press their region on a request panel, and their request "
    "is posted for that region's helpers to claim."
)
NO_PANELS = "**Sticky Panels**\nNone. Send a panel with `/co-op panel`."
REP_OFF = ["**Reputation**\nTurned off", "[Manage Reputation]"]


def lines(status, channel, *roles):
    """Gives the co-op panel's lines down to the helper roles."""
    found = [INTRO, f"**Status**\nTurned {status}"]
    found += ["[Turn Off]" if status == "on" else "[Turn On]"]
    found += [f"**Request Channel**\n{channel}", "<Select a channel>"]
    for region, role in zip(("NA", "EU", "Asia", "SAR"), roles):
        found += [f"**{region} Helper Role**\n{role}", "<Select a role>"]
    return found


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
    assert look(panel) == lines("off", *not_set) + [NO_PANELS] + REP_OFF
    assert defaults(panel) == [[]] * 5

    pressed = admin(pool, it.guild)
    await use(panel, control(panel, "Turn On"), pressed)
    assert told(pressed) == [
        f"{NO} Select the request channel and all four helper roles first."
    ]
    assert await row(pool) is None

    for number, chosen in enumerate((CHANNEL, NA, EU, ASIA), 0):
        assert told(await pick(panel, number, chosen, admin(pool, it.guild))) == []
    assert look(panel)[:11] == lines("off", "<#20>", "<@&1>", "<@&2>", "<@&3>")
    assert look(panel)[11] == "**SAR Helper Role**\nNot set"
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
    assert look(panel)[:13] == lines("on", "<#20>", "<@&1>", "<@&2>", "<@&3>", "<@&4>")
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
        "**Sticky Panels**\n<#21>",
        "**Reputation**\nTurned on, up to 5 rep points at once, 1 role reward",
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
    assert look(panel)[3 + 2 * number].endswith(f"\n{shown}")

    found = interaction(pool)
    found.guild.get_role = it.guild.get_role
    posted = found.client.get_channel.return_value
    posted.send = AsyncMock()
    posted.send.return_value.create_thread = AsyncMock()
    region = ("NA", "NA", "EU", "Asia", "SAR")[number]
    modal = coOpSystem.CoOpHelpModal(title=f"Request Co-op Help - {region}")
    modal.uid._value = modal.wl._value = modal.runs._value = modal.request._value = ""
    await modal.on_submit(found)
    found.client.get_channel.assert_called_once_with(expected[0])
    role = expected[max(number, 1)]
    assert posted.send.await_args.kwargs["content"].endswith(f" - <@&{role}>")


async def test_a_changed_role_is_the_one_that_may_claim(pool):
    await store.create(pool)
    await enable(pool)
    panel, it = await settings(pool)
    await pick(panel, 2, 70, admin(pool, it.guild))
    found = request(pool, GUILD, [EU])
    await coOpSystem.CoOpView().accepthelpsystem.callback(found)
    assert answer(found)[0] == coOpTexts.NO_ROLE
    found = request(pool, GUILD, [70])
    await coOpSystem.CoOpView().accepthelpsystem.callback(found)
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
    assert look(panel)[:13] == lines(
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
    assert look(panel)[:13] == lines("on", "<#20>", "<@&1>", "<@&2>", "<@&3>", "<@&4>")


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
    assert look(panel)[:14] == lines("off", *not_set) + ["**Sticky Panels**\n<#21>"]

    found = interaction(pool)
    await coOpSystem.CoOpButtonViewSystem().na.callback(found)
    assert answer(found) == (coOpSystem.not_set_up(), True)


async def test_the_panel_names_the_reputation_settings_and_opens_them(pool):
    panel, it = await settings(pool)
    await reputationStore.enable(pool, GUILD, 1)
    await panel.refresh()
    assert look(panel)[-2] == (
        "**Reputation**\nTurned on, up to 1 rep point at once, 0 role rewards"
    )
    pressed = admin(pool, it.guild)
    await use(panel, control(panel, "Manage Reputation"), pressed)
    opened = pressed.followup.send.await_args.kwargs
    assert isinstance(opened["view"], coOpSettings.ReputationPanel)
    assert opened["ephemeral"] is True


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
    assert isinstance(sent["view"], coOpSystem.CoOpButtonViewSystem)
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
    found = interaction(pool)
    channel = MagicMock()
    channel.send = AsyncMock()
    channel.send.return_value.jump_url = "https://jump"
    channel.send.return_value.create_thread = AsyncMock()
    found.client.get_channel.return_value = channel
    panel = found.channel.fetch_message.return_value
    panel.delete = AsyncMock()
    panel.content, panel.embeds = "panel", [discord.Embed(title="old")]
    found.channel.send.return_value.id = 200

    modal = coOpSystem.CoOpHelpModal(title=f"Request Co-op Help - {label}")
    modal.uid._value, modal.wl._value = " 800000001 ", "8"
    modal.runs._value, modal.request._value = "2", "boss"
    await modal.on_submit(found)

    found.client.get_channel.assert_called_once_with(CHANNEL)
    sent = channel.send.await_args.kwargs
    assert sent["content"].endswith(
        f" <@{MEMBER}> is requesting co-op help** - <@&{helper}>"
    )
    embed = sent["embed"]
    assert embed.colour.value == colour
    assert embed.description == (
        f"### {label} Region Co-op Request\n"
        "-# - Coordinate with each other in the **thread** below.\n"
        "-# - Press **Claim** if you are going to help.\n"
        "-# - If you made this request and no longer need help, press "
        "**Close Request**."
    )
    assert [(field.name, field.value) for field in embed.fields] == [
        ("UID", ">  800000001 "),
        ("World Level", "> WL8"),
        ("Runs", "> 2 runs"),
        ("Request", "> boss"),
    ]
    assert isinstance(sent["view"], coOpSystem.CoOpView)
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
    assert again.args == ("panel",) and again.kwargs["embed"].title == "old"
    assert await pool.fetchval("SELECT message_id FROM coop_panels") == 200


async def test_request_with_a_lost_panel_forgets_it(cog, pool):
    await enable(pool)
    await store.stick_panel(pool, CHANNEL, 100)
    found = interaction(pool)
    channel = found.client.get_channel.return_value
    channel.send = AsyncMock()
    channel.send.return_value.create_thread = AsyncMock()
    found.channel.fetch_message.side_effect = discord.NotFound(
        MagicMock(status=404), "gone"
    )
    modal = coOpSystem.CoOpHelpModal(title="Request Co-op Help - NA")
    modal.uid._value = modal.wl._value = modal.runs._value = modal.request._value = ""
    await modal.on_submit(found)
    found.channel.send.assert_not_awaited()
    assert await pool.fetchval("SELECT count(*) FROM coop_panels") == 0
    assert await pool.fetchval("SELECT count(*) FROM coop_uids") == 0


async def test_request_without_a_channel_says_so(cog, pool):
    await enable(pool)
    found = interaction(pool)
    found.client.get_channel.return_value = None
    modal = coOpSystem.CoOpHelpModal(title="Request Co-op Help - NA")
    modal.uid._value = ""
    await modal.on_submit(found)
    assert answer(found) == (
        f"{NO} The co-op channel no longer exists. An admin can select a new one "
        "with `/co-op settings`.",
        True,
    )


async def test_region_button_opens_the_form_with_the_saved_uid(cog, pool, monkeypatch):
    view = coOpSystem.CoOpButtonViewSystem()
    found = interaction(pool)
    await view.eu.callback(found)
    assert answer(found) == (
        f"{NO} Co-op isn't set up in this server yet. An admin can turn it on with "
        "`/co-op settings`.",
        True,
    )
    found.response.send_modal.assert_not_awaited()

    await enable(pool)
    enka = MagicMock()
    enka.load_lang = AsyncMock()
    enka.fetch_user = AsyncMock()
    enka.fetch_user.return_value.player.worldLevel = 8
    monkeypatch.setattr(coOpSystem, "Enka", lambda: enka)
    await store.save_uid(pool, MEMBER, "800000001")
    found = interaction(pool)
    await view.eu.callback(found)
    modal = found.response.send_modal.await_args.args[0]
    assert modal.title == "Request Co-op Help - EU"
    assert (modal.uid.default, modal.wl.default) == ("800000001", "8")
    enka.fetch_user.assert_awaited_once_with(800000001)

    await store.save_uid(pool, MEMBER, "my uid")
    found = interaction(pool)
    await view.sar.callback(found)
    modal = found.response.send_modal.await_args.args[0]
    assert modal.title == "Request Co-op Help - SAR"
    assert (modal.uid.default, modal.wl.default) == ("", "")


async def test_celestial_keeps_uids_in_the_same_place(pool, monkeypatch):
    await store.create(pool)
    await store.save_uid(pool, MEMBER, "x")
    found = interaction(pool)
    assert await coOpCelestial.CoOpButtonView().fetch_uid_and_wl(found) == (None, None)


def request(pool, guild, roles, region="EU"):
    found = interaction(pool, guild, roles)
    found.message.id = 300
    found.message.content = "**hi <@99> is requesting for co-op** - <@&2>"
    found.message.embeds = [
        discord.Embed(description=f"### {region} Region Co-op Request\n-# - x")
    ]
    found.guild.fetch_channel.return_value.send = AsyncMock()
    return found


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
    ],
)
async def test_claim_needs_the_region_role(cog, pool, guild, roles, region, claimed):
    await enable(pool, guild)
    found = request(pool, guild, roles, region)
    await coOpSystem.CoOpView().accepthelpsystem.callback(found)
    if claimed:
        found.guild.fetch_channel.return_value.send.assert_awaited_once_with(
            f"<@{MEMBER}> claimed this request."
        )
        assert answer(found) == (f"{YES} Request claimed. Coordinate in <#300>.", True)
        assert found.message.edit.await_args.kwargs["embed"].description.startswith(
            f"<:yes:1036811164891480194> *Claimed by <@{MEMBER}>* \n### "
        )
    else:
        assert answer(found) == (
            f"{NO} You need this region's co-op helper role to claim this request. "
            "You can still help in the thread.",
            True,
        )
        found.message.edit.assert_not_awaited()


SYSTEM = (coOpSystem, coOpSystem.CoOpView, coOpSystem.UnClaimButton, "system")
CELESTIAL = (coOpCelestial, coOpCelestial.CoOpView, coOpCelestial.UnClaimButton)
WUWA = (coOpWuwaJinhsi, coOpWuwaJinhsi.CoOpViewWuwa, coOpWuwaJinhsi.UnClaimButtonWuwa)
GAMES = [SYSTEM, CELESTIAL + ("celestial",), WUWA + ("wuwa",)]
HELPERS = {"system": EU, "celestial": 1324388110469042240, "wuwa": 1243801705666183271}


@pytest.mark.parametrize("module, view, unclaim, name", GAMES)
async def test_claim_replies_are_the_same_everywhere(pool, module, view, unclaim, name):
    await store.create(pool)
    await enable(pool)
    claim = getattr(view(), f"accepthelp{name}").callback

    found = request(pool, GUILD, [HELPERS[name]])
    found.message.content = f"**hi <@{MEMBER}> is requesting co-op help** - <@&2>"
    await claim(found)
    assert answer(found) == (f"{NO} You can't claim your own request.", True)

    found = request(pool, GUILD, [])
    await claim(found)
    text = (
        f"{NO} You need this region's co-op helper role to claim this request. "
        "You can still help in the thread."
    )
    if name != "system":
        text += " You can get the helper roles in <id:customize>."
    assert answer(found) == (text, True)

    found = request(pool, GUILD, [HELPERS[name]])
    await claim(found)
    assert answer(found) == (f"{YES} Request claimed. Coordinate in <#300>.", True)
    assert "300`" not in answer(found)[0]
    claimed = found.message.edit.await_args.kwargs["embed"]
    assert claimed.description.startswith(f"{YES} *Claimed by <@{MEMBER}>* \n### EU")

    found.message.embeds = [claimed]
    await claim(found)
    assert answer(found) == (
        "You already claimed this request in <#300>. Press **Unclaim** if you can "
        "no longer help.",
        True,
    )

    full = request(pool, GUILD, [HELPERS[name]])
    full.message.embeds[0].description = "Claimed by " * 3 + "### EU"
    await claim(full)
    assert answer(full) == (
        f"{NO} Three helpers have already claimed this request.",
        True,
    )


@pytest.mark.parametrize("module, view, unclaim, name", GAMES)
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
async def test_unclaim_works_on_new_and_old_replies(
    pool, module, view, unclaim, name, reply, line
):
    press_unclaim = getattr(unclaim(), f"unclaim{name}").callback
    found = interaction(pool)
    found.message.content = reply
    posted = found.channel.fetch_message.return_value
    posted.edit = AsyncMock()
    posted.embeds = [discord.Embed(description=f"{line}### EU Region Co-op Request")]
    found.guild.fetch_channel.return_value.send = AsyncMock()
    await press_unclaim(found)
    found.channel.fetch_message.assert_awaited_once_with(300)
    assert posted.edit.await_args.kwargs["embed"].description == (
        "### EU Region Co-op Request"
    )
    found.guild.fetch_channel.return_value.send.assert_awaited_once_with(
        f"<@{MEMBER}> unclaimed this request."
    )
    assert answer(found) == (f"{YES} Request unclaimed.", True)

    found.response.send_message.reset_mock()
    posted.embeds = [discord.Embed(description="### EU Region Co-op Request")]
    await press_unclaim(found)
    assert answer(found) == (f"{NO} You haven't claimed this request.", True)


@pytest.mark.parametrize("module, view, unclaim, name", GAMES)
@pytest.mark.parametrize(
    "asking", ["is requesting co-op help", "is requesting for co-op"]
)
async def test_close_and_copy_read_the_same(pool, module, view, unclaim, name, asking):
    found = request(pool, GUILD, [])
    found.message.content = f"**<:yae_hi:1> <@{MEMBER}> {asking}** - <@&2>"
    found.user.guild_permissions.administrator = False
    await view().closehelp.callback(found)
    closed = found.response.edit_message.await_args.kwargs
    assert closed["content"] == (
        f"{YES} <@{MEMBER}> no longer needs co-op help. "
        "<:resolved:1364813186028797984>"
    )
    assert closed["view"].children[0].label == "Request Closed"

    found = request(pool, GUILD, [])
    found.user.guild_permissions.administrator = False
    await view().closehelp.callback(found)
    assert answer(found) == (
        f"{NO} Only the member who made this request or an admin can close it.",
        True,
    )

    found = request(pool, GUILD, [])
    found.message.embeds[0].add_field(name="UID", value="> 800000001")
    await view().copyrawuid.callback(found)
    assert answer(found) == ("800000001", True)
    found.message.embeds[0].set_field_at(0, name="UID", value="> none")
    await view().copyrawuid.callback(found)
    assert answer(found) == (f"{NO} This request has no UID to copy.", True)


def test_panels_and_rep_points_read_the_same():
    guild, channel = MagicMock(id=5), MagicMock()
    guild.name, channel.name = "Teyvat", "co-op"
    genshin = coOpCelestial.panel(guild, channel)
    wuwa = coOpWuwaJinhsi.panel(guild, channel)
    assert genshin.title == "Welcome to Genshin Impact co-op! 🎉"
    assert wuwa.title == "Welcome to Wuthering Waves co-op! 🎉"
    assert wuwa.description == (
        "### Select a region below to request co-op help.\n\n"
        "- Say `thanks @member` in your thread to give one "
        "<a:cuteblossom:1180277907277492326> rep point per help request.\n"
        "- *Tired of the pings? Remove your co-op helper role [here]"
        "(https://discord.com/channels/1197491630807199834/1197491632841429029).*"
    )
    first, last = wuwa.description.split("- *Tired")[0], "- *Tired of the pings?"
    assert genshin.description.startswith(first) and last in genshin.description
    assert "25+ rep points" in genshin.description
    assert genshin.footer.text == wuwa.footer.text == "Teyvat • #co-op"
    assert coOpTexts.rep_info().description == (
        "### After someone helps you in co-op, thank them with a "
        "<a:cuteblossom:1180277907277492326> rep point.\n\n"
        "- Use `-giverep @member 1` or say `thanks @member` in your thread.\n"
        "- Give **one** rep point per help request.\n"
        "- Use `-rep` to see your rep points."
    )


async def test_wuwa_request_names_the_union_level_and_pings_the_claim_role(pool):
    found = interaction(pool, roles=[1243801803032760320])
    channel = found.client.get_channel.return_value
    channel.send = AsyncMock()
    channel.send.return_value.jump_url = "https://jump"
    channel.send.return_value.create_thread = AsyncMock()
    plain = MagicMock(author=found.client.user, embeds=[])
    plain.delete = AsyncMock()
    old = MagicMock(author=found.client.user)
    old.embeds = [discord.Embed(title="Welcome to Wuthering Waves co-op! 🎉")]
    old.delete = AsyncMock()

    async def history(limit):
        for past in (plain, old):
            yield past

    found.channel.history = history
    found.channel.name = "co-op"
    modal = coOpWuwaJinhsi.CoOpHelpModalWuwa(title="Request Co-op Help - SEA")
    for name, value in (("uid", "8001"), ("wl", "40"), ("request", "boss")):
        setattr(modal, name, MagicMock(__str__=lambda self, value=value: value))
    await modal.on_submit(found)
    sent = channel.send.await_args.kwargs
    assert sent["content"].endswith(
        "is requesting co-op help** - <@&1243801803032760320>"
    )
    assert [(field.name, field.value) for field in sent["embed"].fields] == [
        ("UID", "> 8001"),
        ("Union Level", "> UL40"),
        ("Request", "> boss"),
    ]
    assert answer(found) == (
        f"{YES} Your co-op request was sent. [View it](https://jump).",
        True,
    )
    plain.delete.assert_not_awaited()
    old.delete.assert_awaited_once()
    assert found.channel.send.await_args.kwargs["embed"].title == old.embeds[0].title

    claim = request(pool, GUILD, [1243801803032760320], "SEA")
    await coOpWuwaJinhsi.CoOpViewWuwa().accepthelpwuwa.callback(claim)
    assert answer(claim) == (f"{YES} Request claimed. Coordinate in <#300>.", True)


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
