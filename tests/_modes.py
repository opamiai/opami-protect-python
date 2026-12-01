"""Fixtures shared by test_result_modes.py and test_detect_modes.py (TS-12)."""

from typing import Any

from opami_protect._results import Placeholder

TEXT_EN = "Ana Silva called Rui Costa."
TEXT_PT = "\U0001f4de Ana Silva ligou ao Rui."


def _dets() -> list[dict[str, Any]]:
    return [
        {
            "text": "Ana Silva",
            "type": "person.name.full",
            "start": 2,
            "end": 11,
            "entity_id": "person.name#1",
        },
        {
            "text": "Rui",
            "type": "person.name.first",
            "start": 21,
            "end": 24,
            "entity_id": "person.name#2",
        },
    ]


def _ph(**over: Any) -> dict[str, Any]:
    d: dict[str, Any] = {
        "placeholder": "[PERSON_1]",
        "entity_id": "person.name#1",
        "type": "person.name.full",
        "text": "Ana Silva",
    }
    d.update(over)
    return d


def _rp(**over: Any) -> dict[str, Any]:
    d: dict[str, Any] = {
        "start": 2,
        "end": 11,
        "type": "person.name.full",
        "value": "Maria Lopes",
    }
    d.update(over)
    return d


def _base(**over: Any) -> dict[str, Any]:
    b: dict[str, Any] = {
        "request_id": "r1",
        "model": "protect-v1",
        "detections": _dets(),
        "usage": {"characters": 27, "cost_eur": "0.00005400"},
    }
    b.update(over)
    return b


BODY_PLACEHOLDERS = _base(
    placeholder_text="[PERSON_1] called [PERSON_2].",
    placeholders=[
        _ph(),
        _ph(
            placeholder="[PERSON_2]",
            entity_id="person.name#2",
            text="Rui Costa",
        ),
    ],
)
PH_TEL = Placeholder("[TELÉFONO_1]", "contact.phone#1", "contact.phone", "+34 600 000 000")
BODY_REPLACE = _base(
    replaced_text="\U0001f4de Maria Lopes ligou ao Hugo.",
    replacements=[
        _rp(),
        _rp(start=21, end=24, type="person.name.first", value="Hugo"),
    ],
)
BODY_ALL = {**BODY_PLACEHOLDERS, **BODY_REPLACE}
