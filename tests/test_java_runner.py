from __future__ import annotations

import shutil
import sys
import time
from pathlib import Path

import psutil
import pytest

from lf.runner import JavaRunner, SubprocessRunner, parse_junit_xml_reports


def test_parse_junit_xml_reports(tmp_path: Path) -> None:
    xml_content = """<?xml version="1.0" encoding="UTF-8"?>
<testsuite name="SolutionTest" tests="3" failures="1" errors="1" skipped="0">
  <testcase classname="SolutionTest" name="passes()"/>
  <testcase classname="SolutionTest" name="fails()">
    <failure message="expected 2 but was 1"/>
  </testcase>
  <testcase classname="SolutionTest" name="errors()">
    <error message="NullPointerException"/>
  </testcase>
</testsuite>
"""
    (tmp_path / "TEST-junit-jupiter.xml").write_text(xml_content, encoding="utf-8")

    parsed = parse_junit_xml_reports(tmp_path)
    assert [(t.name, t.status) for t in parsed] == [
        ("passes()", "passed"),
        ("fails()", "failed"),
        ("errors()", "error"),
    ]


def test_temp_folder_isolation_does_not_mutate_source_dir(tmp_path: Path) -> None:
    source_dir = tmp_path / "challenge"
    source_dir.mkdir()
    sol = source_dir / "Solution.java"
    test = source_dir / "SolutionTest.java"
    sol.write_text("public class Solution { public static int add(int a, int b) { return a + b; } }")
    test.write_text("public class SolutionTest {}")

    fake_jar = tmp_path / "junit.jar"
    fake_jar.write_bytes(b"not-a-real-jar")

    # Stub javac/java via tiny Python scripts to verify cwd isolation and copied sources
    javac_script = tmp_path / "fake_javac.py"
    javac_script.write_text(
        "import sys, pathlib\n"
        "out_dir = pathlib.Path(sys.argv[sys.argv.index('-d') + 1])\n"
        "for arg in sys.argv[1:]:\n"
        "    if arg.endswith('.java'):\n"
        "        p = pathlib.Path(arg)\n"
        "        assert p.parent.parent != pathlib.Path.cwd().parent or 'src' in p.parts\n"
        "        (out_dir / (p.stem + '.class')).write_text('ok')\n"
    )
    java_script = tmp_path / "fake_java.py"
    java_script.write_text(
        "import sys, pathlib\n"
        "reports = pathlib.Path(sys.argv[sys.argv.index('--reports-dir') + 1])\n"
        "reports.mkdir(parents=True, exist_ok=True)\n"
        "(reports / 'TEST-fake.xml').write_text(\n"
        "    '<testsuite><testcase classname=\"SolutionTest\" name=\"ok()\"/></testsuite>'\n"
        ")\n"
    )

    wrapper_javac = tmp_path / "javac_cmd.py"
    wrapper_javac.write_text(f"import runpy, sys; sys.argv[0]='{javac_script}'; runpy.run_path('{javac_script}')")
    wrapper_java = tmp_path / "java_cmd.py"
    wrapper_java.write_text(f"import runpy, sys; sys.argv[0]='{java_script}'; runpy.run_path('{java_script}')")

    # Use a tiny CommandRunner delegating to sys.executable for deterministic cross-platform tests
    class PythonToolRunner(SubprocessRunner):
        def run(self, cmd, cwd, timeout_s):
            if cmd[0] == "FAKE_JAVAC":
                cmd = [sys.executable, str(javac_script), *cmd[1:]]
            elif cmd[0] == "FAKE_JAVA":
                cmd = [sys.executable, str(java_script), *cmd[1:]]
            return super().run(cmd, cwd, timeout_s)

    runner = JavaRunner(
        junit_jar=fake_jar,
        javac_bin="FAKE_JAVAC",
        java_bin="FAKE_JAVA",
        command_runner=PythonToolRunner(),
    )
    result = runner.run_challenge([sol], [test])

    assert result.status == "passed"
    assert list(source_dir.iterdir()) == [sol, test]


def test_timeout_kills_entire_process_tree(tmp_path: Path) -> None:
    pid_file = tmp_path / "child.pid"
    spawn_script = tmp_path / "spawn_tree.py"
    spawn_script.write_text(
        "import os, pathlib, subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"pathlib.Path({str(pid_file)!r}).write_text(str(child.pid))\n"
        "time.sleep(60)\n"
    )

    runner = SubprocessRunner()
    rc, _, _, killed_tree = runner.run(
        [sys.executable, str(spawn_script)],
        cwd=tmp_path,
        timeout_s=0.4,
    )

    assert rc is None
    assert killed_tree is True

    # Give OS a moment to reap, then verify the grandchild process is dead
    time.sleep(0.2)
    if pid_file.exists():
        child_pid = int(pid_file.read_text().strip())
        if psutil.pid_exists(child_pid):
            try:
                assert psutil.Process(child_pid).status() == psutil.STATUS_ZOMBIE
            except psutil.NoSuchProcess:
                pass


@pytest.mark.skipif(
    shutil.which("javac") is None or shutil.which("java") is None,
    reason="JDK javac/java not installed",
)
def test_real_javac_compile_error_is_distinct_from_test_failure(tmp_path: Path) -> None:
    bad_sol = tmp_path / "Solution.java"
    test = tmp_path / "SolutionTest.java"
    bad_sol.write_text("public class Solution { broken syntax }")
    test.write_text("public class SolutionTest {}")

    fake_jar = tmp_path / "junit.jar"
    fake_jar.write_bytes(b"")

    runner = JavaRunner(junit_jar=fake_jar)
    result = runner.run_challenge([bad_sol], [test])
    assert result.status == "compile_error"
    assert result.exit_code != 0
