"""The message designer under shared/Utility/designer.py: the stored formats it reads and writes, and its screens."""

import asyncio
import copy
import datetime
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord.ui import Button, Select

from commands.Partnership import partnerPanel
from commands.Tag import tagEvent
from commands.Tag import tagStore as tag_store
from commands.Vanity import vanityStore as vanity_store
from shared.Boosters import booster
from shared.Utility import designer, embed, pickers, replies
from shared.Utility.designer import (
    BOOSTER_THANKS,
    COOP_PANEL,
    PARTNER_PANEL,
    TAG_THANKS,
    VANITY_THANKS,
    Designer,
    FieldsScreen,
    LinksScreen,
)
from shared.Utility.replies import CANCELLED, EXPIRED, NO, NOT_YOURS, YES
from tests.pressing import AMY, BEN, GUILD, control, lost, press, typed, use
from tests.test_coop import legacy_panel

BLURPLE = discord.Color.blurple().value
PINK = discord.Color.pink().value
# Every color text a thank-you form could have saved: it took any 7 characters.
COLOR_TEXTS = [
    None,
    "",
    "#ff0000",
    "#FF0000",
    "ff0000",
    "#abc",
    "abc",
    "#12345",
    "#",
    "red",
    "#zzzzzz",
    "#-1",
    " #fff",
    "0x1234",
    "1234567",
]
TEXT_SHAPES = [
    {"content": None, "title": None, "description": None, "image": None},
    {"content": "", "title": "", "description": "", "image": ""},
    {"content": "Thanks {mention}", "title": "", "description": "", "image": ""},
    {"content": "", "title": "{user}", "description": "In {server}", "image": ""},
    {"content": "", "title": "", "description": "", "image": "https://x/y.png"},
    {"content": " hi \n", "title": "T", "description": "D\n\nE", "image": "not a link"},
]
THANKS_ROWS = [
    {"guild_id": GUILD, "channel_id": 30, "dm": False, **texts, "color": color}
    for texts in TEXT_SHAPES
    for color in COLOR_TEXTS
]
MESSAGE_KEYS = ("content", "title", "description", "color", "image")
# The designers a test opened.
DRAFTS = []


def member():
    """A member called amy in a server called Tavern, wearing no tag."""
    guild = SimpleNamespace(name="Tavern")
    return SimpleNamespace(mention="<@7>", name="amy", primary_guild=None, guild=guild)


def look(found):
    """Gives what an embed shows, or None for no embed."""
    if found is None:
        return None
    return (
        found.title or None,
        found.description or None,
        found.colour and found.colour.value,
        found.image.url,
        found.thumbnail.url,
    )


def preview(message):
    """Gives the embed the designer shows for a message."""
    return embed.EmbedEditor.from_dict(None, None, copy.deepcopy(message)).to_embed()


def test_a_blank_message_is_an_empty_template_of_the_embed_editor():
    blank = designer.blank()
    assert blank == {
        "message_content": "",
        "embed_data": embed.EmbedEditor(1, 2).embed_data,
        "button_links": [],
    }
    assert designer.blank() is not blank and preview(blank) is None
    assert set(designer.ALL_PARTS) == {*designer.PATHS, "no_color"}
    for name in designer.PATHS:
        designer.set_part(blank, name, f"x{name}")
        assert designer.part(blank, name) == f"x{name}"
    assert blank["embed_data"]["footer"] == {
        "text": "xfooter",
        "icon_url": "xfooter_icon",
    }


# The colors the tag thank-you cannot post with: its code raises on them, or builds a color Discord refuses.
TAG_STOPPERS = ("#", "#zzzzzz", "#-1")


def tag_embed(row):
    """Gives what the tag thank-you posts for a row: its embed, None for no embed, False when it cannot post."""
    try:
        sent = tagEvent.thanks_embed(row, member(), member().guild)
    except ValueError:
        return False
    return sent if sent is None or 0 <= sent.colour.value <= 0xFFFFFF else False


@pytest.mark.parametrize("row", THANKS_ROWS)
def test_a_tag_thank_you_is_loaded_and_written_back_without_a_change(row):
    message = TAG_THANKS.load(row)
    kept = {key: row[key] for key in MESSAGE_KEYS}
    if row["color"] in TAG_STOPPERS:
        kept["color"] = "#5865f2"
    assert TAG_THANKS.dump(message, row) == kept
    written = TAG_THANKS.dump(message)
    assert TAG_THANKS.load(written) == message
    assert all(isinstance(written[key], str) for key in MESSAGE_KEYS)
    sent = tag_embed(row)
    assert tag_embed(kept) is not False
    if sent is False:
        assert row["color"] in TAG_STOPPERS
        return
    again = tagEvent.thanks_embed(written, member(), member().guild)
    assert look(again) == look(sent)
    if "{" not in f"{row['title']}{row['description']}":
        assert look(preview(message)) == look(sent)


@pytest.mark.parametrize(
    "text, number",
    [
        (None, BLURPLE),
        ("", BLURPLE),
        ("#ff0000", 0xFF0000),
        ("#FF0000", 0xFF0000),
        ("ff0000", BLURPLE),
        ("#abc", 0xABC),
        ("#12345", 0x12345),
        ("#", BLURPLE),
        ("#zzzzzz", BLURPLE),
        ("#-1", BLURPLE),
        ("red", BLURPLE),
    ],
)
def test_tag_colors_are_read_the_way_the_thank_you_reads_them(text, number):
    assert designer.tag_color(text) == number
    row = {"title": "t", "description": "", "image": "", "color": text}
    try:
        sent = tagEvent.thanks_embed(row, member(), member().guild).colour.value
    except ValueError:
        sent = None
    if sent is not None and sent >= 0:
        assert sent == number


@pytest.mark.parametrize("row", THANKS_ROWS)
def test_a_vanity_thank_you_is_loaded_and_written_back_without_a_change(row):
    for dm in (False, None):
        row = {**row, "dm": dm}
        message = VANITY_THANKS.load(row)
        assert VANITY_THANKS.dump(message, row) == {k: row[k] for k in MESSAGE_KEYS}
        written = VANITY_THANKS.dump(message)
        assert VANITY_THANKS.load(written) == message
        for key in ("content", "title", "description", "image"):
            assert written[key] == (row[key] or "")


@pytest.mark.parametrize(
    "text, number",
    [
        (None, BLURPLE),
        ("", BLURPLE),
        ("#ff0000", 0xFF0000),
        ("FF0000", 0xFF0000),
        ("##00ff00", 0x00FF00),
        ("#f00", 0xFF0000),
        ("abc", 0xAABBCC),
        ("#12345", BLURPLE),
        ("red", BLURPLE),
        ("#zzzzzz", BLURPLE),
    ],
)
def test_vanity_colors_are_read_as_the_color_service_answers(text, number):
    assert designer.vanity_color(text) == number


def booster_records():
    """Every shape the booster thank-you has been saved in: all five keys, or only some."""
    for texts in TEXT_SHAPES[1:]:
        named = {"message": texts["content"], **texts}
        del named["content"]
        for color in COLOR_TEXTS[1:]:
            yield {**named, "color": color}
    yield {"message": "m", "title": "t"}
    yield {"title": "t", "color": "#0f0"}
    yield {"image": "https://x/y.png"}


@pytest.mark.parametrize("record", booster_records())
def test_a_booster_thank_you_is_loaded_and_written_back_without_a_change(record):
    message = BOOSTER_THANKS.load(record)
    assert BOOSTER_THANKS.dump(message, record) == record
    written = BOOSTER_THANKS.dump(message)
    assert set(written) == {"message", "title", "description", "color", "image"}
    assert BOOSTER_THANKS.load(written) == message
    sent = booster.parse_color(record.get("color", "#FF73FA")).value
    assert message["embed_data"]["color"] == sent
    assert booster.parse_color(written["color"]).value == sent
    for key, name in (("message", "content"), ("title", "title"), ("image", "image")):
        assert designer.part(message, name) == record.get(key, "") == written[key]


def test_a_server_with_no_booster_thank_you_starts_from_the_default_color():
    message = BOOSTER_THANKS.load(None)
    assert message == {**designer.blank(), "embed_data": message["embed_data"]}
    assert message["embed_data"]["color"] == 0xFF73FA
    assert BOOSTER_THANKS.dump(message) == {
        "message": "",
        "title": "",
        "description": "",
        "color": "#ff73fa",
        "image": "",
    }
    assert designer.booster_color("") == designer.booster_color("pink") == PINK


SECTIONS = [
    {},
    {"color": "#5865F2"},
    {"title": "Partners", "color": "#5865F2"},
    {"description": "Our friends", "color": "#ff0000"},
    {"title": "T", "description": "D", "color": "abc", "thumbnail": "https://t"},
    {"title": "T", "color": "##00FF00", "image": "https://i"},
    {"title": "T", "color": "0x1234", "thumbnail": "https://t", "image": "https://i"},
    {"title": "T", "color": "#F"},
    {"title": "T"},
    {"image": "https://i", "color": "#5865f2"},
]


# The hex codes a posted partner panel shows as a color.
PANEL_HEX = re.compile(r"(#*|0[xX])[0-9a-fA-F]{1,6}")


@pytest.mark.parametrize("section", SECTIONS)
def test_a_partner_panel_section_is_loaded_and_written_back_without_a_change(section):
    message = PARTNER_PANEL.load(section)
    assert PARTNER_PANEL.dump(message, section) == section
    written = PARTNER_PANEL.dump(message)
    assert PARTNER_PANEL.load(written) == message
    assert all(written.values()) and PANEL_HEX.fullmatch(written["color"])
    sent = partnerPanel.edge(section, 0, "Hint", "Header")
    again = partnerPanel.edge(written, 0, "Hint", "Header")
    assert look(again) == look(sent)
    if sent.title != "Hint":
        assert look(preview(message)) == look(sent)
    assert message["embed_data"]["color"] == partnerPanel.color(
        section.get("color", partnerPanel.BLURPLE)
    )


def test_a_partner_color_the_panel_cannot_read_falls_back_to_blurple():
    for text in ("", "red", "#1234567", "#12 34", None):
        assert not PANEL_HEX.fullmatch(text or "")
        assert designer.partner_color(text) == BLURPLE
    for text in ("#5865F2", "abc", "0XFF", "###1"):
        assert designer.partner_color(text) == partnerPanel.color(text)


@pytest.mark.parametrize(
    "format, stored, fallback",
    [
        (TAG_THANKS, "#1234567", BLURPLE),
        (TAG_THANKS, "#", BLURPLE),
        (TAG_THANKS, "#zzz", BLURPLE),
        (PARTNER_PANEL, "#1234567", BLURPLE),
        (PARTNER_PANEL, "", BLURPLE),
        (PARTNER_PANEL, "red", BLURPLE),
    ],
)
def test_a_color_the_system_cannot_post_with_is_written_back_as_the_one_previewed(
    format, stored, fallback
):
    record = {"title": "T", "color": stored}
    message = format.load(record)
    assert message["embed_data"]["color"] == fallback
    assert format.dump(message, record)["color"] == f"#{fallback:06x}"
    assert format.load(format.dump(message, record)) == message


def test_a_stored_color_the_live_tag_code_fails_on_posts_again_once_saved():
    row = {"content": "", "title": "T", "description": "", "image": ""}
    row["color"] = "#zzz"
    with pytest.raises(ValueError):
        tagEvent.thanks_embed(row, member(), member().guild)
    saved = TAG_THANKS.dump(TAG_THANKS.load(row), row)
    sent = tagEvent.thanks_embed(saved, member(), member().guild)
    assert sent.colour.value == BLURPLE


def test_a_stored_partner_color_the_panel_fails_on_posts_again_once_saved():
    section = {"title": "T", "color": "#1234567"}
    assert partnerPanel.color(section["color"]) > 0xFFFFFF
    saved = PARTNER_PANEL.dump(PARTNER_PANEL.load(section), section)
    assert partnerPanel.color(saved["color"]) == BLURPLE


@pytest.mark.parametrize(
    "format", [TAG_THANKS, VANITY_THANKS, BOOSTER_THANKS, PARTNER_PANEL]
)
def test_values_stored_as_numbers_are_read_and_a_number_color_is_cleaned(format):
    record = {"title": 5, "description": 1.5, "color": 16711680}
    message = format.load(record)
    data = message["embed_data"]
    assert (data["title"], data["description"], data["color"]) == ("5", "1.5", 0xFF0000)
    written = format.dump(message, record)
    assert (written["title"], written["description"]) == (5, 1.5)
    assert written["color"] == "#ff0000"
    for odd in (-1, 0x1000000, True, 1.5, ["#fff"]):
        assert format.load({"color": odd}) == format.load({"color": None})
        assert isinstance(
            format.dump(format.load({"color": odd}), {"color": odd})["color"], str
        )


def test_a_changed_part_is_written_and_the_rest_stays_as_stored():
    row = THANKS_ROWS[0] | {"color": "#FF0000", "title": None, "content": "hi"}
    message = TAG_THANKS.load(row)
    message["embed_data"]["title"] = "New"
    assert TAG_THANKS.dump(message, row) == {
        "content": "hi",
        "title": "New",
        "description": None,
        "color": "#FF0000",
        "image": None,
    }
    message["embed_data"]["color"] = 0x00FF00
    assert TAG_THANKS.dump(message, row)["color"] == "#00ff00"
    section = {"title": "T", "thumbnail": "https://t", "color": "abc"}
    message = PARTNER_PANEL.load(section)
    message["embed_data"].update(title="", description="D", thumbnail="")
    assert PARTNER_PANEL.dump(message, section) == {"description": "D", "color": "abc"}
    message["embed_data"]["color"] = None
    assert PARTNER_PANEL.dump(message, {}) == {"description": "D"}
    record = {"message": "m"}
    message = BOOSTER_THANKS.load(record)
    message["embed_data"]["image"] = "https://i"
    assert BOOSTER_THANKS.dump(message, record) == {
        "message": "m",
        "image": "https://i",
    }


def test_each_format_names_the_parts_its_system_can_show():
    thanks = ("content", "title", "description", "color", "image")
    assert TAG_THANKS.parts == VANITY_THANKS.parts == BOOSTER_THANKS.parts == thanks
    assert PARTNER_PANEL.parts == (
        "title",
        "description",
        "color",
        "thumbnail",
        "image",
    )
    assert set(COOP_PANEL.parts) < set(designer.ALL_PARTS)
    assert not {"fields", "links", "author"} & set(COOP_PANEL.parts)


class TagForm:
    """The form /tag thanks had, which saved the five texts as they were typed."""

    def __init__(self):
        self.children = [SimpleNamespace() for _ in MESSAGE_KEYS]

    async def on_submit(self, it):
        typed_in = (box._value for box in self.children)
        await tag_store.set_message(it.client.pool, it.guild.id, *typed_in)


async def test_tag_and_vanity_rows_go_through_the_real_stores_unchanged(pool):
    typed_in = ("Thanks {mention}", "Title", "", "#FF0000", "")
    for store, modal, format in (
        (tag_store, TagForm, TAG_THANKS),
        (vanity_store, None, VANITY_THANKS),
    ):
        await store.create(pool)
        await store.set_thanks(pool, GUILD, 30, False)
        untouched = await store.thanks(pool, GUILD)
        assert format.dump(format.load(untouched), untouched) == {
            key: None for key in MESSAGE_KEYS
        }
        if modal is None:
            await store.set_message(pool, GUILD, *typed_in)
        else:
            form = modal()
            typed(form, *typed_in)
            it = press()
            it.client.pool, it.guild.id = pool, GUILD
            await form.on_submit(it)
        row = await store.thanks(pool, GUILD)
        message = format.load(row)
        assert message["message_content"] == "Thanks {mention}"
        assert message["embed_data"]["color"] == 0xFF0000
        await store.set_message(pool, GUILD, **format.dump(message, row))
        assert await store.thanks(pool, GUILD) == row
        message["embed_data"]["description"] = "New"
        await store.set_message(pool, GUILD, **format.dump(message, row))
        saved = await store.thanks(pool, GUILD)
        assert saved["description"] == "New" and saved["color"] == "#FF0000"
        assert (saved["channel_id"], saved["dm"]) == (30, False)


PANEL_OPTIONS = [
    {},
    {"message": "Ask here"},
    {"title": "Co-op"},
    {"description": "Press a button"},
    {"message": "hi", "title": "Co-op", "description": "Press", "color": "#ff0000"},
    {"title": "Co-op", "color": "teal", "thumbnail": "https://t", "image": "https://i"},
    {"title": "Co-op", "footer": "Have fun"},
    {"title": "Co-op", "footer": "Have fun", "footer_icon": "yes", "footer_time": True},
    {"description": "d", "footer_time": True},
    {"title": "Co-op", "color": "nonsense"},
]


async def posted_panel(options):
    """Builds a co-op panel as the command posted it while it took the design as arguments, and gives the message Discord would hand back."""
    guild = MagicMock()
    guild.icon.url = "https://cdn/icon.png"
    sent = await legacy_panel(guild, **options)
    shown = sent["embed"] and discord.Embed.from_dict(sent["embed"].to_dict())
    return SimpleNamespace(content=sent["content"], embeds=[shown] if shown else [])


@pytest.mark.parametrize("options", PANEL_OPTIONS)
async def test_a_co_op_panel_is_loaded_and_written_back_without_a_change(options):
    posted = await posted_panel(options)
    message = COOP_PANEL.load(posted)
    again = COOP_PANEL.dump(message, posted)
    assert again["content"] == posted.content == options.get("message", "")
    if not posted.embeds:
        assert again["embed"] is None and message["embed_data"]["color"] is None
        return
    assert again["embed"].to_dict() == posted.embeds[0].to_dict()
    assert look(preview(message)) == look(posted.embeds[0])
    assert message["embed_data"]["timestamp"] is bool(options.get("footer_time"))
    fresh = COOP_PANEL.dump(message)["embed"].to_dict()
    fresh.pop("timestamp", None)
    old = posted.embeds[0].to_dict()
    old.pop("timestamp", None)
    assert fresh == old


async def test_a_co_op_panel_keeps_what_the_designer_cannot_edit():
    old = discord.Embed(title="Co-op", url="https://u", colour=0x123456)
    old.set_author(name="Fischl", url="https://a", icon_url="https://ai")
    old.add_field(name="n", value="v", inline=False)
    old.timestamp = datetime.datetime(2024, 1, 2, tzinfo=datetime.timezone.utc)
    posted = SimpleNamespace(content="hi", embeds=[old])
    message = COOP_PANEL.load(posted)
    assert COOP_PANEL.dump(message, posted)["embed"].to_dict() == old.to_dict()
    message["message_content"] = "new"
    message["embed_data"].update(title="", color=None, image="https://i")
    message["embed_data"]["footer"] = {"text": "foot", "icon_url": ""}
    changed = COOP_PANEL.dump(message, posted)
    assert changed["content"] == "new"
    kept = {k: v for k, v in old.to_dict().items() if k not in ("title", "color")}
    assert changed["embed"].to_dict() == {
        **kept,
        "image": {"url": "https://i"},
        "footer": {"text": "foot"},
    }


async def test_a_co_op_panel_gains_and_loses_its_embed_and_time():
    plain = SimpleNamespace(content="hi", embeds=[])
    message = COOP_PANEL.load(plain)
    message["embed_data"].update(description="Now with text", timestamp=True)
    made = COOP_PANEL.dump(message, plain)["embed"]
    assert (made.description, made.colour) == ("Now with text", None)
    assert made.timestamp is not None
    posted = await posted_panel({"title": "Co-op", "footer_time": True})
    message = COOP_PANEL.load(posted)
    message["embed_data"]["timestamp"] = False
    assert COOP_PANEL.dump(message, posted)["embed"].timestamp is None
    message["embed_data"]["title"] = ""
    assert COOP_PANEL.dump(message, posted) == {"content": "", "embed": None}


# The screens


def saver(answer=None):
    """A caller's save and done; `save` gives `answer`."""
    return SimpleNamespace(save=AsyncMock(return_value=answer), done=AsyncMock())


async def opened(message=None, it=None, caller=None, **options):
    """Opens the designer for Amy; gives its first screen, the interaction and the caller's callbacks."""
    it, caller = it or press(), caller or saver()
    options.setdefault("done", caller.done)
    message = designer.blank() if message is None else message
    await designer.open(it, message, save=caller.save, **options)
    shown = it.response.send_message.await_args.kwargs
    DRAFTS.append(shown["view"].editor)
    return shown["view"], it, caller


@pytest.fixture(autouse=True)
async def no_timers_left():
    """Drops the expiry timers of the designers a test opened."""
    yield
    while DRAFTS:
        DRAFTS.pop().rest()


def labels(view) -> list:
    """Gives the labels of a view's buttons."""
    return [item.label for item in view.children if isinstance(item, Button)]


def menu(view) -> Select:
    """Gives the color menu of the first screen."""
    return next(item for item in view.children if isinstance(item, Select))


def hello(**parts) -> dict:
    """A message that says Hello in its title, plus the given embed parts."""
    message = designer.blank()
    message["embed_data"].update({"title": "Hello", **parts})
    return message


async def answer(screen, label, *values):
    """Presses a button that opens a form, types into it and sends it; gives the form's interaction."""
    await use(screen, control(screen, label), it := press())
    form = it.response.send_modal.await_args.args[0]
    sent = press()
    await typed(form, *values).on_submit(sent)
    return sent


async def test_the_designer_opens_privately_with_the_preview_and_a_note():
    message = hello(description="World", color=0x123456)
    screen, it, _ = await opened(
        message, title="Thank-You Message", parts=TAG_THANKS.parts
    )
    shown = it.response.send_message.await_args.kwargs
    assert shown["ephemeral"] is True and shown["content"] is None
    first, note = shown["embeds"]
    assert look(first) == ("Hello", "World", 0x123456, None, None)
    assert (note.title, note.description) == (
        "Thank-You Message",
        "This is a preview. Nothing is saved until you press **Save**.",
    )
    assert isinstance(screen, Designer) and not screen.editor.timer.done()
    assert labels(screen) == ["Edit Text", "Edit Images", "Save", "Cancel"]
    assert screen.editor.anchor is it and screen.editor.screen is screen
    message["embed_data"]["title"] = "Changed outside"
    assert screen.editor.embed_data["title"] == "Hello"


async def test_the_designer_opens_as_a_followup_on_an_answered_interaction():
    it = press()
    await it.response.defer()
    await designer.open(it, hello(), save=AsyncMock())
    sent = it.followup.send.await_args.kwargs
    assert sent["ephemeral"] is True and sent["wait"] is True
    it.response.send_message.assert_not_awaited()
    screen = sent["view"]
    edit = it.followup.send.return_value.edit
    assert screen.editor.anchor.edit_original_response is edit
    assert screen.editor.anchor.followup is it.followup
    await screen.update_message()
    assert edit.await_args.kwargs["view"] is screen


async def test_only_the_parts_the_caller_allows_can_be_edited():
    screen, _, _ = await opened()
    assert labels(screen) == [
        "Edit Text",
        "Edit Images",
        "Edit Fields",
        "Edit Links",
        "Show Time",
        "Save",
        "Cancel",
    ]
    assert menu(screen).placeholder == "Select a color"
    screen, _, _ = await opened(parts=("content",))
    assert labels(screen) == ["Edit Text", "Save", "Cancel"]
    assert not [item for item in screen.children if isinstance(item, Select)]
    screen, _, _ = await opened(parts=PARTNER_PANEL.parts)
    await use(screen, control(screen, "Edit Text"), it := press())
    form = it.response.send_modal.await_args.args[0]
    assert [box.label for box in form.children] == ["Embed Title", "Embed Description"]
    await use(screen, control(screen, "Edit Images"), it := press())
    form = it.response.send_modal.await_args.args[0]
    assert [box.label for box in form.children] == [
        "Large Image Link",
        "Small Image Link",
    ]


async def test_edit_text_asks_for_the_texts_and_shows_them_at_once():
    message = hello(footer={"text": "foot", "icon_url": ""})
    message["message_content"] = "hi"
    screen, _, _ = await opened(message)
    await use(screen, control(screen, "Edit Text"), it := press())
    it.response.defer.assert_not_awaited()
    form = it.response.send_modal.await_args.args[0]
    boxes = [
        (box.label, box.default, box.max_length, box.required, box.placeholder)
        for box in form.children
    ]
    assert form.title == "Edit Text" and boxes == [
        ("Message Text", "hi", 2000, False, None),
        ("Embed Title", "Hello", 256, False, None),
        ("Embed Description", None, 4000, False, None),
        ("Footer Text", "foot", 2048, False, None),
        ("Author Name", None, 256, False, None),
    ]
    sent = press()
    await typed(form, " Hey \n", "", "Body", "", "Me").on_submit(sent)
    shown = sent.response.edit_message.await_args.kwargs
    assert shown["content"] == " Hey \n" and shown["view"] is screen
    assert (shown["embeds"][0].description, shown["embeds"][0].author.name) == (
        "Body",
        "Me",
    )
    assert shown["embeds"][0].title is None and len(shown["embeds"]) == 2
    assert screen.editor.anchor is sent
    sent.followup.send.assert_not_awaited()


async def test_a_text_longer_than_its_box_is_cut_in_the_box_only():
    message = designer.blank()
    message["message_content"] = "x" * 2500
    screen, it, _ = await opened(message)
    assert it.response.send_message.await_args.kwargs["content"] == "x" * 2000
    note = it.response.send_message.await_args.kwargs["embeds"][-1]
    assert (
        f"{NO} **Message Text** would be 2500 characters long when posted and"
        " Discord allows 2000. Shorten it."
    ) in note.description
    await use(screen, control(screen, "Edit Text"), it := press())
    form = it.response.send_modal.await_args.args[0]
    assert form.children[0].default == "x" * 2000
    await use(screen, control(screen, "Save"), it := press())
    it.response.send_message.assert_awaited_once_with(
        f"{NO} **Message Text** would be 2500 characters long when posted and"
        " Discord allows 2000. Shorten it.",
        ephemeral=True,
    )


async def test_a_text_the_box_cut_is_kept_whole_when_it_comes_back_unchanged():
    message = hello(description="d" * 4096)
    screen, _, caller = await opened(message)
    await use(screen, control(screen, "Edit Text"), it := press())
    form = it.response.send_modal.await_args.args[0]
    assert form.children[2].default == "d" * 4000 and form.timeout == 840
    await typed(form, "", "New title", "d" * 4000, "", "").on_submit(press())
    data = screen.editor.embed_data
    assert (data["title"], len(data["description"])) == ("New title", 4096)
    await typed(form, "", "New title", "d" * 3999, "", "").on_submit(press())
    assert len(screen.editor.embed_data["description"]) == 3999


@pytest.mark.parametrize(
    "name, label, limit",
    [
        ("title", "Embed Title", 256),
        ("description", "Embed Description", 4096),
        ("footer", "Footer Text", 2048),
        ("author", "Author Name", 256),
    ],
)
async def test_a_part_that_a_placeholder_makes_too_long_is_cut_in_the_preview_and_not_saved(
    name, label, limit
):
    message = hello()
    designer.set_part(message, name, "{server}" + "x" * (limit - 8))
    screen, it, caller = await opened(
        message, fill=lambda text: text.replace("{server}", "S" * 20)
    )
    first, note = it.response.send_message.await_args.kwargs["embeds"]
    shown = {
        "title": first.title,
        "description": first.description,
        "footer": first.footer.text,
        "author": first.author.name,
    }[name]
    assert len(shown) == limit and shown.startswith("S" * 20)
    said = (
        f"{NO} **{label}** would be {limit + 12} characters long when posted and"
        f" Discord allows {limit}. Shorten it."
    )
    assert said in note.description
    await use(screen, control(screen, "Save"), it := press())
    it.response.send_message.assert_awaited_once_with(said, ephemeral=True)
    caller.save.assert_not_awaited()
    assert len(designer.part(designer.message_of(screen.editor), name)) == limit


async def test_a_field_that_is_too_long_is_cut_in_the_preview_and_not_saved():
    field = {"name": "n" * 257, "value": "{server}" + "v" * 1016, "inline": False}
    screen, it, caller = await opened(
        hello(fields=[field]), fill=lambda text: text.replace("{server}", "S" * 9)
    )
    first, note = it.response.send_message.await_args.kwargs["embeds"]
    shown = first.fields[0]
    assert (len(shown.name), len(shown.value)) == (256, 1024)
    assert "**Field 1 Name** would be 257 characters long" in note.description
    assert "**Field 1 Value** would be 1025 characters long" in note.description
    await use(screen, control(screen, "Save"), press())
    caller.save.assert_not_awaited()


async def test_a_link_button_without_a_usable_link_is_not_saved():
    message = hello()
    message["button_links"] = [
        {"label": "Site", "url": "not a link", "emoji": ""},
        {"label": "", "url": "ftp://x", "emoji": "🔗"},
        {"label": "Fine", "url": "https://x.example", "emoji": ""},
    ]
    screen, it, caller = await opened(message)
    note = it.response.send_message.await_args.kwargs["embeds"][-1]
    said = (
        f"{NO} The link button **Site** has no link I can use. Press **Edit Links**"
        " to fix it."
    )
    assert said in note.description and "**ftp://x**" in note.description
    assert "**Fine**" not in note.description
    await use(screen, control(screen, "Save"), it := press())
    it.response.send_message.assert_awaited_once_with(said, ephemeral=True)
    caller.save.assert_not_awaited()


async def test_edit_images_keeps_links_and_refuses_what_is_no_link():
    screen, _, _ = await opened(hello(image="https://old/i.png"))
    sent = await answer(
        screen, "Edit Images", "not a link", " https://t/t.png ", "", "ftp://x"
    )
    data = screen.editor.embed_data
    assert (data["image"], data["thumbnail"]) == (
        "https://old/i.png",
        "https://t/t.png",
    )
    assert data["footer"]["icon_url"] == ""
    assert sent.followup.send.await_args.args[0] == (
        f"{NO} I left **Large Image Link** as it was, because what you typed isn't a"
        " link. A link starts with `https://`.\n"
        f"{NO} I left **Footer Icon Link** as it was, because what you typed isn't a"
        " link. A link starts with `https://`."
    )
    shown = sent.response.edit_message.await_args.kwargs["embeds"][0]
    assert (shown.image.url, shown.thumbnail.url) == (
        "https://old/i.png",
        "https://t/t.png",
    )
    sent = await answer(screen, "Edit Images", "", "", "", "")
    assert (data["image"], data["thumbnail"]) == ("", "")
    sent.followup.send.assert_not_awaited()


async def test_a_stored_link_discord_would_refuse_is_named_and_left_out_of_the_preview():
    screen, it, caller = await opened(hello(image="not a link", thumbnail="https://t"))
    first, note = it.response.send_message.await_args.kwargs["embeds"]
    assert (first.image.url, first.thumbnail.url) == (None, "https://t")
    problem = (
        f"{NO} **Large Image Link** isn't a link I can show. Press **Edit Images** to"
        " fix it."
    )
    assert problem in note.description
    await use(screen, control(screen, "Save"), it := press())
    it.response.send_message.assert_awaited_once_with(problem, ephemeral=True)
    caller.save.assert_not_awaited()
    assert screen.editor.embed_data["image"] == "not a link"


async def test_an_embed_longer_than_discord_allows_cannot_be_saved():
    fields = [{"name": "n", "value": "v" * 1000, "inline": False}] * 3
    screen, it, caller = await opened(hello(description="d" * 3500, fields=fields))
    shown = it.response.send_message.await_args.kwargs["embeds"]
    assert len(shown) == 1 and "The embed is 6508 characters long" in (
        shown[0].description
    )
    await use(screen, control(screen, "Save"), it := press())
    assert it.response.send_message.await_args.args[0] == (
        f"{NO} The embed is 6508 characters long and Discord allows 6000. Shorten it."
    )
    caller.save.assert_not_awaited()


async def test_an_embed_that_leaves_no_room_for_the_note_is_saved_unseen():
    screen, it, caller = await opened(
        hello(description="d" * 3990, footer={"text": "f" * 1990, "icon_url": ""})
    )
    shown = it.response.send_message.await_args.kwargs["embeds"]
    assert len(shown) == 1 and shown[0].description.endswith(
        "The embed is too long to show next to this note."
    )
    await use(screen, control(screen, "Save"), press())
    caller.save.assert_awaited_once()


async def test_the_preview_fills_the_placeholders_and_the_note_lists_them():
    message = hello(description="In {server}")
    message["message_content"] = "Hi {mention}"
    message["embed_data"]["fields"] = [
        {"name": "{server}", "value": "{mention}", "inline": True}
    ]
    names = {"{mention}": "mentions the member", "{server}": "is the server's name"}

    def fill(text):
        return text.replace("{mention}", "<@7>").replace("{server}", "Tavern")

    screen, it, caller = await opened(message, placeholders=names, fill=fill)
    shown = it.response.send_message.await_args.kwargs
    first, note = shown["embeds"]
    assert (shown["content"], first.description) == ("Hi <@7>", "In Tavern")
    assert (first.fields[0].name, first.fields[0].value) == ("Tavern", "<@7>")
    assert note.description.endswith(
        "**Placeholders**\n`{mention}` mentions the member\n`{server}` is the"
        " server's name"
    )
    await use(screen, control(screen, "Save"), press())
    saved = caller.save.await_args.args[1]
    assert saved["message_content"] == "Hi {mention}"
    assert saved["embed_data"]["description"] == "In {server}"


async def test_an_empty_message_says_so_and_is_not_saved_unless_allowed():
    screen, it, caller = await opened()
    shown = it.response.send_message.await_args.kwargs
    assert shown["content"] is None and len(shown["embeds"]) == 1
    assert shown["embeds"][0].description == (
        "Nothing is written yet. Use the buttons below, then press **Save**."
    )
    await use(screen, control(screen, "Save"), it := press())
    it.response.send_message.assert_awaited_once_with(
        f"{NO} The message is empty. Add some text first.", ephemeral=True
    )
    caller.save.assert_not_awaited()
    screen, _, caller = await opened(empty_ok=True)
    await use(screen, control(screen, "Save"), press())
    caller.save.assert_awaited_once()


async def test_the_color_menu_offers_names_and_marks_the_color_set_now():
    thanks = TAG_THANKS.parts
    screen, _, _ = await opened(hello(color=pickers.COLORS["teal"]), parts=thanks)
    options = menu(screen).options
    assert [o.label for o in options] == [
        *(name.title() for name in pickers.COLORS),
        "Another Color",
    ]
    assert [o.label for o in options if o.default] == ["Teal"]
    assert options[-1].description == "Type a color name or a hex code"
    screen, _, _ = await opened(hello(color=0x00A1B2), parts=thanks)
    options = menu(screen).options
    assert (options[0].label, options[0].default) == ("#00a1b2", True)
    assert sum(o.default for o in options) == 1 and len(options) <= 25
    screen, _, _ = await opened(hello(color=None), parts=COOP_PANEL.parts)
    options = menu(screen).options
    assert [(o.label, o.default) for o in options[-2:]] == [
        ("No Color", True),
        ("Another Color", False),
    ]
    assert not any(o.label.isdigit() for o in options)


async def test_picking_a_color_shows_it_at_once():
    screen, _, _ = await opened(hello(), parts=COOP_PANEL.parts)
    it = press(data={"values": [str(pickers.COLORS["red"])]})
    await use(screen, menu(screen), it)
    shown = it.response.edit_message.await_args.kwargs
    assert shown["embeds"][0].colour.value == 0xED4245
    again = shown["view"]
    assert again is not screen and [
        o.label for o in menu(again).options if o.default
    ] == ["Red"]
    it = press(data={"values": ["none"]})
    await use(again, menu(again), it)
    assert it.response.edit_message.await_args.kwargs["embeds"][0].colour is None
    assert again.editor.embed_data["color"] is None


@pytest.mark.parametrize(
    "text, number", [("teal", 0x1ABC9C), ("#00A1B2", 0x00A1B2), ("f0a", 0xFF00AA)]
)
async def test_another_color_takes_a_name_or_a_hex_code(text, number):
    screen, _, _ = await opened(hello())
    it = press(data={"values": ["other"]})
    await use(screen, menu(screen), it)
    form = it.response.send_modal.await_args.args[0]
    assert (form.title, form.color.label) == ("Another Color", "Color Name or Hex Code")
    assert form.color.default == f"#{BLURPLE:06x}"
    sent = press()
    form.color._value = text
    await form.on_submit(sent)
    assert screen.editor.embed_data["color"] == number
    assert sent.response.edit_message.await_args.kwargs["embeds"][0].colour.value == (
        number
    )
    sent.followup.send.assert_not_awaited()


async def test_another_color_that_is_no_color_is_refused_and_changes_nothing():
    screen, _, _ = await opened(hello(color=None), parts=COOP_PANEL.parts)
    it = press(data={"values": ["other"]})
    await use(screen, menu(screen), it)
    form = it.response.send_modal.await_args.args[0]
    assert form.color.default is None
    sent = press()
    form.color._value = "16711680"
    await form.on_submit(sent)
    assert screen.editor.embed_data["color"] is None
    sent.response.edit_message.assert_awaited_once()
    sent.followup.send.assert_awaited_once_with(
        f"{NO} I can't read `16711680` as a color. Use a name like `red` or `teal`,"
        " or a hex code like `#5865F2`.",
        ephemeral=True,
    )


async def test_show_time_toggles_the_time_under_the_embed():
    screen, _, _ = await opened(hello())
    await use(screen, control(screen, "Show Time"), it := press())
    shown = it.response.edit_message.await_args.kwargs
    assert shown["embeds"][0].timestamp is not None
    again = shown["view"]
    assert "Hide Time" in labels(again)
    await use(again, control(again, "Hide Time"), it := press())
    assert it.response.edit_message.await_args.kwargs["embeds"][0].timestamp is None


async def test_save_acknowledges_hands_over_a_copy_and_returns_to_the_caller():
    order = []
    caller = saver()
    caller.save.side_effect = lambda *_: order.append("saved")
    caller.done.side_effect = lambda *_: order.append("done")
    screen, _, _ = await opened(hello(), caller=caller)
    it = press()
    it.response.defer.side_effect = lambda: order.append("acknowledged")
    it.delete_original_response.side_effect = lambda: order.append("closed")
    await use(screen, control(screen, "Save"), it)
    assert order == ["acknowledged", "saved", "closed", "done"]
    saved = caller.save.await_args.args
    assert saved[0] is it and saved[1] == hello()
    assert saved[1]["embed_data"] is not screen.editor.embed_data
    caller.done.assert_awaited_once_with(it)
    assert screen.is_finished() and screen.editor.screen is None
    it.response.send_message.assert_not_awaited()


async def test_without_a_caller_to_return_to_the_designer_ends_with_a_line():
    screen, _, caller = await opened(hello(), done=None)
    await use(screen, control(screen, "Save"), it := press())
    it.edit_original_response.assert_awaited_once_with(
        content=f"{YES} Message saved.", embeds=[], view=None
    )
    it.delete_original_response.assert_not_awaited()
    screen, _, caller = await opened(hello(), done=None)
    await use(screen, control(screen, "Cancel"), it := press())
    it.edit_original_response.assert_awaited_once_with(
        content=CANCELLED, embeds=[], view=None
    )
    caller.save.assert_not_awaited()


async def test_a_caller_can_refuse_the_save_and_keep_the_designer_open():
    screen, _, caller = await opened(hello(), caller=saver(f"{NO} Not now."))
    await use(screen, control(screen, "Save"), it := press())
    it.followup.send.assert_awaited_once_with(f"{NO} Not now.", ephemeral=True)
    it.delete_original_response.assert_not_awaited()
    caller.done.assert_not_awaited()
    assert not screen.is_finished() and screen.editor.busy is False


async def test_a_save_that_fails_gets_the_apology_and_can_be_tried_again(caplog):
    caller = saver()
    caller.save.side_effect = RuntimeError("secret detail")
    screen, _, _ = await opened(hello(), caller=caller)
    await use(screen, control(screen, "Save"), it := press())
    it.followup.send.assert_awaited_once_with(replies.WENT_WRONG, ephemeral=True)
    assert (
        "The message designer failed" in caplog.text and "secret detail" in caplog.text
    )
    assert screen.editor.busy is False and not screen.is_finished()
    caller.done.assert_not_awaited()


async def test_a_second_press_while_saving_is_acknowledged_and_ignored():
    screen, _, caller = await opened(hello())
    screen.editor.busy = True
    await use(screen, control(screen, "Save"), it := press())
    it.response.defer.assert_awaited_once_with()
    caller.save.assert_not_awaited()


async def test_cancel_closes_the_designer_and_returns_to_the_caller():
    screen, _, caller = await opened(hello())
    await use(screen, control(screen, "Cancel"), it := press())
    it.response.defer.assert_awaited_once_with()
    it.delete_original_response.assert_awaited_once_with()
    caller.done.assert_awaited_once_with(it)
    caller.save.assert_not_awaited()


async def test_returning_to_the_caller_survives_a_designer_message_that_is_gone():
    screen, _, caller = await opened(hello())
    it = press()
    it.delete_original_response.side_effect = lost()
    await use(screen, control(screen, "Save"), it)
    caller.done.assert_awaited_once_with(it)


async def test_only_the_member_who_opened_the_designer_can_press():
    screen, _, caller = await opened(hello())
    stranger = press(user=BEN)
    await use(screen, control(screen, "Save"), stranger)
    stranger.response.send_message.assert_awaited_once_with(NOT_YOURS, ephemeral=True)
    caller.save.assert_not_awaited()


async def test_the_designer_expires_through_the_newest_answer_that_redrew_it(
    monkeypatch,
):
    monkeypatch.setattr(designer, "LIFETIME", 0.05)
    screen, it, _ = await opened(hello())
    await use(screen, control(screen, "Edit Fields"), turn := press())
    fields = turn.response.edit_message.await_args.kwargs["view"]
    assert isinstance(fields, FieldsScreen) and screen.editor.screen is fields
    await asyncio.sleep(0.1)
    sent = turn.edit_original_response.await_args.kwargs
    turn.edit_original_response.assert_awaited_once()
    assert sent["view"] is fields and sent["content"] == EXPIRED
    assert len(sent["embeds"]) == 2 and len(fields.children) > 1
    assert all(item.disabled for item in fields.children)
    it.edit_original_response.assert_not_awaited()
    assert fields.is_finished() and screen.editor.screen is None


async def test_presses_that_do_not_redraw_do_not_put_the_expiry_off(monkeypatch):
    """A form left open, a refused Save and another member's press leave the expiry on the answer that can still edit."""
    monkeypatch.setattr(designer, "LIFETIME", 0.1)
    screen, it, _ = await opened(designer.blank())
    timer = screen.editor.timer
    await asyncio.sleep(0.06)
    await use(screen, control(screen, "Edit Text"), opening := press())
    await use(screen, control(screen, "Save"), refused := press())
    await use(screen, control(screen, "Save"), press(user=BEN))
    assert screen.editor.timer is timer and screen.editor.anchor is it
    await asyncio.sleep(0.06)
    it.edit_original_response.assert_awaited_once()
    sent = it.edit_original_response.await_args.kwargs
    assert sent["view"] is screen and sent["content"] == EXPIRED
    assert all(item.disabled for item in screen.children)
    opening.edit_original_response.assert_not_awaited()
    refused.edit_original_response.assert_not_awaited()


async def test_expiry_survives_a_designer_that_was_dismissed(monkeypatch):
    monkeypatch.setattr(designer, "LIFETIME", 0)
    screen, it, _ = await opened(hello())
    it.edit_original_response.side_effect = lost()
    await asyncio.sleep(0.01)
    assert screen.editor.timer.exception() is None and screen.is_finished()


async def test_a_closed_designer_drops_its_timer():
    screen, _, _ = await opened(hello())
    timer = screen.editor.timer
    await use(screen, control(screen, "Cancel"), press())
    await asyncio.sleep(0)
    assert timer.cancelled()


async def test_a_form_sent_after_the_screen_timed_out_gets_a_fresh_screen():
    screen, _, caller = await opened(hello())
    await use(screen, control(screen, "Edit Text"), it := press())
    form = it.response.send_modal.await_args.args[0]
    screen.stop()
    sent = press()
    await typed(form, "Typed for a long time", "Hello", "", "", "").on_submit(sent)
    shown = sent.response.edit_message.await_args.kwargs
    fresh = shown["view"]
    assert fresh is not screen and isinstance(fresh, Designer)
    assert not fresh.is_finished() and shown["content"] == "Typed for a long time"
    assert fresh.editor is screen.editor and fresh.editor.screen is fresh
    await use(fresh, control(fresh, "Save"), press())
    assert caller.save.await_args.args[1]["message_content"] == "Typed for a long time"


@pytest.fixture
def modals(monkeypatch):
    """Makes every modal answer at once."""
    monkeypatch.setattr(discord.ui.Modal, "wait", AsyncMock())


async def test_the_fields_screen_adds_a_field_and_goes_back(modals):
    screen, _, caller = await opened(hello())
    await use(screen, control(screen, "Edit Fields"), turn := press())
    shown = turn.response.edit_message.await_args.kwargs
    fields = shown["view"]
    assert len(shown["embeds"]) == 2 and fields.timeout is None
    assert labels(fields) == [
        "Add Field",
        "Edit Field",
        "Remove Field",
        "Move Up",
        "Move Down",
        "Back",
    ]

    async def typed_in(form):
        sent = press()
        await typed(form, "Name", "Value", "n").on_submit(sent)
        typed_in.sent = sent

    it = press()
    it.response.send_modal.side_effect = typed_in
    await use(fields, control(fields, "Add Field"), it)
    assert fields.editor.embed_data["fields"] == [
        {"name": "Name", "value": "Value", "inline": False}
    ]
    assert fields.editor.anchor is typed_in.sent
    redrawn = typed_in.sent.edit_original_response.await_args.kwargs
    assert redrawn["view"] is fields and redrawn["embeds"][0].fields[0].name == "Name"
    turn.edit_original_response.assert_not_awaited()
    await use(fields, control(fields, "Back"), back := press())
    home = back.response.edit_message.await_args.kwargs["view"]
    assert isinstance(home, Designer) and home.editor is screen.editor
    await use(home, control(home, "Save"), press())
    assert caller.save.await_args.args[1]["embed_data"]["fields"][0]["name"] == "Name"


async def test_a_list_form_left_open_until_it_times_out_selects_nothing(modals):
    screen, _, _ = await opened(hello())
    await use(screen, control(screen, "Edit Fields"), turn := press())
    fields = turn.response.edit_message.await_args.kwargs["view"]
    await use(fields, control(fields, "Add Field"), it := press())
    form = it.response.send_modal.await_args.args[0]
    assert form.timeout == 840 and fields.selected_index is None
    turn.edit_original_response.assert_awaited_once()
    assert turn.edit_original_response.await_args.kwargs["view"] is fields


async def test_a_list_form_that_outlives_the_designer_redraws_nothing(
    modals, monkeypatch
):
    monkeypatch.setattr(designer, "LIFETIME", 0)
    screen, _, _ = await opened(hello())
    await use(screen, control(screen, "Edit Fields"), turn := press())
    fields = turn.response.edit_message.await_args.kwargs["view"]
    await asyncio.sleep(0.01)
    turn.edit_original_response.assert_awaited_once()
    assert screen.editor.screen is None
    await use(fields, control(fields, "Add Field"), it := press())
    turn.edit_original_response.assert_awaited_once()
    it.followup.send.assert_not_awaited()


async def test_the_color_form_times_out_with_the_designer():
    screen, _, _ = await opened(hello())
    await use(screen, menu(screen), it := press(data={"values": ["other"]}))
    assert it.response.send_modal.await_args.args[0].timeout == 840


async def test_the_list_screens_stop_at_the_number_discord_takes(modals):
    field = {"name": "n", "value": "v", "inline": True}
    screen, _, _ = await opened(hello(fields=[dict(field) for _ in range(25)]))
    await use(screen, control(screen, "Edit Fields"), turn := press())
    fields = turn.response.edit_message.await_args.kwargs["view"]
    it = press(data={"custom_id": fields.add.custom_id})
    await use(fields, control(fields, "Add Field"), it)
    it.response.send_message.assert_awaited_once_with(
        f"{NO} A message can have at most 25 fields. Remove one first.",
        ephemeral=True,
    )
    it.response.send_modal.assert_not_awaited()
    it = press(data={"custom_id": fields.remove.custom_id})
    await use(fields, control(fields, "Remove Field"), it)
    assert len(fields.editor.embed_data["fields"]) == 24
    it = press(data={"custom_id": fields.add.custom_id}, user=BEN)
    await use(fields, control(fields, "Add Field"), it)
    it.response.send_message.assert_awaited_once_with(NOT_YOURS, ephemeral=True)


async def test_the_links_screen_previews_the_buttons_through_the_newest_answer(modals):
    message = hello()
    message["button_links"] = [{"label": "Site", "url": "https://x", "emoji": ""}]
    screen, _, _ = await opened(message)
    await use(screen, control(screen, "Edit Links"), turn := press())
    links = turn.response.edit_message.await_args.kwargs["view"]
    assert isinstance(links, LinksScreen)
    sent = turn.followup.send.await_args
    assert sent.args == ("**Button Preview**",) and sent.kwargs["ephemeral"] is True
    assert sent.kwargs["view"].children[0].url == "https://x"
    assert links.home() is Designer and links.modal.__mro__[1] is embed.ButtonLinkModal


async def test_the_embed_editor_itself_still_goes_home_to_its_own_first_screen():
    editor = embed.EmbedEditor(AMY, GUILD)
    editor.embed_data["title"] = "Hello"
    it = press()
    fields = embed.FieldsEditorView(editor, it)
    assert fields.home() is embed.EmbedMainView
    assert set(fields.shown()) == {"content", "embed", "view"}
    assert fields.shown()["embed"].title == "Hello" and fields.timeout == 840
    await fields.go_back.callback(turn := press())
    shown = turn.response.edit_message.await_args.kwargs
    assert type(shown["view"]) is embed.EmbedMainView and set(shown) == {
        "content",
        "embed",
        "view",
    }
    assert shown["content"] is None and shown["embed"].title == "Hello"


async def test_the_file_loads_as_an_extension():
    assert await designer.setup(None) is None
