"""Tests that every recording fits the model the OpenAPI description names for its answer.

The recordings of each API pylekto speaks, each read as a Lekto of that API answers: in the
variant of a model for it (``_versions.variant``).
"""

import json
from functools import cache
from http import HTTPStatus
from typing import Any

import pytest
from pydantic import ValidationError

from pylekto import APIS, models, webhooks
from pylekto._versions import variant

from .conftest import API, ROOT, SNAPSHOTS, snapshot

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


@cache
def description(api: str) -> dict[str, Any]:
    """Return the OpenAPI description of ``api``."""
    found: dict[str, Any] = json.loads((ROOT / "apis" / f"{api}.json").read_text("utf-8"))
    return found


def answer_schema(api: str, method: str, operation: str, status: int) -> dict[str, Any]:
    """Return the schema the description of ``api`` names for an answer."""
    paths = description(api)["paths"]
    answer = paths[API + operation][method.lower()]["responses"][str(status)]
    schema: dict[str, Any] = answer["content"]["application/json"]["schema"]
    return schema


def validate(schema: dict[str, Any], value: object, api: str) -> None:
    """Validate a value against a schema of the description, by the models it names.

    Each in its variant for ``api``. Strictly: a recording holds only values the description
    lists, so none may become ``Unknown`` (which takes a value only in lax mode).
    """
    if "$ref" in schema:
        model = variant(getattr(models, schema["$ref"].rsplit("/", 1)[-1]), api)
        model.model_validate_json(json.dumps(value), strict=True)
    elif "anyOf" in schema:
        failures = []
        for option in schema["anyOf"]:
            try:
                validate(option, value, api)
            except ValidationError as failure:
                failures.append(failure)
        assert len(failures) < len(schema["anyOf"]), failures
    elif schema.get("type") == "array":
        assert isinstance(value, list)
        for item in value:
            validate(schema["items"], item, api)
    else:
        assert schema.get("type") == "object"
        assert isinstance(value, dict)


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
            models.EventMessage.model_validate_json(data, strict=True)
        return
    if recorded.body is None:
        return
    if recorded.status >= HTTPStatus.BAD_REQUEST:
        models.Problem.model_validate_json(json.dumps(recorded.body), strict=True)
        return
    schema = answer_schema(api, recorded.method, recorded.operation, recorded.status)
    validate(schema, recorded.body, api)


@pytest.mark.parametrize(("api", "name"), WEBHOOKS)
def test_what_lekto_sent_a_webhook_reads_as_its_model(api: str, name: str) -> None:
    """What a Lekto of each API sent reads, whichever shape of the model it has."""
    raw = json.loads((SNAPSHOTS / api / "webhooks" / f"{name}.json").read_text("utf-8"))
    assert raw["lekto_version"] == APIS[api]
    READERS[name](raw["body"])
