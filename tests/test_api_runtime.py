from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from lf.api import RuntimeContext, create_app
from lf.ledger import EventLog
from lf.runner import RunResult, TestCaseResult
from lf.schema import ChallengeSpec, CourseSpec, LevelSpec, LoadedCourse, SkillSpec


@dataclass
class FakeClock:
    current: datetime

    def __call__(self) -> datetime:
        return self.current

    def advance(self, **kwargs) -> None:
        self.current = self.current + timedelta(**kwargs)


class FakeJavaRunner:
    """Deterministic runner stub returning configurable RunResult values."""

    def __init__(self, next_result: RunResult) -> None:
        self.next_result = next_result
        self.calls: list[tuple[list[Path], list[Path]]] = []

    def run_challenge(self, source_files: list[Path], test_files: list[Path]) -> RunResult:
        self.calls.append((list(source_files), list(test_files)))
        return self.next_result


def _make_course(tmp_path: Path, *, inorder_reviewed: bool = True) -> LoadedCourse:
    root = tmp_path / "java-trees"
    ch_dir = root / "challenges" / "inorder"
    ch_dir.mkdir(parents=True, exist_ok=True)
    (ch_dir / "prompt.md").write_text("# Inorder", encoding="utf-8")
    (ch_dir / "Starter.java").write_text("class Solution {}", encoding="utf-8")
    (ch_dir / "SolutionTest.java").write_text("class SolutionTest {}", encoding="utf-8")

    course = CourseSpec(
        id="java-trees",
        title="Java Trees",
        language="java",
        jdk=17,
        skills=[
            SkillSpec(id="tree-traversal", title="Tree traversal", requires=[]),
        ],
        levels=["levels/01-traversals.yaml"],
    )

    level = LevelSpec(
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
                tests_reviewed=inorder_reviewed,
                hints=["Think recursively."],
            ),
            ChallengeSpec(
                id="preorder",
                type="code",
                xp=50,
                core=False,
                tests_reviewed=True,
            ),
        ],
    )

    return LoadedCourse(
        root=root,
        course=course,
        levels={"levels/01-traversals.yaml": level},
    )


def _build_client(
    tmp_path: Path,
    *,
    inorder_reviewed: bool = True,
    run_result: RunResult | None = None,
):
    course = _make_course(tmp_path, inorder_reviewed=inorder_reviewed)
    log = EventLog(tmp_path / "progress.sqlite")
    clock = FakeClock(datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc))
    runner = FakeJavaRunner(
        run_result
        or RunResult(
            status="passed",
            exit_code=0,
            duration_ms=42,
            stdout="",
            stderr="",
            tests=[TestCaseResult(name="ok()", classname="SolutionTest", status="passed")],
        )
    )
    ctx = RuntimeContext(course=course, event_log=log, runner=runner, clock=clock)
    app = create_app(lambda _request: ctx)
    return TestClient(app), ctx, clock, runner


def test_untrusted_submission_returns_423_locked(tmp_path: Path) -> None:
    client, ctx, _, runner = _build_client(tmp_path)
    try:
        res = client.post(
            "/api/v0/submissions",
            json={
                "challenge_id": "inorder",
                "source_code": "class Solution {}",
            },
        )
        assert res.status_code == 423
        body = res.json()
        assert body["error"] == "course_untrusted"
        assert "wrote or reviewed" in body["prompt"]
        assert runner.calls == []
    finally:
        ctx.event_log.close()


def test_trust_and_revoke_enforced_per_request(tmp_path: Path) -> None:
    client, ctx, _, _ = _build_client(tmp_path)
    try:
        # Trust the course
        trust_res = client.post(
            "/api/v0/trust",
            json={"confirm_reviewed_or_authored": True},
        )
        assert trust_res.status_code == 200
        assert trust_res.json()["trusted"] is True

        # Submission now succeeds
        ok_res = client.post(
            "/api/v0/submissions",
            json={"challenge_id": "inorder", "source_code": "class Solution {}"},
        )
        assert ok_res.status_code == 200
        assert ok_res.json()["xp_awarded"] == 100

        # Revoke trust
        revoke_res = client.post("/api/v0/trust/revoke")
        assert revoke_res.status_code == 200
        assert revoke_res.json()["trusted"] is False

        # Subsequent submission is immediately locked again
        locked_res = client.post(
            "/api/v0/submissions",
            json={"challenge_id": "preorder", "source_code": "class Solution {}"},
        )
        assert locked_res.status_code == 423
        assert locked_res.json()["error"] == "course_untrusted"
    finally:
        ctx.event_log.close()


def test_unreviewed_challenge_passes_but_refuses_xp(tmp_path: Path) -> None:
    client, ctx, _, _ = _build_client(tmp_path, inorder_reviewed=False)
    try:
        client.post("/api/v0/trust", json={"confirm_reviewed_or_authored": True})

        res = client.post(
            "/api/v0/submissions",
            json={"challenge_id": "inorder", "source_code": "class Solution {}"},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["run"]["status"] == "passed"
        assert body["tests_reviewed"] is False
        assert body["xp_awarded"] == 0
        assert body["xp_blocked_reason"] == "unreviewed_tests"
        assert body["xp_total"] == 0

        map_res = client.get("/api/v0/map")
        assert map_res.status_code == 200
        assert map_res.json()["unreviewed_challenges"] == ["inorder"]
    finally:
        ctx.event_log.close()


def test_review_outcomes_award_zero_xp_and_update_queue(tmp_path: Path) -> None:
    client, ctx, clock, _ = _build_client(tmp_path, inorder_reviewed=True)
    try:
        client.post("/api/v0/trust", json={"confirm_reviewed_or_authored": True})
        client.post(
            "/api/v0/submissions",
            json={"challenge_id": "inorder", "source_code": "class Solution {}"},
        )

        # Advance past 1-day review interval so tree-traversal enters due_reviews
        clock.advance(days=1, hours=1)
        queue_res = client.get("/api/v0/reviews")
        assert queue_res.status_code == 200
        due_skills = [item["skill_id"] for item in queue_res.json()["due_reviews"]]
        assert due_skills == ["tree-traversal"]

        # Failing a review awards 0 XP and adds a badge
        fail_res = client.post(
            "/api/v0/reviews/outcome",
            json={"skill_id": "tree-traversal", "passed": False},
        )
        assert fail_res.status_code == 200
        assert fail_res.json()["xp_awarded"] == 0
        assert fail_res.json()["badges"] == {"tree-traversal": "review_failed"}

        # Passing the next review after 1 day also awards 0 XP and clears the badge
        clock.advance(days=1, hours=1)
        pass_res = client.post(
            "/api/v0/reviews/outcome",
            json={"skill_id": "tree-traversal", "passed": True},
        )
        assert pass_res.status_code == 200
        assert pass_res.json()["xp_awarded"] == 0
        assert pass_res.json()["badges"] == {}
    finally:
        ctx.event_log.close()
