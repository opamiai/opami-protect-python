"""TS-42 §4: SessionMap.merge and commit (pure), from hand-made Protected parts."""

from __future__ import annotations

import copy
from collections.abc import Callable, Sequence
from decimal import Decimal

import pytest

from opami_protect import OpamiProtectError
from opami_protect._protect import Protected
from opami_protect._restore import restore_text
from opami_protect._results import Detection, Placeholder, Usage
from opami_protect._session_map import (
    LABEL_RE,
    Merged,
    SessionMap,
    is_edge_span,
    parse_label,
)
from opami_protect._split import split_text

PERSON = "person.name"
ORG = "organization.name"
SENTINEL = "Zq9SentinelName"

# (spelling, type, group, LAB)
Row = tuple[str, str, str, str]


def usage(n: int) -> Usage:
    return Usage(characters=n, cost_eur=Decimal("0.0001") * n)


def fake(text: str, rng: tuple[int, int], table: Sequence[Row], rid: str = "r") -> Protected:
    """Answer like the API (TS-42 §1) for the part ``rng`` of ``text``.

    Every occurrence of every spelling is a span; overlapping spans form one
    interval with the label of its first span by (start, end); labels count
    from 1 per LAB in rendering order; ``group`` is the entity id.
    """
    s, e = rng
    local = text[s:e]
    found: dict[tuple[int, int, str], tuple[str, str]] = {}
    for spelling, kind, group, lab in table:
        i = local.find(spelling)
        while i != -1:
            found.setdefault((i, i + len(spelling), kind), (group, lab))
            i = local.find(spelling, i + 1)
    spans = sorted(found)
    labels: dict[str, str] = {}
    counters: dict[str, int] = {}
    placeholders: list[Placeholder] = []
    pieces: list[str] = []
    pos = 0
    k = 0
    while k < len(spans):
        start, end, kind = spans[k]
        group, lab = found[spans[k]]
        stop = end
        k += 1
        while k < len(spans) and spans[k][0] < stop:
            stop = max(stop, spans[k][1])
            k += 1
        if group not in labels:
            counters[lab] = counters.get(lab, 0) + 1
            labels[group] = f"[{lab}_{counters[lab]}]"
            placeholders.append(Placeholder(labels[group], group, kind, local[start:end]))
        pieces.append(local[pos:start])
        pieces.append(labels[group])
        pos = stop
    pieces.append(local[pos:])
    detections = [
        Detection(text=local[a:b], type=t, start=a, end=b, entity_id=found[(a, b, t)][0])
        for a, b, t in spans
    ]
    return Protected(
        text="".join(pieces),
        placeholders=placeholders,
        detections=detections,
        usage=usage(len(local)),
        request_id=rid,
    )


def det(local: str, spelling: str, kind: str, eid: str, nth: int = 0) -> Detection:
    """A detection of the ``nth`` occurrence of ``spelling`` in the part text ``local``."""
    i = -1
    for _ in range(nth + 1):
        i = local.index(spelling, i + 1)
    return Detection(text=spelling, type=kind, start=i, end=i + len(spelling), entity_id=eid)


def part(detections: list[Detection], placeholders: list[Placeholder], n: int = 1) -> Protected:
    return Protected(
        text="", placeholders=placeholders, detections=detections, usage=usage(n), request_id="r"
    )


def sent(text: str, max_chars: int) -> list[tuple[int, int]]:
    ranges = split_text(text, max_chars)
    if len(ranges) == 1:
        return ranges
    return [(s, e) for s, e in ranges if not text[s:e].isspace()]


def run(
    smap: SessionMap, text: str, ranges: list[tuple[int, int]], results: list[Protected]
) -> Merged:
    merged, pending = smap.merge(text, ranges, results)
    smap.commit(pending)
    return merged


def protect(smap: SessionMap, text: str, table: Sequence[Row], max_chars: int = 1000) -> Merged:
    ranges = sent(text, max_chars)
    results = [fake(text, r, table) for r in ranges]
    merged = run(smap, text, ranges, results)
    assert restore_text(merged.text, smap.placeholders()) == text
    return merged


def snapshot(smap: SessionMap) -> tuple[object, ...]:
    return (
        copy.deepcopy(smap.entities),
        list(smap.alias.items()),
        dict(smap.counters),
    )


ANA: Row = ("Ana Silva", PERSON, "e1", "PERSON")
BRUNO: Row = ("Bruno Costa", PERSON, "e2", "PERSON")


# --- shift and check -------------------------------------------------------


def test_offsets_are_shifted_to_full_text() -> None:
    text = "x " * 700 + "Ana Silva met Bruno Costa. " + "y " * 700
    smap = SessionMap()
    merged = protect(smap, text, [ANA, BRUNO])
    assert len(sent(text, 1000)) > 1
    assert [(d.start, d.end, d.text) for d in merged.detections] == [
        (text.index("Ana Silva"), text.index("Ana Silva") + 9, "Ana Silva"),
        (text.index("Bruno Costa"), text.index("Bruno Costa") + 11, "Bruno Costa"),
    ]
    for d in merged.detections:
        assert text[d.start : d.end] == d.text
    assert [d.entity_id for d in merged.detections] == ["s1", "s2"]


def bad_text() -> Detection:
    return Detection(text=SENTINEL, type=PERSON, start=0, end=3, entity_id="e1")


def beyond_part() -> Detection:
    return Detection(text=SENTINEL, type=PERSON, start=0, end=len(SENTINEL) + 1, entity_id="e1")


def reversed_span() -> Detection:
    return Detection(text="", type=PERSON, start=3, end=2, entity_id="e1")


def negative() -> Detection:
    return Detection(text=SENTINEL[:2], type=PERSON, start=-1, end=1, entity_id="e1")


@pytest.mark.parametrize("make", [bad_text, beyond_part, reversed_span, negative])
def test_invalid_detection_raises(make: Callable[[], Detection]) -> None:
    text = SENTINEL + " " + SENTINEL
    good = Detection(text=SENTINEL, type=PERSON, start=0, end=len(SENTINEL), entity_id="e1")
    ph = Placeholder("[PERSON_1]", "e1", PERSON, SENTINEL)
    smap = SessionMap()
    rng = (0, len(SENTINEL))
    with pytest.raises(OpamiProtectError) as info:
        smap.merge(text, [rng], [part([good, make()], [ph])])
    assert str(info.value) == "invalid detect response: detections[1]"
    assert SENTINEL not in str(info.value)
    assert SENTINEL not in repr(info.value)
    assert smap.entities == []


def test_offsets_outside_a_later_part_raise() -> None:
    text = "a" * 1500
    ranges = split_text(text, 1000)
    local = text[ranges[1][0] : ranges[1][1]]
    d = Detection(text="a", type=PERSON, start=len(local), end=len(local) + 1, entity_id="e1")
    with pytest.raises(OpamiProtectError) as info:
        SessionMap().merge(text, ranges, [part([], []), part([d], [])])
    assert str(info.value) == "invalid detect response: detections[0]"


# --- dedup, edges, intervals -----------------------------------------------


def test_exact_duplicates_in_overlap_give_one_span() -> None:
    text = "a" * 850 + " Ana Silva " + "b" * 137 + " " + "c" * 700
    ranges = sent(text, 1000)
    assert len(ranges) == 2
    s2 = ranges[1][0]
    assert s2 <= text.index("Ana Silva") < ranges[0][1] - 9
    smap = SessionMap()
    merged = protect(smap, text, [ANA])
    assert len(merged.detections) == 1
    assert merged.text.count("[PERSON_1]") == 1
    assert len(smap.entities) == 1


def test_name_cut_by_hard_border_is_one_interval() -> None:
    text = "x" * 997 + "Mariana" + "y" * 1500
    ranges = sent(text, 1000)
    assert ranges[0] == (0, 1000)
    s2, e2 = ranges[1]
    p1 = part(
        [Detection(text="Mar", type=PERSON, start=997, end=1000, entity_id="a")],
        [Placeholder("[PERSON_1]", "a", PERSON, "Mar")],
    )
    p2 = part(
        [det(text[s2:e2], "Mariana", PERSON, "b")],
        [Placeholder("[PERSON_1]", "b", PERSON, "Mariana")],
    )
    p3 = part([], [])
    smap = SessionMap()
    merged = run(smap, text, ranges, [p1, p2, p3])
    assert [p.text for p in smap.placeholders()] == ["Mariana"]
    assert merged.text.count("[PERSON_1]") == 1
    assert [(d.text, d.entity_id) for d in merged.detections] == [("Mariana", "s1")]
    assert restore_text(merged.text, smap.placeholders()) == text


def test_word_tier_border_end_side() -> None:
    text = "w" * 993 + " " + "Ana Silva" + " " + "z" * 1200
    ranges = sent(text, 1000)
    cut = text.index("Silva")
    assert ranges[0] == (0, cut)
    assert text[:cut].endswith("Ana ")
    s2, e2 = ranges[1]
    assert s2 < text.index("Ana Silva")
    local1 = text[:cut]
    ana = det(local1, "Ana", PERSON, "a")
    assert ana.end == cut - 1
    p1 = part([ana], [Placeholder("[PERSON_1]", "a", PERSON, "Ana")])
    p2 = part(
        [det(text[s2:e2], "Ana Silva", PERSON, "b")],
        [Placeholder("[PERSON_1]", "b", PERSON, "Ana Silva")],
    )
    assert is_edge_span(text, 0, cut, ana.start, ana.end)
    rest = [part([], []) for _ in ranges[2:]]
    smap = SessionMap()
    merged = run(smap, text, ranges, [p1, p2, *rest])
    assert [p.text for p in smap.placeholders()] == ["Ana Silva"]
    assert [d.text for d in merged.detections] == ["Ana Silva"]
    assert restore_text(merged.text, smap.placeholders()) == text


def test_word_tier_border_start_side() -> None:
    text = "w" * 796 + " " + "Ana Silva" + " " + "w" * 192 + " " + "z" * 1200
    ranges = sent(text, 1000)
    assert ranges[0] == (0, 1000)
    s2, e2 = ranges[1]
    assert s2 == text.index("Silva")
    p1 = part(
        [det(text[:1000], "Ana Silva", PERSON, "a")],
        [Placeholder("[PERSON_1]", "a", PERSON, "Ana Silva")],
    )
    silva = det(text[s2:e2], "Silva", PERSON, "b")
    assert silva.start == 0
    assert is_edge_span(text, s2, e2, silva.start, silva.end)
    p2 = part([silva], [Placeholder("[PERSON_1]", "b", PERSON, "Silva")])
    rest = [part([], []) for _ in ranges[2:]]
    smap = SessionMap()
    merged = run(smap, text, ranges, [p1, p2, *rest])
    assert [p.text for p in smap.placeholders()] == ["Ana Silva"]
    assert [d.text for d in merged.detections] == ["Ana Silva"]
    assert restore_text(merged.text, smap.placeholders()) == text


def test_outer_borders_never_make_an_edge_span() -> None:
    text = "Ana " + "x" * 1500 + " Silva"
    n = len(text)
    # The first range starts at the text's start: local start 0 is not an edge.
    assert not is_edge_span(text, 0, 1000, 0, 3)
    # The last range ends at the text's end.
    assert not is_edge_span(text, 800, n, n - 800 - 5, n - 800)
    # A single range covers both outer borders.
    assert not is_edge_span(text, 0, n, 0, 3)
    assert not is_edge_span(text, 0, n, n - 5, n)
    # Inner borders do.
    assert is_edge_span(text, 0, 1000, 990, 1000)
    assert is_edge_span(text, 800, n, 0, 5)
    assert not is_edge_span(text, 800, n, 10, 15)


def test_outer_border_spans_win_like_any_other() -> None:
    # Within the first part, "Ana" at local start 0 overlaps "Ana Silva": with
    # no edge flag it sorts first, exactly as the API picks its label.
    text = "Ana Silva " + "x" * 1500
    ranges = sent(text, 1000)
    p1 = part(
        [
            Detection(text="Ana", type=PERSON, start=0, end=3, entity_id="a"),
            Detection(text="Ana Silva", type=PERSON, start=0, end=9, entity_id="b"),
        ],
        [Placeholder("[PERSON_1]", "a", PERSON, "Ana")],
    )
    rest = [part([], []) for _ in ranges[1:]]
    merged = run(SessionMap(), text, ranges, [p1, *rest])
    assert [p.text for p in merged.placeholders] == ["Ana"]
    assert len(merged.detections) == 2


def test_skipped_middle_part() -> None:
    text = "Ana Silva went home. " + " " * 3000 + "Then Bruno Costa came. Ana Silva too."
    ranges = sent(text, 1000)
    assert len(ranges) == 2
    assert ranges[0][0] == 0 and ranges[1][1] == len(text)
    assert ranges[1][0] > ranges[0][1]
    smap = SessionMap()
    merged = protect(smap, text, [ANA, BRUNO])
    starts = [d.start for d in merged.detections]
    assert starts == [
        text.index("Ana Silva"),
        text.index("Bruno Costa"),
        text.rindex("Ana Silva"),
    ]
    assert [p.placeholder for p in merged.placeholders] == ["[PERSON_1]", "[PERSON_2]"]
    assert merged.text.count("[PERSON_1]") == 2


def test_overlapping_spans_merge_touching_do_not() -> None:
    text = "Ana Silva Lda and CarlaBruno"
    table: list[Row] = [
        ("Ana Silva", PERSON, "p", "PERSON"),
        ("Silva Lda", ORG, "o", "ORG"),
        ("Carla", PERSON, "c", "PERSON"),
        ("Bruno", PERSON, "b", "PERSON"),
    ]
    rng = (0, len(text))
    api = fake(text, rng, table)
    merged = run(SessionMap(), text, [rng], [api])
    assert merged.text == api.text
    assert merged.text == "[PERSON_1] and [PERSON_2][PERSON_3]"
    assert [p.text for p in merged.placeholders] == ["Ana Silva", "Carla", "Bruno"]


def test_same_spelling_in_parts_one_and_three() -> None:
    text = "Ana Silva " + "x " * 1200 + "Ana Silva"
    ranges = sent(text, 1000)
    assert len(ranges) >= 3
    smap = SessionMap()
    merged = protect(smap, text, [ANA])
    assert [p.placeholder for p in merged.placeholders] == ["[PERSON_1]"]
    assert merged.text.count("[PERSON_1]") == 2


# --- linking and numbering -------------------------------------------------


def test_alias_grouped_in_part_one_links_later_part() -> None:
    text = "Ana Silva and Dr. Silva. " + "x " * 600 + "Dr. Silva alone."
    ranges = sent(text, 1000)
    assert len(ranges) == 2
    (s1, e1), (s2, e2) = ranges
    local1, local2 = text[s1:e1], text[s2:e2]
    p1 = part(
        [det(local1, "Ana Silva", PERSON, "a"), det(local1, "Dr. Silva", PERSON, "a")],
        [Placeholder("[PERSON_1]", "a", PERSON, "Ana Silva")],
    )
    p2 = part(
        [det(local2, "Dr. Silva", PERSON, "z")],
        [Placeholder("[PERSON_1]", "z", PERSON, "Dr. Silva")],
    )
    smap = SessionMap()
    merged = run(smap, text, ranges, [p1, p2])
    assert [p.placeholder for p in smap.placeholders()] == ["[PERSON_1]"]
    assert merged.text.count("[PERSON_1]") == 3
    assert smap.alias[(PERSON, "Dr. Silva")] == 0


def test_new_value_gets_next_counter_and_labels_never_change() -> None:
    smap = SessionMap()
    first = protect(smap, "Ana Silva wrote.", [ANA])
    before = smap.placeholders()
    second = protect(smap, "Bruno Costa and Ana Silva.", [BRUNO, ANA])
    assert first.text == "[PERSON_1] wrote."
    assert second.text == "[PERSON_2] and [PERSON_1]."
    after = smap.placeholders()
    assert after[: len(before)] == before
    assert [p.entity_id for p in after] == ["s1", "s2"]
    assert smap.counters == {"PERSON": 2}
    third = protect(smap, "Carla Dias.", [("Carla Dias", PERSON, "c", "PERSON")])
    assert third.text == "[PERSON_3]."
    labels = [p.placeholder for p in smap.placeholders()]
    assert len(labels) == len(set(labels))
    assert smap.placeholders()[:2] == after


def test_localised_label_gets_its_own_counter() -> None:
    smap = SessionMap()
    protect(smap, "Ana Silva wrote.", [ANA])
    merged = protect(smap, "Bruno Costa escreveu.", [("Bruno Costa", PERSON, "b", "PESSOA")])
    assert merged.text == "[PESSOA_1] escreveu."
    assert smap.counters == {"PERSON": 1, "PESSOA": 1}
    # A known spelling keeps its label whatever the part's language.
    again = protect(smap, "Ana Silva escreveu.", [("Ana Silva", PERSON, "a", "PESSOA")])
    assert again.text == "[PERSON_1] escreveu."


def test_placeholders_copy_in_session_order() -> None:
    smap = SessionMap()
    protect(smap, "Bruno Costa, Ana Silva.", [ANA, BRUNO])
    got = smap.placeholders()
    assert got == [
        Placeholder("[PERSON_1]", "s1", PERSON, "Bruno Costa"),
        Placeholder("[PERSON_2]", "s2", PERSON, "Ana Silva"),
    ]
    got.clear()
    assert len(smap.placeholders()) == 2
    merged = protect(smap, "Ana Silva only.", [ANA])
    assert [p.placeholder for p in merged.placeholders] == ["[PERSON_2]"]


# --- purity ----------------------------------------------------------------


def test_merge_leaves_map_unchanged_until_commit() -> None:
    smap = SessionMap()
    protect(smap, "Ana Silva wrote.", [ANA])
    before = snapshot(smap)
    text = "Bruno Costa and Ana Silva."
    rng = (0, len(text))
    merged, pending = smap.merge(text, [rng], [fake(text, rng, [BRUNO, ANA])])
    assert snapshot(smap) == before
    assert [p.placeholder for p in merged.placeholders] == ["[PERSON_1]", "[PERSON_2]"]
    smap.commit(pending)
    assert len(smap.entities) == 2


def test_failed_merge_leaves_map_unchanged() -> None:
    smap = SessionMap()
    protect(smap, "Ana Silva wrote.", [ANA])
    before = snapshot(smap)
    text = "Bruno Costa and Carla Dias."
    rng = (0, len(text))
    good = det(text, "Bruno Costa", PERSON, "b")
    bad = det(text, "Carla Dias", PERSON, "c")
    with pytest.raises(OpamiProtectError):
        smap.merge(
            text,
            [rng],
            [
                part(
                    [good, bad],
                    [
                        Placeholder("[PERSON_1]", "b", PERSON, "Bruno Costa"),
                        Placeholder("PERSON_2", "c", PERSON, "Carla Dias"),
                    ],
                )
            ],
        )
    assert snapshot(smap) == before


def test_stale_commit_is_refused() -> None:
    smap = SessionMap()
    text = "Ana Silva."
    rng = (0, len(text))
    _, pending_a = smap.merge(text, [rng], [fake(text, rng, [ANA])])
    _, pending_b = smap.merge(text, [rng], [fake(text, rng, [ANA])])
    smap.commit(pending_a)
    with pytest.raises(RuntimeError):
        smap.commit(pending_b)
    assert len(smap.entities) == 1


def test_determinism() -> None:
    text = "Ana Silva and Bruno Costa. " + "x " * 900 + "Bruno Costa, Ana Silva."
    table = [ANA, BRUNO]

    def once() -> tuple[object, ...]:
        smap = SessionMap()
        merged = protect(smap, text, table)
        return (merged, snapshot(smap))

    assert once() == once()


def test_usage_is_the_sum() -> None:
    text = "x " * 1500
    ranges = sent(text, 1000)
    results = [fake(text, r, []) for r in ranges]
    merged, _ = SessionMap().merge(text, ranges, results)
    assert merged.usage.characters == sum(e - s for s, e in ranges)
    assert merged.usage.cost_eur == sum((r.usage.cost_eur for r in results), Decimal("0"))
    assert isinstance(merged.usage.cost_eur, Decimal)


# --- invalid responses -----------------------------------------------------


BAD_LABELS = [
    "PERSON_1",
    "[person_1]",
    "[PERSON_0]",
    "[PERSON]",
    "[_1]",
    "[PERSON_1]\n",
    "[1A_1]",
    f"[{SENTINEL}]",
]


@pytest.mark.parametrize("label", BAD_LABELS)
def test_bad_label_format(label: str) -> None:
    text = "Ana Silva."
    rng = (0, len(text))
    p = part(
        [det(text, "Ana Silva", PERSON, "a")],
        [Placeholder("[ORG_1]", "x", ORG, "none"), Placeholder(label, "a", PERSON, "Ana Silva")],
    )
    with pytest.raises(OpamiProtectError) as info:
        SessionMap().merge(text, [rng], [p])
    assert str(info.value) == "invalid detect response: placeholders[1].placeholder"
    assert SENTINEL not in str(info.value)


def test_interval_without_placeholder_entity() -> None:
    text = SENTINEL + " wrote."
    rng = (0, len(text))
    p = part(
        [det(text, SENTINEL, PERSON, "a")],
        [Placeholder("[PERSON_1]", "other", PERSON, SENTINEL)],
    )
    with pytest.raises(OpamiProtectError) as info:
        SessionMap().merge(text, [rng], [p])
    assert str(info.value) == "invalid detect response: placeholders"
    assert SENTINEL not in str(info.value)


def test_label_regex() -> None:
    assert LABEL_RE.pattern == r"^\[([A-Z][A-Z0-9_]*)_([1-9][0-9]*)\]$"
    assert parse_label("[PERSON_NAME_12]") == ("PERSON_NAME", 12)
    assert parse_label("[PESSOA_1]") == ("PESSOA", 1)
    assert parse_label("[PERSON_1]\n") is None


# --- single part equals the API --------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Nothing private here.",
        "Ana Silva met Bruno Costa; Ana Silva left. Write to ana@example.pt.",
        "Ana Silva Lda and AnaBruno, and Bruno.",
        "😀 Ana Silva 😀 Bruno Costa 😀",
    ],
)
def test_single_part_equals_api(text: str) -> None:
    table: list[Row] = [
        ANA,
        BRUNO,
        ("ana@example.pt", "contact.email", "m", "EMAIL"),
        ("Silva Lda", ORG, "o", "ORG"),
        ("Bruno", PERSON, "b2", "PERSON"),
    ]
    rng = (0, len(text))
    api = fake(text, rng, table)
    smap = SessionMap()
    merged = run(smap, text, [rng], [api])
    assert merged.text == api.text
    assert [(p.placeholder, p.type, p.text) for p in merged.placeholders] == [
        (p.placeholder, p.type, p.text) for p in api.placeholders
    ]


def test_merged_repr_hides_text() -> None:
    smap = SessionMap()
    merged = protect(smap, SENTINEL + " Ana Silva", [ANA, (SENTINEL, PERSON, "s", "PERSON")])
    assert SENTINEL not in repr(merged)
    assert SENTINEL not in repr(smap)
