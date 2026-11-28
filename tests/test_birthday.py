import asyncio
import datetime
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from commands.Birthday import birthday, birthdayEvent
from commands.Birthday import birthdayStore as store
from commands.Birthday.birthdayTexts import characters, characters_dict
from utils import replies
from utils.replies import NO, YES

GUILD, CHANNEL, WEBHOOK, ROLE, MEMBER = 10, 20, 30, 40, 50
UTC = datetime.timezone.utc


def missing():
    return discord.NotFound(MagicMock(status=404), "gone")


@pytest.fixture
async def cog(pool):
    bot = MagicMock()
    bot.pool = pool
    found = birthday.Birthday(bot)
    await found.cog_load()
    return found


def interaction(user=MEMBER):
    found = MagicMock()
    found.user.id = user
    found.guild.id = GUILD
    found.guild.name = "Teyvat"
    found.response.is_done.return_value = False
    found.response.send_message = AsyncMock()
    found.response.edit_message = AsyncMock()
    found.response.defer = AsyncMock()
    found.followup.send = AsyncMock()
    found.edit_original_response = AsyncMock()
    return found


def answer(found):
    """Gives the embed and whether only the member saw it."""
    call = found.response.send_message.await_args
    return call.kwargs["embed"], call.kwargs.get("ephemeral", False)


def refused(found):
    """Gives the text of a refusal, which only the member may see."""
    call = found.response.send_message.await_args
    assert call.kwargs == {"ephemeral": True}
    return call.args[0]


async def asked(command, cog, found, press="yes"):
    """Runs a command up to its confirm question and presses a button; gives the question, its view and the press."""
    task = asyncio.create_task(command.callback(cog, found))
    while not found.response.send_message.await_count:
        await asyncio.sleep(0.01)
    call = found.response.send_message.await_args
    assert call.kwargs["ephemeral"] is True
    view, pressed = call.kwargs["view"], interaction(found.user.id)
    if press:
        await getattr(view, press).callback(pressed)
    else:
        view.stop()
    await task
    return call.args[0], view, pressed


def edited(pressed):
    """Gives what the confirm question was replaced with."""
    call = pressed.response.edit_message.await_args
    assert call.kwargs["view"] is None
    return call.kwargs["content"]


async def saved(pool):
    rows = await pool.fetch(
        """SELECT user_id, month, day, timezone, display_utc_date, fav_character
        FROM birthdays ORDER BY id"""
    )
    return [tuple(row) for row in rows]


async def set_birthday(cog, found, month="March", day="5", **changes):
    choice = discord.app_commands.Choice(
        name=month, value=str(birthday.months.index(month) + 1)
    )
    options = {"timezone": "Asia/Tokyo", "character": "Fischl", **changes}
    await birthday.Birthday.birthday_set.callback(
        cog, found, choice, day, options["timezone"], options["character"]
    )


def test_commands_look_the_same():
    assert birthday.Birthday.__cog_group_name__ == "birthday"
    commands = {
        "sync": "Sync data from Birthday Bot (Admin only)",
        "set": "Set your birth date and timezone",
        "get": "Get the birthday of a member",
        "remove": "Remove your saved birthday",
        "export": "Export the birthdays of this server's members (Admin only)",
        "enable": "Enable birthday wishes in a channel",
        "disable": "Disable birthday wishes in the server",
    }
    for name, description in commands.items():
        command = getattr(birthday.Birthday, f"birthday_{name}")
        assert (command.name, command.description) == (name, description)
        assert command.on_error is not None
    options = birthday.Birthday.birthday_set.parameters
    assert [option.name for option in options] == [
        "month",
        "day",
        "timezone",
        "character",
    ]
    assert [choice.name for choice in options[0].choices] == birthday.months
    described = {
        option.name: option.description
        for name in ("set", "get", "enable")
        for option in getattr(birthday.Birthday, f"birthday_{name}").parameters
    }
    assert described == {
        "month": "The month of your birth date",
        "day": "The day of your birth date",
        "timezone": "The timezone you live in (find yours at https://arilyn.cc)",
        "character": "Your favorite Genshin character, who will wish you a happy birthday",
        "user": "The member whose birthday to show (yourself if not provided)",
        "channel": "The channel to send birthday wishes in",
        "role": "The role to give members on their birthday",
        "create_birthday_thread": "Whether to create a thread under each birthday wish",
    }


async def test_menus_offer_the_first_25_then_what_matches():
    days = await birthday.menu(birthday.days)(None, "")
    assert [(choice.name, choice.value) for choice in days] == [
        (str(day), str(day)) for day in range(1, 26)
    ]
    days = await birthday.menu(birthday.days)(None, "3")
    assert [choice.name for choice in days] == ["3", "13", "23", "30", "31"]
    zones = await birthday.menu(birthday.timezones)(None, "TOKYO")
    assert [choice.value for choice in zones] == ["Asia/Tokyo"]
    assert len(await birthday.menu(characters)(None, "a")) == 25


async def test_sync_adds_the_new_birthdays_and_says_how_many(
    cog, pool, tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "assets").mkdir()
    data = tmp_path / "assets" / "BirthdayBotData.txt"
    data.write_text("Birthdays\n● Mar-05: 1 amber", encoding="utf-8")
    file = MagicMock()
    file.save = AsyncMock(
        side_effect=lambda path: data.write_text(
            "Birthdays\n● Mar-05: 1 amber\n● Jul-09: 2 bennett - Time zone: Asia/Tokyo",
            encoding="utf-8",
        )
    )
    found = interaction()
    await birthday.Birthday.birthday_sync.callback(cog, found, file)
    found.followup.send.assert_awaited_once_with(f"{YES} Added **1** new birthday.")
    assert await saved(pool) == [(2, 7, 9, "Asia/Tokyo", "07-08 15:00", "None")]


async def test_set_saves_the_utc_start_and_answers(cog, pool):
    found = interaction()
    await set_birthday(cog, found)
    assert await saved(pool) == [(MEMBER, 3, 5, "Asia/Tokyo", "03-04 15:00", "Fischl")]
    embed, private = answer(found)
    assert not private
    assert (embed.title, embed.color.value) == ("Birthday Saved", 0x04C607)
    assert embed.description == (
        f"{YES} Your birthday is set to **March 5**. Wishes arrive at 00:00 in "
        "your timezone, **Asia/Tokyo**.\n**Fischl** will be the one to wish you."
    )
    assert "03-04" not in embed.description and "UTC" not in embed.description
    assert embed.thumbnail.url == characters_dict["Fischl"]["icon"]
    assert embed.footer.text == (
        "Missing your favorite character? Join discord.gg/BXkc8CC4uJ and let us know."
    )


async def test_setting_again_replaces_and_moves_to_the_end(cog, pool):
    await set_birthday(cog, interaction(1))
    await set_birthday(cog, interaction(2))
    found = interaction(1)
    await set_birthday(cog, found, "July", "9", character="None")
    assert await saved(pool) == [
        (2, 3, 5, "Asia/Tokyo", "03-04 15:00", "Fischl"),
        (1, 7, 9, "Asia/Tokyo", "07-08 15:00", "None"),
    ]
    embed = answer(found)[0]
    assert not embed.thumbnail
    assert embed.description == (
        f"{YES} Your birthday is set to **July 9**. Wishes arrive at 00:00 in "
        "your timezone, **Asia/Tokyo**."
    )


@pytest.mark.parametrize(
    "month, day, changes, problem",
    [
        (
            "March",
            "5",
            {"timezone": "Mars"},
            "That timezone isn't on the list. Pick one from the menu, or find yours at https://arilyn.cc.",
        ),
        ("March", "32", {}, "That day isn't valid. Pick a day from the menu."),
        ("March", "five", {}, "That day isn't valid. Pick a day from the menu."),
        ("March", "-5", {}, "That day isn't valid. Pick a day from the menu."),
        (
            "March",
            "5",
            {"character": "Nobody"},
            "That character isn't on the list. Pick one from the menu.",
        ),
        (
            "February",
            "30",
            {},
            "**February 30** isn't a calendar date. Pick a day that February has.",
        ),
        (
            "April",
            "31",
            {},
            "**April 31** isn't a calendar date. Pick a day that April has.",
        ),
    ],
)
async def test_set_refuses_what_is_not_on_the_menus(
    cog, pool, month, day, changes, problem
):
    found = interaction()
    await set_birthday(cog, found, month, day, **changes)
    assert refused(found) == f"{NO} {problem}"
    assert await saved(pool) == []


async def test_set_takes_feb_29_and_the_last_days(cog, pool):
    found = interaction(1)
    await set_birthday(cog, found, "February", "29")
    assert answer(found)[0].description == (
        f"{YES} Your birthday is set to **February 29**. Wishes arrive at 00:00 in "
        "your timezone, **Asia/Tokyo**. In years without a February 29, they arrive "
        "on February 28.\n**Fischl** will be the one to wish you."
    )
    await set_birthday(cog, interaction(2), "January", "31")
    assert [row[4] for row in await saved(pool)] == ["02-28 15:00", "01-30 15:00"]


async def test_get_shows_your_own_and_another_members(cog, pool):
    await set_birthday(cog, interaction())
    found = interaction()
    await birthday.Birthday.birthday_get.callback(cog, found)
    embed, private = answer(found)
    assert not private and embed.color.value == 0xF1EE0C
    assert embed.description == (
        ":birthday: Your birthday is **March 5**. Wishes arrive at 00:00 in your "
        "timezone, **Asia/Tokyo**."
    )
    assert embed.thumbnail.url == characters_dict["Fischl"]["icon"]

    found, other = interaction(7), MagicMock(id=MEMBER, mention="<@50>")
    await birthday.Birthday.birthday_get.callback(cog, found, other)
    assert answer(found)[0].description == (
        ":birthday: <@50>'s birthday is **March 5**. Wishes arrive at 00:00 in their "
        "timezone, **Asia/Tokyo**."
    )


async def test_get_says_when_nothing_is_saved(cog):
    found = interaction()
    await birthday.Birthday.birthday_get.callback(cog, found)
    assert refused(found) == (
        f"{NO} You haven't set your birthday yet. Set it with `/birthday set`."
    )

    found, other = interaction(), MagicMock(id=7, mention="<@7>")
    await birthday.Birthday.birthday_get.callback(cog, found, other)
    assert refused(found) == f"{NO} <@7> hasn't set a birthday."


REMOVE = birthday.Birthday.birthday_remove
NO_BIRTHDAY = f"{NO} You don't have a birthday saved. Set one with `/birthday set`."


async def test_remove_asks_first_and_forgets_on_confirm(cog, pool):
    await set_birthday(cog, interaction())
    question, view, pressed = await asked(REMOVE, cog, interaction())
    assert question == (
        "⚠️ Remove your birthday? This deletes your saved date, timezone and favorite "
        "character, and you won't get birthday wishes in any server."
    )
    assert (view.yes.label, view.yes.style) == (
        "Remove Birthday",
        discord.ButtonStyle.danger,
    )
    assert edited(pressed) == (
        f"{YES} Your birthday was removed. You can set it again with `/birthday set`."
    )
    assert await saved(pool) == []


@pytest.mark.parametrize("press", ["no", None])
async def test_remove_keeps_the_birthday_when_cancelled_or_left(cog, pool, press):
    await set_birthday(cog, interaction())
    found = interaction()
    _, _, pressed = await asked(REMOVE, cog, found, press)
    said = edited(pressed) if press else found.edit_original_response.await_args
    assert "nothing was changed" in str(said)
    assert len(await saved(pool)) == 1


async def test_remove_without_a_birthday_says_so_and_asks_nothing(cog):
    found = interaction()
    await REMOVE.callback(cog, found)
    assert refused(found) == NO_BIRTHDAY


async def test_remove_says_so_when_it_was_removed_while_asking(cog, pool):
    await set_birthday(cog, interaction())
    found = interaction()
    task = asyncio.create_task(REMOVE.callback(cog, found))
    while not found.response.send_message.await_count:
        await asyncio.sleep(0.01)
    await store.remove(pool, MEMBER)
    pressed = interaction()
    await found.response.send_message.await_args.kwargs["view"].yes.callback(pressed)
    await task
    assert edited(pressed) == NO_BIRTHDAY


async def test_export_lists_members_here_by_utc_date(cog, pool):
    for user, month, day in ((1, "July", "9"), (2, "March", "5"), (3, "March", "5")):
        await set_birthday(cog, interaction(user), month, day)
    await set_birthday(cog, interaction(4), "February", "29")
    await set_birthday(cog, interaction(5), "January", "1", character="None")
    found = interaction()

    names = {1: "amber", 2: "bennett", 5: "chongyun"}
    found.guild.fetch_member = AsyncMock()
    found.guild.fetch_member.side_effect = lambda user_id: member(names, user_id)
    await birthday.Birthday.birthday_export.callback(cog, found)
    found.response.defer.assert_awaited_once_with(thinking=True)
    file = found.followup.send.await_args.kwargs["file"]
    assert file.filename == "birthday_export.txt"
    assert file.fp.read().decode() == (
        "Birthdays in Teyvat\n\n"
        "● Mar-5 (Asia/Tokyo): 2 bennett | 03-04 15:00 | Fischl\n"
        "● Jul-9 (Asia/Tokyo): 1 amber | 07-08 15:00 | Fischl\n"
        "● Jan-1 (Asia/Tokyo): 5 chongyun | 12-31 15:00 | None\n"
    )


def member(names, user_id):
    if user_id not in names:
        raise missing()
    found = MagicMock()
    found.name = names[user_id]
    return found


async def enable(cog, found, thread=False):
    channel = MagicMock(id=CHANNEL, mention="<#20>")
    channel.create_webhook = AsyncMock(return_value=MagicMock(id=WEBHOOK))
    role = MagicMock(id=ROLE, mention="<@&40>")
    await birthday.Birthday.birthday_enable.callback(cog, found, channel, role, thread)
    return channel


async def places(pool):
    return [tuple(row)[1:] for row in await store.servers(pool)]


async def test_enable_makes_a_webhook_and_replaces_the_old_settings(cog, pool):
    found = interaction()
    channel = await enable(cog, found)
    channel.create_webhook.assert_awaited_once_with(
        name="Birthday Wishes", reason=f"Created by user ID: {MEMBER}"
    )
    assert await places(pool) == [(GUILD, CHANNEL, WEBHOOK, ROLE, False)]
    embed, private = answer(found)
    assert (embed.title, embed.colour.value, private) == (
        "Birthday Wishes Enabled",
        0x00FF00,
        False,
    )
    assert embed.description == (
        f"{YES} Members who set their birthday with `/birthday set` get a wish in "
        "<#20> and <@&40> for the day.\n\n-# Next, make sure <@&40> is below my "
        "highest role, or I can't give it."
    )
    assert embed.timestamp is not None

    found = interaction()
    await enable(cog, found, thread=True)
    assert await places(pool) == [(GUILD, CHANNEL, WEBHOOK, ROLE, True)]
    assert (
        "for the day, with a thread under each wish.\n" in answer(found)[0].description
    )


async def test_enable_refuses_the_everyone_role(cog, pool):
    found = interaction()
    await birthday.Birthday.birthday_enable.callback(
        cog, found, MagicMock(), found.guild.default_role
    )
    assert refused(found) == (
        f"{NO} The everyone role can't be the birthday role. Pick a different role."
    )
    assert await places(pool) == []


async def test_a_failed_webhook_is_explained_and_keeps_the_old_settings(cog, pool):
    await enable(cog, interaction())
    channel = MagicMock(mention="<#21>")
    error = discord.Forbidden(MagicMock(status=403), "Missing Permissions")
    channel.create_webhook = AsyncMock(side_effect=error)
    found = interaction()
    await birthday.Birthday.birthday_enable.callback(
        cog, found, channel, MagicMock(id=ROLE)
    )
    assert refused(found) == (
        f"{NO} I couldn't create a webhook in <#21>. Check that I have the **Manage "
        "Webhooks** permission there and that the channel has room for one more "
        "webhook."
    )
    assert await places(pool) == [(GUILD, CHANNEL, WEBHOOK, ROLE, False)]


async def test_any_other_enable_failure_keeps_the_old_settings(cog, pool):
    await enable(cog, interaction())
    channel = MagicMock()
    channel.create_webhook = AsyncMock(side_effect=RuntimeError("no"))
    with pytest.raises(RuntimeError):
        await birthday.Birthday.birthday_enable.callback(
            cog, interaction(), channel, MagicMock(id=ROLE)
        )
    assert await places(pool) == [(GUILD, CHANNEL, WEBHOOK, ROLE, False)]


DISABLE = birthday.Birthday.birthday_disable
NOT_SET_UP = (
    f"{NO} Birthday wishes aren't set up in this server yet. An admin can turn them "
    "on with `/birthday enable`."
)


async def test_disable_asks_first_and_turns_off_on_confirm(cog, pool):
    await enable(cog, interaction())
    await set_birthday(cog, interaction())
    question, view, pressed = await asked(DISABLE, cog, interaction())
    assert question == (
        "⚠️ Turn off birthday wishes in this server? This deletes the saved wish "
        "channel (<#20>), birthday role (<@&40>) and thread choice. Members' "
        "birthdays are kept."
    )
    assert (view.yes.label, view.yes.style) == ("Turn Off", discord.ButtonStyle.danger)
    assert edited(pressed) == (
        f"{YES} Birthday wishes are turned off. You can turn them on again with "
        "`/birthday enable`."
    )
    assert await places(pool) == []
    assert len(await saved(pool)) == 1


@pytest.mark.parametrize("press", ["no", None])
async def test_disable_keeps_the_settings_when_cancelled_or_left(cog, pool, press):
    await enable(cog, interaction())
    found = interaction()
    _, _, pressed = await asked(DISABLE, cog, found, press)
    said = edited(pressed) if press else found.edit_original_response.await_args
    assert "nothing was changed" in str(said)
    assert await places(pool) == [(GUILD, CHANNEL, WEBHOOK, ROLE, False)]


async def test_disable_when_wishes_are_off_says_so_and_asks_nothing(cog):
    found = interaction()
    await DISABLE.callback(cog, found)
    assert refused(found) == NOT_SET_UP


async def test_disable_says_so_when_it_was_turned_off_while_asking(cog, pool):
    await enable(cog, interaction())
    found = interaction()
    task = asyncio.create_task(DISABLE.callback(cog, found))
    while not found.response.send_message.await_count:
        await asyncio.sleep(0.01)
    await store.disable(pool, GUILD)
    pressed = interaction()
    await found.response.send_message.await_args.kwargs["view"].yes.callback(pressed)
    await task
    assert edited(pressed) == NOT_SET_UP


async def test_confirm_buttons_turn_other_members_away(cog, pool):
    await enable(cog, interaction())
    found, other = interaction(), interaction(7)
    task = asyncio.create_task(DISABLE.callback(cog, found))
    while not found.response.send_message.await_count:
        await asyncio.sleep(0.01)
    view = found.response.send_message.await_args.kwargs["view"]
    assert not await view.interaction_check(other)
    assert refused(other) == replies.NOT_YOURS
    view.stop()
    await task
    assert await places(pool) == [(GUILD, CHANNEL, WEBHOOK, ROLE, False)]


async def test_errors_never_show_the_error_text(cog, caplog):
    found = interaction()
    error = discord.app_commands.CommandInvokeError(MagicMock(), RuntimeError("boom"))
    await cog.birthday_error(found, error)
    assert refused(found) == replies.WENT_WRONG
    assert "boom" not in replies.WENT_WRONG
    assert caplog.records[-1].exc_info[1] is error


async def test_errors_after_a_deferred_reply_are_sent_as_a_followup(cog):
    found = interaction()
    found.response.is_done.return_value = True
    await cog.birthday_error(found, RuntimeError("boom"))
    found.followup.send.assert_awaited_once_with(replies.WENT_WRONG, ephemeral=True)
    found.response.send_message.assert_not_awaited()


async def test_permission_errors_name_the_permission(cog):
    found = interaction()
    missing_permissions = discord.app_commands.MissingPermissions(["administrator"])
    await cog.birthday_error(found, missing_permissions)
    assert refused(found) == (
        f"{NO} You need the **Administrator** permission to use this."
    )
    found = interaction()
    await cog.birthday_error(
        found, discord.app_commands.BotMissingPermissions(["manage_webhooks"])
    )
    assert (
        refused(found) == f"{NO} I need the **Manage Webhooks** permission to do this."
    )


# The wishes


class Server:
    """A server with one member, a role and a webhook, recording what happens."""

    def __init__(self, bot, guild_id=GUILD, has_role=False):
        self.role = MagicMock(id=ROLE)
        self.member = MagicMock(id=MEMBER, mention="<@50>", display_name="Mona")
        self.member.name = "mona"
        self.member.roles = [self.role] if has_role else []
        self.member.add_roles = AsyncMock()
        self.member.remove_roles = AsyncMock()
        self.member.send = AsyncMock()
        self.message = MagicMock(jump_url="https://discord.com/x")
        self.message.add_reaction = AsyncMock()
        self.message.create_thread = AsyncMock()
        self.webhook = MagicMock()
        self.webhook.send = AsyncMock(return_value=self.message)
        self.guild = MagicMock(id=guild_id)
        self.guild.name = "Teyvat"
        self.guild.get_role = lambda role_id: self.role if role_id == ROLE else None
        self.guild.fetch_member = AsyncMock(side_effect=self.fetch)
        bot.get_guild = lambda found: self.guild if found == guild_id else None
        bot.fetch_webhook = AsyncMock(side_effect=self.fetch_webhook)

    async def fetch(self, user_id):
        if user_id != MEMBER:
            raise missing()
        return self.member

    async def fetch_webhook(self, webhook_id):
        assert webhook_id == WEBHOOK
        return self.webhook


@pytest.fixture
async def wishes(pool, no_loops):
    bot = MagicMock()
    bot.pool = pool
    found = birthdayEvent.BirthdayCog(bot)
    await found.cog_load()
    await store.enable(pool, GUILD, CHANNEL, WEBHOOK, ROLE, False)
    return found


def at(month, day, hour=15, minute=0):
    return datetime.datetime(2026, month, day, hour, minute, 7, tzinfo=UTC)


async def born(pool, date="03-04 15:00", character="Fischl", user=MEMBER):
    await store.save(pool, user, 3, 5, "Asia/Tokyo", date, character)


async def test_wish_posts_gives_the_role_and_dms(wishes, pool):
    await born(pool)
    server = Server(wishes.bot)
    await wishes.check(at(3, 4))

    sent = server.webhook.send.await_args.kwargs
    assert sent["content"] == (
        ":birthday: Happy birthday to <@50>! Enjoy your special day!"
    )
    assert (sent["username"], sent["avatar_url"], sent["wait"]) == (
        "Fischl",
        characters_dict["Fischl"]["icon"],
        True,
    )
    line = characters_dict["Fischl"]["line"].replace("USER", "**Mona**")
    assert sent["embed"].description == line
    assert sent["embed"].footer.text == (
        'Use "/birthday set" to have your favorite character celebrate your birthday with you!'
    )
    server.message.add_reaction.assert_awaited_once_with("🎂")
    server.message.create_thread.assert_not_awaited()
    server.member.add_roles.assert_awaited_once_with(server.role)

    dm = server.member.send.await_args.kwargs
    assert dm["embed"].title == "Happy Birthday! 🎉🎂🥳"
    assert dm["embed"].description == (
        "Happy birthday, <@50>! **Teyvat** and its staff team wish you a fantastic "
        "day. May your special day be as amazing as you are!\n\n*PS: **Fischl** has "
        "something to say to you... :eyes:*"
    )
    assert dm["embed"].thumbnail.url == characters_dict["Fischl"]["icon"]
    assert dm["embed"].footer.text == (
        "You received this DM because you've set your birthday and Teyvat has "
        "birthday wishes turned on."
    )
    button = dm["view"].children[0]
    assert (button.label, button.url, button.style) == (
        "Read Fischl's Message",
        "https://discord.com/x",
        discord.ButtonStyle.link,
    )


async def test_no_favorite_gets_a_random_character_and_another_footer(
    wishes, pool, monkeypatch
):
    await born(pool, character="None")
    server = Server(wishes.bot)
    monkeypatch.setattr(birthdayEvent.random, "choice", lambda found: found[3])
    await wishes.check(at(3, 4))
    sent = server.webhook.send.await_args.kwargs
    assert sent["username"] == characters[3]
    assert sent["embed"].footer.text == (
        'Use "/birthday set" to choose your timezone and favorite character!'
    )


async def test_thread_is_opened_where_the_server_asked(wishes, pool):
    await store.enable(pool, GUILD, CHANNEL, WEBHOOK, ROLE, True)
    await born(pool)
    server = Server(wishes.bot)
    await wishes.check(at(3, 4))
    server.message.create_thread.assert_awaited_once_with(
        name="Wish mona a Happy Birthday 🎉"
    )


@pytest.mark.parametrize(
    "now", [at(3, 4, 15, 15), at(3, 4, 14), at(3, 3), at(4, 4), at(3, 6)]
)
async def test_nothing_happens_at_other_times(wishes, pool, now):
    await born(pool)
    server = Server(wishes.bot)
    await wishes.check(now)
    server.guild.fetch_member.assert_not_awaited()


async def test_feb_29_is_wished_in_a_leap_year(wishes, pool):
    await born(pool, "02-29 01:00")
    server = Server(wishes.bot)
    await wishes.check(datetime.datetime(2028, 2, 28, 1, 0, tzinfo=UTC))
    server.webhook.send.assert_not_awaited()
    await wishes.check(datetime.datetime(2028, 2, 29, 1, 0, tzinfo=UTC))
    server.webhook.send.assert_awaited_once()
    server = Server(wishes.bot, has_role=True)
    await wishes.check(datetime.datetime(2028, 3, 1, 1, 30, tzinfo=UTC))
    server.member.remove_roles.assert_awaited_once_with(server.role)


async def test_feb_29_is_wished_on_feb_28_in_other_years(wishes, pool):
    await born(pool, "02-29 01:00")
    server = Server(wishes.bot)
    await wishes.check(at(2, 27, 1))
    await wishes.check(at(2, 28, 2))
    await wishes.check(at(3, 1, 1))
    server.webhook.send.assert_not_awaited()
    await wishes.check(at(2, 28, 1))
    server.webhook.send.assert_awaited_once()
    server.member.add_roles.assert_awaited_once_with(server.role)


async def test_feb_29_role_is_taken_back_on_march_1_in_other_years(wishes, pool):
    await born(pool, "02-29 01:00")
    server = Server(wishes.bot, has_role=True)
    await wishes.check(at(3, 1, 1, 45))
    server.member.remove_roles.assert_awaited_once_with(server.role)
    server.webhook.send.assert_not_awaited()


async def test_feb_28_is_wished_once_beside_a_feb_29(wishes, pool):
    await born(pool, "02-28 01:00")
    await born(pool, "02-29 01:00", user=77)
    server = Server(wishes.bot)
    await wishes.check(at(2, 28, 1))
    assert [call.args[0] for call in server.guild.fetch_member.await_args_list] == [
        MEMBER,
        77,
    ]


async def test_an_unreadable_date_is_skipped(wishes, pool):
    await born(pool, "02-30 01:00")
    server = Server(wishes.bot)
    await wishes.check(at(3, 1, 1))
    server.guild.fetch_member.assert_not_awaited()


async def test_members_elsewhere_and_servers_the_bot_left_are_skipped(wishes, pool):
    await born(pool, user=77)
    await born(pool)
    await store.enable(pool, 999, CHANNEL, WEBHOOK, ROLE, False)
    server = Server(wishes.bot)
    await wishes.check(at(3, 4))
    assert [call.args for call in server.guild.fetch_member.await_args_list] == [
        (77,),
        (MEMBER,),
    ]
    server.webhook.send.assert_awaited_once()


async def test_a_wish_that_cannot_be_sent_still_gives_the_role_but_no_dm(wishes, pool):
    await born(pool)
    server = Server(wishes.bot)
    server.webhook.send.side_effect = RuntimeError("deleted")
    await wishes.check(at(3, 4))
    server.member.add_roles.assert_awaited_once_with(server.role)
    server.member.send.assert_not_awaited()


async def test_no_dm_without_the_role(wishes, pool):
    await born(pool)
    server = Server(wishes.bot)
    server.guild.get_role = lambda role_id: None
    await wishes.check(at(3, 4))
    server.webhook.send.assert_awaited_once()
    server.member.send.assert_not_awaited()

    server = Server(wishes.bot)
    server.member.add_roles.side_effect = RuntimeError("too high")
    await wishes.check(at(3, 4))
    server.member.send.assert_not_awaited()


async def test_one_failure_does_not_stop_the_next_member(wishes, pool):
    await born(pool, user=77)
    await born(pool)
    server = Server(wishes.bot)
    server.guild.fetch_member.side_effect = lambda user_id: (
        (_ for _ in ()).throw(RuntimeError("discord is down"))
        if user_id == 77
        else server.member
    )
    await wishes.check(at(3, 4))
    server.member.add_roles.assert_awaited_once()


@pytest.mark.parametrize("minute", [0, 15, 30, 45])
async def test_role_is_taken_back_in_the_same_hour_a_day_later(wishes, pool, minute):
    await born(pool)
    server = Server(wishes.bot, has_role=True)
    await wishes.check(at(3, 5, 15, minute))
    server.member.remove_roles.assert_awaited_once_with(server.role)
    server.webhook.send.assert_not_awaited()


async def test_role_stays_when_the_member_lost_it_or_the_hour_differs(wishes, pool):
    await born(pool)
    server = Server(wishes.bot)
    await wishes.check(at(3, 5))
    server.member.remove_roles.assert_not_awaited()
    server = Server(wishes.bot, has_role=True)
    await wishes.check(at(3, 5, 16))
    server.guild.fetch_member.assert_not_awaited()


@pytest.mark.parametrize(
    "date,now",
    [
        ("03-31 15:00", at(4, 1)),
        ("12-31 15:00", at(1, 1)),
        ("02-28 15:00", at(3, 1)),
        ("02-28 15:00", datetime.datetime(2028, 2, 29, 15, 0, tzinfo=UTC)),
    ],
)
async def test_role_is_taken_back_across_a_month_end(wishes, pool, date, now):
    await born(pool, date)
    server = Server(wishes.bot, has_role=True)
    await wishes.check(now)
    server.member.remove_roles.assert_awaited_once_with(server.role)
    server.webhook.send.assert_not_awaited()


async def test_each_quarter_is_checked_once(wishes, monkeypatch):
    seen = []
    wishes.check = AsyncMock(side_effect=lambda now: seen.append(now.minute))

    class Clock(datetime.datetime):
        minute_now = 0

        @classmethod
        def now(cls, tz=None):
            return cls(2026, 3, 4, 15, cls.minute_now, 30, tzinfo=tz)

    monkeypatch.setattr(birthdayEvent.datetime, "datetime", Clock)
    for minute in (0, 0, 1, 14, 15, 15, 30, 45, 46):
        Clock.minute_now = minute
        await wishes.birthday_task.coro(wishes)
    assert seen == [0, 15, 30, 45]


async def test_a_failed_check_does_not_end_the_loop(wishes, monkeypatch):
    wishes.check = AsyncMock(side_effect=RuntimeError("database is down"))
    monkeypatch.setattr(birthdayEvent, "MINUTES", range(60))
    await wishes.birthday_task.coro(wishes)
    wishes.check.assert_awaited_once()


async def test_help_reads_the_servers_settings(pool):
    await store.create(pool)
    assert await store.server(pool, GUILD) is None
    await store.enable(pool, GUILD, CHANNEL, WEBHOOK, ROLE, True)
    found = await store.server(pool, GUILD)
    assert (found["channel_id"], found["role_id"]) == (CHANNEL, ROLE)
