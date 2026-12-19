from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Annotated

import typer

from lf.export import export_course_summary, serialize_export_summary
from lf.ledger import EventLog, format_verify_log_report, verify_event_log
from lf.runner import JavaRunner
from lf.schema import load_and_validate_course
from lf.validator import format_validation_report, validate_course

app = typer.Typer(
    name="lf",
    help="Learning Framework v0.2 CLI: validate, trust, verify logs, install skills, and export summaries.",
    no_args_is_help=True,
)


def _default_db_path(course_dir: Path) -> Path:
    resolved = course_dir.resolve()
    return resolved / ".lf" / "progress.sqlite"


def _default_skill_source() -> Path:
    repo_candidate = Path(__file__).resolve().parents[2] / "skills" / "learning-course-author"
    if (repo_candidate / "SKILL.md").is_file():
        return repo_candidate
    return Path(__file__).resolve().parent / "skills" / "learning-course-author"


def _parse_java_version(raw_output: str) -> int | None:
    """Extract major JDK version from `java -version` / `javac -version` output."""
    quoted = re.search(r'"(\d+)(?:\.(\d+))?', raw_output)
    if quoted:
        major = int(quoted.group(1))
        if major == 1 and quoted.group(2):
            return int(quoted.group(2))
        return major
    bare = re.search(r"\b(\d{2,})\b", raw_output)
    return int(bare.group(1)) if bare else None


@app.command()
def validate(
    course_dir: Annotated[Path, typer.Argument(exists=True, file_okay=False, dir_okay=True)],
    offline: Annotated[
        bool,
        typer.Option("--offline", help="Skip outbound HTTP resource link checks."),
    ] = False,
    junit_jar: Annotated[
        Path | None,
        typer.Option("--junit-jar", help="Path to junit-platform-console-standalone jar."),
    ] = None,
    workers: Annotated[
        int,
        typer.Option("--workers", help="Max parallel workers for challenge and link checks."),
    ] = 4,
) -> None:
    """Validate course schema, cross-references, test discrimination, and links."""
    runner: JavaRunner | None = None
    if junit_jar is not None:
        if not junit_jar.is_file():
            typer.echo(f"FAIL [junit_jar]: jar not found at {junit_jar}", err=True)
            raise typer.Exit(code=1)
        runner = JavaRunner(junit_jar=junit_jar)

    try:
        report = validate_course(
            course_dir,
            runner=runner,
            offline=offline,
            max_workers=workers,
        )
    except Exception as exc:
        typer.echo(f"FAIL [schema]: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(format_validation_report(report))
    if runner is None:
        typer.echo("NOTE: --junit-jar not provided; skipped javac/JUnit execution checks.")
    if not report.ok:
        raise typer.Exit(code=1)


@app.command()
def trust(
    course_dir: Annotated[Path, typer.Argument(exists=True, file_okay=False, dir_okay=True)],
    revoke: Annotated[
        bool,
        typer.Option("--revoke", help="Revoke local trust for this course."),
    ] = False,
    yes: Annotated[
        bool,
        typer.Option("--yes", "-y", help="Confirm trust without interactive prompt."),
    ] = False,
    db: Annotated[
        Path | None,
        typer.Option("--db", help="Path to SQLite event log (defaults to <course>/.lf/progress.sqlite)."),
    ] = None,
) -> None:
    """Record or revoke local trust for a course's executable tests."""
    loaded = load_and_validate_course(course_dir)
    db_path = db or _default_db_path(course_dir)
    log = EventLog(db_path)

    try:
        if revoke:
            log.append(
                "course_trusted",
                {"course_id": loaded.course.id, "trusted": False},
            )
            typer.echo(f"Revoked trust for '{loaded.course.id}' in {db_path}.")
            return

        if not yes:
            typer.echo("What will run: javac compilation and JUnit test execution.")
            typer.echo(f"Test files: challenges/*/SolutionTest.java under {loaded.root}")
            typer.echo("only continue if you wrote or reviewed this course.")
            confirmed = typer.confirm("Trust and continue?", default=False)
            if not confirmed:
                typer.echo("Cancelled. Course remains untrusted.")
                raise typer.Exit(code=1)

        log.append(
            "course_trusted",
            {"course_id": loaded.course.id, "trusted": True},
        )
        typer.echo(f"Trusted '{loaded.course.id}' in {db_path}.")
    finally:
        log.close()


@app.command("verify-log")
def verify_log_cmd(
    course_dir: Annotated[Path, typer.Argument(exists=True, file_okay=False, dir_okay=True)],
    db: Annotated[
        Path | None,
        typer.Option("--db", help="Path to SQLite event log (defaults to <course>/.lf/progress.sqlite)."),
    ] = None,
) -> None:
    """Verify the SQLite event log hash chain and flag backwards timestamps."""
    db_path = db or _default_db_path(course_dir)
    if not db_path.is_file():
        typer.echo(f"No event log found at {db_path}.", err=True)
        raise typer.Exit(code=1)

    log = EventLog(db_path)
    try:
        events = log.read_all()
    finally:
        log.close()

    issues = verify_event_log(events)
    exit_code, report = format_verify_log_report(issues)
    typer.echo(report)
    if exit_code != 0:
        raise typer.Exit(code=exit_code)


@app.command()
def doctor(
    min_jdk: Annotated[
        int,
        typer.Option("--min-jdk", help="Minimum required JDK major version."),
    ] = 17,
    junit_jar: Annotated[
        Path | None,
        typer.Option("--junit-jar", help="Optional path to JUnit standalone jar to check."),
    ] = None,
) -> None:
    """Check JDK availability, version, sandbox tools, and optional JUnit jar."""
    failures = 0

    javac_path = shutil.which("javac")
    java_path = shutil.which("java")
    if not javac_path or not java_path:
        typer.echo("FAIL: javac/java not found on PATH. Install JDK 17+ (e.g., Temurin 17/21).")
        failures += 1
    else:
        proc = subprocess.run(
            [java_path, "-version"],
            capture_output=True,
            text=True,
            check=False,
        )
        combined = f"{proc.stdout}\n{proc.stderr}"
        major = _parse_java_version(combined)
        if major is None or major < min_jdk:
            typer.echo(f"FAIL: detected JDK {major or 'unknown'}, need >= {min_jdk}.")
            failures += 1
        else:
            typer.echo(f"OK: JDK {major} ({java_path})")

    if junit_jar is not None:
        if junit_jar.is_file():
            typer.echo(f"OK: JUnit jar found at {junit_jar}")
        else:
            typer.echo(f"FAIL: JUnit jar missing at {junit_jar}")
            failures += 1

    if os.name == "posix":
        if shutil.which("bwrap"):
            typer.echo("OK: bubblewrap (bwrap) available.")
        elif shutil.which("sandbox-exec"):
            typer.echo("INFO: macOS sandbox-exec present (no memory/PID limits without parent guard).")
        else:
            typer.echo("INFO: no OS sandbox binary detected (trusted local courses only in v0).")
    elif os.name == "nt":
        wsl_path = shutil.which("wsl.exe")
        if wsl_path:
            typer.echo(f"OK: WSL2 launcher present ({wsl_path}).")
        else:
            typer.echo("INFO: wsl.exe not found (trusted local courses only in v0).")

    if failures:
        raise typer.Exit(code=1)


@app.command("install-skill")
def install_skill(
    target: Annotated[
        Path | None,
        typer.Option(
            "--target",
            help="Custom destination skill folder (overrides Claude Code / Pi auto-detection).",
        ),
    ] = None,
    harness: Annotated[
        str,
        typer.Option(
            "--harness",
            help="Target harness when --target is omitted: all | claude | pi.",
        ),
    ] = "all",
    source: Annotated[
        Path | None,
        typer.Option("--source", help="Path to skill folder containing SKILL.md."),
    ] = None,
    force: Annotated[
        bool,
        typer.Option("--force", "-f", help="Overwrite an existing installed skill folder."),
    ] = False,
) -> None:
    """Install learning-course-author SKILL.md into Claude Code and/or Pi skill folders."""
    skill_src = (source or _default_skill_source()).resolve()
    skill_md = skill_src / "SKILL.md"
    if not skill_md.is_file():
        typer.echo(f"FAIL: SKILL.md not found at {skill_md}", err=True)
        raise typer.Exit(code=1)

    skill_name = skill_src.name
    home = Path.home()

    destinations: list[tuple[str, Path]] = []
    if target is not None:
        destinations.append(("custom", target.resolve() / skill_name))
    else:
        mode = harness.lower().strip()
        if mode not in {"all", "claude", "pi"}:
            typer.echo("FAIL: --harness must be one of: all, claude, pi", err=True)
            raise typer.Exit(code=2)
        if mode in {"all", "claude"}:
            claude_root = home / ".claude" / "skills"
            if mode == "claude" or claude_root.parent.is_dir():
                destinations.append(("claude-code", claude_root / skill_name))
        if mode in {"all", "pi"}:
            pi_root = home / ".pi" / "agent" / "skills"
            if mode == "pi" or (home / ".pi" / "agent").is_dir():
                destinations.append(("pi", pi_root / skill_name))

    if not destinations:
        typer.echo(
            "No harness skill folders detected under ~/.claude or ~/.pi/agent. "
            "Pass --target <dir> or --harness claude|pi.",
            err=True,
        )
        raise typer.Exit(code=1)

    for label, dest in destinations:
        if dest.exists():
            if not force:
                typer.echo(f"SKIP [{label}]: {dest} already exists (use --force to overwrite).")
                continue
            shutil.rmtree(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(skill_src, dest)
        typer.echo(f"OK [{label}]: installed {skill_name} -> {dest}")


@app.command("export")
def export_cmd(
    course_dir: Annotated[Path, typer.Argument(exists=True, file_okay=False, dir_okay=True)],
    out: Annotated[
        Path | None,
        typer.Option("--out", "-o", help="Write anonymous JSON summary to this file instead of stdout."),
    ] = None,
    db: Annotated[
        Path | None,
        typer.Option("--db", help="Path to SQLite event log (defaults to <course>/.lf/progress.sqlite)."),
    ] = None,
) -> None:
    """Export an anonymous progress summary for Phase 5 classmate testing."""
    try:
        loaded = load_and_validate_course(course_dir)
    except Exception as exc:
        typer.echo(f"FAIL [schema]: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    db_path = db or _default_db_path(course_dir)
    if not db_path.is_file():
        typer.echo(f"No event log found at {db_path}.", err=True)
        raise typer.Exit(code=1)

    summary = export_course_summary(loaded, db_path)
    rendered = serialize_export_summary(summary)

    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(rendered, encoding="utf-8")
        typer.echo(f"Wrote anonymous summary to {out}")
    else:
        typer.echo(rendered.rstrip("\n"))


def main() -> None:
    app()


if __name__ == "__main__":
    main()
