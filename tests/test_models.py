"""Tests that the models are the ones generated from the OpenAPI description in the repository."""

import json
import re
import runpy
import subprocess
import sys
import typing
from types import ModuleType
from typing import TYPE_CHECKING, Any
from uuid import UUID

import generate_models
import pytest
import update_openapi
from pydantic import BaseModel, SecretStr, create_model
from variants import class_name, key

from pylekto import API_VERSION, LEKTO_VERSION, _versions, models, webhooks
from pylekto._apis import VARIANTS
from pylekto._lekto import APIS

from .conftest import DESCRIPTION, ROOT, SNAPSHOT, description

if TYPE_CHECKING:
    from pathlib import Path

GENERATOR = runpy.run_path(str(ROOT / "script" / "generate_models.py"))
SECRET = re.compile(r"token|secret|password|otpauth")
# Fields named like a secret that hold none, each with the reason.
PUBLIC = {
    ("InboxDoneOut", "via_token"): "the name of an API token, not the token",
    ("LogEntry", "via_token"): "the name of an API token, not the token",
    ("MailOAuthIn", "token_url"): "the address a provider gives its tokens at, not a token",
    ("MailOAuthOut", "token_url"): "the address a provider gives its tokens at, not a token",
    ("Me", "csrf_token"): "only with a session, which pylekto never has: it signs in by API token",
    (
        "SessionOut",
        "csrf_token",
    ): "the answer to a sign-in with a password, which pylekto never sends",
    ("SettingValueOut", "secret_file"): "the path of the file that holds a secret, not the secret",
    ("WebhookCreated", "previous_secret_valid_until"): "a point in time",
    ("WebhookOut", "previous_secret_valid_until"): "a point in time",
}
# Fields of ``HIDDEN`` not named like a secret, each with what makes it one.
UNNAMED = {
    ("ModelCallDocument", "page_images"): "links that fetch the pages until the task's deadline",
    ("ModelCallDocument", "structure"): "a link that fetches the text until the task's deadline",
}
# Classes of an older API whose model the newest API names otherwise, each with that name: a
# variant holds them, no answer is one alone.
RENAMED = {"ConditionStepActionOutputV0_19": "ConditionStepOut"}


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
    assert max(APIS, key=key) == API_VERSION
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


def _texts(schema: dict[str, Any], schemas: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the members of a field's schema that are text, behind references, unions and lists.

    A choice (an enum) names its values and holds no secret.
    """
    reference = schema.get("$ref", "")
    if reference:
        return _texts(schemas[reference.rsplit("/", 1)[-1]], schemas)
    members = [*schema.get("anyOf", []), *schema.get("oneOf", [])]
    if members:
        return [text for member in members for text in _texts(member, schemas)]
    if schema.get("type") == "array":
        return _texts(schema.get("items", {}), schemas)
    return [schema] if schema.get("type") == "string" and "enum" not in schema else []


def _is_secret(annotation: object) -> bool:
    """Whether a field's annotation holds a ``SecretStr``, through aliases, unions and extras."""
    if annotation is SecretStr:
        return True
    if isinstance(annotation, typing.TypeAliasType):
        return _is_secret(annotation.__value__)
    return any(_is_secret(argument) for argument in typing.get_args(annotation))


def test_every_text_named_like_a_secret_is_hidden_or_public() -> None:
    """A token, secret or password is a ``SecretStr``, kept off the repr, or listed as public.

    Lekto marks a secret as ``format: password``, which makes a ``SecretStr``; the generator marks
    those an older API leaves unmarked (``PASSWORDS``) and keeps the signed links (``HIDDEN``)
    off a model's repr.
    """
    hidden = GENERATOR["HIDDEN"]
    found = set()
    for api in APIS:
        schemas = description(api)["components"]["schemas"]
        for component, schema in schemas.items():
            for name, field in schema.get("properties", {}).items():
                if not SECRET.search(name) or not _texts(field, schemas):
                    continue
                found.add((component, name))
                where = f"{component}.{name} of the API {api}"
                if (component, name) in PUBLIC:
                    continue
                model = _versions.variant(getattr(models, class_name(component)), api)
                info = model.model_fields[name]
                assert _is_secret(info.annotation) or (component, name) in hidden, where
                if (component, name) in hidden:
                    assert info.repr is False, where
    assert found >= PUBLIC.keys()


def test_every_hidden_field_is_text_named_like_a_secret_or_says_why() -> None:
    """An entry of ``HIDDEN`` is a field of text or of a list of texts, off the repr in each API.

    One not named like a secret says in ``UNNAMED`` what makes it one.
    """
    hidden = GENERATOR["HIDDEN"]
    for component, name in hidden:
        where = f"{component}.{name}"
        described = [
            (api, schemas, schemas[component]["properties"][name])
            for api, schemas in ((api, description(api)["components"]["schemas"]) for api in APIS)
            if name in schemas.get(component, {}).get("properties", {})
        ]
        assert described, f"{where} is in no API"
        for api, schemas, field in described:
            assert _texts(field, schemas), f"{where} of the API {api}"
            model = _versions.variant(getattr(models, class_name(component)), api)
            assert model.model_fields[name].repr is False, f"{where} of the API {api}"
        assert (SECRET.search(name) is None) is ((component, name) in UNNAMED), where
    assert UNNAMED.keys() <= hidden


def test_every_hidden_field_is_a_text_lekto_does_not_mark() -> None:
    """An entry of ``HIDDEN`` whose field Lekto marks as a password is a ``SecretStr``: drop it."""
    for component, name in GENERATOR["HIDDEN"]:
        for api in APIS:
            schemas = description(api)["components"]["schemas"]
            field = schemas.get(component, {}).get("properties", {}).get(name)
            if field is not None:
                assert not _marked(field, schemas), f"{component}.{name} of the API {api}"


def _marked(field: dict[str, Any], schemas: dict[str, Any]) -> bool:
    """Whether Lekto marks every text of a field as a password."""
    texts = _texts(field, schemas)
    return bool(texts) and all(text.get("format") == "password" for text in texts)


def test_every_password_is_a_secret_an_older_api_leaves_unmarked() -> None:
    """An entry of ``PASSWORDS`` is marked by the newest API and unmarked by an older one.

    One the newest API does not mark is none of Lekto's passwords; one every API marks is a
    ``SecretStr`` by itself: drop it. Each is a ``SecretStr`` in every API that has it.
    """
    for component, name in GENERATOR["PASSWORDS"]:
        where = f"{component}.{name}"
        marks = {}
        for api in APIS:
            schemas = description(api)["components"]["schemas"]
            field = schemas.get(component, {}).get("properties", {}).get(name)
            if field is None:
                continue
            marks[api] = _marked(field, schemas)
            model = _versions.variant(getattr(models, class_name(component)), api)
            assert _is_secret(model.model_fields[name].annotation), f"{where} of the API {api}"
        assert marks.get(API_VERSION), f"the API {API_VERSION} does not mark {where}"
        assert not all(marks.values()), f"every API marks {where}"


def test_a_password_needs_no_variant() -> None:
    """A field of ``PASSWORDS`` reads as one type in every API: its model has no variant for it."""
    for component, name in GENERATOR["PASSWORDS"]:
        model = getattr(models, class_name(component))
        for _, variant in VARIANTS.get(model, ()):
            assert variant.model_fields[name].annotation == model.model_fields[name].annotation


def test_the_generator_marks_a_password_in_a_union_too() -> None:
    """``marked`` sets ``format: password`` on the text of a field, beside ``null`` as well."""
    schemas: dict[str, Any] = {
        "TokenCreated": {"properties": {"token": {"type": "string", "title": "Token"}}},
        "WebhookCreated": {
            "properties": {"secret": {"anyOf": [{"type": "string"}, {"type": "null"}]}, "id": {}}
        },
        "ContactOut": {"properties": {"name": {"type": "string"}}},
    }
    found = GENERATOR["marked"]({"components": {"schemas": schemas}})["components"]["schemas"]
    assert found["TokenCreated"]["properties"]["token"] == {
        "type": "string",
        "title": "Token",
        "format": "password",
    }
    assert found["WebhookCreated"]["properties"]["secret"] == {
        "anyOf": [{"type": "string", "format": "password"}, {"type": "null"}]
    }
    assert found["ContactOut"] == schemas["ContactOut"]
    assert "format" not in schemas["TokenCreated"]["properties"]["token"]


def test_a_secret_lekto_hands_out_is_a_secret_in_each_api() -> None:
    """The token of a task reads as a ``SecretStr`` whatever the API: nothing shows it unasked."""
    token = "lkt_made-up-token-of-a-task"
    content = {
        "id": "0199a3c4-0000-7000-8000-000000000004",
        "callback": "https://lekto.example.com/api/v1/tasks/0199a3c4-0000-7000-8000-000000000004",
        "token": token,
        "deadline": "2026-12-05T12:00:00Z",
        "kind": "external.propose",
        "document_id": "0199a3c4-0000-7000-8000-000000000002",
        "run": 1,
    }
    for api in APIS:
        task = _versions.variant(models.ModelCallTask, api).model_validate(content)
        read = getattr(task, "token", None)
        assert isinstance(read, SecretStr), api
        assert read.get_secret_value() == token
        for shown in (repr(task), str(task), task.model_dump_json(), str(task.model_dump())):
            assert token not in shown, api


def test_the_body_of_a_model_call_shows_no_signed_link() -> None:
    """The signed links of a model call fetch its document: they read, but no repr shows them."""
    raw = (SNAPSHOT / "webhooks" / "external_propose.json").read_text(encoding="utf-8")
    content = json.loads(json.loads(raw)["body"])
    structure = "https://lekto.example.com/files/content.json?expires=12345&signature=madeUp12345"
    page = "https://lekto.example.com/pages/1.webp?expires=12345&signature=madeUpPage12345"
    content["document"] = {**content["document"], "structure": structure, "page_images": [page]}
    body = webhooks.read_propose(json.dumps(content))
    assert body.document.structure == structure
    assert body.document.page_images == [page]
    for shown in (repr(body), str(body), repr(body.document)):
        assert "signature=" not in shown
        assert body.task.token.get_secret_value() not in shown


def test_the_body_of_a_task_shows_no_token() -> None:
    """A recorded body that asks holds a task whose token its repr leaves out."""
    recorded = json.loads((SNAPSHOT / "webhooks" / "rule_ask.json").read_text(encoding="utf-8"))
    body = webhooks.read_rule_ask(recorded["body"])
    token = body.task.token.get_secret_value()
    assert token
    assert token not in repr(body)
    assert token not in str(body)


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

    Lekto of that API would answer its model alone as the newest and held as the copy. One of a
    model the newest API names otherwise (``RENAMED``) is no variant: no newest class has its
    name, only a variant holds it.
    """
    registered = {variant.__name__ for found in VARIANTS.values() for _, variant in found}
    assert _suffixed(models) == registered | RENAMED.keys()
    for old, new in RENAMED.items():
        assert old not in registered
        assert not hasattr(models, re.sub(r"V[0-9]+_[0-9]+$", "", old))
        assert isinstance(getattr(models, new), type)


def _suffixed(module: ModuleType) -> set[str]:
    """Return the classes named for an API that ``module`` defines: an aliased import is none."""
    return {
        name
        for name, value in vars(module).items()
        if isinstance(value, type)
        and value.__module__ == module.__name__
        and re.search(r"V[0-9]+_[0-9]+$", name)
    }


def test_the_guard_of_the_variants_counts_classes_not_imports() -> None:
    """An import named for an API (an older API's ``UUID`` beside a newest field ``UUID``) is none.

    A made-up class so named still counts.
    """
    module = ModuleType("made_up_models")
    contact = create_model("ContactOutV0_16", __module__=module.__name__, name=(str, ...))
    vars(module).update(UUIDV0_16=UUID, ContactOutV0_16=contact)
    assert _suffixed(module) == {"ContactOutV0_16"}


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


def made_up(api: str, release: str) -> dict[str, Any]:
    """Return a made-up description of ``api``, which Lekto ``release`` brought."""
    return {
        "openapi": "3.1.0",
        "info": {"title": "Lekto", "version": api, "x-lekto-version": release},
        "paths": {},
    }


@pytest.fixture
def repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Return a made-up repository of the APIs 0.16 and 0.17, whose models are a line of text."""
    for api, release in {"0.16": "0.19.0", "0.17": "0.20.0"}.items():
        (tmp_path / "apis").mkdir(exist_ok=True)
        (tmp_path / "apis" / f"{api}.json").write_text(json.dumps(made_up(api, release)))
        (tmp_path / "tests" / "snapshot" / api).mkdir(parents=True)
        (tmp_path / "tests" / "snapshot" / api / "version_get.json").write_text("{}")
    (tmp_path / "src" / "pylekto").mkdir(parents=True)
    (tmp_path / "src" / "pylekto" / "_lekto.py").write_text("# 0.16 and 0.17\n")
    monkeypatch.setattr(update_openapi, "ROOT", tmp_path)
    monkeypatch.setattr(update_openapi, "APIS", tmp_path / "apis")
    monkeypatch.setattr(update_openapi, "SNAPSHOTS", tmp_path / "tests" / "snapshot")
    monkeypatch.setattr(generate_models, "ROOT", tmp_path)
    monkeypatch.setattr(
        generate_models, "build", lambda descriptions: (f"# {' '.join(descriptions)}\n", "# -\n")
    )
    return tmp_path


def files(root: Path) -> dict[str, str]:
    """Return every file below ``root`` with its text."""
    return {
        str(path.relative_to(root)): path.read_text(encoding="utf-8")
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def test_update_openapi_adds_an_api_and_drops_one_older_than_the_oldest(
    repository: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.18 comes beside 0.17; 0.16 leaves with its recordings once 0.17 is the oldest."""
    monkeypatch.setattr(update_openapi, "OLDEST", (0, 17))
    update_openapi.update(made_up("0.18", "0.0.0.dev0"), "0.21.0")
    written = files(repository)
    assert sorted(path for path in written if path.startswith("apis/")) == [
        "apis/0.17.json",
        "apis/0.18.json",
    ]
    assert json.loads(written["apis/0.18.json"])["info"]["x-lekto-version"] == "0.21.0"
    assert not any(path.startswith("tests/snapshot/0.16") for path in written)
    assert written["src/pylekto/models.py"] == "# 0.17 0.18\n"
    assert written["src/pylekto/_lekto.py"] == update_openapi.lekto_module(
        {"0.17": "0.20.0", "0.18": "0.21.0"}
    )


def test_update_openapi_keeps_the_release_that_brought_an_api(repository: Path) -> None:
    """Another release of the same API changes nothing unless asked: ``APIS`` names the first."""
    before = files(repository)
    with pytest.raises(SystemExit, match=r"0\.20\.0.*0\.21\.0"):
        update_openapi.update(made_up("0.17", "0.0.0.dev0"), "0.21.0")
    assert files(repository) == before
    update_openapi.update(made_up("0.17", "0.0.0.dev0"), "0.21.0", replace=True)
    written = json.loads((repository / "apis" / "0.17.json").read_text(encoding="utf-8"))
    assert written["info"]["x-lekto-version"] == "0.21.0"


def test_update_openapi_writes_no_api_older_than_the_oldest(repository: Path) -> None:
    """An API older than ``OLDEST`` beside a newer one is not written, nor anything else."""
    before = files(repository)
    with pytest.raises(SystemExit, match=r"0\.15"):
        update_openapi.update(made_up("0.15", "0.0.0.dev0"), "0.18.0")
    assert files(repository) == before


def test_update_openapi_leaves_everything_as_it_was_when_the_models_fail(
    repository: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The models are built before any file changes: no description without its models."""

    def fail(descriptions: dict[str, Any]) -> tuple[str, str]:
        message = f"the models of {', '.join(descriptions)} do not build"
        raise SystemExit(message)

    monkeypatch.setattr(update_openapi, "OLDEST", (0, 17))
    monkeypatch.setattr(generate_models, "build", fail)
    before = files(repository)
    with pytest.raises(SystemExit, match="do not build"):
        update_openapi.update(made_up("0.18", "0.0.0.dev0"), "0.21.0")
    assert files(repository) == before
