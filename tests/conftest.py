import os
import sys
import types
from unittest.mock import patch

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

SECRETS = (
    "DISCORD_TOKEN DATABASE_PATH DATABASE_URL GROQ_API_KEY NTFY_LINK DATABASE_USER "
    "DATABASE_PASSWORD AUTH_USER AUTH_PASS API_KEY MSG_HISTORY_API_KEY"
).split()
secret = types.ModuleType("assets.secret")
for name in SECRETS:
    setattr(secret, name, "test")
sys.modules.setdefault("assets", types.ModuleType("assets"))
sys.modules.setdefault("assets.secret", secret)


class Ref:
    """One path in a Firebase tree kept in memory as {path: value}."""

    def __init__(self, tree, path):
        self.tree, self.path = tree, path.strip("/")

    @property
    def key(self):
        return self.path.rsplit("/", 1)[-1]

    def child(self, key):
        return Ref(self.tree, f"{self.path}/{key}")

    def get(self):
        prefix = self.path + "/"
        if self.path in self.tree:
            return self.tree[self.path]
        found = {}
        for path, value in self.tree.items():
            if path.startswith(prefix):
                node = found
                *parents, leaf = path[len(prefix) :].split("/")
                for parent in parents:
                    node = node.setdefault(parent, {})
                node[leaf] = value
        return found or None

    def set(self, value):
        self.delete()
        if isinstance(value, dict):
            for key, item in value.items():
                self.child(key).set(item)
        elif value is not None:
            self.tree[self.path] = value

    def update(self, value):
        for key, item in value.items():
            self.child(key).set(item)

    def delete(self):
        for path in list(self.tree):
            if path == self.path or path.startswith(self.path + "/"):
                del self.tree[path]

    def push(self, value=None):
        ref = self.child(f"key{len(self.tree)}")
        if value is not None:
            ref.set(value)
        return ref


@pytest.fixture
def firebase():
    """Swaps Firebase for a tree in memory; `firebase(path)` gives a Ref to it."""
    tree = {}
    with patch("firebase_admin.db.reference", lambda path="": Ref(tree, path)):
        yield lambda path="": Ref(tree, path)


@pytest.fixture
async def pool():
    """A pool on an empty throwaway Postgres database (TEST_DATABASE_URL)."""
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not set")
    assert url.endswith("_test"), "the database name must end in _test"
    import asyncpg

    pool = await asyncpg.create_pool(url, min_size=1, max_size=2)
    await pool.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
    yield pool
    await pool.close()


@pytest.fixture
def no_loops(monkeypatch):
    """Stops task loops from starting, so a test runs each one by hand."""
    from discord.ext import tasks

    monkeypatch.setattr(tasks.Loop, "start", lambda self, *args, **kwargs: None)


def misplaced(panel) -> list:
    """Lists what a drawn panel has out of place: a Back button anywhere but alone in the last row under the large divider, or page buttons that are not the shared five with either all of Fischl's emotes or all of their plain stand-ins."""
    import discord

    from shared.Utility import panels

    wrong = []
    frame = panel.children[0]
    parts = list(frame.children)
    for at, part in enumerate(parts):
        buttons = [
            getattr(part, "accessory", None),
            *(part.children if isinstance(part, discord.ui.ActionRow) else []),
        ]
        buttons = [one for one in buttons if isinstance(one, discord.ui.Button)]
        labels = [one.label for one in buttons]
        if any(str(one.emoji) == panels.BACK or one.label == "Back" for one in buttons):
            divider = parts[at - 1] if at else None
            under = (
                isinstance(divider, discord.ui.Separator)
                and divider.spacing is panels.LARGE
            )
            if not (part is parts[-1] and labels == ["Back"] and under):
                wrong.append(f"Back in part {at + 1} of {len(parts)}: {labels}")
        marks = [str(one.emoji) for one in buttons]
        if panels.PREVIOUS_EMOJI in marks and panels.FIRST_EMOJI in marks:
            gray = all(one.style is discord.ButtonStyle.secondary for one in buttons)
            emotes = [
                panels.FIRST_EMOJI,
                panels.PREVIOUS_EMOJI,
                "None",
                panels.NEXT_EMOJI,
                panels.LAST_EMOJI,
            ]
            if marks != emotes or labels[:2] + labels[3:] != [None] * 4 or not gray:
                wrong.append(f"page buttons {labels} {marks}")
    return wrong


@pytest.fixture(autouse=True)
def panels_keep_their_shape(monkeypatch):
    """Checks every panel any test draws, on every page and state it reaches: Back and the page buttons sit where the shared layout puts them."""
    from shared.Utility import panels

    def checked(draw):
        def run(self):
            draw(self)
            wrong = misplaced(self)
            assert not wrong, f"{type(self).__name__}: {wrong}"

        return run

    for panel in [panels.Panel, *every_view(panels.Panel)]:
        if "draw" in vars(panel):
            monkeypatch.setattr(panel, "draw", checked(panel.draw))


# A chest that timed out is shown under the buttons that outlive a restart: Upgrade and Claim turned off, What Is This? still answering.
SWAPPED = {"MoraChestView"}


def every_view(kind=None) -> list:
    """Lists every class of view that is loaded, however deep under discord.py's own."""
    import discord

    found = []
    for one in (kind or discord.ui.view.BaseView).__subclasses__():
        found += [one, *every_view(one)]
    return found


@pytest.fixture(autouse=True)
def timed_out_views_keep_their_controls(monkeypatch):
    """Checks every view any test lets time out: each control it had is still there, and all but the links are turned off."""
    import functools

    def checked(on_timeout):
        @functools.wraps(on_timeout)
        async def run(self):
            before = list(self.walk_children())
            await on_timeout(self)
            after = list(self.walk_children())
            name = type(self).__name__
            gone = [one for one in before if one not in after]
            assert not gone, f"{name} lost {gone} when it timed out"
            live = [
                one
                for one in after
                if getattr(one, "disabled", True) is False
                and not getattr(one, "url", None)
            ]
            assert not live, f"{name} left {live} working when it timed out"

        return run

    for view in every_view():
        if view.__name__ in SWAPPED:
            continue
        if "on_timeout" in vars(view) and view.__module__.split(".")[0] != "discord":
            monkeypatch.setattr(view, "on_timeout", checked(view.on_timeout))


@pytest.fixture(autouse=True)
def no_kept_totals():
    """Forgets everyone's counted totals, so one test's ranking never reaches the next."""
    module = sys.modules.get("commands.Events.mora")
    if module:
        module.TOTALS.clear()
        module.COUNTING.clear()
    yield
