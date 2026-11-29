"""Durations and dates as members type them: "1d 2h", "tomorrow 18:00", "dec 24 6pm", read into seconds and aware times."""

import contextlib
import datetime
import functools
import re
import zoneinfo

from .replies import NO

UTC = datetime.timezone.utc
# Seconds in each unit, largest first, with every spelling a member may use.
UNITS = (
    ("year", 31536000, "y yr yrs year years"),
    ("week", 604800, "w wk wks week weeks"),
    ("day", 86400, "d day days"),
    ("hour", 3600, "h hr hrs hour hours"),
    ("minute", 60, "m min mins minute minutes"),
    ("second", 1, "s sec secs second seconds"),
)
SECONDS = {word: size for _, size, words in UNITS for word in words.split()}
AMOUNT = r"(\d+(?:\.\d+)?)\s*([a-z]+)(?![a-z])"
# What may stand between two amounts: spaces, a comma, "and".
BETWEEN = r"\s*,?\s*(?:and\s+)?"
# The longest length of time read by default: 10 years, which fits a timedelta and a Postgres integer.
LONGEST = 10 * 31536000
# How far from this year a year may be: back to the oldest birth year, ahead a century.
OLDEST_YEAR, YEARS_AHEAD = 1900, 100
MONTHS = (
    "january february march april may june july august september october november"
    " december"
).split()
WEEKDAYS = "monday tuesday wednesday thursday friday saturday sunday".split()
CLOCK = re.compile(r"(?:^| )(?:(\d{1,2})(?::(\d{2}))? ?(am|pm)?|(noon|midnight))$")
ISO_DAY = re.compile(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})")
NAMED_DAY = re.compile(
    r"(?:([a-z]+) (\d{1,2})(?:st|nd|rd|th)?|(\d{1,2})(?:st|nd|rd|th)? ([a-z]+))"
    r"(?: (\d{4}))?"
)
OFFSET = re.compile(r"(?:utc|gmt)?\s*([+-]?)\s*(\d{1,2})(?::?(\d{2}))?", re.IGNORECASE)
BAD_DURATION = (
    f"{NO} I can't read {{}} as a length of time. Write it like `1d 2h`, `90m` or"
    " `2 hours`."
)
TOO_SHORT = f"{NO} That is too short. The shortest I can take is {{}}."
TOO_LONG = f"{NO} That is too long. The longest I can take is {{}}."
BAD_WHEN = (
    f"{NO} I can't read {{}} as a date or time. Write it like `tomorrow 18:00`,"
    " `dec 24 6pm`, `{}-12-24` or `in 3 days`."
)
BAD_ZONE = (
    f"{NO} I can't read {{}} as a time zone. Use an offset like `UTC+8` or a name"
    " like `Europe/Berlin`."
)
PASSED = f"{NO} That time has already passed. Pick one in the future."
SKIPPED = (
    f"{NO} That time doesn't exist on that day, because the clocks go forward."
    " Pick a time an hour later."
)


class Unreadable(Exception):
    """What a member typed could not be read; its text is the sentence to answer with."""


def quoted(text) -> str:
    """Gives what was typed in backticks, cut short when it is long, or "that" when nothing was typed."""
    shown = " ".join(f"{'' if text is None else text}".replace("`", "'").split())
    if not shown:
        return "that"
    return f"`{shown[:50]}{'…' if len(shown) > 50 else ''}`"


def parse_duration(text: str, minimum: int = 1, maximum: int = LONGEST) -> int:
    """Reads a length of time like "1d 2h", "90m" or "2 hours" into seconds from `minimum` to `maximum`; raises Unreadable."""
    clean = f"{text}".lower().strip()
    try:
        if not re.fullmatch(rf"{AMOUNT}(?:{BETWEEN}{AMOUNT})*", clean):
            raise ValueError(text)
        parts = re.findall(AMOUNT, clean)
        total = sum(float(count) * SECONDS[unit] for count, unit in parts)
        seconds = round(min(total, maximum + 1))
    except (ValueError, OverflowError, KeyError):
        raise Unreadable(BAD_DURATION.format(quoted(text))) from None
    if seconds < minimum:
        raise Unreadable(TOO_SHORT.format(format_duration(minimum)))
    if seconds > maximum:
        raise Unreadable(TOO_LONG.format(format_duration(maximum)))
    return seconds


def format_duration(seconds: float, short: bool = False) -> str:
    """Gives seconds as "1 day, 2 hours and 30 minutes", or as "1d 2h 30m" when short; nothing readable or below zero is 0 seconds."""
    try:
        left, parts = max(0, round(float(seconds))), []
    except (TypeError, ValueError, OverflowError):
        left, parts = 0, []
    for name, size, _ in UNITS:
        count, left = divmod(left, size)
        if count and short:
            parts.append(f"{count}{name[0]}")
        elif count:
            parts.append(f"{count} {name}{'s' if count != 1 else ''}")
    if short or len(parts) < 2:
        return " ".join(parts) or ("0s" if short else "0 seconds")
    return f"{', '.join(parts[:-1])} and {parts[-1]}"


def zone_of(given=None) -> datetime.tzinfo:
    """Gives the time zone for an offset in hours, "UTC+8", "-05:30" or a name like "Europe/Berlin"; UTC for nothing."""
    if isinstance(given, datetime.tzinfo):
        return given
    if isinstance(given, bool):
        raise Unreadable(BAD_ZONE.format(quoted(given)))
    text = f"{'' if given is None else given}".strip()
    if text.lower() in ("", "utc", "gmt", "z"):
        return UTC
    try:
        offset = OFFSET.fullmatch(text)
        if offset:
            hours = int(offset[2]) + int(offset[3] or 0) / 60
            return hours_zone(-hours if offset[1] == "-" else hours)
        if isinstance(given, (int, float)):
            return hours_zone(given)
        return named_zone(text)
    except Exception:
        raise Unreadable(BAD_ZONE.format(quoted(text))) from None


def hours_zone(hours: float) -> datetime.tzinfo:
    """Gives the fixed zone this many hours from UTC; ValueError outside -12 to +14."""
    if not -12 <= hours <= 14:
        raise ValueError(hours)
    return datetime.timezone(datetime.timedelta(hours=hours))


@functools.lru_cache(maxsize=1)
def zone_names() -> dict:
    """Gives every time zone name by its lower-case spelling."""
    return {name.lower(): name for name in zoneinfo.available_timezones()}


def named_zone(name: str) -> datetime.tzinfo:
    """Gives the zone with this name, in whatever case it was typed; KeyError when there is none."""
    return zoneinfo.ZoneInfo(zone_names()[name.lower()])


def clock(text: str):
    """Splits a time of day off the end of the text; gives (the rest, hour, minute), with None for both when there is none."""
    found = CLOCK.search(text)
    if not found or not (found[2] or found[3] or found[4]):
        return text, None, None
    rest = text[: found.start()]
    if found[4]:
        return rest, 12 if found[4] == "noon" else 0, 0
    hour, minute, half = int(found[1]), int(found[2] or 0), found[3]
    if half and not 1 <= hour <= 12:
        raise ValueError(text)
    if half:
        hour = hour % 12 + (12 if half == "pm" else 0)
    return rest, hour, minute


def month(name: str) -> int:
    """Gives the number of a month written out or shortened to three letters or more; ValueError for anything else."""
    found = [
        number
        for number, full in enumerate(MONTHS, 1)
        if len(name) >= 3 and full.startswith(name)
    ]
    if len(found) != 1:
        raise ValueError(name)
    return found[0]


def year(text: str, today: datetime.date) -> int:
    """Reads a year that can be meant; ValueError for one long ago or far ahead, such as a time typed as "1800"."""
    number = int(text)
    if not OLDEST_YEAR <= number <= today.year + YEARS_AHEAD:
        raise ValueError(text)
    return number


def yearly(month_number: int, number: int, start: int) -> datetime.date:
    """Gives a day of a month in the first year from `start` that has it, so 29 February waits for a leap year; ValueError when no year has it."""
    for one in range(start, start + 8):
        with contextlib.suppress(ValueError):
            return datetime.date(one, month_number, number)
    raise ValueError(number)


def day(text: str, today: datetime.date):
    """Reads the date part; gives (the date, whether it may move on to its next occurrence), the date None when there is none."""
    if text == "":
        return None, True
    if text == "today":
        return today, False
    if text == "tomorrow":
        return today + datetime.timedelta(days=1), False
    names = [name for name in WEEKDAYS if len(text) >= 3 and name.startswith(text)]
    if len(names) == 1:
        ahead = (WEEKDAYS.index(names[0]) - today.weekday()) % 7
        return today + datetime.timedelta(days=ahead), True
    iso = ISO_DAY.fullmatch(text)
    if iso:
        return datetime.date(year(iso[1], today), int(iso[2]), int(iso[3])), False
    named = NAMED_DAY.fullmatch(text)
    if not named:
        raise ValueError(text)
    number, date = month(named[1] or named[4]), int(named[2] or named[3])
    if named[5]:
        return datetime.date(year(named[5], today), number, date), False
    return yearly(number, date, today.year), True


def passed(when: datetime.datetime, now: datetime.datetime) -> bool:
    """Says whether a time is not after now, by the real time and not by the clock, which repeats an hour when it goes back."""
    return when.astimezone(UTC) <= now.astimezone(UTC)


def moment(text: str, now: datetime.datetime) -> datetime.datetime:
    """Reads cleaned text against `now` in its zone; ValueError when it is no date or time, Unreadable for a bad length after "in"."""
    stamp = re.fullmatch(r"<t:(\d+)(?::[a-z])?>", text)
    if stamp:
        return datetime.datetime.fromtimestamp(int(stamp[1]), now.tzinfo)
    if text.startswith("in "):
        ahead = datetime.timedelta(seconds=parse_duration(text[3:], minimum=0))
        return (now.astimezone(UTC) + ahead).astimezone(now.tzinfo)
    rest, hour, minute = clock(text)
    date, moves = day(rest.strip(), now.date())
    if date is None and hour is None:
        raise ValueError(text)
    date = date or now.date()
    time = datetime.time(hour or 0, minute or 0)
    when = datetime.datetime.combine(date, time, now.tzinfo)
    if passed(when, now) and not passed(when.replace(fold=1), now):
        return when.replace(fold=1)
    if moves and passed(when, now):
        when = next_occurrence(when, rest.strip())
    return when


def next_occurrence(when: datetime.datetime, date_text: str) -> datetime.datetime:
    """Moves a time that has passed on to the next day, week or year, by how its date was written."""
    if not date_text:
        return when + datetime.timedelta(days=1)
    if NAMED_DAY.fullmatch(date_text):
        date = yearly(when.month, when.day, when.year + 1)
        return datetime.datetime.combine(date, when.time(), when.tzinfo)
    return when + datetime.timedelta(days=7)


def exists(when: datetime.datetime) -> bool:
    """Says whether a clock time happens in its zone; one in the hour the clocks skip going forward does not."""
    back = when.astimezone(UTC).astimezone(when.tzinfo)
    return back.replace(tzinfo=None) == when.replace(tzinfo=None)


def parse_when(text: str, zone=None, now=None, future: bool = False):
    """Reads a date or time like "tomorrow 18:00", "dec 24 6pm", "2026-12-24" or "in 3 days" into an aware time in `zone`; raises Unreadable."""
    here = zone_of(zone)
    now = (now or datetime.datetime.now(UTC)).astimezone(here)
    clean = re.sub(r"(\d)t(\d)", r"\1 \2", f"{text}".lower().replace(",", " "))
    clean = " ".join(clean.replace(" at ", " ").split())
    try:
        when = moment(clean, now)
    except (ValueError, OverflowError):
        raise Unreadable(BAD_WHEN.format(quoted(text), now.year + 1)) from None
    if not exists(when):
        raise Unreadable(SKIPPED)
    if future and passed(when, now):
        raise Unreadable(PASSED)
    return when


def stamp(when: datetime.datetime, style: str = "F") -> str:
    """Gives Discord's live timestamp for a time: "F" is the full date, "R" is "in 3 days"."""
    return f"<t:{int(when.timestamp())}:{style}>"


async def setup(bot) -> None:
    """Nothing to load; every file under `shared/` is loaded as an extension."""
