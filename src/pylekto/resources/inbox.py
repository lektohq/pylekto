"""``/inbox`` and ``/expected``: what waits for the caller, and what should come next."""

from typing import TYPE_CHECKING, Unpack

from pylekto._http import cursor_items, query, refuse_unknown
from pylekto._versions import Answer
from pylekto.models import (
    ExpectedOut,
    InboxItemOutAny,
    InboxOrderOut,
    InboxPageAny,
    InboxSeenOut,
    InboxSummaryOut,
)
from pylekto.resources._base import Resource
from pylekto.types import InboxFilter

if TYPE_CHECKING:
    import builtins
    from collections.abc import AsyncIterator


_EXPECTED = Answer(list[ExpectedOut])
_PAGE: Answer[InboxPageAny] = Answer(InboxPageAny)


class InboxResource(Resource):
    """The caller's inbox: what waits for them, by what is to be done, and what left it."""

    def list(
        self, *, page_size: int | None = None, **filters: Unpack[InboxFilter]
    ) -> AsyncIterator[InboxItemOutAny]:
        """Iterate over every entry of the inbox or of one tab, page after page.

        What is open comes by group (``group``): red first, then the questions of the yellow
        documents, then those in processing, then new ones, newest first in each. A yellow
        document comes once under each question it leaves open, so a document may come more
        than once. ``done`` comes without groups, newest first by when it left.

        Args:
            page_size: How many entries each request fetches.
            **filters: The tab and whose inbox (:class:`pylekto.types.InboxFilter`).

        Example::

            async for item in lekto.inbox.list(tab="review"):
                print(item.group, item.document.title)

        """
        refuse_unknown(filters, InboxFilter)

        async def fetch(cursor: str | None) -> InboxPageAny:
            return await self.page(cursor=cursor, limit=page_size, **filters)

        return cursor_items(fetch)

    async def page(
        self,
        *,
        cursor: str | None = None,
        limit: int | None = None,
        **filters: Unpack[InboxFilter],
    ) -> InboxPageAny:
        """Return one page of the inbox or of one tab; ``next_cursor`` leads to the next.

        The entries come in the order of :meth:`list`, a yellow document once per question. The
        cursor names the group the page ended in; one that names none (of ``done``, or of a
        Lekto before 0.18) raises :class:`pylekto.LektoValidationError` without ``tab="done"``.

        Args:
            cursor: Where the page starts: the ``next_cursor`` of the page before.
            limit: How many entries the page holds at most.
            **filters: The tab and whose inbox (:class:`pylekto.types.InboxFilter`).

        Example::

            page = await lekto.inbox.page(tab="new", limit=10)

        """
        refuse_unknown(filters, InboxFilter)

        params = query(cursor=cursor, limit=limit, **filters)
        return await self._http.call_as("GET", "/inbox", _PAGE, params=params)

    async def order(self, *, all_users: bool | None = None) -> InboxOrderOut:
        """Return what stands open, each document once where :meth:`list` gives it first.

        Without reading the documents: the first 1000; ``total`` counts everything open.

        Args:
            all_users: Every user's inbox (admins).

        Example::

            order = await lekto.inbox.order()
            print([place.document_id for place in order.places])

        """
        return await self._http.get(
            "/inbox/order", InboxOrderOut, params=query(all_users=all_users)
        )

    async def summary(self, *, all_users: bool | None = None) -> InboxSummaryOut:
        """Count the documents under each tab and the entries of each group; name the worst lane.

        ``groups`` counts what is open by group, a yellow document once per question; a group
        without an entry is left out.

        Args:
            all_users: Every user's inbox (admins).

        Example::

            summary = await lekto.inbox.summary()
            print(summary.open, summary.groups.get("contact", 0), summary.worst_lane)

        """
        return await self._http.get(
            "/inbox/summary", InboxSummaryOut, params=query(all_users=all_users)
        )

    async def mark_seen(self, *, all_users: bool | None = None) -> InboxSeenOut:
        """Mark everything new in the inbox as seen.

        Args:
            all_users: Every user's inbox (admins).

        Example::

            seen = await lekto.inbox.mark_seen()

        """
        return await self._http.call(
            "POST", "/inbox/seen", InboxSeenOut, params=query(all_users=all_users)
        )


class ExpectedResource(Resource):
    """The documents expected next, from the series Lekto found."""

    async def list(
        self, *, all_users: bool | None = None, tz: str | None = None
    ) -> builtins.list[ExpectedOut]:
        """Return the documents expected next, each with its series and when it is due.

        Args:
            all_users: Every user's documents (admins).
            tz: The IANA time zone the months begin in, such as ``Europe/Berlin``.

        Example::

            for expected in await lekto.expected.list(tz="Europe/Berlin"):
                print(expected.document_type.name, expected.next_date)

        """
        return await self._http.call_as(
            "GET", "/expected", _EXPECTED, params=query(all_users=all_users, tz=tz)
        )
