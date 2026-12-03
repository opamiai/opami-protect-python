"""Split a long text into overlapping parts (TS-42 §3). Pure: no I/O."""

from __future__ import annotations

from typing import Final

DEFAULT_MAX_CHARS: Final = 20_000
"""Default part size in code points.

It mirrors the production API's ``PROTECT_MAX_TEXT_CHARS`` (Greg, decision
#8167). On-premise users whose ``PROTECT_MAX_TEXT_CHARS`` is lower pass their
own value as ``max_chars``. This is the only place the number appears.
"""

MIN_MAX_CHARS: Final = 1_000
"""The smallest accepted ``max_chars``."""

OVERLAP: Final = 200
"""The largest overlap between two consecutive parts, in code points."""

MIN_OVERLAP: Final = 100
"""The smallest overlap between two consecutive parts, in code points."""

_SENTENCE_ENDS: Final = frozenset(".!?…。！？")


def check_max_chars(value: object) -> int:
    """Return ``value`` as a part size, or raise.

    ``max_chars`` must be an ``int`` (not a ``bool``) of at least 1,000. Pass
    your on-premise ``PROTECT_MAX_TEXT_CHARS`` if it is lower than 20,000.
    Raises ``TypeError`` for another type and ``ValueError`` for a smaller value.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"max_chars must be an int, not {type(value).__name__}")
    if value < MIN_MAX_CHARS:
        raise ValueError(f"max_chars must be at least {MIN_MAX_CHARS}")
    return value


def _is_paragraph_cut(text: str, e: int) -> bool:
    """The text up to ``e`` ends with ``\\n[ \\t\\r]*\\n``."""
    if text[e - 1] != "\n":
        return False
    i = e - 2
    while i >= 0 and text[i] in " \t\r":
        i -= 1
    return i >= 0 and text[i] == "\n"


def _is_sentence_cut(text: str, e: int) -> bool:
    last = text[e - 1]
    if last == "\n":
        return True
    return last.isspace() and e >= 2 and text[e - 2] in _SENTENCE_ENDS


def _is_word_cut(text: str, e: int) -> bool:
    return text[e - 1].isspace()


_TIERS: Final = (_is_paragraph_cut, _is_sentence_cut, _is_word_cut)


def _cut(text: str, s: int, max_chars: int) -> int:
    """The highest cut in ``(s + max_chars // 2, s + max_chars]`` of the first tier that has one."""
    high = s + max_chars
    low = s + max_chars // 2
    for tier in _TIERS:
        for e in range(high, low, -1):
            if tier(text, e):
                return e
    return high


def _next_start(text: str, e: int) -> int:
    """The smallest ``p`` in ``[e - 200, e - 100]`` right after whitespace, else ``e - 200``."""
    for p in range(e - OVERLAP, e - MIN_OVERLAP + 1):
        if text[p - 1].isspace():
            return p
    return e - OVERLAP


def split_text(text: str, max_chars: int) -> list[tuple[int, int]]:
    """Split ``text`` into overlapping code-point ranges ``[s, e)`` of at most ``max_chars``.

    A text of at most ``max_chars`` code points (``""`` included) gives one
    range. Longer texts are cut after a paragraph break, else after a sentence,
    else after a word, else hard at ``max_chars``; consecutive parts overlap by
    100 to 200 code points. ``max_chars`` must already be checked with
    ``check_max_chars``.
    """
    n = len(text)
    ranges: list[tuple[int, int]] = []
    s = 0
    while n - s > max_chars:
        e = _cut(text, s, max_chars)
        ranges.append((s, e))
        s = _next_start(text, e)
    ranges.append((s, n))
    return ranges
