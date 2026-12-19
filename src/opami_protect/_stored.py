"""Check a stored placeholder list and turn it into ``Placeholder`` objects."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Final

from ._labels import LabelTable, table_from_mapping
from ._results import Placeholder

PLACEHOLDER_KEYS: Final = ("placeholder", "entity_id", "type", "text")


def table_placeholders(table: LabelTable) -> list[Placeholder]:
    """The placeholder list of a label table, in table order (the first entry of a label wins)."""
    return [
        Placeholder(placeholder=e.placeholder, entity_id="", type=e.type or "", text=e.text)
        for e in table.entries
    ]


def placeholders_from_stored(items: object) -> list[Placeholder]:
    """Return a fresh list of ``Placeholder`` from a stored list.

    ``items`` is a list (or tuple) of ``Placeholder`` objects or dicts with the
    string keys ``placeholder``, ``entity_id``, ``type`` and ``text``; other
    keys are ignored. Order, duplicates and empty strings are kept as given.
    Error messages name only an index, a key and a type, never a value.

    A ``LabelTable``, or a dict in its shape (``{}`` or ``{"language": ..., "entries": [...]}``),
    is also accepted: its entries are the list, in table order.
    """
    if isinstance(items, LabelTable) or (
        isinstance(items, Mapping) and (not items or "entries" in items or "language" in items)
    ):
        return table_placeholders(table_from_mapping(items, "labels"))
    if isinstance(items, (str, bytes, bytearray, Mapping)) or not isinstance(items, Iterable):
        raise TypeError(
            "placeholders must be a list of Placeholder objects or dicts, "
            f"not {type(items).__name__}"
        )
    result: list[Placeholder] = []
    for i, item in enumerate(items):
        if isinstance(item, Placeholder):
            for key in PLACEHOLDER_KEYS:
                value = getattr(item, key)
                if not isinstance(value, str):
                    raise TypeError(
                        f"placeholders[{i}].{key} must be a str, not {type(value).__name__}"
                    )
            result.append(item)
        elif isinstance(item, Mapping):
            read: list[str] = []
            for key in PLACEHOLDER_KEYS:
                if key not in item:
                    raise ValueError(f"placeholders[{i}] is missing {key!r}")
                value = item[key]
                if not isinstance(value, str):
                    raise TypeError(
                        f"placeholders[{i}].{key} must be a str, not {type(value).__name__}"
                    )
                read.append(value)
            result.append(
                Placeholder(placeholder=read[0], entity_id=read[1], type=read[2], text=read[3])
            )
        else:
            raise TypeError(
                f"placeholders[{i}] must be a Placeholder or a dict, not {type(item).__name__}"
            )
    return result
