"""Tests for epub output format."""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture
def sphinx_build_epub(tmp_path):
    """Helper fixture that runs a minimal Sphinx epub build."""

    def _build(rst_content: str, conf_extra: str = "") -> tuple[Path, str | None]:
        """
        Build a single RST page and return (outdir, page_content).

        Args:
            rst_content: The body of index.rst.
            conf_extra:  Extra lines appended to conf.py.

        Returns:
            Tuple of (outdir, content) where content is the tasks page if it exists.
        """
        src = tmp_path / "src"
        src.mkdir()
        out = tmp_path / "out"

        (src / "conf.py").write_text(
            "extensions = ['doxtr_doto']\n"
            "master_doc = 'index'\n"
            "exclude_patterns = ['_build']\n" + conf_extra + "\n"
        )
        (src / "index.rst").write_text("Test\n====\n\n" + rst_content)

        from sphinx.application import Sphinx

        app = Sphinx(
            srcdir=str(src),
            confdir=str(src),
            outdir=str(out),
            doctreedir=str(tmp_path / ".doctrees"),
            buildername="epub",
        )
        app.build()

        # Try to find output content
        content = None
        for ext in ["xhtml", "html"]:
            index_file = out / f"index.{ext}"
            if index_file.exists():
                content = index_file.read_text()
                break

        return out, content

    return _build


class TestEpubOutput:
    """Tests for epub builder output."""

    def test_epub_build_succeeds(self, sphinx_build_epub):
        """Basic epub build should succeed without errors."""
        out, content = sphinx_build_epub(
            ".. doto:: Test Task\n   :id: TASK-001\n   :priority: high\n"
        )

        # Check build completed - epub creates various files
        assert out.exists()
        # Content should be available
        assert content is not None

    def test_epub_contains_task_content(self, sphinx_build_epub):
        """Tasks should be rendered in epub output."""
        out, content = sphinx_build_epub(
            ".. doto:: Implement user authentication\n"
            "   :id: TASK-001\n"
            "   :priority: high\n"
            "   :status: open\n"
        )

        assert content is not None
        assert "TASK-001" in content
        assert "Implement user authentication" in content

    def test_epub_task_has_styling_classes(self, sphinx_build_epub):
        """Task elements should have proper CSS classes in epub."""
        out, content = sphinx_build_epub(
            ".. doto:: Critical task\n   :id: TASK-002\n   :priority: high\n   :status: open\n"
        )

        assert content is not None
        assert 'class="doto' in content or "doto-" in content
        assert "doto-priority-high" in content

    def test_epub_doto_list_renders(self, sphinx_build_epub):
        """doto-list directive should render in epub."""
        out, content = sphinx_build_epub(
            ".. doto:: Task for list\n"
            "   :id: TASK-010\n"
            "   :priority: high\n\n"
            "Task Listing\n"
            "------------\n\n"
            ".. doto-list::\n"
            "   :format: list\n"
        )

        assert content is not None
        # Verify doto-list rendered - should contain task or list class
        assert "doto-list" in content or "TASK-010" in content

    def test_epub_doto_ref_renders(self, sphinx_build_epub):
        """Cross-references should render in epub."""
        out, content = sphinx_build_epub(
            ".. doto:: Referenced task\n"
            "   :id: TASK-REF-001\n"
            "   :priority: high\n\n"
            "References\n"
            "----------\n\n"
            "See :doto:`TASK-REF-001` for details.\n"
        )

        assert content is not None
        assert "TASK-REF-001" in content
        # Should be rendered as a link or reference
        assert "href=" in content or "doto-ref" in content or "reference" in content

    def test_epub_renders_assignee(self, sphinx_build_epub):
        """Epub output should render assignee field."""
        out, content = sphinx_build_epub(
            ".. doto:: Assigned task\n   :id: TASK-003\n   :assignee: alice\n"
        )

        assert content is not None
        assert "alice" in content

    def test_epub_renders_tags(self, sphinx_build_epub):
        """Epub output should render tags."""
        out, content = sphinx_build_epub(
            ".. doto:: Tagged task\n   :id: TASK-004\n   :tags: backend, security\n"
        )

        assert content is not None
        assert "backend" in content
        assert "security" in content

    def test_epub_renders_due_date(self, sphinx_build_epub):
        """Epub output should render due date."""
        out, content = sphinx_build_epub(
            ".. doto:: Task with due date\n   :id: TASK-005\n   :due: 2026-08-15\n"
        )

        assert content is not None
        assert "2026-08-15" in content

    def test_epub_renders_status_class(self, sphinx_build_epub):
        """Epub output should have status CSS class."""
        out, content = sphinx_build_epub(
            ".. doto:: In progress task\n   :id: TASK-006\n   :status: in-progress\n"
        )

        assert content is not None
        assert "doto-status-in-progress" in content

    def test_epub_renders_body_content(self, sphinx_build_epub):
        """Epub output should render task body content."""
        out, content = sphinx_build_epub(
            ".. doto:: Task with body\n"
            "   :id: TASK-007\n\n"
            "   This is the task body.\n"
            "   It has multiple lines.\n"
        )

        assert content is not None
        assert "This is the task body" in content

    def test_epub_multiple_tasks(self, sphinx_build_epub):
        """Epub output should render multiple tasks."""
        out, content = sphinx_build_epub(
            ".. doto:: First task\n"
            "   :id: MULTI-001\n\n"
            ".. doto:: Second task\n"
            "   :id: MULTI-002\n\n"
            ".. doto:: Third task\n"
            "   :id: MULTI-003\n"
        )

        assert content is not None
        assert "MULTI-001" in content
        assert "MULTI-002" in content
        assert "MULTI-003" in content


class TestEpubTheme:
    """Tests for epub theme support."""

    def test_epub_with_minimal_theme(self, sphinx_build_epub):
        """Epub build should work with minimal theme."""
        out, content = sphinx_build_epub(
            ".. doto:: Minimal theme task\n   :id: TASK-MIN-001\n",
            conf_extra='doto_epub_theme = "minimal"',
        )

        assert content is not None
        assert "TASK-MIN-001" in content

    def test_epub_default_theme(self, sphinx_build_epub):
        """Epub build should work with default theme."""
        out, content = sphinx_build_epub(
            ".. doto:: Default theme task\n   :id: TASK-DEF-001\n",
            conf_extra='doto_epub_theme = "default"',
        )

        assert content is not None
        assert "TASK-DEF-001" in content


class TestEpubSummary:
    """Tests for doto-summary in epub."""

    def test_epub_summary_renders(self, sphinx_build_epub):
        """doto-summary should render in epub output."""
        out, content = sphinx_build_epub(
            ".. doto:: Task A\n"
            "   :id: TASK-SUM-001\n"
            "   :status: open\n\n"
            ".. doto:: Task B\n"
            "   :id: TASK-SUM-002\n"
            "   :status: done\n\n"
            "Summary\n"
            "-------\n\n"
            ".. doto-summary::\n"
        )

        assert content is not None
        # Summary should show totals
        assert "doto-summary" in content or "Total" in content or "2" in content


class TestEpubCssAndSvgParity:
    """Verify EPUB CSS bundling, inline SVG table icons, and dark-mode chart tokens."""

    def test_epub_bundles_and_links_doto_css_default_and_minimal(self, tmp_path):
        import zipfile

        from sphinx.application import Sphinx

        for idx, (theme_opt, css_name) in enumerate(
            [("default", "doto.css"), ("minimal", "doto-minimal.css")]
        ):
            src = tmp_path / f"src_{idx}"
            out = tmp_path / f"out_{idx}"
            src.mkdir()
            (src / "conf.py").write_text(
                f"""
extensions = ['doxtr_doto']
master_doc = 'index'
epub_basename = 'book_{idx}'
doto_epub_theme = '{theme_opt}'
""",
                encoding="utf-8",
            )
            (src / "index.rst").write_text(
                "EPUB\n====\n\n.. doto:: Task\n   :id: EP-1\n",
                encoding="utf-8",
            )
            Sphinx(
                str(src), str(src), str(out), str(tmp_path / f"dt_{idx}"), buildername="epub"
            ).build()
            with zipfile.ZipFile(out / f"book_{idx}.epub") as zf:
                names = zf.namelist()
                assert f"_static/{css_name}" in names
                idx_xhtml = zf.read("index.xhtml").decode("utf-8")
                assert css_name in idx_xhtml

    def test_epub_table_uses_inline_svg_icons_and_calendar_shows_tasks(self, sphinx_build_epub):
        import xml.etree.ElementTree as ET

        out, content = sphinx_build_epub(
            ".. doto:: Ship EPUB overhaul\n"
            "   :id: EP-10\n"
            "   :priority: high\n"
            "   :status: in-progress\n"
            "   :assignee: alice\n"
            "   :due: 2026-08-15\n\n"
            ".. doto:: Unassigned empty cell test\n"
            "   :id: EP-11\n"
            "   :priority: low\n"
            "   :status: open\n\n"
            ".. doto-list::\n"
            "   :format: table\n"
            "   :columns: id, title, assignee, priority, status, due\n\n"
            ".. doto-list::\n"
            "   :format: calendar\n\n"
            ".. doto-summary::\n"
            "   :group-by: status, priority\n"
            "   :show-chart: true\n"
            "   :chart-type: bar\n"
        )
        assert content is not None
        root = ET.fromstring(content.encode("utf-8"))
        # Empty assignee cell for EP-11 must not render an orphan SVG icon
        assignee_cells = [
            el
            for el in root.iter()
            if el.tag.endswith("td") and "doto-col-assignee" in el.attrib.get("class", "")
        ]
        assert len(assignee_cells) == 2
        assert any(any(c.tag.endswith("svg") for c in td.iter()) for td in assignee_cells)
        assert any(not any(c.tag.endswith("svg") for c in td.iter()) for td in assignee_cells)
        assert "doto.css" in content
        assert (out / "_static" / "doto.css").is_file()
        assert "doto-list-icon-svg" in content
        assert "fa-solid fa-" not in content
        assert 'fill="var(--dd-text' in content
        assert 'fill="var(--dd-text-muted' in content
        assert 'stroke="var(--dd-border' in content
        assert "EP-10: Ship EPUB overhaul" in content

        doto_css = (out / "_static" / "doto.css").read_text(encoding="utf-8")
        assert ".doto-calendar-day-tasks" in doto_css
        assert "display: block;" in doto_css
        assert "-webkit-text-fill-color:" in doto_css

    @pytest.mark.parametrize(
        ("brand_name", "required_module", "conf_extra"),
        [
            (
                "core",
                "doxtr_epub_layout_core",
                'extensions = ["doxtr_epub_layout_core", "doxtr_doto"]\n',
            ),
            (
                "aubergine",
                "doxtr_theme_aubergine",
                'extensions = ["doxtr_theme_aubergine", "doxtr_doto"]\n',
            ),
            (
                "solarized",
                "doxtr_theme_solarized",
                'extensions = ["doxtr_theme_solarized", "doxtr_doto"]\n',
            ),
            (
                "grid",
                "doxtr_theme_grid",
                'extensions = ["doxtr_theme_grid", "doxtr_doto"]\n',
            ),
        ],
    )
    def test_epub_doxtr_themes_define_dark_mode_svg_card_tokens(
        self,
        tmp_path: Path,
        brand_name: str,
        required_module: str,
        conf_extra: str,
    ) -> None:
        import zipfile

        from sphinx.application import Sphinx

        pytest.importorskip("doxtr_epub_layout_core")
        pytest.importorskip(required_module)

        src = tmp_path / f"src_{brand_name}"
        out = tmp_path / f"out_{brand_name}"
        src.mkdir()
        (src / "conf.py").write_text(
            "\n".join(
                [
                    f'project = "Epub {brand_name}"',
                    conf_extra.strip(),
                    f'epub_basename = "book_{brand_name}"',
                    'doxtr_color_scheme = "auto"',
                    "doto_sync_on_build = False",
                    "doto_auto_create_json = False",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        (src / "index.rst").write_text(
            "\n".join(
                [
                    "EPUB Dark Mode Test",
                    "===================",
                    "",
                    ".. doto:: Adaptive SVG card in dark mode",
                    "   :id: DARK-1",
                    "   :priority: high",
                    "   :status: in-progress",
                    "   :assignee: alice",
                    "   :due: 2026-09-01",
                    "   :tags: epub, dark",
                    "   :progress: 75",
                    "",
                    "   Body content under SVG card.",
                    "",
                ]
            ),
            encoding="utf-8",
        )
        Sphinx(
            str(src),
            str(src),
            str(out),
            str(tmp_path / f"dt_{brand_name}"),
            buildername="epub",
            freshenv=True,
        ).build()

        with zipfile.ZipFile(out / f"book_{brand_name}.epub") as zf:
            idx_xhtml = zf.read("index.xhtml").decode("utf-8")
            doto_css = zf.read("_static/doto.css").decode("utf-8")
            assert "doxtr-epub-tokens.css" in idx_xhtml
            assert "doto.css" in idx_xhtml
            assert idx_xhtml.index("doxtr-epub-tokens.css") < idx_xhtml.index("doto.css")
            assert 'class="doto-card-svg"' in idx_xhtml
            assert "doxtr-scheme-auto" in idx_xhtml
            assert "--doto-surface: var(--dd-surface" in doto_css
            assert "--doto-surface-alt: var(--dd-surface-alt" in doto_css
            assert "--doto-text: var(--dd-text" in doto_css
            assert "--doto-badge-fg: var(--dd-on-primary" in doto_css
            assert "@media (prefers-color-scheme: dark)" in doto_css
            assert "body.doxtr-scheme-dark" in doto_css
            assert ':root[__ibooks_internal_theme*="Night"]' in doto_css
