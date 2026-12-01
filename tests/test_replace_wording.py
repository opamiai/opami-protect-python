"""TS-31 §3 tests 6-9: replace-mode wording in both detect docstrings."""

import inspect
import re

import pytest

from opami_protect import AsyncOpamiProtect, OpamiProtect

from ._wording import REPLACE_LIVE_SENTENCE, normalise

CLIENTS = [OpamiProtect, AsyncOpamiProtect]


def doc(client: type) -> str:
    text = inspect.getdoc(client.detect)
    assert text is not None
    return text


def entry(text: str, name: str) -> str:
    match = re.search(rf"^ {{0,4}}{name}: (.*?)(?=^ {{0,4}}\w+: |\n\n|\Z)", text, re.S | re.M)
    assert match is not None
    return normalise(match.group(1))


@pytest.mark.parametrize("client", CLIENTS)
def test_docstring_has_canonical_sentence(client: type) -> None:
    assert normalise(REPLACE_LIVE_SENTENCE) in normalise(doc(client))


@pytest.mark.parametrize("client", CLIENTS)
def test_seed_and_locale_say_replace_mode_only(client: type) -> None:
    text = doc(client)
    for name in ("seed", "locale"):
        assert "replace mode only" in entry(text, name).lower()


def test_docstrings_identical() -> None:
    assert doc(OpamiProtect) == doc(AsyncOpamiProtect)


@pytest.mark.parametrize("client", CLIENTS)
def test_docstring_has_no_limits_or_private_beta(client: type) -> None:
    text = doc(client)
    for banned in ("50", "128", "beta"):
        assert banned not in text


def test_sentence_uses_multiplication_sign() -> None:
    assert "live in 7 languages" in REPLACE_LIVE_SENTENCE
    assert "beta" not in REPLACE_LIVE_SENTENCE
    assert "2×" in REPLACE_LIVE_SENTENCE
    assert "2x" not in REPLACE_LIVE_SENTENCE
