import asyncio
import io
import json
import os

import discord
import pytest
from PIL import Image

from commands.Events import customize, helperFunctions, mora
from shared.Utility import panels
from tests import wire as wires
from utils import replies

NO, YES = replies.NO, replies.YES
USER, GUILD, CHANNEL = wires.AMY, wires.GUILD, wires.CHANNEL
SAMPLE = ("69,420", "69", "6,767", "67", "69,420", "69", "6,767", "67")
INTRO = "Change a part below and the card follows. Nothing is saved until you press **Save**."
NOTE = "*The numbers on the card are placeholders.*"
PIN_NOTE = "*It shows next to your name when you win a minigame.*"
FREE = [
    f"{INTRO}\n{NOTE}\n**Background:** Default",
    "**Profile Frame:** None",
    "**Font:** Default\n🔒 More fonts: Elite Track",
    "**Accent Color:** 🔒 Elite Track",
    "**Title:** None\n🔒 Custom titles: Elite Track",
    f"**Pinned Item:** None\n{PIN_NOTE}",
]
PAGES = [
    "Profile",
    "Stats",
    "XP",
    "Kingdom",
    "Settings",
    "Elite Track",
    "Select what to look at",
]
DRAWN = {
    "wears": None,
    "wallets": [("Sample", SAMPLE)],
    "who": ("u7", "Tavern"),
    "sample": True,
    "name": "Customize",
    "tone": mora.TONES["settings"],
}
PLAIN = {
    "bg": None,
    "frame": None,
    "accent": None,
    "font": customize.resolve_font_path(None),
    "avatar": None,
    "decoration": None,
    "moving": False,
    "title": None,
    "color": None,
    "elite": False,
    "customized": False,
}
ELITE = {
    "embed_color": True,
    "selected_font_unlocked": True,
    "selected_custom_title_unlocked": True,
    "selected_animated_background_unlocked": True,
}


def picture(size, kind="PNG", frames=1):
    """Gives the bytes of a plain picture, or of a GIF with several frames."""
    images = [Image.new("RGB", size, (200, 100 + 20 * n, 50)) for n in range(frames)]
    data = io.BytesIO()
    if kind == "GIF":
        images[0].save(
            data, "GIF", save_all=True, append_images=images[1:], duration=[70] * frames
        )
    else:
        images[0].save(data, kind)
    return data.getvalue()


class Upload:
    """Stands in for an uploaded file."""

    def __init__(self, filename, data):
        self.filename = filename
        self.data = data

    async def save(self, path):
        with open(path, "wb") as file:
            file.write(self.data)


# The stand-ins of the files sent through an upload form, by the content type each was sent with.
UPLOADS = {}


@pytest.fixture(autouse=True)
def uploads(monkeypatch):
    """Reads a file sent through a form from its stand-in."""
    UPLOADS.clear()

    async def save(self, path):
        await UPLOADS[self.content_type].save(path)

    monkeypatch.setattr(discord.Attachment, "save", save)


class World:
    """Stands in for the stored cosmetics, inventory and Elite Track; `calls` lists the writes."""

    def __init__(self, root):
        self.root = root
        self.cosmetics = None
        self.inventory = []
        self.pinned = None
        self.elite = False
        self.calls = []
        self.cards = []
        self.strips = []
        # Set to hold every write until it is set, the way a slow database would.
        self.gate = None

    async def get_cosmetics(self, pool, gid, uid):
        return dict(self.cosmetics) if self.cosmetics is not None else None

    async def upsert_cosmetics(self, pool, gid, uid, **values):
        if self.gate:
            await self.gate.wait()
        self.calls.append(("cosmetics", gid, uid, values))
        self.cosmetics = {**(self.cosmetics or {}), **values}

    async def get_user_inventory(self, pool, uid, gid):
        return list(self.inventory)

    async def get_pinned_item(self, pool, uid, gid):
        return self.pinned

    async def unpin_all_items(self, pool, uid, gid):
        self.calls.append(("unpin", uid, gid))
        self.pinned = None

    async def pin_item(self, pool, uid, gid, title):
        self.calls.append(("pin", uid, gid, title))
        self.pinned = title

    async def update_quest(self, uid, gid, channel, progress, client):
        self.calls.append(("quest", uid, gid, channel, progress))

    async def is_elite_active(self, pool, uid, gid):
        return self.elite

    async def picture_of(self, asset):
        return None

    async def decoration_of(self, member):
        return None

    def moves(self, background, frame):
        return f"{background}".endswith(".gif") and os.path.exists(background)

    async def render(self, draw, look, data):
        card = io.BytesIO(b"card")
        if draw.__name__ == "draw_strip":
            self.strips.append(look)
            card.name = "strip.gif"
        else:
            self.cards.append((data, look))
            card.name = "card.png"
        return card

    async def wallets(self, numbers):
        return [("Sample", numbers)]

    async def settings_page(self, pool, member, channel):
        return {"who": ("Amy", "Server"), "you": "Amy", "channel": "#here", "rows": []}

    def path(self, folder, name):
        return f"{self.root}/{folder}/{name}"

    def waiting(self, folder):
        """Gives the path of the one upload waiting in a folder."""
        (name,) = [one for one in os.listdir(self.path(folder, "")) if "-temp" in one]
        assert name.startswith(f"{USER}-temp-")
        return self.path(folder, name)

    def frames(self, *names):
        for name in names:
            with open(self.path("FRAMES_DIRECTORY", name), "wb") as file:
                file.write(b"frame")


class Wire(wires.Wire):
    """The wire, taking the card a panel is sent with: `files` lists the file names of each request that had some."""

    def __init__(self, monkeypatch):
        super().__init__(monkeypatch)
        self.files = []
        self.sizes = []
        self.client.pool = None
        # The cog whose panels `settle` waits for; a test that holds a press on purpose turns `patient` off.
        self.cog = None
        self.patient = True

    async def settle(self):
        """Lets a press run to its end, the part done in a thread too."""
        await super().settle()
        for _ in range(400):
            busy = any(panel.busy for panel in list(self.cog.panels.values()))
            if not (self.patient and busy):
                break
            await asyncio.sleep(0.005)
        await super().settle()

    async def request(self, route, session=None, *, payload=None, **more):
        multipart, files = more.pop("multipart", None), more.pop("files", None)
        if multipart:
            payload = json.loads(
                next(one["value"] for one in multipart if one["name"] == "payload_json")
            )
            self.files.append([file.filename for file in files])
        if payload and "attachments" in payload:
            payload["attachments"] = [
                {"size": 4, "url": "https://cdn/card", "proxy_url": "https://cdn/card"}
                | one
                for one in payload["attachments"]
            ]
        self.sizes.append(len(json.dumps(payload or {})))
        return await super().request(route, session, payload=payload, **more)


@pytest.fixture
def world(monkeypatch, tmp_path):
    world = World(str(tmp_path))
    for name in dir(World):
        for module in (customize, mora):
            if not name.startswith("_") and hasattr(module, name):
                monkeypatch.setattr(module, name, getattr(world, name))
    for name in ("INVENTORY_BG_PATH", "ANIMATED_INVENTORY_BG_PATH", "FRAMES_DIRECTORY"):
        os.mkdir(tmp_path / name)
        monkeypatch.setattr(customize, name, str(tmp_path / name))
        if hasattr(mora, name):
            monkeypatch.setattr(mora, name, str(tmp_path / name))
    (tmp_path / "default.png").write_bytes(b"default")
    monkeypatch.setattr(customize, "DEFAULT_BG_PATH", str(tmp_path / "default.png"))
    return world


@pytest.fixture
async def wire(monkeypatch, world):
    made = Wire(monkeypatch)
    made.world = world
    return made


@pytest.fixture
def cog(wire):
    wire.cog = customize.Customize(wire.client)
    wire.client.get_cog = lambda name: wire.cog
    return wire.cog


async def run(wire, cog, who=USER, **options):
    """Opens Settings, Customize of the balance command, attaches the uploads given as `background` and `animated_background`, and gives the key of the pages."""
    it = wire.command(who)
    await it.response.defer(ephemeral=True)
    look = await mora.look_of(wire.client.pool, it.user)
    await mora.MoraView(it.user, it.user.id, look).open(it, "look", ephemeral=True)
    key = wire.originals[it.token]
    if options:
        # What follows counts only what the upload drew and sent.
        wire.world.cards.clear(), wire.world.strips.clear(), wire.files.clear()
        await attach(wire, key, who=who, **options)
    return key


async def attach(wire, key, who=USER, background=None, animated_background=None):
    """Presses Upload Background and sends its form with these uploads."""
    await wire.press(key, "Upload Background", who=who)
    await send(wire, key, who, background, animated_background)


async def send(wire, key, who=USER, *uploads):
    """Sends the upload form that was opened last; each upload is read through its stand-in."""
    kinds = []
    for one in uploads:
        kinds.append(one and (one.filename, f"image/{len(UPLOADS)}"))
        if one:
            UPLOADS[kinds[-1][1]] = one
    await wire.submit(key, *kinds, who=who)


def texts(wire, key):
    """Gives the texts of a message, top to bottom."""
    parts = wires.flat(wire.messages[key]["components"])
    return [one["content"] for one in parts if one["type"] == 10]


def line(wire, key, name):
    """Gives the line of one part of the panel."""
    start = f"**{name}:**"
    found = next(one for one in texts(wire, key) if start in one)
    return found[found.index(start) :]


def said(wire, since=0):
    """Gives the plain private replies sent since a mark."""
    found = []
    for method, _, payload in wire.requests[since:]:
        data = (payload or {}).get("data", payload) or {}
        if method == "POST" and data.get("content"):
            assert data["flags"] & wires.EPHEMERAL
            found.append(data["content"])
    return found


def options(wire, key, placeholder):
    """Gives a menu's choices as (label, description, chosen)."""
    return [
        (one["label"], one.get("description"), one.get("default", False))
        for one in wire.find(key, placeholder)["options"]
    ]


async def choose(wire, key, placeholder, value, who=USER):
    """Picks a value in a menu the way Discord sends it, which is without `resolved`."""
    one = wire.find(key, placeholder)
    data = {"custom_id": one["custom_id"], "component_type": 3, "values": [value]}
    wire.interaction(3, data, who, key)
    await wire.settle()


async def pick(wire, key, placeholder, label, who=USER):
    """Picks the choice with this label in a menu."""
    found = wire.find(key, placeholder)["options"]
    value = next(one["value"] for one in found if one["label"] == label)
    await choose(wire, key, placeholder, value, who)


async def typed(wire, key, button, *values):
    """Presses a button that opens a form and sends the form with these values."""
    await wire.press(key, button)
    await wire.submit(key, *values)


def labels(wire, key):
    """Gives the labels and placeholders of the controls of the Customize page, under the page buttons and menu; none when the message shows another page."""
    parts = wires.flat(wire.messages[key]["components"])
    found = [
        one.get("label") or one.get("placeholder")
        for one in parts
        if "custom_id" in one
    ]
    return found[len(PAGES) :] if "Save" in found else []


# The command


def test_no_command_is_left_for_uploading():
    assert customize.Customize.__cog_app_commands__ == []


async def test_the_upload_form_asks_for_a_picture_and_for_a_gif_once_unlocked(
    wire, cog, world
):
    key = await run(wire, cog)
    await wire.press(key, "Upload Background")
    modal = wire.modal()
    wires.check_modal(modal)
    picture_field = {
        "type": 18,
        "label": "Picture",
        "description": "A PNG or JPG. Pages show its middle as a 720x96 strip",
    }
    (one,) = modal["components"]
    assert modal["title"] == "Background"
    assert {k: one[k] for k in picture_field} == picture_field
    field = one["component"]
    assert (field["type"], field["required"]) == (19, False)
    assert (field["min_values"], field["max_values"]) == (0, 1)
    world.elite, world.cosmetics = True, dict(ELITE)
    key = await run(wire, cog)
    await wire.press(key, "Upload Background")
    wires.check_modal(wire.modal())
    assert [
        (one["label"], one["description"], one["component"]["type"])
        for one in wire.modal()["components"]
    ] == [
        ("Picture", "A PNG or JPG. Pages show its middle as a 720x96 strip", 19),
        ("Animated GIF", "Elite Track: a GIF in place of the picture", 19),
    ]


async def test_a_form_sent_without_a_file_changes_nothing(wire, cog, world):
    key = await run(wire, cog)
    await wire.press(key, "Upload Background")
    mark = len(wire.requests)
    await send(wire, key, USER, None)
    assert said(wire, mark) == [
        f"{NO} No file was attached. Attach a picture and send the form again."
    ]
    assert wire.find(key, "Save")["disabled"] is True
    assert os.listdir(world.path("INVENTORY_BG_PATH", "")) == []


# Opening


async def test_the_panel_opens_privately_with_the_card_as_it_is(wire, cog, world):
    key = await run(wire, cog)
    assert wire.sent()[0] == ("POST", "callback", 5)
    assert wire.requests[0][2]["data"]["flags"] == wires.EPHEMERAL
    message = wire.messages[key]
    assert message["flags"] == wires.V2 | wires.EPHEMERAL
    assert wire.files == [["look1.png"]]
    gallery = [one for one in wires.flat(message["components"]) if one["type"] == 12]
    assert gallery[0]["items"][0]["media"]["url"] == "attachment://look1.png"
    assert texts(wire, key) == FREE
    found = [one for one in wires.flat(message["components"]) if "custom_id" in one]
    assert [one.get("label") or one["placeholder"] for one in found[:7]] == PAGES
    assert [one["style"] for one in found[:5]] == [2, 2, 2, 2, 1]
    assert [(o["label"], o.get("default", False)) for o in found[6]["options"]] == [
        ("Preferences", False),
        ("Customize", True),
    ]
    assert labels(wire, key) == [
        "Save",
        "Cancel",
        "Upload Background",
    ]
    assert wire.find(key, "Save")["disabled"] is True
    parts = message["components"][0]["components"]
    assert not [one for one in parts if one["type"] == 9]
    assert [one["label"] for one in parts[-1]["components"]] == [
        "Save",
        "Cancel",
        "Upload Background",
    ]
    assert world.cards == [(DRAWN, PLAIN)] and world.strips == []
    assert world.calls == []


async def test_the_card_shows_the_looks_already_stored(wire, cog, world):
    world.frames("Stars.png")
    with open(world.path("ANIMATED_INVENTORY_BG_PATH", f"{USER}.gif"), "wb") as file:
        file.write(b"gif")
    with open(world.path("INVENTORY_BG_PATH", f"{USER}.png"), "wb") as file:
        file.write(b"png")
    world.elite = True
    world.pinned = "123"
    world.inventory = [("123", "", 5, GUILD, 1, True, None)]
    world.cosmetics = {
        **ELITE,
        "frames": ["Stars.png"],
        "titles": [["t1", "Hero <a:spin:1>"]],
        "selected_profile_frame": "Stars.png",
        "selected_font": "Tinos",
        "selected_embed_color_hex": "00ff00",
        "selected_animated_background": f"{USER}.gif",
        "selected_title": "t1",
    }
    key = await run(wire, cog)
    assert world.cards[0] == (
        {**DRAWN, "wears": "Hero <a:spin:1>"},
        {
            **PLAIN,
            "bg": world.path("ANIMATED_INVENTORY_BG_PATH", f"{USER}.gif"),
            "frame": "Stars.png",
            "accent": (0, 255, 0),
            "font": customize.resolve_font_path("Tinos"),
            "title": "Hero <a:spin:1>",
            "color": discord.Color(0x00FF00),
            "moving": True,
            "elite": True,
            "customized": True,
        },
    )
    assert world.strips == [world.cards[0][1]]
    assert wire.files == [["strip.gif", "look1.png"]]
    assert texts(wire, key) == [
        f"{INTRO}\n{NOTE}\n**Background:** Your GIF",
        "**Profile Frame:** Stars",
        "**Font:** Tinos",
        "**Accent Color:** `#00ff00`",
        "**Title:** Hero <a:spin:1>",
        f"**Pinned Item:** <@&123>\n{PIN_NOTE}",
    ]
    assert wire.messages[key]["components"][0]["accent_color"] == 0x00FF00
    assert options(wire, key, "Choose a title") == [
        ("No title", None, False),
        ("Hero (Animated)", None, True),
    ]
    assert options(wire, key, "Choose an item to pin") == [
        ("Nothing pinned", None, False),
        ("Role: 123", None, True),
    ]
    assert "Change Custom Title" in labels(wire, key) and "Change Color" in labels(
        wire, key
    )


async def test_without_the_elite_track_the_card_drops_the_elite_looks(wire, cog, world):
    with open(world.path("INVENTORY_BG_PATH", f"{USER}.png"), "wb") as file:
        file.write(b"png")
    world.cosmetics = {
        **ELITE,
        "selected_font": "Tinos",
        "selected_embed_color_hex": "00ff00",
        "selected_animated_background": f"{USER}.gif",
    }
    key = await run(wire, cog)
    assert world.cards[0][1] == {
        **PLAIN,
        "bg": world.path("INVENTORY_BG_PATH", f"{USER}.png"),
        "customized": True,
    }
    assert line(wire, key, "Background") == f"**Background:** Your picture"
    assert line(wire, key, "Font") == "**Font:** Tinos\n🔒 More fonts: Elite Track"
    assert line(wire, key, "Accent Color") == (
        "**Accent Color:** `#00ff00`\n*It shows while your Elite Track is active.*"
    )
    assert line(wire, key, "Title") == "**Title:** None\n🔒 Custom titles: Elite Track"
    assert "Change Custom Title" not in labels(wire, key)
    assert "Change Color" in labels(wire, key)


async def test_a_lost_animated_background_shows_the_default(wire, cog, world):
    world.elite = True
    world.cosmetics = {"selected_animated_background": "gone.gif"}
    key = await run(wire, cog)
    assert world.cards[0][1]["bg"].endswith("gone.gif")
    assert world.cards[0][1]["moving"] is False and world.strips == []
    assert line(wire, key, "Background") == (
        f"**Background:** Default, your animated one is missing"
    )


async def test_another_member_cannot_use_the_panel(wire, cog, world):
    world.frames("Stars.png")
    key = await run(wire, cog)
    mark = len(wire.requests)
    await pick(wire, key, "Choose a frame", "Stars", who=wires.BEN)
    await wire.press(key, "Cancel", who=wires.BEN)
    assert said(wire, mark) == [replies.NOT_YOURS] * 2
    assert len(world.cards) == 1 and texts(wire, key)[0].startswith(INTRO)


# Frames


async def test_an_owned_frame_is_previewed_then_saved(wire, cog, world):
    world.frames("Stars.png", "Moon.png")
    world.cosmetics = {"frames": ["Stars.png"]}
    key = await run(wire, cog)
    assert options(wire, key, "Choose a frame") == [
        ("Stars", None, False),
        ("Moon", "Not owned, preview only", False),
    ]
    mark = len(wire.requests)
    await pick(wire, key, "Choose a frame", "Stars")
    assert wire.sent(mark)[0] == ("POST", "callback", 6)
    assert world.cards[-1][1]["frame"] == "Stars.png" and len(world.cards) == 2
    assert line(wire, key, "Profile Frame") == "**Profile Frame:** Stars"
    assert wire.find(key, "Save").get("disabled", False) is False
    assert world.calls == []
    await wire.press(key, "Save")
    assert world.calls == [
        ("cosmetics", GUILD, USER, {"selected_profile_frame": "Stars.png"}),
        ("quest", USER, GUILD, CHANNEL, {"customize_profile": 1}),
    ]
    assert said(wire)[-1] == (
        f"{YES} Your profile is saved.\n- Profile frame **Stars**"
    )
    assert "Save" in labels(wire, key) and wire.find(key, "Save")["disabled"] is True
    assert line(wire, key, "Profile Frame") == "**Profile Frame:** Stars"
    assert len(world.cards) == 3 and world.cards[-1][1]["frame"] == "Stars.png"
    assert wire.files[-1] == ["look1.png"]


async def test_a_frame_not_owned_is_previewed_and_never_saved(wire, cog, world):
    world.frames("Stars.png", "Moon.png")
    world.cosmetics = {"frames": ["Stars.png"], "selected_profile_frame": "Stars.png"}
    key = await run(wire, cog)
    await pick(wire, key, "Choose a frame", "Moon")
    assert world.cards[-1][1]["frame"] == "Moon.png"
    assert line(wire, key, "Profile Frame") == (
        "**Profile Frame:** Moon, preview only\n*You don't own this frame, so it"
        " won't be saved.*"
    )
    assert wire.find(key, "Save")["disabled"] is True
    world.inventory = [("Cool", "", 5, GUILD, 1, False, None)]
    await wire.press(key, "Cancel")
    key = await run(wire, cog)
    await pick(wire, key, "Choose a frame", "Moon")
    await pick(wire, key, "Choose an item to pin", "Title: Cool")
    await wire.press(key, "Save")
    assert world.calls == [
        ("pin", USER, GUILD, "Cool"),
        ("quest", USER, GUILD, CHANNEL, {"customize_profile": 1}),
    ]
    assert world.cosmetics["selected_profile_frame"] == "Stars.png"
    assert world.cards[-1][1]["frame"] == "Stars.png"
    assert wire.files[-1] == ["look1.png"]
    assert said(wire)[-1] == (f"{YES} Your profile is saved.\n- Pinned item **Cool**")


async def test_a_frame_whose_file_is_gone_is_not_offered_or_saved(wire, cog, world):
    world.frames("Stars.png")
    world.cosmetics = {"frames": ["Stars.png", "Lost.png"]}
    key = await run(wire, cog)
    assert options(wire, key, "Choose a frame") == [("Stars", None, False)]
    await pick(wire, key, "Choose a frame", "Stars")
    os.remove(world.path("FRAMES_DIRECTORY", "Stars.png"))
    mark = len(wire.requests)
    await wire.press(key, "Save")
    assert said(wire, mark) == [
        f"{NO} The **Stars** profile frame isn't available right now."
    ]
    assert world.calls == []
    assert "Save" in labels(wire, key)


async def test_hidden_files_and_folders_are_no_frames(wire, cog, world):
    world.frames(".hidden", "b.png", "A.png")
    os.mkdir(world.path("FRAMES_DIRECTORY", "folder"))
    key = await run(wire, cog)
    assert [one[0] for one in options(wire, key, "Choose a frame")] == ["A", "b"]


# Fonts


async def test_fonts_other_than_the_default_need_the_elite_track(wire, cog, world):
    world.cosmetics = {"selected_font_unlocked": True}
    key = await run(wire, cog)
    assert "Choose a font" not in labels(wire, key)
    assert customize.FONTS_LOCKED in line(wire, key, "Font")
    world.elite = True
    world.cosmetics = {"selected_font_unlocked": False}
    key = await run(wire, cog)
    assert "Choose a font" not in labels(wire, key)
    assert customize.FONTS_LOCKED in line(wire, key, "Font")


async def test_a_font_is_previewed_then_saved(wire, cog, world):
    world.elite = True
    world.cosmetics = dict(ELITE)
    key = await run(wire, cog)
    assert [one[0] for one in options(wire, key, "Choose a font")] == list(
        customize.FONT_PRESETS
    )
    await pick(wire, key, "Choose a font", "Tinos")
    assert (
        world.cards[-1][1]["font"] == customize.resolve_font_path("Tinos")
        and world.calls == []
    )
    assert line(wire, key, "Font") == "**Font:** Tinos"
    await wire.press(key, "Save")
    assert world.calls[0] == ("cosmetics", GUILD, USER, {"selected_font": "Tinos"})
    assert said(wire)[-1] == (f"{YES} Your profile is saved.\n- Font **Tinos**")


async def test_a_font_is_refused_when_the_elite_track_ended_before_save(
    wire, cog, world
):
    world.elite = True
    world.cosmetics = dict(ELITE)
    key = await run(wire, cog)
    await pick(wire, key, "Choose a font", "Tinos")
    world.elite = False
    mark = len(wire.requests)
    await wire.press(key, "Save")
    assert said(wire, mark) == [
        f"{NO} You haven't unlocked **custom font presets** on the Elite Track yet."
    ]
    assert world.calls == []
    assert line(wire, key, "Font") == "**Font:** Default\n🔒 More fonts: Elite Track"
    assert wire.find(key, "Save")["disabled"] is True


# Accent color


async def test_an_accent_color_needs_its_unlock(wire, cog, world):
    key = await run(wire, cog)
    assert "Change Color" not in labels(wire, key)
    world.cosmetics = {"embed_color": False}
    key = await run(wire, cog)
    assert "Change Color" not in labels(wire, key)


@pytest.mark.parametrize(
    "given, text",
    [
        (
            "#ff00",
            f"{NO} That isn't a hex color. Use a 6-digit code such as `#ff0000`.",
        ),
        (
            "ff00000",
            f"{NO} That isn't a hex color. Use a 6-digit code such as `#ff0000`.",
        ),
        (
            "gggggg",
            f"{NO} That isn't a hex color. Use only 0-9 and A-F, such as `#ff0000`.",
        ),
        (
            "+12345",
            f"{NO} That isn't a hex color. Use only 0-9 and A-F, such as `#ff0000`.",
        ),
    ],
)
async def test_a_bad_accent_color_is_refused(wire, cog, world, given, text):
    world.cosmetics = {"embed_color": True}
    key = await run(wire, cog)
    mark = len(wire.requests)
    await typed(wire, key, "Change Color", given)
    assert said(wire, mark) == [text]
    assert (
        line(wire, key, "Accent Color")
        == "**Accent Color:** None\n*It shows while your Elite Track is active.*"
    )
    assert wire.find(key, "Save")["disabled"] is True and world.calls == []


async def test_an_accent_color_is_previewed_then_saved(wire, cog, world):
    world.elite = True
    world.cosmetics = {"embed_color": True}
    key = await run(wire, cog)
    await wire.press(key, "Change Color")
    modal = wire.modal()
    assert modal["title"] == "Accent Color"
    (box,) = [one for one in wires.flat(modal["components"]) if one["type"] == 4]
    assert (box["label"], box["max_length"], box["required"]) == ("Hex Code", 9, True)
    assert not box.get("value") and not box.get("placeholder")
    await wire.submit(key, " #FF0000 ")
    assert world.cards[-1][1]["accent"] == (255, 0, 0) and world.calls == []
    assert line(wire, key, "Accent Color") == "**Accent Color:** `#FF0000`"
    assert wire.messages[key]["components"][0]["accent_color"] == 0xFF0000
    await wire.press(key, "Change Color")
    (box,) = [one for one in wires.flat(wire.modal()["components"]) if one["type"] == 4]
    assert box["value"] == "#FF0000"
    await wire.press(key, "Save")
    assert world.calls[0] == (
        "cosmetics",
        GUILD,
        USER,
        {"selected_embed_color_hex": "FF0000"},
    )
    assert said(wire)[-1] == (f"{YES} Your profile is saved.\n- Accent color `#FF0000`")


async def test_an_accent_color_is_saved_without_the_elite_track_and_not_drawn(
    wire, cog, world
):
    world.cosmetics = {"embed_color": True}
    key = await run(wire, cog)
    await typed(wire, key, "Change Color", "00ff00")
    assert world.cards[-1][1]["accent"] is None and world.cards[-1][1]["color"] is None
    await wire.press(key, "Save")
    assert world.calls[0][3] == {"selected_embed_color_hex": "00ff00"}


# Titles


async def test_an_owned_title_is_chosen_and_removed(wire, cog, world):
    world.cosmetics = {"titles": [["t1", "Hero"], ["t2", ""], ["t3"], ["t4", "Sage"]]}
    key = await run(wire, cog)
    assert [one[0] for one in options(wire, key, "Choose a title")] == [
        "No title",
        "Hero",
        "Sage",
    ]
    await pick(wire, key, "Choose a title", "Sage")
    assert world.cards[-1][1]["title"] == "Sage" and world.calls == []
    assert line(wire, key, "Title").startswith("**Title:** Sage\n")
    await wire.press(key, "Save")
    assert world.calls[0] == (
        "cosmetics",
        GUILD,
        USER,
        {"selected_title": "t4", "selected_custom_title": None},
    )
    assert said(wire)[-1] == (f"{YES} Your profile is saved.\n- Title **Sage**")
    key = await run(wire, cog)
    assert options(wire, key, "Choose a title")[2] == ("Sage", None, True)
    await pick(wire, key, "Choose a title", "No title")
    await wire.press(key, "Save")
    assert world.calls[2] == (
        "cosmetics",
        GUILD,
        USER,
        {"selected_title": None, "selected_custom_title": None},
    )
    assert said(wire)[-1] == (f"{YES} Your profile is saved.\n- Title removed")


async def test_a_custom_title_needs_the_elite_track(wire, cog, world):
    world.cosmetics = {"selected_custom_title_unlocked": True}
    key = await run(wire, cog)
    assert "Change Custom Title" not in labels(wire, key)
    world.elite = True
    world.cosmetics = {"selected_custom_title_unlocked": False}
    key = await run(wire, cog)
    assert "Change Custom Title" not in labels(wire, key)


async def test_a_custom_title_is_saved_without_its_outer_spaces(wire, cog, world):
    world.elite = True
    world.cosmetics = {**ELITE, "selected_title": "t1", "titles": [["t1", "Hero"]]}
    key = await run(wire, cog)
    mark = len(wire.requests)
    await typed(wire, key, "Change Custom Title", "   ")
    assert said(wire, mark) == [f"{NO} A custom title can't be empty."]
    await typed(wire, key, "Change Custom Title", "  The Best  ")
    modal = wire.modal()
    (box,) = [one for one in wires.flat(modal["components"]) if one["type"] == 4]
    assert (modal["title"], box["label"], box["max_length"]) == (
        "Custom Title",
        "Title",
        100,
    )
    assert line(wire, key, "Title") == "**Title:** The Best"
    assert world.calls == [] and world.cards[-1][1]["title"] == "The Best"
    await wire.press(key, "Save")
    assert world.calls[0] == (
        "cosmetics",
        GUILD,
        USER,
        {"selected_title": None, "selected_custom_title": "The Best"},
    )
    assert said(wire)[-1] == (f"{YES} Your profile is saved.\n- Title **The Best**")


async def test_a_custom_title_is_refused_when_the_elite_track_ended_before_save(
    wire, cog, world
):
    world.elite = True
    world.cosmetics = dict(ELITE)
    key = await run(wire, cog)
    await typed(wire, key, "Change Custom Title", "Mine")
    world.elite = False
    mark = len(wire.requests)
    await wire.press(key, "Save")
    assert said(wire, mark) == [
        f"{NO} You haven't unlocked custom titles on the Elite Track yet. You can still pick a title you own from the list."
    ]
    assert world.calls == []


# Pinned item


async def test_pin_choices_skip_free_items_and_repeats(wire, cog, world):
    world.inventory = [
        ("Cool", "", 5, GUILD, 1, False, None),
        ("Free", "", 0, GUILD, 2, False, None),
        ("Cool", "", 5, GUILD, 3, False, None),
        (str(wires.LOW_ROLE), "", 9, GUILD, 4, False, None),
        ("999", "", 9, GUILD, 5, False, None),
    ]
    key = await run(wire, cog)
    assert [one[0] for one in options(wire, key, "Choose an item to pin")] == [
        "Nothing pinned",
        "Title: Cool",
        f"Role: r{wires.LOW_ROLE}",
        "Role: 999",
    ]


async def test_an_item_is_pinned_and_unpinned_on_save(wire, cog, world):
    world.inventory = [("Cool", "", 5, GUILD, 1, False, None)]
    key = await run(wire, cog)
    await pick(wire, key, "Choose an item to pin", "Title: Cool")
    assert line(wire, key, "Pinned Item") == f"**Pinned Item:** Cool\n{PIN_NOTE}"
    assert world.calls == []
    await wire.press(key, "Save")
    assert world.calls == [
        ("pin", USER, GUILD, "Cool"),
        ("quest", USER, GUILD, CHANNEL, {"customize_profile": 1}),
    ]
    key = await run(wire, cog)
    assert options(wire, key, "Choose an item to pin")[1] == ("Title: Cool", None, True)
    await pick(wire, key, "Choose an item to pin", "Nothing pinned")
    await wire.press(key, "Save")
    assert world.calls[2] == ("unpin", USER, GUILD)
    assert said(wire)[-1] == (f"{YES} Your profile is saved.\n- Pinned item removed")


async def test_an_item_no_longer_owned_is_not_pinned(wire, cog, world):
    world.inventory = [("123", "", 5, GUILD, 1, False, None)]
    key = await run(wire, cog)
    await pick(wire, key, "Choose an item to pin", "Role: 123")
    world.inventory = []
    mark = len(wire.requests)
    await wire.press(key, "Save")
    assert said(wire, mark) == [
        f"{NO} **<@&123>** isn't in your inventory. Pick an item from the list."
    ]
    assert world.calls == []


# Backgrounds


async def test_both_backgrounds_at_once_are_refused(wire, cog, world):
    world.elite, world.cosmetics = True, dict(ELITE)
    key = await run(
        wire,
        cog,
        background=Upload("a.png", picture((720, 256))),
        animated_background=Upload("a.gif", picture((720, 256), "GIF", 2)),
    )
    assert wire.find(key, "Save")["disabled"] is True
    assert said(wire) == [
        f"{NO} You can't set a static and an animated background at the same time. Choose one."
    ]
    assert os.listdir(world.path("INVENTORY_BG_PATH", "")) == []


async def test_a_static_background_waits_then_is_kept_on_save(wire, cog, world):
    world.elite = True
    world.cosmetics = {"selected_animated_background": f"{USER}.gif"}
    with open(world.path("ANIMATED_INVENTORY_BG_PATH", f"{USER}.gif"), "wb") as file:
        file.write(b"gif")
    key = await run(wire, cog, background=Upload("a.png", picture((1440, 512))))
    waiting = world.waiting("INVENTORY_BG_PATH")
    kept = world.path("INVENTORY_BG_PATH", f"{USER}.png")
    assert world.cards == [
        (DRAWN, {**PLAIN, "bg": waiting, "elite": True, "customized": True})
    ]
    assert (
        line(wire, key, "Background") == f"**Background:** New picture, not saved yet"
    )
    assert os.path.exists(waiting) and not os.path.exists(kept) and world.calls == []
    with Image.open(waiting) as image:
        assert image.size == (720, 256)
        assert image.convert("RGB").getpixel((5, 5)) == (80, 40, 20)
    await wire.press(key, "Save")
    assert os.path.exists(kept) and not os.path.exists(waiting)
    assert world.calls == [
        ("cosmetics", GUILD, USER, {"selected_animated_background": None}),
        ("quest", USER, GUILD, CHANNEL, {"customize_profile": 1}),
    ]
    assert said(wire)[-1] == (f"{YES} Your profile is saved.\n- New background")
    assert world.cards[-1][1]["bg"] == kept and len(world.cards) == 2
    assert line(wire, key, "Background") == f"**Background:** Your picture"


async def test_a_tall_static_background_is_cut_too(wire, cog, world):
    await run(wire, cog, background=Upload("a.png", picture((100, 900))))
    with Image.open(world.waiting("INVENTORY_BG_PATH")) as image:
        assert image.size == (720, 256)


@pytest.mark.parametrize(
    "size, kept", [((900, 256), (90, 0, 810, 256)), ((720, 400), (0, 72, 720, 328))]
)
async def test_a_static_background_is_cut_from_its_middle(wire, cog, world, size, kept):
    image = Image.new("RGB", size, (0, 0, 0))
    image.paste((250, 250, 250), kept)
    data = io.BytesIO()
    image.save(data, "PNG")
    await run(wire, cog, background=Upload("a.png", data.getvalue()))
    with Image.open(world.waiting("INVENTORY_BG_PATH")) as cut:
        spots = [cut.convert("RGB").getpixel(spot)[0] for spot in ((3, 3), (716, 252))]
    assert spots == [100, 100]


@pytest.mark.parametrize("broken", ["bytes", "mode"])
async def test_a_broken_static_background_is_refused_and_deleted(
    wire, cog, world, caplog, broken
):
    data = b"not a picture"
    if broken == "mode":
        buffer = io.BytesIO()
        Image.new("P", (300, 300)).save(buffer, "PNG")
        data = buffer.getvalue()
    key = await run(wire, cog, background=Upload("a.png", data))
    assert said(wire) == [
        f"{NO} I couldn't process that image. Please try another PNG or JPEG file."
    ]
    assert "Processing a background failed" in caplog.text
    assert os.listdir(world.path("INVENTORY_BG_PATH", "")) == []
    assert texts(wire, key) == FREE and wire.find(key, "Save")["disabled"] is True


async def test_an_animated_background_needs_the_elite_track_and_a_gif(wire, cog, world):
    refusal = f"{NO} You haven't unlocked a **custom animated GIF background** on the Elite Track yet."
    gif = Upload("a.gif", picture((720, 256), "GIF", 2))
    for elite, cosmetics in (
        (False, dict(ELITE)),
        (True, {"selected_animated_background_unlocked": False}),
        (True, None),
    ):
        world.elite, world.cosmetics = elite, cosmetics
        key = await run(wire, cog)
        await wire.press(key, "Upload Background")
        assert [one["label"] for one in wire.modal()["components"]] == ["Picture"]
        world.elite, world.cosmetics = True, dict(ELITE)
        key = await run(wire, cog)
        await wire.press(key, "Upload Background")
        world.elite, world.cosmetics = elite, cosmetics
        mark = len(wire.requests)
        await send(wire, key, USER, None, gif)
        assert said(wire, mark) == [refusal]
    world.elite, world.cosmetics = True, dict(ELITE)
    key = await run(wire, cog)
    mark = len(wire.requests)
    await attach(wire, key, animated_background=Upload("a.png", picture((720, 256))))
    assert said(wire, mark) == [f"{NO} An animated background must be a GIF file."]
    assert wire.find(key, "Save")["disabled"] is True
    assert os.listdir(world.path("ANIMATED_INVENTORY_BG_PATH", "")) == []


async def test_an_animated_background_waits_then_is_kept_on_save(wire, cog, world):
    world.elite = True
    world.cosmetics = dict(ELITE)
    gif = Upload("A.GIF", picture((1440, 512), "GIF", 3))
    key = await run(wire, cog, animated_background=gif)
    waiting = world.waiting("ANIMATED_INVENTORY_BG_PATH")
    kept = world.path("ANIMATED_INVENTORY_BG_PATH", f"{USER}.gif")
    assert world.cards[0][1]["bg"] == waiting
    assert (
        wire.files == [["strip.gif", "look1.png"]] and world.strips[0]["bg"] == waiting
    )
    assert line(wire, key, "Background") == f"**Background:** New GIF, not saved yet"
    assert os.path.exists(waiting) and not os.path.exists(kept) and world.calls == []
    assert not os.path.exists(f"{waiting}.upload")
    with Image.open(waiting) as image:
        assert image.size == (720, 256) and image.n_frames == 3
    await wire.press(key, "Save")
    assert os.path.exists(kept) and not os.path.exists(waiting)
    assert world.calls[0] == (
        "cosmetics",
        GUILD,
        USER,
        {"selected_animated_background": f"{USER}.gif"},
    )
    assert said(wire)[-1] == (
        f"{YES} Your profile is saved.\n- New animated background"
    )


async def test_a_broken_gif_is_refused_and_deleted(wire, cog, world, caplog):
    world.elite = True
    world.cosmetics = dict(ELITE)
    key = await run(wire, cog, animated_background=Upload("a.gif", b"not a gif"))
    assert said(wire) == [
        f"{NO} I couldn't process that GIF. Please try another GIF file."
    ]
    assert os.listdir(world.path("ANIMATED_INVENTORY_BG_PATH", "")) == []
    assert wire.find(key, "Save")["disabled"] is True


async def test_an_animated_upload_is_refused_when_the_elite_track_ended_before_save(
    wire, cog, world
):
    world.elite = True
    world.cosmetics = dict(ELITE)
    gif = Upload("a.gif", picture((720, 256), "GIF", 2))
    key = await run(wire, cog, animated_background=gif)
    world.elite = False
    mark = len(wire.requests)
    await wire.press(key, "Save")
    assert said(wire, mark) == [
        f"{NO} You haven't unlocked a **custom animated GIF background** on the Elite Track yet."
    ]
    assert world.calls == []
    assert os.listdir(world.path("ANIMATED_INVENTORY_BG_PATH", "")) == []


async def test_save_reports_an_upload_that_is_gone(wire, cog, world):
    key = await run(wire, cog, background=Upload("a.png", picture((720, 256))))
    os.remove(world.waiting("INVENTORY_BG_PATH"))
    mark = len(wire.requests)
    await wire.press(key, "Save")
    assert said(wire, mark) == [
        f"{NO} I couldn't find your upload. Press **Upload Background** and attach it again."
    ]
    assert world.calls == []


async def test_save_that_cannot_move_the_upload_stores_nothing(
    wire, cog, world, monkeypatch, caplog
):
    world.frames("Stars.png")
    world.cosmetics = {"frames": ["Stars.png"]}
    key = await run(wire, cog, background=Upload("a.png", picture((720, 256))))
    await pick(wire, key, "Choose a frame", "Stars")

    def fail(*_):
        raise OSError("disk")

    monkeypatch.setattr(customize.os, "replace", fail)
    mark = len(wire.requests)
    await wire.press(key, "Save")
    assert said(wire, mark) == [
        f"{NO} I couldn't save your background. Press **Upload Background** and attach it again."
    ]
    assert world.calls == [] and "Saving a background failed" in caplog.text
    assert os.listdir(world.path("INVENTORY_BG_PATH", "")) == []
    assert line(wire, key, "Profile Frame") == "**Profile Frame:** Stars"


async def test_an_upload_moved_before_a_failed_save_is_stored_by_the_next(
    wire, cog, world, monkeypatch
):
    world.elite = True
    world.cosmetics = {"selected_animated_background": f"{USER}.gif"}
    stored = world.upsert_cosmetics

    async def fail(*_, **__):
        raise RuntimeError("database")

    monkeypatch.setattr(customize, "upsert_cosmetics", fail)
    key = await run(wire, cog, background=Upload("a.png", picture((720, 256))))
    mark = len(wire.requests)
    await wire.press(key, "Save")
    assert said(wire, mark) == [replies.WENT_WRONG] and world.calls == []
    assert wire.find(key, "Save").get("disabled", False) is False
    monkeypatch.setattr(customize, "upsert_cosmetics", stored)
    await wire.press(key, "Save")
    assert world.calls[0][3] == {"selected_animated_background": None}
    assert os.listdir(world.path("INVENTORY_BG_PATH", "")) == [f"{USER}.png"]


def test_an_animated_background_is_found_by_path_or_name(world):
    stored = world.path("ANIMATED_INVENTORY_BG_PATH", "20.gif")
    with open(stored, "wb") as file:
        file.write(b"gif")
    find = customize.resolve_animated_background_path
    assert find(None) is None and find("") is None
    assert find(stored) == stored
    assert find("20.gif") == stored
    assert find("20") == stored
    assert find("21") is None and find("21.gif") is None


async def test_an_animated_background_is_cut_from_its_middle(world):
    image = Image.new("RGB", (600, 100), (0, 0, 0))
    image.paste((250, 250, 250), (0, 0, 100, 100))
    data = io.BytesIO()
    second = image.copy()
    second.paste((250, 250, 250), (290, 0, 310, 100))
    image.save(data, "GIF", save_all=True, append_images=[second])
    output = world.path("ANIMATED_INVENTORY_BG_PATH", "out.gif")
    await customize.process_animated_background_upload(
        Upload("a.gif", data.getvalue()), output
    )
    with Image.open(output) as saved:
        assert saved.size == (720, 256)
        assert max(saved.convert("RGB").getpixel((3, 100))) < 10


async def test_a_gif_with_one_frame_is_not_accepted(wire, cog, world):
    # Pillow refuses the list of disposals for a single frame; kept as it was.
    output = world.path("ANIMATED_INVENTORY_BG_PATH", "out.gif")
    with pytest.raises(TypeError):
        await customize.process_animated_background_upload(
            Upload("a.gif", picture((80, 40), "GIF", 1)), output
        )
    world.elite, world.cosmetics = True, dict(ELITE)
    os.remove(output) if os.path.exists(output) else None
    await run(
        wire, cog, animated_background=Upload("a.gif", picture((80, 40), "GIF", 1))
    )
    assert said(wire) == [
        f"{NO} I couldn't process that GIF. Please try another GIF file."
    ]
    assert os.listdir(world.path("ANIMATED_INVENTORY_BG_PATH", "")) == []


# Save, Cancel, timeout


async def test_every_part_is_saved_at_once(wire, cog, world):
    world.frames("Stars.png")
    world.elite = True
    world.inventory = [("Cool", "", 5, GUILD, 1, False, None)]
    world.cosmetics = {**ELITE, "frames": ["Stars.png"]}
    gif = Upload("a.gif", picture((720, 256), "GIF", 2))
    key = await run(wire, cog, animated_background=gif)
    await pick(wire, key, "Choose a frame", "Stars")
    await pick(wire, key, "Choose a font", "Tinos")
    await typed(wire, key, "Change Color", "#0000ff")
    await typed(wire, key, "Change Custom Title", "Mine")
    await pick(wire, key, "Choose an item to pin", "Title: Cool")
    assert world.calls == [] and len(world.cards) == 6
    await wire.press(key, "Save")
    assert world.calls == [
        (
            "cosmetics",
            GUILD,
            USER,
            {
                "selected_animated_background": f"{USER}.gif",
                "selected_profile_frame": "Stars.png",
                "selected_font": "Tinos",
                "selected_embed_color_hex": "0000ff",
                "selected_title": None,
                "selected_custom_title": "Mine",
            },
        ),
        ("pin", USER, GUILD, "Cool"),
        ("quest", USER, GUILD, CHANNEL, {"customize_profile": 1}),
    ]
    assert said(wire)[-1] == (
        f"{YES} Your profile is saved.\n- New animated background\n- Profile frame"
        " **Stars**\n- Font **Tinos**\n- Accent color `#0000ff`\n- Title **Mine**\n-"
        " Pinned item **Cool**"
    )


async def test_a_change_back_to_what_is_stored_is_no_change(wire, cog, world):
    world.frames("Stars.png", "Moon.png")
    world.cosmetics = {
        "frames": ["Stars.png", "Moon.png"],
        "selected_profile_frame": "Stars.png",
    }
    key = await run(wire, cog)
    await pick(wire, key, "Choose a frame", "Stars")
    assert wire.find(key, "Save")["disabled"] is True
    await pick(wire, key, "Choose a frame", "Moon")
    assert wire.find(key, "Save").get("disabled", False) is False
    await pick(wire, key, "Choose a frame", "Stars")
    assert wire.find(key, "Save")["disabled"] is True
    assert world.cards[-1] == world.cards[0]
    assert world.calls == []


async def test_cancel_stores_nothing_and_deletes_the_upload(wire, cog, world):
    world.frames("Stars.png")
    world.cosmetics = {"frames": ["Stars.png"]}
    key = await run(wire, cog, background=Upload("a.png", picture((720, 256))))
    await pick(wire, key, "Choose a frame", "Stars")
    before = dict(world.cosmetics)
    await wire.press(key, "Cancel")
    assert said(wire)[-1] == replies.CANCELLED
    assert texts(wire, key) == FREE[:1] + ["**Profile Frame:** None"] + FREE[2:]
    assert wire.find(key, "Save")["disabled"] is True
    assert world.cards[-1][1] == PLAIN and wire.files[-1] == ["look1.png"]
    assert world.calls == [] and world.cosmetics == before
    assert os.listdir(world.path("INVENTORY_BG_PATH", "")) == []
    assert not cog.panels[USER].draft


async def test_a_timeout_stores_nothing_turns_the_controls_off_and_names_the_command(
    wire, cog, world, monkeypatch
):
    monkeypatch.setattr(mora, "LIFETIME", 0.05)
    world.frames("Stars.png")
    world.cosmetics = {"frames": ["Stars.png"]}
    gif = Upload("a.gif", picture((720, 256), "GIF", 2))
    world.elite, world.cosmetics = True, {**ELITE, "frames": ["Stars.png"]}
    key = await run(wire, cog, animated_background=gif)
    await pick(wire, key, "Choose a frame", "Stars")
    before = dict(world.cosmetics)
    live = (texts(wire, key), labels(wire, key), wire.messages[key]["attachments"])
    await asyncio.sleep(0.2)
    assert texts(wire, key) == live[0]
    assert labels(wire, key) == live[1] and live[1]
    controls = wires.flat(wire.messages[key]["components"])
    assert all(one["disabled"] for one in controls if "custom_id" in one)
    assert wire.messages[key]["attachments"] == live[2]
    assert world.calls == [] and world.cosmetics == before
    assert os.listdir(world.path("ANIMATED_INVENTORY_BG_PATH", "")) == []
    assert cog.panels == {}


async def test_two_presses_of_save_store_once(wire, cog, world):
    world.frames("Stars.png")
    world.cosmetics = {"frames": ["Stars.png"]}
    key = await run(wire, cog)
    await pick(wire, key, "Choose a frame", "Stars")
    world.gate = asyncio.Event()
    wire.patient = False
    mark = len(wire.requests)
    await wire.press(key, "Save")
    await wire.press(key, "Save")
    await wire.press(key, "Cancel")
    assert said(wire, mark) == [panels.STILL_WORKING] * 2
    world.gate.set()
    wire.patient = True
    await wire.settle()
    assert [call[0] for call in world.calls] == ["cosmetics", "quest"]
    assert said(wire)[-1].startswith(f"{YES} Your profile is saved.")


async def test_a_press_while_the_card_is_drawn_is_held(wire, cog, world, monkeypatch):
    world.frames("Stars.png", "Moon.png")
    key = await run(wire, cog)
    gate, draw = asyncio.Event(), world.render

    async def slow(*args):
        await gate.wait()
        return await draw(*args)

    monkeypatch.setattr(mora, "render", slow)
    wire.patient = False
    mark = len(wire.requests)
    await pick(wire, key, "Choose a frame", "Stars")
    assert wire.sent(mark) == [("POST", "callback", 6)]
    await pick(wire, key, "Choose a frame", "Moon")
    assert said(wire, mark) == [panels.STILL_WORKING]
    gate.set()
    wire.patient = True
    await wire.settle()
    assert [card[1]["frame"] for card in world.cards] == [None, "Stars.png"]
    assert line(wire, key, "Profile Frame").startswith("**Profile Frame:** Stars")


async def test_the_quest_failing_does_not_undo_the_save(wire, cog, world, monkeypatch):
    world.cosmetics = {"titles": [["t1", "Hero"]]}

    async def fail(*_):
        raise RuntimeError("quests")

    monkeypatch.setattr(customize, "update_quest", fail)
    key = await run(wire, cog)
    await pick(wire, key, "Choose a title", "Hero")
    await wire.press(key, "Save")
    assert said(wire)[-1] == (f"{YES} Your profile is saved.\n- Title **Hero**")


async def test_a_failed_save_apologises_and_can_be_tried_again(
    wire, cog, world, monkeypatch
):
    world.cosmetics = {"titles": [["t1", "Hero"]]}
    stored = world.upsert_cosmetics

    async def fail(*_, **__):
        raise RuntimeError("database")

    monkeypatch.setattr(customize, "upsert_cosmetics", fail)
    key = await run(wire, cog)
    await pick(wire, key, "Choose a title", "Hero")
    mark = len(wire.requests)
    await wire.press(key, "Save")
    assert said(wire, mark) == [replies.WENT_WRONG]
    monkeypatch.setattr(customize, "upsert_cosmetics", stored)
    await wire.press(key, "Save")
    assert [call[0] for call in world.calls] == ["cosmetics", "quest"]


async def test_a_new_panel_closes_the_old_one_and_takes_its_changes(wire, cog, world):
    world.frames("Stars.png")
    world.cosmetics = {"frames": ["Stars.png"]}
    first = await run(wire, cog, background=Upload("a.png", picture((720, 256))))
    await pick(wire, first, "Choose a frame", "Stars")
    second = await run(wire, cog)
    assert labels(wire, first) == [] and wire.files[-2] == ["switches1.png"]
    menu = wire.find(first, "Select what to look at")["options"]
    assert [one["label"] for one in menu if one.get("default")] == ["Preferences"]
    assert line(wire, second, "Background").startswith(
        "**Background:** New picture, not saved yet"
    )
    assert line(wire, second, "Profile Frame") == "**Profile Frame:** Stars"
    assert os.path.exists(world.waiting("INVENTORY_BG_PATH"))
    third = await run(wire, cog, background=Upload("b.png", picture((720, 256))))
    assert labels(wire, second) == []
    await wire.press(third, "Save")
    assert [call[0] for call in world.calls] == ["cosmetics", "quest"]
    assert world.calls[0][3] == {
        "selected_animated_background": None,
        "selected_profile_frame": "Stars.png",
    }
    assert os.listdir(world.path("INVENTORY_BG_PATH", "")) == [f"{USER}.png"]


async def test_two_members_have_their_own_panels(wire, cog, world):
    first = await run(wire, cog)
    second = await run(wire, cog, who=wires.BEN)
    assert texts(wire, first) == FREE and texts(wire, second) == FREE
    assert set(cog.panels) == {USER, wires.BEN}


# Discord's limits


async def test_the_fullest_panel_fits_discord(wire, cog, world):
    long = "W" * 300
    world.frames(*(f"{n:02d}{'F' * 120}.png" for n in range(60)))
    world.elite = True
    world.pinned = long
    world.inventory = [(f"{n}{long}", "", 5, GUILD, n, False, None) for n in range(70)]
    world.inventory.append((long, "", 5, GUILD, 99, True, None))
    world.cosmetics = {
        **ELITE,
        "frames": [f"{n:02d}{'F' * 120}.png" for n in range(30)],
        "titles": [[f"t{n}", f"<a:spin:1> {n}{long}"] for n in range(80)],
        "selected_profile_frame": f"59{'F' * 120}.png",
        "selected_font": "Tinos",
        "selected_embed_color_hex": "00ff00",
        "selected_custom_title": long,
    }
    key = await run(wire, cog)
    message = wire.messages[key]
    parts = wires.flat(message["components"])
    wires.check(message)
    size = sum(len(one["content"]) for one in parts if one["type"] == 10)
    assert (len(parts), size) == (34, 535)
    assert max(wire.sizes) < 22000
    for placeholder in ("Choose a frame", "Choose a title", "Choose an item to pin"):
        menu = wire.find(key, placeholder)["options"]
        assert len(menu) == 25 and menu[-1]["label"] == "More Choices"
        assert all(len(one["label"]) <= 100 for one in menu)
    assert wire.find(key, "Choose a frame")["options"][-1]["description"] == "1 / 3"
    await choose(wire, key, "Choose a frame", "more")
    await choose(wire, key, "Choose a frame", "more")
    last = wire.find(key, "Choose a frame")["options"]
    assert len(last) == 13 and last[-1]["description"] == "3 / 3"
    assert last[-2]["default"] is True
    await choose(wire, key, "Choose a frame", last[0]["value"])
    assert world.cards[-1][1]["frame"] == f"48{'F' * 120}.png"
    await wire.press(key, "Change Custom Title")
    wires.check_modal(wire.modal())
    await wire.press(key, "Change Color")
    wires.check_modal(wire.modal())
    await typed(wire, key, "Change Custom Title", "T" * 100)
    await pick(wire, key, "Choose an item to pin", "Nothing pinned")
    await choose(wire, key, "Choose a frame", "0")
    await wire.press(key, "Save")
    wires.check(wire.messages[key])
    assert len(texts(wire, key)[0]) < 400


# The real tables


async def test_only_save_touches_the_tables(wire, cog, world, pool, monkeypatch):
    for name in (
        "get_cosmetics",
        "upsert_cosmetics",
        "get_user_inventory",
        "get_pinned_item",
        "unpin_all_items",
        "pin_item",
    ):
        monkeypatch.setattr(customize, name, getattr(helperFunctions, name))
    await helperFunctions.create_tables(pool)
    wire.client.pool = pool
    world.frames("Stars.png", "Moon.png")
    world.elite = True
    await helperFunctions.upsert_cosmetics(
        pool,
        GUILD,
        USER,
        frames=["Stars.png"],
        titles=[["t1", "Hero"]],
        backgrounds=["bg"],
        selected_title="t1",
        **ELITE,
    )
    await pool.execute(
        "INSERT INTO minigame_inventory (uid, gid, title, cost, timestamp, pinned)"
        " VALUES ($1, $2, 'Cool', 5, 1, false), ($1, $2, 'Old', 5, 2, true),"
        " ($3, $2, 'Cool', 5, 3, true)",
        USER,
        GUILD,
        wires.BEN,
    )

    async def stored():
        return (
            [
                tuple(row)
                for row in await pool.fetch(
                    "SELECT * FROM minigame_cosmetics ORDER BY uid"
                )
            ],
            [
                tuple(row)
                for row in await pool.fetch(
                    "SELECT * FROM minigame_inventory ORDER BY timestamp"
                )
            ],
        )

    before = await stored()

    async def change():
        key = await run(wire, cog)
        await pick(wire, key, "Choose a frame", "Moon")
        await pick(wire, key, "Choose a frame", "Stars")
        await pick(wire, key, "Choose a font", "Tinos")
        await typed(wire, key, "Change Color", "#0000ff")
        await typed(wire, key, "Change Custom Title", "Mine")
        await pick(wire, key, "Choose an item to pin", "Title: Cool")
        return key

    key = await change()
    assert await stored() == before
    await wire.press(key, "Cancel")
    assert await stored() == before
    monkeypatch.setattr(mora, "LIFETIME", 0.05)
    await change()
    await asyncio.sleep(0.3)
    assert await stored() == before
    monkeypatch.setattr(mora, "LIFETIME", 840)
    key = await change()
    await wire.press(key, "Save")
    row = await helperFunctions.get_cosmetics(pool, GUILD, USER)
    changed = {
        "selected_profile_frame": "Stars.png",
        "selected_font": "Tinos",
        "selected_embed_color_hex": "0000ff",
        "selected_title": None,
        "selected_custom_title": "Mine",
    }
    old = dict(zip(row, before[0][0]))
    assert row == {**old, **changed}
    cosmetics, inventory = await stored()
    assert len(cosmetics) == 1
    assert [(item[0], item[2], item[6]) for item in inventory] == [
        (USER, "Cool", True),
        (USER, "Old", False),
        (wires.BEN, "Cool", True),
    ]
    assert [call[0] for call in world.calls] == ["quest"]


# ---------------------------------------------------------------------------
# Two panels of one member never share a waiting upload
# ---------------------------------------------------------------------------

RED, BLUE = (250, 0, 0), (0, 0, 250)


def plain(color):
    """Gives an upload of one color, the card's size."""
    data = io.BytesIO()
    Image.new("RGB", (720, 256), color).save(data, "PNG")
    return Upload("a.png", data.getvalue())


def kept_color(world):
    """Gives the color of the member's saved background, which is dimmed to 0.4."""
    with Image.open(world.path("INVENTORY_BG_PATH", f"{USER}.png")) as image:
        return image.convert("RGB").getpixel((5, 5))


@pytest.mark.parametrize("elsewhere", [False, True])
@pytest.mark.parametrize("ending", ["cancel", "timeout"])
async def test_an_older_panel_ending_leaves_the_newer_panels_upload(
    wire, cog, world, monkeypatch, elsewhere, ending
):
    monkeypatch.setattr(mora, "LIFETIME", 0.2)
    first = await run(wire, cog, background=plain(RED))
    if elsewhere:
        cog.panels[USER].guild = discord.Object(GUILD + 1)
    monkeypatch.setattr(mora, "LIFETIME", 840)
    second = await run(wire, cog, background=plain(BLUE))
    assert labels(wire, first) == []
    if ending == "timeout":
        await asyncio.sleep(0.4)
    else:
        with pytest.raises(AssertionError, match="no control"):
            await wire.press(first, "Cancel")
    await wire.press(second, "Save")
    assert said(wire)[-1] == (f"{YES} Your profile is saved.\n- New background")
    assert kept_color(world) == (0, 0, 100)
    assert os.listdir(world.path("INVENTORY_BG_PATH", "")) == [f"{USER}.png"]


async def test_an_upload_still_read_when_customize_opens_again_moves_there(
    wire, cog, world
):
    gate = asyncio.Event()
    upload = plain(RED)
    save = upload.save

    async def slow(path):
        await gate.wait()
        await save(path)

    upload.save = slow
    wire.patient = False
    first = asyncio.create_task(run(wire, cog, background=upload))
    await asyncio.sleep(0.05)
    second = asyncio.create_task(run(wire, cog))
    await asyncio.sleep(0.05)
    gate.set()
    first, second = await asyncio.gather(first, second)
    wire.patient = True
    await wire.settle()
    assert live(wire) == [second] and len(cog.panels) == 1
    assert line(wire, second, "Background") == (
        "**Background:** New picture, not saved yet"
    )
    await wire.press(second, "Save")
    assert kept_color(world) == (100, 0, 0)
    assert os.listdir(world.path("INVENTORY_BG_PATH", "")) == [f"{USER}.png"]


async def test_two_commands_reading_uploads_at_once_keep_them_apart(wire, cog, world):
    gate = asyncio.Event()
    older = plain(RED)
    save = older.save

    async def slow(path):
        await gate.wait()
        await save(path)

    older.save = slow
    wire.patient = False
    first = asyncio.create_task(run(wire, cog, background=older))
    await asyncio.sleep(0.05)
    second = asyncio.create_task(run(wire, cog, background=plain(BLUE)))
    await asyncio.sleep(0.05)
    gate.set()
    await first
    wire.patient = True
    second = await second
    await wire.press(second, "Save")
    assert kept_color(world) == (0, 0, 100)
    assert os.listdir(world.path("INVENTORY_BG_PATH", "")) == [f"{USER}.png"]


async def test_waiting_uploads_a_restart_left_are_removed_by_the_next_upload(
    wire, cog, world
):
    folders = ("INVENTORY_BG_PATH", "ANIMATED_INVENTORY_BG_PATH")
    old = [
        world.path(folders[0], f"{USER}-temp.png"),
        world.path(folders[0], f"{USER}-temp-5.png"),
        world.path(folders[1], f"{USER}-temp-5.gif"),
        world.path(folders[1], f"{USER}-temp-5.gif.upload"),
    ]
    fresh = world.path(folders[0], f"{USER}-temp-6.png")
    others = [
        world.path(folders[0], f"1{USER}-temp-5.png"),
        world.path(folders[0], f"{USER}.png"),
        world.path(folders[1], f"{USER}.gif"),
    ]
    for path in old + others + [fresh]:
        with open(path, "wb") as file:
            file.write(b"left")
    for path in old + others:
        os.utime(path, (0, 0))
    key = await run(wire, cog, background=plain(BLUE))
    assert not any(os.path.exists(path) for path in old)
    assert all(os.path.exists(path) for path in others + [fresh])
    await wire.press(key, "Save")
    assert kept_color(world) == (0, 0, 100)


# ---------------------------------------------------------------------------
# Any number of overlapping commands leave one panel
# ---------------------------------------------------------------------------


def live(wire):
    """Gives the keys of the panels that still have controls."""
    return [
        key
        for key, one in wire.messages.items()
        if one["flags"] & wires.V2 and labels(wire, key)
    ]


async def test_a_third_command_while_the_second_waits_leaves_one_panel(
    wire, cog, world
):
    """A is saving (busy); B waits for it in take_over, having popped A from the dict; C then finds no panel to close."""
    first = await run(wire, cog, background=plain(RED))
    world.gate = asyncio.Event()
    wire.patient = False
    await wire.press(first, "Save")
    second = asyncio.create_task(run(wire, cog))
    await asyncio.sleep(0.05)
    third = asyncio.create_task(run(wire, cog))
    await asyncio.sleep(0.3)
    world.gate.set()
    await asyncio.gather(second, third)
    wire.patient = True
    await wire.settle()
    assert len(live(wire)) == 1


async def test_many_commands_while_a_save_runs_leave_the_newest_panel(wire, cog, world):
    world.frames("Stars.png")
    world.cosmetics = {"frames": ["Stars.png"]}
    first = await run(wire, cog)
    await pick(wire, first, "Choose a frame", "Stars")
    world.gate = asyncio.Event()
    wire.patient = False
    await wire.press(first, "Save")
    waiting = []
    for _ in range(5):
        waiting.append(asyncio.create_task(run(wire, cog)))
        await asyncio.sleep(0.02)
    world.gate.set()
    await asyncio.gather(*waiting)
    wire.patient = True
    await wire.settle()
    assert len(live(wire)) == 1 and labels(wire, first) == []
    assert list(cog.panels.values()) == [cog.panels[USER]]
    assert [call[0] for call in world.calls] == ["cosmetics", "quest"]


async def test_a_panel_replaced_while_it_is_sent_shows_no_controls(
    wire, cog, world, monkeypatch
):
    opened, draw = [], world.render

    async def overtaken(*args):
        if not opened:
            opened.append(None)
            opened[0] = await run(wire, cog)
        return await draw(*args)

    monkeypatch.setattr(mora, "render", overtaken)
    await run(wire, cog)
    assert live(wire) == [opened[0]] and wire.files[-1] == ["switches1.png"]
    assert cog.panels[USER].owner_id == USER and len(cog.panels) == 1


async def test_a_press_on_an_older_drawing_of_the_pages_is_answered(wire, cog):
    key = await run(wire, cog)
    old = wire.find(key, "Upload Background")
    await pick(wire, key, "Select what to look at", "Preferences")
    assert "Upload Background" not in labels(wire, key)
    mark = len(wire.requests)
    data = {"custom_id": old["custom_id"], "component_type": 2}
    wire.interaction(3, data, USER, key)
    await wire.settle()
    assert [one[2]["type"] for one in wire.requests[mark:]] == [9]


async def test_every_choice_of_a_menu_has_its_parts_emoji(wire, cog, world):
    world.elite, world.cosmetics = True, dict(ELITE)
    world.frames("Stars.png")
    key = await run(wire, cog)
    for part, placeholder in (("frame", "Choose a frame"), ("font", "Choose a font")):
        shown = mora.ICONS[customize.MENU_ICONS[part]]
        for one in wire.find(key, placeholder)["options"]:
            assert one["emoji"] == {"name": shown.name, "id": shown.id}


async def test_closed_pages_are_let_go_of_with_every_older_drawing(
    wire, cog, monkeypatch
):
    import gc
    import weakref

    opened = []
    start = mora.MoraView.__init__
    monkeypatch.setattr(
        mora.MoraView,
        "__init__",
        lambda self, *given: (opened.append(weakref.ref(self)), start(self, *given))[1],
    )
    monkeypatch.setattr(mora, "LIFETIME", 0.05)
    key = await run(wire, cog)
    await pick(wire, key, "Select what to look at", "Preferences")
    assert key in wire.state._view_store._views
    opened[0]().strips["Stats"] = b"gif"
    await asyncio.sleep(0.2)
    await wire.settle()
    view = opened[0]()
    assert view.closed and view.strips == {} and view.look is None
    assert key not in wire.state._view_store._views
    assert key not in wire.state._view_store._synced_message_views
    assert await view.lay("home") == []
    del view
    gc.collect()
    assert opened[0]() is None


async def test_an_upload_sent_after_leaving_customize_waits_there_and_stores_nothing(
    wire, cog, world
):
    key = await run(wire, cog)
    await wire.press(key, "Upload Background")
    await pick(wire, key, "Select what to look at", "Preferences")
    await send(wire, key, USER, plain(RED), None)
    assert "Upload Background" in labels(wire, key)  # back on Customize
    assert len(os.listdir(world.path("INVENTORY_BG_PATH", ""))) == 1  # it waits
    assert not os.path.exists(world.path("INVENTORY_BG_PATH", f"{USER}.png"))
    assert not [call for call in world.calls if call[0] == "cosmetics"]
