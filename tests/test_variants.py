"""The variants of the models for older APIs, generated from made-up descriptions of two APIs.

At the end, what the check before sending does not see between the APIs pylekto speaks.
"""

import importlib.util
import json
import re
import sys
import time
from copy import deepcopy
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

import generate_models
import pytest
import variants
from pydantic import ValidationError

from pylekto import LektoUnsupportedError, _versions

if TYPE_CHECKING:
    from types import ModuleType

CONTACT_ID = "0199a3c4-0000-7000-8000-000000000010"


def ref(name: str) -> dict[str, str]:
    """Return a reference to the component ``name``."""
    return {"$ref": f"#/components/schemas/{name}"}


def answer(schema: dict[str, Any]) -> dict[str, Any]:
    """Return the responses of an operation that answers ``schema``."""
    return {"200": {"description": "OK", "content": {"application/json": {"schema": schema}}}}


def description(api: str, schemas: dict[str, Any]) -> dict[str, Any]:
    """Return an API with a contact, a page of them and a change of one."""
    return {
        "openapi": "3.1.0",
        "info": {"title": "Lekto", "version": api, "x-lekto-version": f"0.{api}.0"},
        "paths": {
            "/contacts": {"get": {"responses": answer(ref("ContactPage"))}},
            "/contacts/{id}": {
                "patch": {
                    "requestBody": {
                        "content": {"application/json": {"schema": ref("ContactPatch")}},
                    },
                    "responses": answer(ref("ContactOut")),
                },
            },
        },
        "components": {"schemas": schemas},
    }


OLD_SCHEMAS: dict[str, Any] = {
    "ContactOut": {
        "type": "object",
        "properties": {"id": {"type": "string", "format": "uuid"}, "name": {"type": "string"}},
        "required": ["id", "name"],
    },
    "ContactPage": {
        "type": "object",
        "properties": {"items": {"type": "array", "items": ref("ContactOut")}},
        "required": ["items"],
    },
    "ContactPatch": {"type": "object", "properties": {"name": {"type": "string"}}},
}


def newer(**changes: Any) -> dict[str, Any]:
    """Return the schemas of the newer API: the older ones with ``changes`` per component."""
    schemas = deepcopy(OLD_SCHEMAS)
    for name, change in changes.items():
        change(schemas[name])
    return schemas


def add_version(schema: dict[str, Any]) -> None:
    """Give a schema a required ``version``."""
    schema["properties"]["version"] = {"type": "integer"}
    schema["required"] = [*schema.get("required", []), "version"]


def loaded(source: str, path: Path) -> ModuleType:
    """Return the generated ``source`` imported as a module."""
    path.write_text(source, encoding="utf-8")
    spec = importlib.util.spec_from_file_location(path.stem, path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[path.stem] = module
    spec.loader.exec_module(module)
    return module


def built(tmp_path: Path, schemas: dict[str, Any]) -> tuple[ModuleType, str]:
    """Return the merged models of API 0.16 and a newer 0.17, and the registry's source."""
    apis = {"0.16": description("0.16", OLD_SCHEMAS), "0.17": description("0.17", schemas)}
    source, registry = generate_models.build(apis)
    return loaded(source, tmp_path / f"merged_{id(schemas)}.py"), registry


def test_an_added_field_makes_a_variant_the_newest_inherits_from(tmp_path: Path) -> None:
    """``ContactOut`` gains a required ``version``: Lekto 0.16 answers without it."""
    models, registry = built(tmp_path, newer(ContactOut=add_version))
    old = {"id": CONTACT_ID, "name": "Muster GmbH"}
    variant = models.ContactOutV0_16.model_validate(old)
    newest = models.ContactOut.model_validate({**old, "version": 2})
    assert issubclass(models.ContactOut, models.ContactOutV0_16)
    assert isinstance(newest, models.ContactOutV0_16)
    assert not isinstance(variant, models.ContactOut)
    with pytest.raises(ValidationError, match="version"):
        models.ContactOut.model_validate(old)  # Lekto decides what is required, not pylekto
    assert list(models.ContactOut.__annotations__) == ["version"]
    # The page that holds contacts holds the older ones in the older API.
    page = models.ContactPageV0_16.model_validate({"items": [old]})
    assert isinstance(page.items[0], models.ContactOutV0_16)
    # One variant on one line, as ruff formats it: the tuple's comma is no magic trailing comma.
    assert '    models.ContactOut: (("0.16", models.ContactOutV0_16),),\n' in registry
    assert '    models.ContactPage: (("0.16", models.ContactPageV0_16),),\n' in registry


def test_a_changed_type_makes_a_variant_of_its_own(tmp_path: Path) -> None:
    """A break: the newest form does not inherit from the older one."""

    def retype(schema: dict[str, Any]) -> None:
        schema["properties"]["name"] = {"type": "integer"}

    models, _ = built(tmp_path, newer(ContactOut=retype))
    assert not issubclass(models.ContactOut, models.ContactOutV0_16)
    assert models.ContactOutV0_16.model_validate({"id": CONTACT_ID, "name": "x"}).name == "x"
    assert models.ContactOut.model_validate({"id": CONTACT_ID, "name": 3}).name == 3


def test_a_hidden_field_stays_off_the_repr_of_every_variant(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A secret Lekto does not mark stays text, off the repr of each form, and passes the check."""
    monkeypatch.setattr(generate_models, "HIDDEN", frozenset({("ContactOut", "name")}))
    models, _ = built(tmp_path, newer(ContactOut=add_version))
    old = models.ContactOutV0_16.model_validate({"id": CONTACT_ID, "name": "Muster GmbH"})
    newest = models.ContactOut.model_validate({"id": CONTACT_ID, "name": "Muster AG", "version": 2})
    assert "Muster" not in repr(old) + repr(newest)
    assert (old.name, newest.model_dump()["name"]) == ("Muster GmbH", "Muster AG")
    assert "Muster" not in repr(models.ContactPageV0_16.model_validate({"items": [old]}))


def test_building_leaves_the_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """datamodel-codegen runs in the repository for its settings; the process stays where it was."""
    monkeypatch.chdir(tmp_path)
    built(tmp_path, newer(ContactOut=add_version))
    assert Path.cwd() == tmp_path


def test_a_request_alone_gets_no_variant(tmp_path: Path) -> None:
    """A model only sent has one form; the check before sending covers older APIs."""

    def add_tag(schema: dict[str, Any]) -> None:
        schema["properties"]["tag"] = {"type": "string"}

    models, registry = built(tmp_path, newer(ContactPatch=add_tag))
    assert not hasattr(models, "ContactPatchV0_16")
    assert "VARIANTS: dict[type[BaseModel], tuple[tuple[str, type[BaseModel]], ...]] = {}" in (
        registry
    )


def test_texts_alone_make_no_variant(tmp_path: Path) -> None:
    """A new description or example is no other shape."""

    def describe(schema: dict[str, Any]) -> None:
        schema["properties"]["name"]["description"] = "The contact's name."
        schema["properties"]["name"]["examples"] = ["Muster GmbH"]

    models, _ = built(tmp_path, newer(ContactOut=describe))
    assert not hasattr(models, "ContactOutV0_16")


@pytest.mark.parametrize("required", [True, False], ids=["as Lekto lists them", "properties alone"])
def test_fields_that_only_move_make_no_variant(tmp_path: Path, *, required: bool) -> None:
    """0.17 lists the name before the id, in ``required`` too: Lekto 0.16 answers alike."""

    def move(schema: dict[str, Any]) -> None:
        schema["properties"] = dict(reversed(schema["properties"].items()))
        if required:
            schema["required"] = list(reversed(schema["required"]))

    models, registry = built(tmp_path, newer(ContactOut=move))
    assert not hasattr(models, "ContactOutV0_16")
    assert "models.ContactOut:" not in registry


def test_one_api_is_its_module_as_it_is() -> None:
    """With a single API nothing is merged and nothing registered."""
    single = {"0.16": description("0.16", OLD_SCHEMAS)}
    source, registry = generate_models.build(single)
    assert "V0_" not in source
    assert "= {}" in registry


def test_what_an_older_api_lacks_of_the_requests_is_registered(tmp_path: Path) -> None:
    """0.17 adds an operation, a body field and a query value; the operation names nothing."""

    def add_tag(schema: dict[str, Any]) -> None:
        schema["properties"]["tag"] = {"type": "string"}

    old = description("0.16", OLD_SCHEMAS)
    new = description("0.17", newer(ContactPatch=add_tag))
    new["paths"]["/contacts"]["get"]["parameters"] = [{"name": "q", "in": "query"}]
    merge = {
        "post": {
            "requestBody": {
                "content": {
                    "application/json": {
                        "schema": {"type": "object", "properties": {"into": {"type": "string"}}}
                    }
                }
            },
            "responses": {},
        }
    }
    new["paths"]["/contacts/{id}/merge"] = merge
    _, registry = generate_models.build({"0.16": old, "0.17": new})
    module = loaded(registry, tmp_path / "apis.py")  # no variants: it imports no models
    assert module.OPERATIONS == {"POST /contacts/{}/merge": "0.17"}
    assert module.SENT == {"GET /contacts": {"?q": "0.17"}, "PATCH /contacts/{}": {"tag": "0.17"}}


def merging(*fields: str, query: tuple[str, ...] = ()) -> dict[str, Any]:
    """Return an operation that merges contacts, taking ``fields`` and the query ``query``."""
    body = {"type": "object", "properties": {name: {"type": "string"} for name in fields}}
    return {
        "post": {
            "parameters": [{"name": name, "in": "query"} for name in query],
            "requestBody": {"content": {"application/json": {"schema": body}}},
            "responses": {},
        }
    }


def test_what_an_operation_gains_after_its_first_api_is_registered(tmp_path: Path) -> None:
    """The merge comes with 0.17 and gains a field and a query value in 0.18: 0.17 takes neither."""
    apis = {api: description(api, OLD_SCHEMAS) for api in ("0.16", "0.17", "0.18")}
    apis["0.17"]["paths"]["/contacts/{id}/merge"] = merging("into")
    apis["0.18"]["paths"]["/contacts/{id}/merge"] = merging("into", "keep", query=("dry_run",))
    _, registry = generate_models.build(apis)
    module = loaded(registry, tmp_path / "apis_three.py")
    assert module.OPERATIONS == {"POST /contacts/{}/merge": "0.17"}
    assert module.SENT == {"POST /contacts/{}/merge": {"?dry_run": "0.18", "keep": "0.18"}}


@pytest.mark.parametrize(
    ("in_between", "missing"),
    [
        ({}, "POST /contacts/{}/merge"),
        (merging("into", query=("dry_run",)), "POST /contacts/{}/merge with keep"),
        (merging("into", "keep"), "POST /contacts/{}/merge with ?dry_run"),
    ],
)
def test_what_an_api_in_between_lacks_stops_the_run(
    in_between: dict[str, Any], missing: str
) -> None:
    """0.16 and 0.18 merge contacts, 0.17 lacks the merge or some of it: the registry cannot say."""
    apis = {api: description(api, OLD_SCHEMAS) for api in ("0.16", "0.17", "0.18")}
    whole = merging("into", "keep", query=("dry_run",))
    apis["0.16"]["paths"]["/contacts/{id}/merge"] = whole
    apis["0.18"]["paths"]["/contacts/{id}/merge"] = whole
    if in_between:
        apis["0.17"]["paths"]["/contacts/{id}/merge"] = in_between
    expected = re.escape(f"{missing} is missing from the API 0.17 between 0.16 and 0.18")
    with pytest.raises(SystemExit, match=f"^{expected}$"):
        generate_models.build(apis)


def answering(api: str, schemas: dict[str, Any], *names: str) -> dict[str, Any]:
    """Return an API with an operation that answers each of ``names``."""
    return {
        "openapi": "3.1.0",
        "info": {"title": "Lekto", "version": api, "x-lekto-version": f"0.{api}.0"},
        "paths": {f"/{name}": {"get": {"responses": answer(ref(name))}} for name in names},
        "components": {"schemas": schemas},
    }


def strict(**properties: Any) -> dict[str, Any]:
    """Return an object whose ``properties`` are all required."""
    return {"type": "object", "properties": properties, "required": list(properties)}


def reading(
    tmp_path: Path, old: dict[str, Any], new: dict[str, Any], *names: str
) -> tuple[ModuleType, str, str]:
    """Return the merged models of APIs 0.16 (``old``) and 0.17 (``new``) that answer ``names``.

    With their source and the registry's.
    """
    source, registry = generate_models.build(
        {"0.16": answering("0.16", old, *names), "0.17": answering("0.17", new, *names)}
    )
    return loaded(source, tmp_path / f"merged_{id(new)}.py"), source, registry


def first(name: str, schemas: dict[str, Any]) -> dict[str, Any]:
    """Return copies of ``schemas`` with ``name`` listed first."""
    return {key: deepcopy(schemas[key]) for key in sorted(schemas, key=lambda key: key != name)}


def test_a_model_that_differs_in_its_texts_alone_is_the_newest_in_a_variant(
    tmp_path: Path,
) -> None:
    """The page gains a field, the contact only texts: the page's variant holds the newest."""

    def describe(schema: dict[str, Any]) -> None:
        schema["description"] = "A person or a company."
        schema["properties"]["name"]["description"] = "The contact's name."
        schema["properties"]["name"]["examples"] = ["Muster GmbH"]

    models, _ = built(tmp_path, newer(ContactOut=describe, ContactPage=add_version))
    page = models.ContactPageV0_16.model_validate({"items": [{"id": CONTACT_ID, "name": "x"}]})
    assert type(page.items[0]) is models.ContactOut
    assert not hasattr(models, "ContactOutV0_16")


def contacts(*kinds: str, tags: list[str], versioned: bool) -> dict[str, Any]:
    """Return a contact of one of ``kinds`` with ``tags`` by default, and a page of contacts."""
    contact = strict(id={"type": "string"}, kind={"type": "string", "enum": list(kinds)})
    contact["properties"]["tags"] = {"type": "array", "items": {"type": "string"}, "default": tags}
    page = strict(items={"type": "array", "items": ref("ContactOut")})
    if versioned:
        add_version(page)
    return {"ContactOut": contact, "ContactPage": page}


def test_a_held_model_whose_choice_alone_changes_is_the_newest_in_a_variant(
    tmp_path: Path,
) -> None:
    """The page gains a field, the contact a value of its kind: no copy of the contact.

    A choice reads any value; Lekto 0.16 answers the contact alone and in a page alike.
    """
    old = contacts("person", "company", tags=[], versioned=False)
    new = contacts("person", "company", "group", tags=[], versioned=True)
    models, source, registry = reading(tmp_path, old, new, "ContactOut", "ContactPage")
    assert "ContactOutV0_16" not in source
    assert "models.ContactOut:" not in registry
    page = models.ContactPageV0_16.model_validate({"items": [{"id": "c1", "kind": "company"}]})
    assert type(page.items[0]) is models.ContactOut


def test_a_held_choice_of_one_value_that_gains_another_is_the_newest_in_a_variant(
    tmp_path: Path,
) -> None:
    """The contact's kind has one value in 0.16 and two in 0.17; the page gains a field.

    pydantic writes a choice of one value as a constant: the self-check sets it aside as well.
    """
    old = contacts("person", tags=[], versioned=False)
    new = contacts("person", "company", tags=[], versioned=True)
    models, source, _ = reading(tmp_path, old, new, "ContactOut", "ContactPage")
    assert "ContactOutV0_16" not in source
    page = models.ContactPageV0_16.model_validate({"items": [{"id": "c1", "kind": "person"}]})
    assert type(page.items[0]) is models.ContactOut


def test_a_held_model_whose_field_alone_is_deprecated_is_the_newest_in_a_variant(
    tmp_path: Path,
) -> None:
    """The page gains a field, the contact deprecates its kind: no copy of the contact.

    A deprecation reads alike; Lekto 0.16 answers the contact alone and in a page alike.
    """
    old = contacts("person", "company", tags=[], versioned=False)
    new = contacts("person", "company", tags=[], versioned=True)
    new["ContactOut"]["properties"]["kind"]["deprecated"] = True
    models, source, registry = reading(tmp_path, old, new, "ContactOut", "ContactPage")
    assert "deprecated=True" in source
    assert "ContactOutV0_16" not in source
    assert "models.ContactOut:" not in registry
    page = models.ContactPageV0_16.model_validate({"items": [{"id": "c1", "kind": "company"}]})
    assert type(page.items[0]) is models.ContactOut


def test_a_default_alone_makes_a_variant(tmp_path: Path) -> None:
    """The contact's tags are ``inbox`` by default in 0.17: Lekto 0.16 means none, everywhere."""
    old = contacts("person", "company", tags=[], versioned=False)
    new = contacts("person", "company", tags=["inbox"], versioned=True)
    models, source, registry = reading(tmp_path, old, new, "ContactOut", "ContactPage")
    assert '    models.ContactOut: (("0.16", models.ContactOutV0_16),),\n' in registry
    assert "type ContactOutAny = ContactOut | ContactOutV0_16\n" in source
    contact = {"id": "c1", "kind": "company"}
    alone = models.ContactOutV0_16.model_validate(contact)
    held = models.ContactPageV0_16.model_validate({"items": [contact]}).items[0]
    assert type(held) is type(alone)
    assert alone.tags == held.tags == []
    assert models.ContactOut.model_validate(contact).tags == ["inbox"]


@pytest.mark.parametrize("default", [{}, {"default": None}], ids=["none", "null"])
def test_a_field_that_only_becomes_required_makes_no_variant(
    tmp_path: Path, default: dict[str, Any]
) -> None:
    """0.17 requires the note Lekto 0.16 answers as well: both read as one model, which has it."""
    note = {"anyOf": [{"type": "string"}, {"type": "null"}]}
    old = {"ContactOut": strict(id={"type": "string"}), "ContactPage": OLD_SCHEMAS["ContactPage"]}
    old["ContactOut"]["properties"]["note"] = {**note, **default}
    new = deepcopy(old)
    new["ContactOut"] = strict(id={"type": "string"}, note=note)
    models, _, registry = reading(tmp_path, old, new, "ContactOut", "ContactPage")
    assert not hasattr(models, "ContactOutV0_16")
    assert "models.ContactOut:" not in registry
    assert models.ContactOut.model_validate({"id": "c1", "note": None}).note is None
    with pytest.raises(ValidationError, match="note"):
        models.ContactOut.model_validate({"id": "c1"})


def test_a_field_that_becomes_required_with_another_type_makes_a_variant(tmp_path: Path) -> None:
    """The note is a number in 0.17: Lekto 0.16 may leave it out."""
    old = {"ContactOut": strict(id={"type": "string"})}
    old["ContactOut"]["properties"]["note"] = {"type": "string"}
    new = {"ContactOut": strict(id={"type": "string"}, note={"type": "integer"})}
    models, _, _ = reading(tmp_path, old, new, "ContactOut")
    assert models.ContactOutV0_16.model_validate({"id": "c1"}).note is None
    with pytest.raises(ValidationError, match="note"):
        models.ContactOut.model_validate({"id": "c1"})


def test_a_field_of_a_request_that_becomes_required_is_left_as_it_is() -> None:
    """The rule is for what a client reads: what an older Lekto takes without a field stays."""

    def require(schema: dict[str, Any]) -> None:
        schema["required"] = ["name"]

    apis = {
        "0.16": description("0.16", OLD_SCHEMAS),
        "0.17": description("0.17", newer(ContactPatch=require)),
    }
    assert variants.settled(apis["0.16"], apis["0.17"]) == set()
    assert variants.settle(apis) == apis


def laid_out(*, title: bool, versioned: bool) -> dict[str, Any]:
    """Return a contact whose layout shows its title by default or not, and a page of them."""
    found = contacts("person", "company", tags=[], versioned=versioned)
    found["ContactOut"]["properties"]["layout"] = {
        "type": "object",
        "additionalProperties": {"type": "boolean"},
        "default": {"title": title, "body": True},
    }
    return found


@pytest.mark.parametrize("versioned", [False, True])
def test_a_default_that_changes_under_a_key_named_like_a_text_makes_a_variant(
    tmp_path: Path, *, versioned: bool
) -> None:
    """0.17 shows no title by default: a default's keys are data, whatever they are called.

    Lekto 0.16 shows it, alone and in a page, whether the page gains a field or not.
    """
    old = laid_out(title=True, versioned=False)
    new = laid_out(title=False, versioned=versioned)
    models, _, registry = reading(tmp_path, old, new, "ContactOut", "ContactPage")
    assert '    models.ContactOut: (("0.16", models.ContactOutV0_16),),\n' in registry
    contact = {"id": "c1", "kind": "company"}
    alone = models.ContactOutV0_16.model_validate(contact)
    held = models.ContactPageV0_16.model_validate({"items": [contact]}).items[0]
    assert type(held) is type(alone)
    assert alone.layout == held.layout == {"title": True, "body": True}
    assert models.ContactOut.model_validate(contact).layout == {"title": False, "body": True}


def test_a_default_is_taken_as_it_is_and_a_property_named_default_is_a_schema() -> None:
    """Both the shape and the self-check keep a default's ``title``, not a property's."""
    for outline in (variants._outline, generate_models._comparable):
        assert outline({"default": {"title": True}}) != outline({"default": {"title": False}})
        titled = {"properties": {"default": {"type": "boolean", "title": "Default"}}}
        assert outline(titled) == outline({"properties": {"default": {"type": "boolean"}}})


def test_a_default_that_looks_like_a_choice_keeps_its_value(tmp_path: Path) -> None:
    """A default is data: one with ``type`` and ``enum`` is no choice to open."""
    value = {"type": "string", "enum": ["invoice"]}

    def with_default(schema: dict[str, Any]) -> None:
        schema["properties"]["options"] = {"type": "object", "default": value}

    models, _ = built(tmp_path, newer(ContactOut=with_default))
    contact = {"id": CONTACT_ID, "name": "Muster GmbH"}
    assert models.ContactOut.model_validate(contact).options == value


def test_the_scripts_order_the_versions_as_the_package_does_and_refuse_an_unreadable_one() -> None:
    """``0.9`` comes before ``0.16``; the package skips a version it cannot read, a script stops."""
    assert sorted(["0.16", "0.9", "1.0"], key=variants.key) == ["0.9", "0.16", "1.0"]
    assert variants.key("0.16") == _versions.version_key("0.16")
    with pytest.raises(ValueError, match=r"not a version of the API: '0\.16\.1'"):
        variants.key("0.16.1")


def turning(*angles: int) -> dict[str, Any]:
    """Return an object turned by one of ``angles``, a closed choice of numbers."""
    return strict(angle={"type": "integer", "enum": list(angles)})


def test_a_choice_of_numbers_that_loses_one_makes_a_variant(tmp_path: Path) -> None:
    """0.17 no longer turns a page by 180: only a choice of strings reads any value."""
    old, new = {"TurnOut": turning(0, 90, 180)}, {"TurnOut": turning(0, 90)}
    models, _, registry = reading(tmp_path, old, new, "TurnOut")
    assert '    models.TurnOut: (("0.16", models.TurnOutV0_16),),\n' in registry
    assert models.TurnOutV0_16.model_validate({"angle": 180}).angle == 180
    with pytest.raises(ValidationError, match="angle"):
        models.TurnOut.model_validate({"angle": 180})


def test_a_copied_older_model_stands_after_what_it_names(tmp_path: Path) -> None:
    """A copy of an older model stands after the enumeration it names.

    The items of a page, no component of their own, gain a field: the page's variant holds the
    older item as a copy, which names the kind the newest module defines.
    """

    def page(*added: str) -> dict[str, Any]:
        item = strict(kind=ref("ContactKind"), **{name: {"type": "string"} for name in added})
        return {
            "ContactKind": {"type": "string", "enum": ["person", "company"]},
            "ContactPage": strict(items={"type": "array", "items": item}),
        }

    models, source, _ = reading(tmp_path, page(), page("nickname"), "ContactPage")
    found = models.ContactPageV0_16.model_validate({"items": [{"kind": "company"}]})
    assert type(found.items[0]).__name__ == "ItemV0_16"
    assert source.index("type ContactKind") < source.index("class ItemV0_16")
    assert source.index("class ItemV0_16") < source.index("class ContactPageV0_16")


def test_a_held_item_whose_choice_of_numbers_changes_comes_along(tmp_path: Path) -> None:
    """The items of a page, no component of their own, lose an angle; the page gains a field.

    A closed choice counts where names are kept, too: the page of 0.16 holds the older item.
    """
    old = {"PageOut": strict(items={"type": "array", "items": turning(0, 90, 180)})}
    new = {"PageOut": strict(items={"type": "array", "items": turning(0, 90)})}
    add_version(new["PageOut"])
    models, _, _ = reading(tmp_path, old, new, "PageOut")
    assert models.PageOutV0_16.model_validate({"items": [{"angle": 180}]}).items[0].angle == 180
    with pytest.raises(ValidationError, match="angle"):
        models.PageOut.model_validate({"items": [{"angle": 180}], "version": 2})


def action(kind: str, **properties: Any) -> dict[str, Any]:
    """Return an action of a rule: its ``type`` is ``kind``."""
    return strict(type={"type": "string", "const": kind}, **properties)


RULE_SCHEMAS: dict[str, Any] = {
    "SetTitleAction": action("set_title", title={"type": "string"}),
    "AddTagsAction": action("add_tags", tag_ids={"type": "array", "items": {"type": "string"}}),
    "RuleOut": strict(
        name={"type": "string"},
        actions={
            "type": "array",
            "items": {
                "oneOf": [ref("SetTitleAction"), ref("AddTagsAction")],
                "discriminator": {
                    "propertyName": "type",
                    "mapping": {
                        "set_title": "#/components/schemas/SetTitleAction",
                        "add_tags": "#/components/schemas/AddTagsAction",
                    },
                },
            },
        },
    ),
}


def test_a_changed_member_of_a_union_changes_the_union(tmp_path: Path) -> None:
    """An action gains a required field: the rule's union of actions holds the older one."""
    new = deepcopy(RULE_SCHEMAS)
    new["SetTitleAction"]["properties"]["pattern"] = {"type": "boolean"}
    new["SetTitleAction"]["required"].append("pattern")
    models, _, _ = reading(tmp_path, RULE_SCHEMAS, new, "RuleOut")
    rule = {"name": "Muster", "actions": [{"type": "set_title", "title": "Muster Rechnung"}]}
    first = models.RuleOutV0_16.model_validate(rule).actions[0]
    assert type(first) is models.SetTitleActionV0_16
    assert first.title == "Muster Rechnung"


def test_a_model_changed_two_levels_down_changes_those_above(tmp_path: Path) -> None:
    """The totals in a report's summary gain a field: the summary comes along as it was."""
    old = {
        "ReportOut": strict(
            name={"type": "string"}, summary=strict(totals=strict(count={"type": "integer"}))
        )
    }
    new = deepcopy(old)
    totals = new["ReportOut"]["properties"]["summary"]["properties"]["totals"]
    totals["properties"]["sum"] = {"type": "integer"}
    totals["required"].append("sum")
    models, _, _ = reading(tmp_path, old, new, "ReportOut")
    report = models.ReportOutV0_16.model_validate(
        {"name": "Muster", "summary": {"totals": {"count": 3}}}
    )
    assert type(report.summary).__name__ == "SummaryV0_16"
    assert type(report.summary.totals).__name__ == "TotalsV0_16"


def test_a_variant_that_holds_the_newest_beside_its_copy_stops_the_run() -> None:
    """Without their suffix, the newest group and the older copy would fall on one name."""
    old = strict(all={"type": "array"})
    new = strict(all={"type": "array"}, flag={"type": "boolean"})
    merged = {
        "$defs": {"Group": new, "GroupV0_17": old},
        "properties": {"conditions": {"$ref": "#/$defs/GroupV0_17"}},
        "type": "object",
    }
    with pytest.raises(SystemExit, match="the variant holds Group and GroupV0_17"):
        generate_models._comparable(merged)


FOLDER_SCHEMAS: dict[str, Any] = {
    "FolderOut": strict(id={"type": "string"}, entries={"type": "array", "items": ref("EntryOut")}),
    "EntryOut": strict(
        name={"type": "string"}, folder={"anyOf": [ref("FolderOut"), {"type": "null"}]}
    ),
}


@pytest.mark.parametrize("listed", ["FolderOut", "EntryOut"])
def test_read_models_that_hold_each_other_change_together(tmp_path: Path, listed: str) -> None:
    """A folder holds entries, an entry its folder; the folder gains a field.

    Both get a variant whichever the description lists first, and the one that names the other
    before it is defined is finished once its module is.
    """
    old = first(listed, FOLDER_SCHEMAS)
    new = first(listed, FOLDER_SCHEMAS)
    add_version(new["FolderOut"])
    models, _, registry = reading(tmp_path, old, new, "FolderOut")
    assert '    models.EntryOut: (("0.16", models.EntryOutV0_16),),\n' in registry
    entry = models.EntryOutV0_16.model_validate(
        {"name": "Muster", "folder": {"id": "f1", "entries": [{"name": "Muster", "folder": None}]}}
    )
    assert type(entry.folder) is models.FolderOutV0_16
    assert type(entry.folder.entries[0]) is models.EntryOutV0_16


GROUP_SCHEMAS: dict[str, Any] = {
    "ConditionOut": strict(field={"type": "string"}),
    "AllGroup": strict(all=ref("GroupItems")),
    "AnyGroup": strict(any=ref("GroupItems")),
    "GroupItems": {
        "type": "array",
        "items": {"anyOf": [ref("ConditionOut"), ref("AllGroup"), ref("AnyGroup")]},
    },
    "FilterOut": strict(conditions={"anyOf": [ref("AllGroup"), ref("AnyGroup")]}),
}


@pytest.mark.parametrize("listed", ["AllGroup", "AnyGroup"])
def test_a_changed_recursive_group_changes_its_items(tmp_path: Path, listed: str) -> None:
    """A group of conditions gains a field: every group, also one inside a group, is the older."""
    old = first(listed, GROUP_SCHEMAS)
    new = first(listed, GROUP_SCHEMAS)
    new["AllGroup"]["properties"]["negate"] = {"type": "boolean"}
    new["AllGroup"]["required"].append("negate")
    models, _, registry = reading(tmp_path, old, new, "FilterOut")
    assert '    models.AnyGroup: (("0.16", models.AnyGroupV0_16),),\n' in registry
    inner = {"all": [{"field": "title"}]}
    found = models.FilterOutV0_16.model_validate({"conditions": {"any": [inner]}})
    assert type(found.conditions) is models.AnyGroupV0_16
    assert type(found.conditions.any[0]) is models.AllGroupV0_16
    found = models.FilterOutV0_16.model_validate({"conditions": {"all": [inner]}})
    assert type(found.conditions.all[0]) is models.AllGroupV0_16


def test_models_that_all_name_each_other_are_shaped_at_once() -> None:
    """Six models, each naming the other five: one shape for the cycle, not one per way in."""
    names = [f"Node{index}" for index in range(6)]
    schemas = {
        name: {
            "type": "object",
            "properties": {
                other.lower(): {"anyOf": [ref(other), {"type": "null"}]}
                for other in names
                if other != name
            },
        }
        for name in names
    }
    start = time.perf_counter()
    found = variants.shapes({"components": {"schemas": schemas}})
    assert time.perf_counter() - start < 1
    assert set(found) == set(names)


def test_a_model_renamed_in_the_same_shape_changes_no_shape() -> None:
    """``MailRuleRefOut`` became ``IntakeRuleRefOut`` (0.20): what names it keeps its shape.

    Another shape behind the new name changes it.
    """

    def described(name: str, **fields: Any) -> dict[str, Any]:
        rule = {"type": "object", "properties": {"id": {"type": "string"}, **fields}}
        mail = {"type": "object", "properties": {"rule": ref(name)}, "required": ["rule"]}
        return {"components": {"schemas": {name: rule, "MailOut": mail}}}

    older = variants.shapes(described("MailRuleRefOut"))["MailOut"]
    assert variants.shapes(described("IntakeRuleRefOut"))["MailOut"] == older
    changed = described("IntakeRuleRefOut", enabled={"type": "boolean"})
    assert variants.shapes(changed)["MailOut"] != older


def trashed(name: str, **fields: Any) -> dict[str, Any]:
    """Return a page of a document whose trash names another one, as the component ``name``."""
    return {
        name: strict(id={"type": "string"}, **fields),
        "TrashOut": strict(into={"type": "array", "items": ref(name)}),
        "PageOut": strict(trash=ref("TrashOut")),
    }


@pytest.mark.parametrize("both", [False, True], ids=["alone", "beside the new name"])
def test_a_model_the_newest_api_only_names_otherwise_is_the_newest_in_a_variant(
    tmp_path: Path, *, both: bool
) -> None:
    """0.17 names ``IntoOut`` ``RefOut`` and versions the page: the trash is one class in both."""
    old = trashed("IntoOut") | (trashed("RefOut") if both else {})
    old["TrashOut"] = trashed("IntoOut")["TrashOut"]
    new = trashed("RefOut")
    add_version(new["PageOut"])
    models, _, registry = reading(tmp_path, old, new, "PageOut", "TrashOut")
    page = models.PageOutV0_16.model_validate({"trash": {"into": [{"id": "d1"}]}})
    assert type(page.trash) is models.TrashOut
    assert type(page.trash.into[0]) is models.RefOut
    assert issubclass(models.PageOut, models.PageOutV0_16)
    assert "models.TrashOut:" not in registry
    assert not hasattr(models, "IntoOutV0_16")


def test_a_model_of_another_shape_under_a_new_name_keeps_its_own() -> None:
    """Not a new name alone: the newest one has a title, or the old name stands for two models."""
    newest = answering("0.17", trashed("RefOut", title={"type": "string"}), "PageOut")
    apis = {"0.16": answering("0.16", trashed("IntoOut"), "PageOut"), "0.17": newest}
    assert variants.renamed(apis["0.16"], newest) == {}
    assert variants.align(apis) == apis
    two = trashed("RefOut") | {"OtherOut": strict(id={"type": "string"})}
    two["PageOut"] = strict(trash=ref("TrashOut"), into=ref("OtherOut"))
    old = trashed("IntoOut")
    old["PageOut"] = strict(trash=ref("TrashOut"), into=ref("IntoOut"))
    assert variants.renamed(answering("0.16", old), answering("0.17", two)) == {}


# Long enough that ruff wraps the field over lines.
LONG = "managed_by_the_document_type_id"


def wrapped(*types: str) -> dict[str, Any]:
    """Return a schema with a field ruff wraps, of one of ``types`` or null."""
    field = {
        "anyOf": [*({"type": kind} for kind in types), {"type": "null"}],
        "title": "Managed By The Document Type Id",
    }
    return {"RuleOut": strict(id={"type": "string", "title": "Id"}, **{LONG: field})}


def test_a_wrapped_field_that_may_be_missing_now_is_a_break(tmp_path: Path) -> None:
    """The wrapped field is no longer required: the newest form stands alone."""
    old = wrapped("string")
    new = wrapped("string")
    new["RuleOut"]["required"] = ["id"]
    add_version(new["RuleOut"])
    models, _, _ = reading(tmp_path, old, new, "RuleOut")
    assert not issubclass(models.RuleOut, models.RuleOutV0_16)
    assert (
        models.RuleOut.model_validate({"id": "r1", "version": 2}).managed_by_the_document_type_id
        is None
    )


def test_a_wrapped_field_of_another_type_is_a_break(tmp_path: Path) -> None:
    """The wrapped field is a number now: the newest form stands alone."""
    new = wrapped("integer")
    add_version(new["RuleOut"])
    models, _, _ = reading(tmp_path, wrapped("string"), new, "RuleOut")
    assert not issubclass(models.RuleOut, models.RuleOutV0_16)


def test_the_newest_form_that_inherits_keeps_its_config_and_docstring(tmp_path: Path) -> None:
    """The newest form adds a field and forbids others as before: it says so, with its docstring."""
    forbidding = {"additionalProperties": False, "description": "A rule."}
    old = {"RuleOut": {**strict(id={"type": "string"}), **forbidding}}
    new = deepcopy(old)
    add_version(new["RuleOut"])
    new["RuleOut"]["description"] = "A rule with its version."
    models, _, _ = reading(tmp_path, old, new, "RuleOut")
    assert issubclass(models.RuleOut, models.RuleOutV0_16)
    assert models.RuleOut.model_config.get("extra") == "forbid"
    assert " ".join(models.RuleOut.__doc__.split()) == "A rule with its version."
    with pytest.raises(ValidationError, match="extra_forbidden"):
        models.RuleOut.model_validate({"id": "r1", "version": 2, "name": "Muster"})


def test_a_form_that_adds_a_field_and_rewords_another_inherits_with_the_new_words(
    tmp_path: Path,
) -> None:
    """0.17 adds a version and describes the id anew: it inherits, and its id says so."""
    old = {
        "RuleOut": strict(
            id={"type": "string", "description": "What names the rule."}, name={"type": "string"}
        )
    }
    new = deepcopy(old)
    new["RuleOut"]["properties"]["id"]["description"] = "What names the rule, for good."
    add_version(new["RuleOut"])
    models, source, _ = reading(tmp_path, old, new, "RuleOut")
    assert issubclass(models.RuleOut, models.RuleOutV0_16)
    newest = source.split("class RuleOut(RuleOutV0_16):\n")[1].split("\n\n\n")[0]
    assert "What names the rule, for good." in newest
    assert "name: str" not in newest


FORBIDDING_RULE: dict[str, Any] = {
    "RuleOut": {**strict(id={"type": "string"}), "additionalProperties": False}
}


def test_a_newest_form_that_no_longer_forbids_other_fields_stands_alone(tmp_path: Path) -> None:
    """0.16 forbids other fields, 0.17 adds one and forbids no more: it reads what 0.17 adds."""
    new = {"RuleOut": strict(id={"type": "string"}, version={"type": "integer"})}
    models, _, registry = reading(tmp_path, FORBIDDING_RULE, new, "RuleOut")
    assert '    models.RuleOut: (("0.16", models.RuleOutV0_16),),\n' in registry
    assert not issubclass(models.RuleOut, models.RuleOutV0_16)
    assert models.RuleOut.model_validate({"id": "r1", "version": 2, "name": "Muster"}).version == 2


def test_a_form_that_only_stops_forbidding_other_fields_stands_alone(tmp_path: Path) -> None:
    """Only the configuration changes: the newest form does not take the older one's."""
    models, _, _ = reading(
        tmp_path, FORBIDDING_RULE, {"RuleOut": strict(id={"type": "string"})}, "RuleOut"
    )
    assert models.RuleOut.model_validate({"id": "r1", "name": "Muster"}).id == "r1"
    with pytest.raises(ValidationError, match="extra_forbidden"):
        models.RuleOutV0_16.model_validate({"id": "r1", "name": "Muster"})


def test_an_older_form_that_allows_other_fields_keeps_them_to_itself(tmp_path: Path) -> None:
    """0.16 keeps other fields, 0.17 adds one and says nothing of others: it stands alone."""
    old = {"RuleOut": {**strict(id={"type": "string"}), "additionalProperties": True}}
    new = {"RuleOut": strict(id={"type": "string"}, version={"type": "integer"})}
    models, _, _ = reading(tmp_path, old, new, "RuleOut")
    older = models.RuleOutV0_16.model_validate({"id": "r1", "name": "Muster"})
    assert older.model_extra == {"name": "Muster"}
    newest = models.RuleOut.model_validate({"id": "r1", "version": 2, "name": "Muster"})
    assert newest.model_extra is None


@pytest.mark.parametrize("forbids", [False, True])
def test_a_form_without_fields_keeps_its_config_and_docstring(
    tmp_path: Path, *, forbids: bool
) -> None:
    """The newest form has no fields and forbids others, whether the older one did or not.

    An empty ``required`` is all else that changes: datamodel-codegen writes both alike.
    """
    old: dict[str, dict[str, Any]] = {
        "EmptyOut": {"type": "object", "properties": {}, "description": "Nothing yet."}
    }
    if forbids:
        old["EmptyOut"]["additionalProperties"] = False
    new = {
        "EmptyOut": {
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
            "description": "Nothing at all.",
        }
    }
    models, _, registry = reading(tmp_path, old, new, "EmptyOut")
    assert '    models.EmptyOut: (("0.16", models.EmptyOutV0_16),),\n' in registry
    assert models.EmptyOut.model_config.get("extra") == "forbid"
    assert " ".join(models.EmptyOut.__doc__.split()) == "Nothing at all."


def test_a_newest_class_that_does_not_read_as_its_api_stops_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The self-check of the newest class: one that inherits the older form's configuration."""
    monkeypatch.setattr(variants, "_config", lambda _source: None)
    new = {"RuleOut": strict(id={"type": "string"}, version={"type": "integer"})}
    apis = {
        "0.16": answering("0.16", FORBIDDING_RULE, "RuleOut"),
        "0.17": answering("0.17", new, "RuleOut"),
    }
    with pytest.raises(SystemExit, match=r"^RuleOut does not read as RuleOut of the API 0\.17$"):
        generate_models.build(apis)


def test_a_variant_names_what_only_its_own_api_imports(tmp_path: Path) -> None:
    """An id is a UUID in 0.16 and a number in 0.17, whose module imports no ``UUID``."""
    old = {"JobOut": strict(id={"type": "string", "format": "uuid"}, kind={"type": "string"})}
    new = deepcopy(old)
    new["JobOut"]["properties"]["id"] = {"type": "integer"}
    models, _, _ = reading(tmp_path, old, new, "JobOut")
    job = models.JobOutV0_16.model_validate({"id": CONTACT_ID, "kind": "ocr"})
    assert str(job.id) == CONTACT_ID


def test_a_variant_names_an_import_the_newest_module_names_otherwise(tmp_path: Path) -> None:
    """0.17 has a field named ``date``: its module imports ``date as date_aliased``.

    The variant of 0.16 keeps its plain ``date``, imported beside it.
    """
    old = {
        "PeriodOut": strict(start={"type": "string", "format": "date"}),
        "DayOut": strict(count={"type": "integer"}),
    }
    new = deepcopy(old)
    new["PeriodOut"]["properties"]["start"] = {"type": "string"}
    new["DayOut"]["properties"]["date"] = {"type": "string", "format": "date"}
    new["DayOut"]["required"].append("date")
    models, source, _ = reading(tmp_path, old, new, "PeriodOut", "DayOut")
    assert str(models.PeriodOutV0_16.model_validate({"start": "2025-03-14"}).start) == "2025-03-14"
    assert "\nfrom datetime import date\n" in source
    assert "    start: date\n" in source


@pytest.mark.parametrize("optional", [True, False])
def test_a_variant_keeps_its_alias_of_an_import_the_newest_names_plainly(
    tmp_path: Path, *, optional: bool
) -> None:
    """0.16 has a field named ``date`` and imports ``date as date_aliased``; 0.17 renamed it."""
    day = {"type": "string", "format": "date"}
    field = {"anyOf": [day, {"type": "null"}], "default": None} if optional else day
    old = {
        "DayOut": {
            "type": "object",
            "properties": {"date": field, "count": {"type": "integer"}},
            "required": ["count"] if optional else ["date", "count"],
        },
        "PeriodOut": strict(start=day),
    }
    new = deepcopy(old)
    new["DayOut"]["properties"]["day"] = new["DayOut"]["properties"].pop("date")
    new["DayOut"]["required"] = ["count"] if optional else ["day", "count"]
    models, source, _ = reading(tmp_path, old, new, "DayOut", "PeriodOut")
    found = models.DayOutV0_16.model_validate({"date": "2025-03-14", "count": 2})
    assert str(found.date) == "2025-03-14"
    assert "\nfrom datetime import date as date_aliased\n" in source


def test_a_variant_renames_an_import_the_newest_module_defines(tmp_path: Path) -> None:
    """0.16 imports ``UUID``, 0.17 defines a component of that name, which its job's id now is."""
    old = {"JobOut": strict(id={"type": "string", "format": "uuid"})}
    new = {"UUID": strict(value={"type": "string"}), "JobOut": strict(id=ref("UUID"))}
    models, source, _ = reading(tmp_path, old, new, "JobOut")
    assert "\nfrom uuid import UUID as UUIDV0_16\n" in source
    assert str(models.JobOutV0_16.model_validate({"id": CONTACT_ID}).id) == CONTACT_ID
    assert models.JobOut.model_validate({"id": {"value": "Muster"}}).id.value == "Muster"


def test_a_copy_renames_names_alone_and_keeps_its_docstring(tmp_path: Path) -> None:
    """A name allows longer values in 0.17: its copy keeps its text, and so does what names it."""

    def contact(length: int) -> dict[str, Any]:
        name = {"type": "string", "maxLength": length, "description": "What a person calls it."}
        out = strict(id={"type": "string"}, name={**ref("Name"), "title": "Name"})
        out["properties"]["name"]["description"] = "The Name a person gave it."
        return {"Name": name, "ContactOut": out}

    new = contact(300)
    add_version(new["ContactOut"])
    models, source, _ = reading(tmp_path, contact(200), new, "ContactOut")
    assert models.ContactOutV0_16.model_fields["name"].title == "Name"
    assert "The NameV0_16" not in source
    assert source.count("What a person calls it.") == 2
    with pytest.raises(ValidationError, match="at most 200"):
        models.ContactOutV0_16.model_validate({"id": "c1", "name": "x" * 201})


def test_a_component_whose_name_is_no_python_name_gets_a_variant(tmp_path: Path) -> None:
    """datamodel-codegen names the class of ``RuleOut-Output`` ``RuleOutOutput``."""
    old = {"RuleOut-Output": strict(id={"type": "string"})}
    new = deepcopy(old)
    add_version(new["RuleOut-Output"])
    models, _, registry = reading(tmp_path, old, new, "RuleOut-Output")
    assert '    models.RuleOutOutput: (("0.16", models.RuleOutOutputV0_16),),\n' in registry
    assert type(models.RuleOutOutputV0_16.model_validate({"id": "r1"})) is models.RuleOutOutputV0_16


def test_a_read_component_without_a_class_stops_the_run() -> None:
    """A component the client reads must have its class in every module that describes it."""
    descriptions = {
        api: answering(api, {"RuleOut": strict(id={"type": "string"})}, "RuleOut")
        for api in ("0.16", "0.17")
    }
    modules = dict.fromkeys(descriptions, "class Other:\n    id: str\n")
    with pytest.raises(SystemExit, match=r"RuleOut has no class in the module of the API 0\.16"):
        variants.variants(modules, descriptions)


def test_a_model_only_a_webhook_reads_gets_a_variant() -> None:
    """What Lekto sends to a webhook is read, too: its older shape gets a variant."""

    def sending(api: str, schemas: dict[str, Any]) -> dict[str, Any]:
        found = answering(api, schemas)
        body = {"content": {"application/json": {"schema": ref("EventOut")}}}
        found["webhooks"] = {"document.updated": {"post": {"requestBody": body}}}
        return found

    old = {"EventOut": strict(id={"type": "string"})}
    new = deepcopy(old)
    add_version(new["EventOut"])
    _, registry = generate_models.build(
        {"0.16": sending("0.16", old), "0.17": sending("0.17", new)}
    )
    assert '    models.EventOut: (("0.16", models.EventOutV0_16),),\n' in registry


def test_a_model_an_api_in_between_lacks_keeps_the_variant_before(tmp_path: Path) -> None:
    """0.17 lacks the contact: Lekto 0.16 still answers it without the ``version`` of 0.18."""
    newest = newer(ContactOut=add_version)
    without = {name: schema for name, schema in OLD_SCHEMAS.items() if name == "ContactPatch"}
    gap = description("0.17", without)
    for item in gap["paths"].values():
        for operation in item.values():
            operation["responses"] = {}
    apis = {
        "0.16": description("0.16", OLD_SCHEMAS),
        "0.17": gap,
        "0.18": description("0.18", newest),
    }
    source, registry = generate_models.build(apis)
    models = loaded(source, tmp_path / "merged_gap.py")
    assert '    models.ContactOut: (("0.16", models.ContactOutV0_16),),\n' in registry
    old = {"id": CONTACT_ID, "name": "Muster GmbH"}
    assert models.ContactOutV0_16.model_validate(old).name == "Muster GmbH"
    with pytest.raises(ValidationError, match="version"):
        models.ContactOut.model_validate(old)


def test_a_form_field_an_older_api_lacks_is_registered(tmp_path: Path) -> None:
    """A field of a multipart body counts as what the operation takes."""

    def uploading(api: str, *fields: str) -> dict[str, Any]:
        found = description(api, OLD_SCHEMAS)
        form = {"type": "object", "properties": {name: {"type": "string"} for name in fields}}
        body = {"content": {"multipart/form-data": {"schema": form}}}
        found["paths"]["/documents"] = {"post": {"requestBody": body, "responses": {}}}
        return found

    apis = {"0.16": uploading("0.16", "file"), "0.17": uploading("0.17", "file", "note")}
    _, registry = generate_models.build(apis)
    module = loaded(registry, tmp_path / "apis_form.py")
    assert module.SENT == {"POST /documents": {"note": "0.17"}}


def test_a_field_of_a_body_that_may_be_left_out_is_registered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deleting a user takes a body or none; 0.17 adds a field, which Lekto 0.16 is not sent."""

    def deleting(api: str, *fields: str) -> dict[str, Any]:
        properties = {name: {"type": "string"} for name in fields}
        removal = {"type": "object", "properties": properties, "additionalProperties": False}
        found = description(api, {**OLD_SCHEMAS, "UserRemovalIn": removal})
        schema = {"anyOf": [ref("UserRemovalIn"), {"type": "null"}]}
        body = {"content": {"application/json": {"schema": schema}}}
        found["paths"]["/users/{id}"] = {"delete": {"requestBody": body, "responses": {}}}
        return found

    apis = {"0.16": deleting("0.16", "spaces"), "0.17": deleting("0.17", "spaces", "note")}
    _, registry = generate_models.build(apis)
    module = loaded(registry, tmp_path / "apis_optional.py")
    assert module.SENT == {"DELETE /users/{}": {"note": "0.17"}}
    monkeypatch.setattr(_versions, "SENT", module.SENT)
    user_id = "u1"
    _versions.refuse_unless_taken("DELETE", t"/users/{user_id}", {"spaces"}, "0.16", None)
    with pytest.raises(LektoUnsupportedError, match=r"^DELETE /users/\{\} with note needs Lekto"):
        _versions.refuse_unless_taken("DELETE", t"/users/{user_id}", {"note"}, "0.16", None)


REMOVALS: dict[str, dict[str, Any]] = {
    "anyOf": {"anyOf": [ref("UserRemovalIn"), {"type": "null"}]},
    "oneOf": {"oneOf": [ref("UserRemovalIn"), {"type": "null"}]},
    "a reference to an anyOf": ref("MaybeRemoval"),
    "allOf": {"allOf": [ref("UserRemovalIn")]},
}


@pytest.mark.parametrize("body", REMOVALS)
def test_a_field_of_a_body_behind_a_reference_or_a_union_is_registered(body: str) -> None:
    """However the body of a deletion names its model, the field 0.17 adds is registered."""

    def deleting(*fields: str) -> dict[str, Any]:
        removal = {"type": "object", "properties": {name: {"type": "string"} for name in fields}}
        maybe = {"anyOf": [ref("UserRemovalIn"), {"type": "null"}]}
        content = {"application/json": {"schema": REMOVALS[body]}}
        return {
            "paths": {"/users/{id}": {"delete": {"requestBody": {"content": content}}}},
            "components": {"schemas": {"UserRemovalIn": removal, "MaybeRemoval": maybe}},
        }

    assert variants.taken(deleting("spaces", "note"))["DELETE /users/{}"] == {"spaces", "note"}
    _, sent = variants.since({"0.16": deleting("spaces"), "0.17": deleting("spaces", "note")})
    assert sent == {"DELETE /users/{}": {"note": "0.17"}}


def test_a_variant_that_does_not_read_as_its_api_stops_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The self-check: a summary taken from the newest module holds the newest totals."""
    old = {
        "ReportOut": strict(
            name={"type": "string"}, summary=strict(totals=strict(count={"type": "integer"}))
        )
    }
    new = deepcopy(old)
    add_version(new["ReportOut"]["properties"]["summary"]["properties"]["totals"])
    monkeypatch.setattr(variants._Merger, "_kept", lambda _merger, _api: {"Summary", "Totals"})
    apis = {
        "0.16": answering("0.16", old, "ReportOut"),
        "0.17": answering("0.17", new, "ReportOut"),
    }
    with pytest.raises(
        SystemExit, match=r"ReportOutV0_16 does not read as ReportOut of the API 0\.16"
    ):
        generate_models.build(apis)


def test_a_property_named_like_a_text_counts_in_the_self_check() -> None:
    """A property ``title`` is a field, not the title of a schema: one without it differs."""
    count = {"count": {"type": "integer"}}
    titled = {"type": "object", "properties": {"title": {"type": "string"}, **count}}
    untitled = {"type": "object", "properties": count}
    assert generate_models._comparable(titled) != generate_models._comparable(untitled)


def test_a_variant_without_a_property_named_like_a_text_stops_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The summary of 0.16 may have a ``title``; one taken from the newest module has none."""
    summary = strict(count={"type": "integer"})
    new = {"ReportOut": strict(name={"type": "string"}, summary=summary)}
    old = deepcopy(new)
    old["ReportOut"]["properties"]["summary"]["properties"]["title"] = {"type": "string"}
    add_version(new["ReportOut"])
    monkeypatch.setattr(variants._Merger, "_kept", lambda _merger, _api: {"Summary"})
    apis = {
        "0.16": answering("0.16", old, "ReportOut"),
        "0.17": answering("0.17", new, "ReportOut"),
    }
    with pytest.raises(
        SystemExit, match=r"ReportOutV0_16 does not read as ReportOut of the API 0\.16"
    ):
        generate_models.build(apis)


def test_two_variants_stand_oldest_first_and_the_alias_newest_first(tmp_path: Path) -> None:
    """0.17 adds a field, 0.18 breaks another: a chain of two variants."""

    def retype(schema: dict[str, Any]) -> None:
        schema["properties"]["name"] = {"type": "integer"}

    added = newer(ContactOut=add_version)
    broken = deepcopy(added)
    retype(broken["ContactOut"])
    apis = {
        "0.16": description("0.16", OLD_SCHEMAS),
        "0.17": description("0.17", added),
        "0.18": description("0.18", broken),
    }
    source, registry = generate_models.build(apis)
    models = loaded(source, tmp_path / "merged_chain.py")
    assert issubclass(models.ContactOutV0_17, models.ContactOutV0_16)
    assert not issubclass(models.ContactOut, models.ContactOutV0_17)
    assert "type ContactOutAny = ContactOut | ContactOutV0_17 | ContactOutV0_16\n" in source
    assert (
        "    models.ContactOut: (\n"
        '        ("0.16", models.ContactOutV0_16),\n'
        '        ("0.17", models.ContactOutV0_17),\n'
        "    ),\n"
    ) in registry


def test_a_field_no_longer_required_makes_a_variant(tmp_path: Path) -> None:
    """Only ``required`` changes: Lekto 0.16 always sends the name, 0.17 may leave it out."""

    def optional(schema: dict[str, Any]) -> None:
        schema["required"] = ["id"]

    models, _ = built(tmp_path, newer(ContactOut=optional))
    assert models.ContactOut.model_validate({"id": CONTACT_ID}).name is None
    with pytest.raises(ValidationError, match="name"):
        models.ContactOutV0_16.model_validate({"id": CONTACT_ID})


# What a client may send that an API takes and the API before it does not, below what the check
# before sending sees: an older Lekto answers it with 422.
UNCHECKED: dict[tuple[str, str], str] = {
    (
        "0.17",
        (
            "POST /documents metadata.review[].code: page_images_refused, vision_disputed, "
            "vision_failed, vision_omitted, vision_read_no_text, vision_read_poor, "
            "vision_read_primary"
        ),
    ): "ReasonCode gains the reasons of the vision model (Lekto 0.20); Lekto 0.19 answers 422",
    (
        "0.18",
        (
            "POST /documents metadata.review[].code: body_too_large, cursor_invalid, file_empty, "
            "file_type_unsupported, mail_pages_not_editable, sign_in_as_json, task_link_invalid, "
            "task_over, task_token_invalid, upload_too_large, webhook_tests_too_many"
        ),
    ): "ReasonCode gains the reasons of refused files, cursors, webhook tests and tasks "
    "(Lekto 0.20.1); Lekto 0.20.0 answers 422",
    ("0.19", "POST /documents metadata.review[].code: sum_field_invalid"): (
        "ReasonCode gains the refused field of a sum (Lekto 0.21.0); Lekto 0.20.2 answers 422"
    ),
    ("0.19", "POST /documents/bulk action.kind: set_field"): (
        "a change of many documents sets a field (Lekto 0.21.0); Lekto 0.20.2 answers 422"
    ),
    ("0.19", "POST /documents/bulk action.field_id"): (
        "the field of set_field (Lekto 0.21.0); Lekto 0.20.2 answers 422"
    ),
    ("0.19", "POST /documents/bulk action.value"): (
        "the value of set_field (Lekto 0.21.0); Lekto 0.20.2 answers 422"
    ),
    ("0.20", "GET /automation ?channel[]: folder"): (
        "the channel of intake folders (Lekto 0.22.0); Lekto 0.21.0 answers 422"
    ),
    ("0.20", "GET /automation/signals ?channel[]: folder"): (
        "the channel of intake folders (Lekto 0.22.0); Lekto 0.21.0 answers 422"
    ),
    (
        "0.20",
        (
            "POST /documents metadata.review[].code: bulk_search_too_wide, conditions_limit, "
            "conditions_too_long, file_in_trash, file_in_trash_unseen, folder_after_failed, "
            "folder_fallback_person_gone, folder_file_failed, folder_file_gone, "
            "folder_file_too_large, folder_file_unreadable, folder_io_failed, folder_link, "
            "folder_missing, folder_not_readable, folder_not_writable, folder_overlaps, "
            "folder_own_data, folder_paused, folder_rule_person_gone, "
            "folder_rule_space_unreachable, folder_rule_unreadable, folder_scan_failed, in_trash, "
            "lens_condition_breaks, lens_condition_cycle, lens_condition_depth, "
            "lens_condition_words, mail_fallback_person_gone, merged_into_trashed, "
            "merged_into_trashed_unseen, merged_into_uneditable, merged_into_uneditable_unseen, "
            "no_trashed_twin, not_in_trash, rule_conditions_dropped, rule_fact_kind_gone, "
            "rule_fact_role_gone, rule_template_fact_kind_gone, space_has_trash, "
            "webhook_template_fact_kind_gone"
        ),
    ): "ReasonCode gains the reasons of intake folders, the trash, a filter's conditions and the "
    "fallbacks and conditions an update drops (Lekto 0.22.0); Lekto 0.21.0 answers 422",
    ("0.20", "POST /documents/bulk action.kind: purge, restore"): (
        "a change of many documents empties or restores from the trash (Lekto 0.22.0); Lekto "
        "0.21.0 answers 422"
    ),
    (
        "0.20",
        (
            'POST /lenses filter.facts[].kind was {"type": "null"} {"type": "string"} and is '
            'required {"type": "string"}'
        ),
    ): "a fact of a lens names its kind (Lekto 0.22.0); Lekto 0.21.0 takes one too",
    (
        "0.20",
        (
            'PATCH /lenses/{} filter.facts[].kind was {"type": "null"} {"type": "string"} and is '
            'required {"type": "string"}'
        ),
    ): "a fact of a lens names its kind (Lekto 0.22.0); Lekto 0.21.0 takes one too",
    (
        "0.20",
        "POST /rules actions[].conditions.all[].field: folder, folder_filename, folder_subfolder",
    ): ("a rule's condition on an intake folder (Lekto 0.22.0); Lekto 0.21.0 answers 422"),
    (
        "0.20",
        "POST /rules actions[].conditions.any[].field: folder, folder_filename, folder_subfolder",
    ): ("a rule's condition on an intake folder (Lekto 0.22.0); Lekto 0.21.0 answers 422"),
    ("0.20", "POST /rules conditions.all[].field: folder, folder_filename, folder_subfolder"): (
        "a rule's condition on an intake folder (Lekto 0.22.0); Lekto 0.21.0 answers 422"
    ),
    ("0.20", "POST /rules conditions.any[].field: folder, folder_filename, folder_subfolder"): (
        "a rule's condition on an intake folder (Lekto 0.22.0); Lekto 0.21.0 answers 422"
    ),
    (
        "0.20",
        "PUT /rules/{} actions[].conditions.all[].field: folder, folder_filename, folder_subfolder",
    ): ("a rule's condition on an intake folder (Lekto 0.22.0); Lekto 0.21.0 answers 422"),
    (
        "0.20",
        "PUT /rules/{} actions[].conditions.any[].field: folder, folder_filename, folder_subfolder",
    ): ("a rule's condition on an intake folder (Lekto 0.22.0); Lekto 0.21.0 answers 422"),
    ("0.20", "PUT /rules/{} conditions.all[].field: folder, folder_filename, folder_subfolder"): (
        "a rule's condition on an intake folder (Lekto 0.22.0); Lekto 0.21.0 answers 422"
    ),
    ("0.20", "PUT /rules/{} conditions.any[].field: folder, folder_filename, folder_subfolder"): (
        "a rule's condition on an intake folder (Lekto 0.22.0); Lekto 0.21.0 answers 422"
    ),
    (
        "0.20",
        (
            'PATCH /webhooks/{} event_types was {"maxItems": 13, "type": "array"} '
            '{"type": "null"} and is {"maxItems": 15, "type": "array"} {"type": "null"}'
        ),
    ): "the events of the trash (Lekto 0.22.0); Lekto 0.21.0 answers 422 for 14 or 15",
    (
        "0.20",
        (
            'POST /webhooks event_types was {"default": [], "maxItems": 13, "type": "array"} '
            'and is {"default": [], "maxItems": 15, "type": "array"}'
        ),
    ): "the events of the trash (Lekto 0.22.0); Lekto 0.21.0 answers 422 for 14 or 15",
    (
        "0.20",
        (
            'PUT /push/preferences kinds was required {"maxItems": 4, "type": "array"} and is '
            'required {"maxItems": 5, "type": "array"}'
        ),
    ): "a push of a failed intake folder (Lekto 0.22.0); Lekto 0.21.0 answers 422 for 5",
    ("0.20", "PUT /push/preferences kinds[]: folder_failed"): (
        "a push of a failed intake folder (Lekto 0.22.0); Lekto 0.21.0 answers 422"
    ),
    **{
        ("0.20", f"{operation} filter.{name}"): (
            "a lens leaves out, takes documents without, holds the status and conditions "
            "(Lekto 0.22.0); Lekto 0.21.0 answers 422"
        )
        for operation in ("POST /lenses", "PATCH /lenses/{}")
        for name in (
            "conditions",
            "in_inbox",
            "not_contact_group_ids",
            "not_contact_ids",
            "not_document_type_group_ids",
            "not_document_type_ids",
            "not_space_ids",
            "not_tag_ids",
            "not_topic_ids",
            "without",
        )
    },
    **{
        ("0.21", f"{operation} assignment: template"): (
            "a field computed from its template (Lekto 0.23.0); Lekto 0.22.0 answers 422"
        )
        for operation in ("POST /fields", "PATCH /fields/{}")
    },
    **{
        ("0.21", f"{operation} assignment: template"): (
            "the choice it shares with the fields gains template (Lekto 0.23.0), which Lekto "
            "refuses for a tag (422 template_fields_only), as Lekto 0.22.0 does"
        )
        for operation in ("POST /tags", "PATCH /tags/{}")
    },
    ("0.21", "POST /templates/preview purpose: field"): (
        "the preview of a template field (Lekto 0.23.0); Lekto 0.22.0 answers 422"
    ),
    (
        "0.21",
        (
            "POST /documents metadata.review[].code: field_is_template, field_set_by_rules, "
            "field_used_by_retention, field_used_by_template_fields, resubmission_by_person, "
            "resubmission_in_past, resubmission_not_due, resubmission_without_base, "
            "rule_notifies_non_member, template_field_failed, template_field_missing, "
            "template_field_needs_template, template_fields_cycle, template_fields_only, "
            "template_only_for_template_fields, type_used_by_template_fields, user_deleted, "
            "user_not_deleted"
        ),
    ): "ReasonCode gains the reasons of template fields, resubmissions, rules that notify and "
    "deleted users (Lekto 0.23.0); Lekto 0.22.0 answers 422",
    ("0.21", "POST /documents/bulk action.kind: hide, resubmit, unhide"): (
        "a change of many documents resubmits, hides or shows them (Lekto 0.23.0); Lekto 0.22.0 "
        "answers 422"
    ),
    **{
        ("0.21", f"POST /documents/bulk action.{name}"): (
            "the day and note of resubmit (Lekto 0.23.0); Lekto 0.22.0 answers 422"
        )
        for name in ("day", "note")
    },
    **{
        ("0.21", f"{operation} {conditions}[].field: resubmission, retention"): (
            "a condition on the resubmission or the retention date (Lekto 0.23.0); Lekto 0.22.0 "
            "answers 422"
        )
        for operation, prefix in (
            ("POST /documents/conditions", ""),
            ("POST /lenses", "filter."),
            ("PATCH /lenses/{}", "filter."),
        )
        for conditions in (f"{prefix}conditions.all", f"{prefix}conditions.any")
    },
    **{
        ("0.21", f"{operation} filter.{name}"): (
            "a lens takes hidden, expired or resubmitted documents (Lekto 0.23.0); Lekto 0.22.0 "
            "answers 422"
        )
        for operation in ("POST /lenses", "PATCH /lenses/{}")
        for name in ("expired", "hidden", "resubmission")
    },
    **{
        ("0.21", f"{operation} {conditions}[].field: hidden, resubmission, retention"): (
            "a rule's condition on the state hidden, the resubmission or the retention date "
            "(Lekto 0.23.0); Lekto 0.22.0 answers 422"
        )
        for operation in ("POST /rules", "PUT /rules/{}")
        for conditions in (
            "conditions.all",
            "conditions.any",
            "actions[].conditions.all",
            "actions[].conditions.any",
        )
    },
    **{
        ("0.21", f"{operation} actions[].type: hide, notify, set_resubmission, trash"): (
            "a rule notifies, sets a resubmission, hides or trashes (Lekto 0.23.0); Lekto 0.22.0 "
            "answers 422"
        )
        for operation in ("POST /rules", "PUT /rules/{}")
    },
    **{
        ("0.21", f"{operation} actions[].{name}"): (
            "the fields of the actions notify and set_resubmission (Lekto 0.23.0); Lekto 0.22.0 "
            "answers 422"
        )
        for operation in ("POST /rules", "PUT /rules/{}")
        for name in ("date", "note", "recipients", "text", "title", "user_ids")
    },
    **{
        ("0.21", f"{operation} triggers[]: date"): (
            "a rule runs when a date is reached (Lekto 0.23.0); Lekto 0.22.0 answers 422"
        )
        for operation in ("POST /rules", "PUT /rules/{}")
    },
    **{
        (
            "0.21",
            (
                f"{operation} triggers was "
                '{"maxItems": 2, "minItems": 1, "type": "array"} and is '
                '{"maxItems": 3, "minItems": 1, "type": "array"}'
            ),
        ): "the trigger date (Lekto 0.23.0); Lekto 0.22.0 answers 422 for 3"
        for operation in ("POST /rules", "PUT /rules/{}")
    },
    (
        "0.21",
        (
            'PATCH /webhooks/{} event_types was {"maxItems": 15, "type": "array"} '
            '{"type": "null"} and is {"maxItems": 18, "type": "array"} {"type": "null"}'
        ),
    ): "the events date_reached, hidden and unhidden (Lekto 0.23.0); Lekto 0.22.0 answers 422 "
    "for 16 to 18",
    (
        "0.21",
        (
            'POST /webhooks event_types was {"default": [], "maxItems": 15, "type": "array"} '
            'and is {"default": [], "maxItems": 18, "type": "array"}'
        ),
    ): "the events date_reached, hidden and unhidden (Lekto 0.23.0); Lekto 0.22.0 answers 422 "
    "for 16 to 18",
    (
        "0.21",
        (
            'PUT /push/preferences kinds was required {"maxItems": 5, "type": "array"} and is '
            'required {"maxItems": 6, "type": "array"}'
        ),
    ): "a push of a rule (Lekto 0.23.0); Lekto 0.22.0 answers 422 for 6",
    ("0.21", "PUT /push/preferences kinds[]: rule"): (
        "a push of a rule (Lekto 0.23.0); Lekto 0.22.0 answers 422"
    ),
    (
        "0.22",
        (
            "POST /documents metadata.review[].code: preset_duplicate, preset_name_missing, "
            "preset_not_found, preset_section_unknown, preset_setting_unknown, "
            "preset_setting_unreadable, preset_source_off, preset_source_unreachable, "
            "preset_too_large, preset_too_many, preset_unassigned, preset_unreadable, "
            "preset_webhook_url_missing, preset_yaml_unreadable"
        ),
    ): "ReasonCode gains the reasons of presets (Lekto 0.23.2); Lekto 0.23.1 answers 422",
    (
        "0.23",
        (
            'GET /jobs ?kind was {"maxLength": 100, "type": "string"} {"type": "null"} and '
            'is {"type": "null"} {"type": "string"}'
        ),
    ): (
        "the kinds of jobs are named (Lekto 0.24.0); Lekto 0.23.2 takes each, and "
        "lists none of a kind it lacks"
    ),
    **{
        ("0.23", item): (
            "the description names the values of a field (Lekto 0.24.0); Lekto 0.23.2 "
            "takes each of them"
        )
        for item in (
            (
                'PATCH /documents/{} fields was {"additionalProperties": true, "type": '
                '"object"} {"type": "null"} and is {"type": "null"} {"type": "object"}'
            ),
            ("PATCH /documents/{} fields{}"),
            (
                "POST /auth/tokens rights[]: manage:contacts, manage:contacts_create, "
                "manage:document_types, manage:document_types_create, manage:fields, "
                "manage:fields_create, manage:intake, manage:private_webhooks, manage:system, "
                "manage:tags, manage:tags_create"
            ),
            (
                'POST /documents metadata.fields was {"additionalProperties": true, "type": '
                '"object"} and is {"type": "object"}'
            ),
            ("POST /documents metadata.fields{}"),
            (
                'POST /documents/{}/confirm changes.fields was {"additionalProperties": true, '
                '"type": "object"} {"type": "null"} and is {"type": "null"} {"type": "object"}'
            ),
            ("POST /documents/{}/confirm changes.fields{}"),
            (
                'POST /documents/{}/dry-run fields was {"additionalProperties": true, "type": '
                '"object"} {"type": "null"} and is {"type": "null"} {"type": "object"}'
            ),
            ("POST /documents/{}/dry-run fields{}"),
        )
    },
    **{
        ("0.23", item): ("a mailbox takes every mail (Lekto 0.24.0); Lekto 0.23.2 answers 422")
        for item in (
            ("PATCH /mailboxes/{} start: all"),
            ("POST /mailboxes start: all"),
        )
    },
    (
        "0.23",
        (
            'POST /auth/tokens rights was {"maxItems": 23, "type": "array"} {"type": '
            '"null"} and is {"maxItems": 32, "type": "array"} {"type": "null"}'
        ),
    ): (
        "the rights of roles (Lekto 0.24.0); creating a token needs a session, so "
        "pylekto has no method for it"
    ),
    (
        "0.23",
        (
            "POST /documents metadata.review[].code: classifier_not_configured, "
            "edit_too_many_pages, field_value_refused, glyphs_repaired, glyphs_unrepaired, "
            "mail_file_not_replaceable, mail_oauth_client_refused, mail_oauth_ended, "
            "mail_oauth_failed, mail_oauth_login_failed, mail_oauth_no_public_url, "
            "mail_oauth_not_lasting, mail_oauth_secret_again, mail_oauth_unreachable, "
            "mail_oauth_unreadable, mail_oauth_unsupported, mail_sign_in_first, "
            "mail_too_complex, pages_changed_meanwhile, period_in_words, preset_refused, "
            "proposal_decided, proposal_of_other_kind, right_missing, role_right_invalid, "
            "roles_from_provider, token_right_not_held, totp_secret_unreadable"
        ),
    ): ("ReasonCode gains the reasons of Lekto 0.24.0; Lekto 0.23.2 answers 422"),
    **{
        ("0.23", item): (
            "the form refuses a field it does not know (Lekto 0.24.0), of which pylekto sends none"
        )
        for item in (
            (
                'POST /documents the body was content: multipart/form-data required {"type": '
                '"object"} and is content: multipart/form-data required '
                '{"additionalProperties": false, "type": "object"}'
            ),
            (
                "POST /documents/{}/edit the body was content: multipart/form-data required "
                '{"type": "object"} and is content: multipart/form-data required '
                '{"additionalProperties": false, "type": "object"}'
            ),
            (
                "POST /documents/{}/edit/pages the body was content: multipart/form-data "
                'required {"type": "object"} and is content: multipart/form-data required '
                '{"additionalProperties": false, "type": "object"}'
            ),
            (
                "POST /documents/{}/versions the body was content: multipart/form-data "
                'required {"type": "object"} and is content: multipart/form-data required '
                '{"additionalProperties": false, "type": "object"}'
            ),
            (
                "PUT /contacts/{}/logo the body was content: multipart/form-data required "
                '{"type": "object"} and is content: multipart/form-data required '
                '{"additionalProperties": false, "type": "object"}'
            ),
        )
    },
    **{
        ("0.23", item): (
            "a field takes a whole JSON number as well (Lekto 0.24.0); Lekto 0.23.2 "
            "answers 422 for one here, and takes the others"
        )
        for item in (
            (
                'POST /documents/bulk action.value was {"additionalProperties": false, "type": '
                '"object"} {"type": "boolean"} {"type": "null"} {"type": "string"} and is '
                '{"type": "null"}'
            ),
            (
                'POST /documents/bulk action.value.amount was required {"type": "string"} and '
                "is gone"
            ),
            (
                'POST /documents/bulk action.value.currency was required {"type": "string"} '
                "and is gone"
            ),
            (
                'POST /documents/bulk action.value.end was required {"format": "date", "type": '
                '"string"} and is gone'
            ),
            (
                'POST /documents/bulk action.value.start was required {"format": "date", '
                '"type": "string"} and is gone'
            ),
        )
    },
    (
        "0.23",
        (
            'POST /documents/{}/confirm resume_at was {"default": "apply_rules"} {"type": '
            '"string"} and is {"type": "string"}'
        ),
    ): (
        "without it, a corrected document type has its fields read (Lekto 0.24.0); "
        "Lekto 0.23.2 goes on from apply_rules"
    ),
    **{
        ("0.23", item): (
            "the description names the limit (Lekto 0.24.0); Lekto 0.23.2 takes parts of "
            "up to 256 KiB"
        )
        for item in (
            (
                'POST /documents/{}/edit parts was required {"contentMediaType": '
                '"application/json", "type": "string"} {"type": "array"} and is required '
                '{"contentMediaType": "application/json", "type": "string"} {"maxItems": '
                '41000, "type": "array"}'
            ),
            (
                'POST /documents/{}/edit parts[].pages was required {"minItems": 1, "type": '
                '"array"} and is required {"maxItems": 41000, "minItems": 1, "type": "array"}'
            ),
        )
    },
    **{
        ("0.23", item): (
            "the description names what Lekto reads (Lekto 0.24.0); Lekto 0.23.2 reads the same"
        )
        for item in (
            ('POST /external/tasks/{}/result answer was {"default": null} and is required'),
            (
                'POST /external/tasks/{}/result producer was {"default": null} {"maxLength": '
                '100, "type": "string"} {"type": "null"} and is {"default": null} '
                '{"maxLength": 100, "minLength": 1, "pattern": '
                '"^[^\\\\x00-\\\\x1f\\\\x7f-\\\\x9f\\\\u2028\\\\u2029]*'
                "[^\\\\s\\\\x00-\\\\x1f\\\\x7f-\\\\x9f\\\\u2028\\\\u2029]"
                '[^\\\\x00-\\\\x1f\\\\x7f-\\\\x9f\\\\u2028\\\\u2029]*$", '
                '"type": "string"} {"type": "null"}'
            ),
            (
                'POST /external/tasks/{}/result reason was {"default": null} {"type": "null"} '
                '{"type": "string"} and is required {"minLength": 1, "pattern": "\\\\S", '
                '"type": "string"}'
            ),
        )
    },
    **{
        ("0.23", item): (
            "a mailbox signs in with oauth in its place (Lekto 0.24.0), a field pylekto "
            "refuses to send to an older Lekto"
        )
        for item in (
            (
                'POST /mailboxes host was required {"maxLength": 255, "minLength": 1, "type": '
                '"string"} and is {"maxLength": 255, "minLength": 1, "type": "string"} '
                '{"type": "null"}'
            ),
            (
                'POST /mailboxes password was required {"format": "password", "maxLength": '
                '1000, "minLength": 1, "type": "string", "writeOnly": true} and is {"format": '
                '"password", "maxLength": 1000, "minLength": 1, "type": "string", "writeOnly": '
                'true} {"type": "null"}'
            ),
            (
                'POST /mailboxes port was required {"maximum": 65535.0, "minimum": 1.0, '
                '"type": "integer"} and is {"maximum": 65535.0, "minimum": 1.0, "type": '
                '"integer"} {"type": "null"}'
            ),
            (
                'POST /mailboxes security was required {"type": "string"} and is {"type": '
                '"null"} {"type": "string"}'
            ),
        )
    },
    (
        "0.23",
        (
            'PUT /push/preferences kinds was required {"maxItems": 6, "type": "array"} and '
            'is required {"maxItems": 7, "type": "array"}'
        ),
    ): ("a push of proposals (Lekto 0.24.0); Lekto 0.23.2 answers 422 for 7"),
    ("0.23", ("PUT /push/preferences kinds[]: proposals")): (
        "a push of proposals (Lekto 0.24.0); Lekto 0.23.2 answers 422"
    ),
}


class Place(NamedTuple):
    """A place of a request: the place that holds it, its shapes and the values of its choice.

    A shape is a schema's own keywords as JSON, its texts and the schemas below it aside, or
    ``required`` where what holds it requires it. Nothing holds the body and the values of the
    query and the path.
    """

    holder: str | None
    shapes: set[str]
    values: set[object]


# A discriminator is no shape of its own.
_NO_SHAPE = frozenset(
    {
        *("$ref", "properties", "anyOf", "oneOf", "allOf", "contentSchema"),
        *("enum", "const", "required", "discriminator"),
    }
)
_MARKS = (("items", "[]"), ("additionalProperties", "{}"), ("propertyNames", "{key}"))


def _below(
    schema: dict[str, Any],
    schemas: dict[str, Any],
    path: str,
    sent: dict[str, Place],
    seen: frozenset[str] = frozenset(),
    *,
    holder: str | None = None,
    required: bool = False,
) -> None:
    """Note in ``sent`` each place a client may send from ``path`` down, with what it takes there.

    A field inside a field as ``changes.topic_id``, an item of a list as ``review[]``, a value of
    a dict as ``labels{}``, its key as ``labels{key}``; the JSON in a form field in its place.
    """
    place = sent.setdefault(path, Place(holder, set(), set()))
    if required:
        place.shapes.add("required")
    reference = schema.get("$ref", "")
    if reference.startswith(variants.SCHEMAS) and reference not in seen:
        component = schemas.get(reference.removeprefix(variants.SCHEMAS), {})
        _below(component, schemas, path, sent, seen | {reference})
    below = {word: mark for word, mark in _MARKS if isinstance(schema.get(word), dict)}
    own = {
        word: value
        for word, value in schema.items()
        if word not in variants.ASIDE | _NO_SHAPE | below.keys()
    }
    if own:
        place.shapes.add(json.dumps(own, sort_keys=True))
    place.values.update(schema.get("enum", []), [schema["const"]] if "const" in schema else [])
    needed = schema.get("required", [])
    for name, inner in schema.get("properties", {}).items():
        inside = f"{path}.{name}" if path else name
        _below(inner, schemas, inside, sent, seen, holder=path, required=name in needed)
    for member in [*schema.get("anyOf", []), *schema.get("oneOf", []), *schema.get("allOf", [])]:
        _below(member, schemas, path, sent, seen)
    if "contentSchema" in schema:
        _below(schema["contentSchema"], schemas, path, sent, seen)
    for word, mark in below.items():
        _below(schema[word], schemas, path + mark, sent, seen, holder=path)


def _requests(description: dict[str, Any]) -> dict[str, dict[str, Place]]:
    """Return each operation with the places a client may send to it, by path.

    The values of the query (``?tab``) and of the path (``{kind}``), the body (``""``, in a shape
    of its kind unless it is JSON) and what lies below them.
    """
    schemas = description.get("components", {}).get("schemas", {})
    found: dict[str, dict[str, Place]] = {}
    for path, item in description.get("paths", {}).items():
        for method, operation in item.items():
            if method not in variants._METHODS:
                continue
            sent: dict[str, Place] = {}
            for parameter in operation.get("parameters", []):
                where = {"query": f"?{parameter['name']}", "path": f"{{{parameter['name']}}}"}
                if parameter.get("in") in where:
                    schema, needed = parameter.get("schema", {}), parameter.get("required", False)
                    _below(schema, schemas, where[parameter["in"]], sent, required=needed)
            body = operation.get("requestBody", {})
            for kind, media in body.get("content", {}).items():
                needed = body.get("required", False)
                _below(media.get("schema", {}), schemas, "", sent, required=needed)
                if kind != "application/json":
                    sent[""].shapes.add(f"content: {kind}")
            found[_versions.operation(method, path)] = sent
    return found


def _changed(path: str, was: Place, now: Place | None) -> str:
    """Return how a place changed: its shapes before and now, ``required`` first."""
    shapes = ["gone" if place is None else " ".join(sorted(place.shapes)) for place in (was, now)]
    return f"{path or 'the body'} was {shapes[0] or 'anything'} and is {shapes[1] or 'anything'}"


def unchecked(older: dict[str, Any], newer: dict[str, Any]) -> set[str]:
    """Return what ``newer`` takes and ``older`` does not, beyond the check before sending.

    The check sees new operations and the names of new query values and fields at the top of a
    body (``_apis.OPERATIONS``, ``_apis.SENT``). Listed is the rest, at the top too: a field
    inside a field ``older`` has (``changes.topic_id``), the values a choice of ``older`` lacks
    (``action.kind: archive``, ``?tab: done``, ``{kind}: archive``), and every place in another
    shape (a type, a format, a bound, a field ``older`` requires that ``newer`` may leave out).
    """
    before, after = _requests(older), _requests(newer)
    found: set[str] = set()
    for name in before.keys() & after.keys():
        old, new = before[name], after[name]
        for path in new.keys() - old.keys():
            holder = new[path].holder
            if holder and holder in old:
                found.add(f"{name} {path}")
        for path in old.keys() - new.keys():
            holder = old[path].holder
            if "required" in old[path].shapes and (holder is None or holder in new):
                found.add(f"{name} {_changed(path, old[path], None)}")
        for path in old.keys() & new.keys():
            was, now = old[path], new[path]
            if was.values and (now.values - was.values or not now.values):
                added = ", ".join(sorted(map(str, now.values - was.values))) or "any value"
                found.add(f"{name} {path}: {added}")
            if was.shapes != now.shapes:
                found.add(f"{name} {_changed(path, was, now)}")
    return found


def test_what_the_check_before_sending_does_not_see_is_listed() -> None:
    """Each such difference between two APIs pylekto speaks stands in ``UNCHECKED``, with why.

    pylekto sends it to an older Lekto, which answers 422 instead of a ``LektoUnsupportedError``
    (.knowledge/decisions/2026-12-03-client-compatibility.md).
    """
    apis = generate_models.apis()
    found = {
        (newer, item)
        for older, newer in zip(apis, list(apis)[1:], strict=False)
        for item in unchecked(apis[older], apis[newer])
    }
    assert sorted(found - UNCHECKED.keys()) == []
    assert sorted(UNCHECKED.keys() - found) == []


def test_a_field_inside_a_field_and_a_value_of_a_choice_are_unchecked() -> None:
    """0.17 adds a field inside the changes, a kind of action and a tab of the inbox."""

    def confirming(*, topic: bool, kinds: list[str], tabs: list[str]) -> dict[str, Any]:
        changes = {"title": {"type": "string"}} | (
            {"topic_id": {"type": "string"}} if topic else {}
        )
        action = {"type": "object", "properties": {"kind": {"type": "string", "enum": kinds}}}
        confirm = {
            "type": "object",
            "properties": {"changes": {"$ref": "#/components/schemas/Changes"}, "action": action},
        }
        tab = {"name": "tab", "in": "query", "schema": {"type": "string", "enum": tabs}}
        body = {"content": {"application/json": {"schema": confirm}}}
        return {
            "paths": {
                "/inbox": {"get": {"parameters": [tab]}},
                "/documents/{id}/confirm": {"post": {"requestBody": body}},
            },
            "components": {"schemas": {"Changes": {"type": "object", "properties": changes}}},
        }

    older = confirming(topic=False, kinds=["confirm"], tabs=["review"])
    newer = confirming(topic=True, kinds=["confirm", "archive"], tabs=["review", "done"])
    assert unchecked(older, newer) == {
        "POST /documents/{}/confirm changes.topic_id",
        "POST /documents/{}/confirm action.kind: archive",
        "GET /inbox ?tab: done",
    }


TEXT = {"type": "string"}
NUMBER = {"type": "integer"}
CONFIRM = "POST /documents/{}/confirm/{}"


def loose(**properties: Any) -> dict[str, Any]:
    """Return an object whose ``properties`` may all be left out."""
    return {"type": "object", "properties": properties}


def confirming_as(
    changes: dict[str, Any],
    top: dict[str, Any] | None = None,
    *kinds: str,
    needs_body: bool = False,
) -> dict[str, Any]:
    """Return an API that confirms a document as one of ``kinds`` (in the path), with changes.

    The body is ``top`` with a field ``changes`` beside its own.
    """
    body = deepcopy(top or loose())
    body["properties"]["changes"] = ref("Changes")
    kind = {"type": "string", "enum": list(kinds or ["confirm"])}
    content = {"application/json": {"schema": body}}
    operation = {
        "parameters": [{"name": "kind", "in": "path", "required": True, "schema": kind}],
        "requestBody": {"content": content, "required": needs_body},
    }
    return {
        "paths": {"/documents/{id}/confirm/{kind}": {"post": operation}},
        "components": {"schemas": {"Changes": changes}},
    }


@pytest.mark.parametrize(
    ("older", "newer", "listed"),
    [
        (
            confirming_as(loose(rank=TEXT)),
            confirming_as(loose(rank=NUMBER)),
            'changes.rank was {"type": "string"} and is {"type": "integer"}',
        ),
        (
            confirming_as(strict(reason=TEXT)),
            confirming_as(loose(reason=TEXT)),
            'changes.reason was required {"type": "string"} and is {"type": "string"}',
        ),
        (
            confirming_as(strict(title=TEXT, reason=TEXT)),
            confirming_as(strict(title=TEXT)),
            'changes.reason was required {"type": "string"} and is gone',
        ),
        (
            confirming_as(loose(title={**TEXT, "maxLength": 200})),
            confirming_as(loose(title={**TEXT, "maxLength": 500})),
            (
                'changes.title was {"maxLength": 200, "type": "string"}'
                ' and is {"maxLength": 500, "type": "string"}'
            ),
        ),
        (
            confirming_as(loose(kind={**TEXT, "enum": ["invoice"]})),
            confirming_as(loose(kind=TEXT)),
            "changes.kind: any value",
        ),
        (
            confirming_as(loose(fields={"type": "object", "propertyNames": {"enum": ["due"]}})),
            confirming_as(
                loose(fields={"type": "object", "propertyNames": {"enum": ["due", "paid"]}})
            ),
            "changes.fields{key}: paid",
        ),
        (
            confirming_as(loose(), None, "confirm"),
            confirming_as(loose(), None, "confirm", "archive"),
            "{kind}: archive",
        ),
        (
            confirming_as(loose(), loose(rank=TEXT)),
            confirming_as(loose(), loose(rank=NUMBER)),
            'rank was {"type": "string"} and is {"type": "integer"}',
        ),
        (
            confirming_as(loose(), strict(reason=TEXT)),
            confirming_as(loose(), loose(reason=TEXT)),
            'reason was required {"type": "string"} and is {"type": "string"}',
        ),
        (
            confirming_as(loose(), needs_body=True),
            confirming_as(loose()),
            'the body was required {"type": "object"} and is {"type": "object"}',
        ),
        (
            confirming_as(loose(title=TEXT, note=TEXT)),
            confirming_as(loose(title=TEXT)),
            None,
        ),
        (
            confirming_as(loose(title=TEXT)),
            confirming_as(loose(title={**TEXT, "description": "What the document is called."})),
            None,
        ),
    ],
    ids=[
        "another type inside",
        "no longer required inside",
        "dropped though required inside",
        "a wider bound",
        "a choice of any value",
        "a key of a dict",
        "a value in the path",
        "another type at the top",
        "no longer required at the top",
        "a body that may be left out",
        "an optional field dropped",
        "another text",
    ],
)
def test_every_other_shape_beyond_the_names_is_unchecked(
    older: dict[str, Any], newer: dict[str, Any], listed: str | None
) -> None:
    """Where 0.17 takes what 0.16 does not, it is listed: in the path and at the top as well.

    What 0.16 takes too (an optional field left out, other words) is no difference.
    """
    assert unchecked(older, newer) == ({f"{CONFIRM} {listed}"} if listed else set())


def as_form(api: dict[str, Any]) -> dict[str, Any]:
    """Return ``api`` with the body of its confirmation sent as a form, not as JSON."""
    found = deepcopy(api)
    body = found["paths"]["/documents/{id}/confirm/{kind}"]["post"]["requestBody"]
    body["content"] = {"multipart/form-data": body["content"]["application/json"]}
    return found


def test_a_body_that_changes_its_kind_is_unchecked_in_both_directions() -> None:
    """An older Lekto answers 422 to the other kind, and the check before sending sees no name."""
    json_body = confirming_as(loose(), loose(note=TEXT))
    form = as_form(json_body)
    assert variants.taken(json_body) == variants.taken(form)
    plain, marked = '{"type": "object"}', 'content: multipart/form-data {"type": "object"}'
    assert unchecked(json_body, form) == {f"{CONFIRM} the body was {plain} and is {marked}"}
    assert unchecked(form, json_body) == {f"{CONFIRM} the body was {marked} and is {plain}"}
    assert unchecked(form, as_form(json_body)) == set()


def ruling(body: dict[str, Any]) -> dict[str, Any]:
    """Return an API that makes a rule of ``body``."""
    content = {"application/json": {"schema": body}}
    return {"paths": {"/rules": {"post": {"requestBody": {"content": content}}}}}


def acting(*kinds: str, note: bool = False) -> dict[str, Any]:
    """Return an API that makes a rule with an action: a union of one member for each kind."""
    extra = {"note": TEXT} if note else {}
    return ruling(
        loose(action={"oneOf": [loose(type={**TEXT, "const": kind}, **extra) for kind in kinds]})
    )


def labelling(*fields: str) -> dict[str, Any]:
    """Return an API that makes a rule with labels by name, each with ``fields``."""
    labels = {"type": "object", "additionalProperties": loose(**dict.fromkeys(fields, TEXT))}
    return ruling(loose(labels=labels))


@pytest.mark.parametrize(
    ("older", "newer", "listed"),
    [
        (acting("set_title"), acting("set_title", "archive"), {"action.type: archive"}),
        (acting("set_title"), acting("set_title", note=True), {"action.note"}),
        (labelling("name"), labelling("name", "color"), {"labels{}.color"}),
        (ruling(loose(name=TEXT)), ruling(loose(name=TEXT, note=TEXT)), set()),
        (ruling(loose(kind=TEXT)), ruling(loose(kind={**TEXT, "enum": ["invoice"]})), set()),
        (ruling(loose(name=TEXT)), ruling(loose(name=TEXT, meta=loose(source=TEXT))), set()),
    ],
    ids=[
        "a value of a member's constant",
        "a field of each member",
        "a field of a dict's values",
        "a field at the top, which the check sees",
        "a text that becomes a choice",
        "a field inside a new field, which the check sees",
    ],
)
def test_what_the_list_of_unchecked_differences_reads(
    older: dict[str, Any], newer: dict[str, Any], listed: set[str]
) -> None:
    """The list reads the members of a union and the values of a dict, each place once.

    A new field at the top, and all inside it, is the check's; a narrower choice no difference.
    """
    assert unchecked(older, newer) == {f"POST /rules {item}" for item in listed}
