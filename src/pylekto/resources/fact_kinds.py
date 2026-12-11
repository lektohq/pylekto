"""``/fact-kinds``: the kinds of facts Lekto reads, and what each one can do."""

from typing import TYPE_CHECKING

from pylekto._versions import Answer
from pylekto.models import FactKindOut
from pylekto.resources._base import Resource

if TYPE_CHECKING:
    import builtins

_KINDS = Answer(list[FactKindOut])


class FactKindsResource(Resource):
    """The catalogue of the kinds of facts: what each identifies, names or links."""

    async def list(self) -> builtins.list[FactKindOut]:
        """Return every kind of fact with its capabilities.

        Example::

            for kind in await lekto.fact_kinds.list():
                print(kind.kind, kind.capabilities)

        """
        return await self._http.call_as("GET", "/fact-kinds", _KINDS)
