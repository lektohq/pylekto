"""Which shape of a model a Lekto answers in, by the version of its API.

pylekto speaks every API from 0.16 on (.knowledge/decisions/2026-12-03-client-compatibility.md):
an older API answers some models in an older shape, a variant (``ContactOutV0_15``) that
``_apis.VARIANTS`` names with the last API that answers so. A method that reads such a model
reads it as ``<Model>Any`` (``ContactOut | ContactOutV0_15``) through an :class:`Answer`, which
puts the variant for the API in its place; a Lekto newer than pylekto knows, or one that names no
version, answers in the newest shape. What Lekto sends to a webhook names no version: it is read
as the union, whose best fit is the newest shape the body has.
"""

import operator
import re
import types
import typing
from functools import cache, reduce
from typing import Any, overload

from pydantic import BaseModel, TypeAdapter

from pylekto._apis import VARIANTS

# ASCII and bounded: int() refuses over 4300 digits, and \d also takes other scripts.
_VERSION = re.compile(r"([0-9]{1,9})\.([0-9]{1,9})")


def version_key(api: str | None) -> tuple[int, int] | None:
    """Return ``api`` (``0.16``) as numbers to compare, or None for no or an unreadable one."""
    found = _VERSION.fullmatch(api or "")
    return None if found is None else (int(found[1]), int(found[2]))


class Answer[T]:
    """How an answer is read: its type (a model, ``list[...]``, a union) and an adapter of it."""

    @overload
    def __init__(self, answer: type[T]) -> None: ...

    @overload
    def __init__(self, answer: Any) -> None: ...

    def __init__(self, answer: Any) -> None:
        """Remember the type and adapt it."""
        self.answer = answer
        self.adapter: TypeAdapter[T] = TypeAdapter(answer)


def variant(model: type[BaseModel], api: str | None) -> type[BaseModel]:
    """Return the class in which a Lekto speaking ``api`` answers ``model``."""
    speaks = version_key(api)
    if speaks is None:
        return model
    for last, older in VARIANTS.get(model, ()):
        last_key = version_key(last)
        if last_key is not None and speaks <= last_key:
            return older
    return model


def in_api(answer: Any, api: str | None) -> Any:
    """Return the type ``answer`` with every ``<Model>Any`` as the class ``api`` answers in."""
    if isinstance(answer, typing.TypeAliasType):
        members = typing.get_args(answer.__value__)
        if members and isinstance(members[0], type) and members[0] in VARIANTS:
            return variant(members[0], api)
        return answer
    origin = typing.get_origin(answer)
    arguments = typing.get_args(answer)
    if origin is None or not arguments:
        return answer
    changed = tuple(in_api(argument, api) for argument in arguments)
    if changed == arguments:
        return answer
    if origin in {types.UnionType, typing.Union}:
        return reduce(operator.or_, changed)
    return origin[changed]


@cache
def adapted(answer: Any) -> TypeAdapter[Any]:
    """Return an adapter of ``answer``, made once."""
    return TypeAdapter(answer)


def read_as[T](content: bytes | str, answer: Answer[T], api: str | None) -> T:
    """Read JSON as ``answer``, as a Lekto speaking ``api`` answers it.

    Raises :class:`~pydantic.ValidationError` if it does not fit.
    """
    spoken = in_api(answer.answer, api)
    if spoken == answer.answer:
        return answer.adapter.validate_json(content)
    # Read in the API's shape, then as the union, which keeps the variant as it is.
    return answer.adapter.validate_python(adapted(spoken).validate_json(content))
