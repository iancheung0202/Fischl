"""The /ticket panels builder: one panel that lists a server's ticket panels and creates, edits, posts and deletes them."""

import asyncio
import contextlib
import functools
import importlib
import re
import typing
import uuid
import weakref

import discord
from discord.ui import Container, Separator, TextDisplay
from firebase_admin import db

from ..Utility import designer
from ..Utility import embed as editing
from ..Utility import panels
from ..Utility.replies import NO, WENT_WRONG, YES, log, say


def tickets():
    """Gives the tickets file the bot has loaded now; looked up at each use, since loading it as an extension makes a fresh copy."""
    return importlib.import_module(f"{__package__}.tickets")


class Kind(typing.NamedTuple):
    """One type of panel: its names in sentences, where its choices are stored and how many it holds."""

    name: str
    noun: str
    key: str
    limit: int
    label_limit: int
    about: str


KINDS = {
    "button": Kind(
        "Button Panel",
        "Button",
        "buttons",
        5,
        80,
        "A message with up to 5 buttons, one for each kind of ticket.",
    ),
    "dropdown": Kind(
        "Dropdown Panel",
        "Option",
        "options",
        25,
        100,
        "A message with one menu of up to 25 options, one for each kind of ticket.",
    ),
}
PANEL_LIMIT = 25
NAME_LIMIT = 100
# The longest stored name or text shown on one line.
SHOWN = 40
# The parts of a panel's message the designer edits; the buttons and the menu are added when it is posted.
PARTS = (
    "title",
    "description",
    "color",
    "image",
    "thumbnail",
    "footer",
    "footer_icon",
    "author",
    "author_icon",
    "fields",
)
# What I need in a channel to post a panel there, and the channels that take messages.
POSTING = ("view_channel", "send_messages", "embed_links")
PLACES = (
    discord.ChannelType.text,
    discord.ChannelType.news,
    discord.ChannelType.voice,
    discord.ChannelType.stage_voice,
)
OTHER_COLORS = {"gray": "grey"}
CUSTOM_EMOJI = re.compile(r"<a?:\w{2,32}:\d{15,22}>")
KEYCAP = "\u20e3"
INTRO = (
    "A ticket panel is a message with buttons or a menu that members open tickets"
    " from. Build one here, then post it in a channel."
)
TICKETS_OFF = (
    "\n*Tickets aren't set up in this server yet, so a posted panel can't open"
    " tickets. An admin can set them up with {}.*"
)
UNNAMED = "Unnamed panel"
PANEL_GONE = f"{NO} That panel no longer exists."
CHANGED = f"{NO} This panel was changed somewhere else. Check it and try again."
NO_NAME = f"{NO} Type a name for the panel."
NO_LABEL = f"{NO} Type a label."
BAD_COLOR = f"{NO} A button can be green, blue, red or grey."
BAD_EMOJI = (
    f"{NO} I can't read **{{}}** as an emoji. Paste one emoji, or leave the box"
    " empty."
)
# Discord's error code for a message with nothing in it.
EMPTY_MESSAGE = 50006
NEEDS_MESSAGE = (
    f"{NO} Discord refused this panel because it has no message. Press **Edit"
    " Message** and write one first."
)
REFUSED = (
    f"{NO} Discord refused this panel. Check that every emoji is one I can use and"
    " that the image links in its message work."
)
LOST = (
    f"{NO} I couldn't find the posted message, so it was probably deleted. Your"
    " change is saved. Post the panel again under **Posted Message**."
)
LOST_HERE = (
    f"{NO} I couldn't find the posted message from this channel. Your change is"
    " saved. Run {} in the channel the panel is in, or post it"
    " again under **Posted Message**."
)
NOT_MINE = (
    f"{NO} I can't edit the posted message. Your change is saved. Post the panel"
    " again under **Posted Message**."
)


class Refused(Exception):
    """What was typed cannot be used; its text is the sentence to show."""


def blank_embed() -> dict:
    """Gives the embed settings a new panel starts with."""
    return designer.blank()["embed_data"]


def new_panel(kind: str, name: str) -> dict:
    """Gives a panel the way it is saved before anything is added to it."""
    return {
        "embed": blank_embed(),
        "options": [],
        "buttons": [],
        "message_id": None,
        "channel_id": None,
        "type": kind,
        "name": name,
        "created_at": tickets().now().isoformat(),
    }


def embed_data(record: dict) -> dict:
    """Gives a saved panel's embed settings, with every part an old record left out."""
    data = blank_embed()
    for key, value in (record.get("embed") or {}).items():
        if isinstance(data.get(key), dict) and isinstance(value, dict):
            data[key].update(value)
        else:
            data[key] = value
    return data


def embed_of(record: dict):
    """Gives the embed a saved panel is posted with, or None when nothing is written."""
    message = {"embed_data": embed_data(record)}
    return editing.EmbedEditor.from_dict(None, None, message).to_embed()


def choices_of(kind: str, record: dict) -> list:
    """Gives a saved panel's buttons or options as they are stored."""
    stored = record.get(KINDS[kind].key) or []
    return [dict(one) for one in stored if isinstance(one, dict)]


def cut(text, limit=SHOWN) -> str:
    """Gives a stored text on one line, short enough to show."""
    text = " ".join(f"{text}".split())
    return text if len(text) <= limit else f"{text[: limit - 1].rstrip()}…"


def plain(text, limit=SHOWN) -> str:
    """Gives a stored text cut short, with its markdown shown as typed."""
    return discord.utils.escape_markdown(cut(text, limit))


def plural(count: int, noun: str) -> str:
    """Gives a count with its noun, so "1 button" and "2 buttons"."""
    return f"{count} {noun}{'' if count == 1 else 's'}"


def labels_of(choices: list, room: int = 200) -> str:
    """Gives the labels of a panel's choices in bold, as many as fit, then how many more there are."""
    shown = []
    for one in choices:
        label = f"**{plain(one.get('label', ''))}**"
        if sum(map(len, shown)) + len(label) > room:
            break
        shown.append(label)
    more = len(choices) - len(shown)
    return ", ".join(shown + ([f"{more} more"] if more else []))


def typed_over(typed: str, kept: str, limit: int) -> str:
    """Gives what was typed, or the stored text when its box showed it cut short and it was left as it was."""
    return kept if len(kept) > limit and typed == kept[:limit] else typed


def is_emoji(text: str) -> bool:
    """Says whether a typed text can be one emoji: a custom one as Discord writes it, or one made of emoji characters."""
    if CUSTOM_EMOJI.fullmatch(text):
        return True
    keycap = len(text) <= 3 and text.endswith(KEYCAP)
    return len(text) <= 16 and (keycap or all(ord(one) > 127 for one in text))


def shown_emoji(choice: dict) -> str:
    """Gives a choice's emoji with a space after it, or nothing when it has none I can show."""
    emoji = f"{choice.get('emoji') or ''}"
    return f"{emoji} " if emoji and is_emoji(emoji) else ""


def boxes(kind: str, choice: dict) -> list:
    """Gives the boxes of the form for a button or an option, filled with what is stored."""
    info = KINDS[kind]

    def filled(name, limit):
        return f"{choice.get(name) or ''}"[:limit]

    first = [
        panels.box(
            f"{info.noun} Label",
            filled("label", info.label_limit),
            max_length=info.label_limit,
        )
    ]
    if kind == "dropdown":
        first.append(
            panels.box(
                "Description under the Label",
                filled("description", 100),
                required=False,
                max_length=100,
            )
        )
    first.append(
        panels.box("Emoji", filled("emoji", 60), required=False, max_length=60)
    )
    if kind == "button":
        first.append(
            panels.box(
                "Color, one of green, blue, red or grey",
                filled("color", 10) or "grey",
                max_length=10,
            )
        )
    return first + [
        panels.box(
            "Opening Message, shown in the new ticket",
            filled("opening_message", tickets().OPENING_LIMIT),
            long=True,
            required=False,
            max_length=tickets().OPENING_LIMIT,
        ),
        panels.box(
            "Closing Message, sent when it closes",
            filled("closing_message", tickets().CLOSING_LIMIT),
            long=True,
            required=False,
            max_length=tickets().CLOSING_LIMIT,
        ),
    ]


def typed_choice(kind: str, old: dict, values) -> dict:
    """Gives the button or option a sent form describes, the way it is saved; Refused when a box cannot be used."""
    info = KINDS[kind]

    def kept(name, typed, limit):
        return typed_over(typed.strip(), f"{old.get(name) or ''}", limit)

    label, *middle, opening, closing = values
    label = kept("label", label, info.label_limit)
    if not label:
        raise Refused(NO_LABEL)
    emoji = kept("emoji", middle[-1 if kind == "dropdown" else 0], 60)
    if emoji and not is_emoji(emoji):
        raise Refused(BAD_EMOJI.format(plain(emoji)))
    made = {**old, "label": label, "emoji": emoji}
    if kind == "dropdown":
        made["value"] = label
        made["description"] = kept("description", middle[0], 100)
    else:
        color = middle[1].strip().lower()
        color = OTHER_COLORS.get(color, color)
        if color not in tickets().BUTTON_STYLES:
            raise Refused(BAD_COLOR)
        made["color"], made["style"] = color, tickets().BUTTON_STYLES[color].value
    made["opening_message"] = kept("opening_message", opening, tickets().OPENING_LIMIT)
    made["closing_message"] = kept("closing_message", closing, tickets().CLOSING_LIMIT)
    return made


async def finish(press: discord.Interaction, text: str) -> None:
    """Writes the outcome over a confirm question."""
    with contextlib.suppress(discord.HTTPException):
        await press.edit_original_response(content=text, view=None)


def alone(handler):
    """Makes a handler read and change the opened panel with nobody else's change in between, by holding the panel's lock while it runs."""

    @functools.wraps(handler)
    async def held(self, *values):
        key = self.opened
        async with self.queue(self.path(*key) if key else ""):
            if self.opened == key:
                return await handler(self, *values)
            press = next(one for one in values if isinstance(one, discord.Interaction))
            await say(press, CHANGED)

    return held


class PanelsPanel(panels.Panel):
    """The /ticket panels panel: the list of panels, one panel's settings, or its buttons or options."""

    title = LISTING = "Ticket Panels"
    emoji = "🎟️"
    intro = INTRO
    status = False

    def __init__(self, interaction: discord.Interaction):
        super().__init__(interaction)
        # The type and ID of the panel whose settings are shown; None shows the list.
        self.opened = None
        # Whether the opened panel's buttons or options are shown in place of its settings.
        self.choosing = False
        self.saved = {kind: {} for kind in KINDS}
        self.client = interaction.client
        # How the running bot's own commands are written, filled in by `load`.
        self.command = self.settings_command = ""

    def path(self, kind: str, panel_id: str = "") -> str:
        """Gives where the server's panels of one type, or one of them, are kept."""
        return f"Ticket Panels/{self.guild.id}/{kind}/{panel_id}".rstrip("/")

    def queue(self, path: str) -> asyncio.Lock:
        """Gives the lock that lets one change at a time reach a stored panel, whoever's copy of this panel it comes from; kept on the bot."""
        turns = vars(self.client).setdefault(
            "ticket_panel_turns", weakref.WeakValueDictionary()
        )
        return turns.setdefault(path, asyncio.Lock())

    async def load(self) -> None:
        """Reads the server's saved panels and whether tickets are set up."""
        self.command = await tickets().mention(self.client, "panels")
        self.settings_command = await tickets().mention(self.client, "settings")
        saved = await tickets().read(f"Ticket Panels/{self.guild.id}")
        saved = saved if isinstance(saved, dict) else {}
        for kind in KINDS:
            found = saved.get(kind)
            self.saved[kind] = found if isinstance(found, dict) else {}
        _, config = await tickets().server_config(self.guild.id)
        if self.opened and self.opened[1] not in self.saved[self.opened[0]]:
            self.show(None)
        self.title, about = self.LISTING, INTRO
        if self.opened:
            kind, panel_id = self.opened
            name = plain(self.saved[kind][panel_id].get("name") or UNNAMED)
            self.title = cut(name, NAME_LIMIT)
            about = (
                f"The {KINDS[kind].noun.lower()}s of this panel."
                if self.choosing
                else f"{KINDS[kind].name}. Only staff see the name."
            )
        off = "" if config else TICKETS_OFF.format(self.settings_command)
        self.intro = about + off

    def tabs(self) -> list:
        """Gives the way back: from a panel to the list, from its buttons or options to the panel."""
        if not self.opened:
            return []
        return [self.back(self.close_choices if self.choosing else self.close_panel)]

    def show(self, opened, choosing: bool = False) -> None:
        """Changes what the panel shows: the list, one panel, or its buttons or options."""
        self.opened, self.choosing, self.page = opened, choosing, 0

    def settings(self) -> list:
        """Lists the panels, the opened panel's settings, or its buttons or options."""
        if not self.opened:
            return self.list_rows()
        kind, panel_id = self.opened
        record = self.saved[kind][panel_id]
        if self.choosing:
            return self.choice_rows(kind, record)
        return self.panel_rows(kind, record)

    def where(self, record: dict, link: bool = False) -> str:
        """Says where a panel is posted, or that it is not."""
        message, channel = record.get("message_id"), record.get("channel_id")
        if not message:
            return "Not posted yet."
        if not channel:
            return "Posted."
        if self.guild.get_channel(channel) is None:
            return "Posted in a channel that no longer exists."
        if not link:
            return f"Posted in <#{channel}>."
        url = f"https://discord.com/channels/{self.guild.id}/{channel}/{message}"
        return f"Posted in <#{channel}>, [view message]({url})."

    def list_rows(self) -> list:
        """Lists the two types with their Add button, then every saved panel."""
        rows = []
        for kind, info in KINDS.items():
            count = len(self.saved[kind])
            add = self.form(
                f"Add {info.name}",
                f"New {info.name}",
                [panels.box("Panel Name", max_length=NAME_LIMIT)],
                functools.partial(self.add_panel, kind),
            )
            add.disabled = count >= PANEL_LIMIT
            rows.append(
                panels.Setting(
                    f"{info.name}s",
                    f"{count} of {PANEL_LIMIT} saved. {info.about}",
                    add,
                )
            )
        for kind, info in KINDS.items():
            for panel_id, record in self.saved[kind].items():
                count = len(choices_of(kind, record))
                rows.append(
                    panels.Setting(
                        plain(record.get("name") or UNNAMED),
                        f"{info.name} with {plural(count, info.noun.lower())}."
                        f" {self.where(record)}",
                        self.button(
                            "Edit",
                            functools.partial(self.open_panel, (kind, panel_id)),
                        ),
                    )
                )
        return rows

    def panel_rows(self, kind: str, record: dict) -> list:
        """Lists one panel's name, message, buttons or options and posted message, then Duplicate and Remove."""
        info = KINDS[kind]
        name = f"{record.get('name') or ''}"
        choices = choices_of(kind, record)
        title = embed_data(record).get("title")
        if embed_of(record) is None:
            written = "Nothing written yet."
        elif title:
            written = f"Titled **{plain(title)}**. Opens with a preview."
        else:
            written = "Opens with a preview."
        offered = f"{len(choices)} of {info.limit}"
        offered = (
            f"{offered}, {labels_of(choices)}"
            if choices
            else f"{offered}. Add one to post."
        )
        typed = [panels.box("Panel Name", name[:NAME_LIMIT], max_length=NAME_LIMIT)]
        copy = [panels.box("Name of the Copy", max_length=NAME_LIMIT)]
        posted = bool(record.get("message_id"))
        rows = [
            panels.Setting(
                "Name",
                plain(name or UNNAMED),
                self.form("Change Name", "Panel Name", typed, self.rename),
            ),
            panels.Setting(
                "Message",
                written,
                self.button("Edit Message", self.edit_message),
            ),
            panels.Setting(
                f"{info.noun}s",
                offered,
                self.button(f"Manage {info.noun}s", self.open_choices),
            ),
            panels.Setting(
                "Posted Message",
                self.where(record, link=True),
                self.channel_select(
                    self.post,
                    needs=POSTING,
                    types=PLACES,
                    placeholder="Select a channel to post in",
                    clearable=False,
                ),
            ),
            panels.Note(
                "Selecting a channel posts the panel there. A copy posted before"
                " stays where it is and no longer updates."
            ),
        ]
        if posted:
            rows.append(
                panels.Setting(
                    "Update",
                    "The posted message updates by itself when you change the"
                    " panel here. You can also update it now.",
                    self.button("Update Now", self.update),
                )
            )
        return rows + [
            panels.Setting(
                "Duplicate Panel",
                f"Starts a new panel with this one's message and"
                f" {info.noun.lower()}s. The copy is not posted.",
                self.form("Duplicate Panel", "Duplicate Panel", copy, self.duplicate),
            ),
            panels.Setting(
                "Remove Panel",
                (
                    "Deletes this panel and its posted message."
                    if posted
                    else "Deletes this panel."
                ),
                self.button(
                    "Remove Panel", self.delete_panel, discord.ButtonStyle.danger
                ),
            ),
        ]

    def choice_rows(self, kind: str, record: dict) -> list:
        """Lists Add, Remove, then every button or option of the opened panel."""
        info = KINDS[kind]
        noun, choices = info.noun, choices_of(kind, record)
        add = self.form(
            f"Add {noun}",
            f"Add {noun}",
            boxes(kind, {}),
            functools.partial(self.add_choice, kind),
        )
        add.disabled = len(choices) >= info.limit
        rows = [
            panels.Setting(
                f"Add {noun}",
                f"{len(choices)} of {info.limit} used. Each {noun.lower()} opens a"
                " ticket with its own opening and closing message.",
                add,
            ),
        ]
        if choices:
            menu = {
                f"{index}": cut(f"{index + 1}. {one.get('label', '')}", 100)
                for index, one in enumerate(choices)
            }
            rows.append(
                panels.Setting(
                    f"Remove {noun}",
                    f"Select the {noun.lower()} to remove.",
                    self.choice(
                        functools.partial(self.remove_choice, kind, choices),
                        menu,
                        placeholder=f"Select the {noun.lower()} to remove",
                    ),
                )
            )
        for index, one in enumerate(choices):
            rows.append(self.choice_row(kind, index, one))
        return rows

    def choice_row(self, kind: str, index: int, choice: dict) -> panels.Setting:
        """Gives the line of one button or option: its look, its messages and its Edit button."""
        noun = KINDS[kind].noun
        if kind == "button":
            look = f"{choice.get('color') or 'grey'}".capitalize() + " button."
        else:
            about = choice.get("description")
            look = plain(about) if about else "No description."
        lines = [look]
        for name, key in (
            ("Opening", "opening_message"),
            ("Closing", "closing_message"),
        ):
            text = choice.get(key)
            if text:
                lines.append(f"> **{name}:** {plain(text)}")
        handler = functools.partial(self.edit_choice, kind, index, choice)
        return panels.Setting(
            f"{index + 1}. {shown_emoji(choice)}{plain(choice.get('label', ''))}",
            "\n".join(lines),
            self.form(f"Edit {noun}", f"Edit {noun}", boxes(kind, choice), handler),
        )

    async def open_panel(self, key, interaction) -> None:
        """Shows one panel's settings."""
        self.show(key)

    async def close_panel(self, interaction) -> None:
        """Shows the list of panels again."""
        self.show(None)

    async def open_choices(self, interaction) -> None:
        """Shows the opened panel's buttons or options."""
        self.show(self.opened, True)

    async def close_choices(self, interaction) -> None:
        """Shows the opened panel's settings again."""
        self.show(self.opened)

    async def current(self, interaction, key=None):
        """Gives the opened panel as stored now, or says it is gone and gives None."""
        key = key or self.opened
        record = key and await tickets().read(self.path(*key))
        if not isinstance(record, dict):
            await say(interaction, PANEL_GONE)
            return None
        return record

    async def agreed(self, interaction, question: str, label: str):
        """Asks before something is deleted; gives the acknowledged press to answer on, or None."""
        press = await self.ask(interaction, question, label)
        if press is not None:
            await press.response.defer()
        return press

    async def room(self, interaction, kind: str):
        """Gives the server's saved panels of a type when one more fits, or says it is full and gives None."""
        info, saved = KINDS[kind], await tickets().read(self.path(kind))
        saved = saved if isinstance(saved, dict) else {}
        if len(saved) < PANEL_LIMIT:
            return saved
        await say(
            interaction,
            f"{NO} This server already has {PANEL_LIMIT} {info.name.lower()}s."
            " Remove one before adding another.",
        )
        return None

    async def create(self, kind: str, saved: dict, record: dict) -> None:
        """Saves a new panel under an ID of its own and shows its settings."""
        panel_id = str(uuid.uuid4())[:8]
        while panel_id in saved:
            panel_id = str(uuid.uuid4())[:8]
        await tickets().write(self.path(kind, panel_id), record)
        self.show((kind, panel_id))

    async def add_panel(self, kind: str, interaction, name: str) -> None:
        """Creates an empty panel of a type, then shows its settings."""
        name = name.strip()
        if not name:
            return await say(interaction, NO_NAME)
        async with self.queue(self.path(kind)):
            saved = await self.room(interaction, kind)
            if saved is not None:
                await self.create(kind, saved, new_panel(kind, name))

    async def duplicate(self, interaction, name: str) -> None:
        """Creates a panel with the opened one's message and choices, not posted, then shows its settings."""
        record = await self.current(interaction)
        if not record:
            return
        name, kind = name.strip(), self.opened[0]
        if not name:
            return await say(interaction, NO_NAME)
        copy = new_panel(kind, name)
        copy["embed"] = embed_data(record)
        copy[KINDS[kind].key] = choices_of(kind, record)
        async with self.queue(self.path(kind)):
            saved = await self.room(interaction, kind)
            if saved is not None:
                await self.create(kind, saved, copy)

    @alone
    async def rename(self, interaction, typed: str) -> None:
        """Gives the opened panel a new name."""
        record = await self.current(interaction)
        if not record:
            return
        old = f"{record.get('name') or ''}"
        name = typed_over(typed.strip(), old, NAME_LIMIT)
        if not name:
            return await say(interaction, NO_NAME)
        if name != old:
            await tickets().write(f"{self.path(*self.opened)}/name", name)

    async def edit_message(self, interaction) -> None:
        """Opens the designer on the opened panel's message."""
        record = await self.current(interaction)
        if not record:
            return
        await designer.open(
            interaction,
            {**designer.blank(), "embed_data": embed_data(record)},
            save=functools.partial(self.save_message, self.opened),
            done=self.refresh,
            parts=PARTS,
            title="Panel Message",
        )

    async def save_message(self, key, interaction, message: dict):
        """Keeps the designed message and shows it on the posted one; gives a sentence when the panel is gone."""
        async with self.queue(self.path(*key)):
            record = await tickets().read(self.path(*key))
            if not isinstance(record, dict):
                return PANEL_GONE
            made = message["embed_data"]
            if made == embed_data(record):
                return None
            await tickets().write(f"{self.path(*key)}/embed", made)
            await self.show_posted(interaction, key, {**record, "embed": made})

    async def store_choices(self, interaction, kind: str, record: dict, choices: list):
        """Saves the opened panel's buttons or options and shows them on the posted message."""
        key = KINDS[kind].key
        await tickets().write(f"{self.path(*self.opened)}/{key}", choices)
        await self.show_posted(interaction, self.opened, {**record, key: choices})

    def taken(self, kind: str, choices: list, label: str, but=None) -> bool:
        """Says whether another option of a dropdown already has this label, which Discord refuses."""
        others = (one for index, one in enumerate(choices) if index != but)
        return kind == "dropdown" and any(one.get("label") == label for one in others)

    async def typed(self, interaction, kind, choices, old, values, but=None):
        """Gives the button or option a form describes, or says why it cannot be used and gives None."""
        try:
            made = typed_choice(kind, old, values)
        except Refused as error:
            return await say(interaction, str(error))
        if self.taken(kind, choices, made["label"], but):
            return await say(
                interaction,
                f"{NO} This panel already has an option called"
                f" **{plain(made['label'])}**.",
            )
        return made

    @alone
    async def add_choice(self, kind: str, interaction, *values) -> None:
        """Adds a button or an option to the opened panel."""
        record = await self.current(interaction)
        if not record:
            return
        info, choices = KINDS[kind], choices_of(kind, record)
        if len(choices) >= info.limit:
            return await say(
                interaction,
                f"{NO} A {info.name.lower()} can have at most {info.limit}"
                f" {info.noun.lower()}s. Remove one first.",
            )
        made = await self.typed(interaction, kind, choices, {}, values)
        if made:
            await self.store_choices(interaction, kind, record, [*choices, made])

    @alone
    async def edit_choice(self, kind, index, old, interaction, *values) -> None:
        """Changes one button or option of the opened panel, unless it changed since it was shown."""
        record = await self.current(interaction)
        if not record:
            return
        choices = choices_of(kind, record)
        if index >= len(choices) or choices[index] != old:
            return await say(interaction, CHANGED)
        made = await self.typed(interaction, kind, choices, old, values, index)
        if made and made != old:
            choices[index] = made
            await self.store_choices(interaction, kind, record, choices)

    async def remove_choice(self, kind, shown, interaction, value: str) -> None:
        """Removes the picked button or option from the opened panel, once the member confirms."""
        info, index = KINDS[kind], int(value)
        noun, old = info.noun.lower(), shown[index]
        if not await self.same(interaction, kind, index, old):
            return
        press = await self.agreed(
            interaction,
            f"Remove the {noun} **{plain(old.get('label', ''))}**? This deletes its"
            " opening and closing message.",
            f"Remove {info.noun}",
        )
        if press is None:
            return
        key = self.opened
        async with self.queue(self.path(*key) if key else ""):
            record = self.opened == key and await self.same(
                interaction, kind, index, old
            )
            if not record:
                return await finish(press, CHANGED)
            choices = choices_of(kind, record)
            del choices[index]
            await self.store_choices(interaction, kind, record, choices)
        await finish(
            press, f"{YES} The {noun} **{plain(old.get('label', ''))}** was removed."
        )

    async def same(self, interaction, kind, index, old):
        """Gives the opened panel when its choice at this place is still the one shown and may be removed, else says why not and gives None."""
        record = await self.current(interaction)
        if not record:
            return None
        choices = choices_of(kind, record)
        if index >= len(choices) or choices[index] != old:
            return await say(interaction, CHANGED)
        if record.get("message_id") and len(choices) == 1:
            noun = KINDS[kind].noun.lower()
            return await say(
                interaction,
                f"{NO} A posted panel needs at least one {noun}. Add another"
                " before you remove this one, or delete the panel.",
            )
        return record

    def spot(self, interaction, record: dict):
        """Gives the channel a panel's message is in and whether that is certain; an old record names no channel, so here is tried."""
        channel = record.get("channel_id")
        if channel:
            return self.guild.get_channel(channel), True
        return interaction.channel, False

    @alone
    async def post(self, interaction, channel) -> None:
        """Posts the opened panel in the picked channel and remembers the message."""
        record = await self.current(interaction)
        if not record or channel is None:
            return
        kind = self.opened[0]
        view = tickets().panel_view(kind, choices_of(kind, record))
        if view is None:
            noun = KINDS[kind].noun
            return await say(
                interaction,
                f"{NO} Add at least one {noun.lower()} before you post this panel."
                f" Press **Manage {noun}s**.",
            )
        embed = embed_of(record)
        try:
            message = await channel.send(embed=embed, view=view)
        except discord.HTTPException as error:
            problem = self.trouble(error, "post in that channel", embed is None)
            return await say(interaction, problem)
        stored = self.path(*self.opened)
        if not await tickets().read(stored):
            return await say(interaction, PANEL_GONE)
        where = {"message_id": message.id, "channel_id": channel.id}
        await asyncio.to_thread(db.reference(stored).update, where)

    def trouble(self, error: discord.HTTPException, what: str, empty=False) -> str:
        """Gives the sentence for a panel Discord would not take: no permission, a part it refuses, or the apology."""
        if isinstance(error, discord.Forbidden):
            return f"{NO} I don't have permission to {what}."
        if empty and error.code == EMPTY_MESSAGE:
            return NEEDS_MESSAGE
        if error.status == 400:
            return REFUSED
        log.error("Could not %s", what, exc_info=error)
        return WENT_WRONG

    async def show_posted(self, interaction, key, record: dict) -> bool:
        """Draws a panel's posted message again from the record; says so and gives False when it could not."""
        if not record.get("message_id"):
            return True
        kind = key[0]
        view = tickets().panel_view(kind, choices_of(kind, record))
        if view is None:
            return True
        place, certain = self.spot(interaction, record)
        problem, embed = None, embed_of(record)
        try:
            if place is not None:
                posted = place.get_partial_message(record["message_id"])
                await posted.edit(embed=embed, view=view)
        except discord.NotFound:
            place = None
        except discord.Forbidden:
            problem = NOT_MINE
        except discord.HTTPException as error:
            problem = self.trouble(error, "edit the posted panel", embed is None)
        if place is None:
            problem = LOST if certain else LOST_HERE.format(self.command)
        if place is None and certain:
            gone = {"message_id": None, "channel_id": None}
            await asyncio.to_thread(db.reference(self.path(*key)).update, gone)
        if problem:
            await say(interaction, problem)
        return not problem

    @alone
    async def update(self, interaction) -> None:
        """Draws the opened panel's posted message again now."""
        record = await self.current(interaction)
        if record:
            await self.show_posted(interaction, self.opened, record)

    async def delete_panel(self, interaction) -> None:
        """Deletes the opened panel and its posted message, once the member confirms."""
        record = await self.current(interaction)
        if not record:
            return
        key, name = self.opened, plain(record.get("name") or UNNAMED)
        posted = bool(record.get("message_id"))
        question = f"Remove the panel **{name}**?"
        if posted:
            question += " Its posted message will be deleted too."
        press = await self.agreed(interaction, question, "Remove Panel")
        if press is None:
            return
        try:
            async with self.queue(self.path(*key)):
                record = await tickets().read(self.path(*key)) or record
                place, _ = self.spot(interaction, record)
                if record.get("message_id") and place is not None:
                    with contextlib.suppress(discord.NotFound):
                        await place.get_partial_message(record["message_id"]).delete()
                await tickets().remove(self.path(*key))
        except discord.HTTPException as error:
            return await finish(press, self.trouble(error, "delete the posted panel"))
        if self.opened == key:
            self.show(None)
        done = f"{YES} The panel **{name}** was removed."
        if posted:
            done += " Its posted message was deleted too."
        await finish(press, done)


async def setup(bot) -> None:
    """Nothing to load; /ticket panels is registered with the other /ticket commands."""
