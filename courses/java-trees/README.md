# Learning Framework v0.2

A standalone, local-first CS learning framework where an AI agent drafts course specifications and Java tests, while a Python runtime enforces learning invariants—explicit trust, spaced repetition, mastery gating, and manual test review—without letting AI grade submissions or unlock XP on its own.

## Core Invariants

* **Trust before execution:** v0.2 has no OS sandbox for arbitrary third-party code. Execution and runtime mutations require an explicit local `course_trusted` event (`lf trust` or `POST /api/v0/trust`) and are checked per request (`423 Locked` when untrusted or revoked).
* **Human review before XP:** Passing `SolutionTest.java` records `challenge_passed`, but XP is only awarded on the first pass when `tests_reviewed: true` on the challenge spec.
* **Mastery gating:** Skills form a prerequisite DAG in `course.yaml`. A skill unlocks only when all prerequisite skills have passed their `core: true` challenges.
* **Spaced repetition & overrides:** First passes schedule reviews at step `0` (1 day), or `hint_override` if any hint was opened. Clean `review_passed` events step through `1`, `3`, `7`, and `21` days before graduating. `review_failed` resets to 1 day and attaches a `review_failed` badge without re-locking unlocked skills.
* **Tamper-evident ledger:** Progress is stored in an append-only SQLite hash-chained log (`.lf/progress.sqlite`). `lf verify-log` detects chain breaks or backwards timestamps.

## Repository Layout

```text
.
├── pyproject.toml
├── src/lf/
│   ├── schema.py          # Pydantic course/level schemas, DAG & SSRF checks
│   ├── validator.py       # Challenge file, link, and discrimination checks
│   ├── runner.py          # Isolated temp-dir javac + JUnit execution
│   ├── ledger.py          # Thread-safe SQLite hash chain & state projection
│   ├── api.py             # FastAPI /api/v0 runtime router & app factory
│   ├── cli.py             # Typer CLI (validate, trust, verify-log, doctor, install-skill, export)
│   └── export.py          # Anonymous lf-export/v0.2 summary serializer
├── skills/
│   └── learning-course-author/
│       └── SKILL.md       # Agent authoring workflow & mandatory audit report
├── scripts/
│   └── compare_exports.py # Diff two lf-export/v0.2 JSON snapshots (e.g., 21-day check)
├── courses/
│   └── java-trees/
│       ├── course.yaml
│       ├── levels/
│       └── challenges/inorder/
├── tests/                 # pytest suites for schema, runner, ledger, API, CLI, export
└── web/                   # Frontend placeholder (planned / external)

```

## Prerequisites

* **Python 3.12+**
* **JDK 17+** (`javac` and `java` on `PATH`)
* **JUnit Platform Console Standalone JAR** (required for live `javac`/JUnit validation and test execution)

## Quick Start

```bash
# 1. Install in editable mode with test dependencies
pip install -e ".[dev]"

# 2. Check environment and JDK
lf doctor --min-jdk 17

# 3. Run the test suite
PYTHONPATH=src pytest -v tests/

```

## CLI Usage

```bash
# Validate a course (use --offline to skip HTTP resource checks)
lf validate courses/java-trees --junit-jar /path/to/junit-platform-console-standalone.jar --offline

# Record or revoke explicit local trust
lf trust courses/java-trees
lf trust courses/java-trees --revoke

# Verify SQLite event log integrity
lf verify-log courses/java-trees

# Install the authoring skill into Claude Code and/or Pi
lf install-skill --harness claude
lf install-skill --harness pi
lf install-skill --target /custom/skills/dir --force

# Export an anonymous progress summary (Phase 5 evaluation)
lf export courses/java-trees --out day0.json

```

## Comparing Exports (21-Day Follow-Up)

```bash
python scripts/compare_exports.py day0.json day21.json
python scripts/compare_exports.py day0.json day21.json --require-21d --json

```

`lf export` omits file paths, usernames, source code, and raw event payloads, emitting `schema_version: "lf-export/v0.2"`.

## Runtime API

`create_app(get_ctx)` in `src/lf/api.py` mounts the `/api/v0` router:

* `GET /api/v0/trust`, `POST /api/v0/trust`, `POST /api/v0/trust/revoke`
* `GET /api/v0/map`
* `GET /api/v0/challenges/{challenge_id}`
* `POST /api/v0/hints/open`
* `POST /api/v0/submissions`
* `GET /api/v0/reviews`, `POST /api/v0/reviews/outcome`

## Current Limitations & Roadmap

* **No standalone server command or UI yet:** `api.py` exposes `create_app`, so wire a `uvicorn` entrypoint (such as `lf play`) and connect `web/` for browser play.
* **No OS sandbox in v0.2:** Only trust and run courses whose Java tests you have personally reviewed.
* **Planned hardening:** OS-level sandboxing (e.g., `bwrap` / container isolation) for untrusted external course packs.
