"""Time-management modal screens for ``doto tui``.

Three screens, all reachable from the main app:

* :class:`BreaksConfigScreen` — configure the recurring breaks (name, time,
  duration, leeway, optional auto-deduct flag) **and** the "work week"
  weekday set backing the summary panel's work-week net total. Persisted into
  the global config file (``breaks`` + ``workweek_days``). Breaks are recorded
  clock-out gaps by default; a break only auto-deducts a nominal duration when
  its ``auto`` column is enabled.
* :class:`WorkTimeScreen` — edit the global work clock's individual intervals
  (start/stop timestamps), add a new interval, or delete one, for a chosen
  day. Mirrors the "edit a finished doto's session" idea: a saved interval is
  rewritten in place.
* :class:`WorkStatsScreen` — the day/week/month/year work-statistics pop-up
  (opened with ``S`` from the ``time`` layout): per-period net/gross/break
  numbers plus a text/ASCII block-character bar chart of the period's
  sub-totals.

All three screens keep their business logic in small, importable helper
functions (:func:`parse_breaks_text`, :func:`format_breaks_text`,
:func:`parse_workweek_text`, :func:`format_workweek_text`,
:func:`interval_duration_seconds`, :func:`apply_interval_edit`,
:func:`render_bar_chart`, :func:`build_week_day_distribution`,
:func:`anchor_range_for`, :func:`shift_anchor`) so the
parsing/mutation/aggregation can be unit-tested without rendering Textual.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.css.query import NoMatches
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, ListItem, ListView, Static, TextArea

from doxtr_doto.cli.global_state import (
    DEFAULT_BREAK_LEEWAY_MINUTES,
    DEFAULT_DAY_LENGTH_MINUTES,
    DEFAULT_HOLIDAY_ALLOWANCE_DAYS,
    DEFAULT_WORKWEEK_DAYS,
    BreakConfig,
)
from doxtr_doto.cli.session import format_duration
from doxtr_doto.constants import WEEKDAY_ABBR
from doxtr_doto.date_utils import format_work_length
from doxtr_doto.sync.json_store import WorkLog
from doxtr_doto.time_tracking import (
    LongSessionFinding,
    add_interval,
    elapsed_seconds,
    find_long_sessions,
    long_session_threshold_seconds,
    parse_timestamp,
    remove_interval,
    set_interval,
)

if TYPE_CHECKING:
    from doxtr_doto.cli.main import DotoContext
    from doxtr_doto.work_report import TaskHours


# --- Pure helpers (unit-testable without Textual) -------------------------

#: Commented example/header shown at the top of the breaks editor. Every line
#: starts with ``#`` so :func:`parse_breaks_text` skips it; the user edits the
#: real break rows beneath it.
BREAKS_EXAMPLE_HEADER = (
    "# Configure recurring breaks, one per line:\n"
    "#   name,HH:MM,duration[,leeway[,auto]]\n"
    "# duration and leeway are in minutes; leeway defaults to "
    f"{DEFAULT_BREAK_LEEWAY_MINUTES}.\n"
    "# 'auto' (yes/no, default no) auto-deducts the duration only if you work\n"
    "# straight through without clocking out; by default a break is just the\n"
    "# real clock-out gap you record and nothing extra is deducted.\n"
    "# Lines starting with '#' and blank lines are ignored.\n"
    "# Example:\n"
    "#   Breakfast,08:00,20,15\n"
    "#   Lunch,12:00,60,30\n"
    "#   Dinner,18:30,45,30,yes\n"
)


def format_breaks_text(breaks: list[BreakConfig], include_header: bool = False) -> str:
    """Render breaks as an editable ``name,HH:MM,duration,leeway[,auto]`` block.

    One break per line. This is the text shown in the breaks editor so the
    user can edit all breaks at once. The optional trailing ``auto`` column
    (``yes``/``no``) is only emitted when the break opted into auto-deduction,
    keeping the common (recorded-break) rows compact.

    Args:
        breaks: The configured breaks.
        include_header: When True, prepend :data:`BREAKS_EXAMPLE_HEADER` (a
            commented usage example) above the real rows. The header is made
            entirely of ``#`` lines so a round-trip through
            :func:`parse_breaks_text` ignores it.

    Returns:
        A newline-separated block, one ``name,time,duration,leeway[,auto]`` per
        row, optionally preceded by the commented example header.
    """
    rows = "\n".join(
        f"{b.name},{b.time},{b.duration_minutes},{b.leeway_minutes}"
        + (",yes" if b.auto_deduct else "")
        for b in breaks
    )
    if include_header:
        return BREAKS_EXAMPLE_HEADER + ("\n" + rows if rows else "")
    return rows


def parse_breaks_text(text: str) -> list[BreakConfig]:
    """Parse the breaks editor text block into :class:`BreakConfig` list.

    Each non-empty line must be ``name,HH:MM,duration[,leeway[,auto]]``. The
    leeway column is optional and defaults to
    :data:`DEFAULT_BREAK_LEEWAY_MINUTES`. The optional ``auto`` column accepts
    ``yes``/``no``/``true``/``false``/``1``/``0`` (default ``no``) and controls
    whether the break auto-deducts its duration (legacy straight-through
    behavior) rather than being represented purely by the real recorded
    clock-out gap. Blank lines and *comment* lines (those whose first
    non-whitespace character is ``#``) are ignored, so the editor can ship a
    commented example block the user edits around.

    Args:
        text: The editor text block.

    Returns:
        Parsed breaks.

    Raises:
        ValueError: On a malformed line (surfaced to the user as an error).
    """
    breaks: list[BreakConfig] = []
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 3:
            raise ValueError(
                f"Line {lineno}: expected 'name,HH:MM,duration[,leeway[,auto]]', got {raw!r}."
            )
        name, time_str, duration_str = parts[0], parts[1], parts[2]
        leeway_str = parts[3] if len(parts) >= 4 and parts[3] else str(DEFAULT_BREAK_LEEWAY_MINUTES)
        auto_str = parts[4] if len(parts) >= 5 else ""
        if not name:
            raise ValueError(f"Line {lineno}: break name must not be empty.")
        hhmm = time_str.split(":")
        if len(hhmm) != 2:
            raise ValueError(f"Line {lineno}: time {time_str!r} must be HH:MM.")
        try:
            hour, minute = int(hhmm[0]), int(hhmm[1])
            duration = int(duration_str)
            leeway = int(leeway_str)
        except ValueError as exc:
            raise ValueError(f"Line {lineno}: numeric field invalid ({exc}).") from exc
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise ValueError(f"Line {lineno}: time {time_str!r} out of range.")
        if duration < 0 or leeway < 0:
            raise ValueError(f"Line {lineno}: duration/leeway must be non-negative.")
        auto_deduct = _parse_auto_flag(auto_str, lineno)
        breaks.append(
            BreakConfig(
                name=name,
                time=f"{hour:02d}:{minute:02d}",
                duration_minutes=duration,
                leeway_minutes=leeway,
                auto_deduct=auto_deduct,
            )
        )
    return breaks


#: Tokens accepted for the breaks editor's optional ``auto`` column, mapped to
#: the resulting ``auto_deduct`` boolean. Matched case-insensitively.
_AUTO_TRUE_TOKENS = frozenset({"yes", "y", "true", "t", "1", "auto"})
_AUTO_FALSE_TOKENS = frozenset({"", "no", "n", "false", "f", "0"})


def _parse_auto_flag(token: str, lineno: int) -> bool:
    """Parse the optional ``auto`` column into a boolean.

    Args:
        token: The raw ``auto`` cell (may be empty when the column is omitted).
        lineno: The 1-based line number, for error messages.

    Returns:
        True when the break opts into auto-deduction, else False.

    Raises:
        ValueError: On an unrecognized token.
    """
    value = token.strip().lower()
    if value in _AUTO_TRUE_TOKENS:
        return True
    if value in _AUTO_FALSE_TOKENS:
        return False
    raise ValueError(f"Line {lineno}: auto flag {token!r} must be yes/no.")


def interval_duration_seconds(started_at: str, stopped_at: str | None) -> int | None:
    """Return the whole-second duration of a work interval, or None.

    Pure (no Textual, no I/O) so the live-duration field in
    :class:`WorkIntervalEditScreen` can be unit-tested directly. Reuses
    :func:`doxtr_doto.time_tracking.parse_timestamp` so it accepts the same
    ISO 8601 strings the editor's inputs hold.

    Args:
        started_at: The interval's start timestamp (ISO 8601). May be blank.
        stopped_at: The interval's stop timestamp (ISO 8601), or None/blank
            for a still-running (open) interval.

    Returns:
        The duration ``stop - start`` in whole seconds, or ``None`` when it
        cannot be computed: a blank/missing stop (running interval), an
        unparseable start or stop timestamp, or a stop that is not strictly
        after the start.
    """
    if not started_at or not started_at.strip():
        return None
    if not stopped_at or not stopped_at.strip():
        return None
    try:
        start_dt = parse_timestamp(started_at.strip())
        stop_dt = parse_timestamp(stopped_at.strip())
    except (ValueError, TypeError):
        return None
    if stop_dt <= start_dt:
        return None
    return int((stop_dt - start_dt).total_seconds())


#: Monday-first weekday abbreviations lowercased for matching, derived from the
#: canonical :data:`doxtr_doto.constants.WEEKDAY_ABBR` tuple so the ordering
#: cannot drift from the title-case display labels in
#: :mod:`doxtr_doto.cli.tui.widgets` (both share one source of truth). Indexed
#: by Python's :meth:`datetime.date.weekday` convention (Monday=0 .. Sunday=6).
_WORKWEEK_ABBR = tuple(abbr.lower() for abbr in WEEKDAY_ABBR)


def format_workweek_text(workweek_days: list[int]) -> str:
    """Render a workweek-day set as the editable comma-separated input value.

    Produces the compact numeric form (e.g. ``"0,1,2,3,4"``) shown in the
    workweek field of :class:`BreaksConfigScreen`. Weekday numbers use
    Python's Monday=0 .. Sunday=6 convention and are sorted/de-duplicated.

    Args:
        workweek_days: Weekday numbers (any order).

    Returns:
        A comma-separated string of the sorted, de-duplicated weekday numbers.
    """
    return ",".join(str(d) for d in sorted({d for d in workweek_days if 0 <= d <= 6}))


def parse_workweek_text(text: str) -> list[int]:
    """Parse the workweek editor input into a sorted weekday-number list.

    Accepts either numeric weekday tokens (``"0,1,2,3,4"`` with Monday=0 ..
    Sunday=6) or three-letter weekday abbreviations (``"Mon-Fri"``,
    ``"mon,tue,wed"``). Both ``,`` and ``-`` act as separators, and a numeric
    ``a-b`` or abbreviation ``Mon-Fri`` form is expanded to the inclusive
    range between its endpoints. Whitespace and empty tokens are ignored.
    The result is de-duplicated and sorted ascending.

    Args:
        text: The raw workweek field value.

    Returns:
        A sorted, de-duplicated list of weekday numbers in ``0..6``.

    Raises:
        ValueError: If the field is empty/blank or contains an unrecognized
            or out-of-range token, so the modal can surface an inline error
            without closing.
    """
    raw = text.strip()
    if not raw:
        raise ValueError("Work week must list at least one day.")

    def _token_to_day(tok: str) -> int:
        tok = tok.strip().lower()
        if not tok:
            raise ValueError("Empty weekday token in work week.")
        if tok.isdigit():
            value = int(tok)
            if not 0 <= value <= 6:
                raise ValueError(f"Weekday {tok!r} out of range (expected 0-6, Mon=0).")
            return value
        if tok[:3] in _WORKWEEK_ABBR:
            return _WORKWEEK_ABBR.index(tok[:3])
        raise ValueError(f"Unrecognized weekday {tok!r}; use 0-6 (Mon=0) or Mon..Sun.")

    days: set[int] = set()
    # Split on commas first; each comma-part may itself be an ``a-b`` range.
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        # A range uses a ``-`` that is not the token's leading character (so a
        # bare numeric token is not mistaken for a range).
        dash = part.find("-", 1)
        if dash != -1:
            lo = _token_to_day(part[:dash])
            hi = _token_to_day(part[dash + 1 :])
            if hi < lo:
                lo, hi = hi, lo
            days.update(range(lo, hi + 1))
        else:
            days.add(_token_to_day(part))
    if not days:
        raise ValueError("Work week must list at least one day.")
    return sorted(days)


def parse_work_length_field(text: str, label: str) -> int | None:
    """Parse a work day/week length field value into whole minutes, or None.

    A blank value returns ``None`` (meaning "leave unset" / "derive from the
    day length" for the week field). Delegates to
    :func:`doxtr_doto.date_utils.parse_work_length` so the field accepts the
    same ``40h`` / ``8.4h`` / ``8h24m`` syntax as the CLI.

    Args:
        text: The raw field value.
        label: A human label for the field (used in the error message).

    Returns:
        The length in whole minutes, or ``None`` when the field is blank.

    Raises:
        ValueError: On an unparseable/non-positive value, so the modal can
            surface an inline error without closing.
    """
    from doxtr_doto.date_utils import parse_work_length

    raw = text.strip()
    if not raw:
        return None
    try:
        minutes = parse_work_length(raw)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"{label}: {exc}") from exc
    if not minutes:
        raise ValueError(f"{label} must be a positive duration.")
    return minutes


def parse_holiday_allowance_field(text: str) -> float:
    """Parse the holiday-allowance field into a non-negative number of days.

    Accepts whole or half days (``"25"``, ``"27.5"``). A blank value is an
    error (the allowance always has a value).

    Args:
        text: The raw field value.

    Returns:
        The allowance in days (float).

    Raises:
        ValueError: On a blank, non-numeric, or negative value.
    """
    raw = text.strip()
    if not raw:
        raise ValueError("Holiday allowance must be a number of days.")
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"Holiday allowance {raw!r} is not a number.") from exc
    if value < 0:
        raise ValueError("Holiday allowance must not be negative.")
    return value


def format_holiday_allowance_field(days: float) -> str:
    """Render a holiday-allowance day count for the editor input.

    Drops a trailing ``.0`` on whole numbers (``25.0`` -> ``"25"``) so the
    field reads cleanly.

    Args:
        days: The allowance in days.

    Returns:
        The field string.
    """
    if days == int(days):
        return str(int(days))
    return f"{days:g}"


def parse_overtime_compensation_field(text: str) -> int:
    """Parse initial overtime/undertime balance input into signed whole minutes."""
    from doxtr_doto.date_utils import parse_signed_work_length

    raw = text.strip()
    if not raw:
        return 0
    try:
        minutes = parse_signed_work_length(raw)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"Initial overtime balance: {exc}") from exc
    return 0 if minutes is None else minutes


def format_overtime_compensation_field(minutes: int) -> str:
    """Render signed overtime compensation minutes for an editor Input."""
    from doxtr_doto.date_utils import format_signed_work_length

    return format_signed_work_length(minutes) or "0h"


#: Leave kinds accepted by the TUI leave configurator, in cycle order. Kept in
#: sync with :data:`doxtr_doto.cli.global_state.LEAVE_KINDS` but imported
#: lazily inside the screen to avoid a module-load dependency.
_LEAVE_KIND_CYCLE = ("holiday", "sick")


def parse_leave_date_field(text: str, label: str) -> date:
    """Parse a leave date-field value into a concrete :class:`date`.

    Reuses :func:`doxtr_doto.cli.commands.add.parse_relative_date` so the TUI
    leave fields accept the same relative expressions as ``doto add`` /
    ``doto leave`` (``today``, ``tomorrow``, ``friday``, ``+7d``, ISO). Any
    time suffix is dropped (leave is a whole-day concept).

    Args:
        text: The raw field value.
        label: A human label for the field (used in the error message).

    Returns:
        The resolved calendar date.

    Raises:
        ValueError: On an empty or unparseable value, so the modal can surface
            an inline error without closing.
    """
    from doxtr_doto.cli.commands.add import parse_relative_date

    raw = text.strip()
    if not raw:
        raise ValueError(f"{label} is required.")
    try:
        resolved = parse_relative_date(raw)
    except ValueError as exc:
        raise ValueError(f"{label}: {exc}") from exc
    iso = resolved.split("T", 1)[0]
    try:
        return date.fromisoformat(iso)
    except ValueError as exc:
        raise ValueError(f"{label}: {raw!r} is not a valid date.") from exc


def apply_interval_edit(
    worklogs: list[WorkLog],
    index: int | None,
    started_at: str,
    stopped_at: str | None,
) -> list[WorkLog]:
    """Apply an add/edit of a single work-clock interval.

    Validates the timestamps and (when both ends are set) their ordering,
    then returns a new worklog list with the interval added (``index is
    None``) or replaced (existing ``index``).

    Args:
        worklogs: The current work-clock intervals.
        index: Index to replace, or None to append a new interval.
        started_at: ISO 8601 start timestamp.
        stopped_at: ISO 8601 stop timestamp, or None for an open interval.

    Returns:
        A new worklog list.

    Raises:
        ValueError: On an unparseable timestamp or stop-before-start.
    """
    start_dt = parse_timestamp(started_at)
    start_iso = start_dt.isoformat()
    stop_iso: str | None = None
    if stopped_at:
        stop_dt = parse_timestamp(stopped_at)
        if stop_dt <= start_dt:
            raise ValueError("Stop time must be after start time.")
        stop_iso = stop_dt.isoformat()
    if index is None:
        return add_interval(worklogs, start_iso, stop_iso)
    return set_interval(worklogs, index, start_iso, stop_iso)


def intervals_for_day(
    worklogs: list[WorkLog],
    day: date,
) -> list[tuple[int, WorkLog]]:
    """Return ``(global_index, interval)`` pairs whose start is on ``day``.

    The global index is preserved so edits/deletes target the right entry in
    the full worklog list.

    Args:
        worklogs: The full work-clock interval list.
        day: The calendar day to filter by (local start date).

    Returns:
        List of ``(index, interval)`` for intervals starting on ``day``.
    """
    rows: list[tuple[int, WorkLog]] = []
    for i, log in enumerate(worklogs):
        started_raw = log.get("started_at")
        if not started_raw:
            continue
        if parse_timestamp(str(started_raw)).date() == day:
            rows.append((i, log))
    return rows


#: The block character used to draw filled portions of a text bar chart.
BAR_CHAR = "\u2588"


def render_bar_chart(
    rows: list[tuple[str, int]],
    width: int = 20,
    value_formatter: Any = None,
) -> list[str]:
    """Render labelled numeric rows as text/ASCII block-character bar lines.

    Each output line is ``"<label>  <bars> <value>"``: the label is padded to
    the widest label so the bars align, the bar is drawn with the block
    character :data:`BAR_CHAR` (``█``) scaled against the largest value, and
    the formatted value is appended. This is a pure, Textual-free helper so it
    can be unit-tested directly and reused by any renderer; the
    :class:`WorkStatsScreen` joins the returned lines with newlines.

    A zero or negative maximum (every value is zero) yields empty bars, so an
    all-zero chart still renders its labels and ``0`` values without dividing
    by zero.

    Args:
        rows: ``(label, value)`` pairs, in display order. Values are treated as
            non-negative (negatives are clamped to zero for bar length).
        width: The number of characters the largest bar spans (>= 1).
        value_formatter: Optional ``int -> str`` callable to format each
            value column (e.g. :func:`doxtr_doto.cli.session.format_duration`).
            Defaults to ``str``.

    Returns:
        One rendered line per input row (an empty list for no rows).
    """
    if not rows:
        return []
    width = max(1, int(width))
    fmt = value_formatter if value_formatter is not None else str
    label_width = max(len(label) for label, _ in rows)
    max_value = max((max(0, value) for _, value in rows), default=0)
    lines: list[str] = []
    for label, value in rows:
        value = max(0, int(value))
        if max_value > 0:
            filled = round(width * value / max_value)
        else:
            filled = 0
        bar = BAR_CHAR * filled
        lines.append(f"{label.ljust(label_width)}  {bar.ljust(width)} {fmt(value)}")
    return lines


def build_week_day_distribution(
    worklogs: list[WorkLog],
    anchor: date,
    specs: list[Any],
    now: datetime,
    *,
    leave: list[Any] | None = None,
    day_length_minutes: int | None = None,
    week_length_minutes: int | None = None,
    workweek_days: list[int] | None = None,
) -> list[tuple[str, int]]:
    """Return per-weekday net work seconds (including leave credit) for ``anchor``'s week."""
    from doxtr_doto.cli.global_state import DEFAULT_WORKWEEK_DAYS
    from doxtr_doto.work_report import (
        compute_day,
        leave_credit_for_day,
        normalize_leave_specs,
        week_range,
    )

    start, _end = week_range(anchor)
    labels = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    leave_specs = normalize_leave_specs(leave)
    effective_days = (
        list(workweek_days) if workweek_days is not None else list(DEFAULT_WORKWEEK_DAYS)
    )
    rows: list[tuple[str, int]] = []
    for offset, label in enumerate(labels):
        day = start + timedelta(days=offset)
        work = compute_day(worklogs, day, specs, now)
        net = work.net_seconds
        if leave_specs and day_length_minutes is not None:
            net += leave_credit_for_day(
                day,
                leave_specs,
                day_length_minutes=day_length_minutes,
                week_length_minutes=week_length_minutes,
                workweek_days=effective_days,
            )
        rows.append((label, net))
    return rows


#: The granularities the statistics pop-up can switch between, in cycle order.
STATS_GRANULARITIES = ("day", "week", "month", "year")


def anchor_range_for(granularity: str, anchor: date) -> tuple[date, date]:
    """Return the inclusive ``(start, end)`` range for a granularity + anchor.

    Reuses the :mod:`doxtr_doto.work_report` range helpers so the stats
    pop-up's period math matches the rest of the app.

    Args:
        granularity: One of :data:`STATS_GRANULARITIES`.
        anchor: The anchor date the period is built around.

    Returns:
        The inclusive date range for the period.

    Raises:
        ValueError: On an unknown granularity.
    """
    from doxtr_doto.work_report import (
        day_range,
        month_range,
        week_range,
        year_range,
    )

    if granularity == "day":
        return day_range(anchor)
    if granularity == "week":
        return week_range(anchor)
    if granularity == "month":
        return month_range(anchor)
    if granularity == "year":
        return year_range(anchor.year)
    raise ValueError(f"Unknown granularity {granularity!r}.")


def shift_anchor(granularity: str, anchor: date, direction: int) -> date:
    """Return the anchor moved one period in ``direction`` for a granularity.

    Args:
        granularity: One of :data:`STATS_GRANULARITIES`.
        anchor: The current anchor date.
        direction: ``-1`` for the previous period, ``+1`` for the next.

    Returns:
        The new anchor date (normalized to the first day of the new period for
        week/month/year so repeated moves stay stable).

    Raises:
        ValueError: On an unknown granularity.
    """
    from doxtr_doto.work_report import month_range, week_range

    step = 1 if direction >= 0 else -1
    if granularity == "day":
        return anchor + timedelta(days=step)
    if granularity == "week":
        start, _end = week_range(anchor)
        return start + timedelta(days=7 * step)
    if granularity == "month":
        start, _end = month_range(anchor)
        if step > 0:
            if start.month == 12:
                return start.replace(year=start.year + 1, month=1)
            return start.replace(month=start.month + 1)
        if start.month == 1:
            return start.replace(year=start.year - 1, month=12)
        return start.replace(month=start.month - 1)
    if granularity == "year":
        return date(anchor.year + step, 1, 1)
    raise ValueError(f"Unknown granularity {granularity!r}.")


def task_breakdown_chart_rows(
    tasks: list[TaskHours],
    max_rows: int = 10,
) -> list[tuple[str, int]]:
    """Return the ``(label, seconds)`` bar-chart rows for a task breakdown.

    Turns the per-task entries of a
    :class:`doxtr_doto.work_report.TaskBreakdown` into labelled rows for the
    pure :func:`render_bar_chart`. Each label is the task's namespaced
    ``repo#id`` so a doto is identifiable in the chart; the rows are already
    sorted descending by seconds (``compute_task_breakdown`` sorts them) and
    are capped to ``max_rows`` so a very wide report still renders compactly.
    Pure (no Textual, no I/O) so it is directly unit-testable.

    Args:
        tasks: The :class:`doxtr_doto.work_report.TaskHours` entries from a
            breakdown (``breakdown.tasks``), in descending-seconds order.
        max_rows: The maximum number of rows to return (>= 1); extra tasks
            beyond this are omitted from the chart.

    Returns:
        ``(label, seconds)`` rows ready for :func:`render_bar_chart`, capped
        to ``max_rows`` (an empty list for no tasks).
    """
    from doxtr_doto.cli.session import namespaced_id

    limit = max(1, int(max_rows))
    rows: list[tuple[str, int]] = []
    for task in tasks[:limit]:
        rows.append((namespaced_id(task.repo, task.task_id), task.seconds))
    return rows


def task_repo_chart_rows(per_repo: dict[str, int]) -> list[tuple[str, int]]:
    """Return the ``(repo, seconds)`` bar-chart rows for a breakdown's repos.

    Turns a breakdown's ``per_repo`` mapping into labelled rows for
    :func:`render_bar_chart`, sorted descending by seconds. Pure (no Textual,
    no I/O) so it is directly unit-testable.

    Args:
        per_repo: The ``repo -> seconds`` mapping from a
            :class:`doxtr_doto.work_report.TaskBreakdown`.

    Returns:
        ``(repo, seconds)`` rows sorted descending by seconds (an empty list
        when the mapping is empty).
    """
    return sorted(per_repo.items(), key=lambda kv: kv[1], reverse=True)


def task_interval_display_rows(
    worklogs: list[WorkLog],
) -> list[tuple[int, str, str, int | None]]:
    """Return ``(index, start, stop, duration_seconds)`` rows for a task's log.

    Mirrors :func:`intervals_for_day` but for *all* of a single task's
    worklog intervals (the per-doto session list the
    :class:`TaskSessionsScreen` renders), not a single day of the global work
    clock. The global index into ``worklogs`` is preserved so edits/deletes
    target the right entry via :func:`apply_interval_edit` /
    :func:`doxtr_doto.time_tracking.remove_interval`. Pure (no Textual, no
    I/O) so it is directly unit-testable.

    Args:
        worklogs: The task's worklog intervals.

    Returns:
        One ``(index, started_at, stopped_at_or_blank, duration_seconds)``
        tuple per worklog, in list order. ``duration_seconds`` is ``None``
        for a running interval or an unparseable timestamp.
    """
    rows: list[tuple[int, str, str, int | None]] = []
    for index, log in enumerate(worklogs):
        start = str(log.get("started_at", ""))
        stop_raw = log.get("stopped_at")
        stop = str(stop_raw) if stop_raw else ""
        seconds = interval_duration_seconds(start, stop) if stop else None
        rows.append((index, start, stop, seconds))
    return rows


# --- Textual screens ------------------------------------------------------


@dataclass
class BreaksConfigResult:
    """The saved payload of :class:`BreaksConfigScreen`.

    Groups the breaks + work-week set with the work-length settings so the
    caller (:meth:`doxtr_doto.cli.tui.app.DotoApp.action_configure_breaks`)
    gets one typed object instead of a long positional tuple.

    Attributes:
        breaks: The parsed break configs.
        workweek_days: The parsed work-week weekday set (Monday=0 .. Sunday=6).
        day_length_minutes: Expected working-day length in minutes.
        week_length_minutes: Weekly target in minutes, or None to derive it
            from the day length.
        holiday_allowance_days: Yearly holiday allowance in days.
    """

    breaks: list[BreakConfig] = field(default_factory=list)
    workweek_days: list[int] = field(default_factory=lambda: list(DEFAULT_WORKWEEK_DAYS))
    day_length_minutes: int = DEFAULT_DAY_LENGTH_MINUTES
    week_length_minutes: int | None = None
    holiday_allowance_days: float = DEFAULT_HOLIDAY_ALLOWANCE_DAYS
    overtime_compensation_minutes: int = 0


class BreaksConfigScreen(ModalScreen["BreaksConfigResult | None"]):
    """Modal to configure breaks, the "work week", and work-length settings.

    Dismisses with a :class:`BreaksConfigResult` on save, or ``None`` on
    cancel. The breaks block is parsed by :func:`parse_breaks_text`, the
    work-week field by :func:`parse_workweek_text`, and the three work-length
    fields by :func:`parse_work_length_field` /
    :func:`parse_holiday_allowance_field`; any parse error surfaces an inline
    error without closing the modal.

    ``workweek_days`` uses Python's Monday=0 .. Sunday=6 convention and backs
    the ``time`` layout summary panel's work-week net total (default
    Monday-Friday). The field accepts ``"Mon-Fri"`` or ``"0,1,2,3,4"``.

    The work-length fields drive overtime and leave tracking: the expected
    working-day length (``8h`` / ``8.4h`` / ``8h24m``), the optional weekly
    target (``40h``; blank = derive from the day length), and the yearly
    holiday allowance in days.
    """

    BINDINGS = [
        ("escape", "cancel", "Cancel"),
        ("ctrl+s", "save", "Save"),
    ]

    HELP = (
        "One break per line: [b]name,HH:MM,duration[,leeway[,auto]][/b]  —  "
        f"minutes; leeway defaults to {DEFAULT_BREAK_LEEWAY_MINUTES}. "
        "'auto' (yes/no, default no) auto-deducts the duration if you work "
        "straight through.  '#' lines are comments.  Work week: [b]Mon-Fri[/b] "
        "or [b]0,1,2,3,4[/b] (Mon=0..Sun=6).  Day/week length accept "
        "[b]8h[/b], [b]8.4h[/b], [b]8h24m[/b], [b]40h[/b].  [b]Ctrl+S[/b] save, "
        "[b]Esc[/b] cancel."
    )

    def __init__(
        self,
        breaks: list[BreakConfig],
        workweek_days: list[int] | None = None,
        day_length_minutes: int = DEFAULT_DAY_LENGTH_MINUTES,
        week_length_minutes: int | None = None,
        holiday_allowance_days: float = DEFAULT_HOLIDAY_ALLOWANCE_DAYS,
        overtime_compensation_minutes: int = 0,
    ) -> None:
        """Initialize with the current breaks, work week, and work lengths.

        Args:
            breaks: The breaks to pre-populate the editor with.
            workweek_days: The current work-week weekday set (Monday=0 ..
                Sunday=6). Defaults to
                :data:`doxtr_doto.cli.global_state.DEFAULT_WORKWEEK_DAYS`.
            day_length_minutes: Current expected working-day length (minutes).
            week_length_minutes: Current weekly target (minutes), or None to
                derive it from the day length.
            holiday_allowance_days: Current yearly holiday allowance (days).
            overtime_compensation_minutes: Initial signed overtime balance (min).
        """
        super().__init__()
        self._breaks = breaks
        self._workweek_days = (
            list(workweek_days) if workweek_days is not None else list(DEFAULT_WORKWEEK_DAYS)
        )
        self._day_length_minutes = day_length_minutes
        self._week_length_minutes = week_length_minutes
        self._holiday_allowance_days = holiday_allowance_days
        self._overtime_compensation_minutes = overtime_compensation_minutes

    def compose(self) -> ComposeResult:
        """Build the breaks + work-week + work-length editor modal.

        The breaks editor is a multi-line :class:`~textual.widgets.TextArea`
        pre-seeded with a commented example header
        (:data:`BREAKS_EXAMPLE_HEADER`) above the real break rows. Below it,
        single-line :class:`~textual.widgets.Input` fields configure the work
        week, the expected working-day and -week length, and the yearly
        holiday allowance.
        """
        with Vertical(id="breaks-modal"):
            yield Label("Configure breaks, work week & work length", id="breaks-title")
            yield Static(self.HELP, id="breaks-help")
            yield TextArea(
                format_breaks_text(self._breaks, include_header=True),
                id="breaks-input",
            )
            yield Label("Work week (e.g. Mon-Fri or 0,1,2,3,4):", id="breaks-workweek-label")
            yield Input(
                value=format_workweek_text(self._workweek_days),
                id="breaks-workweek",
            )
            yield Label("Working day length (e.g. 8h, 8.4h, 8h24m):", id="breaks-day-label")
            yield Input(
                value=format_work_length(self._day_length_minutes),
                id="breaks-day-length",
            )
            yield Label(
                "Working week length (e.g. 40h; blank = day length x days):",
                id="breaks-week-label",
            )
            yield Input(
                value=(
                    format_work_length(self._week_length_minutes)
                    if self._week_length_minutes is not None
                    else ""
                ),
                id="breaks-week-length",
            )
            yield Label("Yearly holiday allowance (days):", id="breaks-holiday-label")
            yield Input(
                value=format_holiday_allowance_field(self._holiday_allowance_days),
                id="breaks-holiday",
            )
            yield Label(
                "Initial overtime balance (e.g. +93.8h, -4.5h, 0h):",
                id="breaks-overtime-comp-label",
            )
            yield Input(
                value=format_overtime_compensation_field(self._overtime_compensation_minutes),
                id="breaks-overtime-comp",
            )
            yield Label("", id="breaks-error")
            with Horizontal(id="breaks-bottom"):
                yield Button("Save", variant="primary", id="breaks-save")
                yield Button("Cancel", id="breaks-cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """Handle Save/Cancel."""
        if event.button.id == "breaks-cancel":
            self.dismiss(None)
            return
        self._save()

    def action_save(self) -> None:
        """Save via the Ctrl+S keybinding."""
        self._save()

    def _save(self) -> None:
        """Parse every field and dismiss, or show an inline error."""
        text = self.query_one("#breaks-input", TextArea).text
        workweek_raw = self.query_one("#breaks-workweek", Input).value
        day_raw = self.query_one("#breaks-day-length", Input).value
        week_raw = self.query_one("#breaks-week-length", Input).value
        holiday_raw = self.query_one("#breaks-holiday", Input).value
        overtime_comp_raw = self.query_one("#breaks-overtime-comp", Input).value
        try:
            breaks = parse_breaks_text(text)
            workweek_days = parse_workweek_text(workweek_raw)
            day_length = parse_work_length_field(day_raw, "Working day length")
            if day_length is None:
                raise ValueError("Working day length is required.")
            week_length = parse_work_length_field(week_raw, "Working week length")
            holiday_allowance = parse_holiday_allowance_field(holiday_raw)
            overtime_comp = parse_overtime_compensation_field(overtime_comp_raw)
        except ValueError as exc:
            self.query_one("#breaks-error", Label).update(f"[red]{exc}[/red]")
            return
        self.dismiss(
            BreaksConfigResult(
                breaks=breaks,
                workweek_days=workweek_days,
                day_length_minutes=day_length,
                week_length_minutes=week_length,
                holiday_allowance_days=holiday_allowance,
                overtime_compensation_minutes=overtime_comp,
            )
        )

    def action_cancel(self) -> None:
        """Cancel without saving."""
        self.dismiss(None)


@dataclass
class LeaveConfigResult:
    """The saved payload of :class:`LeaveConfigScreen`.

    Attributes:
        start: First day of the leave period (inclusive).
        end: Last day of the leave period (inclusive).
        kind: Normalized leave kind (``"holiday"`` / ``"sick"``).
        half: Whether each day is a half day (fraction 0.5).
        note: Optional free-text note.
        include_weekends: Whether to record days outside the work week too.
    """

    start: date
    end: date
    kind: str = "holiday"
    half: bool = False
    note: str = ""
    include_weekends: bool = False


class LeaveConfigScreen(ModalScreen["LeaveConfigResult | None"]):
    """Modal to record a new sick / holiday period from the TUI.

    Dismisses with a :class:`LeaveConfigResult` on save (the caller applies it
    via :func:`doxtr_doto.cli.global_state.apply_leave_range`), or ``None`` on
    cancel. The date fields accept the same relative expressions as
    ``doto add`` (``today``, ``friday``, ``+7d``, ISO), parsed by
    :func:`parse_leave_date_field`; the kind field accepts ``holiday`` /
    ``sick`` (parsed by :func:`doxtr_doto.cli.global_state.sanitize_leave_kind`);
    the half-day and include-weekends fields accept yes/no. Any parse error
    surfaces an inline message without closing.
    """

    BINDINGS = [
        ("escape", "cancel", "Cancel"),
        ("ctrl+s", "save", "Save"),
    ]

    HELP = (
        "Record a holiday or sick period. Dates accept [b]today[/b], "
        "[b]friday[/b], [b]+7d[/b] or [b]YYYY-MM-DD[/b]. Leave [b]End[/b] blank "
        "for a single day. [b]Kind[/b]: holiday or sick. [b]Half day[/b] / "
        "[b]Weekends[/b]: yes/no.  [b]Ctrl+S[/b] save, [b]Esc[/b] cancel."
    )

    def __init__(
        self,
        default_start: date | None = None,
        kind: str = "holiday",
    ) -> None:
        """Initialize the leave configurator.

        Args:
            default_start: Pre-fill the start date (defaults to local today).
            kind: Pre-selected leave kind (``"holiday"`` / ``"sick"``).
        """
        super().__init__()
        self._default_start = default_start or datetime.now().astimezone().date()
        self._kind = kind if kind in _LEAVE_KIND_CYCLE else "holiday"

    def compose(self) -> ComposeResult:
        """Build the leave-entry modal with labelled single-line inputs."""
        with Vertical(id="leave-modal"):
            yield Label("Record holiday / sick period", id="leave-title")
            yield Static(self.HELP, id="leave-help")
            yield Label("Start date (e.g. today, friday, 2026-07-06):", id="leave-start-label")
            yield Input(value=self._default_start.isoformat(), id="leave-start")
            yield Label("End date (blank = single day):", id="leave-end-label")
            yield Input(value="", id="leave-end")
            yield Label("Kind (holiday / sick):", id="leave-kind-label")
            yield Input(value=self._kind, id="leave-kind")
            yield Label("Half day? (yes/no):", id="leave-half-label")
            yield Input(value="no", id="leave-half")
            yield Label("Include weekends? (yes/no):", id="leave-weekends-label")
            yield Input(value="no", id="leave-weekends")
            yield Label("Note (optional):", id="leave-note-label")
            yield Input(value="", id="leave-note")
            yield Label("", id="leave-error")
            with Horizontal(id="leave-bottom"):
                yield Button("Save", variant="primary", id="leave-save")
                yield Button("Cancel", id="leave-cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """Handle Save/Cancel."""
        if event.button.id == "leave-cancel":
            self.dismiss(None)
            return
        self._save()

    def action_save(self) -> None:
        """Save via the Ctrl+S keybinding."""
        self._save()

    def _save(self) -> None:
        """Parse every field and dismiss, or show an inline error."""
        from doxtr_doto.cli.global_state import sanitize_leave_kind

        start_raw = self.query_one("#leave-start", Input).value
        end_raw = self.query_one("#leave-end", Input).value
        kind_raw = self.query_one("#leave-kind", Input).value
        half_raw = self.query_one("#leave-half", Input).value
        weekends_raw = self.query_one("#leave-weekends", Input).value
        note = self.query_one("#leave-note", Input).value.strip()
        try:
            start = parse_leave_date_field(start_raw, "Start date")
            end = parse_leave_date_field(end_raw, "End date") if end_raw.strip() else start
            kind = self._parse_kind(kind_raw)
            half = _parse_yes_no(half_raw, "Half day")
            include_weekends = _parse_yes_no(weekends_raw, "Include weekends")
        except ValueError as exc:
            self.query_one("#leave-error", Label).update(f"[red]{exc}[/red]")
            return
        if end < start:
            start, end = end, start
        # Normalize the kind through the shared sanitizer so an alias
        # (``vacation``/``illness``) folds to the canonical kind.
        kind = sanitize_leave_kind(kind)
        self.dismiss(
            LeaveConfigResult(
                start=start,
                end=end,
                kind=kind,
                half=half,
                note=note,
                include_weekends=include_weekends,
            )
        )

    @staticmethod
    def _parse_kind(token: str) -> str:
        """Validate the kind field, returning the canonical kind.

        Args:
            token: The raw kind field value.

        Returns:
            ``"holiday"`` or ``"sick"``.

        Raises:
            ValueError: On an unrecognized kind.
        """
        value = token.strip().lower()
        aliases = {
            "holiday": "holiday",
            "holidays": "holiday",
            "vacation": "holiday",
            "h": "holiday",
            "sick": "sick",
            "illness": "sick",
            "s": "sick",
        }
        if value not in aliases:
            raise ValueError(f"Kind {token!r} must be 'holiday' or 'sick'.")
        return aliases[value]

    def action_cancel(self) -> None:
        """Cancel without saving."""
        self.dismiss(None)


def _parse_yes_no(token: str, label: str) -> bool:
    """Parse a yes/no field into a boolean.

    Accepts ``yes``/``y``/``true``/``1`` (True) and
    ``no``/``n``/``false``/``0``/blank (False), case-insensitively.

    Args:
        token: The raw field value.
        label: A human label for the field (used in the error message).

    Returns:
        The parsed boolean.

    Raises:
        ValueError: On an unrecognized token.
    """
    value = token.strip().lower()
    if value in {"", "no", "n", "false", "f", "0"}:
        return False
    if value in {"yes", "y", "true", "t", "1"}:
        return True
    raise ValueError(f"{label} {token!r} must be yes or no.")


class WorkIntervalEditScreen(ModalScreen["tuple[int | None, str, str | None] | None"]):
    """Modal to add or edit a single work-clock interval.

    Dismisses with ``(index, started_at, stopped_at)`` on save (``index`` is
    None for a new interval), or ``None`` on cancel. Timestamp validation is
    delegated to :func:`apply_interval_edit` by the caller after dismissal, so
    this screen only gathers raw strings.
    """

    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(
        self,
        index: int | None,
        started_at: str,
        stopped_at: str | None,
    ) -> None:
        """Initialize the interval editor.

        Args:
            index: Interval index being edited, or None when adding.
            started_at: Pre-filled start timestamp (ISO 8601).
            stopped_at: Pre-filled stop timestamp (ISO 8601) or None.
        """
        super().__init__()
        self._index = index
        self._started = started_at
        self._stopped = stopped_at or ""

    def compose(self) -> ComposeResult:
        """Build the interval editor modal.

        Includes a read-only ``#interval-duration`` field that shows the
        current ``stop - start`` duration (via
        :func:`doxtr_doto.cli.session.format_duration`) and updates live as
        either input changes (see :meth:`on_input_changed`).
        """
        verb = "Add" if self._index is None else "Edit"
        with Vertical(id="interval-modal"):
            yield Label(f"{verb} work interval", id="interval-title")
            yield Label("Start (ISO 8601, e.g. 2026-06-01T09:00:00+00:00)")
            yield Input(value=self._started, id="interval-start")
            yield Label("Stop (blank = still running)")
            yield Input(value=self._stopped, id="interval-stop")
            yield Static(
                self._duration_markup(self._started, self._stopped),
                id="interval-duration",
            )
            yield Label("", id="interval-error")
            with Horizontal(id="interval-bottom"):
                yield Button("Save", variant="primary", id="interval-save")
                yield Button("Cancel", id="interval-cancel")

    @staticmethod
    def _duration_markup(started_at: str, stopped_at: str | None) -> str:
        """Return the Duration field markup for the given raw input values.

        A blank stop (running interval) shows a dim ``(running)`` marker; an
        unparseable timestamp or a stop at/<= the start shows a dim ``—``
        placeholder; otherwise the formatted duration (e.g. ``1h42m``) is
        shown. Never raises, so live keystroke updates cannot crash the modal.

        Args:
            started_at: The raw start-input value.
            stopped_at: The raw stop-input value (blank/None = running).

        Returns:
            Textual markup for the ``#interval-duration`` field.
        """
        if not stopped_at or not stopped_at.strip():
            return "Duration: [dim](running)[/dim]"
        seconds = interval_duration_seconds(started_at, stopped_at)
        if seconds is None:
            return "Duration: [dim]—[/dim]"
        return f"Duration: [b]{format_duration(seconds)}[/b]"

    def _refresh_duration(self) -> None:
        """Recompute and update the live ``#interval-duration`` field.

        Belt-and-suspenders: the field is only updated when it is actually
        mounted, so a future :meth:`compose` reordering (or an input change
        delivered before the duration Static exists) cannot raise
        :class:`~textual.css.query.NoMatches`. Behavior in the normal
        (mounted) case is identical.
        """
        try:
            duration = self.query_one("#interval-duration", Static)
        except NoMatches:
            return
        start = self.query_one("#interval-start", Input).value
        stop = self.query_one("#interval-stop", Input).value
        duration.update(self._duration_markup(start, stop))

    def on_input_changed(self, event: Input.Changed) -> None:
        """Recompute the live duration on every start/stop keystroke.

        Only the two interval inputs drive the duration field; any other
        input change is ignored. The computation is delegated to the pure
        :func:`interval_duration_seconds` helper so a transient invalid value
        shows a placeholder instead of crashing.
        """
        if event.input.id in ("interval-start", "interval-stop"):
            self._refresh_duration()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """Handle Save/Cancel."""
        if event.button.id == "interval-cancel":
            self.dismiss(None)
            return
        start = self.query_one("#interval-start", Input).value.strip()
        stop = self.query_one("#interval-stop", Input).value.strip()
        if not start:
            self.query_one("#interval-error", Label).update("[red]Start is required.[/red]")
            return
        # Validate here so the error can be shown without closing.
        try:
            apply_interval_edit([], None, start, stop or None)
        except ValueError as exc:
            self.query_one("#interval-error", Label).update(f"[red]{exc}[/red]")
            return
        self.dismiss((self._index, start, stop or None))

    def action_cancel(self) -> None:
        """Cancel without saving."""
        self.dismiss(None)


class WorkTimeScreen(ModalScreen[None]):
    """Modal to manage the global work clock's intervals for a day.

    Lists each interval starting on the chosen day with its start/stop and
    offers add (``a``), edit (``e`` / Enter), and delete (``x``). The first
    interval is highlighted on open so the edit/delete actions always have a
    target, and the day's total work time (summed across the listed intervals)
    is shown beneath the list. All mutations are written back to the global
    config file immediately so the change is durable, mirroring editing a
    finished doto's session.
    """

    BINDINGS = [
        ("escape", "close", "Close"),
        ("a", "add", "Add"),
        ("e", "edit", "Edit"),
        ("enter", "edit", "Edit"),
        ("x", "delete", "Delete"),
        ("left", "prev_day", "Prev day"),
        ("right", "next_day", "Next day"),
        # Session navigation: arrow Up/Down and the vim-style j/k move the
        # highlighted row within the interval list so e/Enter/x act on the
        # row the user actually navigated to (including the 2nd+ intervals).
        ("up", "nav_up", "Prev session"),
        ("down", "nav_down", "Next session"),
        ("k", "nav_up", "Prev session"),
        ("j", "nav_down", "Next session"),
    ]

    def __init__(self, ctx: DotoContext, day: date | None = None) -> None:
        """Initialize the work-time manager.

        Args:
            ctx: The CLI context (for the global store).
            day: The day to manage (defaults to today).
        """
        super().__init__()
        self.ctx = ctx
        self.day = day or datetime.now().astimezone().date()

    def compose(self) -> ComposeResult:
        """Build the work-time manager modal."""
        with Vertical(id="worktime-modal"):
            yield Label("", id="worktime-title")
            with VerticalScroll(id="worktime-body"):
                yield ListView(id="worktime-list")
            yield Label("", id="worktime-total")
            yield Static(
                "[b]a[/b] add  [b]e/Enter[/b] edit  [b]x[/b] delete  "
                "[b]↑/↓[/b] (or [b]j/k[/b]) session  "
                "[b]←/→[/b] change day  [b]Esc[/b] close",
                id="worktime-hint",
            )

    def on_mount(self) -> None:
        """Populate the list on first display and focus it.

        The ``#worktime-list`` :class:`ListView` must hold focus for its
        Up/Down highlight to move; without that focus the highlight was stuck
        on row 0, so the user could neither navigate to nor edit the 2nd+
        interval (the ``e``/Enter action acted on row 0 only). Focusing the
        list on mount (and after every :meth:`_refresh`) fixes that.
        """
        self._refresh()

    def _refresh(self) -> None:
        """Reload intervals for the current day into the list.

        Preserves the highlighted row position where possible (so an edit does
        not snap the highlight back to the first row), clamping it to the new
        row count, and keeps the ``#worktime-list`` focused so Up/Down
        navigation keeps working after the refresh.
        """
        self.query_one("#worktime-title", Label).update(
            f"[b]Work time — {self.day.isoformat()}[/b]"
        )
        list_view = self.query_one("#worktime-list", ListView)
        previous_index = list_view.index
        list_view.clear()
        state = self.ctx.global_store.load()
        rows = intervals_for_day(state.work_clock.worklogs, self.day)
        total_seconds = elapsed_seconds([log for _, log in rows])
        self.query_one("#worktime-total", Label).update(
            f"[b]Total:[/b] {format_duration(total_seconds)}"
        )
        if not rows:
            list_view.append(ListItem(Label("(no intervals this day)")))
            return
        for idx, log in rows:
            start = str(log.get("started_at", ""))
            stop = log.get("stopped_at")
            stop_display = str(stop) if stop else "(running)"
            item = ListItem(Label(f"{start}  →  {stop_display}"))
            item.worklog_index = idx  # type: ignore[attr-defined]
            list_view.append(item)
        # Highlight a real interval so e/x/Enter act on a row immediately.
        # Without this the ListView starts with no highlighted child and the
        # edit/delete actions early-return (looks like "cannot edit"). The
        # previously-highlighted row index is preserved (clamped) across a
        # refresh so an edit does not snap the highlight back to row 0.
        if previous_index is None:
            list_view.index = 0
        else:
            list_view.index = max(0, min(previous_index, len(rows) - 1))
        # Re-focus the list so Up/Down keep moving the highlight after a
        # rebuild (e.g. after an edit/delete or a day change).
        list_view.focus()

    def _selected_index(self) -> int | None:
        """Return the global worklog index of the highlighted row, if any."""
        list_view = self.query_one("#worktime-list", ListView)
        item = list_view.highlighted_child
        if item is None:
            return None
        return getattr(item, "worklog_index", None)

    def action_nav_up(self) -> None:
        """Highlight the previous session row (Up / k)."""
        self.query_one("#worktime-list", ListView).action_cursor_up()

    def action_nav_down(self) -> None:
        """Highlight the next session row (Down / j)."""
        self.query_one("#worktime-list", ListView).action_cursor_down()

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        """Open the editor when a row is activated with Enter.

        The focused :class:`ListView` consumes the ``enter`` key for its own
        ``select_cursor`` binding, so the screen-level ``enter`` binding never
        fires. Handling the resulting :class:`ListView.Selected` message is
        what actually wires Enter to the interval editor.
        """
        event.stop()
        self.action_edit()

    def action_add(self) -> None:
        """Open the interval editor to add a new interval for the day."""
        default_start = datetime.combine(
            self.day, time(9, 0), tzinfo=datetime.now().astimezone().tzinfo
        ).isoformat()
        self.app.push_screen(
            WorkIntervalEditScreen(None, default_start, None),
            self._apply_edit,
        )

    def action_edit(self) -> None:
        """Open the interval editor for the highlighted interval."""
        index = self._selected_index()
        if index is None:
            return
        state = self.ctx.global_store.load()
        log = state.work_clock.worklogs[index]
        self.app.push_screen(
            WorkIntervalEditScreen(index, str(log.get("started_at", "")), log.get("stopped_at")),
            self._apply_edit,
        )

    def action_delete(self) -> None:
        """Delete the highlighted interval."""
        index = self._selected_index()
        if index is None:
            return
        state = self.ctx.global_store.load()
        try:
            state.work_clock.worklogs = remove_interval(state.work_clock.worklogs, index)
        except IndexError:
            return
        self.ctx.global_store.save(state)
        self._refresh()

    def _apply_edit(
        self,
        result: tuple[int | None, str, str | None] | None,
    ) -> None:
        """Persist an add/edit returned by :class:`WorkIntervalEditScreen`."""
        if result is None:
            return
        index, start, stop = result
        state = self.ctx.global_store.load()
        try:
            state.work_clock.worklogs = apply_interval_edit(
                state.work_clock.worklogs, index, start, stop
            )
        except (ValueError, IndexError) as exc:
            self.app.notify(f"Could not save interval: {exc}", severity="error")
            return
        self.ctx.global_store.save(state)
        self._refresh()

    def action_prev_day(self) -> None:
        """Move to the previous day."""
        self.day = self.day - timedelta(days=1)
        self._refresh()

    def action_next_day(self) -> None:
        """Move to the next day."""
        self.day = self.day + timedelta(days=1)
        self._refresh()

    def action_close(self) -> None:
        """Close the manager."""
        self.dismiss(None)


@dataclass(frozen=True)
class AuditSessionRow:
    """One flagged overly long / forgotten session across work clock or tasks.

    Attributes:
        source: ``"work"`` for the global work clock, or ``"task"`` for a task
            focus session.
        label: Human label (``"Work clock"`` or ``"repo#TASK-ID title"``).
        task_ref: Canonical task ref (``repo#id``) for task sessions, or
            ``None`` for work-clock sessions.
        finding: Underlying :class:`LongSessionFinding` (index, timestamps,
            duration, reasons).
    """

    source: str
    label: str
    task_ref: str | None
    finding: LongSessionFinding


def collect_long_session_audit(
    ctx: DotoContext,
    *,
    now: datetime | None = None,
    day_length_minutes: int | None = None,
) -> list[AuditSessionRow]:
    """Scan the global work clock and all repo tasks for overly long sessions.

    Pure-ish aggregator (reads stores, no Textual) shared by
    :class:`SessionAuditScreen` and unit tests. Open/stale sessions appear
    first, followed by longest closed spans descending.

    Args:
        ctx: The CLI context.
        now: Reference current time (defaults to local now).
        day_length_minutes: Optional override for the expected day length;
            defaults to ``state.day_length_minutes``.

    Returns:
        Sorted list of :class:`AuditSessionRow` findings.
    """
    from doxtr_doto.cli.session import namespaced_id
    from doxtr_doto.cli.task_collector import collect_repo_tasks

    moment = now if now is not None else datetime.now().astimezone()
    state = ctx.global_store.load()
    day_len = (
        day_length_minutes if day_length_minutes is not None else int(state.day_length_minutes)
    )
    rows: list[AuditSessionRow] = []

    for finding in find_long_sessions(
        state.work_clock.worklogs,
        now=moment,
        day_length_minutes=day_len,
    ):
        rows.append(
            AuditSessionRow(
                source="work",
                label="Work clock",
                task_ref=None,
                finding=finding,
            )
        )

    for repo, task_id, title, worklogs in collect_repo_tasks(ctx):
        ref = namespaced_id(repo, task_id) if repo else task_id
        short_title = (title[:32] + "…") if len(title) > 33 else title
        label = f"{ref} {short_title}".strip()
        for finding in find_long_sessions(
            worklogs,
            now=moment,
            day_length_minutes=day_len,
        ):
            rows.append(
                AuditSessionRow(
                    source="task",
                    label=label,
                    task_ref=ref,
                    finding=finding,
                )
            )

    rows.sort(
        key=lambda r: (
            not r.finding.is_open,
            0 if r.source == "work" else 1,
            -r.finding.duration_seconds,
            r.finding.started_at,
        )
    )
    return rows


def format_audit_row(row: AuditSessionRow) -> str:
    """Format one :class:`AuditSessionRow` for the audit list."""
    f = row.finding
    reasons = ", ".join(f.reasons)
    stop_display = f.stopped_at if f.stopped_at else "(running)"
    dur = format_duration(f.duration_seconds)
    tag = "[bold yellow]WORK[/bold yellow]" if row.source == "work" else "[cyan]TASK[/cyan]"
    return f"{tag}  [b]{dur}[/b]  [{reasons}]  {row.label}\n    {f.started_at}  →  {stop_display}"


class SessionAuditScreen(ModalScreen[None]):
    """Modal that surfaces overly long / forgotten work & task sessions.

    Opened via ``t a`` (Time -> Audit long sessions). Lists every global
    work-clock interval and task focus interval that is open past its start
    day, spans multiple days, or exceeds ``1.5x`` the configured working-day
    length, and lets the user edit (``e``/Enter), cap to the configured day
    length (``c``), or delete (``x``) the highlighted interval in place.
    """

    BINDINGS = [
        ("escape", "close", "Close"),
        ("e", "edit", "Edit"),
        ("enter", "edit", "Edit"),
        ("c", "cap_to_day", "Cap to day"),
        ("x", "delete", "Delete"),
        ("up", "nav_up", "Prev"),
        ("down", "nav_down", "Next"),
        ("k", "nav_up", "Prev"),
        ("j", "nav_down", "Next"),
    ]

    def __init__(self, ctx: DotoContext) -> None:
        """Initialize the session audit modal."""
        super().__init__()
        self.ctx = ctx
        self._rows: list[AuditSessionRow] = []

    def compose(self) -> ComposeResult:
        """Build the long-session audit modal."""
        with Vertical(id="audit-modal"):
            yield Label("", id="audit-title")
            yield Static("", id="audit-summary")
            with VerticalScroll(id="audit-body"):
                yield ListView(id="audit-list")
            yield Static(
                "[b]e/Enter[/b] edit  [b]c[/b] cap to day length  [b]x[/b] delete  "
                "[b]↑/↓[/b] (or [b]j/k[/b]) select  [b]Esc[/b] close",
                id="audit-hint",
            )

    def on_mount(self) -> None:
        """Populate the audit list on first display."""
        self._refresh()

    def _refresh(self) -> None:
        """Re-scan work clock and task worklogs and rebuild the list."""
        state = self.ctx.global_store.load()
        threshold_sec = long_session_threshold_seconds(state.day_length_minutes)
        self.query_one("#audit-title", Label).update(
            "[b]Session audit — overly long / forgotten intervals[/b]"
        )
        self._rows = collect_long_session_audit(self.ctx)
        self.query_one("#audit-summary", Static).update(
            f"Threshold: >{format_duration(threshold_sec)} "
            f"(1.5× {format_work_length(state.day_length_minutes)} day) or multi-day   •   "
            f"{len(self._rows)} flagged"
        )
        list_view = self.query_one("#audit-list", ListView)
        previous_index = list_view.index
        list_view.clear()
        if not self._rows:
            list_view.append(ListItem(Label("[green]No overly long sessions found.[/green]")))
            return
        for pos, row in enumerate(self._rows):
            item = ListItem(Label(format_audit_row(row)))
            item.audit_pos = pos  # type: ignore[attr-defined]
            list_view.append(item)
        if previous_index is None:
            list_view.index = 0
        else:
            list_view.index = max(0, min(previous_index, len(self._rows) - 1))
        list_view.focus()

    def _selected_row(self) -> AuditSessionRow | None:
        """Return the highlighted :class:`AuditSessionRow`, or None."""
        list_view = self.query_one("#audit-list", ListView)
        item = list_view.highlighted_child
        if item is None:
            return None
        pos = getattr(item, "audit_pos", None)
        if not isinstance(pos, int) or pos < 0 or pos >= len(self._rows):
            return None
        return self._rows[pos]

    def action_nav_up(self) -> None:
        """Highlight the previous flagged session."""
        self.query_one("#audit-list", ListView).action_cursor_up()

    def action_nav_down(self) -> None:
        """Highlight the next flagged session."""
        self.query_one("#audit-list", ListView).action_cursor_down()

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        """Open the interval editor when a row is activated with Enter."""
        event.stop()
        self.action_edit()

    def _mutate_row(
        self,
        row: AuditSessionRow,
        mutator: Any,
    ) -> bool:
        """Apply ``mutator(worklogs, index) -> new_worklogs`` and persist."""
        idx = row.finding.index
        if row.source == "work":
            state = self.ctx.global_store.load()
            try:
                state.work_clock.worklogs = mutator(state.work_clock.worklogs, idx)
            except (ValueError, IndexError) as exc:
                self.app.notify(f"Could not update interval: {exc}", severity="error")
                return False
            self.ctx.global_store.save(state)
            return True

        from doxtr_doto.cli.tui import actions

        if not row.task_ref:
            return False
        task = actions.find_task(self.ctx, row.task_ref)
        if task is None:
            return False
        worklogs = list(task.get("worklogs", []))
        try:
            updated = mutator(worklogs, idx)
        except (ValueError, IndexError) as exc:
            self.app.notify(f"Could not update interval: {exc}", severity="error")
            return False
        return actions.update_task(self.ctx, row.task_ref, {"worklogs": updated})

    def action_edit(self) -> None:
        """Open the interval editor for the highlighted flagged session."""
        row = self._selected_row()
        if row is None:
            return

        def _apply(result: tuple[int | None, str, str | None] | None) -> None:
            if result is None:
                return
            _index, start, stop = result
            if self._mutate_row(
                row,
                lambda logs, idx: apply_interval_edit(logs, idx, start, stop),
            ):
                self._refresh()

        self.app.push_screen(
            WorkIntervalEditScreen(
                row.finding.index,
                row.finding.started_at,
                row.finding.stopped_at,
            ),
            _apply,
        )

    def action_cap_to_day(self) -> None:
        """Trim the highlighted interval to the configured working-day length."""
        row = self._selected_row()
        if row is None:
            return
        state = self.ctx.global_store.load()
        started = parse_timestamp(row.finding.started_at)
        capped_stop = (started + timedelta(minutes=state.day_length_minutes)).isoformat()
        if self._mutate_row(
            row,
            lambda logs, idx: apply_interval_edit(logs, idx, row.finding.started_at, capped_stop),
        ):
            self.app.notify(
                f"Capped {row.label} to {format_work_length(state.day_length_minutes)}."
            )
            self._refresh()

    def action_delete(self) -> None:
        """Delete the highlighted flagged interval."""
        row = self._selected_row()
        if row is None:
            return
        if self._mutate_row(row, remove_interval):
            self.app.notify(f"Deleted flagged interval from {row.label}.")
            self._refresh()

    def action_close(self) -> None:
        """Close the audit modal."""
        self.dismiss(None)


class _GranularityStatsScreen(ModalScreen[None]):
    """Shared base for the day/week/month/year statistics pop-ups.

    Holds the surface that :class:`WorkStatsScreen` and
    :class:`TaskTimeStatsScreen` share verbatim — the granularity key
    bindings, the ``anchor``/``granularity`` state, the ``__init__``
    defaulting + granularity validation, the single :meth:`format_title`
    (parameterized by the :attr:`title_prefix` class attribute), and the
    anchor/granularity navigation actions (``←``/``→`` and ``d``/``w``/``m``/
    ``y``/``g``) plus ``Esc`` to close. Subclasses implement only their own
    :meth:`compose`, :meth:`_refresh`, and content ``format_*`` hooks.

    This is a pure refactor of the two previously-duplicated screens: no key
    binding, action, title format, or defaulting behavior changes.
    """

    #: Title prefix used by the shared :meth:`format_title` (e.g.
    #: ``"Work statistics"`` or ``"Task time"``). Subclasses override it.
    title_prefix: str = "Statistics"

    BINDINGS = [
        ("escape", "close", "Close"),
        ("left", "prev_period", "Prev period"),
        ("right", "next_period", "Next period"),
        ("d", "set_day", "Day"),
        ("w", "set_week", "Week"),
        ("m", "set_month", "Month"),
        ("y", "set_year", "Year"),
        ("g", "cycle_granularity", "Cycle granularity"),
    ]

    # Instance attribute holding the anchor period's date. Annotated at class
    # scope to override textual's inherited ``Widget.anchor()`` method type so
    # mypy treats ``self.anchor`` as a date rather than a bound method.
    anchor: date  # type: ignore[assignment]
    granularity: str

    def __init__(
        self,
        ctx: DotoContext,
        anchor: date | None = None,
        granularity: str = "week",
    ) -> None:
        """Initialize the statistics pop-up.

        Args:
            ctx: The CLI context (for the global store / collectors).
            anchor: The anchor date the period is built around (defaults to
                local today).
            granularity: The initial granularity, one of
                :data:`STATS_GRANULARITIES` (defaults to ``"week"``).
        """
        super().__init__()
        self.ctx = ctx
        self.anchor = anchor or datetime.now().astimezone().date()
        if granularity not in STATS_GRANULARITIES:
            granularity = "week"
        self.granularity = granularity

    def on_mount(self) -> None:
        """Render the initial statistics."""
        self._refresh()

    def _refresh(self) -> None:
        """Recompute and re-render the statistics for the current state.

        Overridden by each subclass to compute and render its own content;
        the base keeps the surface (bindings / navigation) shared.
        """
        raise NotImplementedError

    @classmethod
    def format_title(cls, granularity: str, start: date, end: date) -> str:
        """Return the modal title markup for a granularity and range.

        The title prefix comes from the :attr:`title_prefix` class attribute
        so the two statistics screens share one implementation while keeping
        their distinct labels.

        Args:
            granularity: The active granularity.
            start: The period's first day.
            end: The period's last day.

        Returns:
            Textual markup for the title line.

        Raises:
            ValueError: On an unknown granularity, so a future
                :data:`STATS_GRANULARITIES` addition fails fast instead of
                silently mis-rendering.
        """
        if granularity == "day":
            label = start.strftime("%a %Y-%m-%d")
        elif granularity == "week":
            label = f"week of {start.isoformat()} – {end.isoformat()}"
        elif granularity == "month":
            label = start.strftime("%B %Y")
        elif granularity == "year":
            label = str(start.year)
        else:
            raise ValueError(f"Unknown granularity {granularity!r}.")
        return f"[b]{cls.title_prefix} — {granularity}: {label}[/b]"

    def action_prev_period(self) -> None:
        """Move the anchor to the previous period."""
        self.anchor = shift_anchor(self.granularity, self.anchor, -1)
        self._refresh()

    def action_next_period(self) -> None:
        """Move the anchor to the next period."""
        self.anchor = shift_anchor(self.granularity, self.anchor, 1)
        self._refresh()

    def _set_granularity(self, granularity: str) -> None:
        """Switch the active granularity and re-render."""
        self.granularity = granularity
        self._refresh()

    def action_set_day(self) -> None:
        """Switch to the day granularity."""
        self._set_granularity("day")

    def action_set_week(self) -> None:
        """Switch to the week granularity."""
        self._set_granularity("week")

    def action_set_month(self) -> None:
        """Switch to the month granularity."""
        self._set_granularity("month")

    def action_set_year(self) -> None:
        """Switch to the year granularity."""
        self._set_granularity("year")

    def action_cycle_granularity(self) -> None:
        """Cycle to the next granularity in :data:`STATS_GRANULARITIES`."""
        index = STATS_GRANULARITIES.index(self.granularity)
        self._set_granularity(STATS_GRANULARITIES[(index + 1) % len(STATS_GRANULARITIES)])

    def action_close(self) -> None:
        """Close the statistics pop-up."""
        self.dismiss(None)


class WorkStatsScreen(_GranularityStatsScreen):
    """Modal showing work-clock statistics as numbers and text bar charts.

    Opened from the ``time`` TUI layout (the ``S`` key). Shows, for a chosen
    *granularity* (day / week / month / year) and anchor period:

    * the period's **net** total (and gross / break) work time as numbers, and
    * a text/ASCII block-character bar chart (NOT the SVG
      :mod:`doxtr_doto.charts`): for the ``week`` granularity the chart is the
      "day work length distribution per week" (a bar per weekday Mon..Sun
      showing that day's net length); for the other granularities the chart
      shows the net totals of each sub-period in the current period (days of
      the week, days of the month, months of the year, with ``day`` showing
      the single day).

    Keys:

    * ``d`` / ``w`` / ``m`` / ``y`` jump to that granularity, and ``g`` cycles
      through them in order,
    * ``←`` / ``→`` move the anchor to the previous / next period,
    * ``Esc`` closes.

    All period math reuses :mod:`doxtr_doto.work_report`
    (:func:`~doxtr_doto.work_report.compute_period` /
    :func:`~doxtr_doto.work_report.compute_day`) so the figures agree with the
    CLI report; the bars are drawn by the pure :func:`render_bar_chart`. The
    numeric/bar rendering is delegated to the overridable
    :meth:`format_stats` classmethod so a child theme can replace it by
    subclassing and swapping
    :attr:`doxtr_doto.cli.tui.app.DotoApp.work_stats_screen_class`.

    All of the shared granularity surface (key bindings, anchor/granularity
    state, ``__init__`` defaulting, :meth:`format_title`, and the
    anchor/granularity navigation actions) is inherited unchanged from
    :class:`_GranularityStatsScreen`.
    """

    #: Title prefix used by the shared
    #: :meth:`_GranularityStatsScreen.format_title`.
    title_prefix = "Work statistics"

    def compose(self) -> ComposeResult:
        """Build the statistics modal."""
        with Vertical(id="workstats-modal"):
            yield Label("", id="workstats-title")
            with VerticalScroll(id="workstats-body"):
                yield Static("", id="workstats-content")
            yield Static(
                "[b]d/w/m/y[/b] granularity  [b]g[/b] cycle  "
                "[b]←/→[/b] prev/next period  [b]Esc[/b] close",
                id="workstats-hint",
            )

    def _specs(self) -> list[Any]:
        """Return the normalized break specs from the configured breaks."""
        from doxtr_doto.work_report import BreakSpec

        state = self.ctx.global_store.load()
        specs: list[Any] = []
        for cfg in state.breaks:
            try:
                specs.append(BreakSpec.from_config(cfg))
            except (ValueError, TypeError):
                continue
        return specs

    def _refresh(self) -> None:
        """Recompute and re-render the statistics for the current state."""
        from doxtr_doto.cli.global_state import leave_days_in_range
        from doxtr_doto.work_report import (
            LeaveSpec,
            compute_overtime,
            compute_period,
            compute_total_overtime_balance,
        )

        state = self.ctx.global_store.load()
        worklogs = state.work_clock.worklogs
        specs = self._specs()
        now = datetime.now().astimezone()
        start, end = anchor_range_for(self.granularity, self.anchor)
        period = compute_period(worklogs, start, end, specs, now)

        # Overtime + leave for the same period, reusing the shared math so the
        # figures agree with ``doto report`` and the summary panel.
        leave_entries = leave_days_in_range(state.leave_days, start, end)
        leave_specs: list[Any] = []
        for entry in state.leave_days:
            spec = LeaveSpec.from_entry(entry)
            if spec is not None:
                leave_specs.append(spec)
        chart_rows = self._chart_rows(
            worklogs,
            specs,
            now,
            start,
            end,
            leave=leave_specs,
            day_length_minutes=state.day_length_minutes,
            week_length_minutes=state.week_length_minutes,
            workweek_days=list(state.workweek_days),
        )
        overtime = compute_overtime(
            period,
            start,
            end,
            day_length_minutes=state.day_length_minutes,
            week_length_minutes=state.week_length_minutes,
            workweek_days=list(state.workweek_days),
            leave=leave_specs,
        )
        balance = compute_total_overtime_balance(
            worklogs,
            specs,
            now,
            day_length_minutes=state.day_length_minutes,
            week_length_minutes=state.week_length_minutes,
            workweek_days=list(state.workweek_days),
            leave=leave_specs,
            overtime_compensation_minutes=state.overtime_compensation_minutes,
        )
        leave_rows = [
            (entry.date, entry.kind, entry.fraction, entry.note) for entry in leave_entries
        ]

        self.query_one("#workstats-title", Label).update(
            self.format_title(self.granularity, start, end)
        )
        self.query_one("#workstats-content", Static).update(
            self.format_stats(
                self.granularity,
                period.gross_seconds,
                period.recorded_break_seconds,
                overtime.total_worked_seconds,
                chart_rows,
                overtime_seconds=overtime.overtime_seconds,
                expected_seconds=overtime.expected_seconds,
                holiday_days=overtime.holiday_days_taken,
                sick_days=overtime.sick_days_taken,
                leave_rows=leave_rows,
                compensation_seconds=balance.compensation_seconds,
                balance_seconds=balance.balance_seconds,
            )
        )

    def _chart_rows(
        self,
        worklogs: list[WorkLog],
        specs: list[Any],
        now: datetime,
        start: date,
        end: date,
        *,
        leave: list[Any] | None = None,
        day_length_minutes: int | None = None,
        week_length_minutes: int | None = None,
        workweek_days: list[int] | None = None,
    ) -> list[tuple[str, int]]:
        """Return the ``(label, net_seconds)`` rows for the current chart.

        For the ``week`` granularity this is the per-weekday net distribution
        (the brief's "day work length distribution per week"); for ``day`` it
        is the single day; for ``month``/``year`` it is each day/month in the
        period. Includes credited holiday and sick time when configured.

        Raises:
            ValueError: On an unknown granularity, so a future
                :data:`STATS_GRANULARITIES` addition fails fast instead of
                silently mis-rendering.
        """
        from doxtr_doto.cli.global_state import DEFAULT_WORKWEEK_DAYS
        from doxtr_doto.work_report import (
            compute_period,
            days_in_range,
            leave_credit_for_day,
            leave_credit_for_range,
            month_range,
            normalize_leave_specs,
        )

        leave_specs = normalize_leave_specs(leave)
        effective_days = (
            list(workweek_days) if workweek_days is not None else list(DEFAULT_WORKWEEK_DAYS)
        )
        if self.granularity == "week":
            return build_week_day_distribution(
                worklogs,
                self.anchor,
                specs,
                now,
                leave=leave_specs if day_length_minutes is not None else None,
                day_length_minutes=day_length_minutes,
                week_length_minutes=week_length_minutes,
                workweek_days=effective_days,
            )
        if self.granularity == "year":
            rows: list[tuple[str, int]] = []
            for month_index in range(1, 13):
                month_start, month_end = month_range(date(self.anchor.year, month_index, 1))
                net = compute_period(worklogs, month_start, month_end, specs, now).net_seconds
                if leave_specs and day_length_minutes is not None:
                    net += leave_credit_for_range(
                        month_start,
                        month_end,
                        leave_specs,
                        day_length_minutes=day_length_minutes,
                        week_length_minutes=week_length_minutes,
                        workweek_days=effective_days,
                    )
                rows.append((calendar.month_abbr[month_index], net))
            return rows
        if self.granularity in ("day", "month"):
            day_rows: list[tuple[str, int]] = []
            for day in days_in_range(start, end):
                net = compute_period(worklogs, day, day, specs, now).net_seconds
                if leave_specs and day_length_minutes is not None:
                    net += leave_credit_for_day(
                        day,
                        leave_specs,
                        day_length_minutes=day_length_minutes,
                        week_length_minutes=week_length_minutes,
                        workweek_days=effective_days,
                    )
                day_rows.append((day.strftime("%d"), net))
            return day_rows
        raise ValueError(f"Unknown granularity {self.granularity!r}.")

    @classmethod
    def format_stats(
        cls,
        granularity: str,
        gross_seconds: int,
        recorded_break_seconds: int,
        net_seconds: int,
        chart_rows: list[tuple[str, int]],
        *,
        overtime_seconds: int | None = None,
        expected_seconds: int | None = None,
        holiday_days: float = 0.0,
        sick_days: float = 0.0,
        leave_rows: list[tuple[str, str, float, str]] | None = None,
        compensation_seconds: int = 0,
        balance_seconds: int | None = None,
    ) -> str:
        """Return the statistics body markup (numbers + text bar chart + leave)."""
        numbers = (
            f"Gross {format_duration(gross_seconds)}   "
            f"Breaks {format_duration(recorded_break_seconds)}   "
            f"[b]Net {format_duration(net_seconds)}[/b]"
        )
        if granularity == "week":
            heading = "Day work length distribution (net, per weekday)"
        elif granularity == "year":
            heading = "Net work length per month"
        elif granularity == "day":
            heading = "Net work length"
        elif granularity == "month":
            heading = "Net work length per day"
        else:
            raise ValueError(f"Unknown granularity {granularity!r}.")
        bars = render_bar_chart(chart_rows, value_formatter=format_duration)
        chart = "\n".join(bars) if bars else "[dim](no data)[/dim]"
        body = numbers + "\n\n" + f"[b]{heading}[/b]\n" + chart
        leave_block = cls.format_leave_block(
            overtime_seconds=overtime_seconds,
            expected_seconds=expected_seconds,
            holiday_days=holiday_days,
            sick_days=sick_days,
            leave_rows=leave_rows or [],
            compensation_seconds=compensation_seconds,
            balance_seconds=balance_seconds,
        )
        if leave_block:
            body += "\n\n" + leave_block
        return body

    @staticmethod
    def _format_signed_duration(seconds: int) -> str:
        """Format a signed duration with an explicit ``+``/``-`` sign."""
        if seconds == 0:
            return format_duration(0)
        sign = "+" if seconds > 0 else "-"
        return sign + format_duration(abs(seconds))

    @staticmethod
    def _format_days(days: float) -> str:
        """Format a day count, dropping a trailing ``.0`` on whole numbers."""
        if days == int(days):
            return str(int(days))
        return f"{days:.1f}"

    @classmethod
    def format_leave_block(
        cls,
        *,
        overtime_seconds: int | None,
        expected_seconds: int | None,
        holiday_days: float,
        sick_days: float,
        leave_rows: list[tuple[str, str, float, str]],
        compensation_seconds: int = 0,
        balance_seconds: int | None = None,
    ) -> str:
        """Return the overtime + leave block markup for the stats pop-up."""
        has_overtime = overtime_seconds is not None and expected_seconds
        has_leave = bool(leave_rows) or holiday_days or sick_days
        has_comp = compensation_seconds != 0
        if not has_overtime and not has_leave and not has_comp:
            return ""
        lines: list[str] = ["[b]Overtime & leave[/b]"]
        if has_overtime:
            assert overtime_seconds is not None and expected_seconds is not None
            ot_style = "green" if overtime_seconds >= 0 else "yellow"
            lines.append(
                f"  Expected {format_duration(expected_seconds)}   "
                f"[{ot_style}]Overtime {cls._format_signed_duration(overtime_seconds)}[/{ot_style}]"
            )
        if has_comp and balance_seconds is not None:
            bal_style = "green" if balance_seconds >= 0 else "yellow"
            lines.append(
                f"  Initial {cls._format_signed_duration(compensation_seconds)}   "
                f"[{bal_style}]Balance {cls._format_signed_duration(balance_seconds)}[/{bal_style}]"
            )
        if holiday_days or sick_days:
            lines.append(
                f"  Holidays {cls._format_days(holiday_days)}   Sick {cls._format_days(sick_days)}"
            )
        for date_iso, kind, fraction, note in leave_rows:
            marker = "Sick" if kind == "sick" else "Holiday"
            style = "yellow" if kind == "sick" else "green"
            half = " (half)" if fraction and fraction != 1.0 else ""
            note_part = f" — {note}" if note else ""
            lines.append(f"  [{style}]{date_iso}  {marker}{half}{note_part}[/{style}]")
        return "\n".join(lines)


class TaskTimeStatsScreen(_GranularityStatsScreen):
    """Per-doto time-reporting pop-up (day/week/month/year breakdown).

    Opened from the ``time`` TUI layout (the ``T`` key). Mirrors
    :class:`WorkStatsScreen` but reports *per-task focus-session* time rather
    than the global work clock: for a chosen *granularity* (day / week / month
    / year) and anchor period it shows, aggregated across every registered
    repository:

    * each doto's total worked session time, sorted descending (a text/ASCII
      block-character bar chart via the pure :func:`render_bar_chart`), and
    * the per-repository totals (a second bar chart).

    The aggregation reuses :func:`doxtr_doto.work_report.compute_task_breakdown`
    over the shared :func:`doxtr_doto.cli.task_collector.collect_repo_tasks`
    collector (the same one ``doto report`` uses, so the figures agree with
    the CLI), and the period math reuses :func:`anchor_range_for` /
    :func:`shift_anchor`.

    Keys:

    * ``d`` / ``w`` / ``m`` / ``y`` jump to that granularity, and ``g`` cycles
      through them in order,
    * ``←`` / ``→`` move the anchor to the previous / next period (navigating
      across years),
    * ``Esc`` closes.

    The numeric/bar rendering is delegated to the overridable
    :meth:`format_title` / :meth:`format_breakdown` classmethods so a child
    theme can replace it by subclassing and swapping
    :attr:`doxtr_doto.cli.tui.app.DotoApp.task_time_stats_screen_class`.

    All of the shared granularity surface (key bindings, anchor/granularity
    state, ``__init__`` defaulting, :meth:`format_title`, and the
    anchor/granularity navigation actions) is inherited unchanged from
    :class:`_GranularityStatsScreen`.
    """

    #: Title prefix used by the shared
    #: :meth:`_GranularityStatsScreen.format_title`.
    title_prefix = "Task time"

    #: Maximum number of per-doto rows the breakdown chart draws, so a child
    #: theme can tune the cap without overriding :meth:`_refresh`. Mirrors the
    #: :func:`task_breakdown_chart_rows` default.
    max_chart_rows: int = 10

    def compose(self) -> ComposeResult:
        """Build the per-doto statistics modal."""
        with Vertical(id="taskstats-modal"):
            yield Label("", id="taskstats-title")
            with VerticalScroll(id="taskstats-body"):
                yield Static("", id="taskstats-content")
            yield Static(
                "[b]d/w/m/y[/b] granularity  [b]g[/b] cycle  "
                "[b]←/→[/b] prev/next period  [b]Esc[/b] close",
                id="taskstats-hint",
            )

    def _refresh(self) -> None:
        """Recompute and re-render the breakdown for the current state."""
        from doxtr_doto.cli.task_collector import collect_repo_tasks
        from doxtr_doto.work_report import compute_task_breakdown

        now = datetime.now().astimezone()
        start, end = anchor_range_for(self.granularity, self.anchor)
        task_tuples = collect_repo_tasks(self.ctx)
        breakdown = compute_task_breakdown(task_tuples, start, end, now)
        self.query_one("#taskstats-title", Label).update(
            self.format_title(self.granularity, start, end)
        )
        self.query_one("#taskstats-content", Static).update(
            self.format_breakdown(
                breakdown.total_seconds,
                task_breakdown_chart_rows(breakdown.tasks, self.max_chart_rows),
                task_repo_chart_rows(breakdown.per_repo),
            )
        )

    @classmethod
    def format_breakdown(
        cls,
        total_seconds: int,
        task_rows: list[tuple[str, int]],
        repo_rows: list[tuple[str, int]],
    ) -> str:
        """Return the per-doto breakdown body markup (totals + bar charts).

        Args:
            total_seconds: Total task session seconds across all dotos in the
                period.
            task_rows: The ``(repo#id, seconds)`` per-doto bar rows (already
                sorted descending), from :func:`task_breakdown_chart_rows`.
            repo_rows: The ``(repo, seconds)`` per-repo bar rows (sorted
                descending), from :func:`task_repo_chart_rows`.

        Returns:
            Textual markup for the body (totals line + per-doto chart +
            per-repo chart), or an empty-state line when nothing was worked.
        """
        if not task_rows:
            return "[dim](no task sessions in this period)[/dim]"
        numbers = f"[b]Total task time {format_duration(total_seconds)}[/b]"
        task_bars = render_bar_chart(task_rows, value_formatter=format_duration)
        repo_bars = render_bar_chart(repo_rows, value_formatter=format_duration)
        task_chart = "\n".join(task_bars) if task_bars else "[dim](no data)[/dim]"
        repo_chart = "\n".join(repo_bars) if repo_bars else "[dim](no data)[/dim]"
        return (
            numbers
            + "\n\n"
            + "[b]Per doto (worked time)[/b]\n"
            + task_chart
            + "\n\n"
            + "[b]Per repo[/b]\n"
            + repo_chart
        )


class TaskSessionsScreen(ModalScreen[None]):
    """Modal to edit a single doto's recorded focus sessions.

    Mirrors :class:`WorkTimeScreen` but edits one task's ``worklogs`` (its
    recorded focus sessions) in the task's owning repository store, rather
    than the global work clock. Lists every session interval with its
    start/stop and per-interval duration, offers add (``a``), edit (``e`` /
    Enter), and delete (``x``), and shows the task's total session time
    beneath the list. All mutations are persisted back to the correct repo's
    task store immediately: the task is resolved via
    :func:`doxtr_doto.cli.id_resolver.resolve_task_ref` (so a namespaced
    ``repo#id`` writes into the right repo), the task is loaded fresh, its
    ``worklogs`` mutated by the pure :func:`apply_interval_edit` /
    :func:`doxtr_doto.time_tracking.remove_interval` primitives, and saved.

    All rendering goes through the pure, overridable :meth:`format_title` /
    :meth:`format_interval_row` classmethods so a child theme can replace it
    by subclassing and swapping
    :attr:`doxtr_doto.cli.tui.app.DotoApp.task_sessions_screen_class`.
    """

    BINDINGS = [
        ("escape", "close", "Close"),
        ("a", "add", "Add"),
        ("e", "edit", "Edit"),
        ("enter", "edit", "Edit"),
        ("x", "delete", "Delete"),
        # Session navigation: arrow Up/Down and the vim-style j/k move the
        # highlighted row within the interval list so e/Enter/x act on the
        # row the user actually navigated to.
        ("up", "nav_up", "Prev session"),
        ("down", "nav_down", "Next session"),
        ("k", "nav_up", "Prev session"),
        ("j", "nav_down", "Next session"),
    ]

    def __init__(self, ctx: DotoContext, task_ref: str) -> None:
        """Initialize the per-doto session editor.

        Args:
            ctx: The CLI context (for repo-store resolution).
            task_ref: The task reference (bare ``id`` or namespaced
                ``repo#id``) whose sessions are edited.
        """
        super().__init__()
        self.ctx = ctx
        self.task_ref = task_ref

    def compose(self) -> ComposeResult:
        """Build the per-doto session editor modal."""
        with Vertical(id="tasksessions-modal"):
            yield Label("", id="tasksessions-title")
            with VerticalScroll(id="tasksessions-body"):
                yield ListView(id="tasksessions-list")
            yield Label("", id="tasksessions-total")
            yield Static(
                "[b]a[/b] add  [b]e/Enter[/b] edit  [b]x[/b] delete  "
                "[b]↑/↓[/b] (or [b]j/k[/b]) session  [b]Esc[/b] close",
                id="tasksessions-hint",
            )

    def on_mount(self) -> None:
        """Populate the session list on first display."""
        self._refresh()

    def _load_worklogs(self) -> list[WorkLog]:
        """Return the task's current worklogs (empty when it cannot resolve)."""
        from doxtr_doto.cli.id_resolver import resolve_task_ref

        resolved = resolve_task_ref(self.ctx, self.task_ref)
        if resolved is None:
            return []
        task = resolved.store.get_task(resolved.task_id)
        if task is None:
            return []
        return list(task.get("worklogs", []))

    def _save_worklogs(self, worklogs: list[WorkLog]) -> bool:
        """Persist the mutated worklogs back to the owning repo store.

        Delegates to :func:`doxtr_doto.cli.tui.actions.update_task` so the
        write path never duplicates the resolve → get-task guard →
        ``update_task`` → ``save`` business logic (that function is the single
        TUI task-write seam).

        Args:
            worklogs: The new worklog list to persist.

        Returns:
            True when the task resolved and the write succeeded, else False
            (the reference could not be resolved).
        """
        from doxtr_doto.cli.tui import actions

        return actions.update_task(self.ctx, self.task_ref, {"worklogs": worklogs})

    def _refresh(self) -> None:
        """Reload the task's sessions into the list, preserving the cursor."""
        self.query_one("#tasksessions-title", Label).update(self.format_title(self.task_ref))
        list_view = self.query_one("#tasksessions-list", ListView)
        previous_index = list_view.index
        list_view.clear()
        worklogs = self._load_worklogs()
        total_seconds = elapsed_seconds(worklogs)
        self.query_one("#tasksessions-total", Label).update(
            f"[b]Total:[/b] {format_duration(total_seconds)}"
        )
        rows = task_interval_display_rows(worklogs)
        if not rows:
            list_view.append(ListItem(Label("(no sessions)")))
            return
        for index, start, stop, seconds in rows:
            item = ListItem(Label(self.format_interval_row(start, stop, seconds)))
            item.worklog_index = index  # type: ignore[attr-defined]
            list_view.append(item)
        if previous_index is None:
            list_view.index = 0
        else:
            list_view.index = max(0, min(previous_index, len(rows) - 1))
        list_view.focus()

    @classmethod
    def format_title(cls, task_ref: str) -> str:
        """Return the modal title markup for the edited task.

        Args:
            task_ref: The task reference being edited.

        Returns:
            Textual markup for the title line.
        """
        return f"[b]Sessions — {task_ref}[/b]"

    @classmethod
    def format_interval_row(cls, start: str, stop: str, seconds: int | None) -> str:
        """Return one session-interval row's display label.

        Args:
            start: The interval's start timestamp (ISO 8601).
            stop: The interval's stop timestamp, or blank for a running one.
            seconds: The interval's duration in seconds, or None for a running
                / unparseable interval.

        Returns:
            A plain-text label for the list row.
        """
        stop_display = stop if stop else "(running)"
        if seconds is None:
            return f"{start}  →  {stop_display}"
        return f"{start}  →  {stop_display}  ({format_duration(seconds)})"

    def _selected_index(self) -> int | None:
        """Return the worklog index of the highlighted row, if any."""
        list_view = self.query_one("#tasksessions-list", ListView)
        item = list_view.highlighted_child
        if item is None:
            return None
        return getattr(item, "worklog_index", None)

    def action_nav_up(self) -> None:
        """Highlight the previous session row (Up / k)."""
        self.query_one("#tasksessions-list", ListView).action_cursor_up()

    def action_nav_down(self) -> None:
        """Highlight the next session row (Down / j)."""
        self.query_one("#tasksessions-list", ListView).action_cursor_down()

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        """Open the editor when a row is activated with Enter."""
        event.stop()
        self.action_edit()

    def action_add(self) -> None:
        """Open the interval editor to add a new session."""
        default_start = datetime.now().astimezone().isoformat()
        self.app.push_screen(
            WorkIntervalEditScreen(None, default_start, None),
            self._apply_edit,
        )

    def action_edit(self) -> None:
        """Open the interval editor for the highlighted session."""
        index = self._selected_index()
        if index is None:
            return
        worklogs = self._load_worklogs()
        if index < 0 or index >= len(worklogs):
            return
        log = worklogs[index]
        self.app.push_screen(
            WorkIntervalEditScreen(index, str(log.get("started_at", "")), log.get("stopped_at")),
            self._apply_edit,
        )

    def action_delete(self) -> None:
        """Delete the highlighted session interval."""
        index = self._selected_index()
        if index is None:
            return
        worklogs = self._load_worklogs()
        try:
            new_worklogs = remove_interval(worklogs, index)
        except IndexError:
            return
        if self._save_worklogs(new_worklogs):
            self._refresh()

    def _apply_edit(
        self,
        result: tuple[int | None, str, str | None] | None,
    ) -> None:
        """Persist an add/edit returned by :class:`WorkIntervalEditScreen`."""
        if result is None:
            return
        index, start, stop = result
        worklogs = self._load_worklogs()
        try:
            new_worklogs = apply_interval_edit(worklogs, index, start, stop)
        except (ValueError, IndexError) as exc:
            self.app.notify(f"Could not save session: {exc}", severity="error")
            return
        if self._save_worklogs(new_worklogs):
            self._refresh()

    def action_close(self) -> None:
        """Close the session editor."""
        self.dismiss(None)
