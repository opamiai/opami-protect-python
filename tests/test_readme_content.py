import ast
import re

import opami_protect
from tests._readme import fenced_blocks, read_readme
from tests._wording import REPLACE_LIVE_SENTENCE, normalise

HEADINGS = [
    "Install",
    "Quickstart",
    "Long texts and many documents",
    "Keep the same labels across a conversation",
    "Async",
    "Detect",
    "Choose what stays visible",
    "Output modes",
    "Errors and retries",
    "Privacy",
    "The model",
    "Licence",
    "Links",
]

PSEUDONYM_SENTENCE = (
    "Placeholders are pseudonymisation, not anonymity: a detail the model did not "
    "detect stays in the text as written."
)


def section(name: str) -> str:
    readme = read_readme()
    marker = f"\n## {name}\n"
    assert marker in readme, f"heading {name!r} not found"
    return readme.split(marker, 1)[1].split("\n## ", 1)[0]


def missing(text: str, needles: list[str]) -> list[str]:
    return [needle for needle in needles if needle not in text]


def test_install_licence_links() -> None:
    readme = read_readme()
    assert any(
        lang == "bash" and "pip install opami-protect" in code
        for lang, code in fenced_blocks(readme)
    )
    assert "MIT" in section("Licence")
    links = section("Links")
    assert "https://github.com/opamiai/opami-protect-python" in links
    assert "https://pypi.org/project/opami-protect/" in links


def test_headings_in_order() -> None:
    lines = read_readme().splitlines()
    assert lines[0] == "# opami-protect"
    in_fence = False
    h1: list[str] = []
    h2: list[str] = []
    for line in lines:
        if line.startswith("```"):
            in_fence = not in_fence
        elif not in_fence:
            if line.startswith("# "):
                h1.append(line)
            elif line.startswith("## "):
                h2.append(line[3:])
    assert h1 == ["# opami-protect"]
    assert h2 == HEADINGS


def test_forbidden_names_with_lines() -> None:
    hits = [
        f"README.md:{number}"
        for number, line in enumerate(read_readme().splitlines(), start=1)
        for word in ("base_url", "OPAMI_BASE_URL", "_transport")
        if word in line
    ]
    assert hits == []


def test_python_blocks_parse() -> None:
    for lang, code in fenced_blocks(read_readme()):
        if lang == "python":
            ast.parse(code)


def test_imported_names_are_exported() -> None:
    readme = read_readme()
    exported = set(opami_protect.__all__)
    names: set[str] = set()
    for lang, code in fenced_blocks(readme):
        if lang != "python":
            continue
        for node in ast.walk(ast.parse(code)):
            if isinstance(node, ast.ImportFrom) and node.module == "opami_protect":
                names.update(alias.name for alias in node.names)
    for match in re.finditer(r"\bopami_protect\.([A-Za-z_]\w*)", readme):
        names.add(match.group(1))
    assert names
    assert sorted(names - exported) == []


def test_no_type_ignore_or_cast() -> None:
    for _lang, code in fenced_blocks(read_readme()):
        assert "type: ignore" not in code
        assert "cast(" not in code


def test_links_are_https() -> None:
    readme = read_readme()
    urls = re.findall(r"\]\(([^)\s]+)\)", readme) + re.findall(
        r"(?<![(\w])\w+://[^\s)>`\"']+", readme
    )
    urls += re.findall(r"\b(?:http|ftp)://\S+", readme)
    assert urls
    assert [url for url in urls if not url.startswith(("https://", "#"))] == []


def test_output_modes() -> None:
    text = section("Output modes")
    for word in ("replace", "live in 7 languages", "2×"):
        assert word in text
    assert "2x" not in text
    assert normalise(REPLACE_LIVE_SENTENCE) in normalise(text)


def test_errors_section() -> None:
    text = section("Errors and retries")
    needles = [
        "OpamiProtectError",
        "APIError",
        "APIConnectionError",
        "APITimeoutError",
        "max_retries",
        "Retry-After",
        "60",
        "408",
        "503",
        "service_unavailable",
        "access_check_unavailable",
        "model_unavailable",
        "Idempotency-Key",
        "409",
        "may_have_run",
        "The call may have run.",
        "65",
        "ServiceUnavailableError",
        "on-premise",
        "LeaseExpiredError",
        "LicenceStoppedError",
        "CapacityReachedError",
        "RuntimeRefusedError",
        "AgentStartingError",
        "BuildNotAllowedError",
        "LeaseInvalidError",
        "PackageInvalidError",
    ]
    assert missing(text, needles) == []
    assert "Calls that may have run are not retried" not in text


def test_privacy_section() -> None:
    text = section("Privacy")
    needles = [
        "pseudonymisation",
        "opami_protect",
        "DEBUG",
        "NullHandler",
        'logging.getLogger("opami_protect").setLevel(logging.DEBUG)',
        "httpx",
        "INFO",
        "HTTP status",
        "429, 408 or 503",
        "connect timeout",
        "retried silently",
    ]
    assert missing(text, needles) == []
    assert PSEUDONYM_SENTENCE in normalise(text)
    blocks = [code for lang, code in fenced_blocks(text) if lang == "python"]
    assert len(blocks) == 1
    ast.parse(blocks[0])
    assert "opami_protect" not in blocks[0].replace('getLogger("opami_protect")', "")


def test_word_rules() -> None:
    readme = read_readme().replace(PSEUDONYM_SENTENCE, "")
    lowered = readme.lower()
    for word in ("anonymous", "anonymise", "anonymize", "anonymity"):
        assert word not in lowered
    assert "private beta" not in lowered
    assert "pseudonymisation" in read_readme()


def test_restore_later() -> None:
    text = section("Quickstart")
    needles = [
        "### Restore later",
        "from opami_protect import restore",
        "restore(answer, json.loads(stored))",
        "Protected.from_placeholders",
        "real details",
    ]
    assert missing(text, needles) == []


def test_long_texts_section() -> None:
    text = section("Long texts and many documents")
    needles = [
        "20,000",
        "TextTooLongError",
        "max_chars",
        "PROTECT_MAX_TEXT_CHARS",
        "exact spelling",
        "same name",
        "billed",
        "never receives",
        "to_json",
        "state=",
        "session.restore",
        "Do not merge",
    ]
    assert missing(text, needles) == []
    assert "OPAMI_BASE_URL" not in text


SENTENCE = (
    "A Python client that replaces personal data (PII) in LLM prompts with placeholders "
    "and puts the real details back on your machine; the model runs in the EU."
)


def _intro() -> str:
    return read_readme().split("\n## Install\n", 1)[0]


def test_intro_sentence_and_example() -> None:
    lines = _intro().splitlines()
    assert lines[0] == "# opami-protect"
    assert lines[4] == SENTENCE
    assert len(SENTENCE) <= 200
    blocks = [code for lang, code in fenced_blocks(_intro()) if lang == "python"]
    assert len(blocks) == 1
    assert len([line for line in blocks[0].splitlines() if line.strip()]) <= 10
    assert "api_key" not in blocks[0]
    assert 'model="protect-v1"' in blocks[0]


def test_intro_links() -> None:
    intro = _intro()
    for url in (
        "https://console.opami.ai/docs",
        "https://bench.opami.ai",
        "https://pypi.org/project/opami-protect/",
    ):
        assert url in intro


def test_no_dashes() -> None:
    for dash in ("—", "–"):
        assert dash not in _intro()
        assert dash not in SENTENCE
