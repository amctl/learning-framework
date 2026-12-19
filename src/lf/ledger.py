from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

EventType = Literal[
    "challenge_started",
    "hint_opened",
    "submission_run",
    "challenge_passed",
    "review_passed",
    "review_failed",
    "course_trusted",
]

REVIEW_INTERVALS_DAYS: tuple[int, ...] = (1, 3, 7, 21)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    event_hash TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class EventRecord:
    seq: int
    event_type: EventType
    occurred_at: datetime
    payload: dict[str, Any]
    prev_hash: str
    event_hash: str


@dataclass(frozen=True)
class VerificationIssue:
    seq: int
    code: Literal["hash_mismatch", "prev_hash_mismatch", "clock_rollback"]
    message: str


@dataclass(frozen=True)
class ReviewItem:
    skill_id: str
    due_at: datetime
    step_index: int
    reason: Literal["scheduled", "hint_override", "review_failed"]


@dataclass
class CourseProjection:
    trusted: bool = False
    xp_total: int = 0
    passed_challenges: set[str] = field(default_factory=set)
    hint_opened_challenges: set[str] = field(default_factory=set)
    unlocked_skills: set[str] = field(default_factory=set)
    due_reviews: list[ReviewItem] = field(default_factory=list)
    skill_badges: dict[str, str] = field(default_factory=dict)


def _parse_ts(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _canonical_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def compute_event_hash(
    seq: int,
    event_type: str,
    occurred_at_iso: str,
    payload_json: str,
    prev_hash: str,
) -> str:
    material = f"{seq}|{event_type}|{occurred_at_iso}|{payload_json}|{prev_hash}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


class EventLog:
    """Append-only SQLite event log with per-row SHA-256 chain hashes."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path.resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path))
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute(SCHEMA_SQL)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def append(
        self,
        event_type: EventType,
        payload: dict[str, Any],
        *,
        occurred_at: datetime | None = None,
    ) -> EventRecord:
        ts = (occurred_at or datetime.now(timezone.utc)).astimezone(timezone.utc)
        ts_iso = ts.isoformat()
        payload_json = _canonical_json(payload)

        with self._conn:
            row = self._conn.execute(
                "SELECT seq, event_hash FROM events ORDER BY seq DESC LIMIT 1"
            ).fetchone()
            next_seq = 1 if row is None else int(row[0]) + 1
            prev_hash = "GENESIS" if row is None else str(row[1])
            event_hash = compute_event_hash(
                next_seq, event_type, ts_iso, payload_json, prev_hash
            )
            self._conn.execute(
                """
                INSERT INTO events (seq, event_type, occurred_at, payload_json, prev_hash, event_hash)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (next_seq, event_type, ts_iso, payload_json, prev_hash, event_hash),
            )

        return EventRecord(
            seq=next_seq,
            event_type=event_type,
            occurred_at=ts,
            payload=payload,
            prev_hash=prev_hash,
            event_hash=event_hash,
        )

    def read_all(self) -> list[EventRecord]:
        rows = self._conn.execute(
            """
            SELECT seq, event_type, occurred_at, payload_json, prev_hash, event_hash
            FROM events
            ORDER BY seq ASC
            """
        ).fetchall()
        records: list[EventRecord] = []
        for seq, event_type, occurred_at, payload_json, prev_hash, event_hash in rows:
            records.append(
                EventRecord(
                    seq=int(seq),
                    event_type=event_type,  # type: ignore[arg-type]
                    occurred_at=_parse_ts(str(occurred_at)),
                    payload=json.loads(str(payload_json)),
                    prev_hash=str(prev_hash),
                    event_hash=str(event_hash),
                )
            )
        return records


def verify_event_log(events: list[EventRecord]) -> list[VerificationIssue]:
    """Hygiene check: reports the first divergent hash and any backwards timestamps."""
    issues: list[VerificationIssue] = []
    expected_prev = "GENESIS"
    prev_ts: datetime | None = None

    for ev in events:
        if ev.prev_hash != expected_prev:
            issues.append(
                VerificationIssue(
                    seq=ev.seq,
                    code="prev_hash_mismatch",
                    message=f"Event {ev.seq} prev_hash {ev.prev_hash[:12]} != expected {expected_prev[:12]}",
                )
            )
            break

        payload_json = _canonical_json(ev.payload)
        recomputed = compute_event_hash(
            ev.seq,
            ev.event_type,
            ev.occurred_at.isoformat(),
            payload_json,
            ev.prev_hash,
        )
        if recomputed != ev.event_hash:
            issues.append(
                VerificationIssue(
                    seq=ev.seq,
                    code="hash_mismatch",
                    message=f"Event {ev.seq} hash mismatch (possible row edit)",
                )
            )
            break

        if prev_ts is not None and ev.occurred_at < prev_ts:
            issues.append(
                VerificationIssue(
                    seq=ev.seq,
                    code="clock_rollback",
                    message=f"Event {ev.seq} timestamp moved backwards ({ev.occurred_at.isoformat()} < {prev_ts.isoformat()})",
                )
            )

        prev_ts = ev.occurred_at
        expected_prev = ev.event_hash

    return issues


def project_course_state(
    events: list[EventRecord],
    *,
    course_id: str,
    skills: dict[str, list[str]],  # skill_id -> requires list
    challenge_to_skill: dict[str, str],
    challenge_xp: dict[str, int],
    core_challenges_by_skill: dict[str, set[str]],
    reviewed_challenges: set[str],
    now: datetime,
) -> CourseProjection:
    """Pure projection over the event log + current time (no UI, no DB mutation)."""
    now_utc = now.astimezone(timezone.utc)

    trusted = False
    passed_challenges: set[str] = set()
    xp_awarded_challenges: set[str] = set()
    xp_total = 0
    hint_opened_challenges: set[str] = set()

    # Track per-skill spaced repetition state:
    # step_index: 0..3 indexes REVIEW_INTERVALS_DAYS; None means graduated / not in queue
    skill_step: dict[str, int | None] = {}
    skill_due: dict[str, datetime | None] = {}
    skill_reason: dict[str, Literal["scheduled", "hint_override", "review_failed"]] = {}
    skill_failed_badge: set[str] = set()

    for ev in events:
        p = ev.payload
        if ev.event_type == "course_trusted":
            if p.get("course_id") == course_id:
                trusted = bool(p.get("trusted", True))

        elif ev.event_type == "hint_opened":
            cid = str(p.get("challenge_id", ""))
            if cid:
                hint_opened_challenges.add(cid)

        elif ev.event_type == "challenge_passed":
            cid = str(p.get("challenge_id", ""))
            if not cid:
                continue
            first_pass = cid not in passed_challenges
            passed_challenges.add(cid)

            # XP awarded on first pass only, and only if challenge tests are marked reviewed
            if first_pass and cid not in xp_awarded_challenges and cid in reviewed_challenges:
                xp_total += int(challenge_xp.get(cid, 0))
                xp_awarded_challenges.add(cid)

            skill_id = challenge_to_skill.get(cid)
            if skill_id and skill_id not in skill_step:
                # Initial scheduling after first pass of a challenge in this skill
                if cid in hint_opened_challenges:
                    skill_step[skill_id] = 0
                    skill_due[skill_id] = ev.occurred_at + timedelta(days=1)
                    skill_reason[skill_id] = "hint_override"
                else:
                    skill_step[skill_id] = 0
                    skill_due[skill_id] = ev.occurred_at + timedelta(
                        days=REVIEW_INTERVALS_DAYS[0]
                    )
                    skill_reason[skill_id] = "scheduled"

        elif ev.event_type == "review_passed":
            skill_id = str(p.get("skill_id", ""))
            if not skill_id:
                continue
            skill_failed_badge.discard(skill_id)
            current_step = skill_step.get(skill_id, 0)
            if current_step is None:
                continue

            if skill_reason.get(skill_id) == "hint_override":
                # Clean review completes the 1-day override and resumes normal sequence at step 0
                next_step = 0
                skill_step[skill_id] = next_step
                skill_due[skill_id] = ev.occurred_at + timedelta(
                    days=REVIEW_INTERVALS_DAYS[next_step]
                )
                skill_reason[skill_id] = "scheduled"
            else:
                next_step = current_step + 1
                if next_step >= len(REVIEW_INTERVALS_DAYS):
                    # Graduated after 21-day review
                    skill_step[skill_id] = None
                    skill_due[skill_id] = None
                else:
                    skill_step[skill_id] = next_step
                    skill_due[skill_id] = ev.occurred_at + timedelta(
                        days=REVIEW_INTERVALS_DAYS[next_step]
                    )
                    skill_reason[skill_id] = "scheduled"

        elif ev.event_type == "review_failed":
            skill_id = str(p.get("skill_id", ""))
            if not skill_id:
                continue
            # Reset to 1 day and keep in queue; badge only (no re-locking in v0)
            skill_step[skill_id] = 0
            skill_due[skill_id] = ev.occurred_at + timedelta(days=1)
            skill_reason[skill_id] = "review_failed"
            skill_failed_badge.add(skill_id)

    # Mastery gate: a skill unlocks when every core challenge in every prerequisite skill has passed
    unlocked_skills: set[str] = set()
    for skill_id, prereqs in skills.items():
        prereqs_met = True
        for req_id in prereqs:
            req_core = core_challenges_by_skill.get(req_id, set())
            if not req_core.issubset(passed_challenges):
                prereqs_met = False
                break
        if prereqs_met:
            unlocked_skills.add(skill_id)

    # Overdue reviews collapse to at most one entry per skill
    due_reviews: list[ReviewItem] = []
    for skill_id, due_at in sorted(skill_due.items()):
        step = skill_step.get(skill_id)
        if due_at is not None and step is not None and due_at <= now_utc:
            due_reviews.append(
                ReviewItem(
                    skill_id=skill_id,
                    due_at=due_at,
                    step_index=step,
                    reason=skill_reason.get(skill_id, "scheduled"),
                )
            )

    badges = {sid: "review_failed" for sid in sorted(skill_failed_badge)}

    return CourseProjection(
        trusted=trusted,
        xp_total=xp_total,
        passed_challenges=passed_challenges,
        hint_opened_challenges=hint_opened_challenges,
        unlocked_skills=unlocked_skills,
        due_reviews=due_reviews,
        skill_badges=badges,
    )


def format_verify_log_report(issues: list[VerificationIssue]) -> tuple[int, str]:
    """CLI-friendly output for `lf verify-log`."""
    if not issues:
        return 0, "OK: event log hash chain and timestamps are consistent."
    lines = [f"FAIL: detected {len(issues)} issue(s):"]
    for issue in issues:
        lines.append(f"  [seq={issue.seq} {issue.code}] {issue.message}")
    return 1, "\n".join(lines)
