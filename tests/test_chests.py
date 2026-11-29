"""The daily chest's buttons: they stay the same ones through an upgrade, so a press during the edit is answered."""

import asyncio
import gc
import weakref
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
from discord.ui.view import ViewStore

from commands.Events import chests

SETTINGS = {
    "chests_tier_names": ["Common", "Rare"],
    "chests_upgrade_chances": [0, 0],
}


def chest(upgrades=2):
    """Gives a member's chest with this many upgrades left."""
    cog = SimpleNamespace(pending_chests=set())
    return chests.MoraChestView(cog, 1, 2, 0, upgrades, SETTINGS)


def press(view):
    """Gives a press on a chest's message, whose answers are recorded."""
    sent = MagicMock()
    sent.message.embeds = [discord.Embed()]
    sent.response.edit_message = AsyncMock()
    sent.response.send_message = AsyncMock()
    return sent


async def test_an_upgrade_keeps_the_same_buttons_until_none_is_left(monkeypatch):
    monkeypatch.setattr(chests.MoraChestView, "lines", lambda self: "lines")
    monkeypatch.setattr(chests.MoraChestView, "icon", lambda self: "https://x/y.png")
    view = chest()
    upgrade, claim, what = view.children
    await upgrade.callback(press(view))
    assert view.children == [upgrade, claim, what]
    assert all(button.view is view for button in (upgrade, claim, what))
    await upgrade.callback(press(view))
    assert view.children == [claim, what] and view.clicks_remaining == 0
    assert claim.view is view and what.view is view


async def test_a_press_while_an_upgrade_is_being_sent_is_answered(monkeypatch):
    monkeypatch.setattr(chests.MoraChestView, "lines", lambda self: "lines")
    monkeypatch.setattr(chests.MoraChestView, "icon", lambda self: "https://x/y.png")
    view = chest()
    store = ViewStore(None)
    store.add_view(view, 50)
    upgrade = view.children[0]
    first, second = press(view), press(view)

    async def meanwhile(**sent):
        """A second press arrives before Discord has taken the edit."""
        assert upgrade.view is view
        assert store._views[50][(2, upgrade.custom_id)] is upgrade
        await upgrade.callback(second)

    first.response.edit_message = AsyncMock(side_effect=meanwhile)
    await upgrade.callback(first)
    assert second.response.edit_message.await_count == 1
    assert view.clicks_remaining == 0


async def test_a_stopped_chest_is_let_go_of():
    store, view = ViewStore(None), chest()
    for _ in range(3):
        view.update_buttons()
        store.add_view(view, 50)
    view.stop()
    kept = weakref.ref(view)
    del view
    await asyncio.sleep(0)  # the cancelled timer lets go
    gc.collect()
    assert 50 not in store._views and kept() is None
