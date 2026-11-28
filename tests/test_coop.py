from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from commands.CoOp import coOpCelestial
from commands.CoOp import coOpStore as store
from commands.CoOp import coOpSystem, coOpTexts, coOpWuwaJinhsi
from commands.Help import help as help_page
from utils import replies
from utils.replies import NO, YES

GUILD, CHANNEL, MEMBER = 10, 20, 50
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


def press(found, yes=True):
    """Makes the member press Confirm or Cancel as soon as they are asked."""
    found.pressed = MagicMock()
    found.pressed.response.edit_message = AsyncMock()

    async def asked(text=None, **more):
        if isinstance(more.get("view"), replies.Confirm):
            found.question = text
            found.button = more["view"].yes.label
            await more["view"].settle(found.pressed, yes)

    found.response.send_message = AsyncMock(side_effect=asked)
    return found


def edited(found):
    return found.pressed.response.edit_message.await_args.kwargs


def answer(found):
    call = found.response.send_message.await_args
    said = call.kwargs.get("embed") or call.kwargs.get("content") or call.args[0]
    return said, call.kwargs.get("ephemeral", False)


async def enable(pool, guild=GUILD):
    return await store.enable(pool, guild, CHANNEL, NA, EU, ASIA, SAR)


async def setup(cog, found):
    await coOpSystem.CoOp.coop_setup.callback(
        cog, found, role(CHANNEL), role(NA), role(EU), role(ASIA), role(SAR)
    )


def test_commands_look_the_same():
    assert coOpSystem.CoOp.__cog_group_name__ == "co-op"
    commands = {
        "disable": "Turn off co-op requests in this server",
        "panel": "Send a co-op request panel to this channel",
        "setup": "Set up co-op requests in this server",
        "reputation": "Turn on, edit, or turn off reputation in this server",
    }
    found = {
        command.name: command.description
        for command in coOpSystem.CoOp.__cog_app_commands__
    }
    assert found == commands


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


async def test_setup_saves_once_and_disable_forgets(cog, pool):
    found = interaction(pool)
    await setup(cog, found)
    assert answer(found) == (
        f"{YES} Co-op is on. Requests will be posted in <@&{CHANNEL}>.\n"
        "Next, run `/co-op panel` in the channel where members should ask for help.",
        False,
    )
    assert tuple(await store.server(pool, GUILD))[1:] == (GUILD, CHANNEL, 1, 2, 3, 4)

    found = interaction(pool)
    await setup(cog, found)
    assert answer(found) == (
        f"{NO} Co-op is already on, with requests posted in <#{CHANNEL}>. To change "
        "the channel or roles, run `/co-op disable` and then `/co-op setup` again.",
        True,
    )

    found = press(interaction(pool), yes=False)
    await coOpSystem.CoOp.coop_disable.callback(cog, found)
    assert edited(found) == {"content": "Cancelled, nothing was changed.", "view": None}
    assert await store.server(pool, GUILD) is not None

    found = press(interaction(pool))
    await coOpSystem.CoOp.coop_disable.callback(cog, found)
    assert (found.question, found.button) == (
        "⚠️ Turn off co-op in this server? This deletes the saved co-op channel "
        f"(<#{CHANNEL}>) and the four helper roles. Panels already posted will stop "
        "taking requests.",
        "Turn Off Co-op",
    )
    assert edited(found) == {
        "content": f"{YES} Co-op is off in this server. Run `/co-op setup` to turn "
        "it on again.",
        "view": None,
    }
    assert await store.server(pool, GUILD) is None
    found = interaction(pool)
    await coOpSystem.CoOp.coop_disable.callback(cog, found)
    assert answer(found) == (f"{NO} Co-op is already off in this server.", True)


@pytest.mark.parametrize("name", ["disable", "panel", "setup", "reputation"])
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


async def test_panel_reply_and_embed_options(cog, pool):
    found = interaction(pool)
    await coOpSystem.CoOp.coop_panel.callback(cog, found, True, title="Co-op")
    assert answer(found) == (
        f"{YES} Co-op panel sent. It will stay the last message in this channel. "
        "Wrong channel? Delete the panel and run `/co-op panel` in the right one.",
        True,
    )
    assert found.channel.send.await_args.kwargs["embed"].timestamp is None
    found = interaction(pool)
    await coOpSystem.CoOp.coop_panel.callback(
        cog, found, False, description="x", footer_time=False
    )
    assert answer(found)[0].startswith(f"{YES} Co-op panel sent. Wrong channel?")
    assert found.channel.send.await_args.kwargs["embed"].timestamp is None
    found = interaction(pool)
    await coOpSystem.CoOp.coop_panel.callback(cog, found, False, footer="x")
    assert answer(found) == (
        f"{NO} Give the panel a `title` or a `description` to use the other embed "
        "options.",
        True,
    )
    found.channel.send.assert_not_awaited()


async def test_sticky_panel_replaces_the_old_one(cog, pool):
    found = interaction(pool)
    found.channel.send.return_value.id = 100
    await coOpSystem.CoOp.coop_panel.callback(cog, found, True, message="hi")
    found.channel.fetch_message.assert_not_awaited()
    assert await pool.fetchval("SELECT message_id FROM coop_panels") == 100

    found = interaction(pool)
    found.channel.send.return_value.id = 101
    found.channel.fetch_message.side_effect = discord.NotFound(
        MagicMock(status=404), "gone"
    )
    await coOpSystem.CoOp.coop_panel.callback(cog, found, True)
    found.channel.fetch_message.assert_awaited_once_with(100)
    assert [tuple(row) for row in await pool.fetch("SELECT * FROM coop_panels")] == [
        (CHANNEL, 101)
    ]

    found = interaction(pool)
    found.channel.send.return_value.id = 102
    await coOpSystem.CoOp.coop_panel.callback(cog, found, False)
    assert await pool.fetchval("SELECT message_id FROM coop_panels") == 101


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
        f"{NO} The co-op channel no longer exists. An admin can pick a new one by "
        "running `/co-op disable` and then `/co-op setup`.",
        True,
    )


async def test_region_button_opens_the_form_with_the_saved_uid(cog, pool, monkeypatch):
    view = coOpSystem.CoOpButtonViewSystem()
    found = interaction(pool)
    await view.eu.callback(found)
    assert answer(found) == (
        f"{NO} Co-op isn't set up in this server yet. An admin can turn it on with "
        "`/co-op setup`.",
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
