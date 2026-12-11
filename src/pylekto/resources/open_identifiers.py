"""``/identifiers/open``: identifiers that belong to no contact yet, to confirm or reject."""

from typing import TYPE_CHECKING, Unpack

from pylekto._http import body, query, refuse_unknown, total_items
from pylekto._versions import Answer
from pylekto.models import (
    OpenCountsOut,
    OpenDecisionsIn,
    OpenDetailOutAny,
    OpenIdentifierOut,
    OpenPageOut,
    OutcomeOut,
)
from pylekto.resources._base import Resource
from pylekto.types import OpenIdentifierFilter

if TYPE_CHECKING:
    import builtins
    from collections.abc import AsyncIterator

    from pylekto.models import IdentifierKind

_OUTCOMES = Answer(list[OutcomeOut])
_DETAIL: Answer[OpenDetailOutAny] = Answer(OpenDetailOutAny)


class OpenIdentifiersResource(Resource):
    """Open identifiers: IBANs, customer numbers … that no person has confirmed at a contact yet.

    A value from a document never goes in an address: a reference (``ref``) stands for it.
    """

    def list(
        self, *, page_size: int | None = None, **filters: Unpack[OpenIdentifierFilter]
    ) -> AsyncIterator[OpenIdentifierOut]:
        """Iterate over every open identifier, page after page.

        Args:
            page_size: How many identifiers each request fetches.
            **filters: Which identifiers (:class:`pylekto.types.OpenIdentifierFilter`).

        Example::

            async for item in lekto.open_identifiers.list(kind="iban"):
                print(item.value, item.documents)

        """
        refuse_unknown(filters, OpenIdentifierFilter)

        async def fetch(offset: int) -> OpenPageOut:
            return await self.page(offset=offset, limit=page_size, **filters)

        return total_items(fetch)

    async def page(
        self,
        *,
        offset: int | None = None,
        limit: int | None = None,
        **filters: Unpack[OpenIdentifierFilter],
    ) -> OpenPageOut:
        """Return a page of the open identifiers, with their counts.

        Args:
            offset: Skip so many.
            limit: How many the page holds at most.
            **filters: Which identifiers (:class:`pylekto.types.OpenIdentifierFilter`).

        Example::

            page = await lekto.open_identifiers.page(kind="iban", limit=20)
            print(page.total, [item.value for item in page.items])

        """
        refuse_unknown(filters, OpenIdentifierFilter)

        params = query(offset=offset, limit=limit, **filters)
        return await self._http.get("/identifiers/open", OpenPageOut, params=params)

    def search(
        self, words: str, *, page_size: int | None = None, **filters: Unpack[OpenIdentifierFilter]
    ) -> AsyncIterator[OpenIdentifierOut]:
        """Iterate over every open identifier found by words, page after page.

        Args:
            words: What to look for in the value, the holder or the documents.
            page_size: How many identifiers each request fetches.
            **filters: Which identifiers (:class:`pylekto.types.OpenIdentifierFilter`).

        Example::

            async for item in lekto.open_identifiers.search("Muster"):
                print(item.value, item.documents)

        """
        refuse_unknown(filters, OpenIdentifierFilter)

        async def fetch(offset: int) -> OpenPageOut:
            return await self.search_page(words, offset=offset, limit=page_size, **filters)

        return total_items(fetch)

    async def search_page(
        self,
        words: str,
        *,
        offset: int | None = None,
        limit: int | None = None,
        **filters: Unpack[OpenIdentifierFilter],
    ) -> OpenPageOut:
        """Find open identifiers by words (in the body, never in the address), one page.

        Args:
            words: What to look for in the value, the holder or the documents.
            offset: Skip so many.
            limit: How many the page holds at most.
            **filters: Which identifiers (:class:`pylekto.types.OpenIdentifierFilter`).

        Example::

            page = await lekto.open_identifiers.search_page("Muster", limit=20)
            print(page.total, [item.value for item in page.items])

        """
        refuse_unknown(filters, OpenIdentifierFilter)

        params = query(offset=offset, limit=limit, **filters)
        return await self._http.call(
            "POST", "/identifiers/open/search", OpenPageOut, params=params, json={"q": words}
        )

    async def summary(self) -> OpenCountsOut:
        """Count the open identifiers.

        Example::

            counts = await lekto.open_identifiers.summary()

        """
        return await self._http.get("/identifiers/open/summary", OpenCountsOut)

    async def get(self, kind: IdentifierKind, ref: str) -> OpenDetailOutAny:
        """Return an open identifier and where it stands.

        Args:
            kind: Its kind.
            ref: The reference to its value.

        Example::

            detail = await lekto.open_identifiers.get("iban", ref)

        """
        return await self._http.call_as("GET", t"/identifiers/open/{kind}/{ref}", _DETAIL)

    async def decide(self, decisions: OpenDecisionsIn) -> builtins.list[OutcomeOut]:
        """Confirm open identifiers at a contact, or reject them.

        Args:
            decisions: What to do with which identifier.

        Example::

            outcomes = await lekto.open_identifiers.decide(decisions)

        """
        return await self._http.call_as(
            "POST", "/identifiers/open/decisions", _OUTCOMES, json=body(decisions)
        )

    async def confirm_recommended(self) -> builtins.list[OutcomeOut]:
        """Confirm every open identifier its documents recommend for a contact.

        Example::

            outcomes = await lekto.open_identifiers.confirm_recommended()

        """
        return await self._http.call_as("POST", "/identifiers/open/recommended", _OUTCOMES)
