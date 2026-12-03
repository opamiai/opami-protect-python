"""TS-42 §6: ``Session.to_json()`` and ``client.session(state=...)``, sync and async."""

from __future__ import annotations

import copy
import inspect
import json
from typing import Any

import pytest

from opami_protect import AsyncOpamiProtect, AsyncSession, OpamiProtect, Protected, Session, restore
from opami_protect._session_map import SessionMap
from tests._fake_detect import Entry, FakeDetect

CLIENTS = [OpamiProtect, AsyncOpamiProtect]
SENTINEL = "Zq7SENTINELx9"

PEOPLE = [
    Entry("Ana Silva", group="ana"),
    Entry("A. Silva", group="ana"),
    Entry("Rui Costa"),
    Entry("Eva Lima"),
    Entry("José Núñez"),
]
PLACES = [Entry("Lisboa", type="location.city")]


async def maybe(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


class Harness:
    def __init__(self, cls: Any, fake: FakeDetect) -> None:
        self.cls = cls
        self.fake = fake
        self.client = cls(api_key="opk_test", _transport=fake.transport())

    def session(self, **kw: Any) -> Session | AsyncSession:
        session: Session | AsyncSession = self.client.session(**kw)
        return session

    async def protect(self, session: Session | AsyncSession, text: str) -> Protected:
        result: Protected = await maybe(session.protect(text))
        return result

    async def close(self) -> None:
        if self.cls is OpamiProtect:
            self.client.close()
        else:
            await self.client.aclose()


def entity(i: int, label: str, text: str, aliases: list[Any] | None = None) -> dict[str, Any]:
    return {
        "placeholder": label,
        "entity_id": f"s{i + 1}",
        "type": "person.name",
        "text": text,
        "aliases": [] if aliases is None else aliases,
    }


def base_state() -> dict[str, Any]:
    """A valid state of three entities; every real value contains the sentinel."""
    return {
        "version": 1,
        "entities": [
            entity(0, "[PERSON_1]", f"Ana {SENTINEL}", [{"type": "person.name", "text": SENTINEL}]),
            entity(1, "[PERSON_2]", f"Rui {SENTINEL}"),
            entity(
                2,
                "[PERSON_3]",
                f"Eva {SENTINEL}",
                [
                    {"type": "person.name", "text": f"E. {SENTINEL}"},
                    {"type": "person.name", "text": f"Eva L. {SENTINEL}"},
                ],
            ),
        ],
    }


# --- round trip --------------------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_save_reload_continue(cls: Any) -> None:
    fake = FakeDetect(PEOPLE + PLACES)
    h = Harness(cls, fake)
    first = h.session()
    doc_a = "Ana Silva met Rui Costa in Lisboa."
    pa = await h.protect(first, doc_a)
    stored = first.to_json()
    assert isinstance(stored, str)
    state = json.loads(stored)
    assert state["version"] == 1
    assert [e["placeholder"] for e in state["entities"]] == [
        "[PERSON_1]",
        "[PERSON_2]",
        "[LOCATION_1]",
    ]
    assert all(e["aliases"] == [] for e in state["entities"])

    second = h.session(state=stored)
    assert isinstance(second, Session if cls is OpamiProtect else AsyncSession)
    assert second.placeholders == first.placeholders
    assert second.to_json() == stored
    doc_b = "Rui Costa wrote to Ana Silva and Eva Lima from Lisboa."
    pb = await h.protect(second, doc_b)
    by_text = {x.text: x.placeholder for x in pb.placeholders}
    assert by_text["Ana Silva"] == "[PERSON_1]"
    assert by_text["Rui Costa"] == "[PERSON_2]"
    assert by_text["Lisboa"] == "[LOCATION_1]"
    assert by_text["Eva Lima"] == "[PERSON_3]"
    assert pb.text == "[PERSON_2] wrote to [PERSON_1] and [PERSON_3] from [LOCATION_1]."
    ids = [x.entity_id for x in second.placeholders]
    assert ids == ["s1", "s2", "s3", "s4"]
    assert second.restore(pa.text) == doc_a
    assert second.restore(pb.text) == doc_b
    assert second.restore(pa.text + "\n" + pb.text) == doc_a + "\n" + doc_b
    await h.close()


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_aliases_survive_reload(cls: Any) -> None:
    h = Harness(cls, FakeDetect(PEOPLE))
    first = h.session()
    await h.protect(first, "Ana Silva, also written A. Silva, met Rui Costa.")
    stored = first.to_json()
    entities = json.loads(stored)["entities"]
    assert entities[0]["text"] == "Ana Silva"
    assert entities[0]["aliases"] == [{"type": "person.name", "text": "A. Silva"}]
    assert entities[1]["aliases"] == []
    second = h.session(state=stored)
    assert second.to_json() == stored
    p = await h.protect(second, "A. Silva and Eva Lima.")
    assert p.text == "[PERSON_1] and [PERSON_3]."
    assert second.restore(p.text) == "Ana Silva and Eva Lima."
    await h.close()


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_standalone_restore_with_stored_entities(cls: Any) -> None:
    h = Harness(cls, FakeDetect(PEOPLE + PLACES))
    session = h.session()
    await h.protect(session, "Ana Silva met Rui Costa in Lisboa.")
    await h.protect(session, "Eva Lima and José Núñez.")
    stored = session.to_json()
    answer = "[PERSON_3] thanks [PERSON_1], [PERSON_4] and [LOCATION_1]; [PERSON_9] stays."
    assert restore(answer, json.loads(stored)["entities"]) == session.restore(answer)
    assert "José Núñez" in session.restore(answer)
    await h.close()


@pytest.mark.parametrize("cls", CLIENTS)
def test_empty_session_round_trip(cls: Any) -> None:
    client = cls(api_key="opk_test")
    empty = client.session().to_json()
    assert empty == '{"version":1,"entities":[]}'
    again = client.session(state=empty)
    assert again.to_json() == empty
    assert again.placeholders == []


@pytest.mark.parametrize("cls", CLIENTS)
def test_to_json_compact_and_not_ascii_escaped(cls: Any) -> None:
    state = {"version": 1, "entities": [entity(0, "[PERSON_1]", "José Núñez")]}
    text = json.dumps(state, ensure_ascii=False, separators=(",", ":"))
    session = cls(api_key="opk_test").session(state=text)
    assert session.to_json() == text
    assert "José Núñez" in session.to_json()


@pytest.mark.parametrize("cls", CLIENTS)
def test_loaded_state_round_trips_exactly(cls: Any) -> None:
    text = json.dumps(base_state(), ensure_ascii=False, separators=(",", ":"))
    assert cls(api_key="opk_test").session(state=text).to_json() == text


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_counters_continue_per_label(cls: Any) -> None:
    state = {
        "version": 1,
        "entities": [
            entity(0, "[PERSON_7]", "Ana Silva"),
            {**entity(1, "[LOCATION_2]", "Porto"), "type": "location.city"},
            entity(2, "[PERSON_3]", "Rui Costa"),
        ],
    }
    h = Harness(cls, FakeDetect(PEOPLE + PLACES))
    session = h.session(state=json.dumps(state))
    p = await h.protect(session, "Eva Lima in Lisboa with Ana Silva.")
    assert p.text == "[PERSON_8] in [LOCATION_3] with [PERSON_7]."
    assert [x.entity_id for x in session.placeholders] == ["s1", "s2", "s3", "s4", "s5"]
    await h.close()


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_new_entity_after_s2_is_s3(cls: Any) -> None:
    state = {
        "version": 1,
        "entities": [entity(0, "[PERSON_1]", "Ana Silva"), entity(1, "[PERSON_2]", "Rui Costa")],
    }
    h = Harness(cls, FakeDetect(PEOPLE))
    session = h.session(state=json.dumps(state))
    p = await h.protect(session, "Eva Lima met Rui Costa.")
    assert [(x.placeholder, x.entity_id) for x in p.placeholders] == [
        ("[PERSON_2]", "s2"),
        ("[PERSON_3]", "s3"),
    ]
    ids = [x.entity_id for x in session.placeholders]
    assert ids == ["s1", "s2", "s3"]
    assert len(set(ids)) == len(ids)
    await h.close()


def test_session_map_state_methods() -> None:
    m = SessionMap.from_state(base_state())
    assert m.to_state() == base_state()
    assert m.counters == {"PERSON": 3}
    assert SessionMap().to_state() == {"version": 1, "entities": []}


# --- errors ------------------------------------------------------------------


def mutate(path: list[Any], value: Any) -> str:
    state = copy.deepcopy(base_state())
    target: Any = state
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    return json.dumps(state)


def remove(path: list[Any]) -> str:
    state = copy.deepcopy(base_state())
    target: Any = state
    for key in path[:-1]:
        target = target[key]
    del target[path[-1]]
    return json.dumps(state)


def with_entities(entities: list[dict[str, Any]]) -> str:
    return json.dumps({"version": 1, "entities": entities})


TYPE_ERRORS: list[tuple[Any, str]] = [
    (123, "state must be a str, not int"),
    (SENTINEL.encode(), "state must be a str, not bytes"),
    (base_state(), "state must be a str, not dict"),
    (json.dumps([SENTINEL]), "state must be an object, not array"),
    (json.dumps(SENTINEL), "state must be an object, not str"),
    ("null", "state must be an object, not null"),
    (mutate(["version"], "1"), "state.version must be an int, not str"),
    (mutate(["version"], True), "state.version must be an int, not bool"),
    (mutate(["version"], 1.0), "state.version must be an int, not float"),
    (mutate(["entities"], {"a": SENTINEL}), "state.entities must be an array, not object"),
    (mutate(["entities"], None), "state.entities must be an array, not null"),
    (mutate(["entities", 1], [SENTINEL]), "state.entities[1] must be an object, not array"),
    (mutate(["entities", 1], SENTINEL), "state.entities[1] must be an object, not str"),
    *[
        (
            mutate(["entities", 2, key], 5),
            f"state.entities[2].{key} must be a str, not int",
        )
        for key in ("placeholder", "entity_id", "type", "text")
    ],
    (mutate(["entities", 1, "text"], None), "state.entities[1].text must be a str, not null"),
    (
        mutate(["entities", 1, "text"], [SENTINEL]),
        "state.entities[1].text must be a str, not array",
    ),
    (
        mutate(["entities", 2, "aliases"], SENTINEL),
        "state.entities[2].aliases must be an array, not str",
    ),
    (
        mutate(["entities", 2, "aliases", 1], SENTINEL),
        "state.entities[2].aliases[1] must be an object, not str",
    ),
    (
        mutate(["entities", 2, "aliases", 0, "text"], 7),
        "state.entities[2].aliases[0].text must be a str, not int",
    ),
    (
        mutate(["entities", 2, "aliases", 0, "type"], False),
        "state.entities[2].aliases[0].type must be a str, not bool",
    ),
]

VALUE_ERRORS: list[tuple[str, str]] = [
    ("", "state is not valid JSON"),
    ("{", "state is not valid JSON"),
    (f'{{"version":1,"entities":[{{"text":"{SENTINEL}', "state is not valid JSON"),
    (f"{SENTINEL}", "state is not valid JSON"),
    (f'{{"version":1,"entities":[]}} {SENTINEL}', "state is not valid JSON"),
    ("[" * 100_000, "state is not valid JSON"),
    (mutate(["version"], 2), "state.version must be 1"),
    (mutate(["version"], 0), "state.version must be 1"),
    (remove(["version"]), "state is missing 'version'"),
    (remove(["entities"]), "state is missing 'entities'"),
    *[
        (remove(["entities", 1, key]), f"state.entities[1] is missing {key!r}")
        for key in ("placeholder", "entity_id", "type", "text", "aliases")
    ],
    (
        remove(["entities", 2, "aliases", 1, "type"]),
        "state.entities[2].aliases[1] is missing 'type'",
    ),
    (
        remove(["entities", 2, "aliases", 0, "text"]),
        "state.entities[2].aliases[0] is missing 'text'",
    ),
    *[
        (
            mutate(["entities", 1, "placeholder"], label),
            "state.entities[1].placeholder must be a label like [LAB_n]",
        )
        for label in (
            SENTINEL,
            f"[{SENTINEL}]",
            "[PERSON_1] ",
            "[PERSON_1]\n",
            "PERSON_1",
            "[person_1]",
            "[PERSON_0]",
            "[PERSON_01]",
            "[1PERSON_1]",
            "[PERSON]",
            "",
        )
    ],
    (
        mutate(["entities", 2, "placeholder"], "[PERSON_1]"),
        "state.entities[2].placeholder repeats an earlier placeholder",
    ),
    (
        with_entities(
            [entity(0, "[PERSON_1]", "Ana"), {**entity(1, "[PERSON_3]", "Rui"), "entity_id": "s3"}]
        ),
        "state.entities[1].entity_id must be 's2'",
    ),
    (mutate(["entities", 0, "entity_id"], "s0"), "state.entities[0].entity_id must be 's1'"),
    (mutate(["entities", 0, "entity_id"], SENTINEL), "state.entities[0].entity_id must be 's1'"),
    (mutate(["entities", 1, "entity_id"], "s02"), "state.entities[1].entity_id must be 's2'"),
    (mutate(["entities", 1, "entity_id"], "s1"), "state.entities[1].entity_id must be 's2'"),
    # An alias equal to another entity's own (type, text).
    (
        mutate(["entities", 2, "aliases", 1, "text"], f"Rui {SENTINEL}"),
        "state.entities[2].aliases[1] repeats an earlier (type, text) spelling",
    ),
    # An entity's own (type, text) equal to an earlier entity's alias.
    (
        mutate(["entities", 1, "text"], SENTINEL),
        "state.entities[1] repeats an earlier (type, text) spelling",
    ),
    # Two entities with the same own (type, text).
    (
        mutate(["entities", 2, "text"], f"Rui {SENTINEL}"),
        "state.entities[2] repeats an earlier (type, text) spelling",
    ),
    # An alias equal to its own entity's (type, text).
    (
        mutate(["entities", 2, "aliases", 0, "text"], f"Eva {SENTINEL}"),
        "state.entities[2].aliases[0] repeats an earlier (type, text) spelling",
    ),
    # The same alias twice in one entity.
    (
        mutate(["entities", 2, "aliases", 1, "text"], f"E. {SENTINEL}"),
        "state.entities[2].aliases[1] repeats an earlier (type, text) spelling",
    ),
    # The same alias in two entities.
    (
        mutate(["entities", 1, "aliases"], [{"type": "person.name", "text": f"E. {SENTINEL}"}]),
        "state.entities[2].aliases[0] repeats an earlier (type, text) spelling",
    ),
]


@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize(("state", "message"), TYPE_ERRORS)
def test_type_errors(cls: Any, state: Any, message: str) -> None:
    client = cls(api_key="opk_test")
    with pytest.raises(TypeError) as info:
        client.session(state=state)
    assert str(info.value) == message
    assert SENTINEL not in str(info.value)
    assert SENTINEL not in repr(info.value)


@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize(("state", "message"), VALUE_ERRORS)
def test_value_errors(cls: Any, state: str, message: str) -> None:
    client = cls(api_key="opk_test")
    with pytest.raises(ValueError) as info:
        client.session(state=state)
    assert str(info.value) == message
    assert SENTINEL not in str(info.value)
    assert SENTINEL not in repr(info.value)
    assert info.value.__cause__ is None
    if message == "state is not valid JSON":
        assert info.value.__suppress_context__


def test_same_type_different_text_is_no_clash() -> None:
    state = base_state()
    state["entities"][1]["aliases"] = [{"type": "location.city", "text": f"Ana {SENTINEL}"}]
    m = SessionMap.from_state(state)
    assert m.alias[("location.city", f"Ana {SENTINEL}")] == 1
    assert m.alias[("person.name", f"Ana {SENTINEL}")] == 0


def test_none_state_is_fresh() -> None:
    session = OpamiProtect(api_key="opk_test").session(state=None)
    assert session.to_json() == '{"version":1,"entities":[]}'


def test_docstrings_warn_and_show_restore() -> None:
    for obj in (Session.to_json, AsyncSession.to_json):
        doc = inspect.getdoc(obj) or ""
        assert "real private details" in doc
        assert "carefully as the original text" in doc
        assert 'restore(answer, json.loads(stored)["entities"])' in doc
    for client_session in (OpamiProtect.session, AsyncOpamiProtect.session):
        doc = inspect.getdoc(client_session) or ""
        assert "state" in doc and "real private details" in doc
