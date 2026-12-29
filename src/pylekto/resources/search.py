"""Search: documents by words and meaning, and the search index."""

from typing import TYPE_CHECKING, Unpack

from pylekto._http import offset_items, query, refuse_unknown
from pylekto._versions import Answer
from pylekto.models import (
    DocumentSort,
    IndexCheckOut,
    SearchPlacesOut,
    SearchResultItemAny,
    SearchResultPageAny,
    SearchStatusOut,
)
from pylekto.resources._base import Resource
from pylekto.types import SearchFilter

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from pylekto.types import Id

_PAGE: Answer[SearchResultPageAny] = Answer(SearchResultPageAny)


class SearchResource(Resource):
    """Search the documents, and look after the search index."""

    def list(
        self,
        words: str,
        *,
        sort: DocumentSort | None = None,
        semantic_ratio: float | None = None,
        page_size: int | None = None,
        **filters: Unpack[SearchFilter],
    ) -> AsyncIterator[SearchResultItemAny]:
        """Iterate over every document a search finds, page after page.

        Args:
            words: What to search for; it goes in the body, never in the address.
            sort: The order; default: by relevance.
            semantic_ratio: How much the meaning counts against the words, from 0 to 1.
            page_size: How many hits each request fetches.
            **filters: Which documents (:class:`pylekto.types.SearchFilter`).

        Example::

            async for hit in lekto.search.list("electricity bill 2025"):
                print(hit.document.title)

        """
        refuse_unknown(filters, SearchFilter)

        async def fetch(offset: int) -> SearchResultPageAny:
            return await self.page(
                words,
                offset=offset,
                limit=page_size,
                sort=sort,
                semantic_ratio=semantic_ratio,
                **filters,
            )

        return offset_items(fetch)

    async def page(
        self,
        words: str,
        *,
        offset: int | None = None,
        limit: int | None = None,
        sort: DocumentSort | None = None,
        semantic_ratio: float | None = None,
        **filters: Unpack[SearchFilter],
    ) -> SearchResultPageAny:
        """Return one page of a search, with how it searched and how many it found.

        Args:
            words: What to search for; it goes in the body, never in the address.
            offset: Skip so many hits.
            limit: How many hits the page holds at most.
            sort: The order; default: by relevance.
            semantic_ratio: How much the meaning counts against the words, from 0 to 1.
            **filters: Which documents (:class:`pylekto.types.SearchFilter`).

        Example::

            result = await lekto.search.page("insurance", limit=10)
            print(result.estimated_total, result.mode)

        """
        refuse_unknown(filters, SearchFilter)

        params = query(
            offset=offset, limit=limit, sort=sort, semantic_ratio=semantic_ratio, **filters
        )
        return await self._http.call_as(
            "POST", "/documents/search", _PAGE, params=params, json={"q": words}
        )

    async def places(self, document_id: Id, words: str) -> SearchPlacesOut:
        """Return where the words of a search stand in a document.

        Args:
            document_id: The document.
            words: The search.

        Example::

            places = await lekto.search.places(document_id, "meter number")

        """
        return await self._http.call(
            "POST", t"/documents/{document_id}/search-places", SearchPlacesOut, json={"q": words}
        )

    async def warm(self) -> None:
        """Get the search ready, so that the first search answers fast.

        Example::

            await lekto.search.warm()

        """
        await self._http.call_empty("POST", "/documents/search/warm")

    async def reindex(self) -> None:
        """Rebuild the search index in the background.

        For admins, from Lekto 0.24.0 on for who has the right ``manage:system``.

        Example::

            await lekto.search.reindex()

        """
        await self._http.call_empty("POST", "/search/reindex")

    async def status(self) -> SearchStatusOut:
        """Return the state of the search index.

        Example::

            status = await lekto.search.status()

        """
        return await self._http.get("/search/status", SearchStatusOut)

    async def check(self) -> IndexCheckOut:
        """Compare the search index with the documents.

        For admins, from Lekto 0.24.0 on for who has the right ``manage:system``.

        Example::

            check = await lekto.search.check()

        """
        return await self._http.call("POST", "/search/check", IndexCheckOut)
