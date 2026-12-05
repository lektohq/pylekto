"""Tests that the models are the ones generated from the OpenAPI description in the repository."""

import json
import re
import runpy
import subprocess
import sys
from typing import TYPE_CHECKING

import update_openapi
from pydantic import BaseModel
from variants import class_name

from pylekto import API_VERSION, LEKTO_VERSION, models
from pylekto._apis import VARIANTS
from pylekto._lekto import APIS

from .conftest import DESCRIPTION, ROOT

if TYPE_CHECKING:
    import pytest

GENERATOR = runpy.run_path(str(ROOT / "script" / "generate_models.py"))


def test_models_match_the_description(monkeypatch: pytest.MonkeyPatch) -> None:
    """``src/pylekto/models.py`` is what ``script/generate_models.py`` writes from ``apis/``.

    If this fails, run ``uv run python script/generate_models.py`` and commit the result.
    """
    monkeypatch.chdir(ROOT)
    assert GENERATOR["generate"](check=True)


def test_choices_are_opened_but_not_examples() -> None:
    """Every enum of strings admits ``Unknown``; examples stay, though one may hold a schema."""
    choice = {"type": "string", "enum": ["a", "b"]}
    schema = {"type": "object", "properties": {"examples": choice}, "examples": [choice]}
    opened = GENERATOR["opened"](schema)
    assert opened["properties"]["examples"] == {"anyOf": [choice, GENERATOR["UNKNOWN"]]}
    assert opened["examples"] == [choice]


def test_versions_are_the_descriptions() -> None:
    """``APIS`` names each description in ``apis/`` with its Lekto release.

    ``API_VERSION`` is the newest, ``LEKTO_VERSION`` its release.
    """
    found = {}
    for path in (ROOT / "apis").glob("*.json"):
        info = json.loads(path.read_text(encoding="utf-8"))["info"]
        assert info["version"] == path.stem
        found[path.stem] = info["x-lekto-version"]
    assert found == APIS
    assert max(APIS, key=lambda api: tuple(map(int, api.split(".")))) == API_VERSION
    assert APIS[API_VERSION] == LEKTO_VERSION
    assert DESCRIPTION["info"]["version"] == API_VERSION


def test_every_model_builds() -> None:
    """Every generated model is complete: each name in its annotations resolves at run time.

    A model defined before an alias it reaches (the items of a group of conditions) completes
    on its first use, which is what ``model_rebuild`` does here.
    """
    built = [
        value
        for value in vars(models).values()
        if isinstance(value, type)
        and issubclass(value, BaseModel)
        and value.__module__ == models.__name__
    ]
    assert len(built) > 100
    for model in built:
        model.model_rebuild()
    assert [model.__name__ for model in built if not model.__pydantic_complete__] == []


def test_every_newest_model_with_variants_has_the_docstring_of_its_schema() -> None:
    """A newest form that inherits from its variant still says what its schema describes."""
    schemas = {
        class_name(component): schema
        for component, schema in DESCRIPTION["components"]["schemas"].items()
    }
    for model in VARIANTS:
        described = schemas[model.__name__].get("description")
        stated = model.__doc__
        assert (" ".join(stated.split()) if stated else None) == (
            " ".join(described.split()) if described else None
        ), model.__name__


def test_every_class_of_an_older_api_is_a_registered_variant() -> None:
    """A class named for an API that ``VARIANTS`` lacks would read no answer of that API.

    Lekto of that API would answer its model alone as the newest and held as the copy.
    """
    registered = {variant.__name__ for found in VARIANTS.values() for _, variant in found}
    suffixed = {
        name
        for name, value in vars(models).items()
        if isinstance(value, type) and re.search(r"V[0-9]+_[0-9]+$", name)
    }
    assert suffixed == registered


def test_update_openapi_writes_the_versions_as_they_are() -> None:
    """``script/update_openapi.py`` writes ``_lekto.py`` as it stands, from ``APIS``."""
    written = update_openapi.lekto_module(APIS)
    assert written == (ROOT / "src" / "pylekto" / "_lekto.py").read_text(encoding="utf-8")


def test_update_openapi_writes_many_versions_as_ruff_formats_them() -> None:
    """Six APIs make a line too long for one: each stands on a line of its own."""
    apis = {f"0.{minor}": f"0.{minor + 3}.0" for minor in range(16, 22)}
    result = subprocess.run(
        [sys.executable, "-m", "ruff", "format", "--check", "--stdin-filename", "_lekto.py", "-"],
        cwd=ROOT,
        input=update_openapi.lekto_module(apis),
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
