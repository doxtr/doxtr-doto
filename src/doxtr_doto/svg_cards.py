"""SVG task card renderer for ``.. doto::`` nodes.

Produces self-contained vector task cards using semantic CSS variables
(``--doto-*``) for live light/dark HTML and EPUB rendering, or concrete hex
colors with explicit pixel dimensions for standalone Confluence ``.svg``
attachments.
"""

from __future__ import annotations

import html
import math
import textwrap
from dataclasses import dataclass
from typing import Any

from doxtr_doto.constants import DEFAULT_PRIORITY, DEFAULT_STATUS, PRIORITY_COLORS, STATUS_COLORS
from doxtr_doto.raci import RACI_ROLES

_CARD_WIDTH = 760
_INNER_LEFT = 22
_INNER_RIGHT = 740

# Standalone concrete WCAG AA palette used when CSS custom properties are
# unavailable (e.g., standalone `.svg` attachments uploaded to Confluence).
_STANDALONE_LIGHT_PALETTE: dict[str, str] = {
    "bg": "#ffffff",
    "surface": "#f8fafc",
    "surface_alt": "#eef2f7",
    "border": "#cbd5e1",
    "text": "#0f172a",
    "text_muted": "#475569",
    "link": "#0a58ca",
    "chip_bg": "#f1f5f9",
    "tag_bg": "#eef2f7",
    "chip_text": "#334155",
    "badge_fg": "#ffffff",
    "overdue_color": "#b91c1c",
    "overdue_bg": "#fef2f2",
    "progress_track": "#e2e8f0",
    "progress_fill": "#0a58ca",
    "priority_low": "#475569",
    "priority_medium": "#0a58ca",
    "priority_high": "#b45309",
    "priority_critical": "#b91c1c",
    "status_open": "#15803d",
    "status_in_progress": "#0369a1",
    "status_blocked": "#b91c1c",
    "status_done": "#475569",
    "font_sans": "system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif",
    "font_mono": "ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace",
}

_STATUS_SVGS: dict[str, str] = {
    "open": '<circle cx="8" cy="8" r="5.5" fill="none" stroke="currentColor" stroke-width="1.8"/>',
    "in-progress": (
        '<circle cx="8" cy="8" r="5.5" fill="none" stroke="currentColor" '
        'stroke-width="1.8" stroke-dasharray="22 13" stroke-linecap="round"/>'
    ),
    "blocked": (
        '<circle cx="8" cy="8" r="5.5" fill="none" stroke="currentColor" stroke-width="1.8"/>'
        '<line x1="4.4" y1="4.4" x2="11.6" y2="11.6" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/>'
    ),
    "done": (
        '<circle cx="8" cy="8" r="5.8" fill="none" stroke="currentColor" stroke-width="1.8"/>'
        '<path d="M5.2 8.2l2 2 3.8-4" fill="none" stroke="currentColor" stroke-width="1.8" '
        'stroke-linecap="round" stroke-linejoin="round"/>'
    ),
}


@dataclass(frozen=True)
class _Chip:
    """Positioned metadata pill ready for SVG emission."""

    cls: str
    icon_svg: str
    text: str
    href: str = ""
    overdue: bool = False
    estimated_w: float = 0.0
    parts: tuple[tuple[str, str], ...] = ()


def _tok(var_name: str, standalone: bool, fallback_key: str) -> str:
    if standalone:
        return _STANDALONE_LIGHT_PALETTE[fallback_key]
    return f"var({var_name}, {_STANDALONE_LIGHT_PALETTE[fallback_key]})"


def _status_color_expr(status: str, standalone: bool) -> str:
    norm = status.lower().replace("_", "-")
    if standalone:
        mapping = {
            "open": _STANDALONE_LIGHT_PALETTE["status_open"],
            "in-progress": _STANDALONE_LIGHT_PALETTE["status_in_progress"],
            "blocked": _STANDALONE_LIGHT_PALETTE["status_blocked"],
            "done": _STANDALONE_LIGHT_PALETTE["status_done"],
        }
        return mapping.get(norm, STATUS_COLORS.get(norm, _STANDALONE_LIGHT_PALETTE["text_muted"]))
    key_map = {
        "open": "--doto-status-open",
        "in-progress": "--doto-status-in-progress",
        "blocked": "--doto-status-blocked",
        "done": "--doto-status-done",
    }
    css_var = key_map.get(norm, "--doto-text-muted")
    fallback_k = f"status_{norm.replace('-', '_')}" if norm in key_map else "text_muted"
    return f"var({css_var}, {_STANDALONE_LIGHT_PALETTE[fallback_k]})"


def _priority_color_expr(priority: str, standalone: bool) -> str:
    norm = priority.lower()
    if standalone:
        mapping = {
            "low": _STANDALONE_LIGHT_PALETTE["priority_low"],
            "medium": _STANDALONE_LIGHT_PALETTE["priority_medium"],
            "high": _STANDALONE_LIGHT_PALETTE["priority_high"],
            "critical": _STANDALONE_LIGHT_PALETTE["priority_critical"],
        }
        return mapping.get(
            norm, PRIORITY_COLORS.get(norm, _STANDALONE_LIGHT_PALETTE["priority_medium"])
        )
    key_map = {
        "low": ("--doto-priority-low", "priority_low"),
        "medium": ("--doto-priority-medium", "priority_medium"),
        "high": ("--doto-priority-high", "priority_high"),
        "critical": ("--doto-priority-critical", "priority_critical"),
    }
    css_var, fallback_k = key_map.get(norm, ("--doto-priority-medium", "priority_medium"))
    return f"var({css_var}, {_STANDALONE_LIGHT_PALETTE[fallback_k]})"


def _estimate_text_w(text: str, char_px: float = 6.9) -> float:
    return max(16.0, len(text) * char_px)


def _icon_user(color: str) -> str:
    return (
        f'<g fill="none" stroke="{color}" stroke-width="1.5" stroke-linecap="round">'
        '<circle cx="6.5" cy="4.2" r="2.2"/>'
        '<path d="M2.2 11.4c0-2.1 1.9-3.4 4.3-3.4s4.3 1.3 4.3 3.4"/>'
        "</g>"
    )


def _icon_calendar(color: str) -> str:
    return (
        f'<g fill="none" stroke="{color}" stroke-width="1.4" stroke-linecap="round">'
        '<rect x="1.5" y="2.5" width="10" height="9" rx="1.5"/>'
        '<path d="M4.2 1.2v2.2M8.8 1.2v2.2M1.5 5.4h10"/>'
        "</g>"
    )


def _icon_clock(color: str) -> str:
    return (
        f'<g fill="none" stroke="{color}" stroke-width="1.4" stroke-linecap="round">'
        '<circle cx="6.5" cy="6.5" r="4.8"/>'
        '<path d="M6.5 3.8v2.9l2 1.2"/>'
        "</g>"
    )


def _icon_tag(color: str) -> str:
    return (
        f'<g fill="none" stroke="{color}" stroke-width="1.4" stroke-linejoin="round">'
        '<path d="M2 6.8V2.2h4.6l4.8 4.8-4.4 4.4L2 6.8z"/>'
        f'<circle cx="4.6" cy="4.6" r="0.8" fill="{color}" stroke="none"/>'
        "</g>"
    )


def _icon_users(color: str) -> str:
    return (
        f'<g fill="none" stroke="{color}" stroke-width="1.4" stroke-linecap="round">'
        '<circle cx="4.8" cy="4.2" r="1.9"/>'
        '<path d="M1.5 11.2c0-1.8 1.5-2.9 3.3-2.9s3.3 1.1 3.3 2.9"/>'
        '<path d="M8.8 2.6a1.8 1.8 0 0 1 0 3.3M11.6 11.2c0-1.5-1.1-2.5-2.4-2.8"/>'
        "</g>"
    )


def _format_raci_entries(raci: Any) -> list[str]:
    if not isinstance(raci, dict):
        return []
    entries: list[str] = []
    for role in RACI_ROLES:
        names = raci.get(role)
        if names:
            joined = ", ".join(str(n) for n in names)
            entries.append(f"{role.capitalize()}: {joined}")
    return entries


def _wrap_chip_rows(chips: list[_Chip], max_width: float) -> list[list[_Chip]]:
    rows: list[list[_Chip]] = []
    cur_row: list[_Chip] = []
    cur_w = 0.0
    gap = 8.0
    for chip in chips:
        needed = chip.estimated_w if not cur_row else chip.estimated_w + gap
        if cur_row and cur_w + needed > max_width:
            rows.append(cur_row)
            cur_row = [chip]
            cur_w = chip.estimated_w
        else:
            cur_row.append(chip)
            cur_w += needed
    if cur_row:
        rows.append(cur_row)
    return rows


def render_doto_card_svg(
    *,
    task_id: str,
    title: str,
    priority: str = DEFAULT_PRIORITY,
    status: str = DEFAULT_STATUS,
    assignee: str = "",
    assignee_href: str = "",
    due: str = "",
    tags: list[str] | tuple[str, ...] = (),
    progress: int | None = None,
    estimate: str = "",
    raci: Any = None,
    is_overdue: bool = False,
    standalone: bool = False,
    has_body: bool = False,
) -> str:
    """Render a vector SVG task card header and metadata strip.

    Args:
        task_id: Task identifier string.
        title: Task title string.
        priority: Priority slug (``low``, ``medium``, ``high``, ``critical``).
        status: Status slug (``open``, ``in-progress``, ``blocked``, ``done``).
        assignee: Assignee display text.
        assignee_href: Optional resolved URI when assignee links via xlink.
        due: Formatted due date/datetime display string.
        tags: Iterable of tag strings.
        progress: Optional integer completion percentage (0-100).
        estimate: Pre-formatted compact duration string.
        raci: Optional parsed RACI role dictionary.
        is_overdue: Whether task is past due and incomplete.
        standalone: Emit self-contained XML with concrete hex colors and pixel size.
        has_body: Whether an HTML ``.doto-body`` block sits immediately below.

    Returns:
        SVG XML markup string (starting with ``<?xml ...?>`` when ``standalone``).
    """
    c_bg = _tok("--doto-bg", standalone, "bg")
    c_surface = _tok("--doto-surface", standalone, "surface")
    c_surface_alt = _tok("--doto-surface-alt", standalone, "surface_alt")
    c_border = _tok("--doto-border", standalone, "border")
    c_text = _tok("--doto-text", standalone, "text")
    c_muted = _tok("--doto-text-muted", standalone, "text_muted")
    c_link = _tok("--doto-link", standalone, "link")
    c_chip_bg = _tok("--doto-chip-bg", standalone, "chip_bg")
    c_tag_bg = _tok("--doto-tag-bg", standalone, "tag_bg")
    c_chip_text = _tok("--doto-chip-text", standalone, "chip_text")
    c_badge_fg = _tok("--doto-badge-fg", standalone, "badge_fg")
    c_overdue = _tok("--doto-overdue-color", standalone, "overdue_color")
    c_overdue_bg = _tok("--doto-overdue-bg", standalone, "overdue_bg")
    c_track = (
        _STANDALONE_LIGHT_PALETTE["progress_track"]
        if standalone
        else f"var(--doto-progress-track, var(--doto-progress-track-default, {_STANDALONE_LIGHT_PALETTE['progress_track']}))"
    )
    c_fill = (
        _STANDALONE_LIGHT_PALETTE["progress_fill"]
        if standalone
        else f"var(--doto-progress-fill, var(--doto-progress-fill-default, {_STANDALONE_LIGHT_PALETTE['progress_fill']}))"
    )
    font_sans = (
        _STANDALONE_LIGHT_PALETTE["font_sans"]
        if standalone
        else f"var(--doto-font-family, {_STANDALONE_LIGHT_PALETTE['font_sans']})"
    )
    font_mono = (
        _STANDALONE_LIGHT_PALETTE["font_mono"]
        if standalone
        else f"var(--doto-font-mono, {_STANDALONE_LIGHT_PALETTE['font_mono']})"
    )

    c_priority = _priority_color_expr(priority, standalone)
    c_status = _status_color_expr(status, standalone)

    # Progress badge occupies top-right when present.
    has_progress = progress is not None
    pct = max(0, min(100, int(progress))) if progress is not None else 0
    title_wrap_chars = 58 if has_progress else 68
    title_lines = textwrap.wrap(title.strip() or "Untitled task", width=title_wrap_chars) or [
        "Untitled task"
    ]

    # Geometry calculation
    top_badge_y = 14.0
    title_start_y = 58.0
    title_line_h = 22.0
    header_bottom_y = title_start_y + (len(title_lines) - 1) * title_line_h + 16.0
    if has_progress:
        header_bottom_y = max(header_bottom_y, 76.0)

    # Collect metadata chips
    chips: list[_Chip] = []
    if assignee:
        w = 28.0 + _estimate_text_w(assignee, 6.9) + 12.0
        chips.append(
            _Chip(
                cls="doto-assignee",
                icon_svg=_icon_user(c_link if assignee_href else c_muted),
                text=assignee,
                href=assignee_href,
                estimated_w=w,
            )
        )
    if due:
        due_text = f"{due} (OVERDUE)" if is_overdue else due
        w = 28.0 + _estimate_text_w(due_text, 6.9) + 14.0
        chips.append(
            _Chip(
                cls="doto-due doto-overdue" if is_overdue else "doto-due",
                icon_svg=_icon_calendar(c_overdue if is_overdue else c_muted),
                text=due_text,
                overdue=is_overdue,
                estimated_w=w,
            )
        )
    if estimate:
        w = 28.0 + _estimate_text_w(estimate, 6.9) + 12.0
        chips.append(
            _Chip(
                cls="doto-estimate",
                icon_svg=_icon_clock(c_muted),
                text=estimate,
                estimated_w=w,
            )
        )

    tag_list = [str(t).strip() for t in (tags or ()) if str(t).strip()]
    for tag_txt in tag_list:
        w = 26.0 + _estimate_text_w(tag_txt, 6.7) + 10.0
        chips.append(
            _Chip(
                cls="doto-tag",
                icon_svg=_icon_tag(c_muted),
                text=tag_txt,
                estimated_w=w,
            )
        )

    raci_entries = _format_raci_entries(raci)
    if raci_entries:
        raci_text = " | ".join(raci_entries)
        w = 28.0 + _estimate_text_w(raci_text, 6.7) + 12.0
        chips.append(
            _Chip(
                cls="doto-raci",
                icon_svg=_icon_users(c_muted),
                text=raci_text,
                estimated_w=min(w, float(_INNER_RIGHT - _INNER_LEFT)),
            )
        )

    avail_w = float(_INNER_RIGHT - _INNER_LEFT)
    chip_rows = _wrap_chip_rows(chips, avail_w)

    row_height = 24.0
    row_gap = 6.0
    if chip_rows:
        meta_start_y = header_bottom_y + 12.0
        meta_total_h = len(chip_rows) * row_height + (len(chip_rows) - 1) * row_gap
        card_height = int(math.ceil(meta_start_y + meta_total_h + 14.0))
    else:
        meta_start_y = header_bottom_y
        card_height = int(math.ceil(header_bottom_y + 4.0))

    card_bg = c_overdue_bg if is_overdue else c_surface
    card_border = c_overdue if is_overdue else c_border

    parts: list[str] = []
    if standalone:
        parts.append('<?xml version="1.0" encoding="UTF-8" standalone="no"?>\n')
        svg_dims = f'width="{_CARD_WIDTH}" height="{card_height}" '
    else:
        svg_dims = 'width="100%" preserveAspectRatio="xMidYMin meet" '

    aria_label = html.escape(f"Task {task_id}: {title}".strip(), quote=True)
    parts.append(
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'class="doto-card-svg" viewBox="0 0 {_CARD_WIDTH} {card_height}" '
        f'{svg_dims}role="img" aria-label="{aria_label}">\n'
    )

    # Outer frame & top header surface band
    hdr_h = int(header_bottom_y)
    if standalone:
        parts.append(
            f'  <rect x="0.5" y="0.5" width="{_CARD_WIDTH - 1}" height="{card_height - 1}" '
            f'rx="10" ry="10" fill="{card_bg}" stroke="{card_border}" stroke-width="1" />\n'
        )
    else:
        parts.append(
            f'  <rect x="0" y="0" width="{_CARD_WIDTH}" height="{card_height}" '
            f'fill="{card_bg}" />\n'
        )

    # Subtle tinted header band + bottom hairline
    parts.append('  <g class="doto-header">\n')
    if standalone:
        parts.append(
            f'  <path d="M 1 10.5 Q 1 1 10.5 1 L {_CARD_WIDTH - 10.5} 1 Q {_CARD_WIDTH - 1} 1 '
            f'{_CARD_WIDTH - 1} 10.5 L {_CARD_WIDTH - 1} {hdr_h} L 1 {hdr_h} Z" '
            f'fill="{c_surface_alt}" />\n'
        )
    else:
        parts.append(
            f'  <rect x="0" y="0" width="{_CARD_WIDTH}" height="{hdr_h}" fill="{c_surface_alt}" />\n'
        )
    if chip_rows:
        line_x0 = 1 if standalone else 0
        line_x1 = _CARD_WIDTH - 1 if standalone else _CARD_WIDTH
        parts.append(
            f'  <line x1="{line_x0}" y1="{hdr_h}" x2="{line_x1}" y2="{hdr_h}" '
            f'stroke="{c_border}" stroke-width="1" />\n'
        )

    # Priority vertical accent stripe (standalone only; CSS owns outer left stripe in HTML/EPUB)
    if standalone:
        stripe_h = max(24, card_height - 16)
        parts.append(
            f'  <rect x="7" y="8" width="4.5" height="{stripe_h}" rx="2.25" fill="{c_priority}" />\n'
        )

    # Header row 1: Status icon, ID chip, Priority badge, Status badge
    cursor_x = float(_INNER_LEFT)

    # Status circle emblem
    norm_status = status.lower().replace("_", "-")
    status_glyph = _STATUS_SVGS.get(norm_status, _STATUS_SVGS["open"])
    parts.append(
        f'  <g transform="translate({cursor_x:.1f}, {top_badge_y + 1:.1f})" color="{c_status}">\n'
        '    <g transform="scale(1.25)">\n'
        f"      {status_glyph}\n"
        "    </g>\n"
        "  </g>\n"
    )
    cursor_x += 26.0

    # ID pill
    if task_id:
        id_w = _estimate_text_w(task_id, 7.2) + 16.0
        parts.append(
            f'  <g class="doto-id">\n'
            f'    <rect x="{cursor_x:.1f}" y="{top_badge_y:.1f}" width="{id_w:.1f}" height="22" '
            f'rx="5" fill="{c_chip_bg}" stroke="{c_border}" stroke-width="1" />\n'
            f'    <text x="{cursor_x + id_w / 2:.1f}" y="{top_badge_y + 15:.1f}" '
            f'text-anchor="middle" font-family="{font_mono}" font-size="11.5" '
            f'font-weight="600" fill="{c_chip_text}">{html.escape(task_id)}</text>\n'
            "  </g>\n"
        )
        cursor_x += id_w + 8.0

    # Priority pill
    pri_text = priority.upper()
    pri_w = _estimate_text_w(pri_text, 6.8) + 18.0
    parts.append(
        f'  <g class="doto-priority">\n'
        f'    <rect x="{cursor_x:.1f}" y="{top_badge_y:.1f}" width="{pri_w:.1f}" height="22" '
        f'rx="11" fill="{c_priority}" />\n'
        f'    <text x="{cursor_x + pri_w / 2:.1f}" y="{top_badge_y + 14.8:.1f}" '
        f'text-anchor="middle" font-family="{font_sans}" font-size="10.5" '
        f'font-weight="700" letter-spacing="0.4" fill="{c_badge_fg}">{html.escape(pri_text)}</text>\n'
        "  </g>\n"
    )
    cursor_x += pri_w + 8.0

    # Status pill
    if status:
        st_text = status.upper()
        st_w = _estimate_text_w(st_text, 6.7) + 18.0
        parts.append(
            f'  <g class="doto-status">\n'
            f'    <rect x="{cursor_x:.1f}" y="{top_badge_y:.1f}" width="{st_w:.1f}" height="22" '
            f'rx="11" fill="{c_surface}" stroke="{c_status}" stroke-width="1.3" />\n'
            f'    <text x="{cursor_x + st_w / 2:.1f}" y="{top_badge_y + 14.8:.1f}" '
            f'text-anchor="middle" font-family="{font_sans}" font-size="10.5" '
            f'font-weight="600" letter-spacing="0.3" fill="{c_text}">{html.escape(st_text)}</text>\n'
            "  </g>\n"
        )

    # Radial progress ring in upper-right header corner
    if has_progress:
        cx = _INNER_RIGHT - 24.0
        cy = min(40.0, header_bottom_y / 2.0)
        radius = 19.0
        circ = 2.0 * math.pi * radius
        offset = circ * (1.0 - pct / 100.0)
        parts.append(
            f'  <g class="doto-progress" aria-label="{pct}% complete">\n'
            f'    <circle cx="{cx:.1f}" cy="{cy:.1f}" r="{radius:.1f}" fill="none" '
            f'stroke="{c_track}" stroke-width="4.2" />\n'
            f'    <circle class="doto-progress-bar" cx="{cx:.1f}" cy="{cy:.1f}" r="{radius:.1f}" '
            f'fill="none" stroke="{c_fill}" stroke-width="4.2" stroke-linecap="round" '
            f'stroke-dasharray="{circ:.2f}" stroke-dashoffset="{offset:.2f}" '
            f'transform="rotate(-90 {cx:.1f} {cy:.1f})" />\n'
            f'    <text x="{cx:.1f}" y="{cy + 3.8:.1f}" text-anchor="middle" '
            f'font-family="{font_sans}" font-size="10.5" font-weight="700" '
            f'fill="{c_text}">{pct}%</text>\n'
            "  </g>\n"
        )

    # Task Title (wrapped cleanly)
    parts.append(
        f'  <text class="doto-title" x="{_INNER_LEFT}" y="{title_start_y:.1f}" '
        f'font-family="{font_sans}" font-size="16" font-weight="700" fill="{c_text}">\n'
    )
    for idx, line in enumerate(title_lines):
        dy = "0" if idx == 0 else f"{title_line_h:.0f}"
        parts.append(f'    <tspan x="{_INNER_LEFT}" dy="{dy}">{html.escape(line)}</tspan>\n')
    parts.append("  </text>\n")
    parts.append("  </g>\n")

    # Metadata chips strip
    if chip_rows:
        parts.append('  <g class="doto-meta">\n')
    for r_idx, row in enumerate(chip_rows):
        row_y = meta_start_y + r_idx * (row_height + row_gap)
        chip_x = float(_INNER_LEFT)
        for chip in row:
            pill_fill = (
                c_overdue_bg if chip.overdue else (c_tag_bg if chip.cls == "doto-tag" else c_bg)
            )
            pill_stroke = c_overdue if chip.overdue else c_border
            text_fill = c_overdue if chip.overdue else (c_link if chip.href else c_chip_text)
            font_w = "600" if chip.overdue else "500"
            cw = chip.estimated_w
            parts.append(
                f'  <g class="{html.escape(chip.cls, quote=True)}" transform="translate({chip_x:.1f}, {row_y:.1f})">\n'
                f'    <rect x="0" y="0" width="{cw:.1f}" height="{row_height:.0f}" '
                f'rx="6" fill="{pill_fill}" stroke="{pill_stroke}" stroke-width="1" />\n'
                f'    <g transform="translate(7, 5.5)">{chip.icon_svg}</g>\n'
            )
            esc_txt = html.escape(chip.text)
            if chip.href:
                esc_href = html.escape(chip.href, quote=True)
                parts.append(
                    f'    <a class="doto-assignee-link" href="{esc_href}">'
                    f'<text x="24" y="15.8" font-family="{font_sans}" font-size="11.5" '
                    f'font-weight="600" fill="{c_link}" text-decoration="underline">{esc_txt}</text>'
                    "</a>\n"
                )
            else:
                parts.append(
                    f'    <text x="24" y="15.8" font-family="{font_sans}" font-size="11.5" '
                    f'font-weight="{font_w}" fill="{text_fill}">{esc_txt}</text>\n'
                )
            parts.append("  </g>\n")
            chip_x += cw + 8.0

    if chip_rows:
        parts.append("  </g>\n")
    parts.append("</svg>")
    return "".join(parts)
