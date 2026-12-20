# DOC.md — Learning Framework v0.2

Local-first CS learning runtime where an AI agent drafts course specs and Java tests, and a deterministic Python runtime enforces trust, spaced repetition, mastery gating, and manual test review without AI grading.

---

## 1. Architecture Overview

| Module | Path | Responsibility |
| :--- | :--- | :--- |
| Schema & Loader | `src/lf/schema.py` | Pydantic models for `course.yaml` and `levels/*.yaml`; DAG cycle checks; skill/level bijection; SSRF URL rejection. |
| Validator | `src/lf/validator.py` | File presence checks, link probing (`_probe_url_once`), and Java discrimination runs (starter/wrong fail, solution passes). |
| Java Runner | `src/lf/runner.py` | Temp-dir isolation, `javac` compilation, JUnit Platform Console Standalone execution, XML parsing, process-tree timeout termination. |
| Ledger | `src/lf/ledger.py` | Thread-safe SQLite hash-chained `EventLog` (`.lf/progress.sqlite`); pure `project_course_state()` projection; `verify_event_log()`. |
| Runtime API | `src/lf/api.py` | FastAPI `/api/v0` router and `create_app()`; per-request trust gating (`423 Locked`); ISO-8601 review serialization. |
| CLI | `src/lf/cli.py` | Typer CLI: `validate`, `trust`, `verify-log`, `doctor`, `install-skill`, `export`. |
| Exporter | `src/lf/export.py` | Emits anonymous `lf-export/v0.2` JSON summaries without paths, source code, or PII. |
| Diff Script | `scripts/compare_exports.py` | Compares baseline and follow-up exports; supports `--require-21d` and `--json`. |
| Authoring Skill | `skills/learning-course-author/SKILL.md` | Agent authoring contract; keeps `tests_reviewed: false` and `human_checked: false` for human audit. |

---

## 2. Core Invariants

1. **Trust before execution:** No OS sandbox in v0.2. Running submissions, opening hints, or recording review outcomes requires a `course_trusted` event in the ledger. Revoking trust (`trusted: false`) immediately blocks subsequent mutations with `423 Locked`.
2. **Human review before XP:** Passing `SolutionTest.java` appends `challenge_passed`, but `project_course_state()` adds `ch.xp` only on first pass **when** `ch.tests_reviewed` is `true`.
3. **Mastery gating:** A skill unlocks only after all prerequisite skills in `course.yaml` have passed their `core: true` challenges.
4. **Spaced repetition & overrides:**
   * Schedule intervals: `[1, 3, 7, 21]` days (`REVIEW_INTERVALS_DAYS`).
   * First pass sets `step = 0`, `due_at = occurred_at + 1d`, and `reason = "hint_override"` if any `hint_opened` event occurred for that challenge, else `"scheduled"`.
   * Clean `review_passed` after `hint_override` resets to `step = 0` (`1d`, `"scheduled"`). Subsequent clean passes advance `0 -> 1 -> 2 -> 3 -> graduated` (`due_at = None`).
   * `review_failed` resets `step = 0`, `due_at = occurred_at + 1d`, `reason = "review_failed"`, and adds a `review_failed` badge without re-locking unlocked skills.
5. **Hash-chained log integrity:** Each row computes `event_hash` over `(seq, event_type, occurred_at_iso, canonical_payload, prev_hash)`. `verify_event_log()` catches hash mismatches, broken chains, and clock rollbacks.

---

## 3. Ledger & API Contract

### Event types (`EventLog.append`)
* `course_trusted` — `{"course_id": str, "trusted": bool}`
* `hint_opened` — `{"challenge_id": str, "index": int}`
* `challenge_started` — `{"challenge_id": str}`
* `submission_run` — `{"challenge_id": str, "status": str, "duration_ms": int, "killed_tree": bool}`
* `challenge_passed` — `{"challenge_id": str}`
* `review_passed` — `{"skill_id": str}`
* `review_failed` — `{"skill_id": str}`

### HTTP endpoints (`/api/v0`)
* `GET /trust` — Trust status, `SolutionTest.java` list, and `log_issues`.
* `POST /trust` — Requires `{"confirm_reviewed_or_authored": true}`.
* `POST /trust/revoke` — Appends `trusted: false`.
* `GET /map` — Levels, unlock state, badges, hint counts, XP total, unreviewed challenge IDs.
* `GET /challenges/{challenge_id}` — Prompt, starter code, and progressively revealed hints.
* `POST /hints/open` — Trust-gated; appends next `hint_opened`.
* `POST /submissions` — Trust-gated; runs `JavaRunner` in temp dir, records events, reports `xp_awarded` and `xp_blocked_reason` (`unreviewed_tests` | `already_passed` | `null`).
* `GET /reviews` — Returns `due_reviews` with ISO-8601 `due_at` strings and `badges`.
* `POST /reviews/outcome` — Trust-gated; records `review_passed`/`review_failed`, always `xp_awarded: 0`.

---

## 4. Course & Challenge Layout

```text
courses/<course-id>/
├── course.yaml
├── levels/
│   └── 01-<slug>.yaml
└── challenges/
    └── <challenge-id>/
        ├── prompt.md
        ├── Starter.java
        ├── Solution.java
        ├── SolutionTest.java
        └── wrong/
            └── <Candidate>.java

```

* `Starter.java` and `wrong/*.java` must compile and fail `SolutionTest.java` during validation.
* `Solution.java` must compile and pass all tests in `SolutionTest.java`.

---

## 5. CLI & Evaluation Workflows

```bash
# Environment & JUnit check
lf doctor --min-jdk 17 --junit-jar "\$JUNIT_STANDALONE_JAR"

# Course validation
lf validate courses/java-trees --junit-jar "\$JUNIT_STANDALONE_JAR" --offline

# Trust management & log audit
lf trust courses/java-trees
lf verify-log courses/java-trees
lf trust courses/java-trees --revoke

# Skill installation
lf install-skill --harness claude
lf install-skill --harness pi

# Anonymous exports & 21-day check
lf export courses/java-trees --out day0.json
lf export courses/java-trees --out day21.json
python scripts/compare_exports.py day0.json day21.json --require-21d --json

```

---

## 6. Troubleshooting & Operational Notes

* **SQLite thread errors in `TestClient`:** `EventLog` uses `check_same_thread=False` plus `threading.Lock()`. Do not bypass `EventLog` with raw unguarded connections.
* **Pytest warning on `TestCaseResult`:** If `src/lf/runner.py` is imported from test modules, set `__test__ = False` on `TestCaseResult`.
* **CI JAR verification:** `.github/workflows/ci.yml` caches `junit-platform-console-standalone` keyed by `JUNIT_SHA256` and fails closed on checksum or `ConsoleLauncher.class` mismatches.
* **Pending work:** Add a `uvicorn`-backed `lf play` command, wire `web/`, and add OS-level sandboxing before running untrusted external courses.
