import asyncio
import datetime
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord.ui import TextDisplay

from commands.Birthday import birthday, birthdayEvent
from commands.Birthday import birthdayStore as store
from commands.Birthday.birthdayTexts import characters, characters_dict
from shared.Utility import panels
from tests.pressing import control, press, use
from utils import replies
from utils.replies import NO, YES

GUILD, CHANNEL, WEBHOOK, ROLE, MEMBER = 10, 20, 30, 40, 50
OTHER, BOT = 21, 60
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
        for name in ("set", "get")
        for option in getattr(birthday.Birthday, f"birthday_{name}").parameters
    }
    assert described == {
        "month": "The month of your birth date",
        "day": "The day of your birth date",
        "timezone": "The timezone you live in (find yours at https://arilyn.cc)",
        "character": "Your favorite Genshin character, who will wish you a happy birthday",
        "user": "The member whose birthday to show (yourself if not provided)",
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


@pytest.mark.parametrize(
    "typed, name",
    [
        ("Asia/Tokyo", "Asia/Tokyo"),
        ("asia/tokyo", "Asia/Tokyo"),
        (" ASIA/TOKYO ", "Asia/Tokyo"),
        ("america/los angeles", "America/Los_Angeles"),
        ("europe/berlin", "Europe/Berlin"),
        ("Mars", None),
        ("UTC+8", None),
        ("8", None),
        ("utc", None),
        ("", None),
    ],
)
def test_a_timezone_is_read_in_any_case_and_saved_by_its_name(typed, name):
    assert birthday.zone_name(typed) == name


def test_every_timezone_on_the_menu_is_still_taken_as_it_is():
    assert [birthday.zone_name(name) for name in birthday.timezones] == (
        birthday.timezones
    )


async def test_set_saves_a_typed_timezone_by_its_name(cog, pool):
    found = interaction()
    await set_birthday(cog, found, timezone="asia/tokyo")
    assert await saved(pool) == [(MEMBER, 3, 5, "Asia/Tokyo", "03-04 15:00", "Fischl")]
    assert "**Asia/Tokyo**" in answer(found)[0].description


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
    if press:
        assert "nothing was changed" in str(edited(pressed))
    else:
        assert list(found.edit_original_response.await_args.kwargs) == ["view"]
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


# The settings panel


class Role:
    """A role of the server, placed below the bot's highest role unless told otherwise."""

    def __init__(self, role_id, guild, position=1, managed=False, default=False):
        self.id, self.guild, self.position = role_id, guild, position
        self.managed, self.default = managed, default
        self.mention = f"<@&{role_id}>"

    def is_default(self):
        return self.default

    def __ge__(self, other):
        return self.position >= other.position


class Hall:
    """A server with two channels and a few roles, in which the bot may do anything, and the webhooks in it."""

    def __init__(self, pool):
        self.guild = MagicMock(id=GUILD)
        self.guild.name = "Teyvat"
        me = self.guild.me
        me.guild = self.guild
        me.guild_permissions = discord.Permissions.all()
        me.top_role = Role(1, self.guild, position=10)
        self.channels = {one: self.channel(one) for one in (CHANNEL, OTHER)}
        self.roles = {
            ROLE: Role(ROLE, self.guild),
            41: Role(41, self.guild),
            42: Role(42, self.guild, position=10),
            43: Role(43, self.guild, managed=True),
            GUILD: Role(GUILD, self.guild, position=0, default=True),
        }
        self.guild.get_channel = self.guild.get_channel_or_thread = self.channels.get
        self.guild.get_role = self.roles.get
        self.webhooks, self.next_id = {}, WEBHOOK
        self.bot = MagicMock(pool=pool)
        self.bot.user.id = BOT
        self.bot.fetch_webhook = AsyncMock(side_effect=self.fetch_webhook)

    def channel(self, channel_id):
        made = MagicMock(
            spec=discord.TextChannel, id=channel_id, mention=f"<#{channel_id}>"
        )
        made.permissions_for.return_value = discord.Permissions.all()
        made.create_webhook = AsyncMock(
            side_effect=lambda **_: self.webhook(channel_id)
        )
        return made

    def webhook(self, channel_id, user=BOT):
        """Puts a webhook in a channel, as the bot's own unless told otherwise."""
        made = MagicMock(id=self.next_id, channel_id=channel_id, guild_id=GUILD)
        made.user = SimpleNamespace(id=user)
        made.delete = AsyncMock(side_effect=lambda **_: self.webhooks.pop(made.id))
        self.webhooks[made.id] = made
        self.next_id += 1
        return made

    async def fetch_webhook(self, webhook_id):
        if webhook_id not in self.webhooks:
            raise missing()
        return self.webhooks[webhook_id]

    def press(self, user=MEMBER, webhooks=True):
        """A press by a member of the server, who has Manage Webhooks unless told otherwise."""
        it = press(user, guild=self.guild, client=self.bot)
        it.permissions = discord.Permissions(manage_webhooks=webhooks)
        return it

    async def open(self, cog, user=MEMBER):
        """Runs /birthday settings; gives the panel."""
        it = self.press(user)
        await birthday.Birthday.birthday_settings.callback(cog, it)
        sent = it.followup.send.await_args.kwargs
        assert sent["ephemeral"] is True
        return sent["view"]

    async def on(self, pool, thread=False):
        """Turns wishes on as a server set up before the panel has them: a row and its webhook."""
        webhook = self.webhook(CHANNEL)
        await store.enable(pool, GUILD, CHANNEL, webhook.id, ROLE, thread)

    async def pick(self, panel, placeholder, picked_id, **who):
        """Picks a role or channel in one of the panel's selects; gives the press."""
        it, select = self.press(**who), control(panel, placeholder)
        select._values = [SimpleNamespace(id=picked_id)]
        await use(panel, select, it)
        return it

    async def push(self, panel, label, **who):
        """Presses one of the panel's buttons; gives the press."""
        it = self.press(**who)
        await use(panel, control(panel, label), it)
        return it

    async def turn_off(self, panel, answer="yes"):
        """Presses Turn Off and answers its question; gives the question and the answering press."""
        it = self.press()
        task = asyncio.create_task(use(panel, control(panel, "Turn Off"), it))
        while not it.followup.send.await_count:
            await asyncio.sleep(0.01)
        call = it.followup.send.await_args
        assert call.kwargs["ephemeral"] is True
        pressed = self.press()
        await getattr(call.kwargs["view"], answer).callback(pressed)
        await task
        return call.args[0], pressed


@pytest.fixture
async def hall(pool):
    """A server for the panel tests; the panels opened in it are ended afterwards."""
    opened = []
    original = panels.Panel.__init__

    def remember(self, interaction):
        original(self, interaction)
        opened.append(self)

    panels.Panel.__init__ = remember
    yield Hall(pool)
    panels.Panel.__init__ = original
    for panel in opened:
        panel.retire()


def texts(panel):
    """Gives the panel as it reads from top to bottom: the title with On or Off, what wishes do, then a text per setting and note."""
    head, intro, body = (
        i.content for i in panel.walk_children() if isinstance(i, TextDisplay)
    )
    return [head, intro, *re.split(r"\n(?=\*)", body)]


def labels(panel):
    """Gives the labels of the panel's buttons and the placeholders of its selects, from top to bottom."""
    return [
        getattr(i, "label", None) or i.placeholder
        for i in panel.walk_children()
        if hasattr(i, "disabled")
    ]


def said(it):
    """Gives the one refusal a press was answered with, which only the member may see."""
    it.followup.send.assert_awaited_once()
    call = it.followup.send.await_args
    assert call.kwargs == {"ephemeral": True}
    return call.args[0]


async def places(pool):
    return [tuple(row)[1:] for row in await store.servers(pool)]


INTRO = (
    "On their birthday, members who used `/birthday set` get a wish from a Genshin"
    " character in the wish channel, a DM and the birthday role for the day."
)
NOT_SET = "Not set"
PICK = "*Pick a wish channel and a birthday role, then press **Turn On**.*"
CHANNEL_MENU, ROLE_MENU = "Select the wish channel", "Select the birthday role"
OFF = [
    f"## 🎂 Birthday Wishes\n{NO} **Off**",
    INTRO,
    f"**Wish Channel:** {NOT_SET}",
    f"**Birthday Role:** {NOT_SET}",
    f"**Thread Under Each Wish:** {NO} Off",
    PICK,
]
ON = [
    f"## 🎂 Birthday Wishes\n{YES} **On**",
    INTRO,
    "**Wish Channel:** <#20>",
    "**Birthday Role:** <@&40>",
    f"**Thread Under Each Wish:** {NO} Off",
]


def test_the_settings_command_replaces_enable_and_disable():
    command = birthday.Birthday.birthday_settings
    assert (command.name, command.description) == (
        "settings",
        "Set up and manage birthday wishes in this server",
    )
    assert command.parameters == [] and command.on_error is not None
    names = {one.name for one in birthday.Birthday.__cog_app_commands__}
    assert names == {"sync", "set", "get", "remove", "export", "settings"}


@pytest.mark.parametrize("lacking", ["manage_guild", "manage_channels"])
async def test_settings_needs_manage_server_and_manage_channels(lacking):
    allowed = {"manage_guild": True, "manage_channels": True, lacking: False}
    found = MagicMock(permissions=discord.Permissions(**allowed))
    (check,) = birthday.Birthday.birthday_settings.checks
    with pytest.raises(discord.app_commands.MissingPermissions) as refusal:
        check(found)
    assert refusal.value.missing_permissions == [lacking]
    found.permissions = discord.Permissions(manage_guild=True, manage_channels=True)
    assert check(found)


async def test_a_server_without_wishes_opens_turned_off_with_nothing_picked(cog, hall):
    panel = await hall.open(cog)
    assert texts(panel) == OFF
    assert labels(panel) == [
        "Turn On",
        CHANNEL_MENU,
        ROLE_MENU,
        "Turn On Threads",
    ]
    channel, role = control(panel, CHANNEL_MENU), control(panel, ROLE_MENU)
    assert (channel.min_values, channel.max_values, channel.default_values) == (
        1,
        1,
        [],
    )
    assert (role.min_values, role.max_values, role.default_values) == (1, 1, [])
    assert channel.channel_types == [
        discord.ChannelType.text,
        discord.ChannelType.news,
    ]


async def test_turn_on_asks_for_a_channel_and_a_role_first(cog, hall, pool):
    panel = await hall.open(cog)
    refusal = (
        f"{NO} Pick a wish channel and a birthday role first, then press **Turn On**."
    )
    assert said(await hall.push(panel, "Turn On")) == refusal
    await hall.pick(panel, CHANNEL_MENU, CHANNEL)
    assert said(await hall.push(panel, "Turn On")) == refusal
    assert await places(pool) == [] and hall.webhooks == {}
    assert texts(panel)[2:4] == [
        "**Wish Channel:** <#20>",
        f"**Birthday Role:** {NOT_SET}",
    ]


async def test_picking_a_channel_and_a_role_then_turn_on_saves_them(cog, hall, pool):
    panel = await hall.open(cog)
    it = await hall.pick(panel, CHANNEL_MENU, CHANNEL)
    it.followup.send.assert_not_awaited()
    await hall.pick(panel, ROLE_MENU, ROLE)
    assert await places(pool) == []
    assert texts(panel) == OFF[:2] + ON[2:] + OFF[5:]
    assert [one.id for one in control(panel, CHANNEL_MENU).default_values] == [CHANNEL]
    assert [one.id for one in control(panel, ROLE_MENU).default_values] == [ROLE]

    it = await hall.push(panel, "Turn On")
    it.followup.send.assert_not_awaited()
    hall.channels[CHANNEL].create_webhook.assert_awaited_once_with(
        name="Birthday Wishes", reason=f"Created by user ID: {MEMBER}"
    )
    assert await places(pool) == [(GUILD, CHANNEL, WEBHOOK, ROLE, False)]
    assert texts(panel) == ON
    assert labels(panel) == [
        "Turn Off",
        CHANNEL_MENU,
        ROLE_MENU,
        "Turn On Threads",
    ]


async def test_a_thread_choice_made_while_off_is_saved_by_turn_on(cog, hall, pool):
    panel = await hall.open(cog)
    await hall.push(panel, "Turn On Threads")
    assert texts(panel)[4] == f"**Thread Under Each Wish:** {YES} On"
    await hall.push(panel, "Turn Off Threads")
    await hall.push(panel, "Turn On Threads")
    await hall.pick(panel, CHANNEL_MENU, CHANNEL)
    await hall.pick(panel, ROLE_MENU, ROLE)
    await hall.push(panel, "Turn On")
    assert await places(pool) == [(GUILD, CHANNEL, WEBHOOK, ROLE, True)]


async def test_what_was_picked_before_is_not_kept_for_the_next_turn_on(cog, hall, pool):
    panel = await hall.open(cog)
    await hall.pick(panel, CHANNEL_MENU, CHANNEL)
    await hall.pick(panel, ROLE_MENU, ROLE)
    await hall.push(panel, "Turn On")
    await hall.turn_off(panel)
    assert texts(panel) == OFF
    assert said(await hall.push(panel, "Turn On")).startswith(f"{NO} Pick a wish")
    assert await places(pool) == []


async def test_turn_on_refuses_a_member_without_manage_webhooks(cog, hall, pool):
    panel = await hall.open(cog)
    await hall.pick(panel, CHANNEL_MENU, CHANNEL)
    await hall.pick(panel, ROLE_MENU, ROLE)
    it = await hall.push(panel, "Turn On", webhooks=False)
    assert said(it) == (
        f"{NO} You need the **Manage Webhooks** permission to change these settings."
    )
    assert await places(pool) == [] and hall.webhooks == {}
    assert texts(panel) == OFF[:2] + ON[2:] + OFF[5:]


async def test_turn_on_checks_again_what_was_picked_a_while_ago(cog, hall, pool):
    panel = await hall.open(cog)
    await hall.pick(panel, CHANNEL_MENU, CHANNEL)
    await hall.pick(panel, ROLE_MENU, ROLE)
    hall.roles[ROLE].position = 10
    assert said(await hall.push(panel, "Turn On")) == (
        f"{NO} I can't give or remove <@&40> because it is not below my highest role."
        " Move my role above it in the server's role list."
    )
    hall.roles[ROLE].position = 1
    hall.channels[CHANNEL].permissions_for.return_value = discord.Permissions(
        view_channel=True
    )
    assert said(await hall.push(panel, "Turn On")) == (
        f"{NO} I can't use <#20>. I need the **Manage Webhooks** permission there."
    )
    del hall.channels[CHANNEL]
    assert said(await hall.push(panel, "Turn On")).startswith(f"{NO} Pick a wish")
    assert await places(pool) == [] and hall.webhooks == {}


@pytest.mark.parametrize("thread", [False, True])
async def test_a_server_set_up_before_the_panel_opens_with_its_values(
    cog, hall, pool, thread
):
    await hall.on(pool, thread)
    panel = await hall.open(cog)
    assert texts(panel) == ON[:4] + [
        f"**Thread Under Each Wish:** {panels.state(thread)}"
    ]
    assert labels(panel) == [
        "Turn Off",
        CHANNEL_MENU,
        ROLE_MENU,
        "Turn Off Threads" if thread else "Turn On Threads",
    ]
    assert [one.id for one in control(panel, CHANNEL_MENU).default_values] == [CHANNEL]
    assert [one.id for one in control(panel, ROLE_MENU).default_values] == [ROLE]
    assert await places(pool) == [(GUILD, CHANNEL, WEBHOOK, ROLE, thread)]
    assert list(hall.webhooks) == [WEBHOOK]


async def test_a_deleted_channel_or_role_and_a_role_too_high_are_pointed_out(
    cog, hall, pool
):
    await hall.on(pool)
    hall.roles[ROLE].position = 10
    panel = await hall.open(cog)
    assert texts(panel)[3] == (
        f"**Birthday Role:** <@&40>\n{NO} I can't give or remove <@&40> because it "
        "is not below my highest role. Move my role above it in the server's role "
        "list."
    )
    del hall.roles[ROLE], hall.channels[CHANNEL], hall.webhooks[WEBHOOK]
    await panel.refresh()
    assert texts(panel)[2:4] == [
        f"**Wish Channel:** {NO} I couldn't find that channel. Pick another one.",
        f"**Birthday Role:** {NO} I couldn't find that role. Pick another one.",
    ]
    assert control(panel, CHANNEL_MENU).default_values == []
    assert control(panel, ROLE_MENU).default_values == []
    assert "Repair Webhook" not in labels(panel)

    await hall.pick(panel, CHANNEL_MENU, OTHER)
    await hall.pick(panel, ROLE_MENU, 41)
    assert await places(pool) == [(GUILD, OTHER, WEBHOOK + 1, 41, False)]
    assert texts(panel)[2:4] == ["**Wish Channel:** <#21>", "**Birthday Role:** <@&41>"]


async def test_a_channel_i_lost_my_permissions_in_is_pointed_out(cog, hall, pool):
    await hall.on(pool, thread=True)
    hall.channels[CHANNEL].permissions_for.return_value = discord.Permissions(
        view_channel=True, manage_webhooks=True
    )
    panel = await hall.open(cog)
    assert texts(panel)[2] == (
        f"**Wish Channel:** <#20>\n{NO} I can't use <#20>. I need the **Create "
        "Public Threads** permission there."
    )


async def test_picking_another_channel_moves_the_webhook(cog, hall, pool):
    await hall.on(pool, thread=True)
    before = await store.server(pool, GUILD)
    panel = await hall.open(cog)
    it = await hall.pick(panel, CHANNEL_MENU, OTHER)
    it.followup.send.assert_not_awaited()
    hall.channels[OTHER].create_webhook.assert_awaited_once_with(
        name="Birthday Wishes", reason=f"Created by user ID: {MEMBER}"
    )
    assert await places(pool) == [(GUILD, OTHER, WEBHOOK + 1, ROLE, True)]
    assert (await store.server(pool, GUILD))["id"] == before["id"]
    assert list(hall.webhooks) == [WEBHOOK + 1]
    assert texts(panel)[2] == "**Wish Channel:** <#21>"


async def test_picking_the_same_channel_makes_no_second_webhook(cog, hall, pool):
    await hall.on(pool)
    panel = await hall.open(cog)
    await hall.pick(panel, CHANNEL_MENU, CHANNEL)
    hall.channels[CHANNEL].create_webhook.assert_not_awaited()
    assert await places(pool) == [(GUILD, CHANNEL, WEBHOOK, ROLE, False)]
    assert list(hall.webhooks) == [WEBHOOK]


async def test_a_webhook_someone_else_made_is_not_deleted(cog, hall, pool):
    theirs = hall.webhook(CHANNEL, user=999)
    await store.enable(pool, GUILD, CHANNEL, theirs.id, ROLE, False)
    panel = await hall.open(cog)
    await hall.pick(panel, CHANNEL_MENU, OTHER)
    await hall.turn_off(panel)
    theirs.delete.assert_not_awaited()
    assert list(hall.webhooks) == [WEBHOOK]


@pytest.mark.parametrize(
    "allowed, thread, needed",
    [
        ({"manage_webhooks": True}, False, "View Channel"),
        ({"view_channel": True, "send_messages": True}, False, "Manage Webhooks"),
        (
            {"view_channel": True, "manage_webhooks": True},
            True,
            "Create Public Threads",
        ),
        ({}, True, "View Channel, Manage Webhooks, Create Public Threads"),
    ],
)
async def test_a_channel_i_cannot_post_wishes_in_is_refused(
    cog, hall, pool, allowed, thread, needed
):
    await hall.on(pool, thread)
    hall.channels[OTHER].permissions_for.return_value = discord.Permissions(**allowed)
    panel = await hall.open(cog)
    it = await hall.pick(panel, CHANNEL_MENU, OTHER)
    assert (
        said(it) == f"{NO} I can't use <#21>. I need the **{needed}** permission there."
    )
    hall.channels[OTHER].create_webhook.assert_not_awaited()
    assert await places(pool) == [(GUILD, CHANNEL, WEBHOOK, ROLE, thread)]
    assert texts(panel)[2] == "**Wish Channel:** <#20>"


async def test_a_channel_needs_no_thread_permission_while_threads_are_off(
    cog, hall, pool
):
    await hall.on(pool)
    hall.channels[OTHER].permissions_for.return_value = discord.Permissions(
        view_channel=True, manage_webhooks=True
    )
    panel = await hall.open(cog)
    await hall.pick(panel, CHANNEL_MENU, OTHER)
    assert await places(pool) == [(GUILD, OTHER, WEBHOOK + 1, ROLE, False)]
    assert said(await hall.push(panel, "Turn On Threads")) == (
        f"{NO} I can't use <#21>. I need the **Create Public Threads** permission "
        "there."
    )
    assert await places(pool) == [(GUILD, OTHER, WEBHOOK + 1, ROLE, False)]


async def test_a_member_without_manage_webhooks_can_only_turn_wishes_off(
    cog, hall, pool
):
    await hall.on(pool)
    panel = await hall.open(cog)
    it = await hall.pick(panel, CHANNEL_MENU, OTHER, webhooks=False)
    assert said(it) == (
        f"{NO} You need the **Manage Webhooks** permission to change these settings."
    )
    hall.channels[OTHER].create_webhook.assert_not_awaited()
    assert await places(pool) == [(GUILD, CHANNEL, WEBHOOK, ROLE, False)]
    for it in (
        await hall.pick(panel, ROLE_MENU, 41, webhooks=False),
        await hall.push(panel, "Turn On Threads", webhooks=False),
    ):
        assert said(it).startswith(f"{NO} You need the **Manage Webhooks**")
    assert await places(pool) == [(GUILD, CHANNEL, WEBHOOK, ROLE, False)]
    await hall.turn_off(panel)
    assert await places(pool) == []


async def test_a_webhook_that_cannot_be_made_is_explained_and_keeps_the_settings(
    cog, hall, pool, caplog
):
    await hall.on(pool)
    error = discord.Forbidden(MagicMock(status=403), "Missing Permissions")
    hall.channels[OTHER].create_webhook.side_effect = error
    panel = await hall.open(cog)
    it = await hall.pick(panel, CHANNEL_MENU, OTHER)
    assert said(it) == (
        f"{NO} I couldn't create a webhook in <#21>. Check that I have the **Manage "
        "Webhooks** permission there and that the channel has room for one more "
        "webhook."
    )
    assert "could not create a webhook" in caplog.text
    assert await places(pool) == [(GUILD, CHANNEL, WEBHOOK, ROLE, False)]
    assert list(hall.webhooks) == [WEBHOOK]
    assert texts(panel) == ON


async def test_any_other_failure_gets_the_apology_and_keeps_the_settings(
    cog, hall, pool
):
    await hall.on(pool)
    hall.channels[OTHER].create_webhook.side_effect = RuntimeError("no")
    panel = await hall.open(cog)
    it = await hall.pick(panel, CHANNEL_MENU, OTHER)
    assert said(it) == replies.WENT_WRONG
    assert await places(pool) == [(GUILD, CHANNEL, WEBHOOK, ROLE, False)]


async def test_picking_another_role_saves_it(cog, hall, pool):
    await hall.on(pool, thread=True)
    panel = await hall.open(cog)
    it = await hall.pick(panel, ROLE_MENU, 41)
    it.followup.send.assert_not_awaited()
    assert await places(pool) == [(GUILD, CHANNEL, WEBHOOK, 41, True)]
    assert texts(panel)[3] == "**Birthday Role:** <@&41>"
    assert list(hall.webhooks) == [WEBHOOK]


@pytest.mark.parametrize(
    "role, refusal",
    [
        (GUILD, "@everyone can't be given as a role. Pick another role."),
        (
            42,
            "I can't give or remove <@&42> because it is not below my highest role. "
            "Move my role above it in the server's role list.",
        ),
        (
            43,
            "<@&43> is managed by Discord or by another app, so I can't give it to "
            "members. Pick another role.",
        ),
        (44, "I couldn't find that role. Pick another one."),
    ],
)
@pytest.mark.parametrize("on", [True, False])
async def test_a_role_i_cannot_give_is_refused(cog, hall, pool, role, refusal, on):
    if on:
        await hall.on(pool)
    panel = await hall.open(cog)
    assert said(await hall.pick(panel, ROLE_MENU, role)) == f"{NO} {refusal}"
    assert await places(pool) == (
        [(GUILD, CHANNEL, WEBHOOK, ROLE, False)] if on else []
    )
    assert texts(panel)[3] == (ON if on else OFF)[3]


async def test_a_role_is_refused_without_manage_roles(cog, hall, pool):
    await hall.on(pool)
    hall.guild.me.guild_permissions = discord.Permissions(manage_webhooks=True)
    panel = await hall.open(cog)
    assert said(await hall.pick(panel, ROLE_MENU, 41)) == (
        f"{NO} I need the **Manage Roles** permission to give <@&41>."
    )
    assert await places(pool) == [(GUILD, CHANNEL, WEBHOOK, ROLE, False)]


async def test_threads_switch_on_and_off(cog, hall, pool):
    await hall.on(pool)
    panel = await hall.open(cog)
    it = await hall.push(panel, "Turn On Threads")
    it.followup.send.assert_not_awaited()
    assert await places(pool) == [(GUILD, CHANNEL, WEBHOOK, ROLE, True)]
    assert texts(panel)[4] == f"**Thread Under Each Wish:** {YES} On"
    await hall.push(panel, "Turn Off Threads")
    assert await places(pool) == [(GUILD, CHANNEL, WEBHOOK, ROLE, False)]
    assert texts(panel) == ON


async def test_threads_can_be_stopped_where_i_cannot_open_them(cog, hall, pool):
    await hall.on(pool, thread=True)
    hall.channels[CHANNEL].permissions_for.return_value = discord.Permissions.none()
    panel = await hall.open(cog)
    await hall.push(panel, "Turn Off Threads")
    assert await places(pool) == [(GUILD, CHANNEL, WEBHOOK, ROLE, False)]


async def test_a_deleted_webhook_is_pointed_out_and_repaired(cog, hall, pool):
    await hall.on(pool)
    del hall.webhooks[WEBHOOK]
    panel = await hall.open(cog)
    assert texts(panel) == ON[:3] + [
        f"**Webhook:** {NO} Deleted, so no wishes are sent. Press **Repair Webhook**"
        " for a new one.",
        *ON[3:],
    ]
    it = await hall.push(panel, "Repair Webhook", webhooks=False)
    assert said(it).startswith(f"{NO} You need the **Manage Webhooks** permission")
    assert await places(pool) == [(GUILD, CHANNEL, WEBHOOK, ROLE, False)]

    it = await hall.push(panel, "Repair Webhook")
    it.followup.send.assert_not_awaited()
    assert await places(pool) == [(GUILD, CHANNEL, WEBHOOK + 1, ROLE, False)]
    assert list(hall.webhooks) == [WEBHOOK + 1]
    assert texts(panel) == ON


async def test_a_webhook_i_cannot_look_up_is_not_called_deleted(cog, hall, pool):
    await hall.on(pool)
    error = discord.Forbidden(MagicMock(status=403), "Missing Permissions")
    hall.bot.fetch_webhook.side_effect = error
    panel = await hall.open(cog)
    assert texts(panel) == ON


async def test_turn_off_asks_first_and_deletes_the_settings_and_the_webhook(
    cog, hall, pool
):
    await hall.on(pool)
    await set_birthday(cog, interaction())
    panel = await hall.open(cog)
    question, pressed = await hall.turn_off(panel)
    assert question == (
        "⚠️ Turn off birthday wishes in this server? This deletes the saved wish "
        "channel (<#20>), birthday role (<@&40>) and thread choice, and the webhook "
        "I post the wishes with. Members' birthdays are kept, and a member who has "
        "the role today keeps it."
    )
    pressed.edit_original_response.assert_awaited_once_with(
        content=f"{YES} Birthday Wishes turned off.", view=None
    )
    assert await places(pool) == [] and hall.webhooks == {}
    assert len(await saved(pool)) == 1
    assert texts(panel) == OFF


async def test_turn_off_keeps_everything_when_cancelled(cog, hall, pool):
    await hall.on(pool)
    panel = await hall.open(cog)
    _, pressed = await hall.turn_off(panel, "no")
    pressed.response.edit_message.assert_awaited_once_with(
        content=replies.CANCELLED, view=None
    )
    assert await places(pool) == [(GUILD, CHANNEL, WEBHOOK, ROLE, False)]
    assert list(hall.webhooks) == [WEBHOOK]
    assert texts(panel) == ON


async def test_another_members_press_changes_nothing(cog, hall, pool):
    await hall.on(pool)
    panel = await hall.open(cog)
    for it in (
        await hall.pick(panel, ROLE_MENU, 41, user=7),
        await hall.pick(panel, CHANNEL_MENU, OTHER, user=7),
        await hall.push(panel, "Turn On Threads", user=7),
        await hall.push(panel, "Turn Off", user=7),
    ):
        it.response.send_message.assert_awaited_once_with(
            replies.NOT_YOURS, ephemeral=True
        )
    assert await places(pool) == [(GUILD, CHANNEL, WEBHOOK, ROLE, False)]
    assert list(hall.webhooks) == [WEBHOOK]


async def test_changes_after_wishes_were_turned_off_elsewhere_save_nothing(
    cog, hall, pool
):
    await hall.on(pool)
    panel = await hall.open(cog)
    await store.disable(pool, GUILD)
    await hall.pick(panel, ROLE_MENU, 41)
    assert await places(pool) == []
    assert texts(panel) == OFF[:3] + ["**Birthday Role:** <@&41>", OFF[4], OFF[5]]
    await hall.push(panel, "Turn On Threads")
    await hall.pick(panel, CHANNEL_MENU, OTHER)
    assert await places(pool) == [] and list(hall.webhooks) == [WEBHOOK]


async def test_turn_on_does_nothing_when_wishes_were_turned_on_elsewhere(
    cog, hall, pool
):
    panel = await hall.open(cog)
    await hall.on(pool)
    it = await hall.push(panel, "Turn On")
    it.followup.send.assert_not_awaited()
    assert await places(pool) == [(GUILD, CHANNEL, WEBHOOK, ROLE, False)]
    assert texts(panel) == ON


async def test_the_panel_fits_with_every_note_at_once(cog, hall, pool):
    await hall.on(pool, thread=True)
    del hall.webhooks[WEBHOOK]
    hall.roles[ROLE].position = 10
    hall.channels[CHANNEL].permissions_for.return_value = discord.Permissions.none()
    panel = await hall.open(cog)
    assert len(texts(panel)) == 6
    assert len(list(panel.walk_children())) == 15


async def test_change_saves_only_the_named_columns_of_a_server_with_wishes_on(pool):
    await store.create(pool)
    assert not await store.change(pool, GUILD, role_id=41)
    await store.enable(pool, GUILD, CHANNEL, WEBHOOK, ROLE, False)
    await store.enable(pool, 11, CHANNEL, WEBHOOK, ROLE, False)
    assert await store.change(pool, GUILD, webhook_id=31, channel_id=21)
    assert await store.change(pool, GUILD, create_thread=True)
    assert await places(pool) == [
        (GUILD, 21, 31, ROLE, True),
        (11, CHANNEL, WEBHOOK, ROLE, False),
    ]
    with pytest.raises(AssertionError):
        await store.change(pool, GUILD, id=5)
    with pytest.raises(AssertionError):
        await store.change(pool, GUILD)


async def test_the_wishes_follow_what_the_panel_saved(cog, hall, pool, no_loops):
    panel = await hall.open(cog)
    await hall.pick(panel, CHANNEL_MENU, CHANNEL)
    await hall.pick(panel, ROLE_MENU, ROLE)
    await hall.push(panel, "Turn On Threads")
    await hall.push(panel, "Turn On")
    await born(pool)
    wishes = birthdayEvent.BirthdayCog(MagicMock(pool=pool))
    server = Server(wishes.bot)
    await wishes.check(at(3, 4))
    server.webhook.send.assert_awaited_once()
    server.message.create_thread.assert_awaited_once()
    server.member.add_roles.assert_awaited_once_with(server.role)

    await hall.pick(panel, ROLE_MENU, 41)
    await hall.push(panel, "Turn Off Threads")
    server = Server(wishes.bot)
    await wishes.check(at(3, 4))
    server.message.create_thread.assert_not_awaited()
    server.member.add_roles.assert_not_awaited()

    await hall.turn_off(panel)
    server = Server(wishes.bot)
    await wishes.check(at(3, 4))
    server.guild.fetch_member.assert_not_awaited()


async def test_confirm_buttons_turn_other_members_away(cog, pool):
    await set_birthday(cog, interaction())
    found, other = interaction(), interaction(7)
    task = asyncio.create_task(REMOVE.callback(cog, found))
    while not found.response.send_message.await_count:
        await asyncio.sleep(0.01)
    view = found.response.send_message.await_args.kwargs["view"]
    assert not await view.interaction_check(other)
    assert refused(other) == replies.NOT_YOURS
    view.stop()
    await task
    assert len(await saved(pool)) == 1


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
