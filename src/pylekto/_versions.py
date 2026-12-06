"""Which shape of a model a Lekto answers in, by the version of its API.

pylekto speaks every API from 0.16 on (.knowledge/decisions/2026-12-03-client-compatibility.md):
an older API answers some models in an older shape, a variant (``ContactOutV0_15``) that
``_apis.VARIANTS`` names with the last API that answers so. A method that reads such a model
reads it as ``<Model>Any`` (``ContactOut | ContactOutV0_15``) through an :class:`Answer`, which
puts the variant for the API in its place; a Lekto newer than pylekto knows, or one that names no
version, answers in the newest shape. What Lekto sends to a webhook names no version: it is read
as the union, whose best fit is the newest shape the body has.

The other way round, :func:`refuse_unless_taken` stops a request an older Lekto would not
understand before it is sent: an operation it lacks, or the name of a query value or a field at
the top of the body it does not read yet (``_apis.OPERATIONS``, ``_apis.SENT``), with the Lekto
version that has it. Nothing else: a field inside a field, a value of a choice (in the body, the
query or the path), another type, bound or requirement, also at the top, goes out, and the older
Lekto answers 422; a test lists each such difference between the APIs pylekto speaks.

Why it is built so: .knowledge/architecture/pylekto-reasons-http.md.
"""

import operator
import re
import types
import typing
from functools import cache, reduce
from string.templatelib import Template
from typing import TYPE_CHECKING, Any, overload

from pydantic import BaseModel, TypeAdapter

from pylekto._apis import OPERATIONS, SENT, VARIANTS
from pylekto._lekto import APIS
from pylekto.exceptions import LektoUnsupportedError

if TYPE_CHECKING:
    from collections.abc import Iterable

# A version: ASCII digits, bounded in length.
_VERSION = re.compile(r"([0-9]{1,9})\.([0-9]{1,9})")
# Where Lekto's REST API lives: its description's paths start with it, pylekto's lie below it.
API_PATH = "/api/v1"
_VALUE = re.compile(r"\{[^}]*\}")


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
    read: T = adapted(spoken).validate_json(content)
    return read


def operation(method: str, path: str | Template) -> str:
    """Return a request as ``_apis`` names it: ``PATCH /contacts/{}``, each value as ``{}``.

    The generator names the description's operations with it too.
    """
    return f"{method.upper()} {operation_path(path)}"


def operation_path(path: str | Template) -> str:
    """Return a path as ``_apis`` names it: below ``API_PATH``, each value as ``{}``.

    pylekto's (a template where it holds values) or the description's (``/api/v1/contacts/{id}``).
    """
    if isinstance(path, Template):
        path = "".join(part if isinstance(part, str) else "{}" for part in path)
    return _VALUE.sub("{}", path.removeprefix(API_PATH))


def refuse_unless_taken(
    method: str,
    path: str | Template,
    sent: Iterable[str],
    api: str | None,
    lekto: str | None,
) -> None:
    """Raise :class:`LektoUnsupportedError` if a Lekto speaking ``api`` lacks the request.

    ``sent`` names what the request carries: query values as ``?name``, body fields by name. A
    Lekto newer than pylekto knows, or one that names no version, is not checked.
    """
    speaks = version_key(api)
    if speaks is None:
        return
    name = operation(method, path)
    first = OPERATIONS.get(name)
    if first is not None and speaks < (version_key(first) or speaks):
        _refuse(name, first, lekto)
    later = SENT.get(name, {})
    missing = sorted(item for item in sent if speaks < (version_key(later.get(item)) or speaks))
    if missing:
        needed = max(
            (later[item] for item in missing), key=lambda item: version_key(item) or (0, 0)
        )
        _refuse(f"{name} with {', '.join(missing)}", needed, lekto)


def _refuse(what: str, first: str, lekto: str | None) -> None:
    """Raise: ``what`` needs the Lekto of the API ``first``."""
    this = f"; this is Lekto {lekto}" if lekto else ""
    message = f"{what} needs Lekto {APIS.get(first, first)} or newer{this}"
    raise LektoUnsupportedError(message)
