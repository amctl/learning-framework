from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, status
from pydantic import BaseModel, Field

from lf.ledger import EventLog, project_course_state, verify_event_log
from lf.runner import JavaRunner, RunResult
from lf.schema import ChallengeSpec, LoadedCourse


@dataclass
class RuntimeContext:
    course: LoadedCourse
    event_log: EventLog
    runner: JavaRunner
    clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)


class TrustRequest(BaseModel):
    confirm_reviewed_or_authored: bool = Field(
        description="Explicit confirmation that the student wrote or reviewed this course."
    )


class HintOpenRequest(BaseModel):
    challenge_id: str = Field(min_length=1)


class SubmitChallengeRequest(BaseModel):
    challenge_id: str = Field(min_length=1)
    source_code: str = Field(min_length=1)
    source_filename: str = Field(default="Solution.java", min_length=1)


class ReviewOutcomeRequest(BaseModel):
    skill_id: str = Field(min_length=1)
    passed: bool


class TrustRequiredError(Exception):
    """Raised when an execution/review route is called on an untrusted course."""


def _build_course_metadata(course: LoadedCourse) -> tuple[
    dict[str, list[str]],
    dict[str, str],
    dict[str, int],
    dict[str, set[str]],
    set[str],
    dict[str, tuple[str, ChallengeSpec]],
]:
    skills = {s.id: list(s.requires) for s in course.course.skills}
    challenge_to_skill: dict[str, str] = {}
    challenge_xp: dict[str, int] = {}
    core_by_skill: dict[str, set[str]] = {s.id: set() for s in course.course.skills}
    reviewed_challenges: set[str] = set()
    challenges_by_id: dict[str, tuple[str, ChallengeSpec]] = {}

    for level in course.levels.values():
        for ch in level.challenges:
            challenge_to_skill[ch.id] = level.skill
            challenge_xp[ch.id] = ch.xp
            challenges_by_id[ch.id] = (level.id, ch)
            if ch.core:
                core_by_skill.setdefault(level.skill, set()).add(ch.id)
            if ch.tests_reviewed:
                reviewed_challenges.add(ch.id)

    return (
        skills,
        challenge_to_skill,
        challenge_xp,
        core_by_skill,
        reviewed_challenges,
        challenges_by_id,
    )


def _project_now(ctx: RuntimeContext):
    events = ctx.event_log.read_all()
    skills, c2s, xp_map, core_map, reviewed, _ = _build_course_metadata(ctx.course)
    now = ctx.clock().astimezone(timezone.utc)
    proj = project_course_state(
        events,
        course_id=ctx.course.course.id,
        skills=skills,
        challenge_to_skill=c2s,
        challenge_xp=xp_map,
        core_challenges_by_skill=core_map,
        reviewed_challenges=reviewed,
        now=now,
    )
    return proj, events, now


def create_router(get_ctx: Callable[[Request], RuntimeContext]) -> APIRouter:
    router = APIRouter(prefix="/api/v0", tags=["runtime"])

    def ctx_dep(request: Request) -> RuntimeContext:
        return get_ctx(request)

    def require_trust(ctx: RuntimeContext) -> None:
        proj, _, _ = _project_now(ctx)
        if not proj.trusted:
            raise TrustRequiredError(
                "Course is not trusted. Run `lf trust` or confirm on the trust screen."
            )

    @router.get("/trust")
    def get_trust_status(ctx: RuntimeContext = Depends(ctx_dep)) -> dict[str, Any]:
        proj, events, _ = _project_now(ctx)
        issues = verify_event_log(events)
        challenge_dirs = sorted(
            str(p.relative_to(ctx.course.root))
            for p in (ctx.course.root / "challenges").rglob("SolutionTest.java")
        )
        return {
            "course_id": ctx.course.course.id,
            "trusted": proj.trusted,
            "prompt": "only continue if you wrote or reviewed this course.",
            "test_files": challenge_dirs,
            "log_issues": [i.__dict__ for i in issues],
        }

    @router.post("/trust")
    def set_course_trust(
        body: TrustRequest,
        ctx: RuntimeContext = Depends(ctx_dep),
    ) -> dict[str, Any]:
        if not body.confirm_reviewed_or_authored:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Explicit confirmation is required to trust a course.",
            )
        ctx.event_log.append(
            "course_trusted",
            {"course_id": ctx.course.course.id, "trusted": True},
            occurred_at=ctx.clock(),
        )
        proj, _, _ = _project_now(ctx)
        return {"course_id": ctx.course.course.id, "trusted": proj.trusted}

    @router.post("/trust/revoke")
    def revoke_course_trust(ctx: RuntimeContext = Depends(ctx_dep)) -> dict[str, Any]:
        ctx.event_log.append(
            "course_trusted",
            {"course_id": ctx.course.course.id, "trusted": False},
            occurred_at=ctx.clock(),
        )
        proj, _, _ = _project_now(ctx)
        return {"course_id": ctx.course.course.id, "trusted": proj.trusted}

    @router.get("/map")
    def get_course_map(ctx: RuntimeContext = Depends(ctx_dep)) -> dict[str, Any]:
        proj, events, _ = _project_now(ctx)
        _, _, _, _, reviewed, _ = _build_course_metadata(ctx.course)
        issues = verify_event_log(events)

        levels_payload = []
        for rel_path, level in ctx.course.levels.items():
            unlocked = level.skill in proj.unlocked_skills
            levels_payload.append(
                {
                    "id": level.id,
                    "path": rel_path,
                    "title": level.title,
                    "skill": level.skill,
                    "unlocked": unlocked,
                    "badge": proj.skill_badges.get(level.skill),
                    "resources": [
                        {
                            "url": str(r.url),
                            "why": r.why,
                            "human_checked": r.human_checked,
                        }
                        for r in level.resources
                    ],
                    "challenges": [
                        {
                            "id": ch.id,
                            "xp": ch.xp,
                            "core": ch.core,
                            "tests_reviewed": ch.tests_reviewed,
                            "passed": ch.id in proj.passed_challenges,
                            "hints_total": len(ch.hints or []),
                            "hints_opened": 0,  # populated below if needed
                        }
                        for ch in level.challenges
                    ],
                }
            )

        # Count hints opened per challenge from event log
        opened_counts: dict[str, int] = {}
        for ev in events:
            if ev.event_type == "hint_opened":
                cid = str(ev.payload.get("challenge_id", ""))
                if cid:
                    opened_counts[cid] = opened_counts.get(cid, 0) + 1

        for lvl in levels_payload:
            for ch_item in lvl["challenges"]:
                ch_item["hints_opened"] = opened_counts.get(ch_item["id"], 0)

        return {
            "course_id": ctx.course.course.id,
            "title": ctx.course.course.title,
            "trusted": proj.trusted,
            "xp_total": proj.xp_total,
            "due_reviews_count": len(proj.due_reviews),
            "unreviewed_challenges": sorted(
                cid
                for lvl in ctx.course.levels.values()
                for ch in lvl.challenges
                if (cid := ch.id) not in reviewed
            ),
            "log_healthy": len(issues) == 0,
            "levels": levels_payload,
        }

    @router.get("/challenges/{challenge_id}")
    def get_challenge(
        challenge_id: str,
        ctx: RuntimeContext = Depends(ctx_dep),
    ) -> dict[str, Any]:
        _, _, _, _, _, challenges_by_id = _build_course_metadata(ctx.course)
        if challenge_id not in challenges_by_id:
            raise HTTPException(status_code=404, detail="Unknown challenge")

        level_id, ch = challenges_by_id[challenge_id]
        ch_dir = ctx.course.root / "challenges" / challenge_id
        prompt_path = ch_dir / "prompt.md"
        starter_path = ch_dir / "Starter.java"

        events = ctx.event_log.read_all()
        opened_hints = [
            int(ev.payload["index"])
            for ev in events
            if ev.event_type == "hint_opened"
            and ev.payload.get("challenge_id") == challenge_id
            and "index" in ev.payload
        ]
        max_opened = max(opened_hints, default=-1)
        all_hints = ch.hints or []
        revealed_hints = [
            {"index": i, "text": all_hints[i]}
            for i in range(min(max_opened + 1, len(all_hints)))
        ]

        return {
            "id": ch.id,
            "level_id": level_id,
            "xp": ch.xp,
            "core": ch.core,
            "tests_reviewed": ch.tests_reviewed,
            "prompt_md": prompt_path.read_text(encoding="utf-8") if prompt_path.is_file() else "",
            "starter_java": starter_path.read_text(encoding="utf-8") if starter_path.is_file() else "",
            "hints_total": len(all_hints),
            "revealed_hints": revealed_hints,
        }

    @router.post("/hints/open")
    def open_next_hint(
        body: HintOpenRequest,
        ctx: RuntimeContext = Depends(ctx_dep),
    ) -> dict[str, Any]:
        require_trust(ctx)
        _, _, _, _, _, challenges_by_id = _build_course_metadata(ctx.course)
        if body.challenge_id not in challenges_by_id:
            raise HTTPException(status_code=404, detail="Unknown challenge")

        _, ch = challenges_by_id[body.challenge_id]
        hints = ch.hints or []
        if not hints:
            raise HTTPException(status_code=400, detail="Challenge has no hints")

        events = ctx.event_log.read_all()
        opened_indices = {
            int(ev.payload["index"])
            for ev in events
            if ev.event_type == "hint_opened"
            and ev.payload.get("challenge_id") == body.challenge_id
            and "index" in ev.payload
        }
        next_index = 0
        while next_index in opened_indices and next_index < len(hints):
            next_index += 1
        if next_index >= len(hints):
            raise HTTPException(status_code=409, detail="All hints already opened")

        ctx.event_log.append(
            "hint_opened",
            {"challenge_id": body.challenge_id, "index": next_index},
            occurred_at=ctx.clock(),
        )
        return {
            "challenge_id": body.challenge_id,
            "index": next_index,
            "text": hints[next_index],
            "remaining": len(hints) - (next_index + 1),
            "review_override": "1-day review scheduled on pass",
        }

    @router.post("/submissions")
    def submit_challenge(
        body: SubmitChallengeRequest,
        ctx: RuntimeContext = Depends(ctx_dep),
    ) -> dict[str, Any]:
        require_trust(ctx)
        _, _, _, _, _, challenges_by_id = _build_course_metadata(ctx.course)
        if body.challenge_id not in challenges_by_id:
            raise HTTPException(status_code=404, detail="Unknown challenge")

        _, ch = challenges_by_id[body.challenge_id]
        ch_dir = (ctx.course.root / "challenges" / body.challenge_id).resolve()
        test_file = ch_dir / "SolutionTest.java"
        if not test_file.is_file():
            raise HTTPException(status_code=500, detail="Missing SolutionTest.java")

        # Write candidate submission only inside a temp staging dir, never mutating course files
        safe_name = Path(body.source_filename).name
        if not safe_name.endswith(".java"):
            raise HTTPException(status_code=400, detail="source_filename must end with .java")

        import tempfile

        now = ctx.clock().astimezone(timezone.utc)
        ctx.event_log.append(
            "challenge_started",
            {"challenge_id": body.challenge_id},
            occurred_at=now,
        )

        with tempfile.TemporaryDirectory(prefix="lf-submit-") as tmp:
            candidate_path = Path(tmp) / safe_name
            candidate_path.write_text(body.source_code, encoding="utf-8")
            run_result: RunResult = ctx.runner.run_challenge(
                source_files=[candidate_path],
                test_files=[test_file],
            )

        ctx.event_log.append(
            "submission_run",
            {
                "challenge_id": body.challenge_id,
                "status": run_result.status,
                "duration_ms": run_result.duration_ms,
                "killed_tree": run_result.killed_tree,
            },
            occurred_at=now,
        )

        prev_proj, _, _ = _project_now(ctx)
        was_already_passed = body.challenge_id in prev_proj.passed_challenges
        xp_awarded = 0
        xp_blocked_reason: Literal["unreviewed_tests", "already_passed"] | None = None

        if run_result.status == "passed":
            ctx.event_log.append(
                "challenge_passed",
                {"challenge_id": body.challenge_id},
                occurred_at=now,
            )
            new_proj, _, _ = _project_now(ctx)
            xp_awarded = new_proj.xp_total - prev_proj.xp_total
            if xp_awarded == 0:
                if not ch.tests_reviewed:
                    xp_blocked_reason = "unreviewed_tests"
                elif was_already_passed:
                    xp_blocked_reason = "already_passed"
        else:
            new_proj, _, _ = _project_now(ctx)

        return {
            "challenge_id": body.challenge_id,
            "run": {
                "status": run_result.status,
                "exit_code": run_result.exit_code,
                "duration_ms": run_result.duration_ms,
                "killed_tree": run_result.killed_tree,
                "stdout": run_result.stdout,
                "stderr": run_result.stderr,
                "tests": [t.__dict__ for t in run_result.tests],
            },
            "tests_reviewed": ch.tests_reviewed,
            "xp_awarded": xp_awarded,
            "xp_blocked_reason": xp_blocked_reason,
            "xp_total": new_proj.xp_total,
            "unlocked_skills": sorted(new_proj.unlocked_skills),
        }

    @router.get("/reviews")
    def get_review_queue(ctx: RuntimeContext = Depends(ctx_dep)) -> dict[str, Any]:
        proj, _, _ = _project_now(ctx)
        return {
            "trusted": proj.trusted,
            "due_reviews": [
                {
                    "skill_id": item.skill_id,
                    "due_at": item.due_at.isoformat(),
                    "step_index": item.step_index,
                    "reason": item.reason,
                }
                for item in proj.due_reviews
            ],
            "badges": proj.skill_badges,
        }

    @router.post("/reviews/outcome")
    def record_review_outcome(
        body: ReviewOutcomeRequest,
        ctx: RuntimeContext = Depends(ctx_dep),
    ) -> dict[str, Any]:
        require_trust(ctx)
        skills, _, _, _, _, _ = _build_course_metadata(ctx.course)
        if body.skill_id not in skills:
            raise HTTPException(status_code=404, detail="Unknown skill")

        now = ctx.clock().astimezone(timezone.utc)
        event_type = "review_passed" if body.passed else "review_failed"
        ctx.event_log.append(
            event_type,
            {"skill_id": body.skill_id},
            occurred_at=now,
        )
        proj, _, _ = _project_now(ctx)
        return {
            "skill_id": body.skill_id,
            "passed": body.passed,
            "xp_awarded": 0,  # Reviews never award XP
            "due_reviews": [item.__dict__ for item in proj.due_reviews],
            "badges": proj.skill_badges,
        }

    return router


def create_app(get_ctx: Callable[[Request], RuntimeContext]) -> FastAPI:
    app = FastAPI(title="Learning Framework Runtime API", version="0.2.0")

    @app.exception_handler(TrustRequiredError)
    async def handle_trust_required(_: Request, exc: TrustRequiredError):
        from fastapi.responses import JSONResponse

        return JSONResponse(
            status_code=status.HTTP_423_LOCKED,
            content={
                "error": "course_untrusted",
                "detail": str(exc),
                "prompt": "only continue if you wrote or reviewed this course.",
            },
        )

    app.include_router(create_router(get_ctx))
    return app
