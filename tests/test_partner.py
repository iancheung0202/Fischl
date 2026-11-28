import asyncio
import re
from unittest.mock import AsyncMock, MagicMock, patch

import discord
import pytest

from commands.Partnership import partnershipSystem as partner
from utils import replies

GUILD, MEMBER, BOT = 77, 42, 999
LOG, PANEL, REQUESTS = 1, 2, 3
INVITES = {
    "good": (
        200,
        {
            "guild": {"id": "900", "name": "Good", "icon": "abc"},
            "approximate_member_count": 55,
            "expires_at": None,
        },
    ),
    "short": (200, {"guild": {"id": "901", "name": "Short"}, "expires_at": "2030"}),
    "known": (200, {"guild": {"id": "111", "name": "Known"}, "expires_at": None}),
    "gone": (404, {"message": "Unknown Invite"}),
}


def channel(channel_id):
    found = MagicMock()
    found.id = channel_id
    found.mention = f"<#{channel_id}>"
    found.sent = []
    found.messages = {}

    async def send(content=None, **options):
        message = MagicMock()
        message.id = 1000 + len(found.sent)
        message.jump_url = f"jump/{message.id}"
        message.edit = AsyncMock()
        message.delete = AsyncMock()
        found.messages[message.id] = message
        found.sent.append((content, options))
        return message

    async def fetch_message(message_id):
        if message_id not in found.messages:
            raise discord.NotFound(MagicMock(status=404, reason="gone"), "gone")
        return found.messages[message_id]

    found.send = send
    found.fetch_message = fetch_message
    return found


def thread(thread_id, server_id):
    found = MagicMock()
    found.mention = f"<#{thread_id}>"
    found.jump_url = f"jump/{thread_id}"
    found.send = AsyncMock()
    found.add_user = AsyncMock()
    first = MagicMock()
    first.author.id = BOT
    first.edit = AsyncMock()
    embed = discord.Embed(title="New Partnership Request")
    embed.add_field(name="Server ID", value=str(server_id))
    first.embeds = [embed]
    found.first = first

    async def history(**options):
        yield first

    found.history = history
    return found


@pytest.fixture
def server(firebase):
    """A server with its three channels, one open thread and a fake Discord invite API."""
    channels = {number: channel(number) for number in (LOG, PANEL, REQUESTS)}
    requests = channels[REQUESTS]
    requests.threads = [thread(500, "111")]

    async def archived_threads():
        yield thread(501, "222")

    requests.archived_threads = archived_threads
    requests.create_thread = AsyncMock(return_value=thread(600, "900"))
    bot = MagicMock()
    bot.user.id = BOT
    bot.get_channel = channels.get

    async def fetch_invite(code, **params):
        fetch_invite.asked.append((code, params))
        return INVITES.get(code, INVITES["gone"])

    async def confirm(asker, question, label="Confirm"):
        found.asked.append((question, label))
        return found.press if found.agree else None

    fetch_invite.asked = []
    with patch.object(partner, "fetch_invite", fetch_invite), patch.object(
        partner, "SlashCommand", lambda name: f"/{name}"
    ), patch.object(partner, "confirm", confirm):
        found = MagicMock()
        found.bot, found.channels, found.firebase = bot, channels, firebase
        found.asked, found.agree, found.press = [], True, MagicMock()
        found.press.response.defer = AsyncMock()
        found.press.edit_original_response = AsyncMock()
        found.cog = partner.Partner(bot)
        found.invites = fetch_invite.asked
        yield found


def interaction(server, member=MEMBER):
    found = MagicMock()
    found.client = server.bot
    found.guild.id = GUILD
    found.guild.get_channel = server.channels.get
    found.user.id = member
    found.user.mention = f"<@{member}>"
    found.user.display_avatar.url = "https://cdn/avatar.png"
    found.channel = server.channels[LOG]
    found.response.send_message = AsyncMock()
    found.response.send_modal = AsyncMock()
    found.response.is_done = MagicMock(return_value=False)

    async def defer(**options):
        found.response.is_done.return_value = True

    found.response.defer = AsyncMock(side_effect=defer)
    found.followup.send = AsyncMock()
    found.edit_original_response = AsyncMock()
    return found


def pressed(server):
    """Gives what the bot wrote over its confirm question after the button press."""
    server.press.response.defer.assert_awaited()
    return server.press.edit_original_response.await_args.kwargs


def said(found):
    """Gives what the bot answered, and whether only the member saw it."""
    call = found.response.send_message.await_args or found.followup.send.await_args
    return call.args[0] if call.args else call.kwargs["embed"], call.kwargs.get(
        "ephemeral", False
    )


def run(server, name, *args, member=MEMBER):
    found = interaction(server, member)
    command = getattr(partner.Partner, name).callback
    return found, command(server.cog, found, *args)


async def setup(server, cooldown="0m", manager=None):
    def mentionable(found_id):
        found = MagicMock()
        found.id = found_id
        found.mention = f"<@&{found_id}>"
        return found

    found, call = run(
        server,
        "partner_setup",
        server.channels[LOG],
        mentionable(71),
        server.channels[REQUESTS],
        server.channels[PANEL],
        manager and mentionable(manager),
        cooldown,
    )
    await call
    return found


async def group(server, name="Genshin", **options):
    found = interaction(server)
    await partner.Partner.partner_add_group.callback(server.cog, found, name, **options)
    return found


def add(server, name, invite, category="Genshin"):
    server.firebase(f"Partner/partners/{GUILD}").push(
        {"name": name, "invite": invite, "category": category}
    )


async def test_commands_and_button_keep_their_names():
    commands = {command.name for command in partner.Partner.__cog_app_commands__}
    assert partner.Partner.__cog_group_name__ == "partner"
    assert commands == {
        "status",
        "invite",
        "create",
        "blacklist",
        "unblacklist",
        "edit-panel",
        "disable",
        "send-panel",
        "update-panel",
        "add-group",
        "edit-group",
        "remove-group",
        "setup",
        "mass-add-partner",
        "add-partner",
        "remove-partner",
    }
    button = partner.PartnerRequestButton()
    assert (button.label, button.custom_id) == (
        "Request Partnership",
        "partner_request",
    )
    assert partner.PartnerRequestButtonView().timeout is None


@pytest.mark.parametrize(
    "name, permissions",
    [
        ("partner_invite", set()),
        ("partner_status", {"manage_webhooks", "manage_channels"}),
        ("add_partner", {"manage_webhooks", "manage_channels", "manage_messages"}),
    ],
)
def test_who_may_use_a_command(name, permissions):
    checks = getattr(partner.Partner, name).checks
    found = set()
    for check in checks:
        found |= set(check.__closure__[0].cell_contents)
    assert found == permissions


async def test_a_command_error_is_logged_and_never_shown(server, caplog):
    found = interaction(server)
    found.command.qualified_name = "partner status"
    await server.cog.cog_app_command_error(found, RuntimeError("secret detail"))
    assert said(found) == (replies.WENT_WRONG, True)
    assert "/partner status failed" in caplog.text and "secret detail" in caplog.text


async def test_a_missing_permission_or_cooldown_is_named(server):
    found = interaction(server)
    missing = discord.app_commands.MissingPermissions(["manage_webhooks"])
    await server.cog.cog_app_command_error(found, missing)
    assert said(found) == (
        f"{partner.NO} You need the **Manage Webhooks** permission to use this.",
        True,
    )
    found = interaction(server)
    found.response.is_done.return_value = True
    await server.cog.cog_app_command_error(found, RuntimeError("late"))
    found.followup.send.assert_awaited_once_with(replies.WENT_WRONG, ephemeral=True)


async def test_setup_saves_settings_and_posts_three_messages(server):
    found = await setup(server, "3d12h45m", manager=72)
    assert server.firebase(f"Partner/config/{GUILD}").get() == {
        "log_channel": LOG,
        "partner_role": 71,
        "request_channel": REQUESTS,
        "panel_channel": PANEL,
        "user_cooldown": 3 * 86400 + 12 * 3600 + 45 * 60,
        "partner_manager_role_id": "72",
        "enabled": True,
    }
    embed, ephemeral = said(found)
    assert embed.title == "Partnership System Set Up"
    assert embed.description == (
        "The panel is in <#2> and requests open threads in <#3>.\n\n"
        "**Next Steps**\n"
        "1. Create a group with /partner add-group. Partners only show on the panel when they are in a group.\n"
        "2. Add partners with /partner add-partner and remove them with /partner remove-partner.\n"
        "3. Open a partnership thread yourself with /partner create."
    )
    assert [field.name for field in embed.fields] == [
        "Log Channel",
        "Request Channel",
        "Panel Channel",
        "Partner Role",
        "Partner Manager Role",
        "Request Cooldown",
    ]
    assert not ephemeral
    assert [field.value for field in embed.fields] == [
        "<#1>",
        "<#3>",
        "<#2>",
        "<@&71>",
        "<@&72>",
        "3 days, 12 hours, 45 minutes",
    ]
    assert server.firebase(f"Partner/panels/{GUILD}").get() == {
        "message_id": 1000,
        "channel_id": PANEL,
    }
    panel = server.channels[PANEL].sent[0][1]
    assert [embed.title for embed in panel["embeds"]] == [
        "Server Partner List",
        "Instructions",
    ]
    assert panel["view"].children[0].custom_id == "partner_request"
    guide = server.channels[REQUESTS].sent[0][1]["embed"]
    assert guide.title == "How to Request a Partnership"
    assert [field.name for field in guide.fields] == [
        "For Server Representatives",
        "For Staff",
    ]
    assert "on [the panel](jump/1000) in <#2>." in guide.fields[0].value
    assert guide.footer.text == "You can delete or replace this message."
    (note,) = server.channels[LOG].sent
    assert note[1]["embed"].description == (
        "📝 Partnership actions will be logged in this channel."
    )
    found.followup.send.assert_not_awaited()


async def test_setup_says_which_channels_to_check_when_it_cannot_post(server, caplog):
    server.channels[PANEL].send = AsyncMock(side_effect=RuntimeError("secret detail"))
    found = await setup(server)
    assert server.firebase(f"Partner/config/{GUILD}/enabled").get() is True
    found.followup.send.assert_awaited_once_with(
        f"{partner.NO} Your settings were saved, but I couldn't post in every channel. "
        "Check that I can send messages and embed links in <#2>, <#1> and <#3>, "
        "then run /partner setup again.",
        ephemeral=True,
    )
    assert "secret detail" in caplog.text


@pytest.mark.parametrize(
    "cooldown, pretty", [("0m", "None"), ("", "None"), ("1h", "1 hour")]
)
async def test_setup_cooldown_wording(server, cooldown, pretty):
    found = await setup(server, cooldown)
    assert said(found)[0].fields[-1].value == pretty
    assert said(found)[0].fields[-2].value == "None"
    assert (
        server.firebase(f"Partner/config/{GUILD}").get()["partner_manager_role_id"]
        == ""
    )


async def test_setup_refuses_a_bad_cooldown(server):
    found = await setup(server, "soon")
    assert said(found) == (
        f"{partner.NO} I can't read that cooldown. Write it like `3d12h45m`, `5h` or `30m`.",
        True,
    )
    assert server.firebase(f"Partner/config/{GUILD}").get() is None


async def test_groups_need_a_plain_new_name(server):
    await setup(server)
    assert said(await group(server, "two words")) == (partner.BAD_NAME, True)
    assert said(await group(server, "Red", color="red")) == (partner.BAD_COLOR, True)
    assert server.firebase(f"Partner/categories/{GUILD}").get() is None
    found = await group(server)
    assert said(found) == (
        f"{partner.YES} Group `Genshin` created. Add partners to it with /partner add-partner.",
        True,
    )
    saved = server.firebase(f"Partner/categories/{GUILD}/Genshin").get()
    assert {**saved, "created_at": 0} == {
        "title": "Genshin",
        "color": "#5865F2",
        "prefix": "-",
        "suffix": "",
        "created_at": 0,
    }
    assert said(await group(server, "genshin")) == (partner.NAME_TAKEN, True)
    log = server.channels[LOG].sent[-1][1]["embed"]
    assert log.title == "Group Created"
    assert [field.value for field in log.fields] == [
        "Genshin",
        "Genshin",
        "#5865F2",
        "-",
        "None",
        "None",
    ]


async def test_panel_lists_partners_by_letter(server):
    await setup(server)
    server.firebase(f"Partner/categories/{GUILD}/Genshin").set(
        {"title": "Genshin Servers", "color": "#ff0000", "prefix": ">", "suffix": "<"}
    )
    server.firebase(f"Partner/categories/{GUILD}/Empty").set({"title": "Empty"})
    add(server, "beta", "bbb")
    add(server, "Alpha", "aaa")
    add(server, "Botty", "123456")
    add(server, "Elsewhere", "eee", "Other")
    header, listed, footer = await partner._build_panel_embeds(GUILD)
    assert (listed.title, listed.color.value) == ("Genshin Servers", 0xFF0000)
    assert [(field.name, field.value) for field in listed.fields] == [
        (
            "A - Z",
            "> [Alpha](https://discord.gg/aaa) <\n> [beta](https://discord.gg/bbb) <\n"
            "> [Botty](https://discord.com/oauth2/authorize?client_id=123456) <",
        )
    ]
    assert (
        header.description
        == "Use /partner edit-panel and choose `Header` to edit this embed."
    )
    assert (
        footer.description
        == "Use /partner edit-panel and choose `Footer` to edit this embed."
    )
    assert footer.footer.text == "⚡ Panel automatically updated • Powered by Fischl"


async def test_long_groups_split_into_fields_embeds_and_messages(server):
    await setup(server)
    server.firebase(f"Partner/categories/{GUILD}/Genshin").set({"title": "G"})
    for number in range(260):
        add(
            server, f"{chr(65 + number % 26)}{'n' * 40}{number}", "c" * 30 + str(number)
        )
    embeds = await partner._build_panel_embeds(GUILD)
    fields = [field for embed in embeds[1:-1] for field in embed.fields]
    assert all(len(field.value) <= 1024 for field in fields)
    assert sum(field.value.count("\n") + 1 for field in fields) == 260
    assert fields[0].name.startswith("A - ") and fields[-1].name.endswith(" - Z")
    assert all(len(embed.fields) <= 25 for embed in embeds)
    messages = partner._group_embeds_by_message_limit(embeds)
    assert len(messages) > 1
    assert [embed for message in messages for embed in message] == embeds
    assert all(
        len(message) == 1
        or sum(partner._calculate_embed_size(embed) for embed in message) <= 6000
        for message in messages
    )

    found, call = run(server, "partner_send_panel")
    await call
    panel = server.firebase(f"Partner/panels/{GUILD}").get()
    assert len(panel["message_ids"]) == len(messages)
    views = [options["view"] for _, options in server.channels[PANEL].sent[1:]]
    assert [view is not None for view in views] == [False] * (len(messages) - 1) + [
        True
    ]
    assert said(found) == (
        f"{partner.YES} Panel sent to <#2> ({len(messages)} messages). "
        "Panels sent before this one no longer update.",
        True,
    )


async def test_send_panel_needs_setup_a_channel_and_hides_errors(server, caplog):
    found, call = run(server, "partner_send_panel")
    await call
    assert said(found) == (partner.not_set_up(), True)
    await setup(server)
    panel = server.channels[PANEL]
    panel.send = AsyncMock(side_effect=RuntimeError("secret detail"))
    found, call = run(server, "partner_send_panel")
    await call
    assert said(found) == (
        f"{partner.NO} I couldn't send the panel. Check that I can send messages and "
        "embed links in <#2>, and that every color and image link in your groups is valid.",
        True,
    )
    assert "secret detail" in caplog.text
    del server.channels[PANEL]
    found, call = run(server, "partner_send_panel")
    await call
    assert said(found) == (
        f"{partner.NO} The panel channel no longer exists. Pick a new one with /partner setup.",
        True,
    )


async def test_update_edits_in_place_sends_what_is_missing_and_deletes_extras(server):
    await setup(server)
    panel = server.channels[PANEL]
    extra = await panel.send()
    server.firebase(f"Partner/panels/{GUILD}").set(
        {"message_ids": [1000, extra.id, 5], "channel_id": PANEL}
    )
    assert await partner._update_panel(GUILD, server.bot) == (
        f"{partner.YES} Panel updated (1 message)."
    )
    panel.messages[1000].edit.assert_awaited_once()
    extra.delete.assert_awaited_once()
    assert server.firebase(f"Partner/panels/{GUILD}/message_ids").get() == [1000]

    del panel.messages[1000]
    await partner._update_panel(GUILD, server.bot)
    assert server.firebase(f"Partner/panels/{GUILD}/message_ids").get() == [1002]


async def test_update_needs_setup_and_a_panel(server):
    found, call = run(server, "partner_update_panel")
    await call
    assert said(found) == (
        f"{partner.NO} The partnership system isn't set up in this server yet. "
        "An admin can turn it on with /partner setup.",
        True,
    )
    assert await partner._update_panel(GUILD, server.bot) is None
    await setup(server)
    found, call = run(server, "partner_update_panel")
    await call
    assert said(found) == (f"{partner.YES} Panel updated (1 message).", True)
    server.firebase(f"Partner/panels/{GUILD}").delete()
    found, call = run(server, "partner_update_panel")
    await call
    assert said(found) == (
        f"{partner.NO} There is no panel yet. Send one with /partner send-panel.",
        True,
    )


async def test_a_failed_panel_update_is_logged_and_never_shown(server, caplog):
    await setup(server)
    await group(server)
    add(server, "Alpha", "aaa")
    add(server, "Beta", "bbb")
    server.firebase(f"Partner/categories/{GUILD}/Genshin/color").set("secret detail")
    failure = (
        f"{partner.NO} I couldn't update the panel. Check that I can send messages and "
        "embed links in <#2>, and that every color and image link in your groups is "
        "valid, then use /partner update-panel."
    )
    assert await partner._update_panel(GUILD, server.bot) == failure
    assert not partner.updated(failure) and partner.trouble(failure) == f"\n{failure}"
    assert "secret detail" in caplog.text
    assert "Partnership panel update failed in server 77" in caplog.text
    found, call = run(server, "partner_update_panel")
    await call
    assert said(found) == (failure, True)
    found, call = run(server, "remove_partner", "Alpha")
    await call
    assert said(found) == (
        f"{partner.YES} **Alpha** was removed from the partners.\n{failure}",
        True,
    )


async def test_update_says_when_the_panel_channel_is_gone(server):
    await setup(server)
    del server.channels[PANEL]
    found, call = run(server, "partner_update_panel")
    await call
    assert said(found) == (
        f"{partner.NO} The panel's channel no longer exists. "
        "Send a new panel with /partner send-panel.",
        True,
    )


async def test_add_partner_checks_the_invite(server):
    await setup(server)
    await group(server)
    found, call = run(
        server, "add_partner", "Nope", "https://discord.gg/good", "Missing"
    )
    await call
    assert said(found) == (
        f"{partner.NO} That group doesn't exist. Pick one from the list, "
        "or create it with /partner add-group.",
        True,
    )
    found, call = run(
        server, "add_partner", "Gone", "https://discord.gg/gone", "Genshin"
    )
    await call
    assert said(found) == (partner.BAD_INVITE, True)
    found, call = run(
        server, "add_partner", "Short", "https://discord.gg/short", "Genshin"
    )
    await call
    assert said(found) == (
        f"{partner.NO} That invite link expires. Use one that never expires.",
        True,
    )
    assert server.firebase(f"Partner/partners/{GUILD}").get() is None

    rep = MagicMock()
    rep.add_roles = AsyncMock()
    found, call = run(
        server, "add_partner", "Good", "https://discord.gg/good", "Genshin", rep
    )
    await call
    assert said(found) == (
        f"{partner.YES} Partner server added to the group `Genshin`.",
        True,
    )
    rep.add_roles.assert_awaited_once()
    (saved,) = server.firebase(f"Partner/partners/{GUILD}").get().values()
    assert {**saved, "created_at": 0} == {
        "name": "Good",
        "invite": "good",
        "member_count": 55,
        "staff_id": MEMBER,
        "created_at": 0,
        "category": "Genshin",
    }
    assert server.invites[-1] == (
        "good",
        {"with_counts": "true", "with_expiration": "true"},
    )
    log = server.channels[LOG].sent[-1][1]["embed"]
    assert log.title == "Partner Added"
    assert [field.name for field in log.fields] == [
        "Server Name",
        "Invite Code",
        "Group",
        "Member Count",
    ]
    assert server.channels[PANEL].messages[1000].edit.await_count == 1


async def test_add_partner_takes_a_bot_id_without_asking_discord(server):
    await setup(server)
    await group(server)
    found, call = run(server, "add_partner", "Botty", "123456", "Genshin")
    await call
    assert said(found) == (
        f"{partner.YES} Bot partner added to the group `Genshin`.",
        True,
    )
    (saved,) = server.firebase(f"Partner/partners/{GUILD}").get().values()
    assert (saved["invite"], saved["member_count"]) == ("123456", "N/A")
    assert server.invites == []
    assert server.channels[LOG].sent[-1][1]["embed"].title == "Bot Partner Added"


async def test_add_partner_stops_when_the_role_cannot_be_given(server):
    await setup(server)
    await group(server)
    rep = MagicMock()
    rep.mention = "<@9>"
    rep.add_roles = AsyncMock(side_effect=RuntimeError)
    found, call = run(
        server, "add_partner", "Good", "https://discord.gg/good", "Genshin", rep
    )
    await call
    assert said(found) == (
        f"{partner.NO} I couldn't give <@9> the partner role. Check that they are in "
        "this server and that the role still exists below my highest role.",
        True,
    )
    assert server.firebase(f"Partner/partners/{GUILD}").get() is None


async def test_mass_add_reads_links_and_reports_bad_lines(server):
    await setup(server)
    await group(server)
    lines = [
        "[Alpha](https://discord.gg/aaa)",
        "",
        "nonsense",
        "- [Beta](https://discord.com/invite/bbb/x)",
        "[Gamma](https://example.com/ccc/)",
        "[Empty](discord.gg/)",
    ] + ["bad"] * 5
    found, call = run(server, "partner_mass_add", "Genshin", "\n".join(lines))
    await call
    saved = server.firebase(f"Partner/partners/{GUILD}").get().values()
    assert [(one["name"], one["invite"], one["member_count"]) for one in saved] == [
        ("Alpha", "aaa", 0),
        ("Beta", "bbb", 0),
        ("Gamma", "ccc", 0),
    ]
    assert said(found)[0] == (
        f"{partner.YES} Added 3 partners to the group `Genshin`.\n\n**Skipped Lines**\n"
        "Line 3 isn't written as `[Server Name](invite link)`.\n"
        "Line 6 has no invite link.\n"
        "Line 7 isn't written as `[Server Name](invite link)`.\n"
        "Line 8 isn't written as `[Server Name](invite link)`.\n"
        "Line 9 isn't written as `[Server Name](invite link)`.\n"
        "and 2 more."
    )
    log = server.channels[LOG].sent[-1][1]["embed"]
    assert log.title == "Partners Mass Added"
    assert [(field.name, field.value) for field in log.fields] == [
        ("Group", "Genshin"),
        ("Added", "3"),
        ("Skipped Lines", "7"),
    ]


async def test_mass_add_hides_why_a_line_could_not_be_saved(server, caplog):
    await setup(server)
    await group(server)
    found, call = run(server, "partner_mass_add", "Missing", "x")
    await call
    assert said(found) == (partner.no_group(), True)
    found, call = run(server, "partner_mass_add", "Genshin", "[Alpha](discord.gg/a)")
    real = partner.ref

    def broken(name, guild_id, failures=["secret detail"]):
        if name == "partners" and failures:
            raise RuntimeError(failures.pop())
        return real(name, guild_id)

    with patch.object(partner, "ref", broken):
        await call
    assert said(found) == (
        f"{partner.NO} Added 0 partners to the group `Genshin`.\n\n"
        "**Skipped Lines**\nLine 1 couldn't be saved.",
        True,
    )
    assert "secret detail" in caplog.text


async def test_remove_partner_by_name_or_invite(server):
    await setup(server)
    add(server, "Alpha", "aaa")
    add(server, "Beta", "bbb")
    for args, answer in (
        ((), "Give the partner's name or its invite link."),
        (
            ("nobody",),
            "I couldn't find that partner. Check its name or invite link on the panel.",
        ),
        (
            ("alpha", "https://discord.gg/zzz"),
            "That name and invite link don't belong to the same partner. Give just one of them.",
        ),
    ):
        found, call = run(server, "remove_partner", *args)
        await call
        assert said(found) == (f"{partner.NO} {answer}", True)
    found, call = run(server, "remove_partner", "ALPHA")
    await call
    found, call = run(server, "remove_partner", None, "https://discord.gg/bbb")
    await call
    assert said(found) == (
        f"{partner.YES} **Beta** was removed from the partners.",
        True,
    )
    assert server.firebase(f"Partner/partners/{GUILD}").get() is None
    log = server.channels[LOG].sent[-1][1]["embed"]
    assert [(field.name, field.value) for field in log.fields] == [
        ("Server Name", "Beta"),
        ("Invite Code", "bbb"),
    ]


async def test_remove_group_takes_its_partners_with_it(server):
    await setup(server)
    await group(server)
    add(server, "Alpha", "aaa")
    add(server, "Other", "ooo", "HSR")
    found, call = run(server, "partner_remove_group", "Missing")
    await call
    assert said(found) == (partner.no_group(), True)
    assert server.asked == []
    found, call = run(server, "partner_remove_group", "Genshin")
    await call
    assert server.asked == [
        (
            "Delete the group `Genshin` and its 1 partner? This can't be undone.",
            "Delete Group",
        )
    ]
    assert pressed(server) == {
        "content": f"{partner.YES} Group `Genshin` and its 1 partner were deleted.",
        "view": None,
    }
    found.response.send_message.assert_not_awaited()
    assert server.firebase(f"Partner/categories/{GUILD}").get() is None
    (left,) = server.firebase(f"Partner/partners/{GUILD}").get().values()
    assert left["name"] == "Other"
    log = server.channels[LOG].sent[-1][1]["embed"]
    assert log.title == "Group Removed"


async def test_remove_group_deletes_nothing_until_confirmed(server):
    await setup(server)
    await group(server)
    add(server, "Alpha", "aaa")
    add(server, "Beta", "bbb")
    before = server.firebase("Partner").get()
    logged = len(server.channels[LOG].sent)
    server.agree = False
    found, call = run(server, "partner_remove_group", "Genshin")
    await call
    assert server.asked[0][0].startswith(
        "Delete the group `Genshin` and its 2 partners?"
    )
    assert server.firebase("Partner").get() == before
    assert len(server.channels[LOG].sent) == logged
    server.press.edit_original_response.assert_not_awaited()


async def press(server, name, *args, button="yes"):
    """Runs a command with the real confirm step and presses one of its buttons."""
    asker, clicker = interaction(server), interaction(server)
    clicker.response.edit_message = AsyncMock()
    clicker.edit_original_response = AsyncMock()
    with patch.object(partner, "confirm", replies.confirm):
        command = getattr(partner.Partner, name).callback
        task = asyncio.create_task(command(server.cog, asker, *args))
        while not asker.response.send_message.await_args:
            await asyncio.sleep(0)
        question = asker.response.send_message.await_args
        view = question.kwargs["view"]
        await getattr(view, button).callback(clicker)
        await task
    return question, view, clicker


async def test_remove_group_asks_with_real_buttons(server):
    await setup(server)
    await group(server)
    add(server, "Alpha", "aaa")
    question, view, clicker = await press(
        server, "partner_remove_group", "Genshin", button="no"
    )
    assert question.args[0] == (
        "⚠️ Delete the group `Genshin` and its 1 partner? This can't be undone."
    )
    assert question.kwargs["ephemeral"] is True
    assert [item.label for item in view.children] == ["Delete Group", "Cancel"]
    assert clicker.response.edit_message.await_args.kwargs == {
        "content": "Cancelled, nothing was changed.",
        "view": None,
    }
    assert server.firebase(f"Partner/categories/{GUILD}/Genshin").get()
    other = interaction(server, member=5)
    assert not await view.interaction_check(other)
    assert said(other) == (replies.NOT_YOURS, True)

    _, _, clicker = await press(server, "partner_remove_group", "Genshin")
    clicker.response.defer.assert_awaited_once_with()
    assert clicker.edit_original_response.await_args.kwargs == {
        "content": f"{partner.YES} Group `Genshin` and its 1 partner were deleted.",
        "view": None,
    }
    assert server.firebase(f"Partner/categories/{GUILD}").get() is None


async def edit(server, command, name, **typed):
    found, call = run(server, command, name)
    await call
    modal = found.response.send_modal.await_args.args[0]
    for field, value in typed.items():
        getattr(modal, field)._value = value
    answer = interaction(server)
    await modal.on_submit(answer)
    return modal, answer


async def test_edit_group_renames_it_and_moves_its_partners(server):
    await setup(server)
    await group(server)
    add(server, "Alpha", "aaa")
    found, call = run(server, "partner_edit_group", "Missing")
    await call
    assert said(found) == (partner.no_group(), True)

    typed = dict(title_input="", color="#00ff01", thumbnail="")
    modal, answer = await edit(
        server,
        "partner_edit_group",
        "Genshin",
        name_input="a b",
        prefix_suffix="",
        **typed,
    )
    assert modal.title == "Edit Partner Group"
    assert [(item.label, item.default) for item in modal.children] == [
        ("Group Name", "Genshin"),
        ("Title Shown on the Panel", "Genshin"),
        ("Color (hex code)", "#5865F2"),
        ("Text Before and After Each Partner", "-"),
        ("Thumbnail URL", ""),
    ]
    assert all(len(item.label) <= 45 for item in modal.children)
    assert said(answer) == (partner.BAD_NAME, True)
    _, answer = await edit(
        server, "partner_edit_group", "Genshin", **{**typed, "color": "red"}
    )
    assert said(answer) == (partner.BAD_COLOR, True)
    await group(server, "HSR")
    _, answer = await edit(
        server, "partner_edit_group", "Genshin", name_input="hsr", **typed
    )
    assert said(answer) == (partner.NAME_TAKEN, True)
    server.firebase(f"Partner/categories/{GUILD}/HSR").delete()
    assert server.firebase(f"Partner/categories/{GUILD}/Genshin/color").get() == (
        "#5865F2"
    )

    _, answer = await edit(
        server,
        "partner_edit_group",
        "Genshin",
        name_input="GI",
        prefix_suffix=" > , < , x",
        **typed,
    )
    assert said(answer) == (f"{partner.YES} Group `GI` updated.", True)
    assert server.firebase(f"Partner/categories/{GUILD}").get() == {
        "GI": {"title": "GI", "color": "#00ff01", "prefix": ">", "suffix": "< , x"}
    }
    (moved,) = server.firebase(f"Partner/partners/{GUILD}").get().values()
    assert moved["category"] == "GI"


async def test_edit_group_keeps_a_suffix_only_group_and_an_empty_color(server):
    await setup(server)
    server.firebase(f"Partner/categories/{GUILD}/Genshin").set(
        {"title": "G", "color": "#ff0000", "prefix": "", "suffix": "<"}
    )
    modal, answer = await edit(server, "partner_edit_group", "Genshin", color="")
    assert modal.prefix_suffix.default == ", <"
    assert said(answer) == (f"{partner.YES} Group `Genshin` updated.", True)
    assert server.firebase(f"Partner/categories/{GUILD}/Genshin").get() == {
        "title": "G",
        "color": "#5865F2",
        "prefix": "",
        "suffix": "<",
    }


async def test_edits_without_a_panel_do_not_answer_none(server):
    await setup(server)
    await group(server)
    server.firebase(f"Partner/panels/{GUILD}").delete()
    _, answer = await edit(server, "partner_edit_group", "Genshin", title_input="G")
    assert said(answer) == (f"{partner.YES} Group `Genshin` updated.", True)
    _, answer = await edit(server, "partner_edit_panel", "footer", title_input="Hi")
    assert said(answer) == (f"{partner.YES} Footer saved.", True)
    assert server.channels[LOG].sent[-1][1]["embed"].title == "Panel Edited (Footer)"


async def test_edit_panel_saves_only_what_changed(server):
    await setup(server)
    typed = dict(
        title_input="Partners", description=" hi ", color="", thumbnail="", image=""
    )
    modal, answer = await edit(server, "partner_edit_panel", "header", **typed)
    assert modal.title == "Edit Header Embed"
    assert [item.label for item in modal.children] == [
        "Title",
        "Description",
        "Color (hex code)",
        "Thumbnail URL",
        "Image URL",
    ]
    assert [item.placeholder for item in modal.children] == [
        "The embed's title",
        "The embed's text",
        "A hex code starting with #",
        "Link to a small image for the corner",
        "Link to a large image for the bottom",
    ]
    assert said(answer) == (f"{partner.YES} Header saved.", True)
    assert server.firebase(f"Partner/config/{GUILD}/embed/header").get() == {
        "title": "Partners",
        "description": "hi",
        "color": "#5865F2",
    }
    log = server.channels[LOG].sent[-1][1]["embed"]
    assert log.title == "Panel Edited (Header)"
    assert [field.name for field in log.fields] == ["title", "description", "color"]

    modal, answer = await edit(server, "partner_edit_panel", "header", **typed)
    assert modal.title_input.default == "Partners"
    assert said(answer) == (f"{partner.NO} You didn't change anything.", True)
    _, answer = await edit(
        server, "partner_edit_panel", "header", **{**typed, "color": "red"}
    )
    assert said(answer) == (partner.BAD_COLOR, True)
    assert (
        server.firebase(f"Partner/config/{GUILD}/embed/header/color").get() == "#5865F2"
    )


async def test_blacklist_adds_lists_and_removes(server):
    found, call = run(server, "partner_blacklist")
    await call
    assert said(found) == ("No servers are blacklisted.", True)
    found, call = run(server, "partner_blacklist", "https://discord.gg/gone")
    await call
    assert said(found) == (partner.BAD_INVITE, True)
    found, call = run(server, "partner_blacklist", "https://discord.gg/good")
    await call
    assert said(found) == (
        f"{partner.YES} **Good** is now blacklisted from partnerships.",
        True,
    )
    assert server.invites[-1] == ("good", {})
    found, call = run(server, "partner_blacklist")
    await call
    listed, private = said(found)
    assert (listed.title, private) == ("Blacklisted Servers", True)
    assert listed.description == (
        "These are server IDs. Remove one with /partner unblacklist.\n- `900`"
    )
    found, call = run(server, "partner_unblacklist", "900")
    await call
    assert said(found) == (
        f"{partner.YES} That server was removed from the blacklist.",
        True,
    )
    found, call = run(server, "partner_unblacklist", "900")
    await call
    assert said(found) == (
        f"{partner.NO} That server isn't on the blacklist. "
        "Use /partner blacklist to see the server IDs on it.",
        True,
    )


async def test_blacklist_without_a_server_name(server):
    with patch.dict(INVITES, {"nameless": (200, {"guild": {"id": "902"}})}):
        found, call = run(server, "partner_blacklist", "nameless")
        await call
    assert said(found) == (
        f"{partner.YES} That server is now blacklisted from partnerships.",
        True,
    )
    assert server.firebase(f"Partner/Blacklist/{GUILD}").get() == {"902": True}


@pytest.mark.parametrize("deferred", [False, True])
async def test_an_invite_that_cannot_be_checked_is_logged_and_never_shown(
    server, caplog, deferred
):
    await setup(server)
    await group(server)

    async def offline(code, **params):
        raise RuntimeError("secret detail")

    with patch.object(partner, "fetch_invite", offline):
        answers = [await request(server, "good")]
        for name, args in (
            ("partner_create", ("good",)),
            ("partner_blacklist", ("good",)),
            ("add_partner", ("Good", "good", "Genshin")),
        ):
            found, call = run(server, name, *args)
            found.response.is_done.return_value = deferred
            await call
            answers.append(found)
    assert [said(found) for found in answers] == [(partner.INVITE_UNCHECKED, True)] * 4
    assert caplog.text.count("Partnership invite check failed") == 4
    assert "secret detail" in caplog.text
    assert server.firebase(f"Partner/partners/{GUILD}").get() is None
    assert server.firebase(f"Partner/Blacklist/{GUILD}").get() is None
    server.channels[REQUESTS].create_thread.assert_not_awaited()


async def test_an_invite_to_no_server_is_refused(server):
    await setup(server)
    with patch.dict(INVITES, {"groupchat": (200, {"channel": {"id": "1"}})}):
        assert said(await request(server, "groupchat")) == (partner.BAD_INVITE, True)
        found, call = run(server, "partner_create", "groupchat")
        await call
        assert said(found) == (partner.BAD_INVITE, True)
        found, call = run(server, "partner_blacklist", "groupchat")
        await call
        assert said(found) == (partner.BAD_INVITE, True)
    server.channels[REQUESTS].create_thread.assert_not_awaited()


async def test_requests_need_setup_and_a_request_channel(server):
    assert said(await request(server, "good")) == (partner.not_set_up(), True)
    found, call = run(server, "partner_create", "good")
    await call
    assert said(found) == (partner.not_set_up(), True)
    await setup(server)
    requests = server.channels.pop(REQUESTS)
    gone = (
        f"{partner.NO} The request channel no longer exists. "
        "An admin can pick a new one with /partner setup."
    )
    assert said(await request(server, "good")) == (gone, True)
    found, call = run(server, "partner_create", "good")
    await call
    assert said(found) == (gone, True)
    requests.create_thread.assert_not_awaited()
    assert server.invites == []


async def request(server, link, member=MEMBER):
    modal = partner.PartnershipRequestModal()
    modal.invite_link._value = link
    found = interaction(server, member)
    await modal.on_submit(found)
    return found


async def test_request_opens_a_private_thread(server):
    await setup(server, "1h", manager=72)
    found = await request(server, "https://discord.gg/good")
    created = server.channels[REQUESTS].create_thread
    assert created.await_args.kwargs == {
        "name": "🟡 Good",
        "type": discord.ChannelType.private_thread,
    }
    opened = created.return_value
    opened.add_user.assert_awaited_once_with(found.user)
    first = opened.send.await_args.kwargs
    assert first["content"] == "<@&72> https://discord.gg/good"
    embed = first["embed"]
    assert (embed.title, embed.color.value) == ("New Partnership Request", 0xFEE75C)
    assert [(field.name, field.value) for field in embed.fields] == [
        ("Server ID", "900"),
        ("Server Name", "Good"),
        ("Members", "55"),
        ("Permanent Server Invite", f"{partner.YES} Yes"),
        ("Requester ID", str(MEMBER)),
        ("Requester Mention", f"<@{MEMBER}>"),
    ]
    assert embed.footer.text == "Status: 🟡 Pending"
    assert embed.thumbnail.url == "https://cdn.discordapp.com/icons/900/abc.png"
    assert embed.description == (
        "-# - Staff can use /partner status to update this thread and "
        "/partner add-partner to add the partner to the panel.\n"
        "-# - Anyone here can use /partner invite to invite other server "
        "representatives or staff to this thread."
    )
    assert said(found) == (f"{partner.YES} Your request is open in <#600>.", True)
    log = server.channels[LOG].sent[-1][1]
    assert log["embed"].title == "New Partnership Request (Good)"
    assert log["view"].children[0].url == "jump/600"
    assert log["view"].children[0].label == "Open Thread"

    with patch.object(partner, "soon", lambda seconds: f"in {round(seconds)}s"):
        again = await request(server, "https://discord.gg/good")
    assert said(again) == (
        f"{partner.NO} You can send another request in 3600s.",
        True,
    )
    again = await request(server, "https://discord.gg/good")
    assert re.fullmatch(
        rf"{partner.NO} You can send another request <t:\d+:R>\.", said(again)[0]
    )
    assert created.await_count == 1


async def test_request_refuses_bad_blacklisted_and_known_servers(server):
    await setup(server)
    assert said(await request(server, "gone")) == (partner.BAD_INVITE, True)
    server.firebase(f"Partner/Blacklist/{GUILD}/900").set(True)
    assert said(await request(server, "good")) == (
        f"{partner.NO} That server is blacklisted from partnerships here. "
        "If you think this is a mistake, ask the staff of this server.",
        True,
    )
    assert said(await request(server, "known")) == (
        f"{partner.NO} That server already has a partnership thread, <#500>.",
        True,
    )
    server.channels[REQUESTS].create_thread.assert_not_awaited()
    assert server.firebase(f"Partner/Cooldown/{GUILD}").get() is None


async def test_request_without_a_manager_role_or_icon(server):
    await setup(server)
    await request(server, "https://discord.gg/short")
    first = server.channels[REQUESTS].create_thread.return_value.send.await_args.kwargs
    assert first["content"] == " https://discord.gg/short"
    assert first["embed"].thumbnail.url == partner.NO_ICON
    assert first["embed"].fields[2].value == "Unknown"
    assert first["embed"].fields[3].value == f"{partner.NO} No"


async def test_staff_create_skips_the_blacklist(server):
    await setup(server)
    server.firebase(f"Partner/Blacklist/{GUILD}/900").set(True)
    found, call = run(server, "partner_create", "https://discord.gg/good")
    await call
    opened = server.channels[REQUESTS].create_thread.return_value
    opened.add_user.assert_not_awaited()
    first = opened.send.await_args.kwargs
    assert first["content"] == "https://discord.gg/good"
    assert first["embed"].title == "Partnership Thread (Started by Staff)"
    assert [field.name for field in first["embed"].fields][4:] == [
        "Staff ID",
        "Staff Mention",
    ]
    assert first["embed"].thumbnail.url is None
    assert server.invites[-1] == ("good", {"with_counts": "true"})
    assert said(found) == (
        f"{partner.YES} Thread created in <#600>. Use /partner invite there to "
        "invite the server's representatives.",
        True,
    )
    assert server.channels[LOG].sent[-1][1]["embed"].title == (
        "Partnership Thread Created by Staff (Good)"
    )

    found, call = run(server, "partner_create", "https://discord.gg/known")
    await call
    assert said(found) == (
        f"{partner.NO} That server already has a partnership thread, <#500>.",
        True,
    )


@pytest.mark.parametrize(
    "status, name, colour",
    [("accepted", "🟡 Good", 0x57F287), ("blacklisted", "🟢🔴 Good ", 0x000000)],
)
async def test_status_renames_the_thread_and_recolours_its_embed(
    server, status, name, colour
):
    await setup(server)
    found, call = run(server, "partner_status", status, "because")
    opened = thread(600, "900")
    found.channel = MagicMock(spec=discord.Thread)
    found.channel.name = name
    found.channel.history = opened.history
    found.channel.edit = AsyncMock()
    await call
    emoji = partner.STATUSES[status][0]
    found.channel.edit.assert_awaited_once_with(name=f"{emoji} Good")
    embed = opened.first.edit.await_args.kwargs["embed"]
    assert embed.color.value == colour
    assert (
        embed.footer.text == f"Status: {emoji} {status.capitalize()} | Reason: because"
    )
    assert said(found) == (
        f"{partner.YES} Status set to {emoji} {status.capitalize()}.",
        True,
    )
    assert (
        server.channels[LOG].sent[-1][1]["embed"].title
        == f"Partner Status Updated {emoji}"
    )


async def test_status_and_invite_only_work_in_threads(server):
    found, call = run(server, "partner_status", "accepted")
    await call
    assert said(found) == (f"{partner.NO} Use this inside a partnership thread.", True)
    found, call = run(server, "partner_invite", MagicMock())
    await call
    assert said(found) == (partner.THREAD_ONLY, True)


async def test_invite_adds_a_member_to_the_thread(server):
    guest = MagicMock()
    guest.mention = "<@9>"
    found, call = run(server, "partner_invite", guest)
    found.channel = MagicMock(spec=discord.Thread)
    found.channel.add_user = AsyncMock()
    await call
    found.channel.add_user.assert_awaited_once_with(guest)
    assert said(found) == (f"{partner.YES} <@9> was added to this thread.", True)

    found, call = run(server, "partner_invite", guest)
    found.channel = MagicMock(spec=discord.Thread)
    found.channel.add_user = AsyncMock(side_effect=RuntimeError)
    await call
    assert said(found) == (
        f"{partner.NO} I couldn't add <@9>. Check that they are in this server "
        "and that I can manage this thread.",
        True,
    )


async def test_disable_deletes_the_panel_and_all_settings(server):
    found, call = run(server, "partner_disable")
    await call
    assert said(found) == (partner.not_set_up(), True)
    assert server.asked == []
    await setup(server)
    await group(server)
    add(server, "Alpha", "aaa")
    server.firebase(f"Partner/Blacklist/{GUILD}/900").set(True)
    found, call = run(server, "partner_disable")
    await call
    assert server.asked == [
        (
            "Turn off the partnership system? This deletes the panel, the settings, "
            "1 group and 1 partner. Partnership threads and the blacklist are kept.",
            "Turn Off",
        )
    ]
    server.channels[PANEL].messages[1000].delete.assert_awaited_once()
    assert server.firebase("Partner").get() == {
        "Blacklist": {str(GUILD): {"900": True}}
    }
    assert pressed(server) == {
        "content": f"{partner.YES} The partnership system is turned off. The panel, "
        "the settings, 1 group and 1 partner were deleted.",
        "view": None,
    }
    found.response.send_message.assert_not_awaited()
    log = server.channels[LOG].sent[-1][1]["embed"]
    assert log.title == "Partnership System Turned Off"
    assert [(field.name, field.value) for field in log.fields] == [
        ("Deleted", "The panel, the settings, 1 group and 1 partner")
    ]


async def test_disable_deletes_nothing_until_confirmed(server):
    await setup(server)
    await group(server)
    add(server, "Alpha", "aaa")
    before = server.firebase("Partner").get()
    logged = len(server.channels[LOG].sent)
    server.agree = False
    _, call = run(server, "partner_disable")
    await call
    assert len(server.asked) == 1
    assert server.firebase("Partner").get() == before
    server.channels[PANEL].messages[1000].delete.assert_not_awaited()
    assert len(server.channels[LOG].sent) == logged


async def test_disable_asks_with_real_buttons(server):
    await setup(server)
    question, view, clicker = await press(server, "partner_disable", button="no")
    assert question.args[0] == (
        "⚠️ Turn off the partnership system? This deletes the panel, the settings, "
        "0 groups and 0 partners. Partnership threads and the blacklist are kept."
    )
    assert [item.label for item in view.children] == ["Turn Off", "Cancel"]
    assert server.firebase(f"Partner/config/{GUILD}").get()
    _, _, clicker = await press(server, "partner_disable")
    clicker.response.defer.assert_awaited_once_with()
    assert clicker.edit_original_response.await_args.kwargs["view"] is None
    assert server.firebase(f"Partner/config/{GUILD}").get() is None


async def test_what_discord_shows_fits_its_limits():
    for command in partner.Partner.__cog_app_commands__:
        assert len(command.description) <= 100, command.name
        assert command.description[0].isupper() and "⚠" not in command.description
        for option in command.parameters:
            assert len(option.description) <= 100, (command.name, option.name)
    for modal in (
        partner.PartnershipRequestModal(),
        partner.EditPanelModal("header", {}),
        partner.EditGroupModal("Genshin", {}),
    ):
        for item in modal.children:
            assert len(item.label) <= 45 and len(item.placeholder or "") <= 100


async def test_autocomplete_suggests_matching_groups(server):
    for name in ("Genshin", "HSR", "Hangouts"):
        server.firebase(f"Partner/categories/{GUILD}/{name}").set({"title": name})
    found = await partner.category_autocomplete(interaction(server), "h")
    assert [choice.value for choice in found] == ["Genshin", "HSR", "Hangouts"]
    found = await partner.category_autocomplete(interaction(server), "hs")
    assert [choice.value for choice in found] == ["HSR"]


async def test_firebase_changes_queue_each_server_they_touch(server):
    server.bot.loop = asyncio.get_running_loop()
    listener = partner.PartnershipFirebaseListener(server.bot)
    for path, data in (
        ("/", {"5": {}, "x": {}, "6": {}}),
        ("/", None),
        ("/7", {}),
        ("/8/abc/name", "new"),
    ):
        event = MagicMock()
        event.path, event.data = path, data
        listener.changed(event)
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    queued = []
    while not listener.update_queue.empty():
        queued.append(listener.update_queue.get_nowait())
    assert queued == [5, 6, 7, 8]


async def test_listener_updates_a_changed_server_once(server):
    listener = partner.PartnershipFirebaseListener(server.bot)
    listener._execute_panel_update = AsyncMock()
    for guild in (GUILD, 5, GUILD):
        listener.update_queue.put_nowait(guild)
    with patch.object(partner.asyncio, "wait_for", wraps=asyncio.wait_for) as wait_for:
        task = asyncio.create_task(listener._process_updates())
        while not listener._execute_panel_update.await_count == 2:
            await asyncio.sleep(0.05)
        task.cancel()
    assert wait_for.call_args.kwargs == {"timeout": 2.0}
    assert [call.args for call in listener._execute_panel_update.await_args_list] == [
        (GUILD,),
        (5,),
    ]


async def test_listener_skips_servers_without_a_panel(server):
    listener = partner.PartnershipFirebaseListener(server.bot)
    await listener._execute_panel_update(GUILD)
    await setup(server)
    await listener._execute_panel_update(GUILD)
    assert server.channels[PANEL].messages[1000].edit.await_count == 1


async def test_one_server_never_touches_another(server):
    other = {
        "config": {"enabled": True},
        "partners": {"a": {"name": "Alpha", "invite": "aaa", "category": "Genshin"}},
        "categories": {"Genshin": {"title": "G"}},
        "panels": {"message_ids": [1], "channel_id": 2},
        "Cooldown": {str(MEMBER): 5},
        "Blacklist": {"900": True},
    }
    for name, value in other.items():
        server.firebase(f"Partner/{name}/88").set(value)
    await setup(server, "1h")
    await request(server, "https://discord.gg/good")
    assert list(server.firebase(f"Partner/Cooldown/{GUILD}").get()) == [str(MEMBER)]
    await setup(server, "1h")
    await group(server)
    add(server, "Alpha", "aaa")
    for command, args in (
        ("partner_blacklist", ("https://discord.gg/good",)),
        ("partner_unblacklist", ("900",)),
        ("remove_partner", ("Alpha",)),
        ("partner_remove_group", ("Genshin",)),
        ("partner_disable", ()),
    ):
        _, call = run(server, command, *args)
        await call
    assert sorted(server.firebase("Partner/Cooldown").get()) == [str(GUILD), "88"]
    for name, value in other.items():
        assert server.firebase(f"Partner/{name}/88").get() == value


async def test_setup_again_keeps_the_panel_wording(server):
    await setup(server)
    server.firebase(f"Partner/config/{GUILD}/embed/header/title").set("Partners")
    await setup(server)
    assert (
        server.firebase(f"Partner/config/{GUILD}/embed/header/title").get()
        == "Partners"
    )
