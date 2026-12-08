"""Tests for doto HTML light/dark CSS theming, explicit toggles, and WCAG AA contrast."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

_THEME_HTML_DIR = Path(__file__).resolve().parent.parent / "src" / "doxtr_doto" / "themes" / "html"
_DOTO_CSS_PATH = _THEME_HTML_DIR / "doto.css"
_DOTO_MINIMAL_CSS_PATH = _THEME_HTML_DIR / "doto-minimal.css"

_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
_HEX_RE = re.compile(r"#[0-9A-Fa-f]{3,8}\b")
_VAR_DECL_RE = re.compile(r"(--doto-[a-z0-9-]+)\s*:\s*([^;]+);")
_DD_DECL_RE = re.compile(r"(--dd-[a-z0-9-]+)\s*:\s*([^;]+);")


def _strip_comments(css: str) -> str:
    return _COMMENT_RE.sub("", css)


def _relative_luminance(hex_color: str) -> float:
    clean = hex_color.lstrip("#")
    if len(clean) == 3:
        clean = "".join(ch * 2 for ch in clean)
    r, g, b = (int(clean[i : i + 2], 16) / 255.0 for i in (0, 2, 4))
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in (r, g, b)]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast_ratio(color_a: str, color_b: str) -> float:
    lum_a = _relative_luminance(color_a)
    lum_b = _relative_luminance(color_b)
    lighter = max(lum_a, lum_b)
    darker = min(lum_a, lum_b)
    return (lighter + 0.05) / (darker + 0.05)


def _extract_block(css: str, header_prefix: str) -> str:
    """Return the declaration block body for the first rule matching *header_prefix*."""
    idx = css.find(header_prefix)
    assert idx != -1, f"Missing CSS block starting with {header_prefix!r}"
    brace_start = css.find("{", idx)
    assert brace_start != -1
    depth = 0
    for pos in range(brace_start, len(css)):
        ch = css[pos]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return css[brace_start + 1 : pos]
    raise AssertionError(f"Unclosed CSS block for {header_prefix!r}")


def _extract_fallback_hexes(block: str) -> dict[str, str]:
    """Extract the standalone fallback hex color for each ``--doto-*`` token."""
    out: dict[str, str] = {}
    for name, value in _VAR_DECL_RE.findall(block):
        matches = _HEX_RE.findall(value)
        if matches:
            out[name] = matches[-1]
    return out


class TestDotoCssTokensAndSelectors:
    """Verify doto.css and doto-minimal.css support Doxtr tokens and explicit schemes."""

    @pytest.mark.parametrize("css_path", [_DOTO_CSS_PATH, _DOTO_MINIMAL_CSS_PATH])
    def test_explicit_dark_and_light_selectors_present(self, css_path: Path) -> None:
        css = css_path.read_text(encoding="utf-8")
        assert 'html[data-color-scheme="dark"]' in css
        assert 'html[data-color-scheme="light"]' in css
        assert 'html:has(> head > meta[name="color-scheme"][content="dark"])' in css
        assert 'html:has(> head > meta[name="color-scheme"][content="light"])' in css
        assert ':where(:not([data-color-scheme="light"])' in css
        assert "in oklch" not in css.lower()

    def test_doto_css_uses_doxtr_semantic_tokens_and_preserves_vars(self) -> None:
        css = _DOTO_CSS_PATH.read_text(encoding="utf-8")
        for token in (
            "--dd-surface-alt",
            "--dd-surface",
            "--dd-bg",
            "--dd-text",
            "--dd-text-muted",
            "--dd-border",
            "--dd-on-primary",
            "--dd-tint-danger",
            "--dd-tint-info",
            "--dd-primary",
            "--dd-warning",
            "--dd-danger",
            "--dd-success",
            "--dd-info",
        ):
            assert token in css, f"Expected {token} in doto.css"

        # Preserve downstream override hooks tested elsewhere
        assert "--doto-progress-track" in css
        assert "--doto-progress-fill" in css
        assert "--doto-visible-tasks" in css

    def test_minimal_css_uses_doxtr_semantic_tokens_and_preserves_vars(self) -> None:
        css = _DOTO_MINIMAL_CSS_PATH.read_text(encoding="utf-8")
        for token in ("--dd-text", "--dd-border", "--dd-text-muted", "--dd-danger"):
            assert token in css, f"Expected {token} in doto-minimal.css"
        assert "--doto-visible-tasks" in css

    @pytest.mark.parametrize(
        ("css_path", "split_marker"),
        [
            (_DOTO_CSS_PATH, "/* Base task container */"),
            (_DOTO_MINIMAL_CSS_PATH, "/* Base task */"),
        ],
    )
    def test_component_rules_contain_no_hardcoded_hex_colors(
        self, css_path: Path, split_marker: str
    ) -> None:
        css = css_path.read_text(encoding="utf-8")
        assert split_marker in css
        _, component_section = css.split(split_marker, maxsplit=1)
        clean_components = _strip_comments(component_section)
        leftover_hexes = _HEX_RE.findall(clean_components)
        assert not leftover_hexes, (
            f"Hardcoded hex literals found in component rules of {css_path.name}: {leftover_hexes}"
        )

    def test_doto_css_standalone_light_and_dark_fallbacks_meet_wcag_aa(self) -> None:
        css = _DOTO_CSS_PATH.read_text(encoding="utf-8")
        light_block = _extract_block(css, ":root {")
        dark_block = _extract_block(css, 'html[data-color-scheme="dark"]')
        explicit_light_block = _extract_block(css, 'html[data-color-scheme="light"]')

        light_tokens = _extract_fallback_hexes(light_block)
        dark_tokens = _extract_fallback_hexes(dark_block)
        explicit_light_tokens = _extract_fallback_hexes(explicit_light_block)

        # Explicit light block must mirror :root standalone fallbacks so toggling light on dark OS works
        assert explicit_light_tokens == light_tokens

        for mode, t in (("light", light_tokens), ("dark", dark_tokens)):
            pairs = [
                ("header/title (text on surface-alt)", t["--doto-text"], t["--doto-surface-alt"]),
                ("body/card (text on surface)", t["--doto-text"], t["--doto-surface"]),
                ("kanban/cal/email (text on bg)", t["--doto-text"], t["--doto-bg"]),
                ("meta (muted on surface)", t["--doto-text-muted"], t["--doto-surface"]),
                ("id chip (chip-text on chip-bg)", t["--doto-chip-text"], t["--doto-chip-bg"]),
                ("tag chip (chip-text on tag-bg)", t["--doto-chip-text"], t["--doto-tag-bg"]),
                ("ref (link on accent-bg)", t["--doto-link"], t["--doto-accent-bg"]),
                (
                    "broken-ref (critical on surface)",
                    t["--doto-priority-critical"],
                    t["--doto-surface"],
                ),
                ("overdue (text on overdue-bg)", t["--doto-text"], t["--doto-overdue-bg"]),
                ("priority-low badge", t["--doto-badge-fg"], t["--doto-priority-low"]),
                ("priority-medium badge", t["--doto-badge-fg"], t["--doto-priority-medium"]),
                ("priority-high badge", t["--doto-badge-fg"], t["--doto-priority-high"]),
                ("priority-critical badge", t["--doto-badge-fg"], t["--doto-priority-critical"]),
                ("status-open badge", t["--doto-badge-fg"], t["--doto-status-open"]),
                (
                    "status-in-progress badge",
                    t["--doto-status-in-progress-fg"],
                    t["--doto-status-in-progress"],
                ),
                ("status-blocked badge", t["--doto-badge-fg"], t["--doto-status-blocked"]),
                ("status-done badge", t["--doto-badge-fg"], t["--doto-status-done"]),
            ]
            for label, fg, bg in pairs:
                ratio = _contrast_ratio(fg, bg)
                assert ratio >= 4.5, f"Standalone {mode} {label}: {fg} on {bg} = {ratio:.2f} < 4.5"

    def test_minimal_css_standalone_light_and_dark_fallbacks_meet_wcag_aa(self) -> None:
        css = _DOTO_MINIMAL_CSS_PATH.read_text(encoding="utf-8")
        light_block = _extract_block(css, ":root {")
        dark_block = _extract_block(css, 'html[data-color-scheme="dark"]')
        explicit_light_block = _extract_block(css, 'html[data-color-scheme="light"]')

        light_tokens = _extract_fallback_hexes(light_block)
        dark_tokens = _extract_fallback_hexes(dark_block)
        assert _extract_fallback_hexes(explicit_light_block) == light_tokens

        for mode, bg, t in (
            ("light", "#ffffff", light_tokens),
            ("dark", "#1a202c", dark_tokens),
        ):
            for key in ("--doto-text-color", "--doto-muted-color", "--doto-danger-color"):
                ratio = _contrast_ratio(t[key], bg)
                assert ratio >= 4.5, (
                    f"Minimal standalone {mode} {key} ({t[key]}) on {bg} = {ratio:.2f} < 4.5"
                )


def _build_doto_site(tmp_path: Path, name: str, conf_text: str) -> Path:
    from sphinx.application import Sphinx

    src = tmp_path / f"{name}_src"
    out = tmp_path / f"{name}_out"
    dt = tmp_path / f"{name}_dt"
    src.mkdir(parents=True)
    (src / "conf.py").write_text(conf_text, encoding="utf-8")
    (src / "index.rst").write_text(
        """
Doto Theme Test
===============

See :doto:`TASK-1`.

.. doto:: Implement dark mode card
   :id: TASK-1
   :assignee: alice
   :priority: critical
   :status: in-progress
   :due: 2099-08-15
   :tags: theme, accessibility
   :progress: 60

   Body content inside task box.

.. doto:: Overdue task
   :id: TASK-2
   :priority: high
   :status: open
   :due: 2000-01-01

   Overdue task body.

.. doto-list::
   :format: list

.. doto-list::
   :format: table

.. doto-list::
   :format: cards

.. doto-list::
   :format: kanban

.. doto-list::
   :format: calendar

.. doto-list::
   :format: email

.. doto-summary::
   :group-by: status
   :show-chart: true
   :chart-type: bar
""",
        encoding="utf-8",
    )

    app = Sphinx(
        srcdir=str(src),
        confdir=str(src),
        outdir=str(out),
        doctreedir=str(dt),
        buildername="html",
        freshenv=True,
    )
    app.build()
    return out


class TestDoxtrHtmlThemeIntegration:
    """End-to-end integration tests with doxtr-html-layout-* packages (optional in CI)."""

    @pytest.mark.parametrize(
        ("brand_name", "required_module", "conf_text"),
        [
            (
                "aubergine",
                "doxtr_theme_aubergine",
                (
                    'project = "Doto Aubergine"\n'
                    'extensions = ["doxtr_theme_aubergine", "doxtr_doto"]\n'
                    "doto_sync_on_build = False\n"
                    "doto_auto_create_json = False\n"
                ),
            ),
            (
                "core",
                "doxtr_html_layout_core",
                (
                    'project = "Doto Core"\n'
                    'extensions = ["doxtr_html_layout_core", "doxtr_doto"]\n'
                    'html_theme = "doxtr_core"\n'
                    "doto_sync_on_build = False\n"
                    "doto_auto_create_json = False\n"
                ),
            ),
            (
                "solarized",
                "doxtr_theme_solarized",
                (
                    'project = "Doto Solarized"\n'
                    'extensions = ["doxtr_theme_solarized", "doxtr_doto"]\n'
                    "doto_sync_on_build = False\n"
                    "doto_auto_create_json = False\n"
                ),
            ),
            (
                "grid",
                "doxtr_theme_grid",
                (
                    'project = "Doto Grid"\n'
                    'extensions = ["doxtr_theme_grid", "doxtr_doto"]\n'
                    "doto_sync_on_build = False\n"
                    "doto_auto_create_json = False\n"
                ),
            ),
        ],
    )
    def test_doto_renders_with_doxtr_themes_and_meets_wcag_aa(
        self,
        tmp_path: Path,
        brand_name: str,
        required_module: str,
        conf_text: str,
    ) -> None:
        pytest.importorskip("doxtr_html_layout_core")
        pytest.importorskip(required_module)

        out = _build_doto_site(tmp_path, brand_name, conf_text)
        index_html = (out / "index.html").read_text(encoding="utf-8")
        tokens_css = (out / "_static" / "doxtr-tokens.css").read_text(encoding="utf-8")
        doto_css = (out / "_static" / "doto.css").read_text(encoding="utf-8")

        assert "doxtr-tokens.css" in index_html
        assert "doto.css" in index_html
        assert index_html.index("doxtr-tokens.css") < index_html.index("doto.css")
        assert 'html[data-color-scheme="dark"]' in doto_css
        assert "--dd-surface-alt" in doto_css

        for view_class in (
            "doto-header",
            "doto-task-list",
            "doto-table",
            "doto-card",
            "doto-kanban",
            "doto-calendar",
            "doto-email",
            "doto-summary",
            "doto-chart",
            "doto-ref",
        ):
            assert view_class in index_html

        root_match = re.search(r":root\s*\{(.*?)\}", tokens_css, re.DOTALL)
        dark_match = re.search(
            r"@media\s*\(prefers-color-scheme:\s*dark\)\s*\{\s*:root\s*\{(.*?)\}",
            tokens_css,
            re.DOTALL,
        )
        assert root_match is not None and dark_match is not None

        for mode, block in (("light", root_match.group(1)), ("dark", dark_match.group(1))):
            v = {k.strip(): val.strip() for k, val in _DD_DECL_RE.findall(block)}
            checks = [
                ("header/title (text on surface-alt)", v["--dd-text"], v["--dd-surface-alt"]),
                ("body/card (text on surface)", v["--dd-text"], v["--dd-surface"]),
                ("kanban/cal/email (text on bg)", v["--dd-text"], v["--dd-bg"]),
                ("meta (muted on surface)", v["--dd-text-muted"], v["--dd-surface"]),
                ("tag chip (muted on surface-alt)", v["--dd-text-muted"], v["--dd-surface-alt"]),
                ("ref (link on tint-info)", v["--dd-link"], v["--dd-tint-info"]),
                ("broken-ref (danger on surface)", v["--dd-danger"], v["--dd-surface"]),
                ("overdue (text on tint-danger)", v["--dd-text"], v["--dd-tint-danger"]),
                ("overdue-due (danger on surface)", v["--dd-danger"], v["--dd-surface"]),
                ("priority-low badge", v["--dd-on-primary"], v["--dd-text-muted"]),
                ("priority-medium badge", v["--dd-on-primary"], v["--dd-primary"]),
                ("priority-high badge", v["--dd-on-primary"], v["--dd-warning"]),
                ("priority-critical badge", v["--dd-on-primary"], v["--dd-danger"]),
                ("status-open badge", v["--dd-on-primary"], v["--dd-success"]),
                ("status-in-progress badge", v["--dd-on-primary"], v["--dd-info"]),
                ("status-blocked badge", v["--dd-on-primary"], v["--dd-danger"]),
                ("status-done badge", v["--dd-on-primary"], v["--dd-text-muted"]),
            ]
            for label, fg, bg in checks:
                ratio = _contrast_ratio(fg, bg)
                assert ratio >= 4.5, (
                    f"{brand_name} {mode} {label}: {fg} on {bg} = {ratio:.2f} < 4.5"
                )

    def test_doto_minimal_theme_with_aubergine(self, tmp_path: Path) -> None:
        pytest.importorskip("doxtr_html_layout_core")
        pytest.importorskip("doxtr_theme_aubergine")

        out = _build_doto_site(
            tmp_path,
            "aubergine_minimal",
            (
                'project = "Doto Aubergine Minimal"\n'
                'extensions = ["doxtr_theme_aubergine", "doxtr_doto"]\n'
                'doto_html_theme = "minimal"\n'
                "doto_sync_on_build = False\n"
                "doto_auto_create_json = False\n"
            ),
        )
        index_html = (out / "index.html").read_text(encoding="utf-8")
        minimal_css = (out / "_static" / "doto-minimal.css").read_text(encoding="utf-8")

        assert "doto-minimal.css" in index_html
        assert index_html.index("doxtr-tokens.css") < index_html.index("doto-minimal.css")
        assert 'html[data-color-scheme="dark"]' in minimal_css
        assert "--dd-text" in minimal_css
