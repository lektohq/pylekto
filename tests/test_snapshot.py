"""Tests that every recording fits the model the OpenAPI description names for its answer.

The recordings of each API pylekto speaks, each read as a Lekto of that API answers: in the
variant of a model for it (``_versions.variant``).
"""

import json
import sys
from http import HTTPStatus
from typing import Any, get_args

import pytest
from pydantic import BaseModel, TypeAdapter, ValidationError, create_model
from variants import key, settled

from pylekto import API_VERSION, APIS, models, webhooks
from pylekto._apis import VARIANTS
from pylekto._versions import variant

from .conftest import DESCRIPTION, SNAPSHOT, SNAPSHOTS, answer_schema, description, snapshot

RECORDINGS = sorted(
    (folder.name, path.stem) for folder in SNAPSHOTS.iterdir() for path in folder.glob("*.json")
)
WEBHOOKS = sorted(
    (folder.name, path.stem)
    for folder in SNAPSHOTS.iterdir()
    for path in (folder / "webhooks").glob("*.json")
)
# How a webhook reads what Lekto sends it, by the name of its recording.
READERS: dict[str, Any] = {
    "document_filed": webhooks.read_event,
    "external_propose": webhooks.read_propose,
    "rule_ask": webhooks.read_rule_ask,
    "rule_send": webhooks.read_rule_send,
}
# The component that describes what Lekto sends a webhook, by the name of its recording.
SENT: dict[str, str] = {
    "document_filed": "EventBody",
    "external_propose": "ProposeContext",
    "rule_ask": "RuleAskBody",
    "rule_send": "RuleSendBody",
}

# What a value of each JSON type is once read, to tell the members of a union apart.
JSON_TYPES: dict[str, type | tuple[type, ...]] = {
    "object": dict,
    "array": list,
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "null": type(None),
}


def component(name: str) -> dict[str, str]:
    """Return a reference to the component ``name``, as the description writes one."""
    return {"$ref": f"#/components/schemas/{name}"}


def validate(schema: dict[str, Any], value: object, api: str) -> None:
    """Validate a value against a schema of the description of ``api``, by the models it names.

    Each in its variant for ``api``. Each value of a choice is one the description of ``api`` lists.
    The newest API's models read strictly, an older API's laxly.
    """
    assert named(schema, value, api)
    read_by_models(schema, value, api)


def named(schema: dict[str, Any], value: object, api: str) -> bool:
    """Whether each value of a choice in ``value`` (a key of a dict too) is one ``api`` lists.

    Along the schema in the description of ``api``, through a member of each union that fits.
    """
    if "$ref" in schema:
        found = description(api)["components"]["schemas"][schema["$ref"].rsplit("/", 1)[-1]]
        return named(found, value, api)
    if not matches(schema, value):
        return False
    if members := [*schema.get("anyOf", []), *schema.get("oneOf", [])]:
        return any(named(member, value, api) for member in members)
    return all(named(inner, item, api) for inner, item in inside(schema, value))


def matches(schema: dict[str, Any], value: object) -> bool:
    """Whether ``value`` may be what ``schema`` describes, before what it holds is looked at.

    Of its type (``true`` is no number) and one of its values; an object with the fields it
    requires and none it forbids.
    """
    kind = schema.get("type")
    values = schema.get("enum", [schema["const"]] if "const" in schema else None)
    if kind is not None and not isinstance(value, JSON_TYPES[kind]):
        return False
    if isinstance(value, bool) and kind not in {None, "boolean"}:
        return False
    if values is not None and value not in values:
        return False
    if not isinstance(value, dict):
        return True
    known = value.keys() <= schema.get("properties", {}).keys()
    forbids = schema.get("additionalProperties") is False
    return set(schema.get("required", [])) <= value.keys() and (known or not forbids)


def inside(schema: dict[str, Any], value: object) -> list[tuple[dict[str, Any], object]]:
    """Return what ``value`` holds with the schema of each: a dict's keys and values, items."""
    if isinstance(value, dict):
        fields, rest = schema.get("properties", {}), schema.get("additionalProperties")
        others = rest if isinstance(rest, dict) else {}
        keys = [(schema.get("propertyNames", {}), key) for key in value]
        return keys + [(fields.get(key, others), item) for key, item in value.items()]
    if isinstance(value, list):
        return [(schema.get("items", {}), item) for item in value]
    return []


def read_by_models(schema: dict[str, Any], value: object, api: str) -> None:
    """Validate a value as the models ``schema`` names, each in its variant for ``api``."""
    if "$ref" in schema:
        model = variant(getattr(models, schema["$ref"].rsplit("/", 1)[-1]), api)
        model.model_validate_json(json.dumps(value), strict=api == API_VERSION)
    elif "anyOf" in schema:
        failures = []
        for option in schema["anyOf"]:
            try:
                read_by_models(option, value, api)
            except ValidationError as failure:
                failures.append(failure)
        assert len(failures) < len(schema["anyOf"]), failures
    elif schema.get("type") == "array":
        assert isinstance(value, list)
        for item in value:
            read_by_models(schema["items"], item, api)
    elif schema.get("type") == "null":
        TypeAdapter(None).validate_python(value)
    else:
        assert schema.get("type") == "object"
        assert isinstance(value, dict)


def test_an_older_recording_reads_a_value_of_a_choice_the_newest_api_dropped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The oldest API knew an outcome of a push that the newest dropped (made up): it reads.

    As ``Unknown``, laxly; a value its own description does not name fails, and so does one in
    a recording of the newest API, whose models read strictly.
    """
    oldest = min(APIS, key=key)
    for api in (oldest, API_VERSION):
        outcome = description(api)["components"]["schemas"]["PushOutcome"]
        monkeypatch.setitem(outcome, "enum", [*outcome["enum"], "queued"])
    schema = component("PushTestOut")
    validate(schema, {"outcome": "queued"}, oldest)
    validate(schema, {"outcome": "delivered"}, API_VERSION)
    with pytest.raises(AssertionError):
        validate(schema, {"outcome": "lost"}, oldest)
    with pytest.raises(ValidationError, match="outcome"):
        validate(schema, {"outcome": "queued"}, API_VERSION)


def test_a_value_of_a_choice_is_named_by_the_member_of_a_union_it_fits() -> None:
    """A value is looked at along the member of its type, a condition not as a group of them.

    And the keys of a dict that are a choice, too.
    """
    choice = {"anyOf": [{"type": "string", "enum": ["is"]}, {"type": "null"}]}
    assert named(choice, None, API_VERSION)
    assert not named(choice, "near", API_VERSION)
    condition = {
        "type": "object",
        "properties": {"field": {"type": "string"}, "op": choice},
        "required": ["field", "op"],
        "additionalProperties": False,
    }
    near = {"field": "sender", "op": "near"}
    group = {"type": "object", "properties": {"all": {"type": "array"}}, "required": ["all"]}
    assert named({"anyOf": [condition, group]}, {"field": "sender", "op": "is"}, API_VERSION)
    assert not named({"anyOf": [condition, group]}, near, API_VERSION)
    closed = {**group, "required": [], "additionalProperties": False}
    assert not named({"anyOf": [condition, closed]}, near, API_VERSION)
    counts = {
        "type": "object",
        "propertyNames": choice,
        "additionalProperties": {"type": "integer"},
    }
    assert named(counts, {"is": 3}, API_VERSION)
    assert not named(counts, {"near": 3}, API_VERSION)
    assert named({"type": "array", "items": choice}, ["is", None], API_VERSION)
    assert not named({"type": "array", "items": choice}, ["is", "near"], API_VERSION)
    by_name = {"type": "object", "additionalProperties": choice}
    assert named(by_name, {"first": "is", "second": None}, API_VERSION)
    assert not named(by_name, {"first": "is", "second": "near"}, API_VERSION)


def test_true_is_no_number_in_a_recording_of_an_older_api() -> None:
    """Python counts a bool as an int, but JSON's ``true`` is no number."""
    yes = json.loads("true")
    assert matches({"type": "boolean"}, yes)
    assert not matches({"type": "integer"}, yes)
    assert not matches({"type": "number"}, yes)
    assert matches({"type": "integer"}, 3)
    assert matches({"type": "number"}, 1.5)
    oldest = min(APIS, key=key)
    schema = answer_schema(oldest, "GET", "/documents/count", 200)
    validate(schema, {"total": 100}, oldest)
    with pytest.raises((AssertionError, ValidationError)):
        validate(schema, {"total": yes}, oldest)


def test_there_are_recordings_of_each_api() -> None:
    """A folder of recordings for each API pylekto speaks, and none for another."""
    assert sorted(folder.name for folder in SNAPSHOTS.iterdir()) == sorted(APIS)
    for api in APIS:
        assert len([name for folder, name in RECORDINGS if folder == api]) > 1


@pytest.mark.parametrize(("api", "name"), RECORDINGS)
def test_recording_fits_its_model(api: str, name: str) -> None:
    """A recording of the Lekto release of its API whose answer validates as its model."""
    recorded = snapshot(name, api)
    raw = json.loads((SNAPSHOTS / api / f"{name}.json").read_text(encoding="utf-8"))
    assert raw["lekto_version"] == APIS[api]
    if recorded.text is not None:
        events = [
            line[len("data: ") :]
            for line in recorded.text.splitlines()
            if line.startswith("data: ")
        ]
        assert events
        for data in events:
            validate(component("EventMessage"), json.loads(data), api)
        return
    if recorded.body is None:
        return
    if recorded.status >= HTTPStatus.BAD_REQUEST:
        validate(component("Problem"), recorded.body, api)
        return
    schema = answer_schema(api, recorded.method, recorded.operation, recorded.status)
    validate(schema, recorded.body, api)


@pytest.mark.parametrize(("api", "name"), WEBHOOKS)
def test_what_lekto_sent_a_webhook_reads_as_its_model(api: str, name: str) -> None:
    """What a Lekto of each API sent reads, whichever shape of the model it has."""
    raw = json.loads((SNAPSHOTS / api / "webhooks" / f"{name}.json").read_text("utf-8"))
    assert raw["lekto_version"] == APIS[api]
    READERS[name](raw["body"])


def fields(schema: dict[str, Any], value: object, api: str) -> set[tuple[str, str]]:
    """Return the fields ``value`` has, each with the component of ``api`` that describes it."""
    if "$ref" in schema:
        name = schema["$ref"].rsplit("/", 1)[-1]
        found = description(api)["components"]["schemas"][name]
        here = {(name, field) for field in value} if isinstance(value, dict) else set()
        return here | fields(found, value, api)
    if members := [*schema.get("anyOf", []), *schema.get("oneOf", [])]:
        return fields(next(item for item in members if named(item, value, api)), value, api)
    return set().union(*(fields(inner, item, api) for inner, item in inside(schema, value)))


def recorded_fields(api: str) -> set[tuple[str, str]]:
    """Return the fields the recordings of ``api`` hold, by their component."""
    found: set[tuple[str, str]] = set()
    for path in (SNAPSHOTS / api).glob("*.json"):
        recorded = snapshot(path.stem, api)
        if recorded.text is None and recorded.status < HTTPStatus.BAD_REQUEST and recorded.body:
            schema = answer_schema(api, recorded.method, recorded.operation, recorded.status)
            found |= fields(schema, recorded.body, api)
    for path in (SNAPSHOTS / api / "webhooks").glob("*.json"):
        body = json.loads(json.loads(path.read_text(encoding="utf-8"))["body"])
        found |= fields(component(SENT[path.stem]), body, api)
    return found


_GROUP = "Lekto writes each group of conditions whole; no rule of the snapshot holds one"
_SOURCE = "Lekto writes each source of a candidate whole; no log of the snapshot names one"
# A field only the newest API requires that no recording of an older one holds, with why it comes.
UNPROVEN: dict[tuple[str, str], str] = {
    ("AnyGroup_ConditionSchema_-Output", "not"): _GROUP,
    ("AnyGroup_FolderConditionBody_-Output", "not"): _GROUP,
    ("AnyGroup_MailConditionBody_-Output", "not"): _GROUP,
    ("CandidateSourceOut", "documents"): _SOURCE,
    ("CandidateSourceOut", "found"): _SOURCE,
    ("CandidateSourceOut", "identifiers"): _SOURCE,
    ("CandidateSourceOut", "named_in_text"): _SOURCE,
    ("CandidateSourceOut", "quote"): _SOURCE,
    ("CandidateSourceOut", "recipient"): _SOURCE,
    ("CandidateSourceOut", "score"): _SOURCE,
    ("CandidateSourceOut", "similarity"): _SOURCE,
    ("CandidateSourceOut", "threshold"): _SOURCE,
    ("CandidateSourceOut", "votes"): _SOURCE,
    ("DocumentOutOfReach", "access"): (
        "Lekto always writes it, with its one value; no change of the snapshot takes a document "
        "out of the caller's reach"
    ),
    ("ExtractContext", "contract"): (
        "Lekto puts it into every body it sends; the snapshot's webhook proposes and is not asked "
        "to extract"
    ),
    ("RuleReportOut", "sends"): (
        "Lekto writes each report of a rule whole; no change the snapshot records sets one off"
    ),
}


def test_older_apis_answer_every_field_only_the_newest_requires() -> None:
    """A recording of each older API holds the fields the generator requires there as well.

    ``variants.settled`` names them; the models then refuse a recording that lacks one. Those no
    recording holds stand in ``UNPROVEN``.
    """
    missing: set[tuple[str, str]] = set()
    for api in set(APIS) - {API_VERSION}:
        missing |= settled(description(api), DESCRIPTION) - recorded_fields(api)
    assert sorted(missing) == sorted(UNPROVEN)


def read(schema: dict[str, Any], value: object) -> set[type[BaseModel]]:
    """Return the classes a value of the newest API holds, read as ``schema`` names it."""
    if "$ref" in schema:
        model = getattr(models, schema["$ref"].rsplit("/", 1)[-1])
        return held(model.model_validate_json(json.dumps(value)))
    for option in schema.get("anyOf", []):
        try:
            return read(option, value)
        except ValidationError:
            continue
    if schema.get("type") == "array":
        assert isinstance(value, list)
        return set().union(*(read(schema["items"], item) for item in value))
    return set()


def held(value: object) -> set[type[BaseModel]]:
    """Return the class of a model and those of every model in it."""
    if isinstance(value, BaseModel):
        inside = (getattr(value, name) for name in type(value).model_fields)
        return {type(value)}.union(*(held(item) for item in inside))
    if isinstance(value, list | tuple):
        return set().union(*(held(item) for item in value))
    if isinstance(value, dict):
        return set().union(*(held(item) for item in value.values()))
    return set()


# A model a field of the newest API names that no recording can hold, with the reason.
UNREAD: dict[type[BaseModel], str] = {
    models.FolderOriginOut: (
        "the documents of the snapshot come by upload and migration; its intake folder is "
        "switched off and holds no file"
    ),
    models.MailEvidenceOut: (
        "it relates the documents of one mail; the snapshot's mailboxes are switched off and "
        "fetch none"
    ),
    models.SentImageOut: (
        "Lekto lists a call's page images only for a model it calls itself; the call a webhook "
        "serves, which the snapshot records, lists none"
    ),
}


# A model with variants the newest API answers no method of pylekto with, with the reason.
UNANSWERED: dict[type[BaseModel], str] = {
    models.PushPreferencesBody: (
        "Lekto 0.24.0 only takes it and answers PushPreferencesOut; an older one answers it"
    ),
    models.SessionOut: (
        "only signing in (POST /auth/login) and changing the password in a session answer it; "
        "pylekto has a method for neither"
    ),
}


def models_in(annotation: object) -> set[type[BaseModel]]:
    """Return the models an annotation names, also inside a list or a union."""
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return {annotation}
    return set().union(*(models_in(inner) for inner in get_args(annotation)))


def test_every_model_with_variants_is_recorded() -> None:
    """Each model an older API answers or sends otherwise comes in a recording of the newest API.

    But for the ones in ``UNANSWERED``, which no recording can hold. The models its changed fields
    name (a field the older API lacks, or has with another type) come too, but for the ones in
    ``UNREAD``, each of which must stand behind such a field.
    """
    found: set[type[BaseModel]] = set()
    for path in SNAPSHOT.glob("*.json"):
        recorded = snapshot(path.stem)
        if recorded.text is None and recorded.status < HTTPStatus.BAD_REQUEST and recorded.body:
            schema = answer_schema(
                API_VERSION, recorded.method, recorded.operation, recorded.status
            )
            found |= read(schema, recorded.body)
    for path in (SNAPSHOT / "webhooks").glob("*.json"):
        raw = json.loads(path.read_text(encoding="utf-8"))
        found |= held(READERS[path.stem](raw["body"]))
    assert sorted(model.__name__ for model in set(VARIANTS) - found - set(UNANSWERED)) == []
    assert sorted(model.__name__ for model in set(UNANSWERED) & found) == []
    assert sorted(model.__name__ for model in set(UNANSWERED) - set(VARIANTS)) == []
    behind = set().union(
        *(
            models_in(field.annotation)
            for model, variants in VARIANTS.items()
            for _, older in variants
            for name, field in model.model_fields.items()
            if name not in older.model_fields
            or field.annotation != older.model_fields[name].annotation
        )
    )
    assert sorted(model.__name__ for model in behind - found - set(UNREAD)) == []
    assert sorted(model.__name__ for model in set(UNREAD) & found) == []
    assert sorted(model.__name__ for model in set(UNREAD) - behind) == []


def test_the_guard_of_the_variants_asks_for_the_model_of_a_field_the_older_api_lacks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Control: without its entry in ``UNREAD`` a model behind a field 0.16 lacks is named."""
    monkeypatch.setattr(sys.modules[__name__], "UNREAD", {})
    with pytest.raises(AssertionError, match="SentImageOut"):
        test_every_model_with_variants_is_recorded()


def test_the_guard_of_the_variants_asks_for_the_model_of_a_field_that_changed_its_type(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A field both APIs have, with another type, makes the variant as well."""
    older = create_model(
        "ModelCallOutV0_16", __base__=models.ModelCallOutV0_16, images=(list[str], ...)
    )
    variants: dict[type[BaseModel], tuple[tuple[str, type[BaseModel]], ...]] = {
        **VARIANTS,
        models.ModelCallOut: (("0.16", older),),
    }
    monkeypatch.setattr(sys.modules[__name__], "VARIANTS", variants)
    monkeypatch.setattr(sys.modules[__name__], "UNREAD", {})
    with pytest.raises(AssertionError, match="SentImageOut"):
        test_every_model_with_variants_is_recorded()


def test_the_guard_of_the_variants_names_a_gap_no_field_asks_for_any_longer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An entry of ``UNREAD`` behind no field of a variant is stale."""
    variants: dict[type[BaseModel], tuple[tuple[str, type[BaseModel]], ...]] = {
        **VARIANTS,
        models.ModelCallOut: (),
    }
    monkeypatch.setattr(sys.modules[__name__], "VARIANTS", variants)
    with pytest.raises(AssertionError, match="SentImageOut"):
        test_every_model_with_variants_is_recorded()


def test_every_recording_of_the_newest_api_holds_headers_and_form() -> None:
    """Replays answer with Lekto's headers, and the form a recording sent is compared."""
    multipart = {
        (method.upper(), path)
        for path, item in DESCRIPTION["paths"].items()
        for method, operation in item.items()
        if "multipart/form-data" in operation.get("requestBody", {}).get("content", {})
    }
    for path in SNAPSHOT.glob("*.json"):
        recorded = snapshot(path.stem)
        assert recorded.headers is not None, path.stem
        assert recorded.files is not None, path.stem
        if (recorded.method, "/api/v1" + recorded.operation) in multipart:
            assert recorded.data or recorded.files, path.stem
