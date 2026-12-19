from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from lf.api import _build_course_metadata
from lf.ledger import EventLog, EventRecord, project_course_state, verify_event_log
from lf.schema import LoadedCourse


@dataclass(frozen=True)
class ExportSummary:
    schema_version: str
    exported_at: str
    course_id: str
    course_fingerprint: str
    trusted: bool
    log_healthy: bool
    log_issue_codes: list[str]
    event_count: int
    event_type_counts: dict[str, int]
    first_event_at: str | None
    last_event_at: str | None
    install_to_first_run_seconds: float | None
    first_pass_seconds: float | None
    xp_total: int
    passed_challenges_count: int
    total_challenges_count: int
    hint_opened_challenges_count: int
    unlocked_skills_count: int
    due_reviews_count: int
    review_badges_count: int
    review_outcomes: dict[str, int]


def _course_fingerprint(course_id: str) -> str:
    # Salted-free coarse digest so classmates can distinguish courses without leaking paths/usernames
    return hashlib.sha256(f"lf-v0.2:{course_id}".encode("utf-8")).hexdigest()[:12]


def _delta_seconds(start: datetime | None, end: datetime | None) -> float | None:
    if start is None or end is None:
        return None
    delta = (end - start).total_seconds()
    return round(max(0.0, delta), 2)


def build_export_summary(
    course: LoadedCourse,
    events: list[EventRecord],
    *,
    now: datetime | None = None,
) -> ExportSummary:
    now_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    skills, c2s, xp_map, core_map, reviewed, challenges_by_id = _build_course_metadata(course)

    issues = verify_event_log(events)
    proj = project_course_state(
        events,
        course_id=course.course.id,
        skills=skills,
        challenge_to_skill=c2s,
        challenge_xp=xp_map,
        core_challenges_by_skill=core_map,
        reviewed_challenges=reviewed,
        now=now_utc,
    )

    type_counts: dict[str, int] = {}
    first_ts: datetime | None = None
    last_ts: datetime | None = None
    first_run_ts: datetime | None = None
    first_pass_ts: datetime | None = None
    review_outcomes = {"passed": 0, "failed": 0}

    for ev in events:
        type_counts[ev.event_type] = type_counts.get(ev.event_type, 0) + 1
        if first_ts is None or ev.occurred_at < first_ts:
            first_ts = ev.occurred_at
        if last_ts is None or ev.occurred_at > last_ts:
            last_ts = ev.occurred_at

        if ev.event_type == "submission_run" and first_run_ts is None:
            first_run_ts = ev.occurred_at
        elif ev.event_type == "challenge_passed" and first_pass_ts is None:
            first_pass_ts = ev.occurred_at
        elif ev.event_type == "review_passed":
            review_outcomes["passed"] += 1
        elif ev.event_type == "review_failed":
            review_outcomes["failed"] += 1

    return ExportSummary(
        schema_version="lf-export/v0.2",
        exported_at=now_utc.isoformat(),
        course_id=course.course.id,
        course_fingerprint=_course_fingerprint(course.course.id),
        trusted=proj.trusted,
        log_healthy=len(issues) == 0,
        log_issue_codes=[i.code for i in issues],
        event_count=len(events),
        event_type_counts=dict(sorted(type_counts.items())),
        first_event_at=first_ts.isoformat() if first_ts else None,
        last_event_at=last_ts.isoformat() if last_ts else None,
        install_to_first_run_seconds=_delta_seconds(first_ts, first_run_ts),
        first_pass_seconds=_delta_seconds(first_ts, first_pass_ts),
        xp_total=proj.xp_total,
        passed_challenges_count=len(proj.passed_challenges),
        total_challenges_count=len(challenges_by_id),
        hint_opened_challenges_count=len(proj.hint_opened_challenges),
        unlocked_skills_count=len(proj.unlocked_skills),
        due_reviews_count=len(proj.due_reviews),
        review_badges_count=len(proj.skill_badges),
        review_outcomes=review_outcomes,
    )


def serialize_export_summary(summary: ExportSummary) -> str:
    payload: dict[str, Any] = asdict(summary)
    return json.dumps(payload, indent=2, sort_keys=False) + "\n"


def export_course_summary(
    course: LoadedCourse,
    db_path: Path,
    *,
    now: datetime | None = None,
) -> ExportSummary:
    log = EventLog(db_path)
    try:
        events = log.read_all()
    finally:
        log.close()
    return build_export_summary(course, events, now=now)
