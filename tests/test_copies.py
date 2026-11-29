"""Private copies under shared/Utility/copies.py: a public button that gives each presser their own working copy."""

import asyncio
import re
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord.ui import Button, Container, LayoutView, TextDisplay, View

from shared.Utility import copies, replies
from shared.Utility.replies import NO
from tests.pressing import lost, press

EXPIRED = f"{NO} This has expired. Press the button again for a new one."


def menu() -> View:
    """A copy's controls: one button and one link."""
    view = View()
    view.add_item(Button(label="Next"))
    view.add_item(Button(label="Site", url="https://x"))
    return view


def bot_with(make=None):
    """A bot, with a maker for the copy called help when one is given."""
    bot = MagicMock()
    if make:
        copies.offer(bot, "help", make)
    return bot


def copy_press(name="help", **changes):
    """A press on the copy button called `name`."""
    it = press(**changes)
    it.type = discord.InteractionType.component
    it.data = {"custom_id": f"copy:{name}", "component_type": 2}
    return it


async def pressed(make, shows="Page 1"):
    """Presses the Get My Own button for the copy called help; gives the interaction. The copy shows `shows` when it expires."""
    it = copy_press(client=bot_with(make))
    it.followup.send.return_value.id = 77
    it.followup.fetch_message = AsyncMock(return_value=MagicMock(content=shows))
    await copies.answer(it)
    return it


async def test_the_button_carries_the_copys_name_in_its_id():
    made = copies.button("help")
    assert (made.label, made.custom_id) == ("Get My Own", "copy:help")
    assert made.style is discord.ButtonStyle.secondary and made.is_persistent()
    other = copies.button("co-op_1", "Open Mine", style=discord.ButtonStyle.primary)
    assert (other.label, other.custom_id) == ("Open Mine", "copy:co-op_1")
    assert other.style is discord.ButtonStyle.primary
    public = View(timeout=None)
    public.add_item(made)
    assert public.is_persistent() and public.children == [made]
    assert public.to_components()[0]["components"][0]["custom_id"] == "copy:help"


async def test_no_view_listens_for_the_button_so_none_can_end_it_or_refuse_it():
    made = copies.button("help")
    assert not made.is_dispatchable()
    alone = View()
    alone.add_item(made)
    assert not alone.is_dispatchable()
    owned = View()
    owned.interaction_check = AsyncMock(return_value=False)
    owned.add_item(Button(label="Next", custom_id="next"))
    owned.add_item(copies.button("help"))
    store = discord.ui.view.ViewStore(MagicMock())
    store.add_view(owned, 1)
    assert list(store._views[1]) == [(2, "next")] and not store._dynamic_items


async def test_the_bot_answers_copy_buttons_itself_and_nothing_else():
    bot = MagicMock()
    await copies.setup(bot)
    bot.add_listener.assert_called_once_with(copies.answer, "on_interaction")
    bot.add_dynamic_items.assert_not_called()
    make = AsyncMock(return_value={"content": "x"})
    for other in ("copy:", "copyhelp", "copy:a b", "xcopy:help", "next"):
        it = copy_press(client=bot_with(make))
        it.data["custom_id"] = other
        await copies.answer(it)
    command = copy_press(client=bot_with(make))
    command.type = discord.InteractionType.application_command
    await copies.answer(command)
    modal = copy_press(client=bot_with(make))
    modal.type = discord.InteractionType.modal_submit
    await copies.answer(modal)
    make.assert_not_awaited()
    command.response.defer.assert_not_awaited()


async def test_makers_are_kept_on_the_bot_so_every_file_sees_them():
    bot, other = bot_with(), bot_with()
    make = AsyncMock()
    copies.offer(bot, "help", make)
    assert (
        bot.private_copies == {"help": make}
        and copies.makers(bot) is bot.private_copies
    )
    assert copies.makers(other) == {}


async def test_the_presser_gets_their_own_private_copy():
    view = menu()
    make = AsyncMock(return_value={"content": "Page 1", "view": view})
    it = await pressed(make)
    make.assert_awaited_once_with(it)
    it.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
    it.followup.send.assert_awaited_once_with(
        content="Page 1", view=view, ephemeral=True, wait=True
    )
    view.copy_timer.cancel()


async def test_a_copy_can_be_sent_from_any_handler():
    it = press()
    embed = discord.Embed(title="Yours")
    await copies.send(it, embed=embed)
    it.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
    it.followup.send.assert_awaited_once_with(embed=embed, ephemeral=True, wait=True)
    answered = press()
    await answered.response.defer()
    await copies.send(answered, content="hi")
    answered.response.defer.assert_awaited_once_with()
    answered.followup.send.assert_awaited_once_with(
        content="hi", ephemeral=True, wait=True
    )


async def test_a_copy_expires_by_disabling_its_controls_and_saying_so(monkeypatch):
    monkeypatch.setattr(copies, "LIFETIME", 0)
    view = menu()
    it = await pressed(AsyncMock(return_value={"content": "Page 1", "view": view}))
    await asyncio.sleep(0.01)
    it.followup.send.return_value.edit.assert_awaited_once_with(
        content=f"Page 1\n\n{EXPIRED}", view=view
    )
    it.followup.fetch_message.assert_awaited_once_with(77)
    assert view.is_finished() and all(item.disabled for item in view.children)
    view = menu()
    it = await pressed(
        AsyncMock(return_value={"embed": discord.Embed(), "view": view}), shows=""
    )
    await asyncio.sleep(0.01)
    it.followup.send.return_value.edit.assert_awaited_once_with(
        content=EXPIRED, view=view
    )


async def test_expiry_keeps_the_text_the_copy_shows_by_then(monkeypatch):
    monkeypatch.setattr(copies, "LIFETIME", 0)
    view = menu()
    make = AsyncMock(return_value={"content": "Page 1", "view": view})
    it = await pressed(make, shows="Page 2")
    await asyncio.sleep(0.01)
    it.followup.send.return_value.edit.assert_awaited_once_with(
        content=f"Page 2\n\n{EXPIRED}", view=view
    )


async def test_expiry_leaves_a_text_alone_that_has_no_room_for_the_note(monkeypatch):
    monkeypatch.setattr(copies, "LIFETIME", 0)
    view = menu()
    make = AsyncMock(return_value={"content": "x", "view": view})
    it = await pressed(make, shows="x" * 1990)
    await asyncio.sleep(0.01)
    it.followup.send.return_value.edit.assert_awaited_once_with(view=view)
    assert all(item.disabled for item in view.children)


async def test_a_full_components_v2_copy_is_still_disabled_when_it_expires(monkeypatch):
    monkeypatch.setattr(copies, "LIFETIME", 0)
    view = LayoutView()
    for _ in range(3):
        view.add_item(Container(*(TextDisplay("x") for _ in range(9))))
    row = discord.ui.ActionRow(Button(label="Next"))
    view.add_item(Container(*(TextDisplay("x") for _ in range(7)), row))
    assert len(list(view.walk_children())) == 40
    it = await pressed(AsyncMock(return_value={"view": view}))
    await asyncio.sleep(0.01)
    it.followup.send.return_value.edit.assert_awaited_once_with(view=view)
    assert row.children[0].disabled and len(list(view.walk_children())) == 40


async def test_a_components_v2_copy_says_it_expired_in_its_own_layout(monkeypatch):
    monkeypatch.setattr(copies, "LIFETIME", 0)
    view = LayoutView()
    view.add_item(Container(TextDisplay("Yours")))
    it = await pressed(AsyncMock(return_value={"view": view}))
    await asyncio.sleep(0.01)
    it.followup.send.return_value.edit.assert_awaited_once_with(view=view)
    assert view.children[-1].content == EXPIRED and view.is_finished()


async def test_expiry_survives_a_copy_that_was_dismissed(monkeypatch):
    monkeypatch.setattr(copies, "LIFETIME", 0)
    view = menu()
    it = copy_press(client=bot_with(AsyncMock(return_value={"view": view})))
    it.followup.fetch_message = AsyncMock(side_effect=lost())
    await copies.answer(it)
    await asyncio.sleep(0.01)
    assert view.copy_timer.exception() is None and view.is_finished()
    it.followup.send.return_value.edit.assert_not_awaited()


async def test_a_button_whose_copy_is_no_longer_offered_says_so():
    it = copy_press(client=bot_with())
    await copies.answer(it)
    it.response.send_message.assert_awaited_once_with(
        f"{NO} This button no longer works. Run the command again.", ephemeral=True
    )
    it.response.defer.assert_not_awaited()


async def test_a_copy_that_cannot_be_made_gets_the_apology_and_is_logged(caplog):
    it = await pressed(AsyncMock(side_effect=RuntimeError("secret detail")))
    it.followup.send.assert_awaited_once_with(replies.WENT_WRONG, ephemeral=True)
    assert "The help copy failed" in caplog.text and "secret detail" in caplog.text
    it = copy_press(client=bot_with(AsyncMock(return_value={})))
    it.followup.send.side_effect = lost()
    await copies.answer(it)
    assert it.followup.send.await_count == 2


def test_the_expiry_note_follows_the_stock_one():
    assert re.match(rf"{NO} This has expired\. ", copies.EXPIRED_COPY)
    assert replies.EXPIRED.startswith(f"{NO} This has expired. ")
