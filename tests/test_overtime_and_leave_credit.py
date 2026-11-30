"""Tests for sick/holiday worked-time crediting and initial overtime balance."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from doxtr_doto.cli.global_state import GlobalState, GlobalStateStore, LeaveEntry
from doxtr_doto.cli.main import cli
from doxtr_doto.cli.tui.data import live_counters
from doxtr_doto.cli.tui.time_mgmt import (
    BreaksConfigScreen,
    WorkStatsScreen,
    build_week_day_distribution,
    format_overtime_compensation_field,
    parse_overtime_compensation_field,
)
from doxtr_doto.cli.tui.widgets import TimeView, WorkTimeSummary, workweek_net_seconds
from doxtr_doto.date_utils import format_signed_work_length, parse_signed_work_length
from doxtr_doto.work_report import (
    LeaveSpec,
    compute_overtime,
    compute_period,
    compute_total_overtime_balance,
)


def _ts(day_str: str, h: int, m: int = 0) -> str:
    return f"{day_str}T{h:02d}:{m:02d}:00+00:00"


class TestSignedOvertimeParsing:
    def test_parse_positive_negative_zero(self) -> None:
        assert parse_signed_work_length("+93.8h") == 5628
        assert parse_signed_work_length("-4.5h") == -270
        assert parse_signed_work_length("+93h48m") == 5628
        assert parse_signed_work_length("-4h30m") == -270
        assert parse_signed_work_length("0") == 0
        assert parse_signed_work_length("0h") == 0
        assert parse_signed_work_length("-0h") == 0
        assert parse_signed_work_length("") is None
        assert parse_signed_work_length(None) is None

    def test_roundtrip_formatting(self) -> None:
        assert format_signed_work_length(5628) == "+93h48m"
        assert format_signed_work_length(-270) == "-4h30m"
        assert format_signed_work_length(0) == "0h"
        assert parse_signed_work_length(format_signed_work_length(5628)) == 5628
        assert parse_signed_work_length(format_signed_work_length(-270)) == -270

    def test_rejects_bool(self) -> None:
        with pytest.raises(TypeError):
            parse_signed_work_length(True)  # type: ignore[arg-type]


class TestLeaveCreditAndFourWeekScenario:
    def test_four_week_vacation_sick_and_overtime_example(self) -> None:
        """8h/day, 4 weeks expected 160h: 1w vac + 1w sick + 2w @ 42h/w = 164h worked, +4h OT."""
        start = date(2026, 3, 2)  # Monday
        end = date(2026, 3, 29)  # Sunday (4 full weeks)
        worklogs = []
        # Week 3 (Mar 16-20) and Week 4 (Mar 23-27): 42h/week = 8h24m/day
        for week_start in (date(2026, 3, 16), date(2026, 3, 23)):
            for offset in range(5):
                d = week_start.fromordinal(week_start.toordinal() + offset)
                worklogs.append(
                    {
                        "started_at": _ts(d.isoformat(), 8, 0),
                        "stopped_at": _ts(d.isoformat(), 16, 24),
                    }
                )
        leave = [
            LeaveSpec(day=date.fromordinal(date(2026, 3, 2).toordinal() + i), kind="holiday")
            for i in range(5)
        ] + [
            LeaveSpec(day=date.fromordinal(date(2026, 3, 9).toordinal() + i), kind="sick")
            for i in range(5)
        ]
        now = datetime(2026, 3, 29, 18, 0, tzinfo=timezone.utc)
        period = compute_period(worklogs, start, end, [], now)
        overtime = compute_overtime(
            period,
            start,
            end,
            day_length_minutes=8 * 60,
            week_length_minutes=40 * 60,
            workweek_days=[0, 1, 2, 3, 4],
            leave=leave,
        )
        assert overtime.expected_seconds == 160 * 3600
        assert overtime.worked_seconds == 84 * 3600
        assert overtime.leave_credit_seconds == 80 * 3600
        assert overtime.total_worked_seconds == 164 * 3600
        assert overtime.overtime_seconds == 4 * 3600
        assert overtime.holiday_days_taken == 5.0
        assert overtime.sick_days_taken == 5.0

    def test_total_overtime_balance_with_initial_compensation(self) -> None:
        start = date(2026, 3, 2)
        worklogs = [
            {"started_at": _ts(d, 8, 0), "stopped_at": _ts(d, 16, 24)}
            for d in (
                "2026-03-16",
                "2026-03-17",
                "2026-03-18",
                "2026-03-19",
                "2026-03-20",
                "2026-03-23",
                "2026-03-24",
                "2026-03-25",
                "2026-03-26",
                "2026-03-27",
            )
        ]
        leave = [
            LeaveSpec(day=date.fromordinal(start.toordinal() + i), kind="holiday") for i in range(5)
        ] + [
            LeaveSpec(day=date.fromordinal(date(2026, 3, 9).toordinal() + i), kind="sick")
            for i in range(5)
        ]
        now = datetime(2026, 3, 29, 18, 0, tzinfo=timezone.utc)
        bal = compute_total_overtime_balance(
            worklogs,
            [],
            now,
            day_length_minutes=480,
            week_length_minutes=2400,
            workweek_days=[0, 1, 2, 3, 4],
            leave=leave,
            overtime_compensation_minutes=5628,  # +93.8h
        )
        assert bal.overtime_seconds == 4 * 3600
        assert bal.compensation_seconds == 5628 * 60
        assert bal.balance_seconds == 4 * 3600 + 5628 * 60

    def test_empty_logs_undertime_balance(self) -> None:
        now = datetime(2026, 3, 29, 18, 0, tzinfo=timezone.utc)
        bal = compute_total_overtime_balance(
            [],
            [],
            now,
            day_length_minutes=480,
            week_length_minutes=None,
            workweek_days=[0, 1, 2, 3, 4],
            leave=[],
            overtime_compensation_minutes=-270,  # -4.5h
        )
        assert bal.balance_seconds == -270 * 60

    def test_tui_counters_widgets_and_charts_credit_sick_and_holiday(self, tmp_path: Path) -> None:
        cfg_path = tmp_path / "global.json"
        store = GlobalStateStore(cfg_path)
        state = GlobalState(
            day_length_minutes=480,
            week_length_minutes=2400,
            workweek_days=[0, 1, 2, 3, 4],
            overtime_compensation_minutes=5628,
            leave_days=[
                LeaveEntry(date="2026-06-01", kind="holiday", fraction=1.0, note="Alps"),
                LeaveEntry(date="2026-06-02", kind="sick", fraction=1.0, note="Flu"),
            ],
        )
        store.save(state)
        loaded = store.load()
        assert loaded.overtime_compensation_minutes == 5628

        ctx = SimpleNamespace(global_store=store, store=None)
        sick_now = datetime(2026, 6, 2, 12, 0, tzinfo=timezone.utc)
        today_secs, running, sess_secs, focus_secs = live_counters(ctx, now=sick_now)
        assert today_secs == 8 * 3600
        assert not running and sess_secs == 0 and focus_secs == 0

        ww_net = workweek_net_seconds(
            [],
            [],
            sick_now,
            [0, 1, 2, 3, 4],
            leave=loaded.leave_days,
            day_length_minutes=480,
            week_length_minutes=2400,
        )
        assert ww_net == 16 * 3600

        summary = WorkTimeSummary.summary_data(
            [],
            [],
            sick_now,
            leave=loaded.leave_days,
            day_length_minutes=480,
            week_length_minutes=2400,
            workweek_days=[0, 1, 2, 3, 4],
        )
        assert dict(summary)["This week"][2] == 16 * 3600

        dist = dict(
            build_week_day_distribution(
                [],
                sick_now.date(),
                [],
                sick_now,
                leave=loaded.leave_days,
                day_length_minutes=480,
                week_length_minutes=2400,
                workweek_days=[0, 1, 2, 3, 4],
            )
        )
        assert dist["Mon"] == 8 * 3600
        assert dist["Tue"] == 8 * 3600
        assert dist["Wed"] == 0

        day_markup = TimeView.format_day(
            date(2026, 6, 2),
            [],
            SimpleNamespace(gross_seconds=0, recorded_break_seconds=0, net_seconds=0),
            False,
            [("sick", 1.0, "Flu")],
            leave_credit_seconds=8 * 3600,
        )
        assert "Net 8h00m00s" in day_markup

        stats_markup = WorkStatsScreen.format_stats(
            "week",
            0,
            0,
            16 * 3600,
            [("Mon", 8 * 3600), ("Tue", 8 * 3600)],
            overtime_seconds=0,
            expected_seconds=16 * 3600,
            compensation_seconds=5628 * 60,
            balance_seconds=5628 * 60,
        )
        assert "Balance +93h48m00s" in stats_markup

        assert parse_overtime_compensation_field("+93.8h") == 5628
        assert format_overtime_compensation_field(-270) == "-4h30m"
        assert BreaksConfigScreen([], [0, 1, 2, 3, 4], overtime_compensation_minutes=-270)


class TestCliConfigAndReportOvertimeCompensation:
    def test_config_and_report_overtime_compensation(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store_path = tmp_path / "repo" / ".doto" / "tasks.json"
        store_path.parent.mkdir(parents=True)
        store_path.write_text(
            json.dumps({"version": 5, "updated": "2024-01-01T00:00:00", "tasks": {}, "series": {}})
        )
        monkeypatch.delenv("DOTO_CONFIG", raising=False)
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
        monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")

        runner = CliRunner()
        res = runner.invoke(
            cli,
            [
                "--json",
                str(store_path),
                "config",
                "--set-overtime-compensation",
                "+93.8h",
            ],
        )
        assert res.exit_code == 0, res.output
        assert "+93h48m" in res.output

        cfg = runner.invoke(cli, ["--json", str(store_path), "config", "--format", "json"])
        assert cfg.exit_code == 0
        payload = json.loads(cfg.output)
        assert payload["work"]["overtime_compensation_minutes"] == 5628
        assert payload["work"]["overtime_compensation"] == "+93h48m"

        rep_json = runner.invoke(
            cli, ["--json", str(store_path), "report", "-p", "week", "--on", "2026-06-02", "--json"]
        )
        assert rep_json.exit_code == 0
        rep_payload = json.loads(rep_json.output)
        assert rep_payload["overtime"]["overtime_compensation_minutes"] == 5628
        assert rep_payload["overtime"]["overtime_compensation_seconds"] == 5628 * 60
        assert rep_payload["overtime"]["total_worked_seconds"] == 0

        rep_txt = runner.invoke(
            cli, ["--json", str(store_path), "report", "-p", "day", "--on", "2026-06-02"]
        )
        assert rep_txt.exit_code == 0
        assert "Initial balance: +93h48m00s" in rep_txt.output
