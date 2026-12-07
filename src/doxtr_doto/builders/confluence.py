"""Confluence builder post-transform for doto nodes.

Transforms ``doto_node``, ``doto_list_node``, ``doto_summary_node``,
``doto_archive_node``, and ``doto_ref`` nodes into standard docutils structures
and ``sphinxcontrib-confluencebuilder`` nodes (``confluence_panel``,
``confluence_expand``, ``confluence_status_inline``) before Confluence storage
translation runs.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from docutils import nodes
from sphinx.transforms.post_transforms import SphinxPostTransform

from doxtr_doto.constants import DEFAULT_PRIORITY, DEFAULT_STATUS, VALID_CONFLUENCE_FORMATS

_PRIORITY_STATUS_COLORS: dict[str, str] = {
    "critical": "Red",
    "high": "Yellow",
    "medium": "Blue",
    "low": "Grey",
}

_TASK_STATUS_COLORS: dict[str, str] = {
    "done": "Green",
    "in-progress": "Blue",
    "review": "Yellow",
    "blocked": "Red",
    "open": "Grey",
}

_LIST_COLUMN_TITLES: dict[str, str] = {
    "id": "ID",
    "title": "Title",
    "priority": "Priority",
    "status": "Status",
    "assignee": "Assignee",
    "due": "Due",
    "tags": "Tags",
    "created": "Created",
    "updated": "Updated",
    "depends-on": "Depends On",
}


def _confluence_node_classes() -> tuple[Any, Any, Any]:
    """Import Confluence-specific node classes lazily."""
    from sphinxcontrib.confluencebuilder.nodes import (
        confluence_expand,
        confluence_panel,
        confluence_status_inline,
    )

    return confluence_panel, confluence_expand, confluence_status_inline


def _status_badge(label: str, color: str, *, subtle: bool = False) -> nodes.Node:
    """Create a Confluence status lozenge node with safe text fallback."""
    _, _, confluence_status_inline = _confluence_node_classes()
    badge = confluence_status_inline(rawsource=label, text=label)
    badge.params["title"] = label
    if color:
        badge.params["color"] = color
    if subtle:
        badge.params["subtle"] = "true"
    return badge


def _task_reference_or_text(
    builder: Any,
    source_docname: str,
    task: Any,
    label: str,
) -> nodes.Node:
    """Build a relative reference to a task anchor when its source doc is known."""
    from doxtr_doto.utils import sanitize_html_id

    docname = getattr(task, "docname", None)
    task_id = getattr(task, "id", "") or ""
    anchor = sanitize_html_id(task_id)
    if docname and builder is not None and hasattr(builder, "get_relative_uri"):
        try:
            rel = builder.get_relative_uri(source_docname, docname)
            return nodes.reference(label, label, internal=True, refuri=f"{rel}#{anchor}")
        except Exception:  # noqa: BLE001 - fall back to plain anchor/text
            pass
    if anchor:
        return nodes.reference(label, label, internal=True, refuri=f"#{anchor}")
    return nodes.Text(label)


def _resolve_confluence_format(app: Any) -> str:
    """Resolve Confluence rendering format (``'panel'`` or ``'svg'``)."""
    from doxtr_doto.config import get_config

    raw = str(get_config(app, "confluence_format") or "auto").strip().lower()
    if raw in VALID_CONFLUENCE_FORMATS and raw != "auto":
        return raw

    # Auto mode uses native Confluence panel+status lozenges by default for
    # universal compatibility, upgrading to SVG cards when the site explicitly
    # opts into Confluence SVG output (`doxtr_confluence_svg = True`).
    cfg = getattr(app, "config", None)
    if cfg is not None:
        svg_flag = getattr(cfg, "doxtr_confluence_svg", "auto")
        if svg_flag is True or (
            isinstance(svg_flag, str) and svg_flag.strip().lower() in {"true", "svg", "yes", "1"}
        ):
            try:
                from doxtr_theme_core.confluence import detect_confluence_capabilities

                caps = detect_confluence_capabilities(app)
                if caps.supports_svg:
                    return "svg"
            except ImportError:
                return "svg"
    return "panel"


def _write_confluence_svg(
    app: Any,
    svg_markup: str,
    *,
    stem_prefix: str = "doto",
    background: str | None = None,
) -> str:
    """Write normalized standalone SVG into ``outdir/_doto_svg/`` and return relative URI."""
    builder = getattr(app, "builder", None)
    outdir = Path(str(getattr(builder, "outdir", ".")))
    try:
        from doxtr_theme_core.confluence import write_confluence_svg_asset

        return str(
            write_confluence_svg_asset(
                outdir,
                "_doto_svg",
                svg_markup,
                stem_prefix=stem_prefix,
                background=background,
            )
        )
    except ImportError:
        import re

        resolved = re.sub(
            r"var\(\s*--[A-Za-z0-9_-]+\s*,\s*([^)]+?)\s*\)", r"\1", svg_markup.strip()
        )
        if not resolved.lstrip().startswith("<?xml"):
            resolved = '<?xml version="1.0" encoding="UTF-8" standalone="no"?>\n' + resolved
        digest = hashlib.sha1(resolved.encode("utf-8")).hexdigest()[:12]
        target_dir = outdir / "_doto_svg"
        target_dir.mkdir(parents=True, exist_ok=True)
        fname = f"{stem_prefix}-{digest}.svg"
        (target_dir / fname).write_text(resolved, encoding="utf-8")
        return f"_doto_svg/{fname}"


def _build_table(
    headers: list[str],
    body_rows: list[list[nodes.Node]],
) -> nodes.table:
    """Build a standard docutils table from headers and cell node lists."""
    table = nodes.table()
    tgroup = nodes.tgroup(cols=len(headers))
    table += tgroup
    colwidth = max(1, 100 // max(1, len(headers)))
    for _ in headers:
        tgroup += nodes.colspec(colwidth=colwidth)

    thead = nodes.thead()
    tgroup += thead
    head_row = nodes.row()
    thead += head_row
    for h in headers:
        entry = nodes.entry()
        entry += nodes.paragraph("", h)
        head_row += entry

    tbody = nodes.tbody()
    tgroup += tbody
    for cells in body_rows:
        row = nodes.row()
        tbody += row
        for cell_node in cells:
            entry = nodes.entry()
            if isinstance(cell_node, nodes.Element) and isinstance(cell_node, nodes.paragraph):
                entry += cell_node
            else:
                p = nodes.paragraph()
                p += cell_node
                entry += p
            row += entry

    return table


class DotoConfluenceTransform(SphinxPostTransform):
    """Convert custom doto nodes into Confluence-compatible nodes."""

    default_priority = 500
    builders = ("confluence", "singleconfluence")

    def run(self, **kwargs: Any) -> None:
        """Transform all five doto node types when building Confluence output."""
        from doxtr_doto.nodes import (
            doto_archive_node,
            doto_list_node,
            doto_node,
            doto_ref,
            doto_summary_node,
        )

        # Transform innermost tasks first so nested task bodies preserve order.
        for node in reversed(list(self.document.findall(doto_node))):
            node.replace_self(self._transform_task_node(node))

        for node in list(self.document.findall(doto_list_node)):
            node.replace_self(self._transform_list_node(node))

        for node in list(self.document.findall(doto_summary_node)):
            node.replace_self(self._transform_summary_node(node))

        for node in list(self.document.findall(doto_archive_node)):
            node.replace_self(self._transform_archive_node(node))

        for node in list(self.document.findall(doto_ref)):
            node.replace_self(self._transform_ref_node(node))

    def _transform_task_node(self, node: Any) -> nodes.Node:
        from doxtr_doto.date_utils import format_date_display, format_duration_minutes
        from doxtr_doto.raci import render_raci_compact
        from doxtr_doto.utils import sanitize_html_id
        from doxtr_doto.xlink import resolve_field_value

        confluence_panel, _, _ = _confluence_node_classes()
        task_id = str(node.get("task_id", "") or "")
        title = str(node.get("title", "") or "")
        priority = str(node.get("priority", DEFAULT_PRIORITY) or DEFAULT_PRIORITY)
        status = str(node.get("status", DEFAULT_STATUS) or DEFAULT_STATUS)
        raw_assignee = str(node.get("assignee", "") or "")
        assignee, assignee_href = (
            resolve_field_value(self.app, raw_assignee) if raw_assignee else ("", None)
        )
        due = format_date_display(node.get("due", ""))
        tags = list(node.get("tags", []) or [])
        progress = node.get("progress")
        estimate = format_duration_minutes(node.get("estimate"))
        raci = node.get("raci")
        is_overdue = bool(node.get("is_overdue", False))

        if _resolve_confluence_format(self.app) == "svg":
            from doxtr_doto.svg_cards import render_doto_card_svg

            svg_markup = render_doto_card_svg(
                task_id=task_id,
                title=title,
                priority=priority,
                status=status,
                assignee=str(assignee or ""),
                assignee_href=str(assignee_href or ""),
                due=due,
                tags=tags,
                progress=int(progress) if progress is not None else None,
                estimate=estimate,
                raci=raci,
                is_overdue=is_overdue,
                standalone=True,
                has_body=bool(node.children),
            )
            stem = sanitize_html_id(task_id) or "task"
            uri = _write_confluence_svg(self.app, svg_markup, stem_prefix=f"doto-{stem}")
            wrapper = nodes.container("", ids=list(node.get("ids", [])))
            img = nodes.image(uri=uri, alt=f"[{task_id}] {title}".strip() or "Task")
            wrapper += img
            for child in list(node.children):
                wrapper += child
            return wrapper

        panel = confluence_panel("", ids=list(node.get("ids", [])))
        header_title = f"[{task_id}] {title}".strip() if task_id else title or "Task"
        panel.params["title"] = header_title

        # Status & priority badge row + compact metadata fields.
        badges = nodes.paragraph()
        badges += _status_badge(status.upper(), _TASK_STATUS_COLORS.get(status.lower(), "Grey"))
        badges += nodes.Text("  ")
        badges += _status_badge(
            priority.upper(),
            _PRIORITY_STATUS_COLORS.get(priority.lower(), "Grey"),
            subtle=True,
        )
        if is_overdue:
            badges += nodes.Text("  ")
            badges += _status_badge("OVERDUE", "Red")
        panel += badges

        meta_parts: list[str] = []
        if assignee:
            meta_parts.append(f"Assignee: {assignee}")
        if due:
            meta_parts.append(f"Due: {due}{' (overdue)' if is_overdue else ''}")
        if estimate:
            meta_parts.append(f"Estimate: {estimate}")
        if progress is not None:
            meta_parts.append(f"Progress: {int(progress)}%")
        if tags:
            meta_parts.append("Tags: " + ", ".join(str(t) for t in tags))
        if raci:
            compact = render_raci_compact(raci)
            if compact:
                meta_parts.append(f"RACI: {compact}")
        if meta_parts:
            panel += nodes.paragraph("", "  |  ".join(meta_parts))

        for child in list(node.children):
            panel += child

        return panel

    def _transform_list_node(self, node: Any) -> list[nodes.Node]:
        from doxtr_doto.collectors import filter_tasks, get_doto_env
        from doxtr_doto.date_utils import format_date_display
        from doxtr_doto.query import DisplayOptions, TaskFilter

        confluence_panel, _, _ = _confluence_node_classes()
        filters = node.get("filters", {})
        display = node.get("display", {})
        if isinstance(filters, dict):
            filters = TaskFilter.from_dict(filters)
        if isinstance(display, dict):
            display = DisplayOptions.from_dict(display)

        doto_env = get_doto_env(self.env)
        tasks = filter_tasks(doto_env.all_tasks, filters, display)
        if not tasks:
            return [nodes.paragraph("", "No tasks match the specified criteria.")]

        source_doc = str(self.env.docname or "")
        builder = getattr(self.app, "builder", None)

        if display.format == "list":
            bullet = nodes.bullet_list()
            for task in tasks:
                item = nodes.list_item()
                p = nodes.paragraph()
                p += _task_reference_or_text(builder, source_doc, task, f"{task.id}: {task.title}")
                p += nodes.Text("  ")
                p += _status_badge(
                    task.status.upper(),
                    _TASK_STATUS_COLORS.get(str(task.status).lower(), "Grey"),
                )
                p += nodes.Text("  ")
                p += _status_badge(
                    task.priority.upper(),
                    _PRIORITY_STATUS_COLORS.get(str(task.priority).lower(), "Grey"),
                    subtle=True,
                )
                if task.assignee:
                    p += nodes.Text(f"  ({task.assignee})")
                if task.due:
                    p += nodes.Text(f"  due {format_date_display(task.due)}")
                item += p
                bullet += item
            return [bullet]

        if display.format == "kanban":
            by_status: dict[str, list[Any]] = {}
            for task in tasks:
                by_status.setdefault(str(task.status), []).append(task)
            panels: list[nodes.Node] = []
            for status_name, group_tasks in by_status.items():
                panel = confluence_panel()
                panel.params["title"] = f"{status_name} ({len(group_tasks)})"
                panel += self._task_table(
                    group_tasks, display.columns or ["id", "title", "priority", "assignee", "due"]
                )
                panels.append(panel)
            return panels

        columns = display.columns or ["id", "title", "priority", "status", "assignee", "due"]
        return [self._task_table(tasks, columns)]

    def _task_table(self, tasks: list[Any], columns: list[str]) -> nodes.table:
        from doxtr_doto.date_utils import format_date_display

        source_doc = str(self.env.docname or "")
        builder = getattr(self.app, "builder", None)
        headers = [_LIST_COLUMN_TITLES.get(col, col.replace("-", " ").title()) for col in columns]
        rows: list[list[nodes.Node]] = []
        for task in tasks:
            cells: list[nodes.Node] = []
            for col in columns:
                if col == "id":
                    cells.append(_task_reference_or_text(builder, source_doc, task, str(task.id)))
                elif col == "title":
                    cells.append(
                        _task_reference_or_text(builder, source_doc, task, str(task.title))
                    )
                elif col == "priority":
                    pri = str(task.priority or DEFAULT_PRIORITY)
                    cells.append(
                        _status_badge(
                            pri.upper(),
                            _PRIORITY_STATUS_COLORS.get(pri.lower(), "Grey"),
                            subtle=True,
                        )
                    )
                elif col == "status":
                    st = str(task.status or DEFAULT_STATUS)
                    cells.append(
                        _status_badge(st.upper(), _TASK_STATUS_COLORS.get(st.lower(), "Grey"))
                    )
                elif col == "assignee":
                    cells.append(nodes.Text(str(getattr(task, "assignee", "") or "")))
                elif col == "due":
                    cells.append(nodes.Text(format_date_display(getattr(task, "due", ""))))
                elif col == "tags":
                    cells.append(nodes.Text(", ".join(getattr(task, "tags", []) or [])))
                elif col == "depends-on":
                    cells.append(nodes.Text(", ".join(getattr(task, "depends_on", []) or [])))
                elif col in {"created", "updated"}:
                    val = getattr(task, col, "") or ""
                    cells.append(nodes.Text(format_date_display(str(val))))
                else:
                    cells.append(nodes.Text(str(getattr(task, col, "") or "")))
            rows.append(cells)
        return _build_table(headers, rows)

    def _transform_summary_node(self, node: Any) -> list[nodes.Node]:
        from doxtr_doto.collectors import filter_tasks, get_doto_env
        from doxtr_doto.nodes import _calculate_group_stats

        confluence_panel, _, _ = _confluence_node_classes()
        config = node.get("config", {})
        filters = node.get("filters", {})
        group_by = list(config.get("group_by", ["status"]) or ["status"])

        doto_env = get_doto_env(self.env)
        tasks = filter_tasks(doto_env.all_tasks, filters, {"show_archived": False})
        if not tasks:
            return [nodes.paragraph("", "No tasks found.")]

        panel = confluence_panel()
        panel.params["title"] = f"Task Summary ({len(tasks)} total)"

        summary_line = nodes.paragraph()
        summary_line += _status_badge(f"TOTAL: {len(tasks)}", "Blue")
        panel += summary_line

        if _resolve_confluence_format(self.app) == "svg" and config.get("show_chart"):
            from doxtr_doto.charts import generate_summary_charts

            chart_type = str(config.get("chart_type") or "bar")
            chart_html = generate_summary_charts(
                tasks,
                group_by=group_by,
                chart_type=chart_type,
            )
            import re

            for idx, svg_block in enumerate(re.findall(r"<svg\b.*?</svg>", chart_html, re.DOTALL)):
                uri = _write_confluence_svg(
                    self.app,
                    svg_block,
                    stem_prefix=f"summary-{chart_type}-{idx}",
                    background="#ffffff",
                )
                panel += nodes.image(uri=uri, alt=f"Task summary chart ({chart_type})")

        for field in group_by:
            stats = _calculate_group_stats(tasks, field)
            if not stats:
                continue
            rows: list[list[nodes.Node]] = []
            for label, count in stats.items():
                rows.append([nodes.Text(str(label)), nodes.Text(str(count))])
            panel += _build_table([field.replace("_", " ").title(), "Count"], rows)

        return [panel]

    def _transform_archive_node(self, node: Any) -> list[nodes.Node]:
        from doxtr_doto.nodes import _archive_task_rows, _collect_archived_tasks

        _, confluence_expand, _ = _confluence_node_classes()
        proxy = SimpleNamespace(builder=SimpleNamespace(app=self.app, env=self.env))
        tasks = _collect_archived_tasks(proxy)
        rows_data = _archive_task_rows(tasks)
        if not rows_data:
            return [nodes.paragraph("", "No archived tasks.")]

        expand = confluence_expand(title=f"Archived Tasks ({len(rows_data)})")
        table_rows: list[list[nodes.Node]] = []
        for item in rows_data:
            status = str(item.get("status", DEFAULT_STATUS) or DEFAULT_STATUS)
            priority = str(item.get("priority", DEFAULT_PRIORITY) or DEFAULT_PRIORITY)
            table_rows.append(
                [
                    nodes.Text(str(item.get("id", ""))),
                    nodes.Text(str(item.get("title", ""))),
                    _status_badge(status.upper(), _TASK_STATUS_COLORS.get(status.lower(), "Grey")),
                    _status_badge(
                        priority.upper(),
                        _PRIORITY_STATUS_COLORS.get(priority.lower(), "Grey"),
                        subtle=True,
                    ),
                    nodes.Text(str(item.get("assignee", ""))),
                    nodes.Text(str(item.get("archived_on", ""))),
                    nodes.Text(str(item.get("original_page", ""))),
                ]
            )
        expand += _build_table(
            ["ID", "Title", "Status", "Priority", "Assignee", "Archived On", "Original Page"],
            table_rows,
        )
        return [expand]

    def _transform_ref_node(self, node: Any) -> nodes.Node:
        from doxtr_doto.utils import sanitize_html_id

        task_id = str(node.get("task_id", "") or node.astext())
        title = str(node.get("title", "") or node.astext() or task_id)
        docname = node.get("docname")
        anchor = sanitize_html_id(task_id)
        source_doc = str(self.env.docname or "")
        builder = getattr(self.app, "builder", None)
        refuri = f"#{anchor}" if anchor else "#"
        if docname and builder is not None and hasattr(builder, "get_relative_uri"):
            try:
                refuri = f"{builder.get_relative_uri(source_doc, docname)}#{anchor}"
            except Exception:  # noqa: BLE001
                pass
        ref = nodes.reference("", "", internal=True, refuri=refuri, classes=["doto-ref"])
        if node.children:
            for child in node.children:
                ref += child
        else:
            ref += nodes.Text(title)
        return ref
