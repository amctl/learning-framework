from __future__ import annotations

import shutil
from pathlib import Path
from typing import Callable

import pytest
import yaml

from lf.runner import RunResult, TestCaseResult
from lf.validator import format_validation_report, validate_course


class ScriptedJavaRunner:
    """Deterministic JavaRunner stub keyed by primary source filename."""

    def __init__(self, handler: Callable[[Path, list[Path]], RunResult]) -> None:
        self._handler = handler

    def run_challenge(
        self,
        source_files: list[Path],
        test_files: list[Path],
    ) -> RunResult:
        return self._handler(source_files[0], test_files)


def _write_yaml(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def _make_java_trees_fixture(tmp_path: Path, name: str = "java-trees") -> Path:
    root = tmp_path / name
    _write_yaml(
        root / "course.yaml",
        {
            "id": "java-trees",
            "title": "Java Trees",
            "language": "java",
            "jdk": 17,
            "skills": [
                {"id": "tree-traversal", "title": "Tree traversal", "requires": []},
            ],
            "levels": ["levels/01-traversals.yaml"],
        },
    )
    _write_yaml(
        root / "levels/01-traversals.yaml",
        {
            "id": "traversals",
            "title": "Tree traversals",
            "skill": "tree-traversal",
            "resources": [
                {
                    "url": "https://example.com/traversals",
                    "why": "Visual walkthrough",
                    "human_checked": True,
                }
            ],
            "challenges": [
                {
                    "id": "inorder",
                    "type": "code",
                    "xp": 100,
                    "core": True,
                    "tests_reviewed": True,
                },
                {
                    "id": "preorder",
                    "type": "code",
                    "xp": 50,
                    "core": False,
                    "tests_reviewed": True,
                },
            ],
        },
    )

    for cid in ("inorder", "preorder"):
        ch_dir = root / "challenges" / cid
        (ch_dir / "wrong").mkdir(parents=True, exist_ok=True)
        (ch_dir / "prompt.md").write_text(f"# {cid}", encoding="utf-8")
        (ch_dir / "Starter.java").write_text(
            "public class Solution { public static int run() { return -1; } }\n",
            encoding="utf-8",
        )
        (ch_dir / "Solution.java").write_text(
            "public class Solution { public static int run() { return 1; } }\n",
            encoding="utf-8",
        )
        (ch_dir / "SolutionTest.java").write_text(
            "public class SolutionTest {}\n",
            encoding="utf-8",
        )
        (ch_dir / "wrong" / "OffByOne.java").write_text(
            "public class Solution { public static int run() { return 0; } }\n",
            encoding="utf-8",
        )

    return root


def _default_runner(source: Path, _tests: list[Path]) -> RunResult:
    name = source.name
    if name == "Starter.java":
        return RunResult(
            status="failed",
            exit_code=1,
            duration_ms=10,
            stdout="",
            stderr="",
            tests=[TestCaseResult(name="ok()", classname="SolutionTest", status="failed")],
        )
    if name == "Solution.java":
        return RunResult(
            status="passed",
            exit_code=0,
            duration_ms=10,
            stdout="",
            stderr="",
            tests=[TestCaseResult(name="ok()", classname="SolutionTest", status="passed")],
        )
    # wrong/*.java
    return RunResult(
        status="failed",
        exit_code=1,
        duration_ms=10,
        stdout="",
        stderr="",
        tests=[TestCaseResult(name="ok()", classname="SolutionTest", status="failed")],
    )


def _clone_fixture(base: Path, tmp_path: Path, label: str) -> Path:
    dest = tmp_path / f"broken-{label}"
    shutil.copytree(base, dest)
    return dest


def test_valid_java_trees_passes_offline(tmp_path: Path) -> None:
    base = _make_java_trees_fixture(tmp_path)
    report = validate_course(base, runner=ScriptedJavaRunner(_default_runner), offline=True)
    assert report.ok, format_validation_report(report)
    assert report.findings == []


def test_rejects_starter_compile_error(tmp_path: Path) -> None:
    base = _make_java_trees_fixture(tmp_path)
    course = _clone_fixture(base, tmp_path, "compile-error")

    def runner_fn(source: Path, tests: list[Path]) -> RunResult:
        if source.parent.name == "inorder" and source.name == "Starter.java":
            return RunResult(
                status="compile_error",
                exit_code=1,
                duration_ms=5,
                stdout="",
                stderr="Starter.java:1: error: ';' expected",
            )
        return _default_runner(source, tests)

    report = validate_course(course, runner=ScriptedJavaRunner(runner_fn), offline=True)
    assert not report.ok
    errors = [f for f in report.findings if f.severity == "error"]
    assert any(f.rule == "starter_compiles" and "inorder/Starter.java" in f.file for f in errors)


def test_rejects_starter_passing_tests(tmp_path: Path) -> None:
    base = _make_java_trees_fixture(tmp_path)
    course = _clone_fixture(base, tmp_path, "starter-passes")

    def runner_fn(source: Path, tests: list[Path]) -> RunResult:
        if source.parent.name == "inorder" and source.name == "Starter.java":
            return RunResult(
                status="passed",
                exit_code=0,
                duration_ms=5,
                stdout="",
                stderr="",
                tests=[TestCaseResult(name="ok()", classname="SolutionTest", status="passed")],
            )
        return _default_runner(source, tests)

    report = validate_course(course, runner=ScriptedJavaRunner(runner_fn), offline=True)
    assert not report.ok
    assert any(
        f.severity == "error" and f.rule == "starter_fails" and "inorder/Starter.java" in f.file
        for f in report.findings
    )


def test_rejects_identical_solution_and_starter(tmp_path: Path) -> None:
    base = _make_java_trees_fixture(tmp_path)
    course = _clone_fixture(base, tmp_path, "identical-solution")

    ch_dir = course / "challenges" / "inorder"
    (ch_dir / "Solution.java").write_text(
        "/* comment */\n" + (ch_dir / "Starter.java").read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    report = validate_course(course, runner=ScriptedJavaRunner(_default_runner), offline=True)
    assert not report.ok
    assert any(
        f.severity == "error"
        and f.rule == "reference_nontrivial"
        and "inorder/Solution.java" in f.file
        for f in report.findings
    )


def test_rejects_empty_wrong_directory(tmp_path: Path) -> None:
    base = _make_java_trees_fixture(tmp_path)
    course = _clone_fixture(base, tmp_path, "empty-wrong")

    wrong_dir = course / "challenges" / "preorder" / "wrong"
    for f in wrong_dir.iterdir():
        f.unlink()

    report = validate_course(course, runner=ScriptedJavaRunner(_default_runner), offline=True)
    assert not report.ok
    assert any(
        f.severity == "error"
        and f.rule == "wrong_solutions"
        and "preorder/wrong" in f.file
        for f in report.findings
    )


def test_rejects_wrong_solution_passing_tests(tmp_path: Path) -> None:
    base = _make_java_trees_fixture(tmp_path)
    course = _clone_fixture(base, tmp_path, "wrong-passes")

    def runner_fn(source: Path, tests: list[Path]) -> RunResult:
        if source.parent.name == "wrong" and source.name == "OffByOne.java":
            return RunResult(
                status="passed",
                exit_code=0,
                duration_ms=5,
                stdout="",
                stderr="",
                tests=[TestCaseResult(name="ok()", classname="SolutionTest", status="passed")],
            )
        return _default_runner(source, tests)

    report = validate_course(course, runner=ScriptedJavaRunner(runner_fn), offline=True)
    assert not report.ok
    assert any(
        f.severity == "error" and f.rule == "wrong_fails" and "OffByOne.java" in f.file
        for f in report.findings
    )


def test_rejects_dead_404_resource_link(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = _make_java_trees_fixture(tmp_path)
    course = _clone_fixture(base, tmp_path, "dead-404")

    def fake_probe(_url: str, _timeout_s: float):
        return 404, None, None

    monkeypatch.setattr("lf.validator._probe_url_once", fake_probe)

    report = validate_course(course, runner=ScriptedJavaRunner(_default_runner), offline=False)
    assert not report.ok
    assert any(
        f.severity == "error"
        and f.rule == "resource_links"
        and "levels/01-traversals.yaml" in f.file
        for f in report.findings
    )
