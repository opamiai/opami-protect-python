import importlib
import importlib.metadata
import re

SEMVER = re.compile(r"^\d+\.\d+\.\d+(?:[-+.].+)?$")


def test_import() -> None:
    module = importlib.import_module("opami_protect")
    assert module.__name__ == "opami_protect"


def test_version_matches_metadata() -> None:
    import opami_protect

    assert opami_protect.__version__ == importlib.metadata.version("opami-protect")


def test_version_is_semver() -> None:
    import opami_protect

    assert SEMVER.match(opami_protect.__version__)


def test_distribution_name() -> None:
    assert importlib.metadata.metadata("opami-protect")["Name"] == "opami-protect"
