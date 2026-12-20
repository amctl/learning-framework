from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "compare_exports.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("compare_exports", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _make_export(
    *,
    course_id: str = "java-trees",
    fingerprint: str = "abc123def456",
    t0: datetime,
    last_offset: timedelta = timedelta(0),
    event_count: int = 3,
    event_type_counts: dict[str, int] | None = None,
    xp_total: int = 100,
    passed_challenges_count: int = 1,
    due_reviews_count: int = 1,
    review_badges_count: int = 0,
    review_passed: int = 0,
    review_failed: int = 0,
    log_healthy: bool = True,
) -> dict[str, Any]:
    last_dt = t0 + last_offset
    return {
        "schema_version": "lf-export/v0.2",
        "exported_at": last_dt.isoformat(),
        "course_id": course_id,
        "course_fingerprint": fingerprint,
        "trusted": True,
        "log_healthy": log_healthy,
        "log_issue_codes": [] if log_healthy else ["clock_rollback"],
        "event_count": event_count,
        "event_type_counts": event_type_counts
        or {"challenge_started": 1, "submission_run": 1, "challenge_passed": 1},
        "first_event_at": t0.isoformat(),
        "last_event_at": last_dt.isoformat(),
        "install_to_first_run_seconds": 60.0,
        "first_pass_seconds": 300.0,
        "xp_total": xp_total,
        "passed_challenges_count": passed_challenges_count,
        "total_challenges_count": 4,
        "hint_opened_challenges_count": 0,
        "unlocked_skills_count": 1,
        "due_reviews_count": due_reviews_count,
        "review_badges_count": review_badges_count,
        "review_outcomes": {"passed": review_passed, "failed": review_failed},
    }


def _write_json(path: Path, payload: dict[str, Any]) -> Path:
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_graduation_after_21_days_drops_due_reviews() -> None:
    mod = _load_module()
    t0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)

    base = _make_export(
        t0=t0,
        last_offset=timedelta(0),
        event_count=4,
        event_type_counts={"challenge_passed": 2, "review_passed": 2},
        due_reviews_count=1,
        review_passed=2,
        review_failed=0,
    )
    followup = _make_export(
        t0=t0,
        last_offset=timedelta(days=21),
        event_count=5,
        event_type_counts={"challenge_passed": 2, "review_passed": 3},
        due_reviews_count=0,
        review_passed=3,
        review_failed=0,
    )

    comp = mod.compare_exports(base, followup)
    assert comp.course_fingerprint_match is True
    assert comp.returned_after_baseline is True
    assert comp.elapsed_days == pytest.approx(21.0)
    assert comp.review_passed_delta == 1
    assert comp.review_failed_delta == 0
    assert comp.due_reviews_count_baseline == 1
    assert comp.due_reviews_count_followup == 0
    assert comp.due_reviews_count_delta == -1
    assert comp.new_event_types == {"review_passed": 1}


def test_failed_review_resets_interval_and_adds_badge() -> None:
    mod = _load_module()
    t0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)

    base = _make_export(
        t0=t0,
        last_offset=timedelta(days=7),
        event_count=4,
        event_type_counts={"challenge_passed": 2, "review_passed": 2},
        due_reviews_count=1,
        review_badges_count=0,
        review_passed=2,
        review_failed=0,
    )
    followup = _make_export(
        t0=t0,
        last_offset=timedelta(days=8),
        event_count=5,
        event_type_counts={"challenge_passed": 2, "review_passed": 2, "review_failed": 1},
        due_reviews_count=1,
        review_badges_count=1,
        review_passed=2,
        review_failed=1,
    )

    comp = mod.compare_exports(base, followup)
    assert comp.review_passed_delta == 0
    assert comp.review_failed_delta == 1
    assert comp.due_reviews_count_delta == 0
    assert comp.review_badges_count_delta == 1
    assert comp.new_event_types == {"review_failed": 1}


def test_non_returning_student_has_zero_deltas() -> None:
    mod = _load_module()
    t0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)

    base = _make_export(t0=t0, last_offset=timedelta(hours=2), event_count=3)
    followup = _make_export(t0=t0, last_offset=timedelta(hours=2), event_count=3)

    comp = mod.compare_exports(base, followup)
    assert comp.returned_after_baseline is False
    assert comp.event_count_delta == 0
    assert comp.xp_delta == 0
    assert comp.passed_challenges_delta == 0
    assert comp.elapsed_days == pytest.approx(0.0)
    assert comp.new_event_types == {}


@pytest.mark.parametrize(
    ("elapsed_days", "omit_timestamps", "expected_exit_code"),
    [
        (21.0, False, 0),
        (25.5, False, 0),
        (20.9, False, 1),
        (0.0, True, 1),
    ],
)
def test_cli_require_21d_exit_codes(
    tmp_path: Path,
    elapsed_days: float,
    omit_timestamps: bool,
    expected_exit_code: int,
) -> None:
    t0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
    base_data = _make_export(t0=t0, last_offset=timedelta(0), event_count=3)
    follow_data = _make_export(
        t0=t0,
        last_offset=timedelta(days=elapsed_days),
        event_count=4,
        review_passed=1,
    )

    if omit_timestamps:
        base_data["last_event_at"] = None
        follow_data["last_event_at"] = None

    base_file = _write_json(tmp_path / "day0.json", base_data)
    follow_file = _write_json(tmp_path / "followup.json", follow_data)

    proc = subprocess.run(
        [
            sys.executable,
            str(SCRIPT_PATH),
            str(base_file),
            str(follow_file),
            "--require-21d",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    assert proc.returncode == expected_exit_code
    parsed = json.loads(proc.stdout)
    assert "returned_after_baseline" in parsed
