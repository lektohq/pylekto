"""``/lenses``: the caller's saved views of documents."""

from typing import TYPE_CHECKING

from pylekto._http import body
from pylekto._versions import Answer
from pylekto.models import LensCreate, LensOrder, LensOutAny, LensPatch, PresetExportOut
from pylekto.resources._base import Resource

if TYPE_CHECKING:
    import builtins

    from pylekto.types import Id

_LENSES: Answer[list[LensOutAny]] = Answer(list[LensOutAny])
_LENS: Answer[LensOutAny] = Answer(LensOutAny)


class LensesResource(Resource):
    """The lenses: saved filters, searches and layouts of documents, each user their own."""

    async def list(self) -> builtins.list[LensOutAny]:
        """Return the caller's lenses, in their order.

        Example::

            names = [lens.name for lens in await lekto.lenses.list()]

        """
        return await self._http.call_as("GET", "/lenses", _LENSES)

    async def create(self, lens: LensCreate) -> LensOutAny:
        """Create a lens.

        Args:
            lens: The name, filter, search, sort, grouping, layout and card fields.

        Example::

            lens = await lekto.lenses.create(LensCreate(name="To pay", grouping="due"))

        """
        return await self._http.call_as("POST", "/lenses", _LENS, json=body(lens))

    async def order(self, order: LensOrder) -> builtins.list[LensOutAny]:
        """Put the caller's lenses in a new order.

        Args:
            order: Each of the caller's lenses once, in the new order.

        Example::

            await lekto.lenses.order(LensOrder(ids=[second.id, first.id]))

        """
        return await self._http.call_as("PUT", "/lenses/order", _LENSES, json=body(order))

    async def get(self, lens_id: Id) -> LensOutAny:
        """Return a lens.

        Args:
            lens_id: The lens.

        Example::

            lens = await lekto.lenses.get(lens_id)

        """
        return await self._http.call_as("GET", t"/lenses/{lens_id}", _LENS)

    async def update(self, lens_id: Id, changes: LensPatch) -> LensOutAny:
        """Change a lens; only the values set in ``changes`` change.

        Args:
            lens_id: The lens.
            changes: The new values.

        Example::

            await lekto.lenses.update(lens_id, LensPatch(name="Bills"))

        """
        return await self._http.call_as("PATCH", t"/lenses/{lens_id}", _LENS, json=body(changes))

    async def delete(self, lens_id: Id) -> None:
        """Delete a lens.

        Args:
            lens_id: The lens.

        Example::

            await lekto.lenses.delete(lens_id)

        """
        await self._http.call_empty("DELETE", t"/lenses/{lens_id}")

    async def export(self, lens_id: Id) -> PresetExportOut:
        """Return the lens as a preset: YAML without ids, URLs or secrets.

        Args:
            lens_id: The lens.

        Example::

            text = (await lekto.lenses.export(lens_id)).yaml

        """
        return await self._http.call("GET", t"/lenses/{lens_id}/export", PresetExportOut)
