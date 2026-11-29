"""The settings panel base under shared/Utility/panels.py, and the worked example in docs/panels.md."""

import asyncio
import re
import types
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord.ui import Button, ChannelSelect, RoleSelect, Select, TextDisplay

from shared.Utility import panels, replies
from shared.Utility.replies import EXPIRED, NO, NOT_YOURS, YES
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
        "## Demos\nA demo of every control.",
        "**Status**\nTurned off",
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
        "## Demos\nA demo of every control.",
        "**Status**\nTurned on",
        "**Role**\n<@&70>",
        "**Ping**\nNone",
        "**Channel**\n<#30>",
        "**Wait**\n5m",
        "**Mode**\na",
        "**Count**\n0",
        "**Break**\nFails",
        "**Plain**\nNo control",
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
    assert sent[2]["accessory"]["label"] == "Turn Off"
    assert sent[4]["components"][0]["default_values"] == [{"id": 70, "type": "role"}]
    assert [o["default"] for o in sent[11]["components"][0]["options"]] == [True, False]


async def test_turn_on_acknowledges_first_then_redraws_the_panel():
    panel, opening = await opened(on=False)
    it = press()
    await use(panel, control(panel, "Turn On"), it)
    it.response.defer.assert_awaited_once_with()
    it.edit_original_response.assert_awaited_once_with(view=panel)
    opening.followup.send.return_value.edit.assert_not_awaited()
    assert "**Status**\nTurned on" in texts(panel) and "**Count**\n0" in texts(panel)
    it.response.send_message.assert_not_awaited()
    it.followup.send.assert_not_awaited()


async def test_a_button_runs_its_handler_after_the_press_was_acknowledged():
    panel, _ = await opened()
    it = press()
    await use(panel, control(panel, "Add One"), it)
    assert Demo.saved["count"] == 1 and "**Count**\n1" in texts(panel)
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
    assert "**Wait**\n10m" in texts(panel)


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
    assert Demo.saved == {} and texts(panel)[1] == "**Status**\nTurned off"
    assert edits(it) == 1


async def test_backing_out_of_turn_off_changes_nothing(asked):
    panel, _ = await opened()
    asked.press = None
    it = press()
    await use(panel, control(panel, "Turn Off"), it)
    assert Demo.saved["role"] == 70 and texts(panel)[1] == "**Status**\nTurned on"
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
    edit = it.followup.send.return_value.edit
    await asyncio.sleep(0.01)
    edit.assert_awaited_once_with(view=panel)
    assert panel.expired and panel.is_finished()
    assert texts(panel)[-1] == EXPIRED
    assert len(controls(panel)) == 8 and all(i.disabled for i in controls(panel))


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
    assert "**Wait**\n1h" in texts(fresh)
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
    assert "**Count**\n41" in texts(panel)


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


def room(panel):
    """Gives the panel's number of components and of text characters."""
    return len(list(panel.walk_children())), sum(len(text) for text in texts(panel))


async def test_a_long_value_is_cut_so_the_panel_always_fits_one_message(monkeypatch):
    Demo.saved = {"on": True}
    monkeypatch.setattr(Wide, "value", "d" * 2000)
    panel = await Wide.open(press())
    assert texts(panel)[2] == f"**Role**\n{'d' * 299}…"
    assert room(panel)[1] <= 4000 - len(EXPIRED)
    panel.retire()
    panel.draw()
    assert room(panel) == (38, room(panel)[1]) and room(panel)[1] <= 4000


@pytest.mark.parametrize("count, pages, shown", [(10, 1, 10), (11, 2, 8), (17, 3, 8)])
async def test_more_settings_than_fit_are_paged(monkeypatch, count, pages, shown):
    Demo.saved = {"count": 0}
    monkeypatch.setattr(Wide, "count", count)
    panel = await Wide.open(it := press())
    assert panel.pages == pages and len(texts(panel)) == 2 + shown
    assert room(panel)[0] <= 38
    if pages == 1:
        with pytest.raises(AssertionError):
            control(panel, "Next")
        return
    assert control(panel, "Previous").disabled and not control(panel, "Next").disabled
    assert control(panel, f"Page 1 of {pages}").disabled
    for _ in range(pages - 1):
        await use(panel, control(panel, "Next"), press())
    assert panel.page == pages - 1 and control(panel, "Next").disabled
    assert len(texts(panel)) == 2 + count - 8 * (pages - 1)
    monkeypatch.setattr(Wide, "count", 9)
    await use(panel, control(panel, "Flip"), press())
    assert (panel.page, panel.pages, len(texts(panel))) == (
        2 if pages == 3 else 1,
        1,
        11,
    )
    monkeypatch.setattr(Wide, "count", 12)
    await panel.refresh()
    assert (panel.page, panel.pages) == (1, 2)
    await use(panel, control(panel, "Previous"), press())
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
        "Wide has 38 components and 5179 characters; Discord takes 40 and 4000."
        " Show fewer or shorter settings, or move some to a second panel"
        " (docs/panels.md)."
    )
    it.followup.send.assert_not_awaited()

    class Tall(Wide):
        """A full panel to which a subclass adds three lines of its own on every draw."""

        def draw(self):
            super().draw()
            for _ in range(3):
                self.children[0].add_item(TextDisplay("x"))
            self.measure()

    monkeypatch.setattr(Wide, "name", "Role")
    with pytest.raises(ValueError, match="Tall has 41 components"):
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
    assert (
        panels.cut("x" * 41, 40) == "x" * 39 + "…"
        and panels.cut("x" * 40, 40) == "x" * 40
    )
    assert panels.cut("x" * 30 + "<@&123456789>", 40) == "x" * 30 + "…"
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
    assert texts(panel) == [
        "## Check-Ins\nMembers press a button on the check-in message and get a role"
        " for a while.",
        "**Status**\nTurned off",
    ]
    assert panel.apology == fischl.WENT_WRONG

    await use(panel, control(panel, "Turn On"), press())
    assert texts(panel)[2:] == [
        "**Channel**\nNot set",
        "**Role**\nNot set",
        "**Keep Role For**\n1 day",
        "**Message**\nOpens with a preview.",
    ]

    it, select = press(), control(panel, "Select a channel")
    channel = it.guild.get_channel_or_thread.return_value = text_channel(id=30)
    channel.permissions_for.return_value = discord.Permissions.all()
    select._values = [SimpleNamespace(id=30)]
    await use(panel, select, it)
    assert "**Channel**\n<#30>" in texts(panel)

    it, select = press(), control(panel, "Select a role")
    role = it.guild.get_role.return_value = server_role(it, id=70, managed=True)
    role.is_default.return_value = False
    panel.guild = it.guild
    select._values = [SimpleNamespace(id=70)]
    await use(panel, select, it)
    assert it.followup.send.await_args.args[0].endswith("Pick another role.")
    assert "**Role**\nNot set" in texts(panel)
    role.managed = False
    role.__ge__ = lambda self, other: False
    it, select = press(guild=it.guild), control(panel, "Select a role")
    panel.guild = it.guild
    select._values = [SimpleNamespace(id=70)]
    await use(panel, select, it)
    assert "**Role**\n<@&70>" in texts(panel)

    for text, said, shown in (
        ("soon", "I can't read `soon` as a length of time", "1 day"),
        ("30s", "That is too short. The shortest I can take is 1 minute.", "1 day"),
        ("2y", "That is too long. The longest I can take is 1 year.", "1 day"),
        ("36h", None, "1 day and 12 hours"),
    ):
        await use(panel, control(panel, "Change Time"), it := press())
        form = it.response.send_modal.await_args.args[0]
        assert form.children[0].default == "1d"
        sent = press()
        await typed(form, text).on_submit(sent)
        if said:
            assert said in sent.followup.send.await_args.args[0]
        else:
            sent.followup.send.assert_not_awaited()
        assert f"**Keep Role For**\n{shown}" in texts(panel)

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
    assert module.SAVED == {} and texts(panel)[1] == "**Status**\nTurned off"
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
