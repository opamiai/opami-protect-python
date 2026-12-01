"""Put the real details back into a model answer (private, pure)."""

import re
from collections.abc import Sequence

from opami_protect._results import Placeholder


def restore_text(answer: str, placeholders: Sequence[Placeholder]) -> str:
    """Replace each placeholder in ``answer`` with its real text.

    Exact, case-sensitive match; one pass, longest placeholder first, so
    restored text is never scanned again. Unknown placeholders stay as
    written. When a placeholder string repeats, the first entry wins.
    """
    if not isinstance(answer, str):
        raise TypeError(f"answer must be a str, not {type(answer).__name__}")
    mapping: dict[str, str] = {}
    for p in placeholders:
        if p.placeholder == "":
            continue
        mapping.setdefault(p.placeholder, p.text)
    if not mapping or answer == "":
        return answer
    pattern = re.compile(
        "|".join(re.escape(k) for k in sorted(mapping, key=lambda k: (-len(k), k)))
    )
    return pattern.sub(lambda m: mapping[m.group(0)], answer)
