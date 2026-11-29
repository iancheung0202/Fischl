"""Welcome under shared/: the join message, old and new records, the settings panel and /welcome."""

import asyncio
import io
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord.ui import TextDisplay
from firebase_admin import db
from PIL import Image, ImageFont

from shared.Utility import designer, panels
from shared.Utility.replies import NO, NOT_YOURS, YES
from shared.Welcome import welcome as module
from shared.Welcome.welcome import (
    GONE,
    OFF,
    UNSET,
    OnWelcomeMemberJoin,
    Welcome,
    WelcomeEditor,
    WelcomePanel,
    greet,
    legacy_color,
    ordinal,
    plain_color,
    saved_editor,
    script,
)
from tests import pressing
from tests.pressing import BEN, control, entries, notes, typed, use

GUILD = 5
CHANNEL = 50
AMY = 7


@pytest.fixture(autouse=True)
def fresh(monkeypatch, tmp_path):
    """Empties the caches and keeps backgrounds in a folder of the test."""
    module.legacy_cache.update(at=None, settings=None)
    module.api_colors.clear()
    module.saving.clear()
    monkeypatch.setattr(module, "BACKGROUNDS", str(tmp_path))
    icon = tmp_path / "icon.png"
    Image.new("RGB", (256, 256), "white").save(icon)
    monkeypatch.setattr(module, "DEFAULT_ICON", str(icon))
    plain = ImageFont.load_default()
    monkeypatch.setattr(module, "font", lambda size, fallback_size: (plain, False))
    return tmp_path


def guild():
    """A server of 21 members with one channel."""
    made = MagicMock()
    made.id, made.name, made.member_count = GUILD, "Mondstadt", 21
    made.__str__ = lambda self: "Mondstadt"
    made.get_channel = lambda channel_id: discord.Object(
        channel_id, type=discord.abc.GuildChannel
    )
    return made


def member(guild_id=GUILD):
    """Amy, in the server."""
    made = MagicMock()
    made.id, made.name, made.mention = AMY, "amy", "<@7>"
    made.guild = guild()
    made.guild.id = guild_id
    made.avatar.with_static_format.return_value.with_size.return_value.read = AsyncMock(
        side_effect=RuntimeError("no avatar")
    )
    made.send = AsyncMock()
    return made


def client(card_log=True):
    """A bot that sees the welcome channel and, for Fischl, the card channel."""
    channel = MagicMock()
    channel.id, channel.mention = CHANNEL, "<#50>"
    channel.send = AsyncMock()
    log = MagicMock()
    posted = MagicMock()
    posted.attachments = [SimpleNamespace(proxy_url="https://cdn/card.png")]
    log.send = AsyncMock(return_value=posted)
    channels = {CHANNEL: channel}
    if card_log:
        channels[module.CARD_LOG] = log
    bot = MagicMock()
    bot.get_channel = channels.get
    bot.channel, bot.log = channel, log
    return bot


def press(**changes):
    """An interaction by Amy in the server."""
    it = MagicMock()
    it.response.send_message = AsyncMock()
    it.response.edit_message = AsyncMock()
    it.response.send_modal = AsyncMock()
    it.response.defer = AsyncMock()
    it.response.is_done = MagicMock(return_value=False)
    it.edit_original_response = AsyncMock()
    it.followup.send = AsyncMock()
    it.guild_id = GUILD
    it.guild = guild()
    it.user = member()
    it.data = {}
    for name, value in changes.items():
        setattr(it, name, value)
    return it


def modern(**parts):
    """A saved new-style record."""
    made = WelcomeEditor(GUILD)
    made.channel_id = CHANNEL
    made.message_content = "Hi {mention}"
    made.embed_data.update({"title": "Welcome to {server}", **parts})
    return made.to_dict()


def old_records(color="#ff0000", title="Hello {user}", image=False):
    """Puts a server's records in the two old lists."""
    db.reference("/Welcome").push().set(
        {"Server ID": 99, "Welcome Channel ID": 1, "Welcome Image Enabled": False}
    )
    db.reference("/Welcome").push().set(
        {
            "Server ID": GUILD,
            "Welcome Channel ID": CHANNEL,
            "Welcome Image Enabled": image,
        }
    )
    db.reference("/Welcome Content").push().set(
        {
            "Server ID": GUILD,
            "Message Content": "Hey {mention}",
            "Title": title,
            "Description": "You are the {count-th}",
            "Color": color,
        }
    )


def with_background(folder):
    """Saves a background for the server."""
    Image.new("RGB", module.CARD_SIZE, "navy").save(f"{folder}/{GUILD}.png")


@pytest.mark.parametrize(
    "n, text",
    [(1, "1st"), (2, "2nd"), (3, "3rd"), (4, "4th"), (11, "11th"), (12, "12th")]
    + [(13, "13th"), (21, "21st"), (22, "22nd"), (101, "101st"), (111, "111th")],
)
def test_ordinal(n, text):
    assert ordinal(n) == text


def test_script_fills_every_variable():
    text = "{mention} {user} {server} {count} {count-th} {other}"
    assert script(text, member(), guild()) == "<@7> amy Mondstadt 21 21st {other}"


@pytest.mark.parametrize(
    "text, value",
    [("#ff0000", 0xFF0000), ("00008b", 0x8B), ("#FFF", None), ("blue", None)]
    + [("", None), ("#dd one", None), ("+12345", None)],
)
def test_plain_color(text, value):
    assert plain_color(text) == value


async def test_odd_legacy_color_falls_back_to_blurple_when_the_api_fails(monkeypatch):
    monkeypatch.setattr(
        module.aiohttp, "ClientSession", MagicMock(side_effect=OSError("down"))
    )
    assert await legacy_color("blue") == discord.Color.blurple()
    assert "blue" not in module.api_colors
    assert await legacy_color("#00ff00") == discord.Color(0x00FF00)


async def test_join_sends_the_modern_message(firebase):
    db.reference(f"/WelcomeV2/{GUILD}").set(
        modern(
            description="No. {count}",
            fields=[{"name": "A {user}", "value": "B", "inline": True}],
            footer={"text": "bye {user}", "icon_url": ""},
            image="https://img/x.png",
        )
        | {"button_links": [{"label": "Go {user}", "url": "https://x.y", "emoji": ""}]}
    )
    bot = client()
    await OnWelcomeMemberJoin(bot).on_member_join(member())
    sent = bot.channel.send.call_args.kwargs
    assert sent["content"] == "Hi <@7>"
    embed = sent["embed"]
    assert (embed.title, embed.description) == ("Welcome to Mondstadt", "No. 21")
    assert embed.fields[0].name == "A amy" and embed.footer.text == "bye amy"
    assert embed.image.url == "https://img/x.png"
    assert sent["view"].children[0].label == "Go amy"
    assert sent["files"] == []
    bot.log.send.assert_not_called()


async def test_join_with_text_only_sends_no_embed(firebase):
    db.reference(f"/WelcomeV2/{GUILD}").set(modern(title=""))
    bot = client()
    assert await greet(bot, member()) is bot.channel
    sent = bot.channel.send.call_args.kwargs
    assert sent["embed"] is None and sent["view"] is None
    bot.dispatch.assert_called_once_with("usage", "welcome", "sent", GUILD)


@pytest.mark.parametrize(
    "record, why",
    [
        (modern() | {"channel_id": None}, UNSET),
        (modern() | {"channel_id": 51}, GONE),
        (modern(title="") | {"message_content": ""}, UNSET),
        ({"welcome_channel_id": CHANNEL, "embed_data": {}, "updated_at": 1}, UNSET),
    ],
)
async def test_join_sends_nothing_for_an_unusable_record(firebase, record, why):
    db.reference(f"/WelcomeV2/{GUILD}").set(record)
    bot = client()
    assert await greet(bot, member()) == why
    bot.channel.send.assert_not_called()


async def test_join_in_a_server_without_welcomes(firebase):
    db.reference("/Welcome").push().set({"Server ID": 99, "Welcome Channel ID": 1})
    bot = client()
    assert await greet(bot, member()) == OFF
    bot.channel.send.assert_not_called()


async def test_card_is_hosted_in_the_card_channel(firebase, fresh):
    with_background(fresh)
    db.reference(f"/WelcomeV2/{GUILD}").set(
        modern(image="https://img/x.png") | {"welcome_image_enabled": True}
    )
    bot = client()
    await greet(bot, member())
    assert bot.log.send.call_args.args == ("**Guild Name:** Mondstadt",)
    card = bot.log.send.call_args.kwargs["file"]
    assert Image.open(card.fp).size == module.CARD_SIZE
    sent = bot.channel.send.call_args.kwargs
    assert sent["embed"].image.url == "https://cdn/card.png" and sent["files"] == []


async def test_card_is_attached_where_the_card_channel_is_out_of_reach(firebase, fresh):
    with_background(fresh)
    db.reference(f"/WelcomeV2/{GUILD}").set(
        modern(title="") | {"welcome_image_enabled": True}
    )
    bot = client(card_log=False)
    await greet(bot, member())
    sent = bot.channel.send.call_args.kwargs
    assert sent["embed"].image.url == "attachment://welcome.png"
    assert sent["files"][0].filename == "welcome.png"


async def test_card_is_skipped_when_the_background_is_missing(firebase):
    db.reference(f"/WelcomeV2/{GUILD}").set(modern() | {"welcome_image_enabled": True})
    bot = client()
    assert await greet(bot, member()) is bot.channel
    assert bot.channel.send.call_args.kwargs["embed"].image.url is None
    bot.log.send.assert_not_called()


async def test_two_cards_drawn_together_do_not_share_a_file(fresh):
    with_background(fresh)
    amy, ben = member(), member()
    ben.name = "a much longer name"
    one = await module.welcome_card(amy, GUILD)
    two = await module.welcome_card(ben, GUILD)
    assert one.fp.getvalue() != two.fp.getvalue()


async def test_dm_copy_goes_to_new_members_of_the_listed_servers(firebase):
    server = next(iter(module.DM_COPY_SERVERS))
    db.reference(f"/WelcomeV2/{server}").set(modern())
    bot, amy = client(), member(server)
    amy.send.side_effect = discord.Forbidden(MagicMock(status=403), "closed")
    await greet(bot, amy)
    assert amy.send.call_args.kwargs["content"] == "Hi <@7>"
    amy.send.reset_mock()
    await greet(bot, amy, dm=False)
    amy.send.assert_not_called()


async def test_join_sends_the_legacy_message(firebase):
    old_records()
    bot = client()
    assert await greet(bot, member()) is bot.channel
    sent = bot.channel.send.call_args.kwargs
    assert sent["content"] == "Hey <@7>"
    assert sent["embed"].title == "Hello amy"
    assert sent["embed"].description == "You are the 21st"
    assert sent["embed"].color.value == 0xFF0000
    assert sent["files"] == [] and "view" not in sent


async def test_legacy_card_without_an_embed_is_attached(firebase, fresh):
    with_background(fresh)
    old_records(title="", image=True)
    db.reference("/Welcome Content").get()
    key = next(iter(db.reference("/Welcome Content").get()))
    db.reference(f"/Welcome Content/{key}/Description").set("")
    bot = client()
    await greet(bot, member())
    sent = bot.channel.send.call_args.kwargs
    assert sent["embed"] is None and sent["files"][0].filename == "welcome.png"


async def test_legacy_settings_are_read_on_a_machine_that_just_started(
    firebase, monkeypatch
):
    old_records()
    monkeypatch.setattr(module.time, "monotonic", lambda: 5.0)
    bot = client()
    assert await greet(bot, member()) is bot.channel


async def test_legacy_settings_are_read_once_for_many_joins(firebase, monkeypatch):
    old_records()
    reads = []
    real = module.read

    async def counted(path):
        reads.append(path)
        return await real(path)

    monkeypatch.setattr(module, "read", counted)
    for _ in range(3):
        await greet(client(), member(99))
    assert reads.count("/Welcome") == 1


async def test_settings_opens_a_legacy_server_with_its_content(firebase):
    old_records(color="00008b")
    made = await saved_editor(GUILD)
    assert made.channel_id == CHANNEL
    assert made.message_content == "Hey {mention}"
    assert made.embed_data["title"] == "Hello {user}"
    assert made.embed_data["description"] == "You are the {count-th}"
    assert made.embed_data["color"] == 0x8B


async def test_saving_keeps_one_record_per_server_in_the_old_lists(firebase):
    old_records()
    made = await saved_editor(GUILD)
    made.embed_data["title"] = "New"
    await made.save()
    await made.save()
    assert db.reference(f"/WelcomeV2/{GUILD}").get() == made.to_dict()
    settings = db.reference("/Welcome").get()
    assert len(settings) == 2
    assert {
        "Server ID": GUILD,
        "Welcome Channel ID": CHANNEL,
        "Welcome Image Enabled": False,
    } in settings.values()
    content = db.reference("/Welcome Content").get()
    assert list(content.values()) == [
        {
            "Server ID": GUILD,
            "Message Content": "Hey {mention}",
            "Title": "New",
            "Description": "You are the {count-th}",
            "Color": "#ff0000",
        }
    ]


async def test_first_save_adds_the_server_to_the_old_lists(firebase):
    made = WelcomeEditor(GUILD)
    made.channel_id = CHANNEL
    await made.save()
    assert len(db.reference("/Welcome").get()) == 1
    assert len(db.reference("/Welcome Content").get()) == 1


def test_editor_merges_an_older_record_with_the_defaults():
    made = WelcomeEditor(GUILD, {"embed": {"title": "T", "footer": {"text": "f"}}})
    assert made.embed_data["footer"] == {"text": "f", "icon_url": ""}
    assert made.embed_data["fields"] == [] and made.button_links == []


def image_file(size=(64, 64), color=(0, 0, 0)):
    """Stands in for an uploaded PNG of one color."""
    raw = io.BytesIO()
    Image.new("RGB", size, color).save(raw, "PNG")
    return SimpleNamespace(
        content_type="image/png", read=AsyncMock(return_value=raw.getvalue())
    )


async def upload(file, panel=None):
    """Turns the panel on if it is off, presses the background button and sends its form with `file`; gives the panel, the form and the interaction that sent it."""
    if panel is None:
        panel, _ = await opened()
        if not panel.on:
            await use(panel, control(panel, "Turn On"), tap())
    label = "Replace Background" if panel.has_background else "Upload Background"
    asked = tap()
    await use(panel, control(panel, label), asked)
    form = asked.response.send_modal.await_args.args[0]
    form.boxes[0].component._values = [file]
    sent = tap()
    await form.on_submit(sent)
    return panel, form, sent


async def test_the_background_form_has_one_required_file_field(firebase):
    _, form, _ = await upload(image_file())
    (label,) = form.to_components()
    assert form.title == "Card Background" and callable(form.on_error)
    assert (label["type"], label["label"]) == (18, "Background Image")
    assert label["description"] == "A PNG or JPG, cropped to 1024x576"
    field = label["component"]
    assert (field["type"], field["required"]) == (19, True)
    assert (field["min_values"], field["max_values"]) == (1, 1)


async def test_upload_refuses_a_file_that_is_not_an_image(firebase, fresh):
    _, _, sent = await upload(SimpleNamespace(content_type=None))
    sent.followup.send.assert_awaited_once_with(
        f"{NO} That file isn't an image. Upload a PNG or JPG.", ephemeral=True
    )
    assert not os.path.exists(f"{fresh}/{GUILD}.png")


async def test_upload_crops_dims_and_turns_the_card_on(firebase, fresh):
    db.reference(f"/WelcomeV2/{GUILD}").set(modern())
    panel, _, sent = await upload(image_file((2000, 500), (200, 100, 50)))
    saved = Image.open(f"{fresh}/{GUILD}.png")
    assert saved.size == module.CARD_SIZE
    assert saved.convert("RGB").getpixel((5, 5)) == (120, 60, 30)
    assert db.reference(f"/WelcomeV2/{GUILD}/welcome_image_enabled").get() is True
    sent.followup.send.assert_awaited_once_with(
        f"{YES} Your background image is saved.", ephemeral=True
    )
    assert texts(panel)[4:6] == [f"**Card:** {YES} On", "**Background:** Uploaded"]
    assert "Replace Background" in labels(panel)


async def test_upload_changes_only_the_flag(firebase, fresh):
    odd = {"embed_data": {"title": "T"}, "updated_at": 1, "welcome_channel_id": 50}
    db.reference(f"/WelcomeV2/{GUILD}").set(dict(odd))
    old_records()
    before = (db.reference("/Welcome").get(), db.reference("/Welcome Content").get())
    await upload(image_file())
    saved = db.reference(f"/WelcomeV2/{GUILD}").get()
    assert saved == odd | {"welcome_image_enabled": True}
    after = (db.reference("/Welcome").get(), db.reference("/Welcome Content").get())
    assert after == before
    assert not [name for name in os.listdir(fresh) if name.endswith(".tmp")]


async def test_upload_without_a_message_creates_no_record(firebase, fresh):
    await upload(image_file())
    assert db.reference("/WelcomeV2").get() is None
    assert os.path.exists(f"{fresh}/{GUILD}.png")


async def test_a_background_is_replaced_from_the_panel(firebase, fresh):
    db.reference(f"/WelcomeV2/{GUILD}").set(modern())
    panel, _, _ = await upload(image_file(color=(200, 100, 50)))
    await upload(image_file(color=(100, 200, 50)), panel)
    saved = Image.open(f"{fresh}/{GUILD}.png").convert("RGB")
    assert saved.getpixel((5, 5)) == (60, 120, 30)


async def test_two_first_saves_at_once_leave_one_record_per_list(firebase):
    first, second = WelcomeEditor(GUILD), WelcomeEditor(GUILD)
    first.channel_id = second.channel_id = CHANNEL
    await asyncio.gather(first.save(), second.save())
    assert len(db.reference("/Welcome").get()) == 1
    assert len(db.reference("/Welcome Content").get()) == 1


def test_editor_survives_unknown_embed_shapes():
    made = WelcomeEditor(
        GUILD, {"embed": {"odd": {"a": 1}, "title": "T"}, "button_links": None}
    )
    assert made.embed_data["title"] == "T" and "odd" not in made.embed_data
    assert made.button_links == []


async def test_old_settings_without_content_give_no_greeting(firebase):
    db.reference("/Welcome/a").set({"Server ID": GUILD, "Welcome Channel ID": CHANNEL})
    assert await greet(client(), member()) == OFF


@pytest.mark.parametrize("kind", ["P", "CMYK"])
def test_background_accepts_palette_and_print_images(fresh, kind):
    raw = io.BytesIO()
    picture = Image.new("RGB", (400, 300), (200, 100, 50)).convert(kind)
    picture.save(raw, "PNG" if kind == "P" else "JPEG")
    module.save_background(raw.getvalue(), f"{fresh}/9.png")
    saved = Image.open(f"{fresh}/9.png")
    assert saved.size == module.CARD_SIZE and saved.mode == "RGB"
    assert os.listdir(fresh).count("9.png") == 1
    assert not [name for name in os.listdir(fresh) if name.endswith(".tmp")]


async def test_a_failed_command_is_explained_without_its_error(firebase, caplog):
    cog, checks = Welcome(client()), discord.app_commands
    it = press()
    await cog.cog_app_command_error(it, checks.MissingPermissions(["manage_guild"]))
    assert it.response.send_message.call_args.args[0] == (
        f"{module.NO} You need the **Manage Server** permission to use this."
    )
    it.response.is_done.return_value = True
    await cog.cog_app_command_error(it, RuntimeError("secret detail"))
    assert it.followup.send.call_args.args[0] == (
        f"{module.NO} Something went wrong on our side. Please try again in a moment."
    )
    assert "secret detail" in caplog.text


# The settings panel.

OFF_QUESTION = (
    "Turn off welcome messages? This deletes this server's welcome message: its"
    " text, embed, link buttons and channel. The background image you uploaded is"
    " kept."
)
HEAD = (
    "New members are greeted in a channel you choose, with your"
    " own message and a card that shows their avatar and name."
)


@pytest.fixture(autouse=True)
async def panels_end():
    """Ends every panel a test opened, so no expiry timer outlives it."""
    made, original = [], panels.Panel.__init__

    def remember(self, interaction):
        original(self, interaction)
        made.append(self)

    panels.Panel.__init__ = remember
    yield
    panels.Panel.__init__ = original
    for panel in made:
        panel.retire()


def tap(user=AMY, bot=None):
    """A press by a member of the server, whose channel 50 the bot may post in."""
    it = pressing.press(user)
    it.guild, it.user, it.client = guild(), member(), bot or client()
    it.user.id = user
    channel = MagicMock(spec=discord.TextChannel, id=CHANNEL, mention="<#50>")
    channel.permissions_for.return_value = discord.Permissions.all()
    it.guild.get_channel = {CHANNEL: channel}.get
    it.guild.get_channel_or_thread = {CHANNEL: channel}.get
    it.channel50 = channel
    return it


async def opened(it=None):
    """Opens the panel for Amy; gives it and the interaction it was opened with."""
    it = it or tap()
    return await WelcomePanel.open(it), it


SHUT = f"## 👋 Welcome Messages\n{NO} **Off**"
OPEN = f"## 👋 Welcome Messages\n{YES} **On**"
START = "Press **Turn On** to set it up."
NOTHING_SENT = "New members get nothing until the channel and the message are set."


def texts(panel) -> list:
    """Gives what the panel does, its title with On or Off, then a text per line of its settings."""
    head, intro, *lines = entries(panel)
    return [intro, head, *lines]


def labels(panel) -> list:
    """Gives the labels and placeholders of the panel's controls from top to bottom."""
    return [
        getattr(i, "label", None) or i.placeholder
        for i in panel.walk_children()
        if hasattr(i, "disabled")
    ]


def saved():
    """Gives the server's new-style record."""
    return db.reference(f"/WelcomeV2/{GUILD}").get()


async def pick_channel(panel, it, channel_id=CHANNEL):
    """Picks a channel in the panel's select."""
    select = control(panel, "Select the welcome channel")
    select._values = [SimpleNamespace(id=channel_id)]
    await use(panel, select, it)


async def designing(panel, it):
    """Presses Edit Message; gives the designer's first screen."""
    await use(panel, control(panel, "Edit Message"), it)
    return it.followup.send.call_args.kwargs["view"]


async def test_settings_command_opens_the_panel_turned_off(firebase):
    it = tap()
    await Welcome.welcome_settings.callback(Welcome(client()), it)
    it.response.defer.assert_awaited_once_with(ephemeral=True)
    sent = it.followup.send.call_args.kwargs
    assert sent["ephemeral"] and isinstance(sent["view"], WelcomePanel)
    assert texts(sent["view"]) == [HEAD, SHUT, START]
    assert labels(sent["view"]) == ["Turn On"]


def test_the_only_command_is_settings():
    commands = {one.name: one for one in Welcome.__cog_app_commands__}
    assert sorted(commands) == ["settings"]
    assert [one.name for one in commands["settings"].parameters] == []


async def test_turn_on_shows_empty_settings_and_saves_nothing(firebase):
    panel, _ = await opened()
    it = tap()
    await use(panel, control(panel, "Turn On"), it)
    assert texts(panel) == [
        HEAD,
        OPEN,
        "**Channel:** Not set",
        "**Message:** Not written yet",
        f"**Card:** {NO} Off",
        "**Background:** Not uploaded",
    ]
    assert notes(panel) == [NOTHING_SENT]
    assert labels(panel) == [
        "Turn Off",
        "Select the welcome channel",
        "Edit Message",
        "Send Sample",
        "Turn On Card",
        "Upload Background",
    ]
    assert db.reference("/").get() is None
    again, _ = await opened()
    assert texts(again)[1] == SHUT


async def test_a_saved_server_shows_every_value(firebase, fresh):
    with_background(fresh)
    db.reference(f"/WelcomeV2/{GUILD}").set(
        modern(description="More") | {"welcome_image_enabled": True}
    )
    panel, _ = await opened()
    assert texts(panel)[1:] == [
        OPEN,
        "**Channel:** <#50>",
        "**Message:** Hi {mention}",
        f"**Card:** {YES} On",
        "**Background:** Uploaded",
    ]
    assert "Turn Off Card" in labels(panel)
    select = control(panel, "Select the welcome channel")
    assert [one.id for one in select.default_values] == [CHANNEL]
    assert select.min_values == 1
    assert select.channel_types == [discord.ChannelType.text]


@pytest.mark.parametrize(
    "parts, shown",
    [
        ({"message_content": ""}, "Welcome to {server}"),
        (
            {"message_content": "# Big *day*\nsecond line"},
            "\\# Big \\*day\\*",
        ),
        ({"message_content": "x" * 300}, "x" * 100),
        (
            {"message_content": " ", "embed": {"image": "https://x.y/a.png"}},
            "Written",
        ),
    ],
)
async def test_the_message_is_shown_by_its_opening_line(firebase, parts, shown):
    record = modern() | parts
    db.reference(f"/WelcomeV2/{GUILD}").set(record)
    panel, _ = await opened()
    assert texts(panel)[3] == f"**Message:** {shown}"


async def test_half_set_up_states_are_shown_as_they_are(firebase):
    record = modern() | {"channel_id": 51, "welcome_image_enabled": True}
    db.reference(f"/WelcomeV2/{GUILD}").set(record)
    panel, _ = await opened()
    assert texts(panel)[2:5] == [
        "**Channel:** The channel set before no longer exists. Pick a new one.",
        "**Message:** Hi {mention}",
        f"**Card:** {YES} On",
    ]
    assert notes(panel) == ["No card is drawn until a background is uploaded."]
    assert control(panel, "Select the welcome channel").default_values == []


async def test_a_legacy_server_opens_with_its_content_and_nothing_is_written(firebase):
    old_records(color="00008b", image=True)
    before = db.reference("/").get()
    panel, it = await opened()
    assert texts(panel)[1:5] == [
        OPEN,
        "**Channel:** <#50>",
        "**Message:** Hey {mention}",
        f"**Card:** {YES} On",
    ]
    screen = await designing(panel, it)
    assert screen.editor.embed_data["color"] == 0x8B
    assert screen.editor.embed_data["title"] == "Hello {user}"
    assert db.reference("/").get() == before


async def test_old_settings_without_content_open_turned_on_and_empty(firebase):
    db.reference("/Welcome/a").set({"Server ID": GUILD, "Welcome Channel ID": CHANNEL})
    panel, _ = await opened()
    assert texts(panel)[1:4] == [
        OPEN,
        "**Channel:** <#50>",
        "**Message:** Not written yet",
    ]


async def test_picking_a_channel_saves_it_and_redraws(firebase):
    panel, _ = await opened()
    await use(panel, control(panel, "Turn On"), tap())
    it = tap()
    await pick_channel(panel, it)
    assert saved()["channel_id"] == CHANNEL
    assert texts(panel)[2] == "**Channel:** <#50>"
    it.followup.send.assert_not_awaited()
    assert it.edit_original_response.await_count == 1
    settings = list(db.reference("/Welcome").get().values())
    assert settings == [
        {
            "Server ID": GUILD,
            "Welcome Channel ID": CHANNEL,
            "Welcome Image Enabled": False,
        }
    ]
    assert await greet(client(), member()) == UNSET


async def test_a_channel_i_cannot_post_in_is_refused_and_not_saved(firebase):
    db.reference(f"/WelcomeV2/{GUILD}").set(modern())
    panel, _ = await opened()
    it = tap()
    closed = MagicMock(spec=discord.TextChannel, id=51, mention="<#51>")
    closed.permissions_for.return_value = discord.Permissions(view_channel=True)
    it.guild.get_channel_or_thread = {51: closed}.get
    await pick_channel(panel, it, 51)
    it.followup.send.assert_awaited_once_with(
        f"{NO} I can't use <#51>. I need the **Send Messages** permission there.",
        ephemeral=True,
    )
    assert saved() == modern()


async def test_a_change_keeps_what_another_admin_saved_meanwhile(firebase):
    db.reference(f"/WelcomeV2/{GUILD}").set(modern() | {"channel_id": 51})
    panel, _ = await opened()
    db.reference(f"/WelcomeV2/{GUILD}/message_content").set("Changed elsewhere")
    await pick_channel(panel, tap())
    assert saved() == modern() | {"message_content": "Changed elsewhere"}


async def test_another_members_press_is_refused(firebase):
    db.reference(f"/WelcomeV2/{GUILD}").set(modern())
    panel, _ = await opened()
    for label in (
        "Select the welcome channel",
        "Edit Message",
        "Send Sample",
        "Turn Off",
    ):
        it = tap(BEN)
        await use(panel, control(panel, label), it)
        it.response.send_message.assert_awaited_once_with(NOT_YOURS, ephemeral=True)
        it.followup.send.assert_not_awaited()
    assert saved() == modern()


async def test_the_card_needs_a_background_to_turn_on(firebase, fresh):
    db.reference(f"/WelcomeV2/{GUILD}").set(modern())
    panel, _ = await opened()
    it = tap()
    await use(panel, control(panel, "Turn On Card"), it)
    it.followup.send.assert_awaited_once_with(
        f"{NO} This server has no background image yet. Press **Upload Background**"
        " first.",
        ephemeral=True,
    )
    assert saved() == modern()
    with_background(fresh)
    await use(panel, control(panel, "Turn On Card"), tap())
    assert saved() == modern() | {"welcome_image_enabled": True}
    assert texts(panel)[4:6] == [
        f"**Card:** {YES} On",
        "**Background:** Uploaded",
    ]
    mirrored = list(db.reference("/Welcome").get().values())
    assert mirrored[0]["Welcome Image Enabled"] is True
    await use(panel, control(panel, "Turn Off Card"), tap())
    assert saved() == modern()
    assert texts(panel)[4] == f"**Card:** {NO} Off"


async def test_a_card_left_on_without_a_background_can_be_turned_off(firebase):
    db.reference(f"/WelcomeV2/{GUILD}").set(modern() | {"welcome_image_enabled": True})
    panel, _ = await opened()
    it = tap()
    await use(panel, control(panel, "Turn Off Card"), it)
    it.followup.send.assert_not_awaited()
    assert saved() == modern()


async def test_send_sample_reports_each_outcome(firebase):
    panel, _ = await opened()
    await use(panel, control(panel, "Turn On"), tap())
    unfinished = (
        f"{NO} The welcome message isn't finished yet. Pick a channel and write the"
        " message first."
    )

    async def sample(bot=None):
        it = tap(bot=bot)
        await use(panel, control(panel, "Send Sample"), it)
        it.response.defer.assert_awaited_once_with()
        it.followup.send.assert_awaited_once()
        assert it.followup.send.call_args.kwargs == {"ephemeral": True}
        return it.followup.send.call_args.args[0], it

    assert (await sample())[0] == unfinished
    db.reference(f"/WelcomeV2/{GUILD}").set(modern() | {"channel_id": None})
    assert (await sample())[0] == unfinished
    db.reference(f"/WelcomeV2/{GUILD}").set(modern() | {"channel_id": 51})
    assert (await sample())[0] == (
        f"{NO} I couldn't find the welcome channel. Pick a new one."
    )
    db.reference(f"/WelcomeV2/{GUILD}").set(modern())
    said, it = await sample()
    assert said == f"{YES} Sample sent to <#50>."
    sent = it.client.channel.send.call_args.kwargs
    assert (
        sent["content"] == "Hi <@7>" and sent["embed"].title == "Welcome to Mondstadt"
    )
    it.user.send.assert_not_awaited()
    bot = client()
    bot.channel.send.side_effect = discord.Forbidden(MagicMock(status=403), "no")
    assert (await sample(bot))[0] == (
        f"{NO} I don't have permission to post in the welcome channel."
    )


async def test_send_sample_in_a_dm_copy_server_sends_no_dm(firebase, monkeypatch):
    monkeypatch.setattr(module, "DM_COPY_SERVERS", {GUILD})
    db.reference(f"/WelcomeV2/{GUILD}").set(modern())
    panel, _ = await opened()
    it = tap()
    await use(panel, control(panel, "Send Sample"), it)
    it.client.channel.send.assert_awaited_once()
    it.user.send.assert_not_awaited()


async def test_the_designer_opens_on_the_stored_message(firebase):
    record = modern(
        description="You are the {count-th}",
        fields=[{"name": "N", "value": "V", "inline": True}],
    ) | {"button_links": [{"label": "Site", "url": "https://x.y", "emoji": ""}]}
    db.reference(f"/WelcomeV2/{GUILD}").set(record)
    panel, it = await opened()
    screen = await designing(panel, it)
    shown = it.followup.send.call_args.kwargs
    assert shown["ephemeral"] and shown["content"] == "Hi <@7>"
    preview, note = shown["embeds"]
    assert preview.title == "Welcome to Mondstadt"
    assert preview.description == "You are the 21st"
    assert note.title == "Welcome Message"
    assert note.description == (
        "This is a preview. Nothing is saved until you press **Save**.\n\n"
        "**Placeholders**\n"
        "`{mention}` mentions the new member\n"
        "`{user}` is their username\n"
        "`{server}` is the server's name\n"
        "`{count}` is the member count\n"
        "`{count-th}` is the member count as 1st, 2nd, 3rd and so on"
    )
    assert [getattr(i, "label", None) or i.placeholder for i in screen.children] == [
        "Edit Text",
        "Edit Images",
        "Edit Fields",
        "Edit Links",
        "Select a color",
        "Save",
        "Cancel",
    ]
    assert designer.message_of(screen.editor) == {
        "message_content": record["message_content"],
        "embed_data": record["embed"],
        "button_links": record["button_links"],
    }


async def test_saving_an_unchanged_message_writes_the_same_record(firebase):
    record = modern(
        description="D",
        color=0x123456,
        timestamp=True,
        footer={"text": "F", "icon_url": "https://x.y/f.png"},
        fields=[{"name": "N", "value": "V", "inline": False}],
    ) | {
        "welcome_image_enabled": True,
        "button_links": [{"label": "Site", "url": "https://x.y/{user}", "emoji": "👋"}],
    }
    db.reference(f"/WelcomeV2/{GUILD}").set(record)
    panel, it = await opened()
    screen = await designing(panel, it)
    press_save = tap()
    await use(screen, control(screen, "Save"), press_save)
    assert (
        saved() == db.reference(f"/WelcomeV2/{GUILD}").get() == record_as_stored(record)
    )
    press_save.delete_original_response.assert_awaited_once()
    press_save.followup.send.assert_not_awaited()
    assert texts(panel)[3] == "**Message:** Hi {mention}"
    sent = await greet(client(), member())
    assert sent.send.call_args.kwargs["embed"].color.value == 0x123456


def record_as_stored(record):
    """Gives a record the way the in-memory Firebase gives it back."""
    db.reference("/scratch").set(record)
    stored = db.reference("/scratch").get()
    db.reference("/scratch").delete()
    return stored


async def test_a_designed_message_is_saved_and_read_by_the_join(firebase):
    db.reference(f"/WelcomeV2/{GUILD}").set(modern() | {"welcome_image_enabled": True})
    panel, it = await opened()
    screen = await designing(panel, it)
    form = designer.PartsForm(screen, "Edit Text", designer.TEXTS)
    await typed(form, "Hey {user}", "T", "Member {count}", "Foot", "By me").on_submit(
        tap()
    )
    color = designer.ColorForm(screen)
    await typed(color, "teal").on_submit(tap())
    screen = screen.editor.screen
    await use(screen, control(screen, "Save"), tap())
    record = saved()
    assert record["channel_id"] == CHANNEL and record["welcome_image_enabled"] is True
    assert record["message_content"] == "Hey {user}"
    assert record["embed"]["title"] == "T"
    assert record["embed"]["description"] == "Member {count}"
    assert record["embed"]["color"] == 0x1ABC9C
    assert record["embed"]["footer"]["text"] == "Foot"
    assert record["embed"]["author"]["name"] == "By me"
    assert list(db.reference("/Welcome Content").get().values()) == [
        {
            "Server ID": GUILD,
            "Message Content": "Hey {user}",
            "Title": "T",
            "Description": "Member {count}",
            "Color": "#1abc9c",
        }
    ]
    assert texts(panel)[3] == "**Message:** Hey {user}"
    channel = await greet(client(), member())
    sent = channel.send.call_args.kwargs
    assert sent["content"] == "Hey amy"
    assert sent["embed"].description == "Member 21"
    assert sent["embed"].color.value == 0x1ABC9C


async def test_a_legacy_message_saved_in_the_designer_moves_to_the_new_record(firebase):
    old_records(color="00008b")
    panel, it = await opened()
    screen = await designing(panel, it)
    await use(screen, control(screen, "Save"), tap())
    record = saved()
    assert record["channel_id"] == CHANNEL
    assert record["message_content"] == "Hey {mention}"
    assert record["embed"]["title"] == "Hello {user}"
    assert record["embed"]["color"] == 0x8B
    assert len(db.reference("/Welcome").get()) == 2
    assert len(db.reference("/Welcome Content").get()) == 1


async def test_cancel_in_the_designer_saves_nothing(firebase):
    db.reference(f"/WelcomeV2/{GUILD}").set(modern())
    panel, it = await opened()
    screen = await designing(panel, it)
    screen.editor.message_content = "Changed"
    await use(screen, control(screen, "Cancel"), tap())
    assert saved() == modern()


async def test_the_message_can_be_emptied_which_stops_the_greeting(firebase):
    db.reference(f"/WelcomeV2/{GUILD}").set(modern())
    panel, it = await opened()
    screen = await designing(panel, it)
    screen.editor.message_content = screen.editor.embed_data["title"] = ""
    await use(screen, control(screen, "Save"), tap())
    assert saved()["channel_id"] == CHANNEL and saved()["message_content"] == ""
    assert texts(panel)[3] == ("**Message:** Not written yet")
    assert await greet(client(), member()) == UNSET


@pytest.fixture
def asked(monkeypatch):
    """Answers the confirm question with a press, or with None when `answer.press` is cleared."""
    answer = SimpleNamespace(press=tap())
    answer.confirm = AsyncMock(side_effect=lambda *_: answer.press)
    monkeypatch.setattr(panels, "confirm", answer.confirm)
    return answer


async def test_turn_off_asks_first_and_removes_only_this_server(firebase, asked, fresh):
    old_records()
    with_background(fresh)
    db.reference(f"/WelcomeV2/{GUILD}").set(modern())
    db.reference("/WelcomeV2/99").set(modern())
    panel, _ = await opened()
    asked.press, it = None, tap()
    await use(panel, control(panel, "Turn Off"), it)
    asked.confirm.assert_awaited_once_with(it, OFF_QUESTION, "Turn Off")
    assert saved() == modern()
    asked.press = tap()
    await use(panel, control(panel, "Turn Off"), tap())
    asked.press.edit_original_response.assert_awaited_once_with(
        content=f"{YES} Welcome Messages turned off.", view=None
    )
    assert saved() is None
    assert db.reference("/WelcomeV2/99").get()
    left = list(db.reference("/Welcome").get().values())
    assert [record["Server ID"] for record in left] == [99]
    assert not db.reference("/Welcome Content").get()
    assert os.path.exists(f"{fresh}/{GUILD}.png")
    assert texts(panel) == [HEAD, SHUT, START]
    assert await greet(client(), member()) == OFF


async def test_turn_off_removes_duplicate_old_records(firebase, asked):
    for path in ("/Welcome", "/Welcome Content"):
        for key in ("a", "b"):
            db.reference(f"{path}/{key}").set({"Server ID": GUILD})
        db.reference(f"{path}/c").set({"Server ID": 99})
    panel, _ = await opened()
    await use(panel, control(panel, "Turn Off"), tap())
    assert list(db.reference("/Welcome").get()) == ["c"]
    assert list(db.reference("/Welcome Content").get()) == ["c"]


async def test_turn_off_alongside_a_save_leaves_no_orphan(firebase):
    made = WelcomeEditor(GUILD)
    made.channel_id = CHANNEL
    await asyncio.gather(made.save(), module.forget(GUILD))
    assert not db.reference("/Welcome").get()
    assert not db.reference("/Welcome Content").get()
    assert saved() is None


async def test_turn_off_before_anything_was_saved_goes_back_to_off(firebase, asked):
    panel, _ = await opened()
    await use(panel, control(panel, "Turn On"), tap())
    await use(panel, control(panel, "Turn Off"), tap())
    assert texts(panel) == [HEAD, SHUT, START]
    assert db.reference("/").get() is None


async def test_the_panel_fits_one_message_with_the_longest_values(firebase):
    db.reference(f"/WelcomeV2/{GUILD}").set(
        modern() | {"message_content": "*" * 2000, "welcome_image_enabled": True}
    )
    panel, _ = await opened()
    assert len(texts(panel)[3]) < 300


async def test_join_in_a_channel_i_cannot_post_in_raises_nothing(firebase):
    db.reference(f"/WelcomeV2/{GUILD}").set(modern(description="Hi"))
    bot = client()
    bot.channel.send.side_effect = discord.Forbidden(MagicMock(status=403), "no")
    await OnWelcomeMemberJoin(bot).on_member_join(member())
    bot.channel.send.assert_awaited_once()
