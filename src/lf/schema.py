from __future__ import annotations

import ipaddress
import re
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlparse

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    StringConstraints,
    field_validator,
    model_validator,
)

KEBAB_ID_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
KebabId = Annotated[str, StringConstraints(pattern=KEBAB_ID_RE.pattern)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SkillSpec(StrictModel):
    id: KebabId
    title: str = Field(min_length=1)
    requires: list[KebabId] = Field(default_factory=list)

    @field_validator("requires")
    @classmethod
    def unique_requires(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("requires must not contain duplicate skill IDs")
        return value


class CourseSpec(StrictModel):
    id: KebabId
    title: str = Field(min_length=1)
    language: Literal["java"] = "java"
    jdk: int = Field(ge=17, le=25)
    skills: list[SkillSpec] = Field(min_length=1)
    levels: list[str] = Field(min_length=1)

    @field_validator("skills")
    @classmethod
    def unique_skill_ids(cls, value: list[SkillSpec]) -> list[SkillSpec]:
        seen: set[str] = set()
        for skill in value:
            if skill.id in seen:
                raise ValueError(f"Duplicate skill ID in course.yaml: {skill.id}")
            seen.add(skill.id)
        return value

    @field_validator("levels")
    @classmethod
    def unique_level_paths(cls, value: list[str]) -> list[str]:
        normalized = [Path(p).as_posix() for p in value]
        if len(set(normalized)) != len(normalized):
            raise ValueError("Duplicate level paths in course.yaml")
        return normalized

    @model_validator(mode="after")
    def validate_skill_graph(self) -> CourseSpec:
        skill_ids = {s.id for s in self.skills}
        adjacency: dict[str, list[str]] = {s.id: [] for s in self.skills}
        in_degree: dict[str, int] = {s.id: 0 for s in self.skills}

        for skill in self.skills:
            for req in skill.requires:
                if req not in skill_ids:
                    raise ValueError(
                        f"Skill '{skill.id}' has unknown prerequisite '{req}'"
                    )
                if req == skill.id:
                    raise ValueError(f"Skill '{skill.id}' cannot require itself")
                adjacency[req].append(skill.id)
                in_degree[skill.id] += 1

        # Kahn's topological sort to detect cycles
        queue = [sid for sid, deg in in_degree.items() if deg == 0]
        visited = 0
        while queue:
            current = queue.pop()
            visited += 1
            for nxt in adjacency[current]:
                in_degree[nxt] -= 1
                if in_degree[nxt] == 0:
                    queue.append(nxt)

        if visited != len(self.skills):
            raise ValueError("Skill prerequisite graph contains a cycle")

        return self


class ResourceSpec(StrictModel):
    url: HttpUrl
    why: str = Field(min_length=1)
    human_checked: bool = False

    @field_validator("url")
    @classmethod
    def reject_non_public_hosts(cls, value: HttpUrl) -> HttpUrl:
        parsed = urlparse(str(value))
        host = (parsed.hostname or "").lower()
        if not host or host in {"localhost", "metadata.google.internal"}:
            raise ValueError(f"Disallowed resource host: {host}")
        try:
            ip = ipaddress.ip_address(host)
            if (
                ip.is_private
                or ip.is_loopback
                or ip.is_link_local
                or ip.is_multicast
                or ip.is_reserved
                or ip.is_unspecified
            ):
                raise ValueError(f"Disallowed resource IP address: {host}")
        except ValueError as exc:
            if "Disallowed resource" in str(exc):
                raise
        return value


class ChallengeSpec(StrictModel):
    id: KebabId
    type: Literal["code"] = "code"
    xp: int = Field(gt=0, le=10_000)
    core: bool = False
    tests_reviewed: bool = False
    hints: list[str] | None = Field(default=None, min_length=1)

    @field_validator("hints")
    @classmethod
    def non_empty_hint_strings(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        for idx, hint in enumerate(value):
            if not hint.strip():
                raise ValueError(f"Hint at index {idx} must not be blank")
        return value


class LevelSpec(StrictModel):
    id: KebabId
    title: str = Field(min_length=1)
    skill: KebabId
    resources: list[ResourceSpec] = Field(default_factory=list)
    challenges: list[ChallengeSpec] = Field(min_length=1)

    @field_validator("challenges")
    @classmethod
    def unique_level_challenge_ids(
        cls, value: list[ChallengeSpec]
    ) -> list[ChallengeSpec]:
        seen: set[str] = set()
        for ch in value:
            if ch.id in seen:
                raise ValueError(f"Duplicate challenge ID in level: {ch.id}")
            seen.add(ch.id)
        return value


class LoadedCourse(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    root: Path
    course: CourseSpec
    levels: dict[str, LevelSpec]


def _load_yaml(path: Path) -> dict:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"{path} must contain a YAML mapping at the top level")
    return raw


def load_and_validate_course(course_dir: Path) -> LoadedCourse:
    root = course_dir.resolve()
    course_path = root / "course.yaml"
    if not course_path.is_file():
        raise FileNotFoundError(f"Missing course.yaml at {course_path}")

    course = CourseSpec.model_validate(_load_yaml(course_path))

    levels: dict[str, LevelSpec] = {}
    skill_to_levels: dict[str, list[str]] = {s.id: [] for s in course.skills}
    skill_challenge_counts: dict[str, int] = {s.id: 0 for s in course.skills}
    seen_challenge_ids: set[str] = set()

    for rel_path in course.levels:
        level_path = (root / rel_path).resolve()
        if not level_path.is_file():
            raise FileNotFoundError(f"Missing level file: {rel_path}")

        level = LevelSpec.model_validate(_load_yaml(level_path))
        levels[rel_path] = level

        if level.skill not in skill_to_levels:
            raise ValueError(
                f"Level '{level.id}' ({rel_path}) references unknown skill '{level.skill}'"
            )
        skill_to_levels[level.skill].append(rel_path)

        for ch in level.challenges:
            if ch.id in seen_challenge_ids:
                raise ValueError(
                    f"Challenge ID '{ch.id}' is not globally unique across course"
                )
            seen_challenge_ids.add(ch.id)
            skill_challenge_counts[level.skill] += 1

            challenge_dir = root / "challenges" / ch.id
            if not challenge_dir.is_dir():
                raise ValueError(
                    f"Challenge '{ch.id}' missing folder challenges/{ch.id}/"
                )

    # Cross-reference rule: 1-to-1 bijection between levels and skills
    for skill_id, bound_levels in skill_to_levels.items():
        if len(bound_levels) == 0:
            raise ValueError(f"Skill '{skill_id}' is not bound by any level")
        if len(bound_levels) > 1:
            raise ValueError(
                f"Skill '{skill_id}' is bound by multiple levels: {bound_levels}"
            )

    # Cross-reference rule: every skill needs at least 2 challenges for reviewability
    for skill_id, count in skill_challenge_counts.items():
        if count < 2:
            raise ValueError(
                f"Skill '{skill_id}' has {count} challenge(s); expected at least 2"
            )

    return LoadedCourse(root=root, course=course, levels=levels)
