"""T-74: jobs on self-hosted runners never run code from a fork pull request."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
GUARD = (
    "github.event_name != 'pull_request' || "
    "github.event.pull_request.head.repo.full_name == github.repository"
)
SELF_HOSTED_LABELS = {"self-hosted", "opami-ci", "opami-root"}


def _labels(runs_on: Any) -> set[str]:
    if isinstance(runs_on, str):
        return {runs_on}
    if isinstance(runs_on, list):
        return {str(x) for x in runs_on}
    return {str(runs_on)}  # expression or mapping: treat conservatively


def self_hosted_jobs(workflow: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        name: job
        for name, job in workflow.get("jobs", {}).items()
        if _labels(job.get("runs-on")) & SELF_HOSTED_LABELS
        or "runner" in str(job.get("runs-on"))
        or "matrix" in str(job.get("runs-on"))
    }


def guard_problems(workflow: dict[str, Any]) -> list[str]:
    problems = []
    for name, job in self_hosted_jobs(workflow).items():
        condition = str(job.get("if", "")).replace("${{", "").replace("}}", "")
        if GUARD not in " ".join(condition.split()):
            problems.append(name)
    return problems


def _load(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text())
    assert isinstance(data, dict)
    return data


@pytest.mark.parametrize("path", sorted(WORKFLOWS.glob("*.y*ml")), ids=lambda p: p.name)
def test_every_self_hosted_job_has_fork_guard(path: Path) -> None:
    assert guard_problems(_load(path)) == []


def test_ci_has_self_hosted_jobs() -> None:
    assert self_hosted_jobs(_load(WORKFLOWS / "ci.yml"))


def test_guard_check_catches_missing_guard() -> None:
    wf = {"jobs": {"a": {"runs-on": ["self-hosted", "opami-ci"]}}}
    assert guard_problems(wf) == ["a"]
    wf["jobs"]["a"]["if"] = GUARD
    assert guard_problems(wf) == []
