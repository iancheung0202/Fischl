# Settings panels

Every system gets one `/<system> settings` command that opens one panel. The panel shows each setting with its current value and the control that changes it, turns the system on and off, and is built from the blocks below so that all panels look and behave the same.

| Block | File | What it gives |
|---|---|---|
| Panel base | `shared/Utility/panels.py` | `Panel`, `Setting`, `Heading`, `Note`, `box`, `radio`, `menu`, `tick`, `file`, `answer` |
| Message designer | `shared/Utility/designer.py` | `open`, `blank`, and the stored formats `TAG_THANKS`, `VANITY_THANKS`, `BOOSTER_THANKS`, `PARTNER_PANEL`, `COOP_PANEL` |
| Pickers | `shared/Utility/pickers.py` | `role_select`, `channel_select`, `picked`, `role_problem`, `channel_problem`, `read_color`, `color_name` |
| Durations and dates | `shared/Utility/times.py` | `parse_duration`, `format_duration`, `parse_when`, `zone_of`, `stamp` |
| Private copies | `shared/Utility/copies.py` | `offer`, `button`, `send` |

All of it lives under `shared/`, so Tickets, Welcome and Boosters can use it in the other bots too. A file under `shared/` imports these with `from ..Utility import panels`; a file under `commands/` with `from shared.Utility import panels`. The same goes for the replies: Welcome, Boosters and Tickets take `NO`, `say` and `failed` from `..Utility.replies` and keep the base's own `apology`; Fischl's own systems take them from `utils.replies`, as the example below does.

## Rules for every panel

1. One command, `/<system> settings`, for members with Manage Server. It calls `YourPanel.open(interaction)` and nothing else.
2. The panel is laid out by the base as [The layout](#the-layout) says. A panel declares its title, its settings and its tabs, and never places a component itself.
3. Buttons are worded the same everywhere. **Turn On** and **Turn Off** for the system, **Change** and the setting's name for a form (**Change Wait**), **Edit Message** for the designer, **Save** and **Cancel** inside the designer, **Turn Off** and **Cancel** on the question before turning off.
4. Confirm only before data is deleted. Turning off asks through `confirm()` with a question that names exactly what is deleted. Changing a value does not ask.
5. A change shows in the panel, which is drawn again after every press. Do not send a "saved" message as well. Send a message only to refuse, with `say(interaction, f"{NO} What is wrong, and how to fix it.")`.
6. Members pick, they do not type IDs. Roles and channels come from `role_select` and `channel_select`, lengths of time from `parse_duration`, dates from `parse_when` and are shown back with `stamp`, colors from the designer or `read_color`.
7. A message a system sends (a thank-you, a greeting, a panel) is edited in the designer, never in a modal of five text boxes.
8. Wording follows [voice.md](voice.md).

## The layout

This is binding for every settings panel. `/ticket settings` was the model: short lines, a name beside its value, nothing explained twice. The base draws all of it from what the panel declares, so a panel cannot look different from the others.

```
## 🎁 Chests                                     [✖ Turn Off]
✔ **On** in #general
A member who chats in this channel earns a chest of Mora once a day.
──────────────────────────────────────────────────────────────
**Messages for a Chest:** 4 to 6 messages
**Upgrade Tries:** 4
**Streak Bonus:** +100 a day, up to 10,000
*These settings apply to every channel of the server.*
[Change Messages] [Change Tries] [Change Bonus]
### Chest Tiers
**Names:** Common, Exquisite, Precious, Luxurious
**Rewards:** `2,500` `7,500` `15,000` `30,000`
[Change Names] [Change Rewards]

══════════════════════════════════════════════════════════════
[✔ Minigames] [✔ Chests] [✖ Sigils]
```

✔ and ✖ stand for the bot's own `YES` and `NO` emotes (`ON_DOT` and `OFF_DOT` in the base), which mark on and off everywhere: under the title, on the switch and on a tab.

From top to bottom:

1. **Title.** `## <emoji> <Title>`, one emoji from `emoji`, Title Case, no "Settings" after it.
2. **State and switch.** Under the title, `{YES} **On**` or `{NO} **Off**`, followed by `scope` when the panel is about one place (`in #general`). **Turn Off** (red, with `NO`) or **Turn On** (green, with `YES`) sits beside the title, top right, and nowhere else. The frame is green when on and gray when off. A page that cannot be turned on or off (`status = False`) has neither.
3. **What it does.** `intro`, one sentence in normal text. It is the only explanation on the panel.
4. **A thin line,** then the settings.
5. **Settings.** One line each, `**Name:** value`, all lines of a group in one block. A value is shown the Discord way: a mention, `1 hour and 30 minutes`, a `stamp`, `Not set`. Numbers in a list go in `code` boxes. No sentence follows a value; what a moderator needs to know once goes in the form (`hint`), in a select's placeholder or option descriptions, or in one `Note`, shown in italics under the line it is about. A list (roles, members, snippets) is given as a plain text among the settings and shown as it is.
6. **Controls of the group,** directly under its lines and in the order of its settings. Each select has its own row and a placeholder that names its setting ("Select the wish channel"). Buttons share rows of up to five. When two buttons of a page would read the same (**Edit Item** for every item, **Turn Off** for every switch), each button goes beside its own line instead, and `Setting(..., alone=True)` asks for that for one entry. Buttons are gray; red is only for one that deletes or turns off, and it is the last of its row; green is only **Turn On**; blue is only the open tab.
7. **Groups.** `Heading("Chest Tiers")` starts a new group, shown as `### Chest Tiers`, with its own lines and controls. Use one when a page has more than about five settings or two kinds of them.
8. **Pages of settings.** Five gray buttons in one row under the last group, only when there are more than 10 settings: first page, a page back, **1 / 3**, a page ahead, last page. The four arrows carry an emote and no text. The first two are disabled on the first page and the last two on the last; pages never wrap round. The middle button is always enabled and opens the **Jump to Page** form, filled with the open page; a number past either end goes to that end and anything else stays where it is. `panels.pager()` is the only place this row is built, and `utils/pagination.py` uses the same emoji, label and form (`panels.Jump`) for embed lists. `/mora` shows only the three middle buttons, in the row of **Earn Daily Rewards** and **Elite Track**. The arrows are Fischl's own emotes on every bot; Discord takes a button's emote from any server.
9. **The divider,** a line with large spacing, then **the bottom row.** It holds the ways to another page and nothing else: one `tab` per page of the panel, in a fixed order, the open one blue and the others gray, or `back` (↩️ **Back**) alone on a page opened from inside a page. A panel with one page has no divider and no bottom row.
10. **Expiry.** Every button and select stays where it was, disabled; a link button stays usable. Nothing is removed, nothing is added and the text does not change: no line says it timed out. The same goes for a question from `confirm()` nobody answered, and for the message designer.
11. **Small text.** `-# ` is a last resort, for a footnote that would read as a setting in any other style. The base writes none: the intro is normal text, a note is italics, a group has a `###` heading, a name is bold. Before using it, try those.
12. **Emoji on buttons.** On a settings panel (a `Panel` subclass) a button that does something (**Add**, **Edit**, **Remove**, **Change …**, **Save**) carries no emoji; its label says it. A button that goes somewhere carries its emoji: a tab, ↩️ **Back**, the five page buttons, a link. A button that shows a state carries its emote: `YES` on **Turn On**, `NO` on **Turn Off**, the out-of-stock emote on a sold-out item. The red **Turn Off** of the question that follows carries `NO` too. Outside the settings panels, the buttons members play with (the minigames, the chest, the drop pack, a hug, the ticket buttons) and the buttons of the message editor and the message designer carry an emoji that pictures what the button does: 🎲 **Roll Dice**, 💰 **Claim**, 💾 **Save**. In one such view either every button has an emoji or none has; when you add a button to a view whose buttons have one, give it a fitting one too. The designer and the embed editor use the same emoji for the same thing: 📝 text, 🖼️ images, 📋 fields, 🔗 links, 💾 **Save**. **Cancel** has no emoji anywhere, whatever the other buttons of its view have. The co-op request buttons (**Claim**, **Unclaim**, **Close Request**, **Copy UID**) are posted in servers already and stay as they are, all without one.

The same in every state:

| State | What the panel shows |
|---|---|
| Never set up, nothing to show | Title, `{NO} **Off**`, the intro, the line `start` ("Press **Turn On** to set it up."), and **Turn On**. |
| Never set up, something must be picked first | The same, with the settings as `Not set`, their controls, and a `Note` saying what to pick before **Turn On**. |
| Turned off, settings kept | Like on, with `{NO} **Off**`, the gray frame and **Turn On**. The settings stay changeable. |
| On | `{YES} **On**`, the green frame, **Turn Off**. |

The same workflow everywhere:

- **Change a value:** pick in a select, or press **Change <Name>** and send the form. The value is saved at once and the panel is drawn again with it. Nothing else is sent, no "saved" message and no Save button. The message designer is the one place with **Save** and **Cancel**.
- **Refused value:** a private `{NO} What is wrong, and how to fix it.`, and the panel keeps the old value.
- **Delete or turn off:** a red button, then the question from `ask()` or `confirm()` that names what is deleted, with the same verb on its button (**Turn Off**, **Remove Boost**) and **Cancel**. The answer replaces the question, `{YES} Chests turned off.` or `Cancelled, nothing was changed.`
- **Another page:** a tab or **Back** in the bottom row. The panel is edited in place and never sends a second message for a page of the same panel.
- **Another member's press, a press during a save, 14 minutes without a press:** as under [What the base does for you](#what-the-base-does-for-you).

## What the base does for you

- Every press is acknowledged before your handler runs, so a save may take longer than three seconds and nothing shows "interaction failed". Because of that, answer in a handler with `say()` and never with `interaction.response`.
- Only the member who opened the panel can press. Anyone else gets `NOT_YOURS`.
- A handler that raises is logged, and the member gets the apology in `apology`. Fischl's own systems set `apology = WENT_WRONG` from `utils.replies`, which adds the support server link.
- 14 minutes after the last press the controls are disabled where they are, with no note added. Discord stops accepting edits a minute later, so the edit always arrives. A form sent after that still saves, and the member gets a fresh panel.
- `refresh(interaction)` reads the settings again and redraws. It runs after every handler; call it yourself only from somewhere else, such as the designer's `done`.
- While a handler runs, another press on the panel, or a form sent to it, is not run: the member is told `I'm still working on your last press. Try again in a moment.` So a double press saves once.
- A handler that deletes something asks first with `press = await self.ask(interaction, "Remove this group? This deletes its partners.", "Remove")`, not with `confirm()` directly. `ask` gives what `confirm()` gives (the press to answer on, or `None`), and while the question is open the rest of the panel, Turn Off included, keeps working. A handler that calls `confirm()` itself holds the whole panel for up to a minute.
- A form left open is dropped after 14 minutes, like the panel.
- A value longer than 300 characters is cut with `…`, before a mention, emoji or timestamp it would otherwise break. Show a long text (a sticky message, a greeting) as its first line or as `Written`, and let the designer show the whole of it.
- A panel that Discord would refuse raises `ValueError` when it is drawn, naming its class and its size, so a test of your panel catches it. It can only happen with very long names or an `intro` of thousands of characters, or when a subclass adds components of its own.

### More than 10 settings

One message holds 40 components and 4000 characters, which is room for 10 settings with a select each, five groups and a full bottom row. `settings()` may return more: from the 11th on, the base shows 8 to a page with the five page buttons under them. A `Heading` goes with the setting after it and a `Note` with the one before. Nothing has to be written for it. Put the settings in a fixed order, so a page shows the same ones after each press.

For a list that grows without end (sticky messages, partner groups), prefer a second panel to many pages. Give the first panel one setting whose button opens the second, a `Panel` subclass of its own that lists the entries:

```python
panels.Setting("Groups", f"{len(groups)} groups", self.opens("Manage Groups", GroupsPanel))
```

The second panel takes the place of the first in the same message, with its own pages. Its bottom row, under the large divider, is **Back** alone, which shows the first panel again, read fresh; the base adds it, so the second panel writes nothing for it. While the second is open the first has no timer; when the second expires both end. A panel opens another as a separate private message only where it cannot share one: from a public message (the shop and milestone lists open their admin panels privately), or into the message designer, whose preview is an embed message that a panel's message cannot turn into. The second panel sets `status = False`, which leaves out On, Off and the switch, so it needs no `turn_on`, `turn_off` or `off_warning`, and its `load` only reads the entries.

Your subclass keeps no arguments of its own in `__init__`, because the base makes a fresh panel with `type(self).open(interaction)` when the old one expired. Read everything in `load`.

## A complete panel

Check-Ins is a made-up system: members press a button on a message and get a role for a while. This is its whole settings file. `tests/test_panels.py` runs this exact code, so it stays correct.

```python
"""Check-ins: members press a button on a message and get a role for a while."""

from discord import app_commands
from discord.ext import commands

from shared.Utility import designer, panels, times
from utils.replies import WENT_WRONG, failed, say

# Server ID to its settings. A real system keeps these in its store file.
SAVED = {}
PARTS = ("content", "title", "description", "color", "image")
PLACEHOLDERS = {
    "{server}": "is the server's name",
    "{role}": "mentions the check-in role",
}
MINUTE, YEAR = 60, 365 * 86400


class CheckInPanel(panels.Panel):
    """The /check-in settings panel."""

    title = "Check-Ins"
    emoji = "📍"
    intro = "Members press a button on the check-in message and get a role for a while."
    apology = WENT_WRONG

    async def load(self):
        """Reads the server's check-in settings."""
        self.saved = SAVED.get(self.guild.id)
        self.on = self.saved is not None

    def settings(self):
        """Lists the channel, the role, how long the role stays and the message."""
        saved = self.saved
        if not saved:
            return []
        channel, role, keep = saved["channel"], saved["role"], saved["keep"]
        typed = panels.box("Keep Role For", times.format_duration(keep, short=True))
        return [
            panels.Setting(
                "Channel",
                f"<#{channel}>" if channel else "Not set",
                self.channel_select(
                    self.set_channel, channel, placeholder="Select the check-in channel"
                ),
            ),
            panels.Setting(
                "Role",
                f"<@&{role}>" if role else "Not set",
                self.role_select(
                    self.set_role, role, placeholder="Select the check-in role"
                ),
            ),
            panels.Setting(
                "Keep Role For",
                times.format_duration(keep),
                self.form(
                    "Change Time",
                    "Keep Role For",
                    [typed],
                    self.set_keep,
                    hint="How long a member keeps the role, such as 12h or 2d.",
                ),
            ),
            panels.Setting(
                "Message",
                "Opens with a preview",
                self.button("Edit Message", self.edit_message),
            ),
        ]

    def off_warning(self):
        """Names what turning off deletes."""
        return (
            "Turn off check-ins? This deletes this server's check-in channel, role,"
            " time and message. Members keep the roles they have."
        )

    async def turn_on(self, interaction):
        """Starts the server with nothing chosen and a day of role."""
        SAVED[self.guild.id] = {
            "channel": None,
            "role": None,
            "keep": 86400,
            "message": designer.blank(),
        }

    async def turn_off(self, interaction):
        """Deletes the server's settings."""
        SAVED.pop(self.guild.id, None)

    async def set_channel(self, interaction, channel):
        """Saves the picked channel, or none when the select was cleared."""
        SAVED[self.guild.id]["channel"] = channel and channel.id

    async def set_role(self, interaction, role):
        """Saves the picked role, or none when the select was cleared."""
        SAVED[self.guild.id]["role"] = role and role.id

    async def set_keep(self, interaction, typed):
        """Saves how long the role stays, or says why what was typed cannot be used."""
        try:
            seconds = times.parse_duration(typed, minimum=MINUTE, maximum=YEAR)
        except times.Unreadable as error:
            return await say(interaction, str(error))
        SAVED[self.guild.id]["keep"] = seconds

    def fill(self, text):
        """Fills the placeholders in for the preview."""
        role = self.saved["role"]
        text = text.replace("{server}", self.guild.name)
        return text.replace("{role}", f"<@&{role}>" if role else "the role")

    async def edit_message(self, interaction):
        """Opens the designer on the check-in message."""
        await designer.open(
            interaction,
            self.saved["message"],
            save=self.save_message,
            done=self.refresh,
            parts=PARTS,
            title="Check-In Message",
            placeholders=PLACEHOLDERS,
            fill=self.fill,
        )

    async def save_message(self, interaction, message):
        """Keeps the designed message."""
        SAVED[self.guild.id]["message"] = message


@app_commands.guild_only()
class CheckIn(commands.GroupCog, name="check-in"):
    """The /check-in commands."""

    @app_commands.command(
        name="settings", description="Set up and manage check-ins in this server"
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def settings(self, interaction):
        """Opens the settings panel."""
        await CheckInPanel.open(interaction)

    @settings.error
    async def on_error(self, interaction, error):
        """Tells the member why the command did not run."""
        await failed(interaction, error)


async def setup(bot):
    await bot.add_cog(CheckIn(bot))
```

What to copy from it:

- `load` reads, `settings` only turns what was read into lines. Blocking reads (Firebase, `requests`) go through `asyncio.to_thread` in `load` and in the handlers.
- `settings()` returns `Setting(name, value, control)` lines, and between them `Heading(text)` and `Note(text)`. A setting's control is one button or select, a list of them, or nothing. A setting with an empty name is its value alone, for a list under a heading.
- `tabs()` returns the bottom row: `self.tab(label, handler, opened, emoji)` for each page, or `[self.back(handler)]`. The handler sets which page is shown and the base draws it.
- `self.button(label, handler)` runs `handler(interaction)`. `self.form(label, title, boxes, handler, hint=...)` opens a modal and runs `handler(interaction, *typed)`; `hint`, up to 100 characters, explains the setting under the first box. `self.role_select(handler, current)` and `self.channel_select(handler, current)` run `handler(interaction, picked or None)`, and refuse by themselves a role I can't give or a channel I can't post in. `self.choice(handler, {value: label}, current)` is a plain menu.
- A role that is only mentioned and never given takes `assignable=False`. A channel that needs more than sending takes `needs=("view_channel", "send_messages", "embed_links")`, and a category takes `types=(discord.ChannelType.category,)`.
- A select shows the role or channel set now as picked, unless the server no longer has it.
- A select shows as picked no more than it takes, so a stored list longer than `max_values` still opens.
- A select takes one role or channel. With `max_values=5` it takes several: `current` is then a list of IDs, the handler gets a list (empty when cleared), and one role I can't give refuses the whole pick.
- A thread can be picked with `types=(discord.ChannelType.public_thread, ...)`. It is judged by its parent channel, and where a channel needs Send Messages a thread needs Send Messages in Threads.
- A box of a form is required unless it is made with `panels.box(label, value, required=False)`, which is how a member clears a typed setting. The handler then gets `""`.
- A form takes more than text boxes. `panels.radio(label, {value: label}, current)` is a pick of one from 2 to 10, `panels.menu(label, {value: label}, current)` a pick of one from up to 25, and `panels.tick(label, on)` a yes or no, and `panels.file(label, hint, required=True)` a place for one uploaded file, which the handler gets as a `discord.Attachment`, or `None` when it was left empty. A file is uploaded there, never through a command option kept only for it. Each takes a `hint` of up to 100 characters. Use them for anything a member would otherwise type from a short list: a typed `Y`, `on` or color name is a mistake waiting to happen. The handler gets the picked value, and `True` or `False` for a tick. In a form of your own, `panels.answer(part)` reads any of them, and `panels.named(label, control, hint)` puts any other control under a name.
- Text stays text: names, messages, numbers with a wide range, links and hex colors. A form holds 5 parts whatever they are.
- These parts need discord.py 2.7. Every part of a form that has one of them sits under a name (a `Label`), the text boxes too, which `Panel.form` does by itself.
- A handler writes to the store by server ID and returns. The base draws the panel again. Two quick presses are two presses, so a handler must be safe to run again once the first has finished.

## The message designer

```python
message = designer.TAG_THANKS.load(row)  # the stored record, as a message
await designer.open(interaction, message, save=keep, parts=designer.TAG_THANKS.parts)
row = designer.TAG_THANKS.dump(message, row)  # in `keep`: back to what the store takes
```

`open` shows the message as Discord will post it, with a gray note under it that lists the caller's placeholders, and the buttons **Edit Text**, **Edit Images**, **Edit Fields**, **Edit Links**, **Show Time**, a color menu (names, plus **Another Color** for a name or hex code), **Save** and **Cancel**. Only the buttons for the `parts` you pass appear.

| Argument | Meaning |
|---|---|
| `message` | What to edit, in the form `blank()` gives. It is copied, not changed. |
| `save(interaction, message)` | Runs on **Save**, already acknowledged, so it may be slow. Return nothing to close the designer, or a sentence to refuse and keep it open. |
| `done(interaction)` | Runs after **Save** and after **Cancel**, once the designer's message is gone. Pass the panel's `refresh`. Without it the designer ends with a closing line. |
| `parts` | The parts the member may edit, from `content`, `title`, `description`, `color`, `no_color`, `image`, `thumbnail`, `footer`, `footer_icon`, `author`, `author_icon`, `timestamp`, `fields`, `links`. |
| `title` | The heading of the note under the preview, such as `Thank-You Message`. |
| `placeholders` | `{"{mention}": "mentions the member"}`, shown in the note. |
| `fill(text)` | Fills the placeholders in for the preview. The saved message keeps them as typed. |
| `empty_ok` | Lets a message with nothing in it be saved. |

The designer refuses to save what Discord would refuse to post: an image link or a link button that is no link, a text over its limit once the placeholders are filled in (title and author 256, description 4096, footer 2048, a field's name 256 and value 1024, message text 2000), an embed over 6000 characters, an empty message. The note under the preview says what is wrong before Save is pressed, and the preview shows such a text cut to its limit.

A text longer than its box in **Edit Text** (a description of 4001 to 4096 characters) shows cut in the box, and is kept whole unless the member changes it.

14 minutes after the last press that redrew it, the designer disables its controls where they are, adding nothing. A form sent after that still counts, and brings the designer back.

### Stored formats

Each format has `parts`, `load(record)` and `dump(message, record)`. Pass `dump` the record the message was loaded from: every part the member left alone is then written back exactly as it was stored, so opening and saving a message changes nothing in the database.

| Format | Record | Used by |
|---|---|---|
| `TAG_THANKS` | The `tag_thanks` row: `content`, `title`, `description`, `color`, `image` | `store.set_message(pool, guild_id, **dumped)` |
| `VANITY_THANKS` | The `vanity_thanks` row, same columns | `store.set_message(pool, guild_id, **dumped)` |
| `BOOSTER_THANKS` | `Booster Role/<server>/embed`: `message`, `title`, `description`, `color`, `image` | `write(f"{guild_id}/embed", dumped)` |
| `PARTNER_PANEL` | `Partner/config/<server>/embed/header` or `footer`: `title`, `description`, `color`, `thumbnail`, `image`, each left out when empty | `section.set(dumped)` |
| `COOP_PANEL` | The posted panel message itself. `load(message)`, and `dump(message, posted)` gives `{"content": ..., "embed": ...}` to edit it with | `posted.edit(**dumped)` |

Each reads a color the way its system reads it today. A color the system cannot read shows as that system's fallback color in the preview. A stored color that stops the system from posting at all (`#zzz` in a tag thank-you, `#1234567` in a partner panel, a number where a text belongs) is the one thing `dump` does not keep: it writes the previewed color in its place, so the message posts again once it is saved.

What to know for each:

- `PARTNER_PANEL`: an empty section is a valid record, for which the system posts its hint embed. Open the designer with `empty_ok=True`, or an emptied section cannot be saved.
- `COOP_PANEL`: `dump` needs `posted`. Without it the footer icon is lost and a new time is stamped.
- `BOOSTER_THANKS`: the system sends an embed even when title, description and image are all empty, so a text-only greeting is posted with an empty colored embed that the preview does not show.

## Pickers

```python
select = pickers.role_select(current=role_id)  # shows the role set now; clearing it picks none
role = pickers.picked(interaction, select)  # in its callback: the role, or None
problem = role and pickers.role_problem(role, interaction.guild.me)  # a sentence, or None
```

`channel_select(current, types=(discord.ChannelType.text,))` and `channel_problem(channel, me, needs)` work the same way. Inside a panel use `self.role_select` and `self.channel_select`, which do all three steps.

`picked` gives a list when the select was made with `max_values` above 1. `role_problem` also refuses a role the server no longer has.

`read_color("teal")`, `read_color("#5865F2")` and `read_color("f0a")` give the color's number, and raise `pickers.Unreadable` with the sentence to show. `color_name(number)` gives `Teal`, the hex code when the color has no name, and `No color` for anything that is no color number.

## Durations and dates

```python
seconds = times.parse_duration("1d 2h", minimum=60)  # also "90m", "2 hours", "1w", "1.5h", "1y"
when = times.parse_when("tomorrow 18:00", zone="UTC+8", future=True)  # an aware datetime
shown = f"{times.stamp(when)} ({times.stamp(when, 'R')})"  # Discord shows it in the member's own time
```

Both raise `times.Unreadable`, whose text is the sentence to show: `except times.Unreadable as error: return await say(interaction, str(error))`. Catch it from the module you called.

`parse_duration(text, minimum=1, maximum=times.LONGEST)` never gives less than a second or more than 10 years unless the caller says so; 10 years fits a `timedelta` and a Postgres `integer`. Outside the range it raises with `That is too short. The shortest I can take is 1 minute.` or the same for too long, so a system passes its own range and writes no check of its own.

`format_duration(5400)` gives `1 hour and 30 minutes`, and `format_duration(5400, short=True)` gives `1h 30m`, which `parse_duration` reads back, so it suits the box of a form.

`parse_when` reads `tomorrow 18:00`, `today 6pm`, `18:00`, `noon`, `friday 6pm`, `dec 24`, `24 dec 2026 6:30pm`, `2026-12-24`, `2026-12-24 18:00`, `in 3 days` and a pasted Discord timestamp. A date without a time is the start of that day. A time, weekday or date without a year that has already passed moves to its next occurrence. `zone` is an offset in hours, `UTC+8`, `-05:30` or a name like `Europe/Berlin`, and is UTC when left out. It does not read `12/24/2026`, because that is a different day in different countries.

- A time needs a colon or `am`/`pm`: `dec 24 18:00`, not `dec 24 1800`. Four digits after a date are a year, and only a year from 1900 to a century ahead, so `dec 24 1800` is refused and not read as the year 1800.
- `feb 29` is the next 29 February.
- A zone name is read in any case (`est`, `us/pacific`, `europe/berlin`). Abbreviations the zone database does not have, such as `PST`, are refused; ask for `UTC-8` or `America/Los_Angeles`.
- With `future=True` a time that is not ahead is refused. In the hour the clocks repeat when they go back, a time is read as its second pass when the first has gone. A time in the hour the clocks skip going forward is refused with its own sentence.
- Compare the result with `<`, `>` or `.timestamp()`. Python calls a time in that repeated hour unequal to every time in another zone, even to itself in UTC.

## Private copies

For a public message whose controls belong to one member, add a button that gives anyone else their own.

```python
copies.offer(bot, "help", make)  # in setup(bot); `make(interaction)` returns {"embed": ..., "view": ...}
view.add_item(copies.button("help", "Get My Own"))  # on the public message, in any view
await copies.send(interaction, embed=embed, view=view)  # or send a private copy yourself
```

The button can sit in any view: one that times out, one that is stopped, one whose `interaction_check` lets only its owner press. No view answers it. The bot answers every button whose ID is `copy:<name>` itself, so the button works for everyone, on every message, also after its view has ended and after a restart. The view's own check is not asked.

A copy lasts 14 minutes; then its controls are disabled and it says to press the button again, under whatever the copy shows by then.
