from __future__ import annotations

import hashlib
import ipaddress
import re
import socket
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from urllib.parse import urljoin, urlparse

from lf.runner import JavaRunner, RunResult
from lf.schema import ChallengeSpec, LoadedCourse, load_and_validate_course

Severity = Literal["error", "warn"]


@dataclass(frozen=True)
class ValidationFinding:
    severity: Severity
    rule: str
    file: str
    message: str
    fix_hint: str


@dataclass
class ValidationReport:
    course_id: str
    findings: list[ValidationFinding] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not any(f.severity == "error" for f in self.findings)

    def add_error(self, rule: str, file: str, message: str, fix_hint: str) -> None:
        self.findings.append(
            ValidationFinding(
                severity="error",
                rule=rule,
                file=file,
                message=message,
                fix_hint=fix_hint,
            )
        )

    def add_warn(self, rule: str, file: str, message: str, fix_hint: str) -> None:
        self.findings.append(
            ValidationFinding(
                severity="warn",
                rule=rule,
                file=file,
                message=message,
                fix_hint=fix_hint,
            )
        )


def _normalize_java_tokens(source: str) -> str:
    """Strip comments and collapse whitespace to catch trivial Starter/Solution clones."""
    no_block = re.sub(r"/\*.*?\*/", " ", source, flags=re.DOTALL)
    no_line = re.sub(r"//[^\n]*", " ", no_block)
    return " ".join(no_line.split())


def _is_blocked_ip(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return True
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def _host_resolves_to_blocked_ip(hostname: str) -> bool:
    if not hostname or hostname.lower() in {"localhost", "metadata.google.internal"}:
        return True
    try:
        ipaddress.ip_address(hostname)
        return _is_blocked_ip(hostname)
    except ValueError:
        pass

    try:
        infos = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
    except OSError:
        return False

    for info in infos:
        addr = info[4][0]
        if _is_blocked_ip(str(addr)):
            return True
    return False


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _probe_url_once(url: str, timeout_s: float) -> tuple[int | None, str | None, str | None]:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        return None, None, f"Unsupported scheme: {parsed.scheme}"
    host = (parsed.hostname or "").lower()
    if _host_resolves_to_blocked_ip(host):
        return None, None, f"Blocked host/IP: {host}"

    opener = urllib.request.build_opener(_NoRedirectHandler())
    headers = {"User-Agent": "lf-validator/0.2 (+local-first-course-check)"}

    for method in ("HEAD", "GET"):
        req = urllib.request.Request(url, method=method, headers=headers)
        try:
            with opener.open(req, timeout=timeout_s) as resp:
                code = resp.getcode()
                location = resp.headers.get("Location")
                return code, location, None
        except urllib.error.HTTPError as exc:
            code = exc.code
            location = exc.headers.get("Location") if exc.headers else None
            if method == "HEAD" and code in {405, 501}:
                continue
            return code, location, None
        except Exception as exc:
            if method == "HEAD":
                continue
            return None, None, str(exc)

    return None, None, "Request failed"


def check_resource_url(
    url: str,
    *,
    timeout_s: float = 5.0,
    max_redirects: int = 4,
) -> tuple[Literal["ok", "warn", "fail"], str]:
    """Validate a resource URL with redirect cap, SSRF guard, and single retry on 403/429/5xx."""
    current = url
    code: int | None = None
    err: str | None = None

    for _ in range(max_redirects + 1):
        code, location, err = _probe_url_once(current, timeout_s=timeout_s)
        if err:
            return "warn", f"Link check error for {url}: {err}"
        if code is not None and 300 <= code < 400 and location:
            current = urljoin(current, location)
            continue
        break

    if code is not None and 200 <= code < 400:
        return "ok", f"HTTP {code}"

    if code in {404, 410}:
        return "fail", f"HTTP {code} (dead resource)"

    # Single retry for 403/429/5xx or transient non-HTTP responses
    retry_code, _, retry_err = _probe_url_once(current, timeout_s=timeout_s)
    if retry_code is not None and 200 <= retry_code < 400:
        return "ok", f"HTTP {retry_code} after retry"
    if retry_code in {404, 410}:
        return "fail", f"HTTP {retry_code} after retry"

    detail = f"HTTP {retry_code}" if retry_code is not None else (retry_err or err or "unknown error")
    return "warn", f"Unchecked after retry ({detail})"


def _validate_single_challenge(
    course_root: Path,
    level_path: str,
    challenge: ChallengeSpec,
    runner: JavaRunner | None,
) -> list[ValidationFinding]:
    findings: list[ValidationFinding] = []
    ch_dir = course_root / "challenges" / challenge.id
    rel_dir = f"challenges/{challenge.id}"

    starter = ch_dir / "Starter.java"
    solution = ch_dir / "Solution.java"
    test_file = ch_dir / "SolutionTest.java"
    wrong_dir = ch_dir / "wrong"

    for required in (starter, solution, test_file):
        if not required.is_file():
            findings.append(
                ValidationFinding(
                    severity="error",
                    rule="challenge_files",
                    file=f"{rel_dir}/{required.name}",
                    message=f"Missing required file {required.name} for challenge '{challenge.id}'.",
                    fix_hint=f"Create {rel_dir}/{required.name} before running lf validate.",
                )
            )

    if not wrong_dir.is_dir():
        findings.append(
            ValidationFinding(
                severity="error",
                rule="wrong_solutions",
                file=f"{rel_dir}/wrong",
                message=f"Missing wrong/ directory for challenge '{challenge.id}'.",
                fix_hint=f"Add at least one broken Java solution under {rel_dir}/wrong/.",
            )
        )
        return findings

    wrong_files = sorted(wrong_dir.glob("*.java"))
    if not wrong_files:
        findings.append(
            ValidationFinding(
                severity="error",
                rule="wrong_solutions",
                file=f"{rel_dir}/wrong",
                message=f"wrong/ directory for challenge '{challenge.id}' is empty.",
                fix_hint=f"Add a subtly broken *.java solution in {rel_dir}/wrong/ so tests prove discrimination.",
            )
        )

    if findings:
        return findings

    # Non-trivial diff check: Solution.java should not be a no-op copy of Starter.java
    starter_norm = _normalize_java_tokens(starter.read_text(encoding="utf-8"))
    solution_norm = _normalize_java_tokens(solution.read_text(encoding="utf-8"))
    starter_hash = hashlib.sha256(starter_norm.encode("utf-8")).hexdigest()
    solution_hash = hashlib.sha256(solution_norm.encode("utf-8")).hexdigest()
    if starter_hash == solution_hash:
        findings.append(
            ValidationFinding(
                severity="error",
                rule="reference_nontrivial",
                file=f"{rel_dir}/Solution.java",
                message="Solution.java is identical to Starter.java after stripping comments/whitespace.",
                fix_hint="Implement the reference solution in Solution.java so it differs from Starter.java.",
            )
        )

    if runner is None:
        return findings

    # 1. Starter must compile and fail tests (never treat compile_error as failed tests)
    starter_res: RunResult = runner.run_challenge([starter], [test_file])
    if starter_res.status == "compile_error":
        findings.append(
            ValidationFinding(
                severity="error",
                rule="starter_compiles",
                file=f"{rel_dir}/Starter.java",
                message=f"Starter.java failed to compile: {starter_res.stderr.strip()[:240]}",
                fix_hint="Fix Starter.java syntax/signatures so it compiles cleanly against SolutionTest.java.",
            )
        )
    elif starter_res.status == "timeout":
        findings.append(
            ValidationFinding(
                severity="error",
                rule="starter_fails",
                file=f"{rel_dir}/Starter.java",
                message="Starter.java timed out while running tests.",
                fix_hint="Remove infinite loops or blocking calls from Starter.java.",
            )
        )
    elif starter_res.status == "passed":
        findings.append(
            ValidationFinding(
                severity="error",
                rule="starter_fails",
                file=f"{rel_dir}/Starter.java",
                message="Starter.java passed SolutionTest.java; tests do not reject unimplemented starter code.",
                fix_hint="Strengthen assertions in SolutionTest.java so Starter.java fails.",
            )
        )
    elif starter_res.status != "failed":
        findings.append(
            ValidationFinding(
                severity="error",
                rule="starter_fails",
                file=f"{rel_dir}/Starter.java",
                message=f"Unexpected runner status '{starter_res.status}' for Starter.java.",
                fix_hint="Check JUnit standalone jar path and JDK compatibility via lf doctor.",
            )
        )

    # 2. Reference solution must pass
    sol_res: RunResult = runner.run_challenge([solution], [test_file])
    if sol_res.status != "passed":
        findings.append(
            ValidationFinding(
                severity="error",
                rule="reference_passes",
                file=f"{rel_dir}/Solution.java",
                message=f"Solution.java did not pass tests (status={sol_res.status}).",
                fix_hint="Fix Solution.java or SolutionTest.java so the reference solution passes all tests.",
            )
        )

    # 3. Every wrong/* solution must fail (not pass)
    for wrong_file in wrong_files:
        wrong_res: RunResult = runner.run_challenge([wrong_file], [test_file])
        if wrong_res.status == "passed":
            findings.append(
                ValidationFinding(
                    severity="error",
                    rule="wrong_fails",
                    file=f"{rel_dir}/wrong/{wrong_file.name}",
                    message=f"{wrong_file.name} passed SolutionTest.java; test suite missed this bug.",
                    fix_hint=f"Add a test case in SolutionTest.java that catches the defect in {wrong_file.name}.",
                )
            )

    if not challenge.tests_reviewed:
        findings.append(
            ValidationFinding(
                severity="warn",
                rule="tests_reviewed",
                file=level_path,
                message=f"Challenge '{challenge.id}' has tests_reviewed=false; runtime will refuse XP until reviewed.",
                fix_hint=f"Review {rel_dir}/SolutionTest.java and set tests_reviewed: true.",
            )
        )

    return findings


def validate_course(
    course_dir: Path,
    *,
    runner: JavaRunner | None = None,
    offline: bool = False,
    max_workers: int = 4,
    link_timeout_s: float = 5.0,
) -> ValidationReport:
    """Run schema, cross-reference, Java runner, and optional link checks."""
    loaded: LoadedCourse = load_and_validate_course(course_dir)
    report = ValidationReport(course_id=loaded.course.id)

    challenge_tasks: list[tuple[str, ChallengeSpec]] = []
    resource_tasks: list[tuple[str, str, bool]] = []

    for rel_path, level in loaded.levels.items():
        for ch in level.challenges:
            challenge_tasks.append((rel_path, ch))
        for res in level.resources:
            resource_tasks.append((rel_path, str(res.url), res.human_checked))

    workers = max(1, min(max_workers, len(challenge_tasks) + len(resource_tasks) or 1))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        challenge_futures = [
            pool.submit(
                _validate_single_challenge,
                loaded.root,
                rel_path,
                ch,
                runner,
            )
            for rel_path, ch in challenge_tasks
        ]

        link_futures = {}
        if not offline:
            for rel_path, url, human_checked in resource_tasks:
                fut = pool.submit(check_resource_url, url, timeout_s=link_timeout_s)
                link_futures[fut] = (rel_path, url, human_checked)

        for fut in as_completed(challenge_futures):
            report.findings.extend(fut.result())

        for fut, (rel_path, url, human_checked) in link_futures.items():
            verdict, detail = fut.result()
            if verdict == "fail":
                report.add_error(
                    rule="resource_links",
                    file=rel_path,
                    message=f"Dead resource link {url}: {detail}",
                    fix_hint="Replace the broken URL or remove the resource entry.",
                )
            elif verdict == "warn":
                report.add_warn(
                    rule="resource_links",
                    file=rel_path,
                    message=f"Resource link {url}: {detail}",
                    fix_hint="Verify the URL manually in a browser and set human_checked: true if valid.",
                )
            elif not human_checked:
                report.add_warn(
                    rule="human_checked",
                    file=rel_path,
                    message=f"Resource {url} is reachable ({detail}) but human_checked=false.",
                    fix_hint="Open the link and set human_checked: true if you would send it to a friend.",
                )

    return report


def format_validation_report(report: ValidationReport) -> str:
    """Format findings with file, rule, and one-line fix hint for agent fix loops."""
    if not report.findings:
        return f"PASS: {report.course_id} (0 errors, 0 warnings)"

    lines: list[str] = []
    errors = sum(1 for f in report.findings if f.severity == "error")
    warns = sum(1 for f in report.findings if f.severity == "warn")
    header = "PASS" if errors == 0 else "FAIL"
    lines.append(f"{header}: {report.course_id} ({errors} error(s), {warns} warning(s))")

    for f in sorted(report.findings, key=lambda x: (x.severity != "error", x.file, x.rule)):
        tag = "ERR " if f.severity == "error" else "WARN"
        lines.append(f"  [{tag}] {f.file} ({f.rule}): {f.message} -> Fix: {f.fix_hint}")

    return "\n".join(lines)
