"""Date handling utilities for doxtr_doto.

Single source of truth for date parsing, formatting, and comparison.
All other modules should import from here instead of using direct
date.fromisoformat() calls.

This module provides:
- DotoDate: Immutable wrapper for consistent date handling
- Module-level convenience functions that delegate to DotoDate
"""

from __future__ import annotations

import math
import re
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING, Union

if TYPE_CHECKING:
    from collections.abc import Mapping

DateLike = Union[str, date, datetime, "DotoDate", None]

_ISO_FORMAT = "%Y-%m-%d"

# A due value may optionally carry a *naive, local* clock time appended to the
# calendar date. The project intentionally models dates as naive local (ruff
# DTZ is disabled); the time component follows the same convention -- it carries
# no timezone and is interpreted in the author's local wall-clock. This keeps
# the foundation simple for a later calendar-sync feature, which can attach a
# timezone at that boundary.
#
# Accepted time syntaxes appended to a ``YYYY-MM-DD`` date, separated by a
# single space or a ``T`` (ISO 8601 style):
#   * ``HH:MM``       e.g. ``16:00``
#   * ``HHh``         hour shorthand, e.g. ``16h`` -> ``16:00``
#   * ``HH:MM:SS``    e.g. ``16:00:31``
# A date with no time is still a pure date and behaves identically to before.
_HOUR_SHORTHAND_RE = re.compile(r"^(?P<hour>\d{1,2})h$", re.IGNORECASE)
_TIME_RE = re.compile(r"^(?P<hour>\d{1,2}):(?P<minute>\d{2})(?::(?P<second>\d{2}))?$")

# A task may carry an *estimate* of how long it is expected to take (used by
# calendar-sync to size the event, and surfaced as a display column). The
# estimate is modelled as a whole number of minutes and accepts a compact,
# human-friendly duration syntax so an author can write ``5m``, ``10m``,
# ``4h`` or a combined ``1h30m``:
#   * ``<n>m``        minutes, e.g. ``5m``, ``90m``
#   * ``<n>h``        hours, e.g. ``4h``
#   * ``<n>h<n>m``    hours + minutes, e.g. ``1h30m``
#   * ``<n>``         a bare integer is interpreted as minutes (``30`` -> 30m)
# Whitespace between components is tolerated (``1h 30m``) and matching is
# case-insensitive. The value is stored canonically as an ``int`` number of
# minutes; :func:`format_duration_minutes` renders it back to the compact form.
_DURATION_RE = re.compile(
    r"^\s*(?:(?P<hours>\d+)\s*h)?\s*(?:(?P<minutes>\d+)\s*m)?\s*$",
    re.IGNORECASE,
)
_BARE_INT_RE = re.compile(r"^\s*(?P<minutes>\d+)\s*$")


def parse_duration(value: str | int | float | None) -> int | None:
    """Parse an estimate/duration into a whole number of minutes.

    Accepts the compact duration syntax documented on :data:`_DURATION_RE`
    (``5m``, ``10m``, ``4h``, ``1h30m``) as well as a bare integer (treated as
    minutes) or a numeric ``int``/``float`` passed through directly (a float is
    truncated to whole minutes).

    Args:
        value: The duration string (e.g. ``"4h"``), a bare integer-as-string
            (``"30"``), a numeric ``int``/``float`` number of minutes, or
            ``None``/empty.

    Returns:
        The duration in whole minutes, or ``None`` for ``None``/empty input.

    Raises:
        ValueError: If a non-empty value is not a recognized duration or is
            not strictly positive.
        TypeError: If ``value`` is of an unsupported type (e.g. a list).
    """
    if value is None:
        return None
    # Accept numeric types directly. ``bool`` is a subclass of ``int`` but is
    # never a meaningful duration, so reject it explicitly rather than reading
    # ``True`` as 1 minute.
    if isinstance(value, bool):
        raise TypeError(f"Duration must be a number or string, not bool: {value!r}")
    if isinstance(value, (int, float)):
        # ``int(float('inf'))`` raises ``OverflowError`` (and ``int(nan)`` a
        # ``ValueError``). A hand-edited or foreign ``tasks.json`` can carry a
        # non-finite float via JSON's non-standard ``Infinity``/``NaN`` tokens,
        # so reject it as a plain ``ValueError`` that the forgiving
        # :func:`parse_duration_safe` wrapper already catches.
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError(f"Duration must be a finite number, got {value!r}.")
        minutes = int(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        bare = _BARE_INT_RE.match(text)
        if bare is not None:
            minutes = int(bare.group("minutes"))
        else:
            match = _DURATION_RE.match(text)
            if match is None or (match.group("hours") is None and match.group("minutes") is None):
                raise ValueError(
                    f"Invalid duration '{value}'. Expected e.g. '5m', '90m', "
                    "'4h', '1h30m', or a bare number of minutes."
                )
            hours = int(match.group("hours") or 0)
            mins = int(match.group("minutes") or 0)
            minutes = hours * 60 + mins
    else:
        raise TypeError(f"Duration must be a number or string, not {type(value).__name__}")
    if minutes <= 0:
        raise ValueError(f"Duration must be a positive number of minutes, got {minutes}.")
    return minutes


def parse_duration_safe(value: str | int | float | None) -> int | None:
    """Parse a duration, returning ``None`` for invalid/missing input.

    The forgiving counterpart to :func:`parse_duration`: it never raises, so
    render/sync seams that must not fail on malformed stored data (which may be
    hand-edited or produced by a foreign tool, so of any type) can call it
    directly.

    Args:
        value: Duration string, bare-int string, numeric ``int``/``float``
            minutes, or ``None`` -- or any other value, which yields ``None``.

    Returns:
        The duration in whole minutes, or ``None`` when missing/invalid.
    """
    try:
        return parse_duration(value)
    except (ValueError, TypeError):
        return None


def format_duration_minutes(minutes: int | None) -> str:
    """Render a minute count as the compact duration syntax.

    The inverse of :func:`parse_duration`: it produces the canonical form that
    round-trips back through the parser (``5`` -> ``"5m"``, ``60`` -> ``"1h"``,
    ``90`` -> ``"1h30m"``).

    Forgiving by design: a ``None`` or any non-positive / non-integer input
    (e.g. a hand-edited or foreign ``"estimate": "4h"`` stored string) yields
    ``""`` rather than raising, so render and RST-write seams that pass a stored
    value straight through cannot crash on malformed data.

    Args:
        minutes: Duration in whole minutes, or ``None``.

    Returns:
        The compact string (e.g. ``"1h30m"``), or ``""`` for ``None``/
        non-positive/non-integer input.
    """
    # ``bool`` is an ``int`` subclass but never a meaningful duration; exclude it.
    if not isinstance(minutes, int) or isinstance(minutes, bool) or minutes <= 0:
        return ""
    hours, mins = divmod(int(minutes), 60)
    if hours and mins:
        return f"{hours}h{mins}m"
    if hours:
        return f"{hours}h"
    return f"{mins}m"


# A *work-length* duration (a working day's or week's expected length, or a
# leave day's credited length) accepts a slightly richer syntax than the
# task-estimate :func:`parse_duration`: alongside ``8h24m``-style hour+minute
# combinations it also accepts a **decimal number of hours** (``8.4h`` ->
# 8h24m, ``40h`` -> 40h). A bare number is read as decimal hours too (``8.4``
# -> 8h24m), which is the natural reading for "the length of a working day".
# The value is stored canonically as a whole number of minutes.
#
#   * ``<x>h``        decimal hours, e.g. ``8.4h``, ``40h``, ``7.5h``
#   * ``<n>h<n>m``    hours + minutes, e.g. ``8h24m``, ``1h30m``
#   * ``<n>m``        minutes only, e.g. ``90m``
#   * ``<x>``         a bare number is read as decimal hours (``8.4`` -> 8h24m)
_WORK_LENGTH_HM_RE = re.compile(
    r"^\s*(?:(?P<hours>\d+)\s*h)?\s*(?:(?P<minutes>\d+)\s*m)?\s*$",
    re.IGNORECASE,
)
_WORK_LENGTH_DECIMAL_H_RE = re.compile(
    r"^\s*(?P<value>\d+(?:\.\d+)?)\s*h?\s*$",
    re.IGNORECASE,
)


def parse_work_length(value: str | int | float | None) -> int | None:
    """Parse a work day/week length into a whole number of minutes.

    Unlike the task-estimate :func:`parse_duration` (which reads a bare number
    as *minutes*), this reads a bare or ``h``-suffixed decimal as a number of
    *hours* so the natural "40h" (a work week) and "8.4h" (a working day)
    inputs mean what a user expects. It also accepts the compact ``8h24m``
    hour+minute form and a minutes-only ``90m`` form.

    Accepted forms (case-insensitive, whitespace tolerated):

    * ``"8.4h"`` / ``"40h"`` / ``"7.5h"`` - decimal hours.
    * ``"8h24m"`` / ``"1h30m"`` - hours + minutes.
    * ``"90m"`` - minutes only.
    * ``"8.4"`` - a bare number is read as decimal hours.
    * a numeric ``int``/``float`` - read as a number of *hours* (``8.4`` ->
      8h24m), matching the bare-string reading.

    Args:
        value: The work-length string, a numeric number of hours, or
            ``None``/empty.

    Returns:
        The length in whole minutes, or ``None`` for ``None``/empty input.

    Raises:
        ValueError: If a non-empty value is unrecognized, carries a fractional
            minute, or is not strictly positive.
        TypeError: If ``value`` is an unsupported type.
    """
    if value is None:
        return None
    if isinstance(value, bool):
        raise TypeError(f"Work length must be a number or string, not bool: {value!r}")
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError(f"Work length must be a finite number, got {value!r}.")
        minutes_f = float(value) * 60.0
        minutes = _work_length_round(minutes_f)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        minutes = _parse_work_length_text(text)
    else:
        raise TypeError(f"Work length must be a number or string, not {type(value).__name__}")
    if minutes <= 0:
        raise ValueError(f"Work length must be a positive duration, got {minutes} minutes.")
    return minutes


def _work_length_round(minutes_f: float) -> int:
    """Round a float minute count to a whole minute, rejecting fractions.

    A decimal-hours input such as ``8.4h`` yields exactly ``504`` minutes; a
    value that does not land on a whole minute (e.g. ``8.41h`` -> 504.6) is
    rejected so the stored canonical minute count is always exact.

    Args:
        minutes_f: The computed minute count (may carry float error).

    Returns:
        The whole-minute count.

    Raises:
        ValueError: If ``minutes_f`` is not (within tolerance) a whole minute.
    """
    rounded = round(minutes_f)
    if abs(minutes_f - rounded) > 1e-6:
        raise ValueError(
            f"Work length must resolve to a whole number of minutes, got {minutes_f:g}."
        )
    return int(rounded)


def _parse_work_length_text(text: str) -> int:
    """Parse a non-empty work-length string into whole minutes.

    Tries the ``8h24m`` / ``90m`` hour+minute form first (so an explicit
    ``m`` component is honoured), then falls back to the decimal-hours form
    (``8.4h`` / ``40h`` / bare ``8.4``).

    Args:
        text: The stripped work-length string.

    Returns:
        The length in whole minutes.

    Raises:
        ValueError: If ``text`` matches no recognized form.
    """
    hm = _WORK_LENGTH_HM_RE.match(text)
    if hm is not None and (hm.group("hours") is not None or hm.group("minutes") is not None):
        hours = int(hm.group("hours") or 0)
        mins = int(hm.group("minutes") or 0)
        return hours * 60 + mins
    dec = _WORK_LENGTH_DECIMAL_H_RE.match(text)
    if dec is not None:
        return _work_length_round(float(dec.group("value")) * 60.0)
    raise ValueError(
        f"Invalid work length {text!r}. Expected e.g. '40h', '8.4h', '8h24m', or '90m'."
    )


def parse_work_length_safe(value: str | int | float | None) -> int | None:
    """Parse a work length, returning ``None`` for invalid/missing input.

    The forgiving counterpart to :func:`parse_work_length` (never raises), for
    render/load seams that must tolerate malformed stored data.

    Args:
        value: Work-length string, numeric hours, or ``None``/other.

    Returns:
        The length in whole minutes, or ``None`` when missing/invalid.
    """
    try:
        return parse_work_length(value)
    except (ValueError, TypeError):
        return None


def format_work_length(minutes: int | None) -> str:
    """Render a work-length minute count as a compact ``HhMm`` string.

    Produces a form that round-trips back through :func:`parse_work_length`
    (``504`` -> ``"8h24m"``, ``2400`` -> ``"40h"``, ``480`` -> ``"8h"``). A
    ``None`` or non-positive/non-integer input yields ``""`` so render seams
    never crash on malformed data.

    Args:
        minutes: Work length in whole minutes, or ``None``.

    Returns:
        The compact string (e.g. ``"8h24m"``), or ``""`` for invalid input.
    """
    if not isinstance(minutes, int) or isinstance(minutes, bool) or minutes <= 0:
        return ""
    hours, mins = divmod(int(minutes), 60)
    if hours and mins:
        return f"{hours}h{mins}m"
    if hours:
        return f"{hours}h"
    return f"{mins}m"


def parse_time_token(token: str) -> time:
    """Parse a single time token into a naive :class:`datetime.time`.

    Accepts the documented time syntaxes (``HH:MM``, ``HHh``, ``HH:MM:SS``).
    This is the public helper for callers (e.g. the CLI relative-date parser)
    that must split a time suffix off before the date part is in ISO form.

    Args:
        token: The time portion of a due string (no date, already stripped).

    Returns:
        A naive ``time`` object (no timezone).

    Raises:
        ValueError: If the token is not a recognized/valid time.
    """
    shorthand = _HOUR_SHORTHAND_RE.match(token)
    if shorthand is not None:
        hour = int(shorthand.group("hour"))
        return time(hour=hour)

    match = _TIME_RE.match(token)
    if match is None:
        raise ValueError(f"Invalid time '{token}'")
    hour = int(match.group("hour"))
    minute = int(match.group("minute"))
    second = int(match.group("second") or 0)
    # time() validates the ranges (0-23 / 0-59) and raises ValueError otherwise.
    return time(hour=hour, minute=minute, second=second)


def _split_date_and_time(value: str) -> tuple[str, time | None]:
    """Split a due string into its date part and optional naive time part.

    The date and an optional time may be separated by a single space or a
    ``T`` (ISO 8601 style). A value with no separator is treated as date-only.

    Args:
        value: The already-stripped due string.

    Returns:
        A ``(date_str, time_or_none)`` tuple. ``time_or_none`` is ``None`` for a
        date-only value.

    Raises:
        ValueError: If a time part is present but not a recognized time.
    """
    # Prefer the ISO 'T' separator; fall back to a single space separator.
    if "T" in value:
        date_str, _, time_str = value.partition("T")
    elif " " in value:
        date_str, _, time_str = value.partition(" ")
    else:
        return value, None

    time_str = time_str.strip()
    if not time_str:
        return date_str.strip(), None
    return date_str.strip(), parse_time_token(time_str)


class DotoDate:
    """Immutable wrapper for consistent date handling throughout doto.

    Stores the date as a date object internally. Accepts strings,
    date objects, datetime objects, or None on construction via parse().

    Usage:
        d = DotoDate.parse("2026-08-15")
        d.isoformat()        # "2026-08-15"
        d.is_before(date.today())
        d.to_display("%b %d, %Y")  # "Aug 15, 2026"
        d.is_overdue()       # True if past today
        str(d)               # "2026-08-15"

    Comparison operators work with DotoDate, date objects, and ISO strings:
        d1 = DotoDate.parse("2026-08-15")
        d2 = DotoDate.parse("2026-08-20")
        d1 < d2              # True
        d1 < date(2026, 8, 20)  # True

    Comparison granularity: ``__eq__``/``__lt__``/``__gt__`` (and the
    ``is_before``/``is_after`` helpers) compare the calendar *date only* and
    ignore any time component -- two dues on the same day with different times
    compare equal and ``__hash__`` is date-based. ``is_overdue()`` is the
    exception: it is instant-aware when a time is present. For instant-level
    comparison (e.g. future calendar-sync change detection) use
    ``to_datetime()`` or compare ``isoformat()`` strings instead of ``==``.
    """

    __slots__ = ("_date", "_time")

    def __init__(self, value: date, time_part: time | None = None) -> None:
        """Initialize with a date object and an optional naive time.

        Use DotoDate.parse() for flexible input types.

        Args:
            value: A date object (not datetime, not string).
            time_part: Optional naive :class:`datetime.time` for a due that
                carries a clock time. ``None`` (the default) means date-only,
                which behaves exactly as before.

        Raises:
            TypeError: If value is not a date object, or time_part is not a
                naive time.
        """
        if not isinstance(value, date) or isinstance(value, datetime):
            raise TypeError(f"Expected date, got {type(value).__name__}")
        if time_part is not None:
            if not isinstance(time_part, time):
                raise TypeError(f"Expected time, got {type(time_part).__name__}")
            if time_part.tzinfo is not None:
                raise ValueError("DotoDate time must be naive (no timezone)")
        self._date = value
        self._time = time_part

    @classmethod
    def parse(cls, value: DateLike) -> DotoDate | None:
        """Parse any date-like value. Returns None for None/empty.

        Args:
            value: Date-like value to parse. Can be:
                - None: returns None
                - DotoDate: returns as-is
                - datetime: extracts date part
                - date: wraps in DotoDate
                - str: parses as ISO format (YYYY-MM-DD)

        Returns:
            DotoDate instance or None if value is None/empty.

        Raises:
            ValueError: If string is not valid ISO format.
            TypeError: If value is an unsupported type.
        """
        if value is None:
            return None
        if isinstance(value, DotoDate):
            return value
        if isinstance(value, datetime):
            # Backward compatible: a datetime is reduced to its date part (the
            # historical behavior). Time-bearing dues are expressed as strings
            # (``YYYY-MM-DDTHH:MM``) and parsed via the str branch below, so
            # created/updated datetimes keep rendering/serializing as before.
            return cls(value.date())
        if isinstance(value, date):
            return cls(value)
        if isinstance(value, str):
            v = value.strip()
            if not v:
                return None
            # Split off an optional time component, then parse the date part as
            # ISO format. A date-only string parses exactly as before.
            date_str, time_part = _split_date_and_time(v)
            parsed = date.fromisoformat(date_str)
            return cls(parsed, time_part)
        raise TypeError(f"Cannot parse date from {type(value).__name__}")

    @classmethod
    def parse_safe(cls, value: DateLike) -> DotoDate | None:
        """Like parse() but returns None instead of raising on bad input.

        Args:
            value: Date-like value to parse.

        Returns:
            DotoDate instance or None if value is None, empty, or invalid.
        """
        try:
            return cls.parse(value)
        except (ValueError, TypeError):
            return None

    @classmethod
    def today(cls) -> DotoDate:
        """Return today's date as a DotoDate.

        Returns:
            DotoDate for today.
        """
        return cls(date.today())

    def isoformat(self) -> str:
        """Return the due in ISO format.

        Date-only returns ``YYYY-MM-DD`` (unchanged). When a time is present it
        returns ``YYYY-MM-DDTHH:MM`` (or ``YYYY-MM-DDTHH:MM:SS`` when seconds
        are non-zero), i.e. an ISO 8601 datetime. This is the canonical storage
        string round-tripped through RST and JSON.

        Returns:
            ISO format string.
        """
        if self._time is None:
            return self._date.isoformat()
        return f"{self._date.isoformat()}T{self._format_time()}"

    def _format_time(self) -> str:
        """Return the time component as ``HH:MM`` or ``HH:MM:SS``.

        Seconds are only emitted when non-zero, so ``16:00`` round-trips as
        ``16:00`` (not ``16:00:00``) and ``16:00:31`` keeps its seconds.
        Returns an empty string when there is no time component.
        """
        if self._time is None:
            return ""
        t = self._time
        if t.second:
            return f"{t.hour:02d}:{t.minute:02d}:{t.second:02d}"
        return f"{t.hour:02d}:{t.minute:02d}"

    @property
    def has_time(self) -> bool:
        """Whether this due carries a clock time (vs being date-only).

        Returns:
            True when a time component is present.
        """
        return self._time is not None

    @property
    def time(self) -> time | None:
        """Get the underlying naive time component, or None if date-only.

        Returns:
            A naive :class:`datetime.time`, or None when date-only.
        """
        return self._time

    def to_datetime(self) -> datetime:
        """Return a naive :class:`datetime` combining the date and time.

        A date-only due is combined with midnight (00:00). The result is naive
        (no timezone), consistent with the project's naive-local model.

        Returns:
            Naive datetime for this due.
        """
        return datetime.combine(self._date, self._time or time())

    def to_display(self, fmt: str = _ISO_FORMAT) -> str:
        """Format the due for display.

        Date-only formats with ``fmt`` exactly as before. When a time is
        present it is appended as `` HH:MM`` (or `` HH:MM:SS`` with non-zero
        seconds), space-separated, so date-only display is 100% unchanged and
        time-bearing display shows the clock time.

        Args:
            fmt: strftime format string for the date part. Defaults to
                YYYY-MM-DD.

        Returns:
            Formatted display string.
        """
        date_text = self._date.strftime(fmt)
        if self._time is None:
            return date_text
        return f"{date_text} {self._format_time()}"

    def is_overdue(self) -> bool:
        """Check whether this due is in the past.

        Date-only: overdue once the day has fully passed (``date < today``),
        unchanged from before -- a task due today is NOT overdue.

        Time-bearing: overdue once the specific naive-local instant has passed
        (``datetime < now``), so a task due today at 16:00 becomes overdue at
        16:00 local, not at midnight.

        Returns:
            True if the due is in the past, False otherwise.
        """
        if self._time is None:
            return self._date < date.today()
        # datetime.now() is naive local by design (project-wide DTZ convention).
        return self.to_datetime() < datetime.now()

    def is_due_soon(self, days: int = 7) -> bool:
        """Check if this date is within the specified number of days.

        Args:
            days: Number of days to check. Defaults to 7.

        Returns:
            True if date is today or within the next N days.
        """
        today = date.today()
        return today <= self._date <= today + timedelta(days=days)

    def is_before(self, other: DateLike) -> bool:
        """Check if this date is before another date.

        Args:
            other: Date to compare against.

        Returns:
            True if this date is before other, False if other is None or
            this date is on or after other.
        """
        other_d = DotoDate.parse_safe(other)
        if other_d is None:
            return False
        return self._date < other_d._date

    def is_after(self, other: DateLike) -> bool:
        """Check if this date is after another date.

        Args:
            other: Date to compare against.

        Returns:
            True if this date is after other, False if other is None or
            this date is on or before other.
        """
        other_d = DotoDate.parse_safe(other)
        if other_d is None:
            return False
        return self._date > other_d._date

    def is_on_or_before(self, other: DateLike) -> bool:
        """Check if this date is on or before another date.

        Args:
            other: Date to compare against.

        Returns:
            True if this date is on or before other.
        """
        other_d = DotoDate.parse_safe(other)
        if other_d is None:
            return False
        return self._date <= other_d._date

    def is_on_or_after(self, other: DateLike) -> bool:
        """Check if this date is on or after another date.

        Args:
            other: Date to compare against.

        Returns:
            True if this date is on or after other.
        """
        other_d = DotoDate.parse_safe(other)
        if other_d is None:
            return False
        return self._date >= other_d._date

    def days_until(self) -> int:
        """Return the number of days until this date from today.

        Returns:
            Positive number if date is in future, negative if in past, 0 if today.
        """
        return (self._date - date.today()).days

    def add_days(self, days: int) -> DotoDate:
        """Return a new DotoDate with days added.

        Args:
            days: Number of days to add (can be negative).

        Returns:
            New DotoDate instance.
        """
        return DotoDate(self._date + timedelta(days=days))

    @property
    def date(self) -> date:
        """Get the underlying date object.

        Returns:
            Python date object.
        """
        return self._date

    def __str__(self) -> str:
        """Return ISO format string representation."""
        return self.isoformat()

    def __repr__(self) -> str:
        """Return detailed string representation."""
        return f"DotoDate({self.isoformat()!r})"

    def __eq__(self, other: object) -> bool:
        """Check equality with another date-like value."""
        if isinstance(other, DotoDate):
            return self._date == other._date
        if isinstance(other, date) and not isinstance(other, datetime):
            return self._date == other
        if isinstance(other, str):
            other_d = DotoDate.parse_safe(other)
            return other_d is not None and self._date == other_d._date
        return NotImplemented

    def __lt__(self, other: object) -> bool:
        """Check if this date is less than another."""
        if isinstance(other, DotoDate):
            return self._date < other._date
        if isinstance(other, date) and not isinstance(other, datetime):
            return self._date < other
        if isinstance(other, str):
            other_d = DotoDate.parse_safe(other)
            return other_d is not None and self._date < other_d._date
        return NotImplemented

    def __le__(self, other: object) -> bool:
        """Check if this date is less than or equal to another."""
        return self == other or self < other

    def __gt__(self, other: object) -> bool:
        """Check if this date is greater than another."""
        if isinstance(other, DotoDate):
            return self._date > other._date
        if isinstance(other, date) and not isinstance(other, datetime):
            return self._date > other
        if isinstance(other, str):
            other_d = DotoDate.parse_safe(other)
            return other_d is not None and self._date > other_d._date
        return NotImplemented

    def __ge__(self, other: object) -> bool:
        """Check if this date is greater than or equal to another."""
        return self == other or self > other

    def __hash__(self) -> int:
        """Return hash of the date."""
        return hash(self._date)


# --- Module-level convenience functions (thin wrappers) ---


def parse_date(value: DateLike) -> DotoDate | None:
    """Parse a date value, raising ValueError for invalid strings.

    Args:
        value: Date-like value to parse.

    Returns:
        DotoDate instance or None if value is None/empty.

    Raises:
        ValueError: If string is not valid ISO format.
    """
    return DotoDate.parse(value)


def parse_date_safe(value: DateLike) -> DotoDate | None:
    """Parse a date value, returning None for invalid/missing input.

    Args:
        value: Date-like value to parse.

    Returns:
        DotoDate instance or None if value is None, empty, or invalid.
    """
    return DotoDate.parse_safe(value)


def format_date_display(value: DateLike, fmt: str = _ISO_FORMAT) -> str:
    """Format a date for display, returning '' for None.

    Args:
        value: Date-like value to format.
        fmt: strftime format string. Defaults to YYYY-MM-DD.

    Returns:
        Formatted date string, or empty string if value is None/invalid.
    """
    d = DotoDate.parse_safe(value)
    return d.to_display(fmt) if d else ""


def normalize_date(value: DateLike) -> str | None:
    """Normalize a date to ISO string or None.

    Args:
        value: Date-like value to normalize.

    Returns:
        ISO format string or None.

    Raises:
        ValueError: If string is not valid ISO format.
    """
    d = DotoDate.parse(value)
    return d.isoformat() if d else None


def is_overdue(value: DateLike) -> bool:
    """Check if a date is in the past.

    Args:
        value: Date-like value to check.

    Returns:
        True if date is before today, False if None or on/after today.
    """
    d = DotoDate.parse_safe(value)
    return d.is_overdue() if d else False


def task_is_overdue(task: Mapping[str, object]) -> bool:
    """Return whether a dict-backed task is overdue.

    A task is overdue when it has a due date in the past *and* is not done.
    This is the single source of truth for the overdue rule on the plain-dict
    task shape used across the CLI (list table, stats, bulk update), so the
    ``status != "done"`` guard lives in exactly one place rather than being
    re-spelled -- sometimes as the literal ``"done"`` -- at each call site.

    The object-backed equivalent is :meth:`collectors.DotoTask.is_overdue`.

    Args:
        task: A task mapping with optional ``"due"`` and ``"status"`` keys.

    Returns:
        True if the task has a past due date and its status is not ``done``.
    """
    from doxtr_doto.constants import DONE_STATUS

    due = task.get("due")
    if not due or task.get("status") == DONE_STATUS:
        return False
    return is_overdue(due)  # type: ignore[arg-type]


def is_due_soon(value: DateLike, days: int = 7) -> bool:
    """Check if a date is within the specified number of days from today.

    Args:
        value: Date-like value to check.
        days: Number of days to check. Defaults to 7.

    Returns:
        True if date is today or within the next N days.
    """
    d = DotoDate.parse_safe(value)
    return d.is_due_soon(days) if d else False


def parse_signed_work_length(value: str | int | float | None) -> int | None:
    """Parse a signed overtime/compensation duration into whole minutes.

    Supports optional leading ``+`` or ``-`` signs as well as zero (``"0"``,
    ``"0h"``, ``"0m"``), decimal hours (``"+93.8h"``, ``"-4.5h"``), and compact
    ``HhMm`` forms (``"+93h48m"``, ``"-4h30m"``). Blank/``None`` returns ``None``.

    Args:
        value: Signed duration string, numeric hours (int/float), or ``None``/empty.

    Returns:
        Signed whole minutes, or ``None`` for ``None``/empty string.

    Raises:
        ValueError: If non-empty input cannot be parsed or is non-finite.
        TypeError: If ``value`` is a ``bool`` or unsupported type.
    """
    if value is None:
        return None
    if isinstance(value, bool):
        raise TypeError(f"Signed work length must be a number or string, not bool: {value!r}")
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError(f"Signed work length must be finite, got {value!r}.")
        sign = -1 if value < 0 else 1
        mins = _work_length_round(abs(float(value)) * 60.0)
        return 0 if mins == 0 else sign * mins
    if not isinstance(value, str):
        raise TypeError(
            f"Signed work length must be a number or string, not {type(value).__name__}"
        )
    text = value.strip()
    if not text:
        return None
    sign = 1
    if text[0] in {"+", "-"}:
        sign = -1 if text[0] == "-" else 1
        text = text[1:].strip()
    if not text:
        raise ValueError(f"Invalid signed work length {value!r}.")
    mins = _parse_work_length_text(text)
    return 0 if mins == 0 else sign * mins


def format_signed_work_length(minutes: int | None) -> str:
    """Format signed whole minutes as a compact round-tripping duration string.

    ``0`` renders as ``"0h"``, positive as ``"+<HhMm>"`` (e.g. ``"+93h48m"``),
    negative as ``"-<HhMm>"`` (e.g. ``"-4h30m"``), and ``None``/invalid as ``""``.
    """
    if minutes is None or isinstance(minutes, bool) or not isinstance(minutes, int):
        return ""
    if minutes == 0:
        return "0h"
    sign = "+" if minutes > 0 else "-"
    return f"{sign}{format_work_length(abs(minutes))}"
