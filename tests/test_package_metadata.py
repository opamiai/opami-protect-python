from tests._pyproject import load_pyproject
from tests.test_readme_content import SENTENCE


def test_metadata() -> None:
    project = load_pyproject()["project"]
    assert project["description"] == SENTENCE
    assert len(project["description"]) <= 200
    assert project["keywords"] == [
        "pii",
        "redaction",
        "llm",
        "privacy",
        "gdpr",
        "pseudonymisation",
        "placeholders",
        "prompt",
    ]
    assert not any("anonym" in word or word == "mcp" for word in project["keywords"])
    assert "Typing :: Typed" in project["classifiers"]
    assert project["urls"]["Documentation"] == "https://console.opami.ai/docs"
    assert project["urls"]["Benchmark"] == "https://bench.opami.ai"
