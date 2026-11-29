from unittest.mock import AsyncMock, MagicMock

import discord

from shared.Utility import panels
from utils.pagination import BasePaginationView


def pages(count=2):
    return [discord.Embed(title=str(number)) for number in range(count)]


async def timed_out(message):
    view = BasePaginationView(pages())
    view.message = message
    await view.on_timeout()
    assert [child.custom_id for child in view.children] == [
        "super_prev",
        "prev",
        "here",
        "next",
        "super_next",
    ]
    assert all(child.disabled for child in view.children)
    return view


async def test_timeout_edits_a_plain_message():
    message = MagicMock(edit=AsyncMock())
    view = await timed_out(message)
    message.edit.assert_awaited_once_with(view=view)


async def test_timeout_edits_the_message_behind_an_interaction_edit():
    message = MagicMock(edit=AsyncMock())
    response = MagicMock(spec=discord.InteractionCallbackResponse, resource=message)
    view = await timed_out(response)
    message.edit.assert_awaited_once_with(view=view)


async def test_timeout_with_no_message_or_a_deleted_one():
    await timed_out(None)
    await timed_out(MagicMock(spec=discord.InteractionCallbackResponse, resource=None))
    gone = discord.NotFound(MagicMock(status=404), "gone")
    await timed_out(MagicMock(edit=AsyncMock(side_effect=gone)))


def shown(view):
    """Gives the pager as the member sees it: each label, and whether it can be pressed."""
    return [(child.label, child.disabled) for child in view.children]


def row(page, first, last):
    """Gives the five buttons on a page of three, with the ends turned off as told."""
    return [
        (None, first),
        (None, first),
        (f"{page} / 3", False),
        (None, last),
        (None, last),
    ]


async def test_the_pager_is_the_shared_five_and_stops_at_either_end():
    embeds = pages(3)
    embeds[1].set_footer(text="Mondstadt")
    view = BasePaginationView(embeds)
    assert [str(child.emoji) for child in view.children] == [
        panels.FIRST_EMOJI,
        panels.PREVIOUS_EMOJI,
        "None",
        panels.NEXT_EMOJI,
        panels.LAST_EMOJI,
    ]
    assert shown(view) == row(1, True, False)
    press = MagicMock()
    press.response.edit_message = AsyncMock()
    await view.next_button.callback(press)
    sent = press.response.edit_message.call_args.kwargs
    assert sent["embed"] is embeds[1] and sent["embed"].footer.text == "Mondstadt"
    assert sent["view"] is view
    assert shown(view) == row(2, False, False)
    assert await view.interaction_check(press) and view.message is press.message
    await view.super_next_button.callback(press)
    assert shown(view) == row(3, False, True)
    await view.prev_button.callback(press)
    assert press.response.edit_message.call_args.kwargs["embed"] is embeds[1]
    press.response.send_modal = AsyncMock()
    await view.here_button.callback(press)
    form = press.response.send_modal.await_args.args[0]
    assert (form.title, form.box.default, view.page) == ("Jump to Page", "2", 1)
    for typed, page in (
        ("3", 2),
        (" 1 ", 0),
        ("99", 2),
        ("0", 0),
        ("two", 0),
        ("", 0),
        ("3", 2),
    ):
        form.box._value = typed
        await form.on_submit(press)
        assert view.page == page
        form = panels.Jump(view.page, 3, view.jump)
    view.stop()
    press.response.defer = AsyncMock()
    form.box._value = "1"
    await form.on_submit(press)
    assert view.page == 2 and press.response.defer.await_count == 1
    view = BasePaginationView(embeds)
    view.page = 1
    view._update_button_states()
    await view.super_prev_button.callback(press)
    assert shown(view) == row(1, True, False)
    for _ in range(3):
        await view.next_button.callback(press)
    assert shown(view) == row(3, False, True)
    assert all(child.style is discord.ButtonStyle.secondary for child in view.children)


async def test_one_page_has_no_pager():
    assert BasePaginationView(pages(1)).children == []
    assert BasePaginationView([]).children == []


async def test_timeout_survives_a_refused_edit():
    forbidden = discord.Forbidden(MagicMock(status=403), "no")
    await timed_out(MagicMock(edit=AsyncMock(side_effect=forbidden)))
