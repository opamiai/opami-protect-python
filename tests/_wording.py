"""Canonical wording shared by the docstring test and the README test."""

REPLACE_LIVE_SENTENCE = (
    "Replace mode is live in 7 languages and billed at 2× the price of the other modes. "
    "It swaps each private detail for a realistic fake one, and the SDK "
    "cannot put the real details back."
)


def normalise(s: str) -> str:
    """Collapse every whitespace run to one space and strip."""
    return " ".join(s.split())
