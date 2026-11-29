"""Durations and dates as members type them, under shared/Utility/times.py."""

import datetime

import pytest

from shared.Utility import times
from shared.Utility.replies import NO

UTC = datetime.timezone.utc
# A Saturday, 17:00 UTC.
NOW = datetime.datetime(2026, 11, 28, 17, 0, tzinfo=UTC)


def at(*parts, hours=0):
    """An aware time, `hours` from UTC."""
    zone = datetime.timezone(datetime.timedelta(hours=hours))
    return datetime.datetime(*parts, tzinfo=zone)


@pytest.mark.parametrize(
    "text, seconds",
    [
        ("1d 2h", 93600),
        ("90m", 5400),
        ("2 hours", 7200),
        ("1w", 604800),
        ("1d2h30m", 95400),
        ("1.5h", 5400),
        ("1 day, 2 hours and 3 mins", 93780),
        ("  45 SEC ", 45),
        ("2wks 1hr", 1213200),
        ("1h 1h", 7200),
        ("1 minute 1 second", 61),
        ("1 day, and 2 hours", 93600),
        ("1y", 31536000),
        ("2 years 1 week", 63676800),
        ("10y", times.LONGEST),
    ],
)
def test_durations_are_read_into_seconds(text, seconds):
    assert times.parse_duration(text) == seconds


@pytest.mark.parametrize("text", ["0s", "0m", "0.4s", "0.49 seconds"])
def test_a_duration_that_comes_to_nothing_is_too_short(text):
    with pytest.raises(times.Unreadable) as raised:
        times.parse_duration(text)
    assert str(raised.value) == (
        f"{NO} That is too short. The shortest I can take is 1 second."
    )
    assert times.parse_duration(text, minimum=0) == 0


@pytest.mark.parametrize(
    "text", ["99999999999999999999w", "99999999999w", "11y", "10y 1s", "9" * 300 + "d"]
)
def test_a_duration_past_the_longest_is_refused_before_it_can_overflow(text):
    with pytest.raises(times.Unreadable) as raised:
        times.parse_duration(text)
    assert str(raised.value) == (
        f"{NO} That is too long. The longest I can take is 10 years."
    )


def test_the_longest_duration_fits_a_timedelta_and_a_postgres_integer():
    assert times.LONGEST < 2**31
    ahead = datetime.datetime.now(UTC) + datetime.timedelta(seconds=times.LONGEST)
    assert ahead.year < 9999


def test_a_caller_sets_its_own_shortest_and_longest():
    assert times.parse_duration("1m", minimum=60, maximum=3600) == 60
    assert times.parse_duration("1h", minimum=60, maximum=3600) == 3600
    with pytest.raises(times.Unreadable) as raised:
        times.parse_duration("59s", minimum=60)
    assert str(raised.value) == (
        f"{NO} That is too short. The shortest I can take is 1 minute."
    )
    with pytest.raises(times.Unreadable) as raised:
        times.parse_duration("61m", maximum=3600)
    assert str(raised.value) == (
        f"{NO} That is too long. The longest I can take is 1 hour."
    )
    assert times.parse_duration("20y", maximum=10**12) == 630720000


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        "90",
        "abc",
        "1h30",
        "5 fortnights",
        "-5m",
        "1 d x",
        "h",
        "1h and",
        "and 1h",
        "1h and and 30m",
        "1h,,,",
        "1hand 30m",
        "1e400s",
        None,
    ],
)
def test_an_unreadable_duration_says_how_to_write_one(text):
    with pytest.raises(times.Unreadable) as raised:
        times.parse_duration(text)
    shown = f"`{text.strip()}`" if text and text.strip() else "that"
    assert str(raised.value) == (
        f"{NO} I can't read {shown} as a length of time. Write it like `1d 2h`,"
        " `90m` or `2 hours`."
    )


def test_what_was_typed_is_shown_short_and_cannot_break_the_backticks():
    with pytest.raises(times.Unreadable) as raised:
        times.parse_duration("`x`" + "y" * 100)
    assert f" `'x'{'y' * 47}…` " in str(raised.value)
    assert times.quoted("a\nb   c") == "`a b c`"
    assert times.quoted("x" * 50) == f"`{'x' * 50}`"


@pytest.mark.parametrize(
    "seconds, long, short",
    [
        (0, "0 seconds", "0s"),
        (1, "1 second", "1s"),
        (60, "1 minute", "1m"),
        (5400, "1 hour and 30 minutes", "1h 30m"),
        (93784, "1 day, 2 hours, 3 minutes and 4 seconds", "1d 2h 3m 4s"),
        (604800, "1 week", "1w"),
        (1213200, "2 weeks and 1 hour", "2w 1h"),
        (59.6, "1 minute", "1m"),
        (31536000, "1 year", "1y"),
        (32745600, "1 year and 2 weeks", "1y 2w"),
        (-5, "0 seconds", "0s"),
    ],
)
def test_durations_are_written_in_words_and_short(seconds, long, short):
    assert times.format_duration(seconds) == long
    assert times.format_duration(seconds, short=True) == short
    assert times.parse_duration(short, minimum=0) == max(0, round(seconds))


@pytest.mark.parametrize(
    "stored", [float("nan"), float("inf"), -float("inf"), None, "soon", [], -1]
)
def test_a_stored_length_that_is_no_number_is_shown_as_nothing_and_never_raises(stored):
    assert times.format_duration(stored) == "0 seconds"
    assert times.format_duration(stored, short=True) == "0s"
    assert times.format_duration("90") == "1 minute and 30 seconds"


@pytest.mark.parametrize(
    "text, when",
    [
        ("tomorrow 18:00", at(2026, 11, 29, 18)),
        ("Tomorrow at 6pm", at(2026, 11, 29, 18)),
        ("tomorrow", at(2026, 11, 29)),
        ("today 23:30", at(2026, 11, 28, 23, 30)),
        ("today", at(2026, 11, 28)),
        ("2026-12-24", at(2026, 12, 24)),
        ("2026/12/24 18:00", at(2026, 12, 24, 18)),
        ("2026-12-24T18:00", at(2026, 12, 24, 18)),
        ("2020-01-02", at(2020, 1, 2)),
        ("in 3 days", at(2026, 12, 1, 17)),
        ("in 90m", at(2026, 11, 28, 18, 30)),
        ("dec 24 6pm", at(2026, 12, 24, 18)),
        ("Dec 24, 2026 at 6:30 PM", at(2026, 12, 24, 18, 30)),
        ("24 dec", at(2026, 12, 24)),
        ("24th december 2027", at(2027, 12, 24)),
        ("december 1st 12am", at(2026, 12, 1)),
        ("sept 3 2027 noon", at(2027, 9, 3, 12)),
        ("jan 5", at(2027, 1, 5)),
        ("nov 28 9am", at(2027, 11, 28, 9)),
        ("nov 28 18:00", at(2026, 11, 28, 18)),
        ("18:00", at(2026, 11, 28, 18)),
        ("16:00", at(2026, 11, 29, 16)),
        ("6:30 pm", at(2026, 11, 28, 18, 30)),
        ("12pm", at(2026, 11, 29, 12)),
        ("midnight", at(2026, 11, 29)),
        ("friday 6pm", at(2026, 12, 4, 18)),
        ("sun", at(2026, 11, 29)),
        ("saturday 18:00", at(2026, 11, 28, 18)),
        ("sat 9am", at(2026, 12, 5, 9)),
        ("<t:1700000000:R>", at(2023, 11, 14, 22, 13, 20)),
        ("<t:1700000000>", at(2023, 11, 14, 22, 13, 20)),
    ],
)
def test_dates_and_times_are_read_in_utc(text, when):
    found = times.parse_when(text, now=NOW)
    assert found == when and found.utcoffset() == datetime.timedelta(0)


@pytest.mark.parametrize(
    "text, zone, when",
    [
        ("tomorrow 18:00", "UTC+8", at(2026, 11, 30, 18, hours=8)),
        ("18:00", "UTC+8", at(2026, 11, 29, 18, hours=8)),
        ("today 9am", -8, at(2026, 11, 28, 9, hours=-8)),
        ("16:00", "-08:00", at(2026, 11, 28, 16, hours=-8)),
        ("2026-12-24", 5.5, at(2026, 12, 23, 18, 30)),
        ("dec 24 6pm", "America/Los_Angeles", at(2026, 12, 25, 2)),
        ("jul 1 2027 6pm", "america/los_angeles", at(2027, 7, 2, 1)),
        ("in 3 days", "Europe/Berlin", at(2026, 12, 1, 17)),
    ],
)
def test_dates_and_times_are_read_in_the_given_zone(text, zone, when):
    found = times.parse_when(text, zone, now=NOW)
    assert found == when and found.utcoffset() == times.zone_of(zone).utcoffset(found)


def test_in_counts_real_time_across_a_clock_change():
    before = at(2026, 3, 28, 12)
    found = times.parse_when("in 1 day", "Europe/Berlin", now=before)
    assert found == at(2026, 3, 29, 12)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "soon",
        "feb 30",
        "25:00",
        "18:75",
        "13pm",
        "0am",
        "12/24/2026",
        "dec",
        "tomorrow 6",
        "mar 5 99",
        "next friday",
        "ma 5",
        "2026-13-01",
        "dec 24 1800",
        "dec 24 0600",
        "dec 24 9999",
        "1899-12-31",
        "2127-01-01",
        "0000-01-01",
    ],
)
def test_an_unreadable_date_says_how_to_write_one(text):
    with pytest.raises(times.Unreadable) as raised:
        times.parse_when(text, now=NOW)
    shown = f"`{text}`" if text else "that"
    assert str(raised.value) == (
        f"{NO} I can't read {shown} as a date or time. Write it like `tomorrow"
        " 18:00`, `dec 24 6pm`, `2027-12-24` or `in 3 days`."
    )


def test_the_date_in_the_example_is_always_ahead():
    late = at(2030, 12, 30)
    with pytest.raises(times.Unreadable) as raised:
        times.parse_when("soon", now=late, future=True)
    assert "`2031-12-24`" in str(raised.value)
    assert times.parse_when("2031-12-24", now=late, future=True) > late


def test_a_year_is_one_a_member_can_mean():
    assert times.parse_when("3 may 1990", now=NOW) == at(1990, 5, 3)
    assert times.parse_when("1900-01-01", now=NOW) == at(1900, 1, 1)
    assert times.parse_when("dec 24 2126", now=NOW) == at(2126, 12, 24)


def test_a_bad_length_after_in_says_what_is_wrong_with_it():
    with pytest.raises(times.Unreadable) as raised:
        times.parse_when("in 99999999999w", now=NOW)
    assert str(raised.value) == (
        f"{NO} That is too long. The longest I can take is 10 years."
    )
    with pytest.raises(times.Unreadable) as raised:
        times.parse_when("in 2 fortnights", now=NOW)
    assert "I can't read `2 fortnights` as a length of time" in str(raised.value)
    with pytest.raises(times.Unreadable):
        times.parse_when("in 5", now=NOW)


def test_february_29_waits_for_a_leap_year():
    assert times.parse_when("feb 29", now=NOW) == at(2028, 2, 29)
    assert times.parse_when("29 feb 6pm", now=at(2028, 3, 1)) == at(2032, 2, 29, 18)
    assert times.parse_when("feb 29 2028", now=NOW) == at(2028, 2, 29)
    with pytest.raises(times.Unreadable):
        times.parse_when("feb 29 2027", now=NOW)


NEW_YORK = "America/New_York"


@pytest.mark.parametrize(
    "text", ["1:30am", "today 1:30am", "01:30", "2026-11-01 01:30"]
)
def test_a_time_ahead_is_never_in_the_past_in_the_hour_the_clocks_repeat(text):
    second_pass = at(2026, 11, 1, 6, 10)
    found = times.parse_when(text, NEW_YORK, now=second_pass, future=True)
    assert found.timestamp() == at(2026, 11, 1, 6, 30).timestamp()
    assert found > second_pass and (found.hour, found.fold) == (1, 1)


def test_a_time_gone_in_both_passes_of_the_repeated_hour_moves_on_or_is_refused():
    second_pass = at(2026, 11, 1, 6, 10)
    found = times.parse_when("1:05am", NEW_YORK, now=second_pass, future=True)
    assert found == at(2026, 11, 2, 6, 5)
    with pytest.raises(times.Unreadable) as raised:
        times.parse_when("today 1:05am", NEW_YORK, now=second_pass, future=True)
    assert "already passed" in str(raised.value)
    first_pass = at(2026, 11, 1, 5, 10)
    found = times.parse_when("1:30am", NEW_YORK, now=first_pass, future=True)
    assert found.timestamp() == at(2026, 11, 1, 5, 30).timestamp()
    assert found.fold == 0


def test_a_time_the_clocks_skip_going_forward_is_refused():
    with pytest.raises(times.Unreadable) as raised:
        times.parse_when("2026-03-08 02:30", NEW_YORK, now=at(2026, 3, 1))
    assert str(raised.value) == (
        f"{NO} That time doesn't exist on that day, because the clocks go forward."
        " Pick a time an hour later."
    )
    found = times.parse_when("2026-03-08 03:30", NEW_YORK, now=at(2026, 3, 1))
    assert found == at(2026, 3, 8, 7, 30)


def test_a_time_that_has_to_be_ahead_refuses_the_past():
    for text in ("2020-01-02", "today", "<t:1700000000:R>", "in 0s"):
        with pytest.raises(times.Unreadable) as raised:
            times.parse_when(text, now=NOW, future=True)
        assert str(raised.value) == (
            f"{NO} That time has already passed. Pick one in the future."
        )
    assert times.parse_when("in 1s", now=NOW, future=True) > NOW


def test_now_is_the_clock_when_none_is_given():
    found = times.parse_when("in 1h")
    ahead = found - datetime.datetime.now(UTC)
    assert datetime.timedelta(minutes=59) < ahead <= datetime.timedelta(hours=1)


@pytest.mark.parametrize(
    "given, hours",
    [
        (None, 0),
        ("", 0),
        ("utc", 0),
        ("GMT", 0),
        ("Z", 0),
        (0, 0),
        (-8, -8),
        (5.5, 5.5),
        ("8", 8),
        ("UTC+8", 8),
        ("utc +8", 8),
        ("GMT-3", -3),
        ("+05:30", 5.5),
        ("-0530", -5.5),
        ("+14", 14),
        ("-12", -12),
    ],
)
def test_zones_are_read_from_offsets(given, hours):
    assert times.zone_of(given).utcoffset(NOW) == datetime.timedelta(hours=hours)


def test_zones_are_read_from_names_and_passed_through():
    summer = at(2026, 7, 1)
    berlin = times.zone_of("europe/berlin")
    assert berlin.utcoffset(NOW) == datetime.timedelta(hours=1)
    assert berlin.utcoffset(summer) == datetime.timedelta(hours=2)
    assert times.zone_of("Asia/Kolkata").utcoffset(NOW) == datetime.timedelta(
        hours=5, minutes=30
    )
    assert times.zone_of(berlin) is berlin


@pytest.mark.parametrize(
    "typed, name",
    [("est", "EST"), ("us/pacific", "US/Pacific"), ("etc/gmt+5", "Etc/GMT+5")],
)
def test_a_zone_name_is_read_in_any_case(typed, name):
    assert times.zone_of(typed).key == name


@pytest.mark.parametrize(
    "given", ["mars", "+15", "-13", 99, "../etc/passwd", "a/b", "PST", True, False]
)
def test_an_unknown_zone_says_how_to_write_one(given):
    with pytest.raises(times.Unreadable) as raised:
        times.zone_of(given)
    assert str(raised.value) == (
        f"{NO} I can't read `{given}` as a time zone. Use an offset like `UTC+8` or a"
        " name like `Europe/Berlin`."
    )
    with pytest.raises(times.Unreadable):
        times.parse_when("tomorrow", given, now=NOW)


def test_times_are_shown_as_discord_timestamps():
    when = at(2026, 12, 24, 18, hours=8)
    assert times.stamp(when) == f"<t:{int(when.timestamp())}:F>"
    assert times.stamp(when, "R") == f"<t:{int(when.timestamp())}:R>"
    assert times.parse_when(times.stamp(when), now=NOW) == when


async def test_the_file_loads_as_an_extension():
    assert await times.setup(None) is None
