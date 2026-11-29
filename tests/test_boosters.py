"""Booster roles under shared/: thank-you message, custom roles, auto responses and cleanup."""

import asyncio
import io
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from PIL import Image

from shared.Boosters import booster as module
from shared.Boosters.booster import (
    NOT_BOOSTING,
    NOT_ENABLED,
    AutoResponseApprovalView,
    AutoResponsePanelView,
    BoosterPanel,
    BoosterRole,
    RoleApprovalView,
    parse_color,
    resized,
    script,
)
from shared.Utility import panels
from shared.Utility.replies import NO, YES
from tests import pressing
from tests.pressing import control, entries, notes, use

GUILD, AMY, BEN = 5, 7, 8
SYSTEM, PUBLIC, LOG, BASE = 50, 51, 52, 60
CONFIG = {"base_role": BASE, "system_channel": SYSTEM, "channel": PUBLIC, "log": LOG}


@pytest.fixture(autouse=True)
def fresh(firebase):
    """Empties the kept settings and gives each test its own lock."""
    module.cache.update(at=None, servers={}, writes=0)
    module.refreshing = asyncio.Lock()
    module.handling.clear()
    return firebase


def person(user_id=AMY, boosting=True, guild=None):
    """A member, boosting or not."""
    made = MagicMock()
    made.id, made.name, made.mention = user_id, f"user{user_id}", f"<@{user_id}>"
    made.premium_since = "2024" if boosting else None
    made.guild = guild or MagicMock(id=GUILD)
    made.roles = []
    made.send, made.add_roles = AsyncMock(), AsyncMock()
    return made


def server(members=(), roles=(), guild_id=GUILD):
    """A server with its three channels, some roles and members."""
    made = MagicMock()
    made.id, made.name, made.premium_subscription_count = guild_id, "Mondstadt", 3
    made.premium_tier = 2
    made.channels = {}
    for channel_id in (SYSTEM, PUBLIC, LOG):
        channel = MagicMock(id=channel_id, mention=f"<#{channel_id}>")
        channel.send = AsyncMock()
        made.channels[channel_id] = channel
    made.get_channel = made.channels.get
    found = {role.id: role for role in roles}
    made.roles = list(roles) or [MagicMock()]
    made.get_role = found.get
    here = {one.id: one for one in members}
    for one in members:
        one.guild = made

    async def fetch_member(user_id):
        if user_id not in here:
            raise discord.NotFound(
                MagicMock(status=404), {"code": 10007, "message": "Unknown Member"}
            )
        return here[user_id]

    made.fetch_member = fetch_member
    made.create_role = AsyncMock()
    made.edit_role_positions = AsyncMock()
    return made


def role(role_id, name="Shiny"):
    """A role that can be deleted."""
    made = MagicMock(id=role_id, position=4)
    made.name = name
    made.delete, made.edit = AsyncMock(), AsyncMock()
    return made


def press(guild=None, user=None, message=None):
    """An interaction in the server."""
    it = MagicMock()
    for name in ("send_message", "edit_message", "send_modal", "defer"):
        setattr(it.response, name, AsyncMock())
    it.response.is_done = MagicMock(return_value=False)
    it.followup.send = AsyncMock()
    it.guild = guild or server()
    it.guild_id = it.guild.id
    it.user = user or person()
    it.user.guild = it.guild
    it.client.get_guild = lambda guild_id: it.guild
    it.client.get_channel = lambda channel_id: None
    if message:
        it.message = message
    return it


def request(embed, message_id=900):
    """A request message in the log channel."""
    made = MagicMock(id=message_id, embeds=[embed])
    made.edit = AsyncMock()
    return made


def cog():
    bot = MagicMock()
    bot.is_closed.return_value = False
    made = BoosterRole.__new__(BoosterRole)
    made.bot, made.unloading = bot, False
    return made


def agree(monkeypatch, answer=True):
    """Answers the next confirm question; gives the question asked and the press it was answered on."""
    answered = press() if answer else None
    asked = AsyncMock(return_value=answered)
    monkeypatch.setattr(module, "confirm", asked)
    return asked, answered


def said(mock):
    """Gives the text of the last message a mock was asked to send."""
    call = mock.call_args
    return call.args[0] if call.args else call.kwargs.get("content")


def logged(guild):
    return [
        (c.kwargs["embed"].title, c.kwargs["embed"].description)
        for c in guild.channels[LOG].send.call_args_list
    ]


def test_parse_color():
    assert parse_color("#FF0000").value == 0xFF0000
    assert parse_color("0f0").value == 0x00FF00
    assert parse_color("nope") == discord.Color.pink()
    assert parse_color("") == discord.Color.pink()
    assert parse_color(None) == discord.Color.pink()


def test_script():
    assert (
        script("{mention} {user} {server} {boost}", person(), server())
        == "<@7> user7 Mondstadt 3"
    )


def test_resized_png_and_gif():
    stored = io.BytesIO()
    Image.new("RGB", (600, 300), "red").save(stored, "PNG")
    out = Image.open(resized(stored.getvalue(), 150))
    assert out.size == (300, 150) and out.format == "PNG"
    frames = [Image.new("P", (40, 20), n) for n in range(3)]
    stored = io.BytesIO()
    frames[0].save(stored, "GIF", save_all=True, append_images=frames[1:], duration=80)
    out = Image.open(resized(stored.getvalue(), 10))
    assert out.size == (20, 10) and out.format == "GIF"


async def test_boost_message_sends_the_thank_you(firebase):
    firebase(f"Booster Role/{GUILD}").set(
        {
            **CONFIG,
            "embed": {
                "message": "Thanks {mention}",
                "title": "{user}",
                "description": "{server} has {boost}",
                "color": "#00ff00",
                "image": "https://x/y.png",
            },
        }
    )
    guild = server()
    message = MagicMock(guild=guild, content="")
    message.author = person(guild=guild)
    message.author.__class__ = discord.Member
    message.author.bot = False
    message.type = discord.MessageType.premium_guild_subscription
    message.channel.id = SYSTEM
    await cog().on_message(message)
    send = guild.channels[PUBLIC].send
    assert said(send) == "Thanks <@7>"
    embed = send.call_args.kwargs["embed"]
    assert (embed.title, embed.description) == ("user7", "Mondstadt has 3")
    assert embed.color.value == 0x00FF00 and embed.image.url == "https://x/y.png"
    message.channel.id = PUBLIC
    await cog().on_message(message)
    assert send.call_count == 1


def chat(guild, content, author):
    message = MagicMock(guild=guild, content=content, author=author)
    message.author.bot = False
    message.type = discord.MessageType.default
    message.channel.send = AsyncMock()
    return message


async def test_mention_gets_the_auto_response(firebase, monkeypatch):
    firebase(f"Booster Role/{GUILD}").set(
        {**CONFIG, "autoresponses": {str(AMY): {"response": "hi!"}}}
    )
    amy, ben = person(AMY), person(BEN, boosting=False)
    guild = server([amy, ben])
    message = chat(guild, f"hello <@!{AMY}>", ben)
    await cog().on_message(message)
    message.channel.send.assert_awaited_once_with("hi!")
    own = chat(guild, f"<@{AMY}>", amy)
    await cog().on_message(own)
    own.channel.send.assert_not_called()
    amy.premium_since = None
    message = chat(guild, f"<@{AMY}>", ben)
    await cog().on_message(message)
    message.channel.send.assert_not_called()


async def test_messages_read_firebase_once(firebase, monkeypatch):
    firebase(f"Booster Role/{GUILD}").set(CONFIG)
    reads = []
    real = module.read

    async def counted(path=""):
        reads.append(path)
        return await real(path)

    monkeypatch.setattr(module, "read", counted)
    guild = server()
    await cog().on_message(chat(guild, "no mention", person()))
    assert reads == []
    for _ in range(5):
        await cog().on_message(chat(guild, "<@1>", person()))
    assert reads == [""]
    await module.write(f"{GUILD}/autoresponses/1", {"response": "x"})
    message = chat(server([person(1)]), "<@1>", person())
    await cog().on_message(message)
    assert reads == ["", ""]
    message.channel.send.assert_awaited_once_with("x")


async def test_create_asks_the_staff(firebase):
    firebase(f"Booster Role/{GUILD}").set(CONFIG)
    it = press()
    it.user.guild_permissions.administrator = False
    await BoosterRole.create.callback(cog(), it, "#ff0000", "Shiny")
    assert firebase(f"Booster Role/{GUILD}/pending_roles/{AMY}").get() == {
        "name": "Shiny",
        "color": "#ff0000",
    }
    sent = it.guild.channels[LOG].send.call_args.kwargs
    assert sent["embed"].title == "⏳ Custom Role Pending Approval"
    assert sent["embed"].footer.text == f"Server ID: {GUILD} | Member ID: {AMY}"
    assert isinstance(sent["view"], RoleApprovalView)
    done = it.followup.send.call_args.kwargs["embed"]
    assert done.title == f"{module.YES} Role Request Submitted"
    assert done.description == (
        "Staff will review your custom role. I'll DM you when they answer."
    )
    answer = press(message=request(sent["embed"]))
    assert module.request_of(answer)[1:] == (GUILD, AMY)
    again = press()
    await BoosterRole.create.callback(cog(), again, "#00ff00", "Other")
    assert again.followup.send.call_args.kwargs["embed"].title == (
        "⏳ Pending Role Request"
    )


async def test_create_refusals(firebase):
    it = press(user=person(boosting=False))
    await BoosterRole.create.callback(cog(), it, "#f00", "x")
    assert said(it.followup.send) == NOT_ENABLED
    firebase(f"Booster Role/{GUILD}").set(CONFIG)
    it = press(user=person(boosting=False))
    await BoosterRole.create.callback(cog(), it, "#f00", "x")
    assert said(it.followup.send) == NOT_BOOSTING
    it = press()
    it.user.guild_permissions.administrator = False
    await BoosterRole.create.callback(cog(), it, "#f00", "x", None, person(BEN))
    assert said(it.response.send_message) == (
        f"{module.NO} You need the **Administrator** permission to create a booster"
        " role for someone else."
    )
    assert it.response.send_message.call_args.kwargs["ephemeral"] is True
    it = press()
    it.user.guild_permissions.administrator = True
    await BoosterRole.create.callback(
        cog(), it, "#f00", "x", None, person(BEN, boosting=False)
    )
    assert said(it.followup.send) == f"{module.NO} <@{BEN}> isn't boosting this server."
    firebase(f"Booster Role/{GUILD}/roles/{AMY}").set(70)
    it = press(guild=server(roles=[role(70)]))
    await BoosterRole.create.callback(cog(), it, "#f00", "x")
    assert said(it.followup.send) == (
        f"{module.NO} You already have a custom role. Remove it with `/boosterrole"
        " remove` first, then create a new one."
    )


def role_request(name="Shiny", color="#ff0000", icon="None"):
    embed = discord.Embed(title="⏳ Custom Role Request - Pending Approval")
    embed.add_field(name="Name", value=name)
    embed.add_field(name="Color", value=color)
    embed.add_field(name="Icon", value=icon)
    embed.set_footer(text=f"Guild ID: {GUILD} | User ID: {AMY}")
    return embed


async def test_approve_role(firebase):
    firebase(f"Booster Role/{GUILD}").set(
        {**CONFIG, "pending_roles": {str(AMY): {"name": "Shiny"}}, "roles": {"9": 90}}
    )
    amy, base, new = person(), role(BASE), role(71)
    guild = server([amy], [base])
    guild.create_role.return_value = new
    it = press(guild, message=request(role_request()))
    view = RoleApprovalView()
    await view.approve.callback(it)
    guild.create_role.assert_awaited_once()
    assert guild.create_role.call_args.kwargs["name"] == "Shiny"
    guild.edit_role_positions.assert_awaited_once_with(positions={new: 5})
    amy.add_roles.assert_awaited_once_with(new)
    saved = firebase(f"Booster Role/{GUILD}").get()
    assert saved["roles"] == {"9": 90, str(AMY): 71}
    assert "pending_roles" not in saved
    assert it.message.edit.call_args.kwargs["view"] is None
    assert said(amy.send) == (
        f"{module.YES} Your custom booster role in **Mondstadt** was approved.\n"
        "- **Name:** Shiny\n- **Color:** `#ff0000`"
    )
    assert said(it.followup.send) == (
        f"{module.YES} Role request approved and the role was created."
    )
    assert not module.handling


async def test_approve_role_twice_makes_one_role(firebase):
    firebase(f"Booster Role/{GUILD}").set(CONFIG)
    guild = server([person()], [role(BASE)])
    guild.create_role.return_value = role(71)
    message = request(role_request())
    first, second = press(guild, message=message), press(guild, message=message)
    view = RoleApprovalView()
    await asyncio.gather(view.approve.callback(first), view.approve.callback(second))
    assert guild.create_role.await_count == 1
    assert said(second.response.send_message) == (
        f"{module.NO} Someone is already handling this request."
    )


async def test_approve_role_when_the_member_left(firebase):
    firebase(f"Booster Role/{GUILD}").set(CONFIG)
    it = press(server(roles=[role(BASE)]), message=request(role_request()))
    await RoleApprovalView().approve.callback(it)
    assert said(it.followup.send) == f"{module.NO} That member has left the server."
    it.guild.create_role.assert_not_called()


async def test_reject_role(firebase):
    firebase(f"Booster Role/{GUILD}").set(
        {**CONFIG, "pending_roles": {str(AMY): {"name": "Shiny"}}}
    )
    it = press(server(), message=request(role_request()))
    await RoleApprovalView().reject.callback(it)
    assert "pending_roles" not in firebase(f"Booster Role/{GUILD}").get()
    assert said(it.followup.send) == f"{module.YES} Role request rejected."
    assert it.message.edit.call_args.kwargs["embed"].title.endswith("Rejected")


def response_request(text="hi!"):
    embed = discord.Embed(title="⏳ Auto Response Pending Approval")
    embed.add_field(name="Trigger Phrase", value="Mention Only")
    embed.add_field(name="Response", value=text)
    embed.set_footer(text=f"Guild ID: {GUILD} | User ID: {AMY}")
    return embed


async def test_approve_and_reject_auto_response(firebase):
    firebase(f"Booster Role/{GUILD}").set(
        {**CONFIG, "pending_autoresponses": {str(AMY): {"response": "hi!"}}}
    )
    amy = person()
    it = press(server([amy]), message=request(response_request()))
    await AutoResponseApprovalView().approve.callback(it)
    saved = firebase(f"Booster Role/{GUILD}").get()
    assert saved["autoresponses"] == {str(AMY): {"response": "hi!"}}
    assert "pending_autoresponses" not in saved
    assert said(it.followup.send) == f"{module.YES} Auto response approved."
    assert said(amy.send) == (
        f"{module.YES} Your auto response in **Mondstadt** was approved.\n"
        "You can view or reset it with `/boosterrole autoresponse`."
    )
    firebase(f"Booster Role/{GUILD}/pending_autoresponses/{AMY}").set({"response": 1})
    it = press(server(), message=request(response_request()))
    await AutoResponseApprovalView().reject.callback(it)
    assert "pending_autoresponses" not in firebase(f"Booster Role/{GUILD}").get()
    assert said(it.followup.send) == f"{module.YES} Auto response rejected."


async def test_panel_submit_and_reset(firebase, monkeypatch):
    firebase(f"Booster Role/{GUILD}").set(CONFIG)
    view = AutoResponsePanelView(AMY, "not_set")
    assert not view.setup_button.disabled and view.reset_button.disabled
    view.message = MagicMock(edit=AsyncMock())
    it = press()
    await view.submit(it, "hello there")
    assert firebase(f"Booster Role/{GUILD}/pending_autoresponses/{AMY}").get() == {
        "response": "hello there"
    }
    assert view.status == "pending" and view.setup_button.disabled
    sent = it.guild.channels[LOG].send.call_args.kwargs
    assert sent["embed"].fields[1].value == "hello there"
    assert said(it.followup.send) == (
        f"{module.YES} Auto response sent to staff for approval."
    )
    assert sent["embed"].footer.text == f"Server ID: {GUILD} | Member ID: {AMY}"
    firebase(f"Booster Role/{GUILD}/autoresponses/{AMY}").set({"response": "x"})
    it = press()
    asked, _ = agree(monkeypatch, answer=False)
    await view.reset_button.callback(it)
    assert asked.call_args.args[1:] == (
        "Reset your auto response? Your saved response will be removed.",
        "Reset",
    )
    assert firebase(f"Booster Role/{GUILD}/autoresponses/{AMY}").get()
    assert view.status == "pending"
    _, answer = agree(monkeypatch)
    await view.reset_button.callback(it)
    assert answer.response.edit_message.call_args.kwargs == {
        "content": f"{module.YES} Auto response reset.",
        "view": None,
    }
    saved = firebase(f"Booster Role/{GUILD}").get()
    assert "autoresponses" not in saved and "pending_autoresponses" not in saved
    assert view.status == "not_set"


async def test_panel_submit_without_log_channel(firebase):
    view = AutoResponsePanelView(AMY, "not_set")
    it = press()
    await view.submit(it, "hello")
    assert said(it.followup.send) == module.NO_LOG
    assert firebase("Booster Role").get() is None


async def test_sweep(firebase):
    amy, ben = person(AMY), person(BEN, boosting=False)
    kept, expired, orphan = role(70), role(80), role(90)
    amy.roles = []
    guild = server([amy, ben], [kept, expired, orphan])
    firebase(f"Booster Role/{GUILD}").set(
        {
            **CONFIG,
            "roles": {str(AMY): 70, str(BEN): 80, "9": 90, "10": 100},
            "autoresponses": {str(BEN): {"response": "x"}, str(AMY): {"response": "y"}},
            "pending_autoresponses": {str(BEN): {"response": "x"}},
            "pending_roles": {str(BEN): {"name": "a"}, str(AMY): {"name": "b"}},
        }
    )
    made = cog()
    made.bot.get_guild = lambda guild_id: guild
    await made.cleanup_all()
    amy.add_roles.assert_awaited_once_with(kept)
    kept.delete.assert_not_called()
    expired.delete.assert_awaited_once()
    orphan.delete.assert_awaited_once()
    saved = firebase(f"Booster Role/{GUILD}").get()
    assert saved["roles"] == {str(AMY): 70}
    assert saved["autoresponses"] == {str(AMY): {"response": "y"}}
    assert "pending_autoresponses" not in saved
    assert saved["pending_roles"] == {str(AMY): {"name": "b"}}
    titles = [title for title, _ in logged(guild)]
    assert titles == [
        "Role Given Back",
        "Expired Booster Cleanup",
        "Auto Response Cleanup",
        "Pending Auto Response Cleanup",
        "Expired Booster Cleanup",
        "Role Cleanup",
    ]
    assert [text for _, text in logged(guild)] == [
        "🔧 Gave role `Shiny` (ID: `70`) back to <@7> (ID: `7`), who was missing it.",
        "🗑️ Deleted role `Shiny` (ID: `80`) of <@8> (ID: `8`), who is no longer"
        " boosting.",
        "🧹 Removed the auto response of <@8> (ID: `8`).",
        "🧹 Removed the pending auto response of <@8> (ID: `8`).",
        "🗑️ Deleted role `Shiny` (ID: `90`) of a member who left the server (ID: `9`).",
        "🧹 Forgot the custom role of <@10> (ID: `10`) because the role no longer"
        " exists.",
    ]


async def test_sweep_keeps_roles_when_discord_fails(firebase):
    kept = role(70)
    guild = server(roles=[kept])
    guild.fetch_member = AsyncMock(
        side_effect=discord.HTTPException(MagicMock(status=500), "down")
    )
    firebase(f"Booster Role/{GUILD}").set({**CONFIG, "roles": {str(AMY): 70}})
    made = cog()
    made.bot.get_guild = lambda guild_id: guild
    await made.cleanup_all()
    kept.delete.assert_not_called()
    assert firebase(f"Booster Role/{GUILD}/roles").get() == {str(AMY): 70}


async def test_open_server_keeps_roles_of_members_who_do_not_boost(firebase):
    ben, kept = person(BEN, boosting=False), role(70)
    guild = server([ben], [kept], guild_id=module.OPEN_SERVER)
    ben.roles = [kept]
    firebase(f"Booster Role/{module.OPEN_SERVER}").set(
        {**CONFIG, "roles": {str(BEN): 70}, "pending_roles": {str(BEN): {"name": "a"}}}
    )
    made = cog()
    made.bot.get_guild = lambda guild_id: guild
    await made.cleanup_all()
    kept.delete.assert_not_called()
    saved = firebase(f"Booster Role/{module.OPEN_SERVER}").get()
    assert saved["roles"] and saved["pending_roles"]


async def test_cleanup_command(firebase):
    it = press()
    await BoosterRole.cleanup.callback(cog(), it)
    assert said(it.followup.send) == NOT_ENABLED
    firebase(f"Booster Role/{GUILD}").set({**CONFIG, "roles": {"9": 90}})
    it = press(server(roles=[role(1)]))
    await BoosterRole.cleanup.callback(cog(), it)
    assert said(it.followup.send) == f"{module.YES} Cleanup finished."
    assert "roles" not in firebase(f"Booster Role/{GUILD}").get()


async def test_remove_command(firebase):
    firebase(f"Booster Role/{GUILD}").set({**CONFIG, "roles": {str(AMY): 70}})
    it = press()
    await BoosterRole.remove.callback(cog(), it)
    assert said(it.followup.send) == (
        f"{module.NO} You don't have a custom booster role."
    )
    mine = role(70)
    it = press(server(roles=[mine]))
    await BoosterRole.remove.callback(cog(), it)
    mine.delete.assert_awaited_once()
    assert "roles" not in firebase(f"Booster Role/{GUILD}").get()
    assert said(it.followup.send) == (
        f"{module.YES} Your booster role **Shiny** was deleted."
    )
    assert logged(it.guild)[0][0] == "Booster Role Removed"


async def test_autoresponse_command(firebase):
    it = press(user=person(boosting=False))
    await BoosterRole.autoresponse.callback(cog(), it)
    assert said(it.response.send_message) == NOT_BOOSTING
    firebase(f"Booster Role/{GUILD}").set(
        {**CONFIG, "autoresponses": {str(AMY): {"response": "yo"}}}
    )
    it = press()
    await BoosterRole.autoresponse.callback(cog(), it)
    sent = it.followup.send.call_args.kwargs
    assert sent["view"].status == "active"
    assert sent["embed"].fields[1].value == "yo"


async def test_command_error_after_defer(caplog):
    it = press()
    it.response.is_done.return_value = True
    await cog().cog_app_command_error(it, RuntimeError("boom"))
    assert said(it.followup.send) == (
        f"{module.NO} Something went wrong on our side. Please try again in a moment."
    )
    assert "boom" in caplog.text


async def test_command_checks_tell_the_real_reason():
    checks = discord.app_commands
    it = press()
    cooldown = checks.Cooldown(1, 600)
    await cog().cog_app_command_error(it, checks.CommandOnCooldown(cooldown, 90))
    text = said(it.response.send_message)
    assert text.startswith(f"{module.NO} You can use this again <t:")
    assert text.endswith(":R>.")
    await cog().cog_app_command_error(
        it, checks.BotMissingPermissions(["manage_roles", "manage_guild"])
    )
    assert said(it.response.send_message) == (
        f"{module.NO} I need the **Manage Roles, Manage Server** permission to do this."
    )
    await cog().cog_app_command_error(it, checks.MissingPermissions(["manage_guild"]))
    assert said(it.response.send_message) == (
        f"{module.NO} You need the **Manage Server** permission to use this."
    )


async def test_setup_registers_the_approval_buttons():
    bot = MagicMock(add_cog=AsyncMock())
    await module.setup(bot)
    kinds = [type(c.args[0]) for c in bot.add_view.call_args_list]
    assert kinds == [AutoResponseApprovalView, RoleApprovalView]


async def test_failed_defer_frees_the_request(firebase):
    it = press(server(), message=request(role_request()))
    it.response.defer.side_effect = discord.NotFound(MagicMock(status=404), "gone")
    with pytest.raises(discord.NotFound):
        await RoleApprovalView().reject.callback(it)
    assert not module.handling


async def test_unknown_guild_is_not_a_member_who_left(firebase):
    kept = role(70)
    guild = server(roles=[kept])
    guild.fetch_member = AsyncMock(
        side_effect=discord.NotFound(
            MagicMock(status=404), {"code": 10004, "message": "Unknown Guild"}
        )
    )
    firebase(f"Booster Role/{GUILD}").set(
        {**CONFIG, "roles": {str(AMY): 70}, "pending_roles": {str(AMY): {"name": "a"}}}
    )
    made = cog()
    made.bot.get_guild = lambda guild_id: guild
    await made.cleanup_all()
    kept.delete.assert_not_called()
    saved = firebase(f"Booster Role/{GUILD}").get()
    assert saved["roles"] and saved["pending_roles"]


async def test_log_channel_without_access_does_not_stop_the_sweep(firebase):
    first, second = server(guild_id=5), server(guild_id=6)
    first.channels[LOG].send.side_effect = discord.Forbidden(
        MagicMock(status=403), "no"
    )
    for guild_id in (5, 6):
        firebase(f"Booster Role/{guild_id}").set({**CONFIG, "roles": {"9": 90}})
    made = cog()
    made.bot.get_guild = {5: first, 6: second}.get
    await made.cleanup_all()
    assert firebase("Booster Role/5/roles").get() is None
    assert firebase("Booster Role/6/roles").get() is None


async def test_sweep_keeps_a_role_saved_during_the_sweep(firebase):
    guild = server()
    firebase(f"Booster Role/{GUILD}").set({**CONFIG, "roles": {str(AMY): 71}})
    await cog().check_role(guild, CONFIG, str(AMY), 70)
    assert firebase(f"Booster Role/{GUILD}/roles").get() == {str(AMY): 71}


async def test_write_during_a_read_is_not_cached(firebase, monkeypatch):
    firebase(f"Booster Role/{GUILD}").set(
        {**CONFIG, "autoresponses": {"1": {"response": "x"}}}
    )
    real = module.read

    async def slow(path=""):
        found = await real(path)
        if path == "":
            await module.remove(f"{GUILD}/autoresponses/1")
        return found

    monkeypatch.setattr(module, "read", slow)
    await module.servers()
    monkeypatch.setattr(module, "read", real)
    assert "autoresponses" not in (await module.servers())[str(GUILD)]


async def test_approve_after_disable_writes_nothing(firebase):
    it = press(server(), message=request(response_request()))
    await AutoResponseApprovalView().approve.callback(it)
    assert firebase("Booster Role").get() is None
    assert said(it.followup.send) == NOT_ENABLED


async def test_other_members_are_left_alone(firebase, monkeypatch):
    agree(monkeypatch)
    other = {"9": {"response": "z"}}
    firebase(f"Booster Role/{GUILD}").set(
        {
            **CONFIG,
            "roles": {str(AMY): 70, "9": 90},
            "pending_roles": {str(AMY): {"name": "a"}, "9": {"name": "b"}},
            "autoresponses": {str(AMY): {"response": "y"}, **other},
            "pending_autoresponses": {str(AMY): {"response": "y"}, **other},
        }
    )
    await RoleApprovalView().reject.callback(
        press(server(), message=request(role_request()))
    )
    view = AutoResponsePanelView(AMY, "active", {"response": "y"})
    view.message = MagicMock(edit=AsyncMock())
    await view.reset_button.callback(press())
    await BoosterRole.remove.callback(cog(), press(server(roles=[role(70)])))
    saved = firebase(f"Booster Role/{GUILD}").get()
    assert saved["roles"] == {"9": 90}
    assert saved["pending_roles"] == {"9": {"name": "b"}}
    assert saved["autoresponses"] == other
    assert saved["pending_autoresponses"] == other


async def test_remove_when_the_bot_may_not_delete(firebase):
    firebase(f"Booster Role/{GUILD}").set({**CONFIG, "roles": {str(AMY): 70}})
    mine = role(70)
    mine.delete.side_effect = discord.Forbidden(MagicMock(status=403), "no")
    it = press(server(roles=[mine]))
    await BoosterRole.remove.callback(cog(), it)
    assert said(it.followup.send) == (
        f"{module.NO} I don't have permission to delete that role. Ask an admin to"
        " move my role above it."
    )
    assert firebase(f"Booster Role/{GUILD}/roles").get() == {str(AMY): 70}


async def test_cache_loads_right_after_the_machine_started(firebase, monkeypatch):
    monkeypatch.setattr(module.time, "monotonic", lambda: 120.0)
    firebase(f"Booster Role/{GUILD}").set(CONFIG)
    assert str(GUILD) in await module.servers()
    await module.write(f"{GUILD}/log", 9)
    assert (await module.servers())[str(GUILD)]["log"] == 9


async def test_sweep_survives_a_broken_pending_key(firebase):
    guild = server()
    config = {**CONFIG, "pending_roles": {"oops": {"name": "a"}}}
    await cog().sweep(guild, config)


# Wording pass: error paths


async def test_approving_a_role_explains_what_is_missing(firebase, caplog):
    guild = server([person()], [])
    it = press(guild, message=request(role_request()))
    await RoleApprovalView().approve.callback(it)
    assert said(it.followup.send) == NOT_ENABLED
    firebase(f"Booster Role/{GUILD}").set(CONFIG)
    await RoleApprovalView().approve.callback(it)
    assert said(it.followup.send) == (
        f"{module.NO} The role that custom roles go above no longer exists. Pick"
        " another one with `/boosterrole settings`."
    )
    base = role(BASE)
    base.mention = "<@&60>"
    guild = server([person()], [base])
    guild.create_role.side_effect = discord.Forbidden(MagicMock(status=403), "no")
    it = press(guild, message=request(role_request()))
    await RoleApprovalView().approve.callback(it)
    assert said(it.followup.send) == (
        f"{module.NO} I don't have permission to create that role. Make sure my role"
        " is above <@&60>."
    )
    guild.create_role.side_effect = RuntimeError("secret detail")
    await RoleApprovalView().approve.callback(it)
    assert said(it.followup.send) == (
        f"{module.NO} Something went wrong on our side. Please try again in a moment."
    )
    assert "secret detail" in caplog.text
    it.client.get_guild = lambda guild_id: None
    await RoleApprovalView().approve.callback(it)
    assert said(it.followup.send) == f"{module.NO} I'm no longer in that server."


async def test_cleanup_logs_never_show_an_error_text(firebase, caplog):
    amy, stuck = person(AMY, boosting=False), role(70)
    stuck.delete.side_effect = discord.HTTPException(
        MagicMock(status=500), "secret detail"
    )
    guild = server([amy], [stuck])
    config = {**CONFIG, "roles": {str(AMY): 70, "9": 90}}
    made = cog()
    made.check_role = AsyncMock(side_effect=[None, RuntimeError("secret detail")])
    await made.sweep(guild, config)
    assert logged(guild) == [
        (
            "Cleanup Error",
            "⚠️ Could not check the custom role of <@9> (ID: `9`). I'll try again at"
            " the next cleanup.",
        )
    ]
    await BoosterRole.check_role(cog(), guild, config, str(AMY), 70)
    assert logged(guild)[-1] == (
        "Cleanup Error",
        "⚠️ Could not delete role `Shiny` (ID: `70`) of <@7> (ID: `7`), who is no"
        " longer boosting. Discord refused the request.",
    )
    stuck.delete.side_effect = discord.Forbidden(MagicMock(status=403), "no")
    await BoosterRole.check_role(cog(), guild, config, str(AMY), 70)
    assert logged(guild)[-1][1].endswith("I don't have permission.")
    assert "secret detail" in caplog.text


async def test_the_auto_response_panel_says_what_it_does(firebase):
    embed = AutoResponsePanelView(AMY, "pending", {"response": "yo"}).create_embed()
    assert embed.title == "🎭 Auto Response"
    assert "trigger phrase" not in embed.description
    assert embed.fields[2].value == (
        "Staff are reviewing your response. You can change it once they answer."
    )
    assert embed.footer.text == "The buttons turn off after 3 minutes."


# The /boosterrole settings panel.

ME_TOP = 10
FULL = {
    **CONFIG,
    "embed": {"message": "Thanks {mention}", "title": "T", "color": "#abc"},
    "roles": {"7": 70, "8": 80},
    "pending_roles": {"9": {"name": "Sp*rk", "color": "#fff"}},
    "autoresponses": {"7": {"response": "hi!"}},
    "pending_autoresponses": {"8": {"response": "yo"}},
}


class Rank:
    """A role with a place in the server's role list."""

    def __init__(self, role_id, position=1, name="Shiny"):
        self.id, self.position, self.name = role_id, position, name
        self.mention = f"<@&{role_id}>"
        self.delete = AsyncMock()

    def __ge__(self, other):
        return self.position >= other.position


def place(channel_id, **allowed):
    """A text channel in which the bot has these permissions, all of them by default."""
    made = MagicMock(spec=discord.TextChannel, id=channel_id)
    made.mention = f"<#{channel_id}>"
    made.send = AsyncMock()
    made.permissions_for.return_value = (
        discord.Permissions(**allowed) if allowed else discord.Permissions.all()
    )
    return made


def town(roles=(), channels=(SYSTEM, PUBLIC, LOG), booster_role=BASE):
    """A server for the panel: the bot's highest role is at place 10 and it may manage roles."""
    made = MagicMock(id=GUILD)
    made.name, made.premium_subscription_count = "Mondstadt", 3
    ranks = {one.id: one for one in (Rank(BASE, 3, "Booster"), *roles)}
    made.get_role = ranks.get
    made.channels = {channel_id: place(channel_id) for channel_id in channels}
    made.get_channel = made.get_channel_or_thread = made.channels.get
    made.premium_subscriber_role = ranks.get(booster_role)
    made.me.top_role = Rank(1, ME_TOP, "Bot")
    made.me.guild_permissions = discord.Permissions(manage_roles=True)
    return made


def tap(guild, user=AMY):
    """A press in the server by a member who can be mentioned."""
    it = pressing.press(user, guild=guild, guild_id=guild.id)
    it.user = SimpleNamespace(id=user, mention=f"<@{user}>", name=f"user{user}")
    return it


@pytest.fixture
async def panel_of():
    """Opens the panel for Amy in a server, and ends every panel a test opened."""
    made = []

    async def open_panel(guild):
        it = tap(guild)
        panel = await BoosterPanel.open(it)
        made.append(panel)
        return panel

    yield open_panel
    for panel in made:
        panel.retire()


def texts(panel):
    """Gives what the panel does, its title with On or Off, then a text per line of its settings."""
    head, intro, *lines = entries(panel)
    return [intro, head, *lines]


def labels(panel):
    """Gives the buttons and selects of a panel by their label or placeholder."""
    return [
        getattr(item, "label", None) or item.placeholder
        for item in panel.walk_children()
        if isinstance(item, (discord.ui.Button, discord.ui.Select))
        or hasattr(item, "placeholder")
    ]


def selects(panel):
    """Gives the panel's four selects: the role, then the three channels in the order shown."""
    return [item for item in panel.walk_children() if hasattr(item, "placeholder")]


async def pick(panel, select, guild, chosen):
    """Picks a role or channel ID in a select, or clears it with None; gives the press."""
    it = tap(guild)
    select._values = [] if chosen is None else [SimpleNamespace(id=chosen)]
    await use(panel, select, it)
    return it


def refused(it):
    """Gives the private sentence a press was answered with."""
    return it.followup.send.await_args.args[0]


INTRO = (
    "I thank members who boost the server. Boosters can ask for a"
    " role of their own and for an auto response, and staff approve every request."
)
OFF, ON = f"## 💎 Booster Roles\n{NO} **Off**", f"## 💎 Booster Roles\n{YES} **On**"
START = "Press **Turn On** to set it up."


async def test_panel_when_off(firebase, panel_of):
    panel = await panel_of(town())
    assert texts(panel) == [INTRO, OFF, START]
    assert labels(panel) == ["Turn On"]
    assert panel.on is False


async def test_panel_shows_every_value_of_a_server_set_up_with_the_old_commands(
    firebase, panel_of
):
    firebase(f"Booster Role/{GUILD}").set(FULL)
    panel = await panel_of(town())
    assert texts(panel) == [
        INTRO,
        ON,
        "**Custom Roles Go Above:** <@&60>",
        "**Discord's Boost Messages:** <#50>",
        "**Thank-You:** <#51>",
        "**Staff:** <#52>",
        "**Thank-You Message:** Written",
        "**Custom Roles:** 2 roles, 1 request waiting",
        "**Auto Responses:** 1 response, 1 request waiting",
    ]
    assert labels(panel) == [
        "Turn Off",
        "Select the role custom roles go above",
        "Where Discord posts its own boost messages",
        "Where I post the thank-you message",
        "Where staff approve requests and read the log",
        "Edit Message",
        "View Roles",
        "View Responses",
    ]
    sent = [select.to_component_dict() for select in selects(panel)]
    assert [one["default_values"][0]["id"] for one in sent] == [
        BASE,
        SYSTEM,
        PUBLIC,
        LOG,
    ]
    assert sent[0]["min_values"] == 1 and sent[1]["min_values"] == 0
    assert sent[1]["channel_types"] == [0, 5]
    assert firebase(f"Booster Role/{GUILD}").get() == FULL


async def test_panel_just_turned_on_and_with_deleted_role_and_channels(
    firebase, panel_of
):
    firebase(f"Booster Role/{GUILD}").set({"base_role": BASE})
    panel = await panel_of(town())
    assert texts(panel)[2:] == [
        "**Custom Roles Go Above:** <@&60>",
        "**Discord's Boost Messages:** Not set",
        "**Thank-You:** Not set",
        "**Staff:** Not set",
        "**Thank-You Message:** Not set",
        "**Custom Roles:** None yet",
        "**Auto Responses:** None yet",
    ]
    firebase(f"Booster Role/{GUILD}").set({**CONFIG, "base_role": 61, "log": 59})
    panel = await panel_of(town())
    assert texts(panel)[2] == (
        "**Custom Roles Go Above:** The role was deleted. Pick another one."
    )
    assert texts(panel)[5] == ("**Staff:** The channel was deleted. Pick another one.")
    sent = [select.to_component_dict() for select in selects(panel)]
    assert "default_values" not in sent[0] or sent[0]["default_values"] == []


async def test_panel_says_when_the_bot_is_below_the_role(firebase, panel_of):
    firebase(f"Booster Role/{GUILD}").set(CONFIG)
    guild = town()
    guild.me.top_role = Rank(1, 2, "Bot")
    panel = await panel_of(guild)
    assert texts(panel)[2] == "**Custom Roles Go Above:** <@&60>"
    assert notes(panel) == [module.BELOW]


async def test_turn_on_uses_the_booster_role_and_keeps_what_was_there(
    firebase, panel_of
):
    guild = town()
    panel = await panel_of(guild)
    it = tap(guild)
    await use(panel, control(panel, "Turn On"), it)
    assert firebase(f"Booster Role/{GUILD}").get() == {"base_role": BASE}
    assert panel.on and ON in texts(panel)
    it.followup.send.assert_not_awaited()


async def test_turn_on_refusals(firebase, panel_of):
    guild = town(booster_role=None)
    panel = await panel_of(guild)
    it = tap(guild)
    await use(panel, control(panel, "Turn On"), it)
    assert refused(it) == (
        f"{module.NO} This server doesn't have a booster role yet. Discord creates it"
        " the first time the server is boosted, so turn this on after that."
    )
    guild = town()
    guild.me.guild_permissions = discord.Permissions.none()
    panel = await panel_of(guild)
    it = tap(guild)
    await use(panel, control(panel, "Turn On"), it)
    assert refused(it) == (
        f"{module.NO} I need the **Manage Roles** permission to do this."
    )
    assert firebase("Booster Role").get() is None


async def test_turn_on_in_the_open_server_uses_its_own_role(
    firebase, panel_of, monkeypatch
):
    monkeypatch.setattr(module, "OPEN_SERVER", GUILD)
    monkeypatch.setattr(module, "OPEN_SERVER_BASE_ROLE", 77)
    guild = town([Rank(77, 2)])
    panel = await panel_of(guild)
    await use(panel, control(panel, "Turn On"), tap(guild))
    assert firebase(f"Booster Role/{GUILD}").get() == {"base_role": 77}


async def test_a_record_without_its_role_is_shown_and_turn_on_brings_it_back(
    firebase, panel_of
):
    """A thank-you form sent after `/boosterrole disable` left a record with only the message."""
    left = {"embed": {"message": "m"}, "autoresponses": {"7": {"response": "a"}}}
    firebase(f"Booster Role/{GUILD}").set(left)
    guild = town()
    panel = await panel_of(guild)
    assert texts(panel)[1:] == [
        OFF,
        "**Kept From Before:** The thank-you message, 1 auto response. Turn on to use"
        " them again.",
    ]
    await use(panel, control(panel, "Turn On"), tap(guild))
    assert firebase(f"Booster Role/{GUILD}").get() == {**left, "base_role": BASE}
    assert "**Thank-You Message:** Written" in texts(panel)


async def test_each_channel_is_picked_and_cleared(firebase, panel_of):
    firebase(f"Booster Role/{GUILD}").set(FULL)
    guild = town(channels=(SYSTEM, PUBLIC, LOG, 53, 54, 55))
    panel = await panel_of(guild)
    for index, (key, new) in enumerate(
        (("system_channel", 53), ("channel", 54), ("log", 55)), start=1
    ):
        it = await pick(panel, selects(panel)[index], guild, new)
        it.followup.send.assert_not_awaited()
        assert firebase(f"Booster Role/{GUILD}").get() == {**FULL, key: new}
        assert f"<#{new}>" in texts(panel)[index + 2]
        await pick(panel, selects(panel)[index], guild, None)
        saved = firebase(f"Booster Role/{GUILD}").get()
        assert key not in saved and saved == {k: v for k, v in FULL.items() if k != key}
        await pick(panel, selects(panel)[index], guild, FULL[key])
        assert firebase(f"Booster Role/{GUILD}").get() == FULL
    assert isinstance(firebase(f"Booster Role/{GUILD}/log").get(), int)


async def test_a_channel_the_bot_cannot_use_is_refused(firebase, panel_of):
    firebase(f"Booster Role/{GUILD}").set(CONFIG)
    guild = town()
    guild.channels[53] = place(53, view_channel=True, send_messages=True)
    guild.channels[54] = place(54, send_messages=True)
    panel = await panel_of(guild)
    for index in (2, 3):
        it = await pick(panel, selects(panel)[index], guild, 53)
        assert refused(it) == (
            f"{module.NO} I can't use <#53>. I need the **Embed Links** permission"
            " there."
        )
    it = await pick(panel, selects(panel)[1], guild, 54)
    assert refused(it) == (
        f"{module.NO} I can't use <#54>. I need the **View Channel** permission there."
    )
    assert firebase(f"Booster Role/{GUILD}").get() == CONFIG
    it = await pick(panel, selects(panel)[1], guild, 53)
    it.followup.send.assert_not_awaited()
    assert firebase(f"Booster Role/{GUILD}/system_channel").get() == 53


async def test_the_role_custom_roles_go_above_is_picked(firebase, panel_of):
    firebase(f"Booster Role/{GUILD}").set(CONFIG)
    guild = town([Rank(71, 5), Rank(72, ME_TOP), Rank(73, 12)])
    panel = await panel_of(guild)
    for high in (72, 73):
        it = await pick(panel, selects(panel)[0], guild, high)
        assert refused(it) == (
            f"{module.NO} I can't create roles above <@&{high}> because it is not"
            " below my highest role. Move my role above it in the server's role list."
        )
    assert firebase(f"Booster Role/{GUILD}").get() == CONFIG
    it = await pick(panel, selects(panel)[0], guild, 71)
    it.followup.send.assert_not_awaited()
    assert firebase(f"Booster Role/{GUILD}").get() == {**CONFIG, "base_role": 71}
    assert texts(panel)[2] == "**Custom Roles Go Above:** <@&71>"
    await pick(panel, selects(panel)[0], guild, None)
    assert firebase(f"Booster Role/{GUILD}/base_role").get() == 71


async def test_a_role_approved_after_the_change_goes_above_the_picked_role(
    firebase, panel_of
):
    """What the panel saved is read by the unchanged approval button."""
    firebase(f"Booster Role/{GUILD}").set(CONFIG)
    guild = town([Rank(71, 5)])
    panel = await panel_of(guild)
    await pick(panel, selects(panel)[0], guild, 71)
    amy, made = person(), role(70)
    approving = server([amy], [MagicMock(id=71, position=5)])
    approving.create_role.return_value = made
    it = press(approving, message=request(role_request()))
    await RoleApprovalView().approve.callback(it)
    approving.edit_role_positions.assert_awaited_once_with(positions={made: 6})


async def test_another_members_press_is_turned_away(firebase, panel_of):
    firebase(f"Booster Role/{GUILD}").set(CONFIG)
    guild = town()
    panel = await panel_of(guild)
    it = tap(guild, BEN)
    select = selects(panel)[1]
    select._values = []
    for item in (select, control(panel, "Turn Off"), control(panel, "Edit Message")):
        await use(panel, item, it)
        assert it.response.send_message.await_args.args[0] == (
            f"{module.NO} This isn't yours to use. Run the command yourself to get"
            " your own."
        )
    assert firebase(f"Booster Role/{GUILD}").get() == CONFIG


async def test_a_change_after_turning_off_elsewhere_saves_nothing(firebase, panel_of):
    firebase(f"Booster Role/{GUILD}").set(CONFIG)
    guild = town()
    panel = await panel_of(guild)
    firebase(f"Booster Role/{GUILD}").delete()
    await pick(panel, selects(panel)[1], guild, PUBLIC)
    assert firebase("Booster Role").get() is None
    assert texts(panel)[1] == OFF


async def design(panel, guild):
    """Presses Edit Message; gives the designer's first screen and the press it was opened on."""
    it = tap(guild)
    await use(panel, control(panel, "Edit Message"), it)
    shown = it.followup.send.await_args.kwargs
    return shown["view"], it


@pytest.mark.parametrize(
    "record",
    [
        FULL["embed"],
        {
            "message": "m",
            "title": "t",
            "description": "d",
            "color": "#fff",
            "image": "",
        },
        {"message": "", "title": "T", "description": "", "color": "red", "image": ""},
        {"description": "only"},
    ],
)
async def test_opening_and_saving_the_message_writes_back_what_was_stored(
    firebase, panel_of, record
):
    firebase(f"Booster Role/{GUILD}").set({**CONFIG, "embed": record})
    guild = town()
    panel = await panel_of(guild)
    screen, _ = await design(panel, guild)
    await use(screen, control(screen, "Save"), tap(guild))
    assert firebase(f"Booster Role/{GUILD}").get() == {**CONFIG, "embed": record}
    screen.editor.end()


async def test_the_message_is_designed_previewed_and_sent_as_saved(firebase, panel_of):
    firebase(f"Booster Role/{GUILD}").set(CONFIG)
    guild = town()
    panel = await panel_of(guild)
    screen, opening = await design(panel, guild)
    shown = opening.followup.send.await_args.kwargs
    note = shown["embeds"][-1].description if shown.get("embeds") else ""
    told = f"{shown.get('content') or ''}{note}"
    for name in ("{mention}", "{server}", "{user}", "{boost}"):
        assert name in told
    assert "Thank-You Message" in f"{shown['embeds'][-1].title}{told}"
    assert [item.label for item in screen.children if hasattr(item, "label")] == [
        "Edit Text",
        "Edit Images",
        "Save",
        "Cancel",
    ]
    draft = screen.editor
    draft.message_content = "Thanks {mention}"
    draft.embed_data.update(title="{user} boosted {server}", description="{boost}")
    draft.embed_data["color"] = 0x1ABC9C
    assert draft.fill("{mention} {server} {user} {boost}") == "<@7> Mondstadt user7 3"
    await use(screen, control(screen, "Save"), tap(guild))
    saved = {
        "message": "Thanks {mention}",
        "title": "{user} boosted {server}",
        "description": "{boost}",
        "color": "#1abc9c",
        "image": "",
    }
    assert firebase(f"Booster Role/{GUILD}").get() == {**CONFIG, "embed": saved}
    assert "**Thank-You Message:** Written" in texts(panel)
    amy = person()
    message = MagicMock(type=discord.MessageType.premium_guild_subscription)
    message.guild, message.author = server([amy]), amy
    message.author.__class__ = discord.Member
    message.author.bot = False
    message.channel.id = SYSTEM
    await cog().on_message(message)
    sent = message.guild.channels[PUBLIC].send.call_args
    assert sent.args[0] == "Thanks <@7>"
    posted = sent.kwargs["embed"]
    assert (posted.title, posted.description) == ("user7 boosted Mondstadt", "3")
    assert posted.color.value == 0x1ABC9C


async def test_cancel_in_the_designer_saves_nothing(firebase, panel_of):
    firebase(f"Booster Role/{GUILD}").set(FULL)
    guild = town()
    panel = await panel_of(guild)
    screen, _ = await design(panel, guild)
    screen.editor.message_content = "changed"
    await use(screen, control(screen, "Cancel"), tap(guild))
    assert firebase(f"Booster Role/{GUILD}").get() == FULL


async def test_a_message_saved_after_turning_off_is_refused(firebase, panel_of):
    firebase(f"Booster Role/{GUILD}").set(FULL)
    guild = town()
    panel = await panel_of(guild)
    screen, _ = await design(panel, guild)
    firebase(f"Booster Role/{GUILD}").delete()
    it = tap(guild)
    await use(screen, control(screen, "Save"), it)
    assert refused(it) == (
        f"{module.NO} Booster roles were turned off in the meantime, so the message"
        " was not saved."
    )
    assert firebase("Booster Role").get() is None
    screen.editor.end()


async def test_view_roles_and_responses(firebase, panel_of):
    firebase(f"Booster Role/{GUILD}").set(CONFIG)
    guild = town()
    panel = await panel_of(guild)
    it = tap(guild)
    await use(panel, control(panel, "View Roles"), it)
    assert refused(it) == f"{module.NO} No one has a custom booster role yet."
    it = tap(guild)
    await use(panel, control(panel, "View Responses"), it)
    assert refused(it) == f"{module.NO} No auto responses are active yet."
    firebase(f"Booster Role/{GUILD}").set(FULL)
    await panel.refresh()
    it = tap(guild)
    await use(panel, control(panel, "View Roles"), it)
    shown = it.followup.send.await_args.kwargs
    assert shown["ephemeral"] is True
    assert (shown["embed"].title, shown["embed"].description) == (
        "Custom Booster Roles",
        "<@7> has <@&70>\n<@8> has <@&80>\n"
        "<@9> asked for **Sp\\*rk** and waits for staff",
    )
    it = tap(guild)
    await use(panel, control(panel, "View Responses"), it)
    shown = it.followup.send.await_args.kwargs["embed"]
    assert (shown.title, shown.description) == (
        "Auto Responses",
        "<@7>\nhi!\n\n<@8> (waiting for staff)\nyo\n",
    )
    assert firebase(f"Booster Role/{GUILD}").get() == FULL


async def test_long_lists_still_fit_one_embed(firebase, panel_of):
    """Bug fixed: over 25 auto responses, or about 100 custom roles, made an embed Discord refused."""
    many = {str(10**17 + n): {"response": "x" * 300} for n in range(40)}
    roles = {str(10**17 + n): 10**18 + n for n in range(300)}
    firebase(f"Booster Role/{GUILD}").set(
        {**CONFIG, "autoresponses": many, "roles": roles}
    )
    guild = town()
    panel = await panel_of(guild)
    for label in ("View Roles", "View Responses"):
        it = tap(guild)
        await use(panel, control(panel, label), it)
        embed = it.followup.send.await_args.kwargs["embed"]
        assert len(embed.description) <= 4096 and not embed.fields
        assert re.search(r"\nAnd \d+ more\.$", embed.description)
    assert module.listing(["ab", "cd"], 5) == "ab\nAnd 1 more."
    assert module.listing(["ab", "cd"], 6) == "ab\ncd"


def answered(monkeypatch, yes=True):
    """Answers the Turn Off question; gives the mock that was asked and the press it was answered on."""
    answer = tap(town()) if yes else None
    asked = AsyncMock(return_value=answer)
    monkeypatch.setattr(panels, "confirm", asked)
    return asked, answer


async def test_turn_off_deletes_what_the_old_disable_deleted(
    firebase, panel_of, monkeypatch
):
    firebase(f"Booster Role/{GUILD}").set(FULL)
    firebase("Booster Role/6").set(CONFIG)
    gone, stuck = Rank(70), Rank(80)
    stuck.delete.side_effect = RuntimeError("no")
    guild = town([gone, stuck])
    panel = await panel_of(guild)
    asked, answer = answered(monkeypatch)
    it = tap(guild)
    await use(panel, control(panel, "Turn Off"), it)
    assert asked.await_args.args[1:] == (
        "Turn off booster roles? This deletes 2 custom booster roles from the server,"
        " every auto response and pending request, and this server's booster settings"
        " with the thank-you message. This cannot be undone.",
        "Turn Off",
    )
    gone.delete.assert_awaited_once()
    assert firebase("Booster Role").get() == {"6": CONFIG}
    assert logged(guild) == [
        (
            "Role Deleted",
            "🗑️ Deleted role `Shiny` (ID: `70`) while turning off booster roles.",
        ),
        (
            "Role Not Deleted",
            "⚠️ Could not delete role `Shiny` (ID: `80`). Delete it by hand.",
        ),
        (
            "Booster Roles Turned Off",
            "### 🚫 Booster roles turned off by <@7>\n- Deleted roles: `1`\n"
            "- Roles I couldn't delete: `1`\n- Removed `1` auto responses\n"
            "- Removed `1` pending auto responses\n- Removed `1` pending role"
            " requests\n- Settings deleted",
        ),
    ]
    assert refused(answer) == (
        f"{module.NO} I couldn't delete 1 custom role, so delete them by hand.\n<@&80>"
    )
    answer.edit_original_response.assert_awaited_once_with(
        content=f"{module.YES} Booster Roles turned off.", view=None
    )
    assert texts(panel) == [INTRO, OFF, START]


async def test_turn_off_cancelled_or_without_manage_roles_changes_nothing(
    firebase, panel_of, monkeypatch
):
    firebase(f"Booster Role/{GUILD}").set(FULL)
    kept = Rank(70)
    guild = town([kept])
    panel = await panel_of(guild)
    asked, _ = answered(monkeypatch, yes=False)
    await use(panel, control(panel, "Turn Off"), tap(guild))
    asked.assert_awaited_once()
    guild.me.guild_permissions = discord.Permissions.none()
    it = tap(guild)
    await use(panel, control(panel, "Turn Off"), it)
    assert refused(it) == (
        f"{module.NO} I need the **Manage Roles** permission to do this."
    )
    asked.assert_awaited_once()
    kept.delete.assert_not_awaited()
    assert firebase(f"Booster Role/{GUILD}").get() == FULL
    assert panel.on


async def test_settings_command_opens_the_panel_and_the_old_commands_are_gone(firebase):
    it = tap(town())
    await BoosterRole.settings.callback(cog(), it)
    it.response.defer.assert_awaited_once_with(ephemeral=True)
    sent = it.followup.send.await_args.kwargs
    assert isinstance(sent["view"], BoosterPanel) and sent["ephemeral"] is True
    sent["view"].retire()
    names = {command.name for command in BoosterRole.__cog_app_commands__}
    assert names == {"autoresponse", "create", "remove", "cleanup", "settings"}
    assert BoosterRole.settings.checks and not BoosterRole.settings.parameters


async def test_panel_reads_and_writes_off_the_event_loop(
    firebase, panel_of, monkeypatch
):
    threads = []
    real = asyncio.to_thread

    async def to_thread(call, *args):
        threads.append(getattr(call, "__name__", ""))
        return await real(call, *args)

    monkeypatch.setattr(asyncio, "to_thread", to_thread)
    firebase(f"Booster Role/{GUILD}").set(CONFIG)
    guild = town()
    panel = await panel_of(guild)
    await pick(panel, selects(panel)[1], guild, PUBLIC)
    assert threads == ["get", "get", "update", "get"]
    assert module.cache["writes"] == 1


async def test_every_state_of_the_panel_fits_discord(firebase, panel_of):
    long = {str(10**18 + n): 10**18 + n for n in range(2000)}
    firebase(f"Booster Role/{GUILD}").set(
        {**FULL, "base_role": 61, "roles": long, "system_channel": 1, "log": 2}
    )
    guild = town()
    guild.me.top_role = Rank(1, 0)
    panel = await panel_of(guild)
    assert len(list(panel.walk_children())) + 2 <= 40


async def test_approving_a_response_after_the_staff_channel_was_cleared(firebase):
    """The staff channel can now be cleared while on; the button says which setting is missing."""
    saved = {k: v for k, v in CONFIG.items() if k != "log"}
    firebase(f"Booster Role/{GUILD}").set(saved)
    it = press(server([person()]), message=request(response_request()))
    await AutoResponseApprovalView().approve.callback(it)
    assert said(it.followup.send) == module.NO_LOG
    assert firebase(f"Booster Role/{GUILD}").get() == saved


async def test_a_timed_out_panel_keeps_its_buttons_greyed_out():
    view = AutoResponsePanelView(AMY, "active", {"response": "y"})
    view.message = MagicMock(edit=AsyncMock(), delete=AsyncMock())
    await view.on_timeout()
    view.message.edit.assert_awaited_once_with(view=view)
    view.message.delete.assert_not_awaited()
    assert view.setup_button.disabled and view.reset_button.disabled
    await AutoResponsePanelView(AMY, "not_set").on_timeout()
