from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class ExportComparison:
    course_fingerprint_match: bool
    baseline_course_id: str
    followup_course_id: str
    elapsed_days: float | None
    baseline_healthy: bool
    followup_healthy: bool
    xp_delta: int
    passed_challenges_delta: int
    event_count_delta: int
    review_passed_delta: int
    review_failed_delta: int
    due_reviews_count_baseline: int
    due_reviews_count_followup: int
    due_reviews_count_delta: int
    review_badges_count_delta: int
    returned_after_baseline: bool
    new_event_types: dict[str, int]


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value)


def _load_export(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a JSON object.")
    schema = data.get("schema_version")
    if schema != "lf-export/v0.2":
        raise ValueError(f"{path} has unsupported schema_version={schema!r} (expected 'lf-export/v0.2').")
    return data


def compare_exports(baseline: dict[str, Any], followup: dict[str, Any]) -> ExportComparison:
    base_last = _parse_iso(baseline.get("last_event_at"))
    follow_last = _parse_iso(followup.get("last_event_at"))
    elapsed_days: float | None = None
    if base_last is not None and follow_last is not None:
        elapsed_days = round((follow_last - base_last).total_seconds() / 86400.0, 2)

    base_reviews = baseline.get("review_outcomes") or {}
    follow_reviews = followup.get("review_outcomes") or {}
    base_passed = int(base_reviews.get("passed", 0))
    follow_passed = int(follow_reviews.get("passed", 0))
    base_failed = int(base_reviews.get("failed", 0))
    follow_failed = int(follow_reviews.get("failed", 0))

    base_due = int(baseline.get("due_reviews_count", 0))
    follow_due = int(followup.get("due_reviews_count", 0))

    base_events = int(baseline.get("event_count", 0))
    follow_events = int(followup.get("event_count", 0))

    base_types = baseline.get("event_type_counts") or {}
    follow_types = followup.get("event_type_counts") or {}
    all_types = sorted(set(base_types) | set(follow_types))
    new_event_types = {
        k: int(follow_types.get(k, 0)) - int(base_types.get(k, 0))
        for k in all_types
        if int(follow_types.get(k, 0)) != int(base_types.get(k, 0))
    }

    returned = follow_events > base_events or (
        follow_last is not None and base_last is not None and follow_last > base_last
    )

    return ExportComparison(
        course_fingerprint_match=(
            baseline.get("course_fingerprint") == followup.get("course_fingerprint")
        ),
        baseline_course_id=str(baseline.get("course_id", "")),
        followup_course_id=str(followup.get("course_id", "")),
        elapsed_days=elapsed_days,
        baseline_healthy=bool(baseline.get("log_healthy", False)),
        followup_healthy=bool(followup.get("log_healthy", False)),
        xp_delta=int(followup.get("xp_total", 0)) - int(baseline.get("xp_total", 0)),
        passed_challenges_delta=(
            int(followup.get("passed_challenges_count", 0))
            - int(baseline.get("passed_challenges_count", 0))
        ),
        event_count_delta=follow_events - base_events,
        review_passed_delta=follow_passed - base_passed,
        review_failed_delta=follow_failed - base_failed,
        due_reviews_count_baseline=base_due,
        due_reviews_count_followup=follow_due,
        due_reviews_count_delta=follow_due - base_due,
        review_badges_count_delta=(
            int(followup.get("review_badges_count", 0))
            - int(baseline.get("review_badges_count", 0))
        ),
        returned_after_baseline=returned,
        new_event_types=new_event_types,
    )


def format_comparison(comp: ExportComparison) -> str:
    elapsed_str = f"{comp.elapsed_days}d" if comp.elapsed_days is not None else "n/a"
    lines = [
        f"Course: {comp.baseline_course_id} -> {comp.followup_course_id} (fingerprint_match={comp.course_fingerprint_match})",
        f"Log health: baseline={comp.baseline_healthy}, followup={comp.followup_healthy}",
        f"Returned after baseline: {comp.returned_after_baseline} (elapsed_last_event={elapsed_str}, events={comp.event_count_delta:+d})",
        f"XP delta: {comp.xp_delta:+d} | Passed challenges delta: {comp.passed_challenges_delta:+d}",
        f"Review outcomes delta: passed={comp.review_passed_delta:+d}, failed={comp.review_failed_delta:+d}",
        f"Due reviews count: {comp.due_reviews_count_baseline} -> {comp.due_reviews_count_followup} ({comp.due_reviews_count_delta:+d})",
        f"Review badges delta: {comp.review_badges_count_delta:+d}",
    ]
    if comp.new_event_types:
        deltas = ", ".join(f"{k}={v:+d}" for k, v in comp.new_event_types.items())
        lines.append(f"Event deltas: {deltas}")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Compare two lf-export/v0.2 JSON summaries for Phase 5 review checks."
    )
    parser.add_argument("baseline_json", type=Path, help="Earlier exported summary JSON.")
    parser.add_argument("followup_json", type=Path, help="Later exported summary JSON.")
    parser.add_argument(
        "--require-21d",
        action="store_true",
        help="Exit non-zero if elapsed_last_event is under 21 days (or missing).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON comparison.",
    )
    args = parser.parse_args()

    baseline = _load_export(args.baseline_json)
    followup = _load_export(args.followup_json)
    comp = compare_exports(baseline, followup)

    if args.json:
        print(json.dumps(comp.__dict__, indent=2))
    else:
        print(format_comparison(comp))

    if args.require_21d and (comp.elapsed_days is None or comp.elapsed_days < 21.0):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
