"""The parts of a form that are not text boxes, the forms that use them, and the apology every form gives when it fails."""

from unittest.mock import MagicMock

import discord
import pytest

from commands.Events.games import auction, truths, whosaid
from commands.Utility import topic
from shared.Boosters import booster
from shared.Tickets import tickets
from shared.Utility import embed, panels, replies
from tests import wire as wires
from tests.pressing import AMY, GUILD, press
from utils import replies as ours

COLORS = {"green": "Green", "red": "Red"}


def sent(*parts) -> dict:
    """Gives a modal with these parts the way it goes to Discord, checked."""
    modal = discord.ui.Modal(title="Form")
    for one in parts:
        modal.add_item(one)
    data = modal.to_dict()
    wires.check_modal(data)
    return data


def test_a_radio_shows_its_choices_with_the_one_set_now_picked():
    (row,) = sent(panels.radio("Color", COLORS, "red", "The button's color"))[
        "components"
    ]
    assert (row["type"], row["label"], row["description"]) == (
        18,
        "Color",
        "The button's color",
    )
    group = row["component"]
    assert (group["type"], group["required"]) == (wires.RADIO, True)
    assert [(o["value"], o["label"], o["default"]) for o in group["options"]] == [
        ("green", "Green", False),
        ("red", "Red", True),
    ]


def test_a_menu_shows_its_choices_with_the_one_set_now_picked():
    levels = {f"{n}": f"Level {n}" for n in range(25)}
    (row,) = sent(panels.menu("Level", levels, "7"))["components"]
    menu = row["component"]
    assert (row["label"], "description" in row) == ("Level", False)
    assert (menu["type"], menu["required"], len(menu["options"])) == (
        wires.MENU,
        True,
        25,
    )
    assert (menu["min_values"], menu["max_values"]) == (1, 1)
    assert [o["value"] for o in menu["options"] if o.get("default")] == ["7"]
    (row,) = sent(panels.menu("Level", levels, ""))["components"]
    assert not any(o.get("default") for o in row["component"]["options"])


@pytest.mark.parametrize("on", [True, False])
def test_a_tick_is_ticked_when_the_setting_is_on(on):
    (row,) = sent(panels.tick("Inline", on))["components"]
    assert row["component"]["type"] == wires.CHECK
    assert row["component"]["default"] is on


def test_an_answer_is_what_was_typed_picked_or_ticked():
    box, radio = panels.box("Name"), panels.radio("Color", COLORS)
    menu, tick = panels.menu("Color", COLORS), panels.tick("Inline", True)
    assert [panels.answer(one) for one in (box, radio, menu)] == ["", "", ""]
    assert panels.answer(tick) is True
    box._value, radio.component._value = "typed", "red"
    menu.component._values, tick.component._value = ["green"], False
    assert [panels.answer(one) for one in (box, radio, menu, tick)] == [
        "typed",
        "red",
        "green",
        False,
    ]
    assert panels.answer(panels.named("Name", box)) == "typed"


def test_a_hint_is_cut_to_what_discord_takes():
    row = panels.named("Name", panels.box(""), "h" * 150).to_component_dict()
    assert row["description"] == "h" * 100


@pytest.mark.parametrize(
    "part, why",
    [
        (panels.radio("Color", {"red": "Red"}), "a wrong number of options"),
        (
            panels.radio("Color", {f"{n}": f"{n}" for n in range(11)}),
            "a wrong number of options",
        ),
        (
            panels.menu("Level", {f"{n}": f"{n}" for n in range(26)}),
            "a wrong number of options",
        ),
        (panels.radio("C" * 46, COLORS), "a label is 1 to 45 characters"),
        (panels.radio("Color", {"red": "R" * 101, "x": "X"}), "an option label"),
    ],
)
def test_a_form_part_discord_would_refuse_is_caught(part, why):
    modal = discord.ui.Modal(title="Form")
    modal.add_item(part)
    with pytest.raises(AssertionError, match=why):
        wires.check_modal(modal.to_dict())


def test_a_sixth_part_is_refused():
    modal = discord.ui.Modal(title="Form")
    for at in range(5):
        modal.add_item(panels.tick(f"Tick {at}"))
    with pytest.raises(ValueError):
        modal.add_item(panels.tick("Tick 6"))


def test_what_discord_sends_back_matches_the_kind_of_part():
    radio = panels.radio("Color", COLORS).component.to_component_dict()
    menu = panels.menu("Color", COLORS).component.to_component_dict()
    tick = panels.tick("Inline").component.to_component_dict()
    assert wires.sent_part(radio, "red")["value"] == "red"
    assert wires.sent_part(menu, "red")["values"] == ["red"]
    assert wires.sent_part(tick, True)["value"] is True
    for part, value in ((radio, "purple"), (menu, "purple"), (tick, "Y")):
        with pytest.raises(AssertionError):
            wires.sent_part(part, value)


async def test_a_sent_form_is_read_by_discord_py(monkeypatch):
    """A radio, a menu and a tick come back through discord.py's own reading of a sent form."""
    wire = wires.Wire(monkeypatch)
    got = []

    class Asked(discord.ui.Modal):
        async def on_submit(self, interaction):
            got.extend(panels.answer(one) for one in self.children)
            await interaction.response.defer()

    form = Asked(title="Form")
    for one in (
        panels.radio("Color", COLORS, "green"),
        panels.menu("Level", {"1": "One", "2": "Two"}, "1"),
        panels.tick("Inline"),
        panels.named("Name", panels.box("")),
    ):
        form.add_item(one)
    wire.state.store_view(form)
    wire.requests.append((None, None, {"type": 9, "data": form.to_dict()}))
    await wire.submit(None, "red", "2", True, "typed")
    assert got == ["red", "2", True, "typed"]


def modals():
    """Gives one of every form that is not built by a panel, with the apology it gives."""
    editor = embed.EmbedEditor(AMY, GUILD)
    yield auction.BidModal(MagicMock()), ours.WENT_WRONG
    yield truths.TwoTruthAndALieModal(MagicMock()), ours.WENT_WRONG
    yield whosaid.WhoSaidThatModal(MagicMock()), ours.WENT_WRONG
    yield topic.TopicModal("a topic", AMY, MagicMock()), ours.WENT_WRONG
    yield booster.AutoResponseSetupModal(MagicMock()), replies.WENT_WRONG
    yield tickets.ClosingMessageModal(), replies.WENT_WRONG
    yield panels.Jump(1, 3, None), replies.WENT_WRONG
    for kind in (embed.EmbedModal, embed.MediaModal, embed.FieldModal):
        yield kind(editor), replies.WENT_WRONG
    yield embed.ButtonLinkModal(editor), replies.WENT_WRONG
    yield embed.SaveModal(editor), replies.WENT_WRONG
    yield embed.WebhookModal(), replies.WENT_WRONG


async def test_every_form_apologises_when_it_fails(caplog):
    for modal, apology in list(modals()):
        it = press(command=None)
        await modal.on_error(it, RuntimeError("secret detail"))
        it.response.send_message.assert_awaited_once_with(apology, ephemeral=True)
        wires.check_modal(modal.to_dict())
    assert "secret detail" in caplog.text
