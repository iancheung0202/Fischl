"""The settings panel base under shared/Utility/panels.py, and the worked example in docs/panels.md."""

import asyncio
import re
import types
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord.ui import (
    Button,
    ChannelSelect,
    RoleSelect,
    Select,
    Separator,
    TextDisplay,
)

from shared.Utility import panels, replies
from shared.Utility.replies import NO, NOT_YOURS, YES
from tests import wire
from tests.pressing import AMY, BEN, GUILD, control, lost, press, typed, use
from utils import replies as fischl

OFF_QUESTION = "Turn off demos? This deletes this server's demo role and wait."


class Demo(panels.Panel):
    """A panel over a dictionary, with one control of every kind."""

    title = "Demos"
    intro = "A demo of every control."
    saved = {}

    async def load(self):
        self.on = bool(Demo.saved)

    def settings(self):
        saved = Demo.saved
        if not saved:
            return []
        wait = panels.box("Wait", saved["wait"], max_length=20)
        note = panels.box("Note", saved.get("note"), long=True, required=False)
        return [
            panels.Setting(
                "Role", "<@&70>", self.role_select(self.set("role"), saved["role"])
            ),
            panels.Setting(
                "Ping", "None", self.role_select(self.set("ping"), assignable=False)
            ),
            panels.Setting(
                "Channel",
                "<#30>",
                self.channel_select(self.set("channel"), saved["channel"]),
            ),
            panels.Setting(
                "Wait",
                saved["wait"],
                self.form("Change Wait", "Wait", [wait, note], self.set_wait),
            ),
            panels.Setting(
                "Mode",
                saved["mode"],
                self.choice(self.set("mode"), {"a": "Calm", "b": "Loud"}, "a"),
            ),
            panels.Setting(
                "Count", str(saved["count"]), self.button("Add One", self.add)
            ),
            panels.Setting("Break", "Fails", self.button("Break It", self.fail)),
            panels.Setting("Plain", "No control"),
        ]

    def set(self, name):
        async def save(interaction, value):
            Demo.saved[name] = getattr(value, "id", value)

        return save

    async def set_wait(self, interaction, wait, note):
        Demo.saved.update(wait=wait, note=note)

    async def add(self, interaction):
        assert interaction.response.is_done()
        Demo.saved["count"] += 1

    async def fail(self, interaction):
        raise RuntimeError("secret detail")

    def off_warning(self):
        return OFF_QUESTION

    async def turn_on(self, interaction):
        Demo.saved.update(role=70, channel=30, wait="5m", mode="a", count=0)

    async def turn_off(self, interaction):
        Demo.saved.clear()


@pytest.fixture(autouse=True)
async def fresh():
    """Starts every test with demos off, and ends the panels it opened."""
    Demo.saved = {}
    opened = []
    original = panels.Panel.__init__

    def remember(self, interaction):
        original(self, interaction)
        opened.append(self)

    panels.Panel.__init__ = remember
    yield
    panels.Panel.__init__ = original
    for panel in opened:
        panel.retire()


async def opened(on=True, it=None):
    """Opens a Demo panel for Amy; gives it and the interaction it was opened with."""
    it = it or press()
    if on:
        await Demo(it).turn_on(it)
    return await Demo.open(it), it


def server_role(it, **known):
    """A role of the server an interaction came from."""
    return MagicMock(guild=it.guild.me.guild, **known)


def text_channel(**known):
    """A text channel of the server."""
    return MagicMock(spec=discord.TextChannel, **known)


def texts(panel) -> list:
    """Gives the panel's texts from top to bottom."""
    return [i.content for i in panel.walk_children() if isinstance(i, TextDisplay)]


def lines(panel) -> list:
    """Gives a panel as it reads from top to bottom: its lines of text, [buttons] with their emoji, <selects>, the thin line and the divider."""
    found = []
    for item in panel.walk_children():
        if isinstance(item, TextDisplay):
            found += item.content.split("\n")
        elif isinstance(item, Button):
            found.append(f"[{item.emoji or ''} {item.label}]".replace("[ ", "["))
        elif isinstance(item, Separator):
            large = item.spacing is discord.SeparatorSpacing.large
            found.append("=====" if large else "-----")
        elif hasattr(item, "placeholder"):
            found.append(f"<{item.placeholder}>")
    return found


def controls(panel) -> list:
    """Gives the panel's buttons and selects from top to bottom."""
    return [i for i in panel.walk_children() if hasattr(i, "disabled")]


def edits(it) -> int:
    """Gives how often the panel was redrawn through an interaction."""
    return it.edit_original_response.await_count


async def test_open_answers_privately_with_the_panel():
    panel, it = await opened(on=False)
    it.response.defer.assert_awaited_once_with(ephemeral=True)
    it.followup.send.assert_awaited_once_with(view=panel, ephemeral=True, wait=True)
    assert panel.has_components_v2() and (panel.owner_id, panel.timeout) == (AMY, None)
    assert texts(panel) == [
        f"## Demos\n{NO} **Off**",
        "A demo of every control.",
        "Press **Turn On** to set it up.",
    ]
    switch = control(panel, "Turn On")
    assert switch.style is discord.ButtonStyle.success
    assert [type(i) for i in controls(panel)] == [Button]
    assert panel.children[0].accent_colour == discord.Color.light_gray()


async def test_open_uses_a_followup_when_the_command_already_answered():
    it = press()
    await it.response.defer()
    panel, _ = await opened(it=it)
    it.response.defer.assert_awaited_once_with()
    it.followup.send.assert_awaited_once_with(view=panel, ephemeral=True, wait=True)


async def test_a_panel_that_is_on_shows_every_setting_with_its_control():
    panel, _ = await opened()
    assert texts(panel) == [
        f"## Demos\n{YES} **On**",
        "A demo of every control.",
        "**Role:** <@&70>\n**Ping:** None\n**Channel:** <#30>\n**Wait:** 5m\n"
        "**Mode:** a\n**Count:** 0\n**Break:** Fails\n**Plain:** No control",
    ]
    assert [type(i) for i in controls(panel)] == [
        Button,
        RoleSelect,
        RoleSelect,
        ChannelSelect,
        Button,
        Select,
        Button,
        Button,
    ]
    assert control(panel, "Turn Off").style is discord.ButtonStyle.danger
    assert panel.children[0].accent_colour == discord.Color.green()
    sent = panel.to_components()[0]["components"]
    assert sent[0]["accessory"]["label"] == "Turn Off"
    assert sent[4]["components"][0]["default_values"] == [{"id": 70, "type": "role"}]
    assert [o["default"] for o in sent[8]["components"][0]["options"]] == [True, False]


async def test_turn_on_acknowledges_first_then_redraws_the_panel():
    panel, opening = await opened(on=False)
    it = press()
    await use(panel, control(panel, "Turn On"), it)
    it.response.defer.assert_awaited_once_with()
    it.edit_original_response.assert_awaited_once_with(view=panel)
    opening.followup.send.return_value.edit.assert_not_awaited()
    assert f"{YES} **On**" in lines(panel) and "**Count:** 0" in lines(panel)
    it.response.send_message.assert_not_awaited()
    it.followup.send.assert_not_awaited()


async def test_a_button_runs_its_handler_after_the_press_was_acknowledged():
    panel, _ = await opened()
    it = press()
    await use(panel, control(panel, "Add One"), it)
    assert Demo.saved["count"] == 1 and "**Count:** 1" in lines(panel)
    assert edits(it) == 1


async def test_a_save_slower_than_discords_three_seconds_is_still_answered():
    panel, _ = await opened()
    it, order = press(), []
    it.response.defer.side_effect = lambda: order.append("acknowledged")

    async def slow(interaction):
        await asyncio.sleep(0)
        order.append("saved")

    it.edit_original_response.side_effect = lambda **_: order.append("redrawn")
    await use(panel, panel.button("Save Slowly", slow), it)
    assert order == ["acknowledged", "saved", "redrawn"]


async def test_only_the_member_who_opened_it_can_press():
    panel, _ = await opened()
    stranger = press(user=BEN)
    await use(panel, control(panel, "Add One"), stranger)
    stranger.response.send_message.assert_awaited_once_with(NOT_YOURS, ephemeral=True)
    stranger.response.defer.assert_not_awaited()
    assert Demo.saved["count"] == 0
    assert await panel.interaction_check(press()) is True


async def test_a_handler_that_fails_gets_the_apology_and_is_logged(caplog):
    panel, _ = await opened()
    it = press()
    await use(panel, control(panel, "Break It"), it)
    it.followup.send.assert_awaited_once_with(replies.WENT_WRONG, ephemeral=True)
    assert "Demos panel failed" in caplog.text and "secret detail" in caplog.text
    assert "secret" not in it.followup.send.await_args.args[0]


async def test_the_apology_is_the_bots_own_and_survives_a_dead_interaction(caplog):
    panel, _ = await opened()
    panel.apology = fischl.WENT_WRONG
    it = press()
    it.response.send_message.side_effect = lost()
    await panel.on_error(it, RuntimeError("x"), None)
    it.response.send_message.assert_awaited_once_with(fischl.WENT_WRONG, ephemeral=True)
    assert "discord.gg" in fischl.WENT_WRONG


async def test_a_picked_role_reaches_the_handler_as_the_servers_own_role():
    panel, _ = await opened()
    it, select = press(), control(panel, "Select a role")
    role = it.guild.get_role.return_value = server_role(it, id=71, managed=False)
    role.is_default.return_value = False
    role.__ge__ = lambda self, other: False
    panel.guild = it.guild
    select._values = [SimpleNamespace(id=71)]
    await use(panel, select, it)
    assert Demo.saved["role"] == 71 and edits(it) == 1
    it.followup.send.assert_not_awaited()


async def test_a_role_the_bot_cannot_give_is_refused_and_not_saved():
    panel, _ = await opened()
    it, select = press(), control(panel, "Select a role")
    role = it.guild.get_role.return_value = server_role(
        it, managed=True, mention="<@&71>"
    )
    role.is_default.return_value = False
    panel.guild = it.guild
    select._values = [SimpleNamespace(id=71)]
    await use(panel, select, it)
    it.response.defer.assert_awaited_once_with()
    it.followup.send.assert_awaited_once_with(
        f"{NO} <@&71> is managed by Discord or by another app, so I can't give it to"
        " members. Pick another role.",
        ephemeral=True,
    )
    assert Demo.saved["role"] == 70 and edits(it) == 1


async def test_a_role_that_is_only_mentioned_is_not_checked():
    panel, _ = await opened()
    it = press()
    select = [i for i in panel.walk_children() if isinstance(i, RoleSelect)][1]
    it.guild.get_role.return_value = MagicMock(id=72, managed=True)
    select._values = [SimpleNamespace(id=72)]
    await use(panel, select, it)
    assert Demo.saved["ping"] == 72
    it.followup.send.assert_not_awaited()


async def test_clearing_a_select_hands_none_to_the_handler():
    panel, _ = await opened()
    it, select = press(), control(panel, "Select a role")
    select._values = []
    await use(panel, select, it)
    assert Demo.saved["role"] is None and edits(it) == 1
    it, select = press(), control(panel, "Select a channel")
    select._values = []
    await use(panel, select, it)
    assert Demo.saved["channel"] is None


async def test_a_channel_the_bot_cannot_post_in_is_refused_and_not_saved():
    panel, _ = await opened()
    it, select = press(), control(panel, "Select a channel")
    channel = it.guild.get_channel_or_thread.return_value = text_channel(
        mention="<#31>"
    )
    channel.permissions_for.return_value = discord.Permissions(view_channel=True)
    panel.guild = it.guild
    select._values = [SimpleNamespace(id=31)]
    await use(panel, select, it)
    channel.permissions_for.assert_called_once_with(it.guild.me)
    it.followup.send.assert_awaited_once_with(
        f"{NO} I can't use <#31>. I need the **Send Messages** permission there.",
        ephemeral=True,
    )
    assert Demo.saved["channel"] == 30 and edits(it) == 1
    channel.permissions_for.return_value = discord.Permissions.all()
    channel.id = 31
    it, select = press(guild=it.guild), control(panel, "Select a channel")
    select._values = [SimpleNamespace(id=31)]
    await use(panel, select, it)
    assert Demo.saved["channel"] == 31


async def test_a_menu_hands_the_picked_value_to_the_handler():
    panel, _ = await opened()
    it = press()
    menu = [i for i in panel.walk_children() if type(i) is Select][0]
    menu._values = ["b"]
    await use(panel, menu, it)
    assert Demo.saved["mode"] == "b" and edits(it) == 1


async def test_a_form_opens_at_once_and_hands_what_was_typed_to_the_handler():
    panel, _ = await opened()
    it = press()
    await use(panel, control(panel, "Change Wait"), it)
    it.response.defer.assert_not_awaited()
    form = it.response.send_modal.await_args.args[0]
    assert (form.title, [b.label for b in form.children]) == ("Wait", ["Wait", "Note"])
    wait, note = form.children
    assert (wait.default, wait.max_length, wait.required) == ("5m", 20, True)
    assert (note.default, note.style) == (None, discord.TextStyle.paragraph)
    assert note.required is False and wait.style is discord.TextStyle.short
    sent = press()
    await typed(form, "10m", "hello").on_submit(sent)
    sent.response.defer.assert_awaited_once_with()
    sent.edit_original_response.assert_awaited_once_with(view=panel)
    assert (Demo.saved["wait"], Demo.saved["note"]) == ("10m", "hello")
    assert "**Wait:** 10m" in lines(panel)


async def test_a_form_that_fails_gets_the_apology(caplog):
    panel, _ = await opened()
    form = panels.Form(panel, "Wait", [panels.box("Wait")], None)
    it = press()
    await form.on_error(it, RuntimeError("secret detail"))
    it.response.send_message.assert_awaited_once_with(
        replies.WENT_WRONG, ephemeral=True
    )
    assert "secret detail" in caplog.text


@pytest.fixture
def asked(monkeypatch):
    """Answers the confirm question with a press, or with None when `answer.press` is cleared."""
    answer = SimpleNamespace(press=press())
    answer.confirm = AsyncMock(side_effect=lambda *_: answer.press)
    monkeypatch.setattr(panels, "confirm", answer.confirm)
    return answer


async def test_turn_off_asks_first_naming_what_is_deleted(asked):
    panel, _ = await opened()
    it = press()
    await use(panel, control(panel, "Turn Off"), it)
    asked.confirm.assert_awaited_once_with(it, OFF_QUESTION, "Turn Off")
    asked.press.response.defer.assert_awaited_once_with()
    asked.press.edit_original_response.assert_awaited_once_with(
        content=f"{YES} Demos turned off.", view=None
    )
    assert Demo.saved == {} and lines(panel)[1] == f"{NO} **Off**"
    assert edits(it) == 1


async def test_backing_out_of_turn_off_changes_nothing(asked):
    panel, _ = await opened()
    asked.press = None
    it = press()
    await use(panel, control(panel, "Turn Off"), it)
    assert Demo.saved["role"] == 70 and lines(panel)[1] == f"{YES} **On**"
    assert edits(it) == 1


async def test_the_real_question_is_asked_on_the_acknowledged_press():
    panel, _ = await opened()
    it = press()
    task = asyncio.create_task(use(panel, control(panel, "Turn Off"), it))
    await asyncio.sleep(0.01)
    sent = it.followup.send.await_args
    assert sent.args == (f"⚠️ {OFF_QUESTION}",) and sent.kwargs["ephemeral"] is True
    question = sent.kwargs["view"]
    assert [b.label for b in question.children] == ["Turn Off", "Cancel"]
    answer = press()
    await question.yes.callback(answer)
    await task
    assert Demo.saved == {}
    answer.edit_original_response.assert_awaited_once_with(
        content=f"{YES} Demos turned off.", view=None
    )


async def test_a_turn_off_that_fails_says_so_on_the_question(asked, caplog):
    panel, _ = await opened()
    panel.turn_off = AsyncMock(side_effect=RuntimeError("secret detail"))
    await use(panel, control(panel, "Turn Off"), press())
    asked.press.edit_original_response.assert_awaited_once_with(
        content=replies.WENT_WRONG, view=None
    )
    assert "Demos could not be turned off" in caplog.text
    assert Demo.saved["role"] == 70


async def test_the_panel_expires_by_disabling_its_controls_and_saying_so(monkeypatch):
    monkeypatch.setattr(panels, "LIFETIME", 0)
    panel, it = await opened()
    before = texts(panel)
    edit = it.followup.send.return_value.edit
    await asyncio.sleep(0.01)
    edit.assert_awaited_once_with(view=panel)
    assert panel.expired and panel.is_finished()
    assert texts(panel) == before
    assert len(controls(panel)) == 8 and all(i.disabled for i in controls(panel))


class Inner(panels.Panel):
    """A panel opened from a Demo, with no tabs of its own."""

    title = "Inner"

    async def load(self):
        self.on = True

    def settings(self):
        return [panels.Setting("Plain", "No control")]


async def test_a_panel_opened_inside_another_expires_both_and_leaves_no_timer(
    monkeypatch,
):
    panel, it = await opened()
    waiting = panel._timer
    monkeypatch.setattr(panels, "LIFETIME", 0)
    inside = press()
    await panel.enter(Inner, inside)
    child = inside.edit_original_response.await_args.kwargs["view"]
    await asyncio.sleep(0.01)
    assert waiting.cancelled() and child._timer.done()
    assert child.expired and child.is_finished()
    assert panel.expired and panel.is_finished()
    assert inside.edit_original_response.await_args.kwargs == {"view": child}
    assert all(i.disabled for i in controls(child))


async def test_back_ends_the_inner_panel_and_gives_the_first_one_its_time_again():
    panel, it = await opened()
    inside = press()
    await panel.enter(Inner, inside)
    child = inside.edit_original_response.await_args.kwargs["view"]
    back = press()
    await child.leave(back)
    await asyncio.sleep(0)
    assert child.expired and child.is_finished() and child._timer.cancelled()
    assert not panel.expired and not panel._timer.done()
    assert back.edit_original_response.await_args.kwargs == {"view": panel}


@pytest.mark.parametrize(
    "label",
    ["Add-ons", "Removed Partners", "Addison", "Turn Offline", "", None],
)
async def test_a_word_that_only_starts_like_a_verb_colors_nothing(label):
    assert panels.tone(label) is discord.ButtonStyle.secondary


async def test_a_tab_named_by_a_server_is_never_colored_by_its_name():
    panel, _ = await opened()
    assert panel.tab("Remove me", panel.add).style is discord.ButtonStyle.secondary
    assert panel.tab("Add me", panel.add, True).style is discord.ButtonStyle.primary


@pytest.mark.parametrize(
    "label, style",
    [
        ("Add", discord.ButtonStyle.success),
        ("Add Partner", discord.ButtonStyle.success),
        ("Turn On", discord.ButtonStyle.success),
        ("Turn On Tickets", discord.ButtonStyle.success),
        ("Remove", discord.ButtonStyle.danger),
        ("Remove Group", discord.ButtonStyle.danger),
        ("Turn Off", discord.ButtonStyle.danger),
        ("Edit Shop", discord.ButtonStyle.secondary),
    ],
)
async def test_a_button_is_colored_by_the_verb_its_label_starts_with(label, style):
    assert panels.tone(label) is style


async def test_each_press_restarts_the_time_and_edits_through_the_newest_press(
    monkeypatch,
):
    monkeypatch.setattr(panels, "LIFETIME", 0.05)
    panel, opening = await opened()
    first = panel._timer
    await asyncio.sleep(0.03)
    it = press()
    await use(panel, control(panel, "Add One"), it)
    await asyncio.sleep(0.03)
    assert first.cancelled() and not panel.expired
    await asyncio.sleep(0.04)
    assert panel.expired and edits(it) == 2
    opening.followup.send.return_value.edit.assert_not_awaited()


async def test_expiry_survives_a_message_that_is_gone(monkeypatch):
    monkeypatch.setattr(panels, "LIFETIME", 0)
    panel, it = await opened()
    it.followup.send.return_value.edit.side_effect = lost()
    await asyncio.sleep(0.01)
    assert panel.expired and panel._timer.exception() is None


async def test_a_form_sent_after_expiry_still_saves_and_gets_a_fresh_panel(monkeypatch):
    panel, _ = await opened()
    await use(panel, control(panel, "Change Wait"), it := press())
    form = it.response.send_modal.await_args.args[0]
    panel.retire()
    sent = press()
    await typed(form, "1h", "").on_submit(sent)
    assert Demo.saved["wait"] == "1h"
    sent.edit_original_response.assert_not_awaited()
    fresh = sent.followup.send.await_args.kwargs["view"]
    assert fresh is not panel and isinstance(fresh, Demo) and not fresh.expired
    assert "**Wait:** 1h" in lines(fresh)
    assert sent.followup.send.await_args.kwargs["ephemeral"] is True


async def test_refresh_sends_a_fresh_panel_when_the_old_one_was_dismissed():
    panel, it = await opened()
    it.followup.send.return_value.edit.side_effect = lost()
    later = press()
    await later.response.defer()
    await panel.refresh(later)
    assert panel.expired and panel.is_finished() and panel._timer.cancelled() is False
    assert isinstance(later.followup.send.await_args.kwargs["view"], Demo)
    await panel.refresh()
    await asyncio.sleep(0)
    assert panel._timer.cancelled()


async def test_refresh_reads_the_settings_again():
    panel, it = await opened()
    Demo.saved["count"] = 41
    await panel.refresh()
    it.followup.send.return_value.edit.assert_awaited_once_with(view=panel)
    assert "**Count:** 41" in lines(panel)


async def test_the_base_names_what_a_system_has_to_write():
    panel = panels.Panel(press())
    assert panel.settings() == []
    for missing in (panel.load(), panel.turn_on(None), panel.turn_off(None)):
        with pytest.raises(NotImplementedError):
            await missing
    with pytest.raises(NotImplementedError):
        panel.off_warning()


async def test_a_panel_fits_ten_settings():
    class Full(Demo):
        def settings(self):
            line = super().settings()[0]
            return [panels.Setting("Role", "x", line.control) for _ in range(10)]

    panel, _ = await opened()
    await Full.open(press())
    assert panel._total_children <= 40


class Wide(Demo):
    """A Demo with as many settings as `count`, each with a long value."""

    count = 10
    name = "Role"
    value = "x"

    def settings(self):
        return [
            panels.Setting(self.name, self.value, self.button("Flip", self.add))
            for _ in range(self.count)
        ]


def named(panel) -> list:
    """Gives the lines of the panel's settings."""
    return [line for line in lines(panel) if line.startswith("**Role:**")]


def room(panel):
    """Gives the panel's number of components and of text characters."""
    return len(list(panel.walk_children())), sum(len(text) for text in texts(panel))


async def test_a_long_value_is_cut_so_the_panel_always_fits_one_message(monkeypatch):
    Demo.saved = {"on": True}
    monkeypatch.setattr(Wide, "value", "d" * 2000)
    panel = await Wide.open(press())
    assert lines(panel)[5] == f"**Role:** {'d' * 299}…"
    assert room(panel)[1] <= 4000
    panel.retire()
    panel.draw()
    assert room(panel) == (36, room(panel)[1]) and room(panel)[1] <= 4000


@pytest.mark.parametrize("count, pages, shown", [(10, 1, 10), (11, 2, 8), (17, 3, 8)])
async def test_more_settings_than_fit_are_paged(monkeypatch, count, pages, shown):
    Demo.saved = {"count": 0}
    monkeypatch.setattr(Wide, "count", count)
    panel = await Wide.open(it := press())
    assert panel.pages == pages and len(named(panel)) == shown
    assert room(panel)[0] <= 38
    if pages == 1:
        with pytest.raises(AssertionError):
            control(panel, panels.NEXT_EMOJI)
        return
    assert (
        control(panel, panels.PREVIOUS_EMOJI).disabled
        and not control(panel, panels.NEXT_EMOJI).disabled
    )
    assert not control(panel, f"1 / {pages}").disabled
    await use(panel, control(panel, f"1 / {pages}"), asked := press())
    form = asked.response.send_modal.await_args.args[0]
    assert form.title == "Jump to Page" and form.boxes[0].default == "1"
    assert form.boxes[0].label == f"Page Number (1 to {pages})"
    for answer, page in (
        ("99", pages - 1),
        ("x", pages - 1),
        ("0", 0),
        ("2", 1),
        ("", 1),
        ("1", 0),
    ):
        await typed(form, answer).on_submit(press())
        assert panel.page == page
        await use(panel, control(panel, f"{page + 1} / {pages}"), asked := press())
        form = asked.response.send_modal.await_args.args[0]
        assert form.boxes[0].default == f"{page + 1}"
    for _ in range(pages - 1):
        await use(panel, control(panel, panels.NEXT_EMOJI), press())
    assert panel.page == pages - 1 and control(panel, panels.NEXT_EMOJI).disabled
    assert len(named(panel)) == count - 8 * (pages - 1)
    monkeypatch.setattr(Wide, "count", 9)
    await use(panel, control(panel, "Flip"), press())
    assert (panel.page, panel.pages, len(named(panel))) == (
        2 if pages == 3 else 1,
        1,
        9,
    )
    monkeypatch.setattr(Wide, "count", 12)
    await panel.refresh()
    assert (panel.page, panel.pages) == (1, 2)
    await use(panel, control(panel, panels.PREVIOUS_EMOJI), press())
    assert panel.page == 0


async def test_a_panel_discord_would_refuse_fails_when_it_is_drawn_not_when_it_expires(
    monkeypatch,
):
    Demo.saved = {"on": True}
    monkeypatch.setattr(Wide, "name", "n" * 500)
    it = press()
    with pytest.raises(ValueError) as raised:
        await Wide.open(it)
    assert str(raised.value) == (
        "Wide has 36 components and 5136 characters; Discord takes 40 and 4000."
        " Show fewer or shorter settings, or move some to a second panel"
        " (docs/panels.md)."
    )
    it.followup.send.assert_not_awaited()

    class Tall(Wide):
        """A full panel to which a subclass adds five lines of its own on every draw."""

        def draw(self):
            super().draw()
            for _ in range(5):
                self.children[0].add_item(TextDisplay("x"))
            self.measure()

    monkeypatch.setattr(Wide, "name", "Role")
    with pytest.raises(ValueError, match=r"exceeded \(40\)"):
        await Tall.open(press())


async def test_a_redraw_discord_refuses_is_an_error_not_a_dismissed_panel(caplog):
    panel, it = await opened()
    refused = discord.HTTPException(MagicMock(status=400), "Invalid Form Body")
    press_it = press()
    press_it.edit_original_response.side_effect = refused
    await use(panel, control(panel, "Add One"), press_it)
    assert not panel.expired and "Demos panel failed" in caplog.text
    press_it.followup.send.assert_awaited_once_with(replies.WENT_WRONG, ephemeral=True)


async def test_a_select_that_takes_several_hands_over_a_list_or_refuses_them_all():
    class Several(Demo):
        """A Demo whose role select takes up to three roles."""

        def settings(self):
            select = self.role_select(self.set("roles"), [70, 71], max_values=3)
            return [panels.Setting("Roles", "x", select)]

    Demo.saved = {"on": True}
    panel = await Several.open(press())
    select = control(panel, "Select a role")
    assert [one.id for one in select.default_values] == [70, 71]
    it = press()
    panel.guild = it.guild
    fine = server_role(it, id=71, managed=False, mention="<@&71>")
    fine.is_default.return_value = False
    fine.__ge__ = lambda self, other: False
    managed = server_role(it, id=72, managed=True, mention="<@&72>")
    managed.is_default.return_value = False
    it.guild.get_role.side_effect = {71: fine, 72: managed}.get
    select._values = [SimpleNamespace(id=71)]
    await use(panel, select, it)
    assert Demo.saved["roles"] == [fine]
    select = control(panel, "Select a role")
    select._values = [SimpleNamespace(id=71), SimpleNamespace(id=72)]
    await use(panel, select, again := press(guild=it.guild))
    said = again.followup.send.await_args.args[0]
    assert said.startswith(f"{NO} <@&72> is managed") and "<@&71>" not in said
    assert Demo.saved["roles"] == [fine]
    select = control(panel, "Select a role")
    select._values = []
    await use(panel, select, press(guild=it.guild))
    assert Demo.saved["roles"] == []


async def test_a_role_or_channel_the_server_no_longer_has_is_not_shown_as_picked():
    it = press()
    it.guild.get_role.return_value = None
    it.guild.get_channel_or_thread.return_value = None
    await Demo(it).turn_on(it)
    panel = await Demo.open(it)
    assert control(panel, "Select a role").default_values == []
    assert control(panel, "Select a channel").default_values == []
    assert "default_values" not in control(panel, "Select a role").to_component_dict()


async def test_a_press_while_a_handler_runs_is_acknowledged_and_dropped():
    panel, _ = await opened()
    gate = asyncio.Event()

    async def slow(interaction):
        await gate.wait()
        Demo.saved["count"] += 1

    button = panel.button("Slow", slow)
    first = asyncio.create_task(use(panel, button, press()))
    await asyncio.sleep(0)
    assert panel.busy
    await use(panel, button, second := press())
    second.response.send_message.assert_awaited_once_with(
        f"{NO} I'm still working on your last press. Try again in a moment.",
        ephemeral=True,
    )
    second.response.defer.assert_not_awaited()
    assert edits(second) == 0
    gate.set()
    await first
    assert Demo.saved["count"] == 1 and not panel.busy
    await use(panel, control(panel, "Break It"), press())
    assert not panel.busy


async def test_the_question_before_turning_off_does_not_hold_other_presses(asked):
    panel, _ = await opened()
    gate = asyncio.Event()

    async def wait_for_answer(*_):
        await gate.wait()

    asked.confirm.side_effect = wait_for_answer
    asking = asyncio.create_task(use(panel, control(panel, "Turn Off"), press()))
    await asyncio.sleep(0)
    await use(panel, control(panel, "Add One"), press())
    assert Demo.saved["count"] == 1
    gate.set()
    await asking


async def test_a_form_sent_while_a_handler_runs_is_dropped_and_frees_nothing():
    """Review B round 2, item 1: a form bypassed the lock and released it, so the slow handler could start twice."""
    panel, _ = await opened()
    gate, runs = asyncio.Event(), []

    async def slow(interaction):
        runs.append(1)
        await gate.wait()

    await use(panel, control(panel, "Change Wait"), it := press())
    form = it.response.send_modal.await_args.args[0]
    button = panel.button("Slow", slow)
    first = asyncio.create_task(use(panel, button, press()))
    await asyncio.sleep(0)
    await typed(form, "9m", "").on_submit(sent := press())
    sent.response.send_message.assert_awaited_once_with(
        panels.STILL_WORKING, ephemeral=True
    )
    assert Demo.saved["wait"] == "5m" and panel.busy and edits(sent) == 0
    await use(panel, button, press())
    assert runs == [1]
    gate.set()
    await first
    assert not panel.busy and panel.running == 0
    await typed(form, "9m", "").on_submit(press())
    assert Demo.saved["wait"] == "9m" and panel.running == 0


async def test_a_handler_can_ask_without_holding_the_panels_other_presses(monkeypatch):
    """Review B round 2, item 2: a handler waiting on confirm() froze the panel, Turn Off included, without a word."""
    panel, _ = await opened()
    gate, answer = asyncio.Event(), press()

    async def question(interaction, text, label):
        await gate.wait()
        return answer

    monkeypatch.setattr(panels, "confirm", question)
    got = []

    async def remove(interaction):
        got.append(await panel.ask(interaction, "Remove it?", "Remove"))
        assert panel.busy

    removing = asyncio.create_task(use(panel, panel.button("Remove", remove), press()))
    await asyncio.sleep(0)
    assert not panel.busy
    await use(panel, control(panel, "Add One"), press())
    assert Demo.saved["count"] == 1
    gate.set()
    await removing
    assert got == [answer] and panel.running == 0


def test_a_cut_value_never_ends_inside_a_mention_emoji_or_timestamp():
    """Review A round 2, item 3."""
    roles = " ".join(f"<@&{10**18 + n}>" for n in range(40))
    shown = panels.cut(roles)
    assert len(shown) <= 300 and shown.endswith(">…") and shown.count("<") == 12
    assert panels.cut("x" * 290 + "<:yes:1036811164891480194>") == "x" * 290 + "…"
    assert panels.cut("a > b " * 60) == ("a > b " * 60)[:299].rstrip() + "…"
    assert panels.cut("x" * 300) == "x" * 300


async def test_forgetting_survives_a_discord_py_without_the_attributes_it_reads():
    """Review A round 2, item 2 and B item 4."""
    it = press()
    await Demo(it).turn_on(it)
    panel = await Demo.open(it)
    del panel._cache_key
    panel._state = object()
    panel.retire()
    assert panel.expired and panel.is_finished()


async def test_a_form_left_open_is_dropped_when_the_panel_would_expire():
    panel, _ = await opened()
    await use(panel, control(panel, "Change Wait"), it := press())
    assert it.response.send_modal.await_args.args[0].timeout == panels.LIFETIME


async def test_a_closed_panel_is_dropped_from_discords_table_of_views():
    it = press()
    store = it._state._view_store
    store._views = {None: {"kept": 1}, 55: {"panel": 1}, 56: {"other": 1}}
    await Demo(it).turn_on(it)
    panel = await Demo.open(it)
    panel.retire()
    assert store._views == {None: {"kept": 1}, 55: {"panel": 1}, 56: {"other": 1}}
    panel._cache_key = 55
    panel.forget()
    assert store._views == {None: {"kept": 1}, 56: {"other": 1}}


# The layout of docs/panels.md


class Laid(Demo):
    """A Demo in the layout: two groups, a note, a red button and three tabs, or one page opened inside it."""

    emoji = "🧪"
    scope = "in <#30>"
    inside = False

    async def load(self):
        await super().load()
        self.status = not self.inside

    def settings(self):
        if not Demo.saved:
            return []
        if self.inside:
            return [panels.Setting("Count", Demo.saved["count"])]
        wait = panels.box("Wait", Demo.saved["wait"], max_length=20)
        note = panels.box("Note", long=True, required=False)
        boxes, save = [wait, note], self.set_wait
        return [
            panels.Setting(
                "Role",
                "<@&70>",
                self.role_select(self.set("role"), placeholder="Select the role"),
            ),
            panels.Setting(
                "Wait",
                Demo.saved["wait"],
                self.form("Change Wait", "Wait", boxes, save, hint="How long to wait."),
            ),
            panels.Setting("Reset", "Never", self.button("Reset", self.add, DANGER)),
            panels.Setting(
                "Count", Demo.saved["count"], self.button("Add One", self.add)
            ),
            panels.Note("Counts are kept for a day."),
            panels.Heading("Roles"),
            panels.Setting("", "<@&70> twice\n<@&71> once"),
            panels.Setting(
                "Mode",
                "Calm",
                [
                    self.choice(self.set("mode"), {"a": "Calm"}, placeholder="Mode"),
                    self.button("Open", self.enter),
                ],
            ),
        ]

    def tabs(self):
        if self.inside:
            return [self.back(self.leave)]
        return [
            self.tab("General", self.add, True),
            self.tab("Roles", self.add, emoji=YES),
            self.tab("Logs", self.add),
        ]

    async def enter(self, interaction):
        self.inside = True

    async def leave(self, interaction):
        self.inside = False


DANGER = discord.ButtonStyle.danger


async def laid(on=True):
    """Opens a Laid panel for Amy."""
    if on:
        await Demo(press()).turn_on(press())
    return await Laid.open(press())


async def test_the_layout_goes_title_state_intro_settings_controls_divider_tabs():
    panel = await laid()
    assert lines(panel) == [
        "## 🧪 Demos",
        f"{YES} **On** in <#30>",
        f"[{NO} Turn Off]",
        "A demo of every control.",
        "-----",
        "**Role:** <@&70>",
        "**Wait:** 5m",
        "**Reset:** Never",
        "**Count:** 0",
        "*Counts are kept for a day.*",
        "<Select the role>",
        "[Change Wait]",
        "[Add One]",
        "[Reset]",
        "### Roles",
        "<@&70> twice",
        "<@&71> once",
        "**Mode:** Calm",
        "<Mode>",
        "[Open]",
        "=====",
        "[General]",
        f"[{YES} Roles]",
        "[Logs]",
    ]
    frame = panel.to_components()[0]
    kinds = [one["type"] for one in frame["components"]]
    assert kinds == [9, 10, 14, 10, 1, 1, 10, 1, 1, 14, 1]
    assert frame["components"][0]["accessory"]["label"] == "Turn Off"
    assert [
        len(one["components"]) for one in frame["components"] if one["type"] == 1
    ] == [
        1,
        3,
        1,
        1,
        3,
    ]
    thin, divider = (one for one in frame["components"] if one["type"] == 14)
    assert (thin["spacing"], thin["divider"]) == (1, True)
    assert (divider["spacing"], divider["divider"]) == (2, True)
    tabs = frame["components"][-1]["components"]
    assert [one["style"] for one in tabs] == [1, 2, 2]
    assert control(panel, "Reset").style is DANGER
    assert panel.children[0].accent_colour == discord.Color.green()


async def test_a_tab_and_back_redraw_the_same_message_with_back_alone_at_the_bottom():
    panel = await laid()
    await use(panel, control(panel, "Open"), it := press())
    assert edits(it) == 1 and it.followup.send.await_count == 0
    assert lines(panel) == [
        "## 🧪 Demos",
        "A demo of every control.",
        "-----",
        "**Count:** 0",
        "=====",
        "[↩️ Back]",
    ]
    assert control(panel, "Back").style is discord.ButtonStyle.secondary
    await use(panel, control(panel, "Back"), press())
    assert lines(panel)[-4:] == ["=====", "[General]", f"[{YES} Roles]", "[Logs]"]
    await use(panel, control(panel, "Roles"), it := press())
    assert Demo.saved["count"] == 1 and "**Count:** 1" in lines(panel)


async def test_a_system_that_is_off_with_nothing_to_show_says_how_to_start():
    panel = await laid(on=False)
    assert lines(panel) == [
        "## 🧪 Demos",
        f"{NO} **Off** in <#30>",
        f"[{YES} Turn On]",
        "A demo of every control.",
        "Press **Turn On** to set it up.",
        "=====",
        "[General]",
        f"[{YES} Roles]",
        "[Logs]",
    ]
    assert control(panel, "Turn On").style is discord.ButtonStyle.success
    assert panel.children[0].accent_colour == discord.Color.light_gray()
    await use(panel, control(panel, "Turn On"), press())
    assert lines(panel)[1:3] == [f"{YES} **On** in <#30>", f"[{NO} Turn Off]"]
    assert "Press **Turn On** to set it up." not in lines(panel)


async def test_a_form_with_a_hint_explains_the_setting_under_its_first_box():
    panel = await laid()
    for _ in range(2):  # the same boxes open a second form after the first was closed
        await use(panel, control(panel, "Change Wait"), it := press())
        form = it.response.send_modal.await_args.args[0]
        sent = form.to_components()
        assert [
            (one["type"], one["label"], one.get("description")) for one in sent
        ] == [
            (18, "Wait", "How long to wait."),
            (18, "Note", None),
        ]
        assert [one["component"]["label"] for one in sent] == [None, None]
        assert sent[0]["component"]["value"] == "5m"
    await typed(form, "10m", "hello").on_submit(press())
    assert (Demo.saved["wait"], Demo.saved["note"]) == ("10m", "hello")
    assert "**Wait:** 10m" in lines(panel)
    long = panels.Form(panel, "Wait", [panels.box("Wait")], None, "x" * 150)
    assert len(long.children[0].description) == 100


async def test_the_layout_expires_under_everything_with_every_control_disabled():
    panel = await laid()
    panel.retire()
    panel.draw()
    assert lines(panel)[-4:] == [
        "=====",
        "[General]",
        f"[{YES} Roles]",
        "[Logs]",
    ]
    assert all(one.disabled for one in controls(panel))


async def test_a_link_button_stays_usable_once_the_panel_expired():
    class Linked(Laid):
        def settings(self):
            link = discord.ui.Button(label="Guide", url="https://example.com")
            return [panels.Setting("Guide", "On the web", link)]

    panel = await Linked.open(press())
    panel.retire()
    panel.draw()
    off = {one.label: one.disabled for one in controls(panel) if one.label}
    assert off.pop("Guide") is False and all(off.values())


class Crowded(Laid):
    """A panel with as many settings as `count`, each with a select and a value as long as is shown, in five groups under five tabs."""

    count = 10

    def settings(self):
        rows = []
        for at in range(self.count):
            if at % 2 == 0:
                rows.append(panels.Heading("G" * 30))
            pick = self.role_select(self.set("role"), placeholder="p" * 150)
            rows += [panels.Setting("N" * 25, "v" * 2000, pick)]
            rows += [panels.Note("n" * 30)] if at % 2 else []
        return rows

    def tabs(self):
        return [self.tab("T" * 80, self.add, at == 0, YES) for at in range(5)]


def weighed(panel) -> tuple:
    """Gives a drawn panel's components and characters of text as Discord counts them, after checking Discord takes it."""
    sent = panel.to_components()
    wire.check({"components": sent, "flags": wire.V2})
    parts = wire.flat(sent)
    return len(parts), sum(len(one.get("content", "")) for one in parts)


@pytest.mark.parametrize("count, pages", [(10, 1), (11, 2), (24, 3)])
async def test_the_fullest_layout_fits_one_message_also_once_expired(
    monkeypatch, count, pages
):
    Demo.saved = {"count": 0}
    monkeypatch.setattr(Crowded, "count", count)
    panel = await Crowded.open(press())
    assert panel.pages == pages
    sizes = [weighed(panel)]
    while panel.page < pages - 1:
        await use(panel, control(panel, panels.NEXT_EMOJI), press())
        sizes.append(weighed(panel))
    shown = lines(panel)
    assert (
        shown.count("*" + "n" * 30 + "*")
        == len([one for one in shown if one.startswith("**N")]) // 2
        or count % 2
    )
    panel.retire()
    panel.draw()
    sizes.append(weighed(panel))
    assert all(parts <= 40 and text <= 4000 for parts, text in sizes)
    assert max(sizes) == {10: (38, 3732), 11: (39, 3001), 24: (39, 3001)}[count]


async def test_headings_and_notes_stay_with_their_settings_across_pages(monkeypatch):
    Demo.saved = {"count": 0}
    monkeypatch.setattr(Crowded, "count", 11)
    panel = await Crowded.open(press())
    first = lines(panel)
    assert sum(one.startswith("**N") for one in first) == 8
    assert (
        first.count("### " + "G" * 30) == 4 and first.count("*" + "n" * 30 + "*") == 4
    )
    await use(panel, control(panel, panels.NEXT_EMOJI), press())
    second = lines(panel)
    assert sum(one.startswith("**N") for one in second) == 3
    assert (
        second.count("### " + "G" * 30) == 2 and second.count("*" + "n" * 30 + "*") == 1
    )
    assert second[-11:-6] == [
        f"[{panels.FIRST_EMOJI} None]",
        f"[{panels.PREVIOUS_EMOJI} None]",
        "[2 / 2]",
        f"[{panels.NEXT_EMOJI} None]",
        f"[{panels.LAST_EMOJI} None]",
    ]
    marks = [
        one
        for one in controls(panel)
        if str(getattr(one, "emoji", "")) == panels.FIRST_EMOJI
    ]
    assert not marks[0].disabled and marks[0].style is discord.ButtonStyle.secondary
    await use(panel, marks[0], press())
    assert panel.page == 0 and control(panel, panels.PREVIOUS_EMOJI).disabled


def test_buttons_fill_rows_of_five_and_selects_keep_their_place():
    def button(style=discord.ButtonStyle.secondary):
        return Button(label="x", style=style)

    red, menu = button(DANGER), Select(options=[discord.SelectOption(label="a")])
    plain = [button() for _ in range(6)]
    rows = panels.packed([red, *plain[:5], menu, plain[5]])
    assert [row.children for row in rows] == [plain[:5], [red], [menu], [plain[5]]]
    assert panels.packed([]) == []


async def test_the_file_loads_as_an_extension():
    assert await panels.setup(None) is None


def example():
    """Gives the worked example of docs/panels.md as a module."""
    with open("docs/panels.md") as guide:
        code = re.search(r"```python\n(\"\"\"Check-ins.*?)```", guide.read(), re.S)[1]
    module = types.ModuleType("check_in")
    exec(compile(code, "docs/panels.md", "exec"), module.__dict__)
    return module


async def test_the_example_in_the_guide_works_from_command_to_turn_off(monkeypatch):
    module = example()
    bot = MagicMock(add_cog=AsyncMock())
    await module.setup(bot)
    cog = bot.add_cog.await_args.args[0]
    assert (
        cog.settings.name == "settings" and type(cog).__cog_group_name__ == "check-in"
    )
    command = press()
    await cog.settings.callback(cog, command)
    panel = command.followup.send.await_args.kwargs["view"]
    assert lines(panel) == [
        "## 📍 Check-Ins",
        f"{NO} **Off**",
        f"[{YES} Turn On]",
        "Members press a button on the check-in message and get a role for a while.",
        "Press **Turn On** to set it up.",
    ]
    assert panel.apology == fischl.WENT_WRONG

    await use(panel, control(panel, "Turn On"), press())
    assert lines(panel)[1:3] + lines(panel)[4:] == [
        f"{YES} **On**",
        f"[{NO} Turn Off]",
        "-----",
        "**Channel:** Not set",
        "**Role:** Not set",
        "**Keep Role For:** 1 day",
        "**Message:** Opens with a preview",
        "<Select the check-in channel>",
        "<Select the check-in role>",
        "[Change Time]",
        "[Edit Message]",
    ]

    it, select = press(), control(panel, "Select the check-in channel")
    channel = it.guild.get_channel_or_thread.return_value = text_channel(id=30)
    channel.permissions_for.return_value = discord.Permissions.all()
    select._values = [SimpleNamespace(id=30)]
    await use(panel, select, it)
    assert "**Channel:** <#30>" in lines(panel)

    it, select = press(), control(panel, "Select the check-in role")
    role = it.guild.get_role.return_value = server_role(it, id=70, managed=True)
    role.is_default.return_value = False
    panel.guild = it.guild
    select._values = [SimpleNamespace(id=70)]
    await use(panel, select, it)
    assert it.followup.send.await_args.args[0].endswith("Pick another role.")
    assert "**Role:** Not set" in lines(panel)
    role.managed = False
    role.__ge__ = lambda self, other: False
    it, select = press(guild=it.guild), control(panel, "Select the check-in role")
    panel.guild = it.guild
    select._values = [SimpleNamespace(id=70)]
    await use(panel, select, it)
    assert "**Role:** <@&70>" in lines(panel)

    for text, said, shown in (
        ("soon", "I can't read `soon` as a length of time", "1 day"),
        ("30s", "That is too short. The shortest I can take is 1 minute.", "1 day"),
        ("2y", "That is too long. The longest I can take is 1 year.", "1 day"),
        ("36h", None, "1 day and 12 hours"),
    ):
        await use(panel, control(panel, "Change Time"), it := press())
        form = it.response.send_modal.await_args.args[0]
        assert form.boxes[0].default == "1d"
        assert (form.children[0].text, form.children[0].description) == (
            "Keep Role For",
            "How long a member keeps the role, such as 12h or 2d.",
        )
        sent = press()
        await typed(form, text).on_submit(sent)
        if said:
            assert said in sent.followup.send.await_args.args[0]
        else:
            sent.followup.send.assert_not_awaited()
        assert f"**Keep Role For:** {shown}" in lines(panel)

    panel.guild.name = "Tavern"
    await use(panel, control(panel, "Edit Message"), it := press())
    designer = it.followup.send.await_args.kwargs
    assert designer["ephemeral"] is True
    note = designer["embeds"][-1]
    assert note.title == "Check-In Message"
    assert "`{server}` is the server's name" in note.description
    screen = designer["view"]
    assert [i.label for i in screen.children if isinstance(i, Button)] == [
        "Edit Text",
        "Edit Images",
        "Save",
        "Cancel",
    ]
    await use(screen, control(screen, "Edit Text"), it := press())
    form = it.response.send_modal.await_args.args[0]
    sent = press()
    await typed(form, "Hi from {server}, get {role}", "", "").on_submit(sent)
    assert sent.response.edit_message.await_args.kwargs["content"] == (
        "Hi from Tavern, get <@&70>"
    )
    await use(screen, control(screen, "Save"), it := press())
    it.delete_original_response.assert_awaited_once_with()
    assert module.SAVED[GUILD]["message"]["message_content"] == (
        "Hi from {server}, get {role}"
    )

    answer = press()
    monkeypatch.setattr(panels, "confirm", AsyncMock(return_value=answer))
    await use(panel, control(panel, "Turn Off"), it := press())
    question = panels.confirm.await_args.args[1]
    assert question.startswith("Turn off check-ins? This deletes this server's")
    assert module.SAVED == {} and lines(panel)[1] == f"{NO} **Off**"
    answer.edit_original_response.assert_awaited_once_with(
        content=f"{YES} Check-Ins turned off.", view=None
    )


async def test_a_handler_ending_while_the_refusal_is_sent_does_not_answer_twice():
    """Review A round 3: the check read `busy` twice, so a press refused as the handler ended was also run."""
    panel, _ = await opened()
    panel.running = 1
    second = press()

    async def ends(*_, **__):
        panel.running = 0

    second.response.send_message = AsyncMock(side_effect=ends)
    assert await panel.interaction_check(second) is False
    second.response.send_message.assert_awaited_once_with(
        panels.STILL_WORKING, ephemeral=True
    )


def pager(panel) -> list:
    """Gives the five page buttons of a panel."""
    return control(panel, panels.PREVIOUS_EMOJI).parent.children


async def test_the_page_buttons_carry_fischls_emotes_on_every_bot(monkeypatch):
    Demo.saved = {"count": 0}
    monkeypatch.setattr(Crowded, "count", 11)
    panel = await Crowded.open(press())
    panel._state = SimpleNamespace(get_emoji=lambda emote: None)
    panel.draw()
    row = pager(panel)
    assert [str(one.emoji) for one in row if one.emoji] == [
        panels.FIRST_EMOJI,
        panels.PREVIOUS_EMOJI,
        panels.NEXT_EMOJI,
        panels.LAST_EMOJI,
    ]
    assert [one.label for one in row] == [
        None,
        None,
        "1 / 2",
        None,
        None,
    ]
    assert all(one.style is discord.ButtonStyle.secondary for one in row)
    await use(panel, control(panel, panels.NEXT_EMOJI), press())
    assert panel.page == 1 and control(panel, panels.NEXT_EMOJI).disabled
    panels.switch_off(panel)
    assert all(one.disabled for one in controls(panel))


async def test_a_second_press_while_an_inner_panel_opens_is_held(monkeypatch):
    panel, it = await opened()
    gate, made = asyncio.Event(), []

    async def slow(self):
        made.append(self)
        await gate.wait()
        self.on = True

    monkeypatch.setattr(Inner, "load", slow)
    first, second = press(), press()
    opening = asyncio.create_task(panel.enter(Inner, first))
    await asyncio.sleep(0)
    assert panel.busy and not await panel.interaction_check(second)
    second.response.send_message.assert_awaited_once_with(
        panels.STILL_WORKING, ephemeral=True
    )
    gate.set()
    await opening
    assert len(made) == 1 and not panel.busy
    assert first.edit_original_response.await_args.kwargs == {"view": made[0]}
    assert edits(second) == 0


async def test_a_failed_opening_lets_the_panel_be_used_again(monkeypatch):
    panel, it = await opened()
    monkeypatch.setattr(Inner, "load", AsyncMock(side_effect=ValueError))
    with pytest.raises(ValueError):
        await panel.enter(Inner, press())
    assert not panel.busy and not panel._timer.done()


async def test_a_second_press_on_back_does_nothing_more(monkeypatch):
    panel, it = await opened()
    inside = press()
    await panel.enter(Inner, inside)
    child = inside.edit_original_response.await_args.kwargs["view"]
    gate, loads = asyncio.Event(), []
    read = Demo.load

    async def slow(self):
        loads.append(self)
        await gate.wait()
        await read(self)

    monkeypatch.setattr(Demo, "load", slow)
    first, second, third = press(), press(), press()
    leaving = asyncio.create_task(child.leave(first))
    await asyncio.sleep(0)
    assert child.busy and not await child.interaction_check(second)
    await child.leave(second)
    gate.set()
    await leaving
    await child.leave(third)
    assert loads == [panel] and not child.busy
    assert edits(first) == 1 and edits(second) == edits(third) == 0
    assert not panel.expired and not panel._timer.done()


async def test_an_upload_form_hands_each_field_its_file_or_none_to_the_handler():
    panel, _ = await opened()
    got = []

    async def keep(interaction, *files):
        got.append(files)

    fields = [panels.file("Picture", "A PNG"), panels.file("GIF", required=False)]
    button = panel.form("Upload", "Files", fields, keep)
    it = press()
    await button.callback(it)
    it.response.defer.assert_not_awaited()
    form = it.response.send_modal.await_args.args[0]
    parts = form.to_components()
    assert form.title == "Files" and len(parts) == 2 <= 5
    assert [(one["type"], one["label"], one.get("description")) for one in parts] == [
        (18, "Picture", "A PNG"),
        (18, "GIF", None),
    ]
    assert [
        (f["type"], f["required"], f["min_values"], f["max_values"])
        for f in (one["component"] for one in parts)
    ] == [(19, True, 1, 1), (19, False, 0, 1)]
    fields[0].component._values = ["a.png"]
    sent = press()
    await form.on_submit(sent)
    sent.response.defer.assert_awaited_once()
    assert got == [("a.png", None)] and edits(sent) == 1


async def test_an_upload_form_that_fails_apologizes():
    panel, _ = await opened()

    async def broken(interaction, *files):
        raise RuntimeError("no")

    it = press()
    await panel.form("Upload", "Files", [panels.file("File")], broken).callback(it)
    form = it.response.send_modal.await_args.args[0]
    sent = press()
    try:
        await form.on_submit(sent)
    except RuntimeError as error:
        await form.on_error(sent, error)
    sent.followup.send.assert_awaited_once_with(panel.apology, ephemeral=True)
