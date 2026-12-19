from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from lf.schema import load_and_validate_course


def _write_yaml(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def _make_valid_course(tmp_path: Path) -> Path:
    course_dir = tmp_path / "java-trees"
    _write_yaml(
        course_dir / "course.yaml",
        {
            "id": "java-trees",
            "title": "Java Trees",
            "language": "java",
            "jdk": 17,
            "skills": [
                {"id": "tree-traversal", "title": "Tree traversal", "requires": []},
                {
                    "id": "bst-operations",
                    "title": "BST operations",
                    "requires": ["tree-traversal"],
                },
            ],
            "levels": [
                "levels/01-traversals.yaml",
                "levels/02-search-trees.yaml",
            ],
        },
    )

    _write_yaml(
        course_dir / "levels/01-traversals.yaml",
        {
            "id": "traversals",
            "title": "Tree traversals",
            "skill": "tree-traversal",
            "resources": [
                {
                    "url": "https://example.com/traversals",
                    "why": "Visual walkthrough",
                    "human_checked": False,
                }
            ],
            "challenges": [
                {"id": "inorder", "type": "code", "xp": 100, "core": True},
                {"id": "preorder", "type": "code", "xp": 100, "core": False},
            ],
        },
    )

    _write_yaml(
        course_dir / "levels/02-search-trees.yaml",
        {
            "id": "search-trees",
            "title": "BST operations",
            "skill": "bst-operations",
            "resources": [],
            "challenges": [
                {"id": "bst-insert", "type": "code", "xp": 100, "core": True},
                {"id": "bst-search", "type": "code", "xp": 100, "core": False},
            ],
        },
    )

    for cid in ("inorder", "preorder", "bst-insert", "bst-search"):
        (course_dir / "challenges" / cid).mkdir(parents=True, exist_ok=True)

    return course_dir


def test_valid_course_passes(tmp_path: Path) -> None:
    course_dir = _make_valid_course(tmp_path)
    loaded = load_and_validate_course(course_dir)
    assert loaded.course.id == "java-trees"
    assert set(loaded.levels.keys()) == {
        "levels/01-traversals.yaml",
        "levels/02-search-trees.yaml",
    }


def test_rejects_skill_cycle(tmp_path: Path) -> None:
    course_dir = _make_valid_course(tmp_path)
    course_yaml = course_dir / "course.yaml"
    data = yaml.safe_load(course_yaml.read_text(encoding="utf-8"))
    data["skills"][0]["requires"] = ["bst-operations"]
    _write_yaml(course_yaml, data)

    with pytest.raises(ValueError, match="cycle"):
        load_and_validate_course(course_dir)


def test_rejects_self_loop_prerequisite(tmp_path: Path) -> None:
    course_dir = _make_valid_course(tmp_path)
    course_yaml = course_dir / "course.yaml"
    data = yaml.safe_load(course_yaml.read_text(encoding="utf-8"))
    data["skills"][0]["requires"] = ["tree-traversal"]
    _write_yaml(course_yaml, data)

    with pytest.raises(ValueError, match="cannot require itself"):
        load_and_validate_course(course_dir)


def test_rejects_duplicate_challenge_ids_across_levels(tmp_path: Path) -> None:
    course_dir = _make_valid_course(tmp_path)
    level_two = course_dir / "levels/02-search-trees.yaml"
    data = yaml.safe_load(level_two.read_text(encoding="utf-8"))
    data["challenges"][0]["id"] = "inorder"
    _write_yaml(level_two, data)

    with pytest.raises(ValueError, match="not globally unique"):
        load_and_validate_course(course_dir)


def test_rejects_duplicate_skill_binding_across_levels(tmp_path: Path) -> None:
    course_dir = _make_valid_course(tmp_path)
    level_two = course_dir / "levels/02-search-trees.yaml"
    data = yaml.safe_load(level_two.read_text(encoding="utf-8"))
    data["skill"] = "tree-traversal"
    _write_yaml(level_two, data)

    with pytest.raises(ValueError, match="multiple levels"):
        load_and_validate_course(course_dir)


def test_rejects_unbound_skill_bijection_violation(tmp_path: Path) -> None:
    course_dir = _make_valid_course(tmp_path)
    course_yaml = course_dir / "course.yaml"
    data = yaml.safe_load(course_yaml.read_text(encoding="utf-8"))
    data["skills"].append(
        {"id": "tree-metrics", "title": "Tree metrics", "requires": ["bst-operations"]}
    )
    _write_yaml(course_yaml, data)

    with pytest.raises(ValueError, match="not bound by any level"):
        load_and_validate_course(course_dir)


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://127.0.0.1:8080/secret",
        "http://localhost/admin",
        "http://169.254.169.254/latest/meta-data/",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://10.0.0.5/internal",
        "http://192.168.1.1/router",
    ],
)
def test_rejects_ssrf_resource_urls(tmp_path: Path, bad_url: str) -> None:
    course_dir = _make_valid_course(tmp_path)
    level_one = course_dir / "levels/01-traversals.yaml"
    data = yaml.safe_load(level_one.read_text(encoding="utf-8"))
    data["resources"] = [
        {"url": bad_url, "why": "SSRF probe", "human_checked": False}
    ]
    _write_yaml(level_one, data)

    with pytest.raises(ValueError, match="Disallowed resource"):
        load_and_validate_course(course_dir)
