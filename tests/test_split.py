"""TS-42 §3: split_text and check_max_chars (pure)."""

from __future__ import annotations

import pytest

from opami_protect._split import (
    DEFAULT_MAX_CHARS,
    MIN_MAX_CHARS,
    MIN_OVERLAP,
    OVERLAP,
    check_max_chars,
    split_text,
)

SENTINEL = "Zq9SentinelValue"


def check_invariants(text: str, max_chars: int, ranges: list[tuple[int, int]]) -> None:
    assert ranges[0][0] == 0
    assert ranges[-1][1] == len(text)
    for s, e in ranges:
        assert 0 <= s <= e <= len(text)
        assert e - s <= max_chars
    for (s1, e1), (s2, _e2) in zip(ranges, ranges[1:], strict=False):
        assert s2 > s1
        assert e1 - OVERLAP <= s2 <= e1 - MIN_OVERLAP
        if any(text[p - 1].isspace() for p in range(e1 - OVERLAP, e1 - MIN_OVERLAP + 1)):
            assert text[s2 - 1].isspace()
            assert not any(text[p - 1].isspace() for p in range(e1 - OVERLAP, s2))
        else:
            assert s2 == e1 - OVERLAP


def test_constants() -> None:
    assert DEFAULT_MAX_CHARS == 20_000
    assert MIN_MAX_CHARS == 1_000
    assert OVERLAP == 200
    assert MIN_OVERLAP == 100


@pytest.mark.parametrize("text", ["", "a", "x" * 1000, "word " * 200])
def test_short_text_is_one_range(text: str) -> None:
    assert split_text(text, 1000) == [(0, len(text))]


def test_paragraph_beats_sentence_word_and_hard() -> None:
    # A paragraph break early in the window, later sentence and word cuts.
    text = "a" * 600 + "\n \t\n" + "b" * 100 + ". " + "c" * 100 + " " + "d" * 2000
    ranges = split_text(text, 1000)
    assert ranges[0] == (0, 604)
    check_invariants(text, 1000, ranges)


def test_paragraph_with_crlf() -> None:
    text = "a" * 700 + "\r\n\r\n" + "b" * 2000
    assert split_text(text, 1000)[0] == (0, 704)


def test_highest_paragraph_cut_wins() -> None:
    text = "a" * 600 + "\n\n" + "b" * 100 + "\n\n" + "c" * 2000
    assert split_text(text, 1000)[0] == (0, 704)


def test_sentence_beats_word_and_hard() -> None:
    text = "a" * 600 + "! " + "b" * 100 + " " + "c" * 2000
    assert split_text(text, 1000)[0] == (0, 602)


@pytest.mark.parametrize("mark", list(".!?…。！？"))
def test_each_sentence_end(mark: str) -> None:
    text = "a" * 700 + mark + " " + "b" * 2000
    assert split_text(text, 1000)[0] == (0, 702)


def test_single_newline_is_sentence_tier() -> None:
    text = "a" * 600 + "\n" + "b" * 100 + " " + "c" * 2000
    assert split_text(text, 1000)[0] == (0, 601)


def test_word_beats_hard() -> None:
    text = "a" * 600 + " " + "b" * 100 + " " + "c" * 2000
    assert split_text(text, 1000)[0] == (0, 702)


def test_hard_cut() -> None:
    text = "a" * 3000
    ranges = split_text(text, 1000)
    assert ranges[0] == (0, 1000)
    assert ranges[1][0] == 800
    check_invariants(text, 1000, ranges)


def test_cut_only_in_upper_half() -> None:
    # Whitespace at or before s + max_chars // 2 is not a cut.
    text = "a" * 498 + "\n\n" + "b" * 3000
    assert split_text(text, 1000)[0] == (0, 1000)


def test_overlap_starts_after_whitespace() -> None:
    text = "a" * 850 + " " + "b" * 148 + " " + "c" * 2000
    ranges = split_text(text, 1000)
    assert ranges[0] == (0, 1000)
    assert ranges[1][0] == 851
    check_invariants(text, 1000, ranges)


def test_overlap_takes_smallest_whitespace_position() -> None:
    text = "a" * 820 + " " + "b" * 20 + " " + "c" * 157 + " " + "d" * 2000
    ranges = split_text(text, 1000)
    assert ranges[0] == (0, 1000)
    assert ranges[1][0] == 821


def test_overlap_without_whitespace_is_200() -> None:
    text = "a" * 850 + " " + "b" * 3000
    ranges = split_text(text, 1000)
    assert ranges[0] == (0, 851)
    assert ranges[1][0] == 651


@pytest.mark.parametrize(
    "text",
    [
        "a" * 5000,
        "lorem ipsum dolor " * 400,
        "One sentence. Two sentences! Three? " * 300,
        "Para one.\n\nPara two line.\nMore text here " * 200,
        " " * 4000,
        "\n" * 4000,
        ("word " * 30 + "\n\n") * 100,
        "😀" * 3500,
        "a😀 " * 1500,
    ],
)
@pytest.mark.parametrize("max_chars", [1000, 1001, 1500, 2345])
def test_invariants(text: str, max_chars: int) -> None:
    check_invariants(text, max_chars, split_text(text, max_chars))


def test_sixty_thousand_chars_give_at_most_four_parts() -> None:
    for text in ["a" * 60_000, ("word " * 2000)[:60_000], ("Sentence here. " * 4000)[:60_000]]:
        ranges = split_text(text, DEFAULT_MAX_CHARS)
        assert len(ranges) <= 4
        check_invariants(text, DEFAULT_MAX_CHARS, ranges)


def test_emoji_count_as_one_code_point() -> None:
    text = "😀" * 1000
    assert split_text(text, 1000) == [(0, 1000)]
    ranges = split_text("😀" * 1001, 1000)
    assert ranges == [(0, 1000), (800, 1001)]


@pytest.mark.parametrize("value", [True, False, 1.5, "20000", None, 2000.0])
def test_check_max_chars_type_error(value: object) -> None:
    with pytest.raises(TypeError) as info:
        check_max_chars(value)
    assert "max_chars" in str(info.value)
    assert type(value).__name__ in str(info.value)


def test_check_max_chars_value_error() -> None:
    with pytest.raises(ValueError) as info:
        check_max_chars(999)
    assert "max_chars" in str(info.value)
    assert "999" not in str(info.value)


def test_check_max_chars_accepts() -> None:
    assert check_max_chars(1000) == 1000
    assert check_max_chars(DEFAULT_MAX_CHARS) == DEFAULT_MAX_CHARS


def test_messages_carry_no_value() -> None:
    with pytest.raises(TypeError) as info:
        check_max_chars(SENTINEL)
    assert SENTINEL not in str(info.value)
    assert SENTINEL not in repr(info.value)
    with pytest.raises(TypeError) as info:
        check_max_chars("20000")
    assert "20000" not in str(info.value)
