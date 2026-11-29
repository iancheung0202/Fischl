"""The reply helpers under shared/Utility/replies.py, the twin of utils/replies.py for the other bots."""

import asyncio
import re
from unittest.mock import AsyncMock, MagicMock

import discord
from discord import app_commands

from shared.Utility import replies
from utils import replies as fischl


def interaction(done=False, user=1):
    """Gives a stand-in interaction that records what it was answered with."""
    it = MagicMock()
    it.user.id = user
    it.response.is_done.return_value = done
    it.response.send_message = AsyncMock()
    it.response.edit_message = AsyncMock()
    it.followup.send = AsyncMock()
    it.edit_original_response = AsyncMock()
    it.command.qualified_name = "test"
    return it


def test_the_icons_and_stock_sentences_match_fischls():
    assert (replies.YES, replies.NO) == (fischl.YES, fischl.NO)
    assert replies.NOT_YOURS == fischl.NOT_YOURS and replies.EXPIRED == fischl.EXPIRED
    assert replies.WENT_WRONG.startswith(fischl.WENT_WRONG.split(". ")[0])
    assert "discord.gg" not in replies.WENT_WRONG


def test_refusals_tell_the_real_reason():
    cooldown = app_commands.CommandOnCooldown(app_commands.Cooldown(1, 30), 12.53)
    assert re.fullmatch(
        rf"{replies.NO} You can use this again <t:\d+:R>\.", replies.refusal(cooldown)
    )
    missing = app_commands.MissingPermissions(["manage_guild", "manage_roles"])
    assert replies.refusal(missing) == (
        f"{replies.NO} You need the **Manage Server, Manage Roles** permission to use"
        " this."
    )
    bot_missing = app_commands.BotMissingPermissions(["manage_channels"])
    assert replies.refusal(bot_missing) == (
        f"{replies.NO} I need the **Manage Channels** permission to do this."
    )
    assert replies.refusal(app_commands.NoPrivateMessage()) == (
        f"{replies.NO} This only works inside a server."
    )
    assert replies.refusal(app_commands.CheckFailure()) == (
        f"{replies.NO} You can't use this command here."
    )
    assert replies.refusal(ValueError("secret detail")) == replies.WENT_WRONG


def test_trouble_names_a_missing_permission_and_logs_the_rest(caplog):
    forbidden = discord.Forbidden(MagicMock(status=403), "Missing Permissions")
    assert replies.trouble(forbidden, "post in that channel") == (
        f"{replies.NO} I don't have permission to post in that channel."
    )
    assert not caplog.records
    assert replies.trouble(RuntimeError("secret detail"), "post") == replies.WENT_WRONG
    assert "secret detail" in caplog.text


async def test_failed_answers_once_however_far_the_command_got(caplog):
    it = interaction()
    await replies.failed(it, RuntimeError("secret detail"))
    it.response.send_message.assert_awaited_once_with(
        replies.WENT_WRONG, ephemeral=True
    )
    assert "/test failed" in caplog.text and "secret detail" in caplog.text
    it = interaction(done=True)
    it.followup.send.side_effect = discord.HTTPException(MagicMock(status=500), "down")
    await replies.failed(it, app_commands.NoPrivateMessage())
    it.followup.send.assert_awaited_once()


async def asked(it):
    """Starts a confirm question and gives its task and its view once the question is sent."""
    task = asyncio.create_task(replies.confirm(it, "Delete it?", "Delete"))
    await asyncio.sleep(0)
    sender = it.followup.send if it.response.is_done() else it.response.send_message
    assert sender.await_args.args[0] == "⚠️ Delete it?"
    assert sender.await_args.kwargs["ephemeral"] is True
    return task, sender.await_args.kwargs["view"]


async def test_confirm_gives_the_press_to_answer_on():
    it = interaction()
    task, view = await asked(it)
    assert [(b.label, b.style) for b in view.children] == [
        ("Delete", discord.ButtonStyle.danger),
        ("Cancel", discord.ButtonStyle.secondary),
    ]
    press = interaction()
    await view.yes.callback(press)
    assert await task is press
    press.response.edit_message.assert_not_called()


async def test_confirm_says_nothing_changed_on_cancel():
    it = interaction()
    task, view = await asked(it)
    press = interaction()
    await view.no.callback(press)
    assert await task is None
    press.response.edit_message.assert_awaited_once_with(
        content="Cancelled, nothing was changed.", view=None
    )


async def test_confirm_times_out_on_its_own_message():
    it = interaction()
    task, view = await asked(it)
    view.stop()
    assert await task is None
    it.edit_original_response.assert_awaited_once_with(
        content="⚠️ Delete it?\n\nCancelled, nothing was changed.", view=view
    )
    assert [(one.label, one.disabled) for one in view.children] == [
        ("Delete", True),
        ("Cancel", True),
    ]
    it = interaction(done=True)
    question = it.followup.send.return_value = MagicMock(edit=AsyncMock())
    task, view = await asked(it)
    view.stop()
    assert await task is None
    question.edit.assert_awaited_once_with(
        content="⚠️ Delete it?\n\nCancelled, nothing was changed.", view=view
    )
    assert all(one.disabled for one in view.children)
    it.edit_original_response.assert_not_called()


async def test_confirm_is_only_for_the_member_who_was_asked():
    view = replies.Confirm(1)
    stranger = interaction(user=2)
    assert await view.interaction_check(stranger) is False
    stranger.response.send_message.assert_awaited_once_with(
        replies.NOT_YOURS, ephemeral=True
    )
    assert await view.interaction_check(interaction(user=1)) is True


async def test_the_file_loads_as_an_extension():
    assert await replies.setup(MagicMock()) is None


def test_shared_code_reaches_the_rest_of_shared_only_by_relative_import():
    """The other bots load `shared/` as `Fischl.shared`, without Fischl's `utils`, `commands` or `cogs`."""
    import ast
    import pathlib

    fischl_only = {"shared", "utils", "commands", "cogs", "web"}
    wrong = []
    for path in pathlib.Path("shared").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ImportFrom) and node.level == 0:
                names = [node.module or ""]
            elif isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            else:
                continue
            wrong += [
                f"{path}: {name}" for name in names if name.split(".")[0] in fischl_only
            ]
    assert wrong == []


def test_the_website_can_load_the_event_settings_by_path():
    """The website runs from `web/`, where `utils` is its own package and `shared` cannot be imported."""
    import subprocess
    import sys

    code = (
        "import importlib.util as u, sys, types;"
        "sys.modules['utils'] = types.ModuleType('utils');"
        "s = u.spec_from_file_location('c', '../commands/Events/config.py');"
        "m = u.module_from_spec(s); s.loader.exec_module(m);"
        "assert 'shared' not in sys.modules; print(len(m.SEASONS))"
    )
    ran = subprocess.run(
        [sys.executable, "-c", code], cwd="web", capture_output=True, text=True
    )
    assert ran.returncode == 0, ran.stderr
    assert int(ran.stdout) > 0


def test_tickets_load_without_fischls_folders_under_another_package_name():
    """The other bots load `shared/` as `Fischl.shared`, from a folder that has nothing else of Fischl."""
    import os
    import subprocess
    import sys

    code = (
        "import sys, types, importlib;"
        "secret = types.ModuleType('assets.secret');"
        "secret.__getattr__ = lambda name: 'test';"
        "sys.modules['assets'] = types.ModuleType('assets');"
        "sys.modules['assets.secret'] = secret;"
        "pkg = types.ModuleType('Fischl'); pkg.__path__ = [sys.argv[1]];"
        "sys.modules['Fischl'] = pkg;"
        "[importlib.import_module('Fischl.shared.' + n) for n in sys.argv[2:]];"
        "assert 'shared' not in sys.modules and 'utils' not in sys.modules"
    )
    names = [
        os.path.join(folder, name)[len("shared/") : -3].replace(os.sep, ".")
        for folder, _, files in os.walk("shared")
        for name in files
        if name.endswith(".py")
    ]
    ran = subprocess.run(
        [sys.executable, "-c", code, os.getcwd(), *names],
        cwd="/",
        capture_output=True,
        text=True,
    )
    assert ran.returncode == 0, ran.stderr


def test_listed_joins_names_as_a_sentence_would():
    assert fischl.listed is replies.listed
    assert replies.listed([]) == ""
    assert replies.listed(["the role"]) == "the role"
    assert replies.listed(iter(["the role", "the log"])) == "the role and the log"
    assert replies.listed(["a", "b", "c"]) == "a, b and c"
