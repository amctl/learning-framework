from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from lf.ledger import (
    EventLog,
    format_verify_log_report,
    project_course_state,
    verify_event_log,
)


def _course_meta() -> dict:
    return {
        "course_id": "java-trees",
        "skills": {
            "tree-traversal": [],
            "bst-operations": ["tree-traversal"],
        },
        "challenge_to_skill": {
            "inorder": "tree-traversal",
            "preorder": "tree-traversal",
            "bst-insert": "bst-operations",
        },
        "challenge_xp": {
            "inorder": 100,
            "preorder": 50,
            "bst-insert": 150,
        },
        "core_challenges_by_skill": {
            "tree-traversal": {"inorder"},
            "bst-operations": {"bst-insert"},
        },
    }


def test_xp_requires_reviewed_and_first_pass_only(tmp_path: Path) -> None:
    log = EventLog(tmp_path / "progress.sqlite")
    t0 = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)

    log.append("challenge_passed", {"challenge_id": "inorder"}, occurred_at=t0)
    log.append("challenge_passed", {"challenge_id": "inorder"}, occurred_at=t0 + timedelta(minutes=5))
    log.append("challenge_passed", {"challenge_id": "preorder"}, occurred_at=t0 + timedelta(minutes=10))

    meta = _course_meta()
    # Only inorder is marked tests_reviewed=True
    proj = project_course_state(
        log.read_all(),
        **meta,
        reviewed_challenges={"inorder"},
        now=t0,
    )
    log.close()

    assert proj.xp_total == 100
    assert "bst-operations" in proj.unlocked_skills


def test_hint_override_and_spaced_review_progression(tmp_path: Path) -> None:
    log = EventLog(tmp_path / "progress.sqlite")
    t0 = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)

    # Opened hint on inorder -> first pass schedules 1-day override
    log.append("hint_opened", {"challenge_id": "inorder"}, occurred_at=t0)
    log.append("challenge_passed", {"challenge_id": "inorder"}, occurred_at=t0 + timedelta(minutes=1))

    meta = _course_meta()
    events = log.read_all()

    # Not due at +12h, due at +1d
    assert [r.skill_id for r in project_course_state(events, **meta, reviewed_challenges=set(), now=t0 + timedelta(hours=12)).due_reviews] == []
    due_1d = project_course_state(events, **meta, reviewed_challenges=set(), now=t0 + timedelta(days=1)).due_reviews
    assert len(due_1d) == 1
    assert due_1d[0].reason == "hint_override"

    # Clean review at +1d resumes normal sequence (next due in +1d -> +2d total)
    r1 = t0 + timedelta(days=1)
    log.append("review_passed", {"skill_id": "tree-traversal"}, occurred_at=r1)
    events = log.read_all()
    assert [r.skill_id for r in project_course_state(events, **meta, reviewed_challenges=set(), now=r1 + timedelta(days=1)).due_reviews] == ["tree-traversal"]

    # Review 2 (+3d)
    r2 = r1 + timedelta(days=1)
    log.append("review_passed", {"skill_id": "tree-traversal"}, occurred_at=r2)
    events = log.read_all()
    assert [r.skill_id for r in project_course_state(events, **meta, reviewed_challenges=set(), now=r2 + timedelta(days=3)).due_reviews] == ["tree-traversal"]

    # Review 3 (+7d)
    r3 = r2 + timedelta(days=3)
    log.append("review_passed", {"skill_id": "tree-traversal"}, occurred_at=r3)
    events = log.read_all()
    assert [r.skill_id for r in project_course_state(events, **meta, reviewed_challenges=set(), now=r3 + timedelta(days=7)).due_reviews] == ["tree-traversal"]

    # Review 4 (+21d)
    r4 = r3 + timedelta(days=7)
    log.append("review_passed", {"skill_id": "tree-traversal"}, occurred_at=r4)
    events = log.read_all()
    assert [r.skill_id for r in project_course_state(events, **meta, reviewed_challenges=set(), now=r4 + timedelta(days=21)).due_reviews] == ["tree-traversal"]

    # Passing the 21-day review graduates the skill out of the queue
    r5 = r4 + timedelta(days=21)
    log.append("review_passed", {"skill_id": "tree-traversal"}, occurred_at=r5)
    events = log.read_all()
    assert project_course_state(events, **meta, reviewed_challenges=set(), now=r5 + timedelta(days=60)).due_reviews == []
    log.close()


def test_overdue_collapses_and_failed_review_badges_without_relocking(tmp_path: Path) -> None:
    log = EventLog(tmp_path / "progress.sqlite")
    t0 = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
    log.append("challenge_passed", {"challenge_id": "inorder"}, occurred_at=t0)
    log.append("challenge_passed", {"challenge_id": "bst-insert"}, occurred_at=t0)

    # 30 days later -> collapses to ONE review item for tree-traversal
    events = log.read_all()
    meta = _course_meta()
    proj_30d = project_course_state(events, **meta, reviewed_challenges=set(), now=t0 + timedelta(days=30))
    assert [r.skill_id for r in proj_30d.due_reviews] == ["tree-traversal"]

    # Fail review -> badge added, bst-operations stays unlocked
    log.append("review_failed", {"skill_id": "tree-traversal"}, occurred_at=t0 + timedelta(days=30))
    proj_fail = project_course_state(log.read_all(), **meta, reviewed_challenges=set(), now=t0 + timedelta(days=31))
    assert proj_fail.skill_badges == {"tree-traversal": "review_failed"}
    assert "bst-operations" in proj_fail.unlocked_skills
    log.close()


def test_verify_log_detects_tamper_and_clock_rollback(tmp_path: Path) -> None:
    db_path = tmp_path / "progress.sqlite"
    log = EventLog(db_path)
    t0 = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
    log.append("challenge_started", {"challenge_id": "inorder"}, occurred_at=t0)
    log.append("challenge_passed", {"challenge_id": "inorder"}, occurred_at=t0 - timedelta(hours=1))

    issues_rollback = verify_event_log(log.read_all())
    assert [i.code for i in issues_rollback] == ["clock_rollback"]
    log.close()

    # Naive row edit in SQLite
    conn = sqlite3.connect(str(db_path))
    conn.execute("UPDATE events SET payload_json = '{\"challenge_id\":\"bst-insert\"}' WHERE seq = 1")
    conn.commit()
    conn.close()

    log2 = EventLog(db_path)
    issues_tamper = verify_event_log(log2.read_all())
    log2.close()

    assert issues_tamper[0].seq == 1
    assert issues_tamper[0].code == "hash_mismatch"
    code, report = format_verify_log_report(issues_tamper)
    assert code == 1
    assert "seq=1" in report
