"""``/documents/trash``: the deleted documents, until Lekto deletes them for good."""

from typing import TYPE_CHECKING

from pylekto._http import cursor_items, query
from pylekto._versions import Answer
from pylekto.models import DocumentCountOut, DocumentDetailsAny, TrashPageAny
from pylekto.resources._base import Resource

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from pylekto.types import Id

_DETAILS: Answer[DocumentDetailsAny] = Answer(DocumentDetailsAny)
_PAGE: Answer[TrashPageAny] = Answer(TrashPageAny)


class TrashResource(Resource):
    """The trash: the documents deleted, restored from there or deleted for good."""

    def list(
        self, *, all_users: bool | None = None, page_size: int | None = None
    ) -> AsyncIterator[DocumentDetailsAny]:
        """Iterate over the documents in the trash, the latest put there first, page after page.

        Args:
            all_users: Every user's documents instead of the caller's reach (admins).
            page_size: How many documents each request fetches.

        Example::

            async for document in lekto.trash.list():
                print(document.title, document.trash and document.trash.purge_at)

        """

        async def fetch(cursor: str | None) -> TrashPageAny:
            return await self.page(cursor=cursor, limit=page_size, all_users=all_users)

        return cursor_items(fetch)

    async def page(
        self,
        *,
        cursor: str | None = None,
        limit: int | None = None,
        all_users: bool | None = None,
    ) -> TrashPageAny:
        """Return one page of the trash; ``next_cursor`` leads to the next.

        Args:
            cursor: Where the page starts: the ``next_cursor`` of the page before.
            limit: How many documents the page holds at most.
            all_users: Every user's documents instead of the caller's reach (admins).

        Example::

            page = await lekto.trash.page(limit=20)
            more = await lekto.trash.page(cursor=page.next_cursor, limit=20)

        """
        params = query(cursor=cursor, limit=limit, all_users=all_users)
        return await self._http.call_as("GET", "/documents/trash", _PAGE, params=params)

    async def count(self, *, all_users: bool | None = None) -> DocumentCountOut:
        """Count the documents in the trash.

        Args:
            all_users: Every user's documents instead of the caller's reach (admins).

        Example::

            count = await lekto.trash.count()
            print(count.total)

        """
        return await self._http.get(
            "/documents/trash/count", DocumentCountOut, params=query(all_users=all_users)
        )

    async def restore(self, document_id: Id, *, replacing: Id | None = None) -> DocumentDetailsAny:
        """Restore a document from the trash, as it was when it went there.

        Args:
            document_id: The document in the trash.
            replacing: A document that came in red because its file is this one's; it is
                deleted for good first, without the trash.

        Example::

            document = await lekto.trash.restore(document_id)

        """
        return await self._http.call_as(
            "POST",
            t"/documents/{document_id}/restore",
            _DETAILS,
            params=query(replacing=replacing),
        )

    async def purge(self, document_id: Id) -> None:
        """Delete a document in the trash for good, with its files.

        Args:
            document_id: The document in the trash.

        Example::

            await lekto.trash.purge(document_id)

        """
        await self._http.call_empty("DELETE", t"/documents/trash/{document_id}")
