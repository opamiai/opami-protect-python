import inspect
import re

import pytest

import opami_protect
from opami_protect import AsyncOpamiProtect, OpamiProtect

_CLIENTS: list[type] = [OpamiProtect, AsyncOpamiProtect]
_DUNDERS = ("__enter__", "__exit__", "__aenter__", "__aexit__")


def _collect() -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = [
        ("opami_protect", inspect.getdoc(opami_protect) or "")
    ]
    for cls in _CLIENTS:
        names = {"__init__"}
        names.update(n for n, _ in inspect.getmembers(cls) if not n.startswith("_"))
        names.update(n for n in _DUNDERS if hasattr(cls, n))
        pairs.append((cls.__name__, inspect.getdoc(cls) or ""))
        for name in sorted(names):
            member = inspect.getattr_static(cls, name)
            pairs.append((f"{cls.__name__}.{name}", inspect.getdoc(member) or ""))
    return pairs


_PAIRS = _collect()


@pytest.mark.parametrize(("label", "doc"), _PAIRS, ids=[p[0] for p in _PAIRS])
def test_no_public_docstring_names_base_url_env(label: str, doc: str) -> None:
    assert "OPAMI_BASE_URL" not in doc, label


@pytest.mark.parametrize("cls", _CLIENTS, ids=lambda c: c.__name__)
def test_base_url_arg_wording(cls: type) -> None:
    flat = re.sub(r"\s+", " ", inspect.getdoc(cls.__init__) or "")
    assert (
        "base_url: The API base URL. If ``None``, the default "
        "``https://api-protect.opami.ai``." in flat
    )


def test_collects_public_methods() -> None:
    labels = {label for label, _ in _PAIRS}
    for cls, closer in ((OpamiProtect, "close"), (AsyncOpamiProtect, "aclose")):
        for name in ("__init__", "detect", "protect", "base_url", closer):
            assert f"{cls.__name__}.{name}" in labels


def test_env_var_still_works(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPAMI_BASE_URL", "https://staging.example")
    with OpamiProtect(api_key="opk_test") as client:
        assert client.base_url == "https://staging.example"
    with OpamiProtect(
        api_key="opk_test", base_url="https://arg.example"
    ) as client:
        assert client.base_url == "https://arg.example"
