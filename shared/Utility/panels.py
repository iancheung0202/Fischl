"""The base of every `/<system> settings` panel: one screen that shows each setting with its control, turns the system on and off, and always answers a press."""

import asyncio
import contextlib
import dataclasses
import functools
import logging

import discord
from discord.ui import (
    ActionRow,
    Button,
    Container,
    LayoutView,
    Modal,
    Section,
    Select,
    Separator,
    TextDisplay,
    TextInput,
)

from . import pickers
from .replies import EXPIRED, NO, NOT_YOURS, WENT_WRONG, YES, confirm, say

# Seconds a panel stays usable after its last press; Discord lets a message be edited for 900.
LIFETIME = 840
# What Discord takes on one components-v2 message.
COMPONENT_LIMIT, TEXT_LIMIT = 40, 4000
# The settings one panel shows at once, and how many a page holds when there are more.
ROOM, PAGE = 10, 8
# The longest value shown for a setting; a longer one is cut.
VALUE_LIMIT = 300
STILL_WORKING = f"{NO} I'm still working on your last press. Try again in a moment."
ON_COLOR = discord.Color.green()
OFF_COLOR = discord.Color.light_gray()

log = logging.getLogger("shared")


@dataclasses.dataclass
class Setting:
    """One line of a panel: a setting's name, its value in words and the control that changes it."""

    name: str
    value: str
    control: discord.ui.Item = None


def box(label: str, default: str = "", long: bool = False, **options) -> TextInput:
    """Gives one text box of a form, filled with the value set now."""
    style = discord.TextStyle.paragraph if long else discord.TextStyle.short
    return TextInput(label=label, default=default or None, style=style, **options)


def cut(value: str, limit: int = VALUE_LIMIT) -> str:
    """Gives a value short enough to show, ending before a mention, emoji or timestamp it would break."""
    if len(value) <= limit:
        return value
    kept = value[: limit - 1]
    if kept.rfind("<") > kept.rfind(">"):
        kept = kept[: kept.rfind("<")]
    return f"{kept.rstrip()}…"


class Form(Modal):
    """A panel's modal: what was typed goes to a handler, then the panel is shown again."""

    def __init__(self, panel, title: str, boxes, handler):
        super().__init__(title=title, timeout=LIFETIME)
        self.panel = panel
        self.handler = handler
        for one in boxes:
            self.add_item(one)

    async def on_submit(self, interaction: discord.Interaction):
        """Hands the typed values, in the order of the boxes, to the handler."""
        values = [one.value for one in self.children]
        await self.panel.act(self.handler, interaction, *values)

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        """Answers with the apology and logs."""
        await self.panel.on_error(interaction, error, None)


class Panel(LayoutView):
    """A settings panel; a system subclasses it, reads its data in `load` and lists its settings in `settings`."""

    title = ""
    intro = ""
    apology = WENT_WRONG
    # Whether the panel shows the Status line; a second panel that only lists entries turns it off.
    status = True

    def __init__(self, interaction: discord.Interaction):
        super().__init__(timeout=None)
        self.owner_id = interaction.user.id
        self.guild = interaction.guild
        self.on = False
        self.expired = False
        self.page = 0
        # How many handlers are running now; a question asked through `ask` does not count while it waits.
        self.running = 0
        self._state = interaction._state
        self._edit = None
        self._timer = None

    async def load(self) -> None:
        """Reads the system's settings for `self.guild` and sets `self.on`."""
        raise NotImplementedError

    def settings(self) -> list:
        """Gives the Setting lines to show for what `load` read."""
        return []

    def off_warning(self) -> str:
        """Gives the question asked before turning off, naming exactly what is deleted."""
        raise NotImplementedError

    async def turn_on(self, interaction: discord.Interaction) -> None:
        """Turns the system on in the server."""
        raise NotImplementedError

    async def turn_off(self, interaction: discord.Interaction) -> None:
        """Turns the system off in the server and deletes what `off_warning` named."""
        raise NotImplementedError

    @classmethod
    async def open(cls, interaction: discord.Interaction):
        """Answers with a fresh panel only the member sees, and gives it."""
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)
        panel = cls(interaction)
        await panel.load()
        panel.draw()
        sent = await interaction.followup.send(view=panel, ephemeral=True, wait=True)
        panel.keep(sent.edit)
        return panel

    def keep(self, edit) -> None:
        """Remembers how to edit the panel's message and restarts the time the panel stays usable."""
        if self.expired:
            return
        self._edit = edit
        if self._timer:
            self._timer.cancel()
        self._timer = asyncio.create_task(self.expire_later())

    async def expire_later(self) -> None:
        """Waits out the panel's lifetime, then disables its controls and says it expired."""
        await asyncio.sleep(LIFETIME)
        self.retire()
        self.draw()
        with contextlib.suppress(discord.HTTPException):
            await self._edit(view=self)

    def retire(self) -> None:
        """Ends the panel: no more presses are taken, the timer is dropped and discord.py lets go of the panel."""
        self.expired = True
        self.stop()
        self.forget()
        if self._timer and self._timer is not asyncio.current_task():
            self._timer.cancel()

    def forget(self) -> None:
        """Drops the panel's controls from discord.py's table of views, which keeps the nested ones of a LayoutView for good."""
        store = getattr(self._state, "_view_store", None)
        key = getattr(self, "_cache_key", None)
        if key is not None:
            getattr(store, "_views", {}).pop(key, None)

    def switch(self) -> Button:
        """Gives the Turn On or Turn Off button for the state the system is in."""
        if self.on:
            return self.button("Turn Off", self.ask_off, discord.ButtonStyle.danger)
        return self.button("Turn On", self.turn_on, discord.ButtonStyle.success)

    def shown_settings(self) -> list:
        """Gives the settings on the page being shown: all of them when they fit, else one page of them."""
        rows = self.settings()
        if len(rows) <= ROOM:
            return rows
        self.pages = -(-len(rows) // PAGE)
        self.page = max(0, min(self.page, self.pages - 1))
        return rows[self.page * PAGE : (self.page + 1) * PAGE]

    def pager(self) -> ActionRow:
        """Gives the row that turns the pages: Previous, where the member is, Next."""
        back = self.button("Previous", functools.partial(self.turn, -1))
        ahead = self.button("Next", functools.partial(self.turn, 1))
        back.disabled, ahead.disabled = self.page == 0, self.page == self.pages - 1
        here = Button(label=f"Page {self.page + 1} of {self.pages}", disabled=True)
        return ActionRow(back, here, ahead)

    async def turn(self, step: int, interaction: discord.Interaction) -> None:
        """Goes a page back or ahead."""
        self.page += step

    def draw(self) -> None:
        """Builds the panel's components from what `load` read; ValueError when Discord would refuse them."""
        self.clear_items()
        self.pages = 1
        frame = Container(accent_color=ON_COLOR if self.on else OFF_COLOR)
        frame.add_item(TextDisplay(f"## {self.title}\n{self.intro}".strip()))
        frame.add_item(Separator())
        state = f"**Status**\nTurned {'on' if self.on else 'off'}"
        if self.status:
            frame.add_item(Section(state, accessory=self.switch()))
        for setting in self.shown_settings():
            self.line(frame, setting)
        if self.pages > 1:
            frame.add_item(self.pager())
        self.add_item(frame)
        self.measure()
        if not self.expired:
            return
        frame.add_item(Separator())
        frame.add_item(TextDisplay(EXPIRED))
        for item in self.walk_children():
            if hasattr(item, "disabled"):
                item.disabled = True

    def line(self, frame: Container, setting: Setting) -> None:
        """Adds one setting: its name, its value cut to what fits, and its control."""
        text = f"**{setting.name}**\n{cut(f'{setting.value}')}"
        if isinstance(setting.control, Button):
            return frame.add_item(Section(text, accessory=setting.control))
        frame.add_item(TextDisplay(text))
        if setting.control:
            frame.add_item(ActionRow(setting.control))

    def measure(self) -> None:
        """Raises ValueError, for whoever writes the panel, when it would not fit one message once its expiry note is added."""
        parts = list(self.walk_children())
        text = sum(len(one.content) for one in parts if isinstance(one, TextDisplay))
        count, text = len(parts) + 2, text + len(EXPIRED)
        if count > COMPONENT_LIMIT or text > TEXT_LIMIT:
            raise ValueError(
                f"{type(self).__name__} has {count} components and {text} characters;"
                f" Discord takes {COMPONENT_LIMIT} and {TEXT_LIMIT}. Show fewer or"
                " shorter settings, or move some to a second panel (docs/panels.md)."
            )

    async def refresh(self, interaction: discord.Interaction = None) -> None:
        """Reads the settings again and redraws the panel; one that expired or was dismissed is sent again through `interaction`."""
        if not self.expired:
            await self.load()
            self.draw()
            try:
                await self._edit(view=self)
                return
            except discord.HTTPException as error:
                if error.status == 400:
                    raise
                self.retire()
        if interaction:
            await type(self).open(interaction)

    async def hold(self, interaction: discord.Interaction) -> None:
        """Acknowledges a press at once, so a slow save cannot fail it, and keeps it to edit the panel with."""
        await interaction.response.defer()
        self.keep(interaction.edit_original_response)

    @property
    def busy(self) -> bool:
        """Says whether a handler is running, which holds every other press and form."""
        return self.running > 0

    async def act(self, handler, interaction: discord.Interaction, *values) -> None:
        """Acknowledges a press or a sent form, runs its handler and shows the panel again; while another handler runs it is dropped with a word."""
        if self.busy:
            return await say(interaction, STILL_WORKING)
        await self.run(handler, interaction, *values)
        await self.refresh(interaction)

    async def run(self, handler, interaction, *values) -> None:
        """Acknowledges a press and runs its handler, holding other presses until it ends, so a double press saves once."""
        self.running += 1
        try:
            await self.hold(interaction)
            await handler(interaction, *values)
        finally:
            self.running -= 1

    async def ask(self, interaction, question: str, label: str = "Confirm"):
        """Asks the member to confirm from inside a handler, without holding the panel's other presses while the question is open; gives what `confirm()` gives."""
        self.running -= 1
        try:
            return await confirm(interaction, question, label)
        finally:
            self.running += 1

    async def pick(self, select, problem, handler, interaction) -> None:
        """Hands what was picked to its handler, unless the bot cannot use it: a role or channel, None when the select was cleared, a list from a select that takes several."""
        chosen = pickers.picked(interaction, select)
        several = chosen if isinstance(chosen, list) else [chosen] if chosen else []
        refusals = [found for found in map(problem, several) if found]
        if not refusals:
            return await self.act(handler, interaction, chosen)
        await self.hold(interaction)
        await say(interaction, "\n".join(refusals))
        await self.refresh(interaction)

    async def show_form(self, title, boxes, handler, interaction) -> None:
        """Opens a form; its answers reach the handler once it is sent."""
        await interaction.response.send_modal(Form(self, title, boxes, handler))

    async def ask_off(self, interaction: discord.Interaction) -> None:
        """Asks before turning the system off, then says it is off on the question's message."""
        press = await self.ask(interaction, self.off_warning(), "Turn Off")
        if press is None:
            return
        await press.response.defer()
        try:
            await self.turn_off(press)
            done = f"{YES} {self.title} turned off."
        except Exception as error:
            log.error("%s could not be turned off", self.title, exc_info=error)
            done = self.apology
        with contextlib.suppress(discord.HTTPException):
            await press.edit_original_response(content=done, view=None)

    def button(self, label, handler, style=discord.ButtonStyle.secondary, **options):
        """Gives a button that runs `handler(interaction)` and shows the panel again."""
        made = Button(label=label, style=style, **options)
        made.callback = functools.partial(self.act, handler)
        return made

    def form(self, label, title, boxes, handler, **options) -> Button:
        """Gives a button that asks for text in a modal and runs `handler(interaction, *typed)`."""
        made = Button(label=label, style=discord.ButtonStyle.secondary, **options)
        made.callback = functools.partial(self.show_form, title, boxes, handler)
        return made

    @staticmethod
    def still(current, find) -> list:
        """Gives the IDs set now that the server still has, so a deleted role or channel is not shown as picked."""
        several = isinstance(current, (list, tuple, set, frozenset))
        ids = (getattr(one, "id", one) for one in (current if several else [current]))
        return [one for one in ids if one and find(one)]

    def role_select(self, handler, current=None, assignable=True, **options):
        """Gives a role select that runs `handler(interaction, role or None)`, or with a list of roles when `max_values` is above 1; a role the bot cannot give is refused when `assignable`."""
        made = pickers.role_select(self.still(current, self.guild.get_role), **options)

        def problem(role):
            return pickers.role_problem(role, self.guild.me) if assignable else None

        made.callback = functools.partial(self.pick, made, problem, handler)
        return made

    def channel_select(self, handler, current=None, needs=pickers.SEND, **options):
        """Gives a channel select that runs `handler(interaction, channel or None)`, or with a list of channels when `max_values` is above 1; a channel the bot lacks `needs` in is refused."""
        find = self.guild.get_channel_or_thread
        made = pickers.channel_select(self.still(current, find), **options)

        def problem(channel):
            return pickers.channel_problem(channel, self.guild.me, needs)

        made.callback = functools.partial(self.pick, made, problem, handler)
        return made

    def choice(self, handler, choices: dict, current=None, **options) -> Select:
        """Gives a menu of `{value: label}` that runs `handler(interaction, value)`, showing the value set now."""
        made = Select(
            options=[
                discord.SelectOption(label=label, value=value, default=value == current)
                for value, label in choices.items()
            ],
            **options,
        )

        async def chosen(interaction):
            await self.act(handler, interaction, made.values[0])

        made.callback = chosen
        return made

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        """Lets only the member who opened the panel use it, and says so when a handler is still running."""
        if interaction.user.id != self.owner_id:
            await say(interaction, NOT_YOURS)
            return False
        busy = self.busy
        if busy:
            await say(interaction, STILL_WORKING)
        return not busy

    async def on_error(self, interaction: discord.Interaction, error: Exception, item):
        """Answers a failed press with the apology and keeps the details in the log."""
        log.error("%s panel failed", self.title, exc_info=error)
        with contextlib.suppress(discord.HTTPException):
            await say(interaction, self.apology)


async def setup(bot) -> None:
    """Nothing to load; every file under `shared/` is loaded as an extension."""
