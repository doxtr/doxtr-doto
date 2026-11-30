"""Tests for doto Sphinx output under ``sphinxcontrib-confluencebuilder``."""

from __future__ import annotations

import json
from pathlib import Path

from sphinx.application import Sphinx


def test_confluence_builder_renders_all_doto_nodes(tmp_path: Path) -> None:
    srcdir = tmp_path / "src"
    outdir = tmp_path / "out"
    doctreedir = tmp_path / "doctrees"
    srcdir.mkdir()
    (srcdir / ".doto").mkdir()
    (srcdir / ".doto" / "tasks.json").write_text(
        json.dumps(
            {
                "version": 5,
                "updated": "2026-06-01T00:00:00",
                "tasks": {
                    "OLD-1": {
                        "title": "Archived cleanup",
                        "priority": "low",
                        "status": "done",
                        "assignee": "alice",
                        "archived": True,
                        "archived_on": "2026-05-01T10:00:00",
                        "page_title": "Home",
                        "docname": "index",
                        "tags": [],
                        "depends_on": [],
                        "body": "Old task body",
                    }
                },
                "series": {},
            }
        ),
        encoding="utf-8",
    )

    (srcdir / "conf.py").write_text(
        "\n".join(
            [
                "project = 'ConfluenceTest'",
                "extensions = ['sphinxcontrib.confluencebuilder', 'doxtr_doto']",
                "doto_json_file = '.doto/tasks.json'",
                "doto_bidirectional_sync = False",
                "confluence_page_generation_notice = False",
                "confluence_adv_restricted = ['ext-sphinxcontrib.mermaid']",
            ]
        ),
        encoding="utf-8",
    )
    (srcdir / "index.rst").write_text(
        "\n".join(
            [
                "Tasks",
                "=====",
                "",
                "Reference :doto:`TASK-1` in prose.",
                "",
                ".. doto:: Write Confluence support",
                "   :id: TASK-1",
                "   :priority: high",
                "   :status: in-progress",
                "   :assignee: bob",
                "   :due: 2026-06-15",
                "   :tags: docs, confluence",
                "",
                "   Implement ``DotoConfluenceTransform``.",
                "",
                ".. doto-list::",
                "   :format: table",
                "",
                ".. doto-summary::",
                "   :group-by: status, priority",
                "",
                ".. doto-archive::",
                "",
            ]
        ),
        encoding="utf-8",
    )

    app = Sphinx(
        srcdir=str(srcdir),
        confdir=str(srcdir),
        outdir=str(outdir),
        doctreedir=str(doctreedir),
        buildername="confluence",
    )
    app.build()

    index_conf = (outdir / "index.conf").read_text(encoding="utf-8")
    assert 'ac:name="panel"' in index_conf
    assert "[TASK-1] Write Confluence support" in index_conf
    assert "Implement" in index_conf
    assert 'ac:name="status"' in index_conf
    assert "IN-PROGRESS" in index_conf
    assert "Task Summary (1 total)" in index_conf
    assert 'ac:name="expand"' in index_conf
    assert "Archived cleanup" in index_conf
