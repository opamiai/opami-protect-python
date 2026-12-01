"""Read the fenced blocks of README.md, so tests run the code users copy."""

from pathlib import Path


def read_readme() -> str:
    return (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")


def fenced_blocks(markdown: str) -> list[tuple[str, str]]:
    """Return (language, code) for every ``` fence that starts at the start of a line."""
    blocks: list[tuple[str, str]] = []
    lang: str | None = None
    lines: list[str] = []
    for line in markdown.splitlines():
        if lang is None:
            if line.startswith("```"):
                lang = line[3:].strip()
                lines = []
        elif line.startswith("```"):
            blocks.append((lang, "".join(f"{item}\n" for item in lines)))
            lang = None
        else:
            lines.append(line)
    return blocks


def block_after(markdown: str, heading: str, lang: str) -> str:
    """Return the first block of `lang` after the exact `heading` line, before the next `## ` (or, for a `### ` heading, the next `### `)."""
    lines = markdown.splitlines()
    try:
        start = lines.index(heading) + 1
    except ValueError:
        raise AssertionError(f"heading {heading!r} not found in README") from None
    stops = ("## ", "### ") if heading.startswith("### ") else ("## ",)
    section: list[str] = []
    for line in lines[start:]:
        if line.startswith(stops):
            break
        section.append(line)
    for block_lang, code in fenced_blocks("\n".join(section)):
        if block_lang == lang:
            return code
    raise AssertionError(f"no {lang!r} block after heading {heading!r}")
