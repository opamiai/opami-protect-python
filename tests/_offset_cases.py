r"""Shared code-point offset table (TS-10); reused by T-21.

Every non-ASCII character is a ``\u``/``\U`` escape so no editor or formatter
can normalise it. Offsets are hard-coded. Each row is
(text, code-point length, [(detected text, start, end)], utf16-or-utf8 starts
that must differ from the code-point starts, "u16" or "u8").
"""

# Precomposed e-acute.
_JOSE = "Jos\u00e9"
_ZOE = "Zo\u00eb"
_CONCEICAO = "Concei\u00e7\u00e3o"
_FAMILY = "\U0001f469\u200d\U0001f469\u200d\U0001f467"
_FLAG = "\U0001f1f5\U0001f1f9"
_JOSE_DECOMPOSED = "Jose\u0301"
_MULLER = "M\u00fcller"
_CJK = "\u7530\u4e2d\u592a\u90ce"

# (text, len(text), detections as (text, start, end), wrong-unit starts, unit)
OFFSET_CASES: list[tuple[str, int, list[tuple[str, int, int]], list[int], str]] = [
    (
        f"{_JOSE} lives in Faro",
        18,
        [(_JOSE, 0, 4), ("Faro", 14, 18)],
        [0, 15],
        "u8",
    ),
    (
        f"\U0001f4de Call {_ZOE} at +351 912 345 678",
        30,
        [(_ZOE, 7, 10), ("+351 912 345 678", 14, 30)],
        [8, 15],
        "u16",
    ),
    (
        f"{_FAMILY} Fam\u00edlia {_CONCEICAO}, {_FLAG} Lisboa",
        34,
        [(_CONCEICAO, 14, 23), ("Lisboa", 28, 34)],
        [17, 33],
        "u16",
    ),
    (
        f"{_JOSE_DECOMPOSED} {_MULLER}",
        12,
        [(_JOSE_DECOMPOSED, 0, 5), (_MULLER, 6, 12)],
        [0, 7],
        "u8",
    ),
    (
        f"{_CJK}\u3055\u3093\u3078",
        7,
        [(_CJK, 0, 4)],
        [0],
        "u8",
    ),
]
