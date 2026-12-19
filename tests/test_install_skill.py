from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from lf.cli import app

runner = CliRunner()


def _make_skill_source(tmp_path: Path, *, with_skill_md: bool = True) -> Path:
    src = tmp_path / "skill-src" / "learning-course-author"
    (src / "references").mkdir(parents=True, exist_ok=True)
    if with_skill_md:
        (src / "SKILL.md").write_text(
            "---\nname: learning-course-author\ndescription: Test skill\n---\n",
            encoding="utf-8",
        )
    (src / "references" / "rules.md").write_text("Rules doc\n", encoding="utf-8")
    return src


def test_install_skill_target_and_force_protection(tmp_path: Path) -> None:
    src = _make_skill_source(tmp_path)
    target_dir = tmp_path / "custom-skills"

    # First install succeeds and copies sibling reference files
    res1 = runner.invoke(
        app,
        ["install-skill", "--source", str(src), "--target", str(target_dir)],
    )
    assert res1.exit_code == 0, res1.output
    installed_md = target_dir / "learning-course-author" / "SKILL.md"
    installed_ref = target_dir / "learning-course-author" / "references" / "rules.md"
    assert installed_md.is_file()
    assert installed_ref.is_file()

    # Mutate installed file; second run without --force skips and preserves mutation
    installed_md.write_text("custom local edit", encoding="utf-8")
    res2 = runner.invoke(
        app,
        ["install-skill", "--source", str(src), "--target", str(target_dir)],
    )
    assert res2.exit_code == 0, res2.output
    assert "SKIP" in res2.output
    assert installed_md.read_text(encoding="utf-8") == "custom local edit"

    # Run with --force overwrites existing destination
    res3 = runner.invoke(
        app,
        ["install-skill", "--source", str(src), "--target", str(target_dir), "--force"],
    )
    assert res3.exit_code == 0, res3.output
    assert "OK" in res3.output
    assert "custom local edit" not in installed_md.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("harness", "expected_rel_dir"),
    [
        ("claude", Path(".claude/skills/learning-course-author")),
        ("pi", Path(".pi/agent/skills/learning-course-author")),
    ],
)
def test_install_skill_harness_claude_and_pi(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    harness: str,
    expected_rel_dir: Path,
) -> None:
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("USERPROFILE", str(fake_home))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))

    src = _make_skill_source(tmp_path)
    res = runner.invoke(
        app,
        ["install-skill", "--source", str(src), "--harness", harness],
    )
    assert res.exit_code == 0, res.output
    dest_md = fake_home / expected_rel_dir / "SKILL.md"
    assert dest_md.is_file()


def test_install_skill_missing_skill_md_errors(tmp_path: Path) -> None:
    src = _make_skill_source(tmp_path, with_skill_md=False)
    target_dir = tmp_path / "custom-skills"

    res = runner.invoke(
        app,
        ["install-skill", "--source", str(src), "--target", str(target_dir)],
    )
    assert res.exit_code == 1
    assert "SKILL.md not found" in res.output
    assert not (target_dir / "learning-course-author").exists()


def test_install_skill_invalid_harness_errors(tmp_path: Path) -> None:
    src = _make_skill_source(tmp_path)
    res = runner.invoke(
        app,
        ["install-skill", "--source", str(src), "--harness", "unknown"],
    )
    assert res.exit_code == 2
    assert "--harness must be one of" in res.output
