"""Tests for doto PDF/LaTeX and EPUB dark mode theming across Doxtr themes."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

_THEME_EPUB_DIR = Path(__file__).resolve().parent.parent / "src" / "doxtr_doto" / "themes" / "epub"
_HEX_RE = re.compile(r"#[0-9A-Fa-f]{3,8}\b")
_DOTO_HEX_DEF_RE = re.compile(r"\\definecolor\{(doto@[^}]+)\}\{HTML\}\{([0-9A-Fa-f]{6})\}")
_RGB_DEF_RE = re.compile(
    r"\\definecolor\{([^}]+)\}\{rgb\}\{\s*([0-9.]+)\s*,\s*([0-9.]+)\s*,\s*([0-9.]+)\s*\}"
)


def _relative_luminance(hex_color: str) -> float:
    clean = hex_color.lstrip("#")
    r, g, b = (int(clean[i : i + 2], 16) / 255.0 for i in (0, 2, 4))
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in (r, g, b)]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast_ratio(color_a: str, color_b: str) -> float:
    la = _relative_luminance(color_a)
    lb = _relative_luminance(color_b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def _build_latex(tmp_path: Path, name: str, conf_text: str) -> str:
    from sphinx.application import Sphinx

    src = tmp_path / f"{name}_src"
    out = tmp_path / f"{name}_out"
    dt = tmp_path / f"{name}_dt"
    src.mkdir(parents=True)
    (src / "conf.py").write_text(conf_text, encoding="utf-8")
    (src / "index.rst").write_text(
        """
Doto PDF Test
=============

.. doto:: Verify dark background PDF box
   :id: PDF-1
   :assignee: alice
   :priority: critical
   :status: in-progress
   :due: 2000-01-01
   :tags: pdf, wcag

   Task body text in PDF container.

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
        buildername="latex",
        freshenv=True,
    )
    app.build()
    tex_files = list(out.glob("*.tex"))
    assert tex_files, f"No .tex generated for {name}"
    return tex_files[0].read_text(encoding="utf-8")


class TestDoxtrPdfDarkAndBrandTheming:
    """Verify doto LaTeX colors match active brand & light/dark mode with WCAG contrast."""

    @pytest.mark.parametrize("scheme", ["light", "dark"])
    def test_aubergine_pdf_light_and_dark_colors_and_wcag(
        self, tmp_path: Path, scheme: str
    ) -> None:
        pytest.importorskip("doxtr_pdf_layout_core")
        pytest.importorskip("doxtr_theme_aubergine")
        pytest.importorskip("doxtr_pdf_layout_atlas")

        tex = _build_latex(
            tmp_path,
            f"aubergine_{scheme}",
            (
                'project = "DotoAubPdf"\n'
                'extensions = ["doxtr_theme_aubergine", "doxtr_doto"]\n'
                f'doxtr_color_scheme = "{scheme}"\n'
                "doxtr_sync_on_build = False\n"
                "doxtr_auto_create_json = False\n"
            ),
        )
        assert "\\usepackage{doto}" in tex
        assert "% doto semantic palette overrides" in tex
        assert tex.index("\\usepackage{doto}") < tex.index("% doto semantic palette overrides")

        doto_colors = {k: f"#{v.upper()}" for k, v in _DOTO_HEX_DEF_RE.findall(tex)}
        rgb_colors = {
            name: f"#{int(round(float(r) * 255)):02X}{int(round(float(g) * 255)):02X}{int(round(float(b) * 255)):02X}"
            for name, r, g, b in _RGB_DEF_RE.findall(tex)
        }

        if scheme == "light":
            assert doto_colors["doto@bg"] == "#FAF8FC"
            assert doto_colors["doto@titlebg"] == "#5B21B6"
            assert doto_colors["doto@titlefg"] == "#FFFFFF"
        else:
            assert doto_colors["doto@bg"] == "#1A1721"
            assert _relative_luminance(doto_colors["doto@bg"]) < 0.05
            assert doto_colors["doto@titlebg"] == "#C4B5FD"
            assert doto_colors["doto@titlefg"] == "#111015"
            assert doto_colors["doto@text"] == "#F3F1F8"
            assert doto_colors["doto@charttrack"] == "#241F2E"

        for fg_key in (
            "doto@text",
            "doto@label",
            "doto@low",
            "doto@medium",
            "doto@high",
            "doto@critical",
            "doto@open",
            "doto@inprogress",
            "doto@blocked",
            "doto@done",
            "doto@overdue",
        ):
            assert _contrast_ratio(doto_colors[fg_key], doto_colors["doto@bg"]) >= 4.5, (
                f"[{scheme}] {fg_key} on doto@bg"
            )
        assert _contrast_ratio(doto_colors["doto@titlefg"], doto_colors["doto@titlebg"]) >= 4.5

        page_bg = rgb_colors["ddpagebackground"]
        assert _contrast_ratio(doto_colors["doto@chartaccent"], page_bg) >= 4.5
        assert _contrast_ratio(doto_colors["doto@chartfill"], page_bg) >= 4.5

    @pytest.mark.parametrize(
        ("brand_name", "required_ext", "extra_conf"),
        [
            (
                "core",
                "doxtr_pdf_layout_core",
                'extensions = ["doxtr_pdf_layout_core", "doxtr_doto"]\n',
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
    def test_core_and_solarized_dark_pdf_colors_and_wcag(
        self,
        tmp_path: Path,
        brand_name: str,
        required_ext: str,
        extra_conf: str,
    ) -> None:
        pytest.importorskip("doxtr_pdf_layout_core")
        pytest.importorskip(required_ext)

        tex = _build_latex(
            tmp_path,
            f"{brand_name}_dark",
            (
                f'project = "Doto{brand_name.title()}Dark"\n'
                + extra_conf
                + 'doxtr_color_scheme = "dark"\n'
                + "doxtr_sync_on_build = False\n"
                + "doxtr_auto_create_json = False\n"
            ),
        )
        doto_colors = {k: f"#{v.upper()}" for k, v in _DOTO_HEX_DEF_RE.findall(tex)}
        assert _relative_luminance(doto_colors["doto@bg"]) < 0.15
        for fg_key in (
            "doto@text",
            "doto@label",
            "doto@low",
            "doto@medium",
            "doto@high",
            "doto@critical",
            "doto@open",
            "doto@inprogress",
            "doto@blocked",
            "doto@done",
            "doto@overdue",
        ):
            assert _contrast_ratio(doto_colors[fg_key], doto_colors["doto@bg"]) >= 4.5
        assert _contrast_ratio(doto_colors["doto@titlefg"], doto_colors["doto@titlebg"]) >= 4.5


_VAR_DECL_RE = re.compile(r"(--doto-[a-z0-9-]+)\s*:\s*([^;]+);")
_VAR_REF_RE = re.compile(r"var\((--doto-[a-z0-9-]+)")
_CASE_INSENSITIVE_ATTR_RE = re.compile(r"\[\s*[^\]]+\s+i\s*\]")


def _extract_css_block(css: str, marker: str) -> str:
    """Return declaration block content inside the rule matching *marker*."""
    idx = css.find(marker)
    assert idx != -1, f"Missing CSS block matching {marker!r}"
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
    raise AssertionError(f"Unclosed CSS block for {marker!r}")


def _extract_token_hexes(block: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for name, value in _VAR_DECL_RE.findall(block):
        matches = _HEX_RE.findall(value)
        if matches:
            out[name] = matches[-1]
    return out


def _collect_svg_card_css_vars() -> set[str]:
    from doxtr_doto.svg_cards import render_doto_card_svg

    referenced: set[str] = set()
    for priority in ("low", "medium", "high", "critical"):
        for status in ("open", "in-progress", "blocked", "done"):
            for overdue in (False, True):
                svg = render_doto_card_svg(
                    task_id="EPUB-SVG-1",
                    title="Verify SVG card CSS variable coverage",
                    priority=priority,
                    status=status,
                    assignee="alice",
                    assignee_href="https://example.org/alice",
                    due="2026-08-15",
                    tags=["epub", "dark-mode"],
                    progress=50,
                    estimate="1h",
                    raci={"responsible": ["alice"]},
                    is_overdue=overdue,
                    standalone=False,
                    has_body=True,
                )
                referenced.update(_VAR_REF_RE.findall(svg))
    return referenced


class TestDotoEpubCssTokens:
    """Ensure EPUB stylesheets define SVG/component --doto-* tokens cleanly across light/dark."""

    @pytest.mark.parametrize("filename", ["doto.css", "doto-minimal.css"])
    def test_epub_css_tokens_and_ereader_safety(self, filename: str) -> None:
        css = (_THEME_EPUB_DIR / filename).read_text(encoding="utf-8")
        for forbidden in ("light-dark(", "color-mix(", ":has(", ":where(", "in oklch"):
            assert forbidden not in css.lower()
        assert not _CASE_INSENSITIVE_ATTR_RE.search(css)
        assert "--dd-surface" in css
        assert "--dd-text" in css
        assert "--dd-border" in css
        assert "--dd-text-muted" in css

    @pytest.mark.parametrize("filename", ["doto.css", "doto-minimal.css"])
    def test_epub_css_defines_all_svg_card_tokens_in_light_and_dark_blocks(
        self, filename: str
    ) -> None:
        css = (_THEME_EPUB_DIR / filename).read_text(encoding="utf-8")
        referenced = _collect_svg_card_css_vars()
        # --doto-progress-track / -fill are optional override hooks with -default fallbacks
        required_tokens = referenced - {"--doto-progress-track", "--doto-progress-fill"}
        color_tokens = required_tokens - {"--doto-font-family", "--doto-font-mono"}

        light_root = _extract_css_block(css, ":root {")
        dark_media_outer = _extract_css_block(css, "@media (prefers-color-scheme: dark)")
        dark_media = _extract_css_block(dark_media_outer, ":root {")
        explicit_light = _extract_css_block(css, 'html[data-color-scheme="light"]')
        explicit_dark = _extract_css_block(css, 'html[data-color-scheme="dark"]')
        ibooks_light = _extract_css_block(css, ':root[__ibooks_internal_theme*="White"]')
        ibooks_dark = _extract_css_block(css, ':root[__ibooks_internal_theme*="Night"]')

        # Font variables live on :root and cascade everywhere
        root_decls = dict(_VAR_DECL_RE.findall(light_root))
        assert "--doto-font-family" in root_decls
        assert "--doto-font-mono" in root_decls
        assert "var(--dd-font-sans" in root_decls["--doto-font-family"]
        assert "var(--dd-font-mono" in root_decls["--doto-font-mono"]

        # Body-scoped overrides must exist so body.doxtr-scheme-dark / body.dark re-evaluate --dd-*
        assert "body.doxtr-scheme-dark" in css
        assert "body.doxtr-scheme-light" in css
        assert "body.dark" in css

        for block_name, block in (
            ("light :root", light_root),
            ("dark @media", dark_media),
            ("explicit light", explicit_light),
            ("explicit dark", explicit_dark),
            ("Apple Books light", ibooks_light),
            ("Apple Books dark", ibooks_dark),
        ):
            decls = dict(_VAR_DECL_RE.findall(block))
            missing = sorted(color_tokens - decls.keys())
            assert not missing, f"{filename} ({block_name}) missing SVG tokens: {missing}"
            for tok in color_tokens:
                assert "--dd-" in decls[tok], (
                    f"{filename} ({block_name}) {tok} should map to --dd-*: {decls[tok]}"
                )

        # Standalone light and dark fallback hex palettes must differ and pass WCAG AA (>= 4.5:1)
        light_hex = _extract_token_hexes(light_root)
        dark_hex = _extract_token_hexes(dark_media)
        assert light_hex["--doto-surface"] != dark_hex["--doto-surface"]
        assert light_hex["--doto-surface-alt"] != dark_hex["--doto-surface-alt"]
        assert light_hex["--doto-text"] != dark_hex["--doto-text"]

        for mode, t in (("light", light_hex), ("dark", dark_hex)):
            pairs = [
                ("header/title (text on surface-alt)", t["--doto-text"], t["--doto-surface-alt"]),
                ("body/card (text on surface)", t["--doto-text"], t["--doto-surface"]),
                ("meta (muted on surface)", t["--doto-text-muted"], t["--doto-surface"]),
                ("id chip (chip-text on chip-bg)", t["--doto-chip-text"], t["--doto-chip-bg"]),
                ("tag chip (chip-text on tag-bg)", t["--doto-chip-text"], t["--doto-tag-bg"]),
                ("overdue chip", t["--doto-overdue-color"], t["--doto-overdue-bg"]),
                ("priority-low badge", t["--doto-badge-fg"], t["--doto-priority-low"]),
                ("priority-medium badge", t["--doto-badge-fg"], t["--doto-priority-medium"]),
                ("priority-high badge", t["--doto-on-warning"], t["--doto-priority-high"]),
                ("priority-critical badge", t["--doto-on-danger"], t["--doto-priority-critical"]),
            ]
            for label, fg, bg in pairs:
                ratio = _contrast_ratio(fg, bg)
                assert ratio >= 4.5, (
                    f"{filename} standalone {mode} {label}: {fg} on {bg} = {ratio:.2f} < 4.5"
                )
