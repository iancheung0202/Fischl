# Settings panels

Every system gets one `/<system> settings` command that opens one panel. The panel shows each setting with its current value and the control that changes it, turns the system on and off, and is built from the blocks below so that all panels look and behave the same.

| Block | File | What it gives |
|---|---|---|
| Panel base | `shared/Utility/panels.py` | `Panel`, `Setting`, `box` |
| Message designer | `shared/Utility/designer.py` | `open`, `blank`, and the stored formats `TAG_THANKS`, `VANITY_THANKS`, `BOOSTER_THANKS`, `PARTNER_PANEL`, `COOP_PANEL` |
| Pickers | `shared/Utility/pickers.py` | `role_select`, `channel_select`, `picked`, `role_problem`, `channel_problem`, `read_color`, `color_name` |
| Durations and dates | `shared/Utility/times.py` | `parse_duration`, `format_duration`, `parse_when`, `zone_of`, `stamp` |
| Private copies | `shared/Utility/copies.py` | `offer`, `button`, `send` |

All of it lives under `shared/`, so Tickets, Welcome and Boosters can use it in the other bots too. A file under `shared/` imports these with `from ..Utility import panels`; a file under `commands/` with `from shared.Utility import panels`. The same goes for the replies: Welcome, Boosters and Tickets take `NO`, `say` and `failed` from `..Utility.replies` and keep the base's own `apology`; Fischl's own systems take them from `utils.replies`, as the example below does.

## Rules for every panel

1. One command, `/<system> settings`, for members with Manage Server. It calls `YourPanel.open(interaction)` and nothing else.
2. The panel always shows, in this order, its title, one sentence saying what the system does, the Status line with **Turn On** or **Turn Off**, then one line per setting. A setting shows its name, its value in words (a mention, `1 hour and 30 minutes`, `Not set`) and its control.
3. Buttons are worded the same everywhere. **Turn On** and **Turn Off** for the system, **Change** and the setting's name for a form (**Change Wait**), **Edit Message** for the designer, **Save** and **Cancel** inside the designer, **Turn Off** and **Cancel** on the question before turning off.
4. Confirm only before data is deleted. Turning off asks through `confirm()` with a question that names exactly what is deleted. Changing a value does not ask.
5. A change shows in the panel, which is drawn again after every press. Do not send a "saved" message as well. Send a message only to refuse, with `say(interaction, f"{NO} What is wrong, and how to fix it.")`.
6. Members pick, they do not type IDs. Roles and channels come from `role_select` and `channel_select`, lengths of time from `parse_duration`, dates from `parse_when` and are shown back with `stamp`, colors from the designer or `read_color`.
7. A message a system sends (a thank-you, a greeting, a panel) is edited in the designer, never in a modal of five text boxes.
8. Wording follows [voice.md](voice.md).

## What the base does for you

- Every press is acknowledged before your handler runs, so a save may take longer than three seconds and nothing shows "interaction failed". Because of that, answer in a handler with `say()` and never with `interaction.response`.
- Only the member who opened the panel can press. Anyone else gets `NOT_YOURS`.
- A handler that raises is logged, and the member gets the apology in `apology`. Fischl's own systems set `apology = WENT_WRONG` from `utils.replies`, which adds the support server link.
- 14 minutes after the last press the controls are disabled and the panel says `EXPIRED`. Discord stops accepting edits a minute later, so the notice always arrives. A form sent after that still saves, and the member gets a fresh panel.
- `refresh(interaction)` reads the settings again and redraws. It runs after every handler; call it yourself only from somewhere else, such as the designer's `done`.
- While a handler runs, another press on the panel, or a form sent to it, is not run: the member is told `I'm still working on your last press. Try again in a moment.` So a double press saves once.
- A handler that deletes something asks first with `press = await self.ask(interaction, "Remove this group? This deletes its partners.", "Remove")`, not with `confirm()` directly. `ask` gives what `confirm()` gives (the press to answer on, or `None`), and while the question is open the rest of the panel, Turn Off included, keeps working. A handler that calls `confirm()` itself holds the whole panel for up to a minute.
- A form left open is dropped after 14 minutes, like the panel.
- A value longer than 300 characters is cut with `…`, before a mention, emoji or timestamp it would otherwise break. Show a long text (a sticky message, a greeting) as its first line or as `Opens with a preview.`, and let the designer show the whole of it.
- A panel that Discord would refuse raises `ValueError` when it is drawn, naming its class and its size, so a test of your panel catches it. It can only happen with very long names or an `intro` of thousands of characters, or when a subclass adds components of its own.

### More than 10 settings

One message holds 40 components and 4000 characters, which is room for 10 settings. `settings()` may return more: from the 11th on, the base shows 8 to a page with **Previous**, **Page 1 of 3** and **Next** under them. Nothing has to be written for it. Put the settings in a fixed order, so a page shows the same ones after each press.

For a list that grows without end (sticky messages, partner groups), prefer a second panel to many pages. Give the first panel one setting whose button opens the second, a `Panel` subclass of its own that lists the entries:

```python
panels.Setting("Groups", f"{len(groups)} groups", self.button("Manage Groups", GroupsPanel.open))
```

The second panel opens as its own private message under the first, with its own pages and expiry. It sets `status = False`, which leaves out the Status line, so it needs no `turn_on`, `turn_off` or `off_warning`, and its `load` only reads the entries.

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
                self.channel_select(self.set_channel, channel),
            ),
            panels.Setting(
                "Role",
                f"<@&{role}>" if role else "Not set",
                self.role_select(self.set_role, role),
            ),
            panels.Setting(
                "Keep Role For",
                times.format_duration(keep),
                self.form("Change Time", "Keep Role For", [typed], self.set_keep),
            ),
            panels.Setting(
                "Message",
                "Opens with a preview.",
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
- `self.button(label, handler)` runs `handler(interaction)`. `self.form(label, title, boxes, handler)` opens a modal and runs `handler(interaction, *typed)`. `self.role_select(handler, current)` and `self.channel_select(handler, current)` run `handler(interaction, picked or None)`, and refuse by themselves a role I can't give or a channel I can't post in. `self.choice(handler, {value: label}, current)` is a plain menu.
- A role that is only mentioned and never given takes `assignable=False`. A channel that needs more than sending takes `needs=("view_channel", "send_messages", "embed_links")`, and a category takes `types=(discord.ChannelType.category,)`.
- A select shows the role or channel set now as picked, unless the server no longer has it.
- A select shows as picked no more than it takes, so a stored list longer than `max_values` still opens.
- A select takes one role or channel. With `max_values=5` it takes several: `current` is then a list of IDs, the handler gets a list (empty when cleared), and one role I can't give refuses the whole pick.
- A thread can be picked with `types=(discord.ChannelType.public_thread, ...)`. It is judged by its parent channel, and where a channel needs Send Messages a thread needs Send Messages in Threads.
- A box of a form is required unless it is made with `panels.box(label, value, required=False)`, which is how a member clears a typed setting. The handler then gets `""`.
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

14 minutes after the last press that redrew it, the designer says it has expired. A form sent after that still counts, and brings the designer back.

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
