from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from typer.testing import CliRunner

from lf.cli import app
from lf.export import build_export_summary, serialize_export_summary
from lf.ledger import EventLog
from lf.schema import ChallengeSpec, CourseSpec, LevelSpec, LoadedCourse, SkillSpec


def _loaded_course(tmp_path: Path) -> LoadedCourse:
    root = tmp_path / "java-trees"
    (root / "challenges" / "inorder").mkdir(parents=True, exist_ok=True)
    return LoadedCourse(
        root=root,
        course=CourseSpec(
            id="java-trees",
            title="Java Trees",
            language="java",
            jdk=17,
            skills=[SkillSpec(id="tree-traversal", title="Tree traversal", requires=[])],
            levels=["levels/01-traversals.yaml"],
        ),
        levels={
            "levels/01-traversals.yaml": LevelSpec(
                id="traversals",
                title="Tree traversals",
                skill="tree-traversal",
                resources=[],
                challenges=[
                    ChallengeSpec(
                        id="inorder",
                        type="code",
                        xp=100,
                        core=True,
                        tests_reviewed=True,
                    ),
                    ChallengeSpec(
                        id="preorder",
                        type="code",
                        xp=50,
                        core=False,
                        tests_reviewed=False,
                    ),
                ],
            )
        },
    )


def test_export_summary_is_anonymous_and_computes_timings(tmp_path: Path) -> None:
    course = _loaded_course(tmp_path)
    db_path = tmp_path / "progress.sqlite"
    log = EventLog(db_path)
    t0 = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)

    log.append("course_trusted", {"course_id": "java-trees", "trusted": True}, occurred_at=t0)
    log.append("submission_run", {"challenge_id": "inorder", "status": "failed"}, occurred_at=t0 + timedelta(minutes=4))
    log.append("challenge_passed", {"challenge_id": "inorder"}, occurred_at=t0 + timedelta(minutes=12))
    events = log.read_all()
    log.close()

    summary = build_export_summary(course, events, now=t0 + timedelta(hours=1))
    raw = serialize_export_summary(summary)
    data = json.loads(raw)

    assert data["schema_version"] == "lf-export/v0.2"
    assert data["xp_total"] == 100
    assert data["passed_challenges_count"] == 1
    assert data["total_challenges_count"] == 2
    assert data["install_to_first_run_seconds"] == 240.0
    assert data["first_pass_seconds"] == 720.0
    assert str(tmp_path) not in raw


def test_cli_export_writes_file(tmp_path: Path, monkeypatch) -> None:
    course_dir = tmp_path / "java-trees"
    (course_dir / "challenges" / "inorder").mkdir(parents=True, exist_ok=True)
    db_path = course_dir / ".lf" / "progress.sqlite"
    log = EventLog(db_path)
    log.append("challenge_started", {"challenge_id": "inorder"})
    log.close()

    monkeypatch.setattr("lf.cli.load_and_validate_course", lambda _p: _loaded_course(tmp_path))
    out_file = tmp_path / "summary.json"

    runner = CliRunner()
    res = runner.invoke(app, ["export", str(course_dir), "--out", str(out_file)])
    assert res.exit_code == 0, res.output
    assert out_file.is_file()
    parsed = json.loads(out_file.read_text(encoding="utf-8"))
    assert parsed["event_count"] == 1
