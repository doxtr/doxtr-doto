"""Tests for fast keyboard filter & sort key-stream actions (``f`` domain)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from doxtr_doto.cli.tui.app import KEYMAP, DotoApp, ViewPrefsScreen
from doxtr_doto.enums import DueFilter, SortKey, SortOrder


def _write_store(tmp_path: Path) -> Path:
    store_path = tmp_path / ".doto" / "tasks.json"
    store_path.parent.mkdir(parents=True)
    store_path.write_text(
        json.dumps(
            {
                "version": 5,
                "updated": "2026-06-01T12:00:00",
                "tasks": {
                    "T-1": {
                        "title": "Alpha",
                        "priority": "high",
                        "status": "open",
                        "due": "2026-06-01",
                        "tags": ["docs"],
                        "depends_on": [],
                        "body": "",
                        "created": "2026-05-01T10:00:00",
                        "updated": "2026-06-01T10:00:00",
                    },
                    "T-2": {
                        "title": "Beta",
                        "priority": "low",
                        "status": "done",
                        "due": "",
                        "tags": [],
                        "depends_on": [],
                        "body": "",
                        "created": "2026-05-01T10:00:00",
                        "updated": "2026-05-02T10:00:00",
                    },
                },
                "series": {},
            }
        )
    )
    return store_path


def test_keymap_exposes_filter_domain_and_actions() -> None:
    spec = KEYMAP["f"]
    assert spec.label == "Filter"
    from types import SimpleNamespace

    entries = spec.entries_fn(SimpleNamespace())
    keys = {e.key: e.action for e in entries}
    assert keys == {
        "t": "filter_toggle_due_today",
        "w": "filter_toggle_due_week",
        "c": "filter_toggle_hide_completed",
        "d": "filter_toggle_recent_done",
        "x": "filter_toggle_conflicts",
        "p": "filter_cycle_priority",
        "s": "sort_cycle_field",
        "r": "sort_toggle_order",
        "0": "filter_reset_all",
        "f": "view_prefs",
        "/": "filter",
    }
    for action_name in keys.values():
        assert hasattr(DotoApp, f"action_{action_name}")


def test_view_prefs_screen_bindings_include_ctrl_s_and_ctrl_r() -> None:
    keys = {b[0]: b[1] for b in ViewPrefsScreen.BINDINGS}
    assert keys["ctrl+s"] == "apply"
    assert keys["ctrl+r"] == "reset"
    assert keys["escape"] == "cancel"


def test_fast_filter_and_sort_key_sequences_in_tui(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store_path = _write_store(tmp_path)
    monkeypatch.delenv("DOTO_CONFIG", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")

    from doxtr_doto.cli.config import DotoConfig
    from doxtr_doto.cli.global_state import GlobalStateStore
    from doxtr_doto.cli.json_store import JsonTaskStore
    from doxtr_doto.cli.main import DotoContext
    from doxtr_doto.cli.output import OutputFormatter

    ctx = DotoContext(
        config=DotoConfig(source_dir=tmp_path, json_file=store_path),
        store=JsonTaskStore(store_path),
        formatter=OutputFormatter(),
        global_store=GlobalStateStore(),
    )
    app = DotoApp(ctx)

    async def _run() -> None:
        async with app.run_test() as pilot:
            await pilot.press("f", "t")
            await pilot.pause()
            assert app.view_prefs.due_filter is DueFilter.TODAY

            await pilot.press("f", "w")
            await pilot.pause()
            assert app.view_prefs.due_filter is DueFilter.WEEK

            await pilot.press("f", "c")
            await pilot.pause()
            assert app.view_prefs.hide_completed is True

            await pilot.press("f", "x")
            await pilot.pause()
            assert app.view_prefs.conflicts_only is True

            initial_recent = app.view_prefs.recent_done_days
            await pilot.press("f", "d")
            await pilot.pause()
            assert (app.view_prefs.recent_done_days is None) != (initial_recent is None)
            await pilot.press("f", "d")
            await pilot.pause()
            assert (app.view_prefs.recent_done_days is None) == (initial_recent is None)

            await pilot.press("f", "p")
            await pilot.pause()
            assert app.view_prefs.priority_filter == ctx.config.priorities[0]

            await pilot.press("f", "s")
            await pilot.pause()
            assert app.view_prefs.sort_key is SortKey.DUE

            await pilot.press("f", "r")
            await pilot.pause()
            assert app.view_prefs.sort_order is SortOrder.DESC

            # Persisted in global store
            saved = ctx.global_store.load()
            assert saved.tui_sort_key == SortKey.DUE.value
            assert saved.tui_sort_order == SortOrder.DESC.value

            # Reset everything via f 0
            await pilot.press("f", "0")
            await pilot.pause()
            assert app.view_prefs.due_filter is DueFilter.ALL
            assert app.view_prefs.hide_completed is False
            assert app.view_prefs.sort_key is SortKey.NONE
            assert app.view_prefs.sort_order is SortOrder.ASC

    asyncio.run(_run())
