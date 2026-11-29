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
    Checkbox,
    Container,
    FileUpload,
    Label,
    LayoutView,
    Modal,
    RadioGroup,
    Section,
    Select,
    Separator,
    TextDisplay,
    TextInput,
)

from . import pickers
from .replies import (
    NO,
    NOT_YOURS,
    WENT_WRONG,
    YES,
    confirm,
    failed,
    say,
    switch_off,
)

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
# The marks before On and Off under a panel's title, and on a tab that stands for something on or off.
ON_DOT, OFF_DOT = YES, NO
# What a panel with nothing to show says while its system is off.
START = "Press **Turn On** to set it up."
BACK = "↩️"
# The title of the form that jumps to a page.
JUMP = "Jump to Page"
# The marks on the page buttons: to the first page, a page back, a page ahead, to the last page.
FIRST_EMOJI = "<:fastbackward:1351972112696479824>"
PREVIOUS_EMOJI = "<:backarrow:1351972111010369618>"
NEXT_EMOJI = "<:rightarrow:1351972116819480616>"
LAST_EMOJI = "<:fastforward:1351972114433048719>"
# How a button's label starts when it is green, and when it is red.
GREEN, RED = ("Add", "Turn On"), ("Remove", "Turn Off")
LARGE = discord.SeparatorSpacing.large
# The longest explanation Discord shows under the first box of a form.
HINT_LIMIT = 100

log = logging.getLogger("shared")


@dataclasses.dataclass
class Setting:
    """One line of a panel: a setting's name, its value in words and the control that changes it."""

    name: str
    value: str
    # One button or select, or a list of them.
    control: object = None
    # Whether it is a group of its own, as an entry of a list is: its notes and controls come right under it.
    alone: bool = False


@dataclasses.dataclass
class Heading:
    """A small heading that starts a new group of settings, with the group's controls under it."""

    text: str


@dataclasses.dataclass
class Note:
    """One sentence in italics under the settings listed before it."""

    text: str


def box(label: str, default: str = "", long: bool = False, **options) -> TextInput:
    """Gives one text box of a form, filled with the value set now."""
    style = discord.TextStyle.paragraph if long else discord.TextStyle.short
    return TextInput(label=label, default=default or None, style=style, **options)


def cut(value: str) -> str:
    """Gives a value short enough to show, ending before a mention, emoji or timestamp it would break."""
    if len(value) <= VALUE_LIMIT:
        return value
    kept = value[: VALUE_LIMIT - 1]
    if kept.rfind("<") > kept.rfind(">"):
        kept = kept[: kept.rfind("<")]
    return f"{kept.rstrip()}…"


def written(setting: Setting) -> str:
    """Gives a setting as one line, its name beside its value; a setting without a name is its value alone."""
    value = cut(f"{setting.value}")
    return f"**{setting.name}:** {value}" if setting.name else value


def page_of(page: int, pages: int) -> str:
    """Gives where a member is in a paged list, counting from one."""
    return f"{page + 1} / {pages}"


def landed(typed: str, page: int, pages: int) -> int:
    """Gives the page a member asked to jump to, the nearest end for a number past it, or the open page when no number was typed."""
    typed = typed.strip()
    return max(0, min(int(typed) - 1, pages - 1)) if typed.isdecimal() else page


def page_box(page: int, pages: int) -> TextInput:
    """Gives the box of the form that jumps to a page, filled with the open one."""
    return box(f"Page Number (1 to {pages})", f"{page + 1}", max_length=6)


class Jump(Modal, title=JUMP):
    """The form behind a list's page count: the page typed goes to `go(page, interaction)`."""

    def __init__(self, page: int, pages: int, go):
        super().__init__(timeout=LIFETIME)
        self.page, self.pages, self.go = page, pages, go
        self.box = page_box(page, pages)
        self.add_item(self.box)

    async def on_submit(self, interaction: discord.Interaction):
        """Turns to the page that was typed."""
        await self.go(landed(self.box.value, self.page, self.pages), interaction)

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        """Answers with the apology and logs."""
        await failed(interaction, error)


def state(on: bool) -> str:
    """Gives On or Off behind its mark, the way every panel writes a setting that is a switch."""
    return f"{ON_DOT} On" if on else f"{OFF_DOT} Off"


def tone(label: str) -> discord.ButtonStyle:
    """Gives the color a button has for what it does: green when its first words are Add or Turn On, red when they are Remove or Turn Off, gray otherwise; a label a server wrote gets its style from the caller, never from here."""
    for verbs, style in (
        (GREEN, discord.ButtonStyle.success),
        (RED, discord.ButtonStyle.danger),
    ):
        if any(label == verb or (label or "").startswith(f"{verb} ") for verb in verbs):
            return style
    return discord.ButtonStyle.secondary


def packed(controls) -> list:
    """Gives controls as rows in their order: each select alone, buttons five to a row with the red ones last."""
    rows, buttons = [], []

    def close():
        buttons.sort(key=lambda one: one.style is discord.ButtonStyle.danger)
        rows.extend(
            ActionRow(*buttons[at : at + 5]) for at in range(0, len(buttons), 5)
        )
        buttons.clear()

    for one in controls:
        if isinstance(one, Button):
            buttons.append(one)
            continue
        close()
        rows.append(ActionRow(one))
    close()
    return rows


def named(label: str, control, hint: str = "") -> Label:
    """Gives a control of a form under its name, with one short line about it when `hint` is given."""
    return Label(text=label, description=hint[:HINT_LIMIT] or None, component=control)


def radio(label: str, choices: dict, current=None, hint: str = "") -> Label:
    """Gives a pick of one from up to ten `{value: label}` in a form, with the value set now picked."""
    options = [
        discord.RadioGroupOption(label=shown, value=value, default=value == current)
        for value, shown in choices.items()
    ]
    return named(label, RadioGroup(options=options), hint)


def menu(label: str, choices: dict, current=None, hint: str = "") -> Label:
    """Gives a pick of one from up to 25 `{value: label}` in a form, as a menu showing the value set now."""
    options = [
        discord.SelectOption(label=shown, value=value, default=value == current)
        for value, shown in choices.items()
    ]
    return named(label, Select(options=options, required=True), hint)


def tick(label: str, on: bool = False, hint: str = "") -> Label:
    """Gives a yes or no of a form as one checkbox, ticked when it is on now."""
    return named(label, Checkbox(default=bool(on)), hint)


def file(label: str, hint: str = "", required: bool = True) -> Label:
    """Gives a place for one uploaded file in a form; one that is not required may be left empty."""
    field = FileUpload(required=required, min_values=int(required), max_values=1)
    return named(label, field, hint)


def answer(one):
    """Gives what a member put into one part of a sent form: the text of a box, the value picked in a `radio` or `menu` ("" when none), True or False for a `tick`, the `discord.Attachment` of a `file` (None when none)."""
    control = one.component if isinstance(one, Label) else one
    if isinstance(control, FileUpload):
        return control.values[0] if control.values else None
    if isinstance(control, Select):
        return f"{control.values[0]}" if control.values else ""
    value = control.value
    return value if isinstance(control, Checkbox) else value or ""


class Form(Modal):
    """A panel's modal: what was typed goes to a handler, then the panel is shown again."""

    def __init__(self, panel, title: str, boxes, handler, hint: str = None):
        super().__init__(title=title, timeout=LIFETIME)
        self.panel = panel
        self.handler = handler
        self.boxes = list(boxes)
        mixed = any(isinstance(one, Label) for one in self.boxes)
        for at, one in enumerate(self.boxes):
            plain = (hint or mixed) and isinstance(one, TextInput)
            told = hint if at == 0 and hint else ""
            self.add_item(self.explained(one, told) if plain else one)

    @staticmethod
    def explained(one: TextInput, hint: str) -> Label:
        """Gives a box under its name, with the form's explanation in small text when it is given."""
        inner = one._underlying
        one.named = inner.label or getattr(one, "named", "")
        inner.label = None
        return named(one.named, one, hint)

    async def on_submit(self, interaction: discord.Interaction):
        """Hands the typed values, in the order of the boxes, to the handler."""
        values = [answer(one) for one in self.boxes]
        await self.panel.act(self.handler, interaction, *values)

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        """Answers with the apology and logs."""
        await self.panel.on_error(interaction, error, None)


class Kept:
    """A view whose older drawings stay answered on discord.py 2.7, which otherwise forgets every control a redraw leaves out; put it before the view class."""

    def _get_snapshot_diff(self) -> None:
        """Keeps discord.py 2.7 listening to the controls of older drawings of the view, as 2.6 did."""
        return None

    def _start_listening_from_store(self, store) -> None:
        """Remembers discord.py's table of views, so that stopping can take the view out of it."""
        self._store = store
        super()._start_listening_from_store(store)

    def stop(self) -> None:
        """Stops the view and takes every drawing of it out of discord.py's table, which would keep them all for good."""
        super().stop()
        store, key = getattr(self, "_store", None), getattr(self, "_cache_key", None)
        if store is not None and key is not None:
            store._views.pop(key, None)
            store._synced_message_views.pop(key, None)

    def clear_items(self):
        """Empties the view but keeps its old controls tied to it, so a press on an older drawing is still answered on discord.py 2.7."""
        shown = list(self.walk_children())
        super().clear_items()
        for one in shown:
            one._view = self
        return self


class Panel(Kept, LayoutView):
    """A settings panel; a system subclasses it, reads its data in `load` and lists its settings in `settings`."""

    title = ""
    # A standard emoji, or one of the bot's own, shown before the title.
    emoji = ""
    intro = ""
    # Words after On or Off under the title, such as "in <#channel>".
    scope = ""
    # What the panel says while the system is off and it has no settings to show.
    start = START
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
        self.pages = 1
        # How many handlers are running now; a question asked through `ask` does not count while it waits.
        self.running = 0
        self._state = interaction._state
        self._edit = None
        self._timer = None
        # The panel this one was opened from, in the same message; Back shows it again.
        self.origin = None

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
        """Waits out the panel's lifetime, then disables its controls where they are."""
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
        if self.origin:
            self.origin.retire()

    def forget(self) -> None:
        """Drops the panel's controls from discord.py's table of views, which keeps the nested ones of a LayoutView for good."""
        store = getattr(self._state, "_view_store", None)
        key = getattr(self, "_cache_key", None)
        if key is not None:
            getattr(store, "_views", {}).pop(key, None)

    def switch(self) -> Button:
        """Gives the Turn On or Turn Off button for the state the system is in."""
        return self.toggle(self.on, self.turn_on, self.ask_off)

    def toggle(self, on: bool, turn_on, turn_off, what: str = "") -> Button:
        """Gives the button that turns `what` on or off, for the state it is in; without `what` it is the system's own."""
        if on:
            return self.button(f"Turn Off {what}".strip(), turn_off, emoji=OFF_DOT)
        return self.button(f"Turn On {what}".strip(), turn_on, emoji=ON_DOT)

    def tabs(self) -> list:
        """Gives the bottom row: a `tab` for each page of the panel, or the way `back` from a page opened inside it."""
        return []

    def tab(self, label: str, handler, opened: bool = False, emoji=None) -> Button:
        """Gives the button of one page for the bottom row; the page that is open is the colored one."""
        style = discord.ButtonStyle.primary if opened else discord.ButtonStyle.secondary
        return self.button(label, handler, style, emoji=emoji)

    def back(self, handler, label: str = "Back") -> Button:
        """Gives the button for the bottom row that leaves a page opened inside the panel."""
        return self.button(label, handler, emoji=BACK)

    def opens(self, label: str, panel) -> Button:
        """Gives a button that shows another panel, a `Panel` subclass, in this one's message; its Back comes back here."""
        made = Button(label=label, style=discord.ButtonStyle.secondary)
        made.callback = functools.partial(self.enter, panel)
        return made

    async def enter(self, panel, interaction: discord.Interaction) -> None:
        """Shows another panel in this one's message and waits behind it, without a timer of its own; other presses are held meanwhile, so a double press opens one."""
        self.running += 1
        try:
            await interaction.response.defer()
            opened = panel(interaction)
            opened.origin = self
            await opened.load()
            opened.draw()
            if self._timer:
                self._timer.cancel()
            await interaction.edit_original_response(view=opened)
            opened.keep(interaction.edit_original_response)
        finally:
            self.running -= 1

    async def leave(self, interaction: discord.Interaction) -> None:
        """Goes back to the panel this one was opened from, read again, and ends this one; a second press on Back does nothing more."""
        await interaction.response.defer()
        origin, self.origin = self.origin, None
        if origin is None:
            return
        self.running += 1
        try:
            self.retire()
            await origin.load()
            origin.draw()
            await interaction.edit_original_response(view=origin)
            origin.keep(interaction.edit_original_response)
        finally:
            self.running -= 1

    def way_back(self) -> list:
        """Gives the bottom row of a panel opened from another that has no tabs of its own: Back to that panel."""
        if not self.origin:
            return []
        made = Button(label="Back", style=discord.ButtonStyle.secondary, emoji=BACK)
        made.callback = self.leave
        return [made]

    def shown_settings(self) -> list:
        """Gives what is on the page being shown: everything when the settings fit, else one page of them, each heading with the setting after it and each note with the one before."""
        rows = self.settings()
        count = sum(isinstance(row, Setting) for row in rows)
        if count <= ROOM:
            return rows
        self.pages = -(-count // PAGE)
        self.page = max(0, min(self.page, self.pages - 1))
        shown, seen = [], 0
        for row in rows:
            at = seen - 1 if isinstance(row, Note) and seen else seen
            if at // PAGE == self.page:
                shown.append(row)
            seen += isinstance(row, Setting)
        return shown

    def pager(self) -> ActionRow:
        """Gives the row that turns the pages, the same in every list: first, back, where the member is, ahead, last; the middle one asks for a page to jump to."""
        last = self.pages - 1
        row = ActionRow()
        for emoji, page in (
            (FIRST_EMOJI, 0),
            (PREVIOUS_EMOJI, self.page - 1),
            (None, None),
            (NEXT_EMOJI, self.page + 1),
            (LAST_EMOJI, last),
        ):
            if emoji:
                made = self.button(
                    None, functools.partial(self.turn, page), emoji=emoji
                )
                made.disabled = page == self.page or not 0 <= page <= last
            else:
                boxes = [page_box(self.page, self.pages)]
                made = self.form(page_of(self.page, self.pages), JUMP, boxes, self.jump)
            row.add_item(made)
        return row

    async def jump(self, interaction: discord.Interaction, typed: str) -> None:
        """Goes to the page typed in the form."""
        await self.turn(landed(typed, self.page, self.pages), interaction)

    async def turn(self, page: int, interaction: discord.Interaction) -> None:
        """Goes to a page."""
        self.page = page

    def accent(self) -> discord.Color:
        """Gives the color of the panel's edge: green while the system is on."""
        return ON_COLOR if self.on else OFF_COLOR

    def draw(self) -> None:
        """Builds the panel's components from what `load` read; ValueError when Discord would refuse them."""
        self.clear_items()
        self.pages = 1
        frame = Container(accent_color=self.accent())
        for item in self.parts():
            frame.add_item(item)
        self.add_item(frame)
        self.measure()
        if self.expired:
            switch_off(self)

    def parts(self) -> list:
        """Gives the panel from top to bottom: the title with the switch, the settings in groups with their controls, the pages, and the tabs under the divider."""
        parts = self.head()
        blocks = self.blocks(self.shown_settings())
        if blocks:
            parts.append(Separator())
        elif self.status and not self.on and self.start:
            parts.append(TextDisplay(self.start))
        for text, rows in blocks:
            shown = TextDisplay(text) if isinstance(text, str) else text
            parts += [shown] if text else []
            parts += rows
        if self.pages > 1:
            parts.append(self.pager())
        tabs = self.tabs() or self.way_back()
        if tabs:
            parts.append(Separator(spacing=LARGE))
            parts.append(ActionRow(*tabs))
        return parts

    def head(self) -> list:
        """Gives the top of the panel: the title, On or Off beside the switch, and what the system does."""
        title = f"## {self.emoji} {self.title}".replace("##  ", "## ")
        if not self.status:
            return [TextDisplay(f"{title}\n{self.intro}".strip())]
        state = f"{ON_DOT} **On**" if self.on else f"{OFF_DOT} **Off**"
        state = f"{state} {self.scope}".strip()
        top = Section(f"{title}\n{state}", accessory=self.switch())
        return [top, TextDisplay(self.intro)] if self.intro else [top]

    def blocks(self, entries) -> list:
        """Gives the groups of settings as (text, rows of controls): a line per setting, a plain text as it is, then the group's controls. An entry alone with one button is (Section, no rows), the button beside its line; so is every entry with one button once two of the buttons read the same, which a row could not tell apart."""
        made, closed = [([], [])], False
        labels = [
            entry.control.label
            for entry in entries
            if isinstance(entry, Setting) and isinstance(entry.control, Button)
        ]
        listed = len(set(labels)) < len(labels)
        for entry in entries:
            if isinstance(entry, Heading):
                made.append(([f"### {entry.text}"], []))
            elif isinstance(entry, Note):
                made[-1][0].append(f"*{entry.text}*")
            elif isinstance(entry, str):
                made[-1][0].append(entry)
            else:
                button = isinstance(entry.control, Button)
                alone = entry.alone or button and listed
                beside = alone and button
                if (alone or closed) and (made[-1][1] or beside and made[-1][0]):
                    made.append(([], []))
                closed = alone
                made[-1][0].append(written(entry))
                control = entry.control
                several = isinstance(control, (list, tuple))
                made[-1][1].extend(
                    [(control,)]
                    if beside
                    else control if several else [control] if control else []
                )
        return [
            self.block("\n".join(lines), controls)
            for lines, controls in made
            if lines or controls
        ]

    @staticmethod
    def block(text: str, controls: list) -> tuple:
        """Gives one group as (text, rows), or as (Section, no rows) when its one control goes beside its text."""
        if controls and isinstance(controls[0], tuple):
            return Section(text, accessory=controls[0][0]), []
        return text, packed(controls)

    def measure(self) -> None:
        """Raises ValueError, for whoever writes the panel, when it would not fit one message."""
        parts = list(self.walk_children())
        text = sum(len(one.content) for one in parts if isinstance(one, TextDisplay))
        count = len(parts)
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
            first = self
            while first.origin:
                first = first.origin
            await type(first).open(interaction)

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

    async def show_form(self, title, boxes, handler, interaction, hint=None) -> None:
        """Opens a form; its answers reach the handler once it is sent."""
        await interaction.response.send_modal(Form(self, title, boxes, handler, hint))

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

    def button(self, label, handler, style=None, **options):
        """Gives a button that runs `handler(interaction)` and shows the panel again; its color is its label's `tone` unless `style` is given."""
        made = Button(label=label, style=style or tone(label), **options)
        made.callback = functools.partial(self.act, handler)
        return made

    def form(self, label, title, boxes, handler, hint=None, **options) -> Button:
        """Gives a button that asks for text in a modal and runs `handler(interaction, *typed)`; `hint` explains the setting under the first box."""
        made = Button(label=label, style=tone(label), **options)
        made.callback = functools.partial(
            self.show_form, title, boxes, handler, hint=hint
        )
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
