"""The label table of ``POST /v1/detect`` (``labels``): typed objects and pure checks.

A label table keeps the same placeholder for the same private detail across the
calls of one conversation. Opami stores nothing: the caller keeps the table and
sends it back with the next text. Pure: no I/O, no logging. Error messages name
only a path and a type, never a value (the table holds real private details).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any


def _type_name(value: object) -> str:
    return type(value).__name__


@dataclass(frozen=True, kw_only=True)
class LabelEntry:
    """One spelling bound to a placeholder in a label table.

    ``text`` is a real private detail, so it is hidden from ``repr``. Several
    entries can share a placeholder (several spellings of one thing). The first
    entry of a placeholder is the value to put back when you restore. ``type``
    is the detection type of the spelling, or ``None`` when the API sent none.
    """

    placeholder: str
    text: str = field(repr=False)
    type: str | None = None

    def to_dict(self) -> dict[str, str]:
        """The entry as a plain dict, without a ``type`` that is ``None``."""
        out = {"placeholder": self.placeholder, "text": self.text}
        if self.type is not None:
            out["type"] = self.type
        return out


@dataclass(frozen=True, kw_only=True)
class LabelTable:
    """A table of labels for one conversation (``labels`` of ``/v1/detect``).

    ``entries`` are the known spellings in order: the ones you sent, then the
    new ones in text order. ``language`` is the language the API used, or
    ``None`` for a table you have not sent yet. The table holds the real private
    details (each entry's ``text``): store it as carefully as the original text.
    ``LabelTable()`` is the empty table that starts a conversation.
    """

    language: str | None = None
    entries: list[LabelEntry] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """The table as a plain, JSON-serialisable dict (a new copy each time).

        The empty table is ``{}``. ``LabelTable.from_dict(t.to_dict()) == t``.
        """
        out: dict[str, Any] = {}
        if self.language is not None:
            out["language"] = self.language
        if self.entries:
            out["entries"] = [e.to_dict() for e in self.entries]
        return out

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> LabelTable:
        """Read a table from a dict, such as a saved ``to_dict()`` or the API's ``labels``.

        Only Python types are checked; the API checks the limits and the shape of
        each placeholder. Raises ``TypeError`` for a wrong type and ``ValueError``
        for a missing ``placeholder`` or ``text``. Messages name a path and a type,
        never a value.
        """
        return table_from_mapping(data, "labels")

    def __repr__(self) -> str:
        n = len(self.entries)
        return (
            f"LabelTable(language={self.language!r}, entries=<{n} entr{'y' if n == 1 else 'ies'}>)"
        )


def _entry_from_mapping(item: object, path: str) -> LabelEntry:
    if isinstance(item, LabelEntry):
        return item
    if not isinstance(item, Mapping):
        raise TypeError(f"{path} must be a dict or a LabelEntry, not {_type_name(item)}")
    values: dict[str, str] = {}
    for key in ("placeholder", "text"):
        if key not in item:
            raise ValueError(f"{path} is missing {key!r}")
        value = item[key]
        if not isinstance(value, str):
            raise TypeError(f"{path}.{key} must be a str, not {_type_name(value)}")
        values[key] = value
    kind = item.get("type")
    if kind is not None and not isinstance(kind, str):
        raise TypeError(f"{path}.type must be a str, not {_type_name(kind)}")
    return LabelEntry(placeholder=values["placeholder"], text=values["text"], type=kind)


def table_from_mapping(data: object, path: str) -> LabelTable:
    if isinstance(data, LabelTable):
        return data
    if not isinstance(data, Mapping):
        raise TypeError(f"{path} must be a dict or a LabelTable, not {_type_name(data)}")
    language = data.get("language")
    if language is not None and not isinstance(language, str):
        raise TypeError(f"{path}.language must be a str, not {_type_name(language)}")
    raw = data.get("entries")
    if raw is None:
        raw = []
    if not isinstance(raw, (list, tuple)):
        raise TypeError(f"{path}.entries must be a list, not {_type_name(raw)}")
    entries = [_entry_from_mapping(item, f"{path}.entries[{i}]") for i, item in enumerate(raw)]
    return LabelTable(language=language, entries=entries)


def check_labels(labels: object) -> LabelTable | None:
    """Return ``labels`` as a ``LabelTable`` (a fresh copy), or ``None`` when not given.

    ``labels`` is a ``LabelTable`` or a dict such as ``{}`` (a new table) or a saved
    ``to_dict()``. Only Python types are checked.
    """
    if labels is None:
        return None
    table = table_from_mapping(labels, "labels")
    return LabelTable(language=table.language, entries=list(table.entries))
