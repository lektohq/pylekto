"""Reading answers in the shapes of the API a Lekto speaks, with a made-up variant of a model."""

import annotationlib
import builtins
import collections.abc
import inspect
import sys
import typing

import httpx2
import pytest
from pydantic import BaseModel, ValidationError

from pylekto import (
    LEKTO_VERSION,
    LektoClient,
    LektoUnsupportedError,
    _apis,
    _http,
    _versions,
    models,
    types,
    webhooks,
)
from pylekto._lekto import APIS
from pylekto._versions import (
    Answer,
    in_api,
    operation,
    read_as,
    refuse_unless_taken,
    variant,
    version_key,
)
from pylekto.models import DocumentPatch
from pylekto.resources._base import Resource

from .conftest import DOCUMENT_ID, Api, me


class OldThing(BaseModel):
    """A model as the API 0.18 answers it (generated, it would be ``ThingV0_18``)."""

    id: str


class OlderThing(BaseModel):
    """A model as the API 0.17 answers it, before ``OldThing``."""

    name: str


class Thing(OldThing):
    """The newest shape: a required field more."""

    version: int


type ThingAny = Thing | OldThing
type Plain = int


@pytest.fixture(autouse=True)
def variants(monkeypatch: pytest.MonkeyPatch) -> None:
    """Register the variant of ``Thing`` wherever pylekto looks it up.

    And what the made-up APIs 0.18 and 0.19 add to the requests of the API pylekto speaks: an
    operation (``GET /version``), a query value of ``GET /events``, JSON fields and a form field.
    """
    registry = {Thing: (("0.18", OldThing),)}
    for module in (_versions, _http, webhooks):
        monkeypatch.setattr(module, "VARIANTS", registry)
    monkeypatch.setattr(_versions, "OPERATIONS", {"GET /version": "0.18"})
    sent = {
        "GET /events": {"?document_id": "0.18"},
        "PATCH /contacts/{}": {"note": "0.18", "tag": "0.19"},
        "PATCH /documents/{}": {"title": "0.18"},
        "POST /documents": {"space_id": "0.18"},
    }
    monkeypatch.setattr(_versions, "SENT", sent)
    apis = {**APIS, "0.18": "0.22.0", "0.19": "0.23.0"}
    monkeypatch.setattr(_versions, "APIS", apis)


@pytest.mark.parametrize(
    ("api", "chosen"),
    [("0.17", OldThing), ("0.18", OldThing), ("0.19", Thing), (None, Thing), ("x", Thing)],
)
def test_the_api_chooses_the_shape(api: str | None, chosen: type[BaseModel]) -> None:
    """Up to the last API of a variant it is that; a newer, none or an unreadable: the newest."""
    assert variant(Thing, api) is chosen
    assert variant(OldThing, api) is OldThing  # a model without variants is itself


def test_the_first_variant_that_reaches_the_api_is_chosen(monkeypatch: pytest.MonkeyPatch) -> None:
    """With two variants, the older API gets the older one: the entries stand in ascending order."""
    registry = {Thing: (("0.17", OlderThing), ("0.18", OldThing))}
    monkeypatch.setattr(_versions, "VARIANTS", registry)
    assert variant(Thing, "0.16") is OlderThing
    assert variant(Thing, "0.17") is OlderThing
    assert variant(Thing, "0.18") is OldThing
    assert variant(Thing, "0.19") is Thing


def test_versions_are_read_as_numbers() -> None:
    """0.9 comes before 0.16; anything but MAJOR.MINOR in ASCII is no version."""
    assert version_key("0.9") == (0, 9)
    assert version_key("0.16") == (0, 16)
    assert version_key("1.0.1") is None
    assert version_key(None) is None


def test_the_any_alias_is_put_in_place_wherever_it_stands() -> None:
    """In a list, a union, a mapping; other types and aliases stay as they are."""
    assert in_api(list[ThingAny], "0.18") == list[OldThing]
    assert in_api(ThingAny | None, "0.18") == OldThing | None
    assert in_api(dict[str, ThingAny], "0.19") == dict[str, Thing]
    assert in_api(list[Plain], "0.18") == list[Plain]
    assert in_api(Plain, "0.18") is Plain
    assert in_api(int, "0.18") is int


def test_an_answer_is_read_in_the_apis_shape() -> None:
    """Lekto 0.18 sends no ``version``; the newest Lekto must."""
    answer: Answer[list[ThingAny]] = Answer(list[ThingAny])
    old = read_as(b'[{"id": "a"}]', answer, "0.18")
    assert [type(item) for item in old] == [OldThing]
    new = read_as(b'[{"id": "a", "version": 2}]', answer, "0.19")
    assert [type(item) for item in new] == [Thing]
    with pytest.raises(ValidationError, match="version"):
        read_as(b'[{"id": "a"}]', answer, "0.19")


def test_a_model_with_variants_is_read_through_its_union() -> None:
    """Read as itself, it would claim fields an older Lekto does not send."""
    response = httpx2.Response(200, json={"id": "a", "version": 1})
    with pytest.raises(TypeError, match=r"read Answer\(ThingAny\)"):
        _http.parse(response, Thing)
    assert _http.parse_as(response, Answer(ThingAny), "0.19") == Thing(id="a", version=1)
    with pytest.raises(TypeError, match="read ThingAny"):
        webhooks._read(b"{}", Thing)


def _models_in(annotation: object) -> set[type[BaseModel]]:
    """Return the models a return annotation names, through lists, unions and aliases."""
    assert not isinstance(annotation, annotationlib.ForwardRef | str), annotation
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return {annotation}
    if isinstance(annotation, typing.TypeAliasType):
        return set()  # an alias such as ``ContactOutAny`` is what a reader is meant to get
    return set().union(*(_models_in(argument) for argument in typing.get_args(annotation)))


def _returns(method: collections.abc.Callable[..., object]) -> object:
    """Return what a method returns as the type checker sees it.

    The resources import ``builtins``, ``AsyncIterator`` and ``Id`` only for type checking;
    unresolved, ``builtins.list[...]`` would be one forward reference that names no model.
    """
    names = {**vars(collections.abc), **vars(models), **vars(types), "builtins": builtins}
    names |= vars(sys.modules[method.__module__])
    forward = annotationlib.Format.FORWARDREF
    return typing.get_type_hints(method, globalns=names, format=forward)["return"]


def test_methods_return_a_models_union_where_it_has_variants() -> None:
    """A method that names a model with variants returns ``<Model>Any``, not the newest alone."""
    registry = _apis.VARIANTS
    wrong = []
    for resource in Resource.__subclasses__():
        for name, method in inspect.getmembers(resource, inspect.isfunction):
            if name.startswith("_"):
                continue
            named = _models_in(_returns(method)) & set(registry)
            if named:
                wrong.append(f"{resource.__name__}.{name}: {sorted(m.__name__ for m in named)}")
    assert wrong == []


def test_a_request_is_named_by_its_operation() -> None:
    """Each value of the path as ``{}``, the description's path below ``/api/v1`` as pylekto's."""
    contact_id = "c"
    assert operation("patch", t"/contacts/{contact_id}/merge") == "PATCH /contacts/{}/merge"
    assert operation("GET", "/version") == "GET /version"
    assert operation("patch", "/api/v1/contacts/{id}/merge") == "PATCH /contacts/{}/merge"


@pytest.mark.parametrize(
    ("api", "lekto", "message"),
    [
        ("0.17", "0.21.2", r"^GET /version needs Lekto 0\.22\.0 or newer; this is Lekto 0\.21\.2$"),
        ("0.17", None, r"^GET /version needs Lekto 0\.22\.0 or newer$"),
        ("0.18", "0.22.0", None),
        ("0.20", "0.24.0", None),  # newer than pylekto knows: Lekto decides
        (None, None, None),  # before connecting, or a Lekto that names no version
    ],
)
def test_an_operation_an_older_lekto_lacks_is_refused(
    api: str | None, lekto: str | None, message: str | None
) -> None:
    """Refused before sending, with the Lekto version that has it."""
    if message is None:
        refuse_unless_taken("GET", "/version", set(), api, lekto)
    else:
        with pytest.raises(LektoUnsupportedError, match=message):
            refuse_unless_taken("GET", "/version", set(), api, lekto)


def test_values_an_older_lekto_does_not_read_are_refused() -> None:
    """All named, with the Lekto that reads them all; what every API reads passes."""
    contact = t"/contacts/{DOCUMENT_ID}"
    refuse_unless_taken("PATCH", contact, {"name"}, "0.17", None)
    refuse_unless_taken("PATCH", contact, {"name", "tag"}, "0.19", None)
    with pytest.raises(
        LektoUnsupportedError, match=r"^PATCH /contacts/\{\} with tag needs Lekto 0\.23"
    ):
        refuse_unless_taken("PATCH", contact, {"name", "tag"}, "0.18", None)


def test_what_several_values_need_is_the_newest_of_them() -> None:
    """The message names the Lekto that reads every value, not the oldest that reads one."""
    contact = t"/contacts/{DOCUMENT_ID}"
    with pytest.raises(
        LektoUnsupportedError, match=r"^PATCH /contacts/\{\} with note, tag needs Lekto 0\.23\.0 or"
    ):
        refuse_unless_taken("PATCH", contact, {"note", "tag"}, "0.17", None)


def test_the_newest_missing_value_is_found_by_version_not_by_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """0.9 sorts after 0.16 as text; the Lekto named is still that of 0.16."""
    monkeypatch.setattr(_versions, "SENT", {"PATCH /contacts/{}": {"a": "0.9", "b": "0.16"}})
    monkeypatch.setattr(_versions, "APIS", {"0.9": "0.13.0", "0.16": "0.19.1"})
    with pytest.raises(LektoUnsupportedError, match=r"with a, b needs Lekto 0\.19\.1 or newer"):
        refuse_unless_taken("PATCH", t"/contacts/{DOCUMENT_ID}", {"a", "b"}, "0.8", None)


async def test_a_form_field_an_older_lekto_does_not_read_is_refused(
    api: Api, lekto: LektoClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Form fields count as values of the request, so they are refused before sending as well."""
    monkeypatch.setattr(_versions, "SENT", {"POST /documents": {"channel": "0.19"}})
    api.answer("GET", "/auth/me", json=me())
    await lekto.connect()
    with pytest.raises(LektoUnsupportedError, match=r"^POST /documents with channel needs Lekto"):
        await lekto.documents.upload(b"%PDF", "invoice.pdf", channel="migration")
    assert [request.url.path for request in api.requests] == ["/api/v1/auth/me"]


async def test_the_client_refuses_before_sending(api: Api, lekto: LektoClient) -> None:
    """A connected client sends no operation, query value, JSON or form field an older one lacks.

    The message names both versions.
    """
    api.answer("GET", "/auth/me", json=me())
    await lekto.connect()
    with pytest.raises(LektoUnsupportedError, match=rf"this is Lekto {LEKTO_VERSION}$"):
        await lekto.version.get()
    with pytest.raises(LektoUnsupportedError, match=r"^GET /events with \?document_id needs"):
        await anext(lekto.events.listen(document_id=DOCUMENT_ID))
    with pytest.raises(LektoUnsupportedError, match=r"^PATCH /documents/\{\} with title needs"):
        await lekto.documents.update(DOCUMENT_ID, DocumentPatch(title="Muster Rechnung"))
    space_id = "0199a3c4-0000-7000-8000-000000000011"
    with pytest.raises(LektoUnsupportedError, match=r"^POST /documents with space_id needs"):
        await lekto.documents.upload(b"%PDF-1.4", "scan.pdf", space_id=space_id)
    assert [request.url.path for request in api.requests] == ["/api/v1/auth/me"]
