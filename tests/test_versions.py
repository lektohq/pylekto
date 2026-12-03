"""Reading answers in the shapes of the API a Lekto speaks, with a made-up variant of a model."""

import annotationlib
import inspect
import typing

import httpx2
import pytest
from pydantic import BaseModel, ValidationError

from pylekto import _apis, _http, _versions, webhooks
from pylekto._versions import Answer, in_api, read_as, variant, version_key
from pylekto.resources._base import Resource


class OldThing(BaseModel):
    """A model as the API 0.16 answers it (generated, it would be ``ThingV0_16``)."""

    id: str


class Thing(OldThing):
    """The newest shape: a required field more."""

    version: int


type ThingAny = Thing | OldThing
type Plain = int


@pytest.fixture(autouse=True)
def variants(monkeypatch: pytest.MonkeyPatch) -> None:
    """Register the variant of ``Thing`` wherever pylekto looks it up."""
    registry = {Thing: (("0.16", OldThing),)}
    for module in (_versions, _http, webhooks):
        monkeypatch.setattr(module, "VARIANTS", registry)


@pytest.mark.parametrize(
    ("api", "chosen"),
    [("0.15", OldThing), ("0.16", OldThing), ("0.17", Thing), (None, Thing), ("x", Thing)],
)
def test_the_api_chooses_the_shape(api: str | None, chosen: type[BaseModel]) -> None:
    """Up to the last API of a variant it is that; a newer, none or an unreadable: the newest."""
    assert variant(Thing, api) is chosen
    assert variant(OldThing, api) is OldThing  # a model without variants is itself


def test_versions_are_read_as_numbers() -> None:
    """0.9 comes before 0.16; anything but MAJOR.MINOR in ASCII is no version."""
    assert version_key("0.9") == (0, 9)
    assert version_key("0.16") == (0, 16)
    assert version_key("1.0.1") is None
    assert version_key(None) is None


def test_the_any_alias_is_put_in_place_wherever_it_stands() -> None:
    """In a list, a union, a mapping; other types and aliases stay as they are."""
    assert in_api(list[ThingAny], "0.16") == list[OldThing]
    assert in_api(ThingAny | None, "0.16") == OldThing | None
    assert in_api(dict[str, ThingAny], "0.17") == dict[str, Thing]
    assert in_api(list[Plain], "0.16") == list[Plain]
    assert in_api(Plain, "0.16") is Plain
    assert in_api(int, "0.16") is int


def test_an_answer_is_read_in_the_apis_shape() -> None:
    """Lekto 0.16 sends no ``version``; the newest Lekto must."""
    answer: Answer[list[ThingAny]] = Answer(list[ThingAny])
    old = read_as(b'[{"id": "a"}]', answer, "0.16")
    assert [type(item) for item in old] == [OldThing]
    new = read_as(b'[{"id": "a", "version": 2}]', answer, "0.17")
    assert [type(item) for item in new] == [Thing]
    with pytest.raises(ValidationError, match="version"):
        read_as(b'[{"id": "a"}]', answer, "0.17")


def test_a_model_with_variants_is_read_through_its_union() -> None:
    """Read as itself, it would claim fields an older Lekto does not send."""
    response = httpx2.Response(200, json={"id": "a", "version": 1})
    with pytest.raises(TypeError, match=r"read Answer\(ThingAny\)"):
        _http.parse(response, Thing)
    assert _http.parse_as(response, Answer(ThingAny), "0.17") == Thing(id="a", version=1)
    with pytest.raises(TypeError, match="read ThingAny"):
        webhooks._read(b"{}", Thing)


def _models_in(annotation: object) -> set[type[BaseModel]]:
    """Return the models a return annotation names, through lists, unions and aliases."""
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return {annotation}
    if isinstance(annotation, typing.TypeAliasType):
        return set()  # an alias such as ``ContactOutAny`` is what a reader is meant to get
    return set().union(*(_models_in(argument) for argument in typing.get_args(annotation)))


def test_methods_return_a_models_union_where_it_has_variants() -> None:
    """A method that names a model with variants returns ``<Model>Any``, not the newest alone."""
    registry = _apis.VARIANTS
    wrong = []
    for resource in Resource.__subclasses__():
        for name, method in inspect.getmembers(resource, inspect.isfunction):
            if name.startswith("_"):
                continue
            # Forward references for what only type checking imports (``Id``); models are real.
            hints = annotationlib.get_annotations(method, format=annotationlib.Format.FORWARDREF)
            answer = hints.get("return")
            named = _models_in(answer) & set(registry)
            if named:
                wrong.append(f"{resource.__name__}.{name}: {sorted(m.__name__ for m in named)}")
    assert wrong == []
