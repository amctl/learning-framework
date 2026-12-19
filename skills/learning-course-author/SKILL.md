---
name: learning-course-author
description: Author and validate a local-first Java learning course for Learning Framework v0.2 (course.yaml, levels/*.yaml, challenges/*/Starter.java, Solution.java, SolutionTest.java, wrong/*.java). Use when creating or repairing a CS course spec, then report every unreviewed test and unchecked link by name.
---

# Learning Course Author (v0.2)

You write course files and run the validator. You never mark tests reviewed or resources human-checked.

## Workflow

1. **Interview the learner.** Confirm goal, current Java/CS level, weekly study hours, and any deadline (exam, interview, placement).
2. **Draft the skill graph first.** Propose kebab-case skills and prerequisites (`requires` DAG) and get confirmation before writing levels or Java files.
3. **Choose resources.** Prefer primary docs and well-known free references. Add a one-line `why` and set `human_checked: false`.
4. **Write levels and challenges.**
   - Maintain a 1-to-1 bijection between `course.yaml` skills and level YAML files.
   - Give every skill at least 2 challenges (`core: true` marks mastery-gate challenges).
   - Under `challenges/<id>/`, create `prompt.md`, `Starter.java`, `Solution.java`, `SolutionTest.java`, and at least one broken file in `wrong/`.
   - Ensure `Solution.java` is a non-trivial implementation (not a comment/whitespace clone of `Starter.java`).
   - Keep `tests_reviewed: false` and `hints` as a non-empty list of strings (omit `hints` if empty).
5. **Validate and repair (max 5 rounds).**
   - Run `lf validate <course-dir> --junit-jar <path>` (or `--offline` when offline).
   - Read each `[ERR]` finding's file, rule, and fix hint; edit files and re-run until exit `0` or 5 rounds are exhausted.
6. **Mandatory human-review report (always output at the end).**
   - List **every** challenge with `tests_reviewed: false` by ID and file path, with a one-line note on what to audit in `SolutionTest.java` (edge cases, assertions, no vacuous checks).
   - List **every** resource with `human_checked: false` by URL and level file, with a one-line note on why a human must open it.
   - State clearly that XP is blocked on unreviewed challenges until the student marks them reviewed.
