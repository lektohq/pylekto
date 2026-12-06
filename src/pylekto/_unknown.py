"""A value of a choice that a newer Lekto sends and this pylekto does not know yet.

Why it is built so: .knowledge/architecture/pylekto-reasons-http.md.
"""

from typing import TYPE_CHECKING

from pydantic_core import CoreSchema, core_schema

if TYPE_CHECKING:
    from pydantic import GetCoreSchemaHandler


class Unknown(str):
    """A value of a choice that this pylekto does not know, as Lekto sent it.

    Every choice in :mod:`pylekto.models` (``Literal[...]``) also takes an ``Unknown``: reading a
    value that a newer Lekto sends does not fail. A plain ``str`` is no ``Unknown``.

    Example::

        health = await lekto.health.get()
        match health.status:
            case "ok" | "degraded" | "unavailable":
                show(health.status)
            case Unknown():
                print("a state this pylekto does not know:", health.status)

    """

    __slots__ = ()

    @classmethod
    def __get_pydantic_core_schema__(
        cls, _source: object, _handler: GetCoreSchemaHandler
    ) -> CoreSchema:
        """Take any text, but only in lax mode, where pydantic tries it after the known values."""
        return core_schema.lax_or_strict_schema(
            lax_schema=core_schema.no_info_after_validator_function(cls, core_schema.str_schema()),
            strict_schema=core_schema.is_instance_schema(cls),
        )
