# CONTRIBUTING.md — Learning Framework v0.2

Thanks for contributing to **Learning Framework v0.2**. This guide covers local setup, authoring courses and Java challenges safely, keeping manual-review invariants intact, and running the test suite before opening a PR.

---

## 1. Local Setup

* **Python:** 3.12+
* **Java:** JDK 17+ (`javac` and `java` on `PATH`)
* **JUnit JAR:** JUnit Platform Console Standalone JAR (for live `javac`/JUnit validation and test runs)

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

export JUNIT_STANDALONE_JAR="/path/to/junit-platform-console-standalone.jar"
lf doctor --min-jdk 17 --junit-jar "$JUNIT_STANDALONE_JAR"

```

---

## 2. Non-Negotiable Invariants

Every PR must preserve the v0.2 runtime rules:

1. **Keep `tests_reviewed: false` until audited:** AI-drafted courses and challenges must default `tests_reviewed` and `human_checked` to `false`. Only flip `tests_reviewed: true` after a human has actually read the assertions in `SolutionTest.java` and verified they test the intended behavior without loopholes.
2. **Never bypass trust gating:** Routes that execute code, open hints, or mutate review state must enforce trust per request (`423 Locked` when untrusted or revoked).
3. **Never let AI or review outcomes mint XP:** XP is awarded only on first pass of a reviewed challenge; review outcomes always award `0` XP.
4. **Preserve ledger integrity:** Do not mutate historical rows in `.lf/progress.sqlite`. Keep `EventLog` thread-safe (`check_same_thread=False` + lock) and keep `project_course_state()` pure.
5. **No SSRF/path regressions:** Keep schema SSRF checks, resource URL validation, and temp-dir runner isolation intact.

---

## 3. Authoring a New Java Challenge

Place challenges under `courses/<course-id>/challenges/<challenge-id>/`:

```text
challenges/<challenge-id>/
├── prompt.md
├── Starter.java
├── Solution.java
├── SolutionTest.java
└── wrong/
    └── <Candidate>.java

```

### Discrimination requirements

* **`Starter.java`:** Compiles, but **fails** at least one test in `SolutionTest.java`.
* **`wrong/*.java`:** Each buggy candidate compiles, but **fails** `SolutionTest.java` (catches off-by-one, wrong traversal order, null handling, etc.).
* **`Solution.java`:** Compiles and **passes** all tests in `SolutionTest.java`.

### Wiring into the course

1. Add the skill/level entry in `course.yaml` and `levels/*.yaml` (respecting the skill DAG and 1-to-1 skill/level bijection).
2. Set `tests_reviewed: false` on new challenges in the PR.
3. Run offline and live validation:

```bash
lf validate courses/<course-id> --junit-jar "\$JUNIT_STANDALONE_JAR" --offline
lf verify-log courses/<course-id>

```

---

## 4. Coding & Testing Checklist

Before submitting a PR:

* [ ] Run the full test suite:
```bash
PYTHONPATH=src pytest -v tests/

```


* [ ] Confirm `api.py` responses stay JSON-serializable (ISO-8601 timestamps for `due_at`).
* [ ] Confirm `ledger.py` review progression still handles `hint_override` (1-day reset -> clean review -> `1, 3, 7, 21` -> graduation) and `review_failed` badges without re-locking skills.
* [ ] Keep `lf export` output anonymous (no PII, file paths, source code, or raw event payloads).
* [ ] Update `DOC.md` or `README.md` if CLI flags, API routes, or schema rules change.

---

## 5. Submitting a PR

1. Branch from `main` with a focused scope (e.g., `fix/ledger-hint-override` or `feat/inorder-challenge`).
2. Include the exact `pytest` command and pass/fail summary in the PR description.
3. If you modified `.github/workflows/ci.yml` or bumped `JUNIT_VERSION`, verify `JUNIT_SHA256` against Maven Central's `.sha256` sidecar.

```

<ElicitationsGroup message="Related repo docs you can add next:">
  <Elicitation label="Add an MIT LICENSE file" query="Draft an MIT LICENSE file for Learning Framework v0.2."/>
  <Elicitation label="Document lf-export/v0.2 schema" query="Write a concise schema reference and example payload for lf-export/v0.2 used by lf export and compare_exports.py."/>
</ElicitationsGroup>

```
