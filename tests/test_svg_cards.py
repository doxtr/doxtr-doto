"""Tests for SVG doto card rendering, classic fallback, and Confluence SVG export."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

from sphinx.application import Sphinx

from doxtr_doto.svg_cards import render_doto_card_svg


def test_render_doto_card_svg_inline_and_standalone() -> None:
    inline_svg = render_doto_card_svg(
        task_id="SVG-001",
        title="Design crisp vector task cards across light and dark modes with multi-line title wrapping",
        priority="critical",
        status="in-progress",
        assignee="Alice",
        assignee_href="https://example.org/users/alice",
        due="2020-01-01",
        tags=["ui", "svg", "wcag"],
        progress=65,
        estimate="2h30m",
        raci={"responsible": ["Alice"], "accountable": ["Bob"]},
        is_overdue=True,
        standalone=False,
        has_body=True,
    )
    assert "<svg " in inline_svg
    assert 'class="doto-card-svg"' in inline_svg
    assert "var(--doto-surface" in inline_svg
    assert 'class="doto-assignee-link" href="https://example.org/users/alice"' in inline_svg
    assert 'class="doto-progress"' in inline_svg
    assert 'class="doto-progress-bar"' in inline_svg
    assert "65%" in inline_svg
    assert "OVERDUE" in inline_svg
    assert "Responsible: Alice" in inline_svg
    # Strict XML parseable (required for EPUB3 XHTML5 as well)
    ET.fromstring(inline_svg)

    standalone_svg = render_doto_card_svg(
        task_id="SVG-002",
        title="Standalone Confluence card",
        priority="high",
        status="done",
        progress=None,
        standalone=True,
    )
    assert standalone_svg.startswith('<?xml version="1.0" encoding="UTF-8" standalone="no"?>')
    assert "var(--" not in standalone_svg
    assert "doto-progress" not in standalone_svg
    root = ET.fromstring(standalone_svg)
    assert root.attrib["width"] == "760"
    assert int(root.attrib["height"]) > 40


def test_html_render_mode_svg_and_classic_fallback(tmp_path: Path) -> None:
    src = tmp_path / "src"
    out_svg = tmp_path / "out_svg"
    out_classic = tmp_path / "out_classic"
    src.mkdir()
    (src / "conf.py").write_text(
        "\n".join(
            [
                "project = 'DotoSvgHtml'",
                "extensions = ['doxtr_doto']",
                "doto_auto_archive = False",
                "doto_sync_on_build = False",
                "doto_auto_create_json = False",
            ]
        ),
        encoding="utf-8",
    )
    (src / "index.rst").write_text(
        "\n".join(
            [
                "Tasks",
                "=====",
                "",
                ".. doto:: Default SVG task",
                "   :id: TASK-SVG-1",
                "   :priority: high",
                "   :status: open",
                "   :progress: 40",
                "",
                "   Rich reST body paragraph.",
                "",
                ".. doto:: Classic HTML task",
                "   :id: TASK-CLS-1",
                "   :priority: low",
                "   :render-mode: classic",
                "",
            ]
        ),
        encoding="utf-8",
    )

    Sphinx(str(src), str(src), str(out_svg), str(tmp_path / "dt1"), buildername="html").build()
    html = (out_svg / "index.html").read_text(encoding="utf-8")
    assert "doto-svg" in html
    assert 'class="doto-card-svg"' in html
    assert "Rich reST body paragraph." in html
    # Classic override emitted template markup without doto-card-svg inside TASK-CLS-1
    assert 'id="TASK-CLS-1"' in html

    (src / "conf.py").write_text(
        (src / "conf.py").read_text(encoding="utf-8") + "\ndoto_render_mode = 'classic'\n",
        encoding="utf-8",
    )
    Sphinx(str(src), str(src), str(out_classic), str(tmp_path / "dt2"), buildername="html").build()
    classic_html = (out_classic / "index.html").read_text(encoding="utf-8")
    assert 'class="doto-card-svg"' not in classic_html


def test_confluence_svg_format_exports_svg_task_and_chart(tmp_path: Path) -> None:
    src = tmp_path / "src"
    out = tmp_path / "out"
    src.mkdir()
    (src / "conf.py").write_text(
        "\n".join(
            [
                "project = 'DotoConfluenceSvg'",
                "extensions = ['sphinxcontrib.confluencebuilder', 'doxtr_doto']",
                "doto_auto_archive = False",
                "doto_sync_on_build = False",
                "doto_auto_create_json = False",
                "doto_confluence_format = 'svg'",
                "confluence_page_generation_notice = False",
                "confluence_adv_restricted = ['ext-sphinxcontrib.mermaid']",
            ]
        ),
        encoding="utf-8",
    )
    (src / "index.rst").write_text(
        "\n".join(
            [
                "Tasks",
                "=====",
                "",
                ".. doto:: Vector Confluence Card",
                "   :id: CONF-SVG-1",
                "   :priority: critical",
                "   :status: in-progress",
                "   :assignee: alice",
                "   :progress: 80",
                "",
                "   Confluence body note.",
                "",
                ".. doto-summary::",
                "   :group-by: status",
                "   :show-chart: true",
                "",
            ]
        ),
        encoding="utf-8",
    )

    Sphinx(str(src), str(src), str(out), str(tmp_path / "dt"), buildername="confluence").build()
    conf_xml = (out / "index.conf").read_text(encoding="utf-8")
    assert ".svg" in conf_xml
    assert "Confluence body note." in conf_xml
    svg_files = list((out / "_doto_svg").glob("*.svg"))
    # One card SVG + one summary bar SVG
    assert len(svg_files) >= 2
    for svg_path in svg_files:
        text = svg_path.read_text(encoding="utf-8")
        assert text.startswith("<?xml")
        assert "var(--" not in text
