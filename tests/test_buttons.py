"""Tests for the emoji rule of docs/panels.md: in one view, every labelled button has an emoji or none has."""

import ast
import pathlib

import discord
import pytest

from shared.Utility import designer, embed, replies

ROOT = pathlib.Path(__file__).parent.parent
FILES = sorted(
    path
    for folder in ("commands", "shared", "utils")
    for path in (ROOT / folder).rglob("*.py")
)
# The settings panels build their buttons through the shared Panel, whose rule is by kind of button.
SETTINGS = {"Panel"}
# Buttons that are the same in every view, whatever its other buttons have: the ones that go somewhere carry their emoji, and Cancel never has one.
GOES_OR_SHOWS = {"Back", "Previous", "Next", "Cancel"}


def made_buttons(body) -> list:
    """Gives (label, has emoji) for every labelled button a class makes, by decorator or by call."""
    found = []
    for node in ast.walk(body):
        if not isinstance(node, ast.Call):
            continue
        name = getattr(node.func, "attr", getattr(node.func, "id", ""))
        if name not in ("button", "Button", "__init__"):
            continue
        given = {word.arg: word.value for word in node.keywords}
        label = given.get("label")
        if not isinstance(label, ast.Constant) or not label.value or "url" in given:
            continue
        if label.value not in GOES_OR_SHOWS:
            found.append((label.value, "emoji" in given))
    return found


def views() -> list:
    """Gives (file, class, its buttons) for every class outside the settings panels that makes labelled buttons."""
    found = []
    for path in FILES:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.ClassDef):
                continue
            bases = {ast.unparse(base).split(".")[-1] for base in node.bases}
            buttons = made_buttons(node)
            if buttons and not bases & SETTINGS and node.name not in SETTINGS:
                found.append(pytest.param(buttons, id=f"{path.stem}.{node.name}"))
    return found


@pytest.mark.parametrize("buttons", views())
def test_the_buttons_of_one_view_all_have_an_emoji_or_none_has(buttons):
    assert len({has for _, has in buttons}) == 1, buttons


def test_the_game_buttons_picture_what_they_do():
    wanted = {
        "duel": {"Split", "Steal", "Rock", "Paper", "Scissors"},
        "blackjack": {"Hit", "Stand", "Double Down", "Surrender", "Play Blackjack"},
        "dice": {"Roll Dice"},
        "auction": {"Place Bid"},
        "heist": {"Steal Mora"},
        "boss": {"Attack"},
        "truths": {"Enter Statements"},
        "whosaid": {"Submit Phrase"},
        "dropPack": {"Open Drop"},
        "social": {"Hug Back"},
        "chests": {"Upgrade", "Claim"},
    }
    for path in FILES:
        if path.stem in wanted:
            pictured = {
                label
                for label, has in made_buttons(ast.parse(path.read_text("utf-8")))
                if has
            }
            assert wanted.pop(path.stem) <= pictured, path.stem
    assert not wanted


def screens() -> dict:
    """Builds every screen of the message designer and of the embed editor, with every part allowed; gives each by name."""
    draft = designer.Draft(1, 2)
    hidden = designer.Draft(1, 2)
    hidden.embed_data["timestamp"] = True
    plain = embed.EmbedEditor(1, 2)
    made = {
        "Designer": designer.Designer(draft),
        "Designer showing the time": designer.Designer(hidden),
        "FieldsScreen": designer.FieldsScreen(draft),
        "LinksScreen": designer.LinksScreen(draft),
        "EmbedMainView": embed.EmbedMainView(plain, None),
        "FieldsEditorView": embed.FieldsEditorView(plain, None),
        "ButtonLinksEditorView": embed.ButtonLinksEditorView(plain, None),
        "PostEmbedView": embed.PostEmbedView(plain, None),
    }
    draft.end()
    hidden.end()
    return made


def pictured(view) -> dict:
    """Gives the emoji of every labelled button of a built view, by label."""
    return {
        one.label: one.emoji and str(one.emoji)
        for one in view.children
        if isinstance(one, discord.ui.Button) and one.label and not one.url
    }


async def test_every_button_of_both_message_editors_is_pictured_but_cancel():
    built = {name: pictured(view) for name, view in screens().items()}
    bare = {
        (name, label)
        for name, buttons in built.items()
        for label, emoji in buttons.items()
        if not emoji
    }
    assert bare == {
        ("Designer", "Cancel"),
        ("Designer showing the time", "Cancel"),
    }
    assert built["Designer"] == {
        "Edit Text": "📝",
        "Edit Images": "🖼️",
        "Edit Fields": "📋",
        "Edit Links": "🔗",
        "Show Time": "🕒",
        "Save": "💾",
        "Cancel": None,
    }
    assert built["Designer showing the time"]["Hide Time"] == "🕒"


async def test_the_same_action_has_the_same_emoji_in_both_message_editors():
    built = {name: pictured(view) for name, view in screens().items()}
    same = {
        "Text": "Embed",
        "Images": "Media",
        "Fields": "Fields",
        "Links": "Button Links",
    }
    for part, label in same.items():
        assert built["Designer"][f"Edit {part}"] == built["EmbedMainView"][label]
    assert built["Designer"]["Save"] == built["EmbedMainView"]["Save"]
    for mine, theirs in (
        ("FieldsScreen", "FieldsEditorView"),
        ("LinksScreen", "ButtonLinksEditorView"),
    ):
        assert built[mine] == built[theirs] and "Back" in built[mine]
    seen = {}
    for buttons in built.values():
        for label, emoji in buttons.items():
            assert seen.setdefault(label, emoji) == emoji, label


async def test_a_question_to_turn_something_off_shows_the_off_emote():
    asked = replies.Confirm(1, "Turn Off")
    assert str(asked.yes.emoji) == replies.NO and asked.no.emoji is None
    assert asked.yes.style is discord.ButtonStyle.danger
    for label in ("Confirm", "Remove", "Buy Item", "Turn On"):
        assert replies.Confirm(1, label).yes.emoji is None
