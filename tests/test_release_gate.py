"""Static gate for R-28 (nothing is published before launch), R-40 (checks before upload) and R-39 (locked build).

The workflow files under ``.github/`` are checked as text and as parsed YAML.
Each check returns a list of problems. The real files must give none, and
mutated copies (made in memory) must give at least one.
"""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
PUBLISH = ".github/workflows/publish.yml"
Files = dict[str, str]

REPO_GATE = "github.repository == 'opamiai/opami-protect-python'"
VAR_GATE = "vars.PYPI_PUBLISH_ENABLED == 'true'"
TAG_GATE = "startsWith(github.ref, 'refs/tags/v')"
PUBLISH_ACTION = "pypa/gh-action-pypi-publish"
UPLOADERS = (
    PUBLISH_ACTION,
    "twine upload",
    "uv publish",
    "hatch publish",
    "poetry publish",
    "flit publish",
)
TOKEN_NAMES = ("PYPI_API_TOKEN", "TWINE_PASSWORD", "TWINE_USERNAME")
PIN = re.compile(r"^[\w.-]+/[\w.-]+(/[\w./-]+)?@[0-9a-f]{40}$")
SHA = "3d3c42e5aac5ba805825da76410c181273ba90b1"


# --- helpers -------------------------------------------------------------


def read_github_files(root: Path) -> Files:
    base = root / ".github"
    return {
        p.relative_to(root).as_posix(): p.read_text(encoding="utf-8")
        for p in sorted(base.rglob("*"))
        if p.is_file()
    }


def load(text: str) -> dict[Any, Any]:
    data = yaml.safe_load(text)
    return data if isinstance(data, dict) else {}


def dump(data: dict[Any, Any]) -> str:
    return yaml.safe_dump(data, sort_keys=False, width=100000)


def workflow_names(files: Files) -> list[str]:
    return [
        n for n in files if n.startswith(".github/workflows/") and n.endswith((".yml", ".yaml"))
    ]


def trigger(data: dict[Any, Any]) -> Any:
    # YAML 1.1 reads the key `on` as the boolean True.
    return data.get("on", data.get(True))


def jobs_of(data: dict[Any, Any]) -> dict[Any, Any]:
    jobs = data.get("jobs")
    return jobs if isinstance(jobs, dict) else {}


def steps_of(job: Any) -> list[dict[Any, Any]]:
    steps = job.get("steps") if isinstance(job, dict) else None
    return [s for s in steps if isinstance(s, dict)] if isinstance(steps, list) else []


def publish_data(files: Files) -> dict[Any, Any] | None:
    return load(files[PUBLISH]) if PUBLISH in files else None


# --- checks 1 to 9 -------------------------------------------------------


def check_triggers(files: Files) -> list[str]:
    data = publish_data(files)
    if data is None:
        return ["triggers: publish.yml is missing"]
    on = trigger(data)
    if not isinstance(on, dict) or set(on) != {"push"}:
        return ["triggers: the only trigger must be push"]
    push = on["push"]
    if not isinstance(push, dict) or set(push) != {"tags"}:
        return ["triggers: push must have exactly one key, tags"]
    tags = push["tags"]
    if (
        not isinstance(tags, list)
        or not tags
        or not all(isinstance(t, str) and t.startswith("v") for t in tags)
    ):
        return ["triggers: every tag pattern must start with v"]
    return []


def check_gate(files: Files) -> list[str]:
    data = publish_data(files)
    if data is None:
        return ["gate: publish.yml is missing"]
    jobs = jobs_of(data)
    problems = [] if jobs else ["gate: publish.yml has no jobs"]
    for name, job in jobs.items():
        cond = job.get("if") if isinstance(job, dict) else None
        for part in (VAR_GATE, REPO_GATE, TAG_GATE):
            if not isinstance(cond, str) or part not in cond:
                problems.append(f"gate: job {name} lacks {part}")
    return problems


def check_credentials(files: Files) -> list[str]:
    problems: list[str] = []
    for name, text in files.items():
        for token in TOKEN_NAMES:
            if token in text:
                problems.append(f"credential: {name} contains {token}")
    for name in workflow_names(files):
        for jname, job in jobs_of(load(files[name])).items():
            for step in steps_of(job):
                if PUBLISH_ACTION not in str(step.get("uses", "")):
                    continue
                if "secrets." in json.dumps(step, default=str):
                    problems.append(f"credential: {name} {jname} uses secrets.")
                with_ = step.get("with")
                if isinstance(with_, dict):
                    for key in ("password", "user"):
                        if key in with_:
                            problems.append(f"credential: {name} {jname} sets {key}")
    if "secrets." in files.get(PUBLISH, ""):
        problems.append("credential: publish.yml references secrets.")
    return problems


def check_no_testpypi(files: Files) -> list[str]:
    problems: list[str] = []
    for name, text in files.items():
        low = text.lower()
        if "test.pypi.org" in low or "testpypi" in low:
            problems.append(f"testpypi: {name} mentions TestPyPI")
    for name in workflow_names(files):
        for jname, job in jobs_of(load(files[name])).items():
            for step in steps_of(job):
                with_ = step.get("with")
                if isinstance(with_, dict) and "repository-url" in with_:
                    problems.append(f"testpypi: {name} {jname} sets repository-url")
    return problems


def check_one_uploader(files: Files) -> list[str]:
    problems: list[str] = []
    for name in workflow_names(files):
        for jname, job in jobs_of(load(files[name])).items():
            if name == PUBLISH and jname == "publish":
                continue
            text = json.dumps(job, default=str)
            problems += [f"uploader: {name} {jname} contains {u}" for u in UPLOADERS if u in text]
    pub = jobs_of(publish_data(files) or {}).get("publish")
    if PUBLISH_ACTION not in json.dumps(pub, default=str):
        problems.append("uploader: the publish job must use the PyPI publish action")
    return problems


def check_permissions(files: Files) -> list[str]:
    data = publish_data(files)
    if data is None:
        return ["permissions: publish.yml is missing"]
    problems: list[str] = []
    if data.get("permissions") != {"contents": "read"}:
        problems.append("permissions: top level must be exactly contents: read")
    for name, job in jobs_of(data).items():
        perms = job.get("permissions") if isinstance(job, dict) else None
        token = perms.get("id-token") if isinstance(perms, dict) else None
        if name == "publish":
            if token != "write":
                problems.append("permissions: publish needs id-token: write")
        elif token is not None:
            problems.append(f"permissions: job {name} must not have id-token")
    return problems


def check_pinned(files: Files) -> list[str]:
    data = publish_data(files)
    if data is None:
        return ["pinned: publish.yml is missing"]
    problems: list[str] = []
    for name, job in jobs_of(data).items():
        for step in steps_of(job):
            uses = step.get("uses")
            if uses is not None and not (isinstance(uses, str) and PIN.match(uses)):
                problems.append(f"pinned: job {name} uses {uses}")
    return problems


SCRIPTS_RUN = re.compile(r"(^|[\s;&|(])(\./)?scripts/")


def check_order(files: Files) -> list[str]:
    data = publish_data(files)
    if data is None:
        return ["order: publish.yml is missing"]
    steps = steps_of(jobs_of(data).get("build"))
    runs = [str(s.get("run", "")) for s in steps]
    uses = [str(s.get("uses", "")) for s in steps]
    upload = next((i for i, u in enumerate(uses) if "upload-artifact" in u), None)
    if upload is None:
        return ["order: build has no upload-artifact step"]
    problems: list[str] = []
    for needle in ("merge-base --is-ancestor", "twine check"):
        idx = next((i for i, r in enumerate(runs) if needle in r), None)
        if idx is None or idx > upload:
            problems.append(f"order: {needle} must run before upload-artifact")
    for job_name, job in jobs_of(data).items():
        for step in steps_of(job):
            if SCRIPTS_RUN.search(str(step.get("run", ""))):
                problems.append(f"order: job {job_name} runs a file under scripts/")
    return problems


PIP_INSTALL = re.compile(r"\bpip3?\s+install\b")
UV_CALL = re.compile(r"\buv\s+(sync|run)\b")
SYNC = "uv sync --locked"
BUILD = "uv run --locked python -m build"
TWINE = "uv run --locked twine check --strict"


def _first(runs: list[str], needle: str) -> int | None:
    return next((i for i, r in enumerate(runs) if needle in r), None)


def check_locked_build(files: Files) -> list[str]:
    data = publish_data(files)
    if data is None:
        return ["locked_build: publish.yml is missing"]
    jobs = jobs_of(data)
    problems: list[str] = []
    for jname, job in jobs.items():
        for step in steps_of(job):
            if PIP_INSTALL.search(str(step.get("run", ""))):
                problems.append(f"locked_build: job {jname} runs pip install")
    steps = steps_of(jobs.get("build"))
    runs = [str(s.get("run", "")) for s in steps]
    if not any(str(s.get("uses", "")).startswith("astral-sh/setup-uv@") for s in steps):
        problems.append("locked_build: build has no astral-sh/setup-uv step")
    for run in runs:
        if UV_CALL.search(run) and "--locked" not in run:
            problems.append(f"locked_build: uv without --locked: {run}")
        if ("python -m build" in run or "twine" in run) and not run.startswith("uv run --locked "):
            problems.append(f"locked_build: needs the uv run --locked prefix: {run}")
    idx = [_first(runs, n) for n in (SYNC, BUILD, TWINE)]
    for needle, i in zip((SYNC, BUILD, TWINE), idx, strict=True):
        if i is None:
            problems.append(f"locked_build: build lacks a step running {needle}")
    if None not in idx and not (idx[0] < idx[1] < idx[2]):  # type: ignore[operator]
        problems.append("locked_build: order must be sync, build, twine check")
    return problems


PYTEST_RUN = re.compile(r"^uv run --locked pytest( -rs)?$")


def _truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() not in ("", "false", "0", "no", "off")
    return bool(value)


def check_release_checks(files: Files) -> list[str]:
    data = publish_data(files)
    if data is None:
        return ["release_checks: publish.yml is missing"]
    steps = steps_of(jobs_of(data).get("build"))
    runs = [str(s.get("run", "")).strip() for s in steps]
    uses = [str(s.get("uses", "")) for s in steps]
    upload = next((i for i, u in enumerate(uses) if "upload-artifact" in u), None)
    problems: list[str] = []
    if upload is None:
        problems.append("release_checks: build has no upload-artifact step")
    for label, pattern in (
        ("ruff check", r"\bruff\s+check\b"),
        ("mypy --strict", r"\bmypy\b.*--strict"),
        ("pytest", r"\bpytest\b"),
    ):
        idx = next((i for i, r in enumerate(runs) if re.search(pattern, r)), None)
        if idx is None:
            problems.append(f"release_checks: build has no {label} step")
        elif upload is not None and idx > upload:
            problems.append(f"release_checks: {label} must run before upload-artifact")
    for run in runs:
        if re.search(r"\bpytest\b", run) and not PYTEST_RUN.match(run):
            problems.append(f"release_checks: pytest must run in full, got: {run}")
    for step in steps:
        if _truthy(step.get("continue-on-error", False)):
            problems.append("release_checks: a build step has continue-on-error")
    return problems


CHECKS: dict[str, Callable[[Files], list[str]]] = {
    "triggers": check_triggers,
    "gate": check_gate,
    "credentials": check_credentials,
    "testpypi": check_no_testpypi,
    "one_uploader": check_one_uploader,
    "permissions": check_permissions,
    "pinned": check_pinned,
    "order": check_order,
    "locked_build": check_locked_build,
    "release_checks": check_release_checks,
}


def run_all(files: Files) -> list[str]:
    return [p for check in CHECKS.values() for p in check(files)]


# --- the real files ------------------------------------------------------


@pytest.fixture(scope="module")
def real_files() -> Files:
    return read_github_files(ROOT)


@pytest.mark.parametrize("name", list(CHECKS))
def test_real_workflows_pass(name: str, real_files: Files) -> None:
    assert CHECKS[name](real_files) == []


def test_publish_workflow_exists(real_files: Files) -> None:
    assert PUBLISH in real_files


# --- mutations: each edit must make a check fail --------------------------


def _mutate(files: Files, edit: Callable[[dict[Any, Any]], None]) -> Files:
    data = copy.deepcopy(load(files[PUBLISH]))
    edit(data)
    return {**files, PUBLISH: dump(data)}


def _add_trigger(key: str, value: Any) -> Callable[[dict[Any, Any]], None]:
    def edit(data: dict[Any, Any]) -> None:
        trigger(data)[key] = value

    return edit


def _add_push_key(key: str) -> Callable[[dict[Any, Any]], None]:
    def edit(data: dict[Any, Any]) -> None:
        trigger(data)["push"][key] = ["main"]

    return edit


def _drop_gate(job: str) -> Callable[[dict[Any, Any]], None]:
    def edit(data: dict[Any, Any]) -> None:
        j = data["jobs"][job]
        j["if"] = j["if"].replace(" && " + VAR_GATE, "")

    return edit


def _add_publish_input(key: str, value: str) -> Callable[[dict[Any, Any]], None]:
    def edit(data: dict[Any, Any]) -> None:
        step = data["jobs"]["publish"]["steps"][-1]
        step.setdefault("with", {})[key] = value

    return edit


def _id_token_to_top(data: dict[Any, Any]) -> None:
    del data["jobs"]["publish"]["permissions"]
    data["permissions"]["id-token"] = "write"


def _id_token_on_build(data: dict[Any, Any]) -> None:
    data["jobs"]["build"]["permissions"] = {"id-token": "write"}


def _unpin(data: dict[Any, Any]) -> None:
    data["jobs"]["build"]["steps"][0]["uses"] = "actions/checkout@v4"


def _short_pin(data: dict[Any, Any]) -> None:
    data["jobs"]["build"]["steps"][0]["uses"] = "actions/checkout@" + SHA[:7]


def _upload_before_checks(data: dict[Any, Any]) -> None:
    steps = data["jobs"]["build"]["steps"]
    steps.insert(0, steps.pop())


def _run_script_step(data: dict[Any, Any]) -> None:
    data["jobs"]["build"]["steps"].insert(0, {"run": "python scripts/anything.py"})


def _build_steps(data: dict[Any, Any]) -> list[dict[Any, Any]]:
    steps: list[dict[Any, Any]] = data["jobs"]["build"]["steps"]
    return steps


def _find(data: dict[Any, Any], key: str, needle: str) -> int:
    return next(i for i, s in enumerate(_build_steps(data)) if needle in str(s.get(key, "")))


def _add_build_run(run: str) -> Callable[[dict[Any, Any]], None]:
    def edit(data: dict[Any, Any]) -> None:
        _build_steps(data).insert(_find(data, "run", "uv sync"), {"run": run})

    return edit


def _pip_in_publish(data: dict[Any, Any]) -> None:
    data["jobs"]["publish"]["steps"].insert(0, {"run": "pip install build"})


def _rewrite_run(needle: str, new: str) -> Callable[[dict[Any, Any]], None]:
    def edit(data: dict[Any, Any]) -> None:
        _build_steps(data)[_find(data, "run", needle)]["run"] = new

    return edit


def _no_setup_uv(data: dict[Any, Any]) -> None:
    del _build_steps(data)[_find(data, "uses", "astral-sh/setup-uv@")]


def _build_before_sync(data: dict[Any, Any]) -> None:
    steps = _build_steps(data)
    a, b = _find(data, "run", "uv sync"), _find(data, "run", "-m build")
    steps[a], steps[b] = steps[b], steps[a]


def _drop_run(needle: str) -> Callable[[dict[Any, Any]], None]:
    def edit(data: dict[Any, Any]) -> None:
        del _build_steps(data)[_find(data, "run", needle)]

    return edit


def _pytest_after_upload(data: dict[Any, Any]) -> None:
    steps = _build_steps(data)
    step = steps.pop(_find(data, "run", "pytest"))
    steps.append(step)


def _continue_on_error(data: dict[Any, Any]) -> None:
    _build_steps(data)[_find(data, "run", "pytest")]["continue-on-error"] = True


WORKFLOW_MUTATIONS: dict[str, Callable[[dict[Any, Any]], None]] = {
    "pull_request": _add_trigger("pull_request", None),
    "workflow_dispatch": _add_trigger("workflow_dispatch", None),
    "schedule": _add_trigger("schedule", [{"cron": "0 0 * * *"}]),
    "branches": _add_push_key("branches"),
    "tags_ignore": _add_push_key("tags-ignore"),
    "drop_var_gate_build": _drop_gate("build"),
    "drop_var_gate_publish": _drop_gate("publish"),
    "password": _add_publish_input("password", "${{ secrets.PYPI_API_TOKEN }}"),
    "user": _add_publish_input("user", "__token__"),
    "testpypi_url": _add_publish_input("repository-url", "https://test.pypi.org/legacy/"),
    "id_token_top_level": _id_token_to_top,
    "id_token_on_build": _id_token_on_build,
    "unpinned": _unpin,
    "short_pin": _short_pin,
    "upload_before_checks": _upload_before_checks,
    "runs_script": _run_script_step,
    "pip_install_step": _add_build_run('python -m pip install "build>=1.2"'),
    "uv_pip_install_step": _add_build_run("uv pip install build"),
    "pip_install_in_publish_job": _pip_in_publish,
    "build_without_locked": _rewrite_run("-m build", "uv run python -m build"),
    "sync_without_locked": _rewrite_run("uv sync", "uv sync"),
    "bare_build": _rewrite_run("-m build", "python -m build"),
    "no_setup_uv": _no_setup_uv,
    "build_before_sync": _build_before_sync,
    "drop_pytest": _drop_run("pytest"),
    "pytest_after_upload": _pytest_after_upload,
    "drop_ruff": _drop_run("ruff check"),
    "drop_mypy": _drop_run("mypy"),
    "pytest_subset": _rewrite_run("pytest", "uv run --locked pytest -rs -k detect"),
    "continue_on_error": _continue_on_error,
}


@pytest.mark.parametrize("name", list(WORKFLOW_MUTATIONS))
def test_workflow_mutation_is_caught(name: str, real_files: Files) -> None:
    mutated = _mutate(real_files, WORKFLOW_MUTATIONS[name])
    assert run_all(mutated) != []


def _second_workflow(step: dict[Any, Any]) -> dict[Any, Any]:
    return {
        "name": "CI",
        "on": {"push": {"branches": ["main"]}},
        "jobs": {"t": {"runs-on": "ubuntu-latest", "steps": [step]}},
    }


@pytest.mark.parametrize(
    "run",
    [
        "twine upload dist/*",
        "uv publish",
        "hatch publish",
        "poetry publish",
        "flit publish",
    ],
)
def test_second_uploader_is_caught(run: str, real_files: Files) -> None:
    files = {
        **real_files,
        ".github/workflows/ci.yml": dump(_second_workflow({"run": run})),
    }
    assert check_one_uploader(files) != []


def test_second_publish_action_is_caught(real_files: Files) -> None:
    step = {"uses": f"{PUBLISH_ACTION}@{SHA}"}
    files = {**real_files, ".github/workflows/ci.yml": dump(_second_workflow(step))}
    assert check_one_uploader(files) != []


@pytest.mark.parametrize(
    ("text", "check"),
    [
        ("password: ${{ secrets.PYPI_API_TOKEN }}", check_credentials),
        ("TWINE_PASSWORD: x", check_credentials),
        ("TWINE_USERNAME: x", check_credentials),
        ("repository-url: https://test.pypi.org/legacy/", check_no_testpypi),
        ("# uploads to TestPyPI", check_no_testpypi),
    ],
)
def test_text_scan_covers_every_file_under_github(
    text: str, check: Callable[[Files], list[str]], real_files: Files
) -> None:
    files = {**real_files, ".github/notes.txt": text}
    assert check(files) != []


def test_removed_workflow_is_caught(real_files: Files) -> None:
    files = {k: v for k, v in real_files.items() if k != PUBLISH}
    assert run_all(files) != []
