import asyncio
import types
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord.ext import commands as ext
from discord.ui import Button, ChannelSelect, Select, TextDisplay

from commands.Help import help as help_page
from commands.Sticky import stickyCommand, stickyEvent
from commands.Sticky import stickyStore as store
from shared.Utility import designer, panels
from tests.pressing import AMY, BEN, control, press, typed, use
from utils import replies
from utils.replies import NO, YES

CHANNEL, OTHER, THIRD = 111, 222, 333


def channel(channel_id=CHANNEL):
    """A channel that remembers what it was sent and what was deleted in it."""
    found = MagicMock()
    found.id = channel_id
    found.mention = f"<#{channel_id}>"
    found.name = f"room-{channel_id}"
    found.position = channel_id
    found.deleted = []
    found.next_id = channel_id * 10

    async def fetch_message(message_id):
        if message_id in found.deleted:
            raise discord.NotFound(MagicMock(status=404), "gone")
        old = MagicMock()
        old.delete = AsyncMock(side_effect=lambda: found.deleted.append(message_id))
        return old

    async def send(content):
        found.next_id += 1
        msg = MagicMock()
        msg.id, msg.channel, msg.content = found.next_id, found, content
        msg.delete = AsyncMock(side_effect=lambda: found.deleted.append(msg.id))
        return msg

    found.fetch_message = fetch_message
    found.send = AsyncMock(side_effect=send)
    return found


@pytest.fixture
async def env(pool, monkeypatch):
    monkeypatch.setattr(stickyEvent, "DELAY", 0.05)
    bot = MagicMock()
    bot.pool = pool
    cog = stickyEvent.StickyHandler(bot)
    bot.get_cog = lambda name: cog if name == "StickyHandler" else None
    await cog.cog_load()
    return types.SimpleNamespace(bot=bot, pool=pool, cog=cog, channel=channel())


async def stuck(pool):
    rows = await pool.fetch(
        "SELECT channel_id, message_id, content FROM sticky_messages ORDER BY id"
    )
    return [tuple(row) for row in rows]


async def watch(env, *messages):
    """Turns the channel on with these (message id, content) stuck to it."""
    for message_id, content in messages:
        await store.add(env.pool, CHANNEL, message_id, content)
    await store.enable(env.pool, CHANNEL)
    await env.cog.load()


async def message(env, author=None):
    found = MagicMock()
    found.author = author or MagicMock()
    found.channel = env.channel
    await env.cog.on_message(found)
    return env.cog.waiting.get(CHANNEL)


async def test_message_is_sent_again_after_the_channel_goes_quiet(env):
    await watch(env, (5, "rules"))
    await (await message(env))
    env.channel.send.assert_awaited_once_with("rules")
    assert env.channel.deleted == [5]
    assert await stuck(env.pool) == [(CHANNEL, 1111, "rules")]


async def test_every_new_message_starts_the_wait_again(env):
    await watch(env, (5, "rules"))
    first = await message(env)
    second = await message(env)
    await asyncio.gather(first, second, return_exceptions=True)
    assert env.channel.send.await_count == 1


async def test_the_bots_own_message_and_other_channels_start_nothing(env):
    await watch(env, (5, "rules"))
    assert await message(env, author=env.bot.user) is None
    env.channel.id = OTHER
    assert await message(env) is None


async def test_channel_with_a_message_but_not_watched_stays_quiet(env):
    await store.add(env.pool, CHANNEL, 5, "rules")
    await env.cog.load()
    assert await message(env) is None


async def test_watched_channel_without_a_message_sends_nothing(env):
    await store.enable(env.pool, CHANNEL)
    await env.cog.load()
    await (await message(env))
    env.channel.send.assert_not_awaited()


async def test_old_message_already_gone_is_still_replaced(env):
    await watch(env, (5, "rules"))
    env.channel.deleted.append(5)
    await (await message(env))
    assert await stuck(env.pool) == [(CHANNEL, 1111, "rules")]


async def test_several_messages_in_one_channel_take_turns(env):
    await watch(env, (5, "one"), (6, "two"))
    await (await message(env))
    assert await stuck(env.pool) == [(CHANNEL, 6, "two"), (CHANNEL, 1111, "one")]
    await (await message(env))
    assert await stuck(env.pool) == [(CHANNEL, 1111, "one"), (CHANNEL, 1112, "two")]
    assert env.channel.deleted == [5, 6]


async def test_message_whose_sticky_was_taken_meanwhile_is_deleted(env):
    await watch(env, (5, "rules"))
    send = env.channel.send.side_effect

    async def disabled_meanwhile(content):
        await store.take(env.pool, CHANNEL)
        return await send(content)

    env.channel.send.side_effect = disabled_meanwhile
    await (await message(env))
    assert await stuck(env.pool) == []
    assert env.channel.deleted == [5, 1111]


async def test_new_place_is_saved_even_when_the_wait_is_cancelled(env):
    await watch(env, (5, "rules"))
    send = env.channel.send.side_effect
    saving = asyncio.Event()
    move = store.move

    async def slow_move(*args):
        saving.set()
        await asyncio.sleep(0.05)
        return await move(*args)

    env.channel.send.side_effect = send
    stickyEvent.store = types.SimpleNamespace(**{**vars(store), "move": slow_move})
    try:
        task = await message(env)
        await saving.wait()
        task.cancel()
        await asyncio.sleep(0.2)
    finally:
        stickyEvent.store = store
    assert await stuck(env.pool) == [(CHANNEL, 1111, "rules")]


def room(channel_id, **permissions):
    """A text channel of the server; the bot may do anything in it unless a permission is named."""
    found = channel(channel_id)
    found.__class__ = discord.TextChannel
    allowed = discord.Permissions.all()
    allowed.update(**permissions)
    found.permissions_for = MagicMock(return_value=allowed)
    return found


def server(env, *rooms, threads=()):
    """Gives the server these channels and active threads."""
    places = {place.id: place for place in (*rooms, *threads)}
    env.guild = MagicMock(id=5, channels=list(rooms), threads=list(threads))
    env.guild.get_channel_or_thread = places.get
    return env.guild


@pytest.fixture
async def panel_env(env):
    """The server has the channels 111, 222 and 333."""
    env.channel = room(CHANNEL)
    env.other, env.third = room(OTHER), room(THIRD)
    server(env, env.channel, env.other, env.third)
    env.drafts = []
    yield env
    for draft in env.drafts:
        draft.rest()


def member(env, user=AMY):
    """A press by a member of the server."""
    return press(user, guild=env.guild, client=env.bot)


async def opened(env):
    """Opens the panel for Amy."""
    it = member(env)
    panel = await stickyCommand.StickyPanel.open(it)
    env.panels = [*getattr(env, "panels", []), panel]
    return panel


@pytest.fixture(autouse=True)
async def no_timers_left(env):
    """Drops the expiry timers of the panels a test opened."""
    yield
    for panel in getattr(env, "panels", []):
        panel.retire()


def texts(panel):
    """Gives what the panel does, its title with On or Off, the line that adds, then each channel's text without the heading above the first."""
    head, intro, *blocks = [
        one.content for one in panel.walk_children() if isinstance(one, TextDisplay)
    ]
    return [intro, head, *(one.removeprefix("### Channels\n") for one in blocks)]


def labels(panel):
    return [one.label for one in panel.walk_children() if isinstance(one, Button)]


def menus(panel):
    """Gives what each channel's menu offers, in the order shown."""
    found = [one for one in panel.walk_children() if type(one) is Select]
    return [[option.label for option in menu.options] for menu in found]


def menu(panel, index=0):
    return [one for one in panel.walk_children() if type(one) is Select][index]


async def choose(env, panel, value, index=0, it=None):
    """Picks an action in a channel's menu."""
    picked = menu(panel, index)
    picked._values = [value]
    it = it or member(env)
    await use(panel, picked, it)
    return it


async def pick(env, panel, place, it=None):
    """Picks a channel under Add Sticky Message."""
    select = control(panel, "Select a channel")
    select._values = [place]
    it = it or member(env)
    await use(panel, select, it)
    return it


def designing(env, it):
    """Gives the designer that was opened on a press, and what it showed."""
    shown = it.followup.send.await_args.kwargs
    assert shown["ephemeral"] is True
    env.drafts.append(shown["view"].editor)
    return shown["view"], shown


async def write(env, screen, text):
    """Types the message text in the designer."""
    it = member(env)
    await use(screen, control(screen, "Edit Text"), it)
    form = it.response.send_modal.await_args.args[0]
    await typed(form, text).on_submit(member(env))
    return screen.editor.screen


async def save(env, screen):
    it = member(env)
    await use(screen, control(screen, "Save"), it)
    return it


def said(it):
    """Gives what a press was told, which only the member may see."""
    for call in (it.followup.send.await_args, it.response.send_message.await_args):
        if call:
            assert call.kwargs["ephemeral"] is True
            return call.args[0]


async def asked(env, panel, index=0, answer="yes", meanwhile=None, by=AMY):
    """Picks Remove Sticky and answers the question; gives the question and the answering press."""
    it = member(env)
    task = asyncio.create_task(choose(env, panel, "remove", index, it))
    while not it.followup.send.await_count:
        await asyncio.sleep(0.01)
    call = it.followup.send.await_args
    assert call.kwargs["ephemeral"] is True
    question, answering = call.kwargs["view"], member(env, by)
    assert [b.label for b in question.children] == ["Remove Sticky", "Cancel"]
    if meanwhile:
        await meanwhile()
    if answer:
        await use(question, getattr(question, answer), answering)
    else:
        question.stop()
    await task
    return call.args[0], answering


def replaced(answering):
    """Gives what the question was replaced with."""
    call = answering.edit_original_response.await_args
    assert call.kwargs["view"] is None
    return call.kwargs["content"]


HEAD = (
    "Keeps a message at the bottom of a channel, however many"
    " messages are sent after it."
)
ADD = (
    "**Add Sticky Message:** Pick a channel, then write the message. A channel that"
    " has one opens it."
)
OFF = f"## 📌 Sticky Messages\n{NO} **Off**"
ON = f"## 📌 Sticky Messages\n{YES} **On**"
QUESTION = (
    "⚠️ Remove the sticky message in <#111>? This deletes its saved text and the"
    " message itself."
)
REMOVED = f"{YES} The sticky message in <#111> was removed."


async def test_panel_without_sticky_messages_is_off_and_offers_to_add_one(panel_env):
    panel = await opened(panel_env)
    assert texts(panel) == [HEAD, OFF, ADD]
    assert labels(panel) == ["Turn On"] and menus(panel) == []
    select = control(panel, "Select a channel")
    assert isinstance(select, ChannelSelect) and select.min_values == 1
    assert select.channel_types == list(stickyCommand.PLACES)
    assert panel.children[0].accent_color == panels.OFF_COLOR


async def test_turn_on_without_sticky_messages_points_to_add(panel_env):
    panel = await opened(panel_env)
    it = member(panel_env)
    await use(panel, control(panel, "Turn On"), it)
    assert said(it) == (
        f"{NO} There is no sticky message to turn on yet. Pick a channel under"
        " **Add Sticky Message** to write the first one."
    )
    assert await store.enabled(panel_env.pool) == set()


async def test_panel_lists_every_channel_of_the_server_in_channel_order(panel_env):
    env = panel_env
    await store.add(env.pool, THIRD, 1, "# Rules\nBe kind.")
    await store.add(env.pool, CHANNEL, 2, "x" * 150)
    await store.add(env.pool, 999, 3, "another server")
    for place in (CHANNEL, THIRD, 999):
        await store.enable(env.pool, place)
    panel = await opened(env)
    assert texts(panel) == [
        HEAD,
        ON,
        ADD,
        f"**<#111>:** {'x' * 99}…",
        "**<#333>:** Rules",
    ]
    assert labels(panel) == ["Turn Off"]
    assert menus(panel) == [["Edit Message", "Remove Sticky"]] * 2
    assert panel.children[0].accent_color == panels.ON_COLOR


async def test_sticky_in_an_active_thread_is_listed_after_the_channels(panel_env):
    env = panel_env
    thread = channel(444)
    server(env, env.channel, threads=[thread])
    await watch(env, (1, "rules"))
    await store.add(env.pool, 444, 2, "thread rules")
    await store.enable(env.pool, 444)
    panel = await opened(env)
    assert texts(panel)[3:] == ["**<#111>:** rules", "**<#444>:** thread rules"]


@pytest.mark.parametrize(
    "text, shown",
    [
        ("\n\n  hello  \nworld", "hello"),
        ("-# small print", "small print"),
        ("```py\nprint(1)\n```", "py"),
        ("```\n```", "Opens with a preview."),
        ("y" * 95 + "<@123456789>", "y" * 95 + "…"),
        ("z" * 100, "z" * 100),
    ],
)
def test_preview_is_the_first_line_and_never_breaks_the_panel(text, shown):
    assert stickyCommand.preview(text) == shown


async def test_legacy_records_show_as_they_behave(panel_env):
    env = panel_env
    await store.add(env.pool, CHANNEL, 1, "first")
    await store.add(env.pool, CHANNEL, 2, "second")
    await env.pool.execute("INSERT INTO sticky_enabled VALUES ($1, 3)", CHANNEL)
    await store.add(env.pool, OTHER, 3, "left behind")
    panel = await opened(env)
    assert texts(panel)[1:] == [
        ON,
        ADD,
        "**<#111>:** first\n*One of 2 sticky messages here that take turns."
        " This one is next.*",
        "**<#222>:** left behind\n*Turned off, so I don't post it again.*",
    ]
    assert menus(panel) == [
        ["Edit Message", "Remove Sticky"],
        ["Turn On", "Edit Message", "Remove Sticky"],
    ]


async def test_a_channel_that_is_turned_off_is_turned_on_from_its_menu(panel_env):
    env = panel_env
    await store.add(env.pool, CHANNEL, 1, "rules")
    panel = await opened(env)
    assert texts(panel)[1] == OFF
    await choose(env, panel, "on")
    assert env.cog.enabled == {CHANNEL}
    assert texts(panel)[1:] == [ON, ADD, "**<#111>:** rules"]
    assert await stuck(env.pool) == [(CHANNEL, 1, "rules")]
    env.channel.send.assert_not_awaited()


async def test_turn_on_watches_every_channel_that_has_a_message(panel_env):
    env = panel_env
    await store.add(env.pool, CHANNEL, 1, "rules")
    await store.add(env.pool, OTHER, 2, "more")
    panel = await opened(env)
    await use(panel, control(panel, "Turn On"), member(env))
    assert env.cog.enabled == {CHANNEL, OTHER}
    assert texts(panel)[1] == ON
    assert menus(panel) == [["Edit Message", "Remove Sticky"]] * 2
    task = await message(env)
    await task
    assert await stuck(env.pool) == [(OTHER, 2, "more"), (CHANNEL, 1111, "rules")]


async def test_add_picks_a_channel_then_designs_and_sticks_the_message(panel_env):
    env = panel_env
    panel = await opened(env)
    it = await pick(env, panel, env.other)
    screen, shown = designing(env, it)
    assert "Sticky Message in #room-222" in f"{shown['embeds'][-1].to_dict()}"
    assert [b.label for b in screen.walk_children() if isinstance(b, Button)] == [
        "Edit Text",
        "Save",
        "Cancel",
    ]
    screen = await write(env, screen, "Read the **rules**\nplease")
    env.other.send.assert_not_awaited()
    done = await save(env, screen)
    env.other.send.assert_awaited_once_with("Read the **rules**\nplease")
    assert await stuck(env.pool) == [(OTHER, 2221, "Read the **rules**\nplease")]
    assert env.cog.enabled == {OTHER}
    done.delete_original_response.assert_awaited_once()
    assert texts(panel)[1:] == [
        ON,
        ADD,
        "**<#222>:** Read the **rules**",
    ]


async def test_cancel_in_the_designer_sticks_nothing(panel_env):
    env = panel_env
    panel = await opened(env)
    screen, _ = designing(env, await pick(env, panel, env.channel))
    screen = await write(env, screen, "rules")
    await use(screen, control(screen, "Cancel"), member(env))
    assert await stuck(env.pool) == [] and env.cog.enabled == set()
    env.channel.send.assert_not_awaited()
    assert texts(panel) == [HEAD, OFF, ADD]


@pytest.mark.parametrize("text", [None, "   \n "])
async def test_an_empty_message_is_not_saved(panel_env, text):
    env = panel_env
    panel = await opened(env)
    screen, _ = designing(env, await pick(env, panel, env.channel))
    if text:
        screen = await write(env, screen, text)
    it = await save(env, screen)
    assert said(it) == designer.EMPTY
    assert await stuck(env.pool) == []
    env.channel.send.assert_not_awaited()


async def test_a_message_too_long_to_send_is_not_saved(panel_env):
    env = panel_env
    await watch(env, (5, "x" * 1999))
    panel = await opened(env)
    screen, _ = designing(env, await choose(env, panel, "edit"))
    assert control(screen, "Edit Text") is not None
    screen.editor.message_content = "x" * 2001
    it = await save(env, screen)
    assert said(it) == (
        f"{NO} **Message Text** would be 2001 characters long when posted and"
        " Discord allows 2000. Shorten it."
    )
    assert await stuck(env.pool) == [(CHANNEL, 5, "x" * 1999)]
    env.channel.send.assert_not_awaited()


@pytest.mark.parametrize(
    "missing, named",
    [
        ("send_messages", "Send Messages"),
        ("view_channel", "View Channel"),
        ("read_message_history", "Read Message History"),
    ],
)
async def test_a_channel_i_cannot_post_in_is_refused(panel_env, missing, named):
    env = panel_env
    closed = room(555, **{missing: False})
    server(env, env.channel, closed)
    panel = await opened(env)
    it = await pick(env, panel, closed)
    assert (
        said(it) == f"{NO} I can't use <#555>. I need the **{named}** permission there."
    )
    assert "view" not in it.followup.send.await_args.kwargs
    assert await stuck(env.pool) == []


async def test_a_thread_i_have_not_loaded_is_refused(panel_env):
    env = panel_env
    archived = channel(666)
    archived.parent = env.channel
    panel = await opened(env)
    it = await pick(env, panel, archived)
    assert said(it) == f"{NO} I couldn't find that channel. Pick another one."
    archived.send.assert_not_awaited()
    assert await stuck(env.pool) == []


async def test_edit_in_a_channel_i_can_no_longer_post_in_is_refused(panel_env):
    env = panel_env
    await watch(env, (5, "rules"))
    panel = await opened(env)
    env.channel.permissions_for.return_value = discord.Permissions.none()
    it = await choose(env, panel, "edit")
    assert said(it).startswith(f"{NO} I can't use <#111>.")
    assert await stuck(env.pool) == [(CHANNEL, 5, "rules")]


async def test_send_refused_by_discord_keeps_the_designer_and_the_old_message(
    panel_env,
):
    env = panel_env
    await watch(env, (5, "rules"))
    panel = await opened(env)
    screen, _ = designing(env, await choose(env, panel, "edit"))
    screen = await write(env, screen, "new rules")
    env.channel.send.side_effect = discord.Forbidden(MagicMock(status=403), "no")
    it = await save(env, screen)
    assert said(it) == (
        f"{NO} I can't send messages in <#111>. Give me the **Send Messages**"
        " permission there and try again."
    )
    it.delete_original_response.assert_not_awaited()
    assert await stuck(env.pool) == [(CHANNEL, 5, "rules")]
    assert env.channel.deleted == []


async def test_edit_opens_the_saved_text_and_replaces_the_message(panel_env):
    env = panel_env
    await watch(env, (5, "rules"))
    panel = await opened(env)
    screen, shown = designing(env, await choose(env, panel, "edit"))
    assert shown["content"] == "rules"
    assert screen.editor.message_content == "rules"
    screen = await write(env, screen, "new rules")
    await save(env, screen)
    assert await stuck(env.pool) == [(CHANNEL, 1111, "new rules")]
    assert env.channel.deleted == [5]
    assert texts(panel)[3:] == ["**<#111>:** new rules"]
    assert env.cog.enabled == {CHANNEL}


async def test_picking_a_channel_that_has_a_message_opens_it_for_editing(panel_env):
    env = panel_env
    await watch(env, (5, "rules"))
    panel = await opened(env)
    screen, _ = designing(env, await pick(env, panel, env.channel))
    assert screen.editor.message_content == "rules"


async def test_a_message_saved_as_it_was_opened_is_stored_unchanged(panel_env):
    env = panel_env
    text = "  # Rules\n\n<@&5> be kind {user} \\n ✨\n"
    await watch(env, (5, text))
    panel = await opened(env)
    screen, _ = designing(env, await choose(env, panel, "edit"))
    await save(env, screen)
    assert await stuck(env.pool) == [(CHANNEL, 1111, text)]
    env.channel.send.assert_awaited_once_with(text)
    rows = await env.pool.fetch("SELECT * FROM sticky_enabled")
    assert [tuple(row) for row in rows] == [(CHANNEL, 1)]


async def test_edit_replaces_the_oldest_of_several_messages(panel_env):
    env = panel_env
    await watch(env, (5, "first"), (6, "second"))
    panel = await opened(env)
    screen, _ = designing(env, await choose(env, panel, "edit"))
    assert screen.editor.message_content == "first"
    screen = await write(env, screen, "third")
    await save(env, screen)
    assert await stuck(env.pool) == [(CHANNEL, 6, "second"), (CHANNEL, 1111, "third")]
    assert env.channel.deleted == [5]


async def test_save_still_closes_the_designer_when_the_reload_fails(
    panel_env, monkeypatch
):
    env = panel_env
    panel = await opened(env)
    screen, _ = designing(env, await pick(env, panel, env.channel))
    screen = await write(env, screen, "rules")
    monkeypatch.setattr(env.cog, "load", AsyncMock(side_effect=RuntimeError("no")))
    it = await save(env, screen)
    it.delete_original_response.assert_awaited_once()
    assert await stuck(env.pool) == [(CHANNEL, 1111, "rules")]
    assert await store.enabled(env.pool) == {CHANNEL}


async def test_remove_asks_first_then_removes_the_message_and_stops_watching(
    panel_env,
):
    env = panel_env
    await watch(env, (5, "rules"))
    panel = await opened(env)
    question, answering = await asked(env, panel)
    assert question == QUESTION
    assert replaced(answering) == REMOVED
    assert await stuck(env.pool) == [] and env.channel.deleted == [5]
    assert env.cog.enabled == set()
    assert texts(panel) == [HEAD, OFF, ADD]


@pytest.mark.parametrize("answer", ["no", None])
async def test_remove_keeps_the_message_when_cancelled_or_left(panel_env, answer):
    env = panel_env
    await watch(env, (5, "rules"))
    panel = await opened(env)
    await asked(env, panel, answer=answer)
    assert await stuck(env.pool) == [(CHANNEL, 5, "rules")]
    assert env.cog.enabled == {CHANNEL} and env.channel.deleted == []
    assert texts(panel)[3:] == ["**<#111>:** rules"]


async def test_remove_question_turns_other_members_away(panel_env):
    env = panel_env
    await watch(env, (5, "rules"))
    panel = await opened(env)
    it = member(env)
    task = asyncio.create_task(choose(env, panel, "remove", it=it))
    while not it.followup.send.await_count:
        await asyncio.sleep(0.01)
    question = it.followup.send.await_args.kwargs["view"]
    other = member(env, BEN)
    await use(question, question.yes, other)
    assert said(other) == replies.NOT_YOURS
    assert await stuck(env.pool) == [(CHANNEL, 5, "rules")]
    await use(question, question.no, member(env))
    await task


async def test_remove_says_so_when_the_message_was_removed_while_asking(panel_env):
    env = panel_env
    await watch(env, (5, "rules"))
    panel = await opened(env)

    async def meanwhile():
        await store.take(env.pool, CHANNEL)

    _, answering = await asked(env, panel, meanwhile=meanwhile)
    assert replaced(answering) == (
        f"{NO} The sticky message in <#111> was already removed."
    )
    rows = await env.pool.fetch("SELECT * FROM sticky_enabled")
    assert [tuple(row) for row in rows] == [(CHANNEL, 1)]


async def test_remove_takes_one_of_several_and_says_the_others_stay(panel_env):
    env = panel_env
    await watch(env, (5, "first"), (6, "second"))
    await store.enable(env.pool, OTHER)
    panel = await opened(env)
    question, answering = await asked(env, panel)
    assert question == f"{QUESTION} The other sticky messages in the channel stay."
    assert replaced(answering) == REMOVED
    assert await stuck(env.pool) == [(CHANNEL, 6, "second")]
    assert texts(panel)[3:] == [
        "**<#111>:** second\n*Turned off, so I don't post it again.*"
    ]


async def test_channel_listed_twice_stays_watched_after_one_remove(panel_env):
    env = panel_env
    await watch(env, (5, "first"), (6, "second"))
    await env.pool.execute("UPDATE sticky_enabled SET times = 2")
    panel = await opened(env)
    await asked(env, panel)
    assert env.cog.enabled == {CHANNEL}
    assert texts(panel)[3:] == ["**<#111>:** second"]
    await asked(env, panel)
    assert env.cog.enabled == set() and await stuck(env.pool) == []


async def test_remove_in_a_channel_that_was_not_watched_only_removes(panel_env):
    env = panel_env
    await store.add(env.pool, CHANNEL, 5, "rules")
    panel = await opened(env)
    _, answering = await asked(env, panel)
    assert replaced(answering) == REMOVED
    assert await stuck(env.pool) == []


async def test_menu_of_a_channel_deleted_meanwhile_says_so(panel_env):
    env = panel_env
    await watch(env, (5, "rules"))
    panel = await opened(env)
    server(env, env.other)
    panel.guild = env.guild
    it = await choose(env, panel, "edit")
    assert said(it) == f"{NO} That channel no longer exists."
    assert await stuck(env.pool) == [(CHANNEL, 5, "rules")]
    assert texts(panel) == [HEAD, OFF, ADD]


async def off(env, panel, answer="yes"):
    """Presses Turn Off and answers the question; gives the question and the answering press."""
    it = member(env)
    task = asyncio.create_task(use(panel, control(panel, "Turn Off"), it))
    while not it.followup.send.await_count:
        await asyncio.sleep(0.01)
    call = it.followup.send.await_args
    question, answering = call.kwargs["view"], member(env)
    assert [b.label for b in question.children] == ["Turn Off", "Cancel"]
    await use(question, getattr(question, answer), answering)
    await task
    return call.args[0], answering


async def test_turn_off_names_the_one_message_and_removes_it(panel_env):
    env = panel_env
    await watch(env, (5, "rules"))
    panel = await opened(env)
    question, answering = await off(env, panel)
    assert question == (
        "⚠️ Turn off sticky messages? This removes the sticky message in <#111>."
        " Its saved text and the message itself are deleted."
    )
    assert replaced(answering) == f"{YES} Sticky Messages turned off."
    assert await stuck(env.pool) == [] and env.channel.deleted == [5]
    assert await store.enabled(env.pool) == set() and env.cog.enabled == set()
    assert texts(panel) == [HEAD, OFF, ADD]


async def test_turn_off_removes_every_message_of_this_server_only(panel_env):
    env = panel_env
    await watch(env, (5, "first"), (6, "second"))
    await store.add(env.pool, OTHER, 7, "more")
    await store.add(env.pool, 999, 8, "another server")
    await store.enable(env.pool, 999)
    panel = await opened(env)
    question, _ = await off(env, panel)
    assert question == (
        "⚠️ Turn off sticky messages? This removes all 3 sticky messages in this"
        " server. Their saved text and the messages themselves are deleted."
    )
    assert await stuck(env.pool) == [(999, 8, "another server")]
    assert env.channel.deleted == [5, 6] and env.other.deleted == [7]
    assert env.cog.enabled == {999}


async def test_turn_off_cancelled_keeps_everything(panel_env):
    env = panel_env
    await watch(env, (5, "rules"))
    panel = await opened(env)
    await off(env, panel, answer="no")
    assert await stuck(env.pool) == [(CHANNEL, 5, "rules")]
    assert env.cog.enabled == {CHANNEL}
    assert texts(panel)[1] == ON


async def test_another_members_press_is_turned_away(panel_env):
    env = panel_env
    await watch(env, (5, "rules"))
    panel = await opened(env)
    for item, value in (
        (control(panel, "Turn Off"), None),
        (menu(panel), "remove"),
        (control(panel, "Select a channel"), env.other),
    ):
        item._values = [value]
        it = member(env, BEN)
        await use(panel, item, it)
        assert said(it) == replies.NOT_YOURS
        it.response.defer.assert_not_awaited()
    assert await stuck(env.pool) == [(CHANNEL, 5, "rules")]


async def test_more_channels_than_fit_are_paged(panel_env):
    env = panel_env
    rooms = [room(1000 + n) for n in range(12)]
    server(env, *rooms)
    for n, place in enumerate(rooms):
        await store.add(env.pool, place.id, n + 1, f"text {n} " + "x" * 200)
        await store.enable(env.pool, place.id)
    panel = await opened(env)
    assert texts(panel)[2] == ADD
    assert [line.split(":**")[0] for line in texts(panel)[3:]] == [
        f"**<#{1000 + n}>" for n in range(7)
    ]
    assert labels(panel) == [
        "Turn Off",
        None,
        None,
        "1 / 2",
        None,
        None,
    ]
    await use(panel, control(panel, panels.NEXT_EMOJI), member(env))
    assert [line.split(":**")[0] for line in texts(panel)[2:]] == [
        f"**<#{1000 + n}>" for n in range(7, 12)
    ]
    await choose(env, panel, "edit", index=4, it=(it := member(env)))
    screen, _ = designing(env, it)
    assert screen.editor.message_content.startswith("text 11 ")
    assert labels(panel)[3] == "2 / 2"


async def test_ten_settings_with_the_longest_lines_fit_one_message(panel_env):
    env = panel_env
    rooms = [room(10**18 + n) for n in range(9)]
    server(env, *rooms)
    for n, place in enumerate(rooms):
        await store.add(env.pool, place.id, n + 1, "w" * 2000)
        await store.add(env.pool, place.id, n + 100, "w" * 2000)
    panel = await opened(env)
    assert len(menus(panel)) == 9 and None not in labels(panel)
    assert len(panel.to_components()) == 1


async def test_settings_opens_the_panel_privately(panel_env):
    env = panel_env
    await watch(env, (5, "rules"))
    cog = stickyCommand.Sticky(env.bot)
    it = member(env)
    await cog.settings.callback(cog, it)
    it.response.defer.assert_awaited_once_with(ephemeral=True)
    sent = it.followup.send.await_args.kwargs
    assert sent["ephemeral"] is True
    env.panels = [sent["view"]]
    assert texts(sent["view"])[3:] == ["**<#111>:** rules"]


async def test_listing_reads_only_the_named_channels(pool):
    await store.add(pool, CHANNEL, 1, "first")
    await store.add(pool, CHANNEL, 2, "second")
    await store.add(pool, OTHER, 3, "more")
    await store.enable(pool, OTHER)
    rows = await store.listed(pool, [CHANNEL, OTHER, THIRD])
    assert sorted(tuple(row) for row in rows) == [
        (CHANNEL, 2, "first", False),
        (OTHER, 1, "more", True),
    ]
    assert await store.listed(pool, []) == []


async def test_command_errors_never_show_the_error_text(env, caplog):
    found = press()
    cog = stickyCommand.Sticky(env.bot)
    error = discord.app_commands.CommandInvokeError(MagicMock(), RuntimeError("no"))
    await cog.sticky_error(found, error)
    assert said(found) == replies.WENT_WRONG
    assert caplog.records[-1].exc_info[1] is error
    assert cog.settings.on_error


async def test_permission_errors_name_the_permission(env):
    cog = stickyCommand.Sticky(env.bot)
    found = press()
    await cog.sticky_error(
        found, discord.app_commands.MissingPermissions(["manage_guild"])
    )
    assert said(found) == f"{NO} You need the **Manage Server** permission to use this."
    found = press()
    await cog.sticky_error(
        found, discord.app_commands.BotMissingPermissions(["manage_messages"])
    )
    assert said(found) == f"{NO} I need the **Manage Messages** permission to do this."


def test_settings_is_the_only_command_and_needs_manage_messages():
    group = stickyCommand.Sticky(MagicMock()).__cog_app_commands_group__
    assert group.name == "sticky" and group.guild_only
    shown = {
        c.name: (c.description, [p.name for p in c.parameters]) for c in group.commands
    }
    assert shown == {
        "settings": ("Set up and manage sticky messages in this server", [])
    }
    settings = group.commands[0]
    member, bot = MagicMock(), MagicMock()
    member.permissions = discord.Permissions(manage_guild=True)
    bot.app_permissions = discord.Permissions(manage_messages=True)
    needed = []
    for check in settings.checks:
        try:
            check(
                MagicMock(
                    permissions=member.permissions, app_permissions=bot.app_permissions
                )
            )
        except discord.app_commands.CheckFailure as error:
            needed.append((type(error).__name__, error.missing_permissions))
    assert needed == [("MissingPermissions", ["manage_messages"])]


@pytest.mark.parametrize("order", [("Command", "Event"), ("Event", "Command")])
async def test_commands_reach_the_listener_in_any_load_order(pool, order):
    bot = ext.Bot(command_prefix="-", intents=discord.Intents.none())
    bot.pool = pool
    for name in order:
        await bot.load_extension(f"commands.Sticky.sticky{name}")
    await store.enable(pool, CHANNEL)
    await stickyCommand.refresh(bot)
    assert bot.get_cog("StickyHandler").enabled == {CHANNEL}


async def test_leave_takes_one_off_and_forgets_at_zero(pool):
    await store.create(pool)
    await pool.execute("INSERT INTO sticky_enabled VALUES (1, 3), (2, 1)")
    await store.leave(pool, 1)
    await store.leave(pool, 2)
    await store.leave(pool, 9)
    assert [tuple(r) for r in await pool.fetch("SELECT * FROM sticky_enabled")] == [
        (1, 2)
    ]


async def test_two_takes_at_once_give_the_message_once(pool):
    await store.create(pool)
    await store.add(pool, CHANNEL, 5, "rules")
    taken = await asyncio.gather(*(store.take(pool, CHANNEL) for _ in range(10)))
    assert sorted(t for t in taken if t) == [5]


async def test_help_lists_each_stuck_message_in_channel_order(pool):
    await store.create(pool)
    for channel_id in (3, 1, 1, 7, 9):
        await store.add(pool, channel_id, 5, "rules")
    assert await store.channels(pool) == [3, 1, 1, 7, 9]
    guild = MagicMock()
    guild.text_channels = [MagicMock(id=1), MagicMock(id=2), MagicMock(id=3)]
    guild.threads = [MagicMock(id=9)]
    assert await help_page.stuck_channels(pool, guild) == [1, 1, 3, 9]


async def test_take_during_a_save_still_finds_the_message(pool):
    await store.create(pool)
    for _ in range(40):
        await pool.execute("DELETE FROM sticky_messages")
        await store.add(pool, CHANNEL, 5, "rules")
        row = await store.oldest(pool, CHANNEL)
        moved, taken = await asyncio.gather(
            store.move(pool, row["id"], CHANNEL, 6, "rules"), store.take(pool, CHANNEL)
        )
        assert taken == (6 if moved else 5)
        assert await stuck(pool) == []


async def test_leaves_at_once_count_down_and_enable_is_not_lost(pool):
    await store.create(pool)
    await pool.execute("INSERT INTO sticky_enabled VALUES (1, 3)")
    await asyncio.gather(*(store.leave(pool, 1) for _ in range(2)))
    assert await pool.fetchval("SELECT times FROM sticky_enabled") == 1
    await asyncio.gather(store.leave(pool, 1), store.enable(pool, 1))
    await store.enable(pool, 1)
    assert await store.enabled(pool) == {1}


async def test_a_send_discord_refuses_keeps_the_record_and_raises_nothing(env):
    await watch(env, (5, "rules"))
    env.channel.send.side_effect = discord.Forbidden(MagicMock(status=403), "no")
    await (await message(env))
    assert await stuck(env.pool) == [(CHANNEL, 5, "rules")]
