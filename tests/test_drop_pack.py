"""A drop pack whose message is gone times out quietly, and the delete buttons that were removed."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord.components import _component_factory

from commands.Events import chests, dropPack, helperFunctions
from utils import persistent


async def test_drop_pack_timeout_with_deleted_message():
    view = dropPack.DropPackView(1, 2, [], False)
    gone = discord.NotFound(MagicMock(status=404, reason="Not Found"), "gone")
    view.message = SimpleNamespace(edit=AsyncMock(side_effect=gone))
    await view.on_timeout()
    assert all(child.disabled for child in view.children)


def old_message(*buttons):
    """Gives a message posted before the change, carrying these buttons."""
    view = discord.ui.View(timeout=None)
    for button in buttons:
        view.add_item(button)
    parts = [_component_factory(row) for row in view.to_components()]
    return SimpleNamespace(components=parts, content="<@2>")


async def test_no_view_of_the_economy_carries_a_delete_button():
    assert not hasattr(dropPack, "DropPackDelete")
    for view in (chests.PersistentChestInfoView(), helperFunctions.TierRewardsView()):
        ids = [getattr(one, "custom_id", None) for one in view.children]
        assert not set(ids) & set(helperFunctions.RETIRED_BUTTONS), ids
        assert not any("delete" in f"{one.emoji}" for one in view.children)
    assert [one.custom_id for one in helperFunctions.TierRewardsView().children] == [
        "persistent_tier_rewards_view",
        "persistent_xp_quest_info_view_new",
    ]


async def test_the_removed_buttons_are_still_answered_after_a_restart():
    assert helperFunctions.RetiredButtons in persistent.views
    view = helperFunctions.RetiredButtons()
    assert view.is_persistent()
    assert [one.custom_id for one in view.children] == [
        "persistent_chest_delete",
        "persistent_drop_pack_delete",
        "persistent_info_delete_new",
    ]


@pytest.mark.parametrize("custom_id", helperFunctions.RETIRED_BUTTONS)
async def test_pressing_an_old_delete_button_takes_it_off_the_message(custom_id):
    kept = discord.ui.Button(label="What is this?", custom_id="persistent_other")
    link = discord.ui.Button(label="Profile", url="https://fischl.app/profile")
    old = discord.ui.Button(custom_id=custom_id, emoji="🗑️")
    it = MagicMock()
    it.message = old_message(kept, link, old)
    it.message.delete = AsyncMock()
    it.data = {"custom_id": custom_id}
    it.response.edit_message = AsyncMock()
    view = helperFunctions.RetiredButtons()
    pressed = next(one for one in view.children if one.custom_id == custom_id)
    await pressed.callback(it)
    it.message.delete.assert_not_awaited()
    left = it.response.edit_message.await_args.kwargs["view"]
    assert [(one.label, one.custom_id, one.url) for one in left.children] == [
        ("What is this?", "persistent_other", None),
        ("Profile", None, "https://fischl.app/profile"),
    ]
    assert left.is_finished()


async def test_an_old_message_with_only_the_delete_button_loses_its_view():
    it = MagicMock()
    old = discord.ui.Button(custom_id="persistent_drop_pack_delete", emoji="🗑️")
    it.message = old_message(old)
    it.data = {"custom_id": "persistent_drop_pack_delete"}
    it.response.edit_message = AsyncMock()
    await helperFunctions.RetiredButtons().children[1].callback(it)
    it.response.edit_message.assert_awaited_once_with(view=None)


async def test_an_old_button_on_a_message_that_is_gone_fails_quietly():
    it = MagicMock()
    it.message = old_message(
        discord.ui.Button(custom_id="persistent_chest_delete", emoji="🗑️")
    )
    it.data = {"custom_id": "persistent_chest_delete"}
    gone = discord.NotFound(MagicMock(status=404, reason="Not Found"), "gone")
    it.response.edit_message = AsyncMock(side_effect=gone)
    await helperFunctions.RetiredButtons().children[0].callback(it)


async def test_a_finished_drop_pack_keeps_only_its_done_button():
    drops = [{"type": "Common", "amount": 5}]
    view = dropPack.DropPackView(1, 2, drops, False)
    assert [type(one) for one in view.children] == [discord.ui.Button]


async def test_an_opened_drop_pack_cannot_expire_afterwards(monkeypatch):
    monkeypatch.setattr(dropPack, "addMora", AsyncMock(return_value=("5", 5)))
    monkeypatch.setattr("commands.Events.quests.update_quest", AsyncMock())
    view = dropPack.DropPackView(1, 2, [{"type": "Common", "amount": 5}], False)
    view.message = SimpleNamespace(edit=AsyncMock())
    it = MagicMock()
    it.user.id = 2
    it.response.edit_message = AsyncMock()
    it.message.embeds = [discord.Embed(description="Pack")]
    await view.open_drop.callback(it)
    assert it.response.edit_message.call_args.kwargs["view"] is view
    assert view.is_finished() and view.open_drop.label == "Opened"
    view._dispatch_timeout()
    await asyncio.sleep(0)
    view.message.edit.assert_not_awaited()
