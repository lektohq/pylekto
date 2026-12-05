"""Tests that every iterator asks for each page with its size, position, order and filters."""

import inspect
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

import httpx2
import pytest

from pylekto import LektoClient
from pylekto.resources._base import Resource

from .conftest import API, TOKEN, URL, Api, Snapshot, snapshot

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

PAGE_SIZE = 2
CURSOR = "made-up-cursor"
FIELD_ID = "0199a3c4-0000-7000-8000-0000000000dd"
CONTACT_ID = "0199a3c4-0000-7000-8000-0000000000cc"
RULE_ID = "0199a3c4-0000-7000-8000-0000000000ee"


@dataclass(frozen=True)
class Listing:
    """An iterator over the pages of a recording, called with a page size and an order."""

    recording: str
    position: Literal["cursor", "offset", "total"]
    call: Callable[[LektoClient, Snapshot], AsyncIterator[object]]
    # The query values the order of the call sends with every page.
    order: dict[str, str] = field(default_factory=dict)
    # The query values of the filters the call passes, sent with every page.
    filters: dict[str, list[str]] = field(default_factory=dict)


LISTS: dict[str, Listing] = {
    "DocumentsResource.list": Listing(
        "documents_page",
        "cursor",
        lambda lekto, _: lekto.documents.list(
            sort="-field",
            sort_field_id=FIELD_ID,
            page_size=PAGE_SIZE,
            lane=["red"],
            contact_id=[CONTACT_ID],
        ),
        {"sort": "-field", "sort_field_id": FIELD_ID},
        {"lane": ["red"], "contact_id": [CONTACT_ID]},
    ),
    "InboxResource.list": Listing(
        "inbox_page",
        "cursor",
        lambda lekto, _: lekto.inbox.list(page_size=PAGE_SIZE, tab="review"),
        filters={"tab": ["review"]},
    ),
    "JobsResource.list": Listing(
        "jobs_page",
        "offset",
        lambda lekto, _: lekto.jobs.list(page_size=PAGE_SIZE, state=["failed"], kind="made.up"),
        filters={"state": ["failed"], "kind": ["made.up"]},
    ),
    "MailboxesResource.mails": Listing(
        "mailboxes_mails_page",
        "offset",
        lambda lekto, r: lekto.mailboxes.mails(
            r.segment(2), page_size=PAGE_SIZE, outcome=["failed"], rule_id=RULE_ID
        ),
        filters={"outcome": ["failed"], "rule_id": [RULE_ID]},
    ),
    "OpenIdentifiersResource.list": Listing(
        "open_identifiers_page",
        "total",
        lambda lekto, _: lekto.open_identifiers.list(page_size=PAGE_SIZE, kind="iban"),
        filters={"kind": ["iban"]},
    ),
    "SearchResource.list": Listing(
        "search_page",
        "offset",
        lambda lekto, r: lekto.search.list(
            r.json["q"],
            sort="-document_date",
            semantic_ratio=0.5,
            page_size=PAGE_SIZE,
            contact_id=[CONTACT_ID],
        ),
        {"sort": "-document_date", "semantic_ratio": "0.5"},
        {"contact_id": [CONTACT_ID]},
    ),
    "WebhooksResource.deliveries": Listing(
        "webhooks_deliveries_page",
        "offset",
        lambda lekto, r: lekto.webhooks.deliveries(
            r.segment(2), page_size=PAGE_SIZE, outcome=["gave_up"], event_type="made.up"
        ),
        filters={"outcome": ["gave_up"], "event_type": ["made.up"]},
    ),
}
# Iterators that read no pages.
STREAMS = {"EventsResource.listen": "the event stream, one request"}


def pages(listing: Listing, recorded: Snapshot) -> list[tuple[dict[str, str], dict[str, Any]]]:
    """Return the two pages of a listing, each with the query values it answers."""
    body = recorded.body
    if listing.position == "cursor":
        return [
            ({}, {**body, "next_cursor": CURSOR}),
            ({"cursor": CURSOR}, {**body, "next_cursor": None}),
        ]
    if listing.position == "offset":
        return [
            ({"offset": "0"}, {**body, "next_offset": PAGE_SIZE}),
            ({"offset": str(PAGE_SIZE)}, {**body, "next_offset": None}),
        ]
    items = body["items"][: 2 * PAGE_SIZE]
    total = {"total": len(items)}
    return [
        ({"offset": "0"}, {**body, **total, "items": items[:PAGE_SIZE]}),
        ({"offset": str(PAGE_SIZE)}, {**body, **total, "items": items[PAGE_SIZE:]}),
    ]


def test_every_iterator_is_listed() -> None:
    """Each method that is not awaited iterates: it is in ``LISTS``, or in ``STREAMS``."""
    iterators = {
        f"{resource.__name__}.{name}"
        for resource in Resource.__subclasses__()
        for name, method in inspect.getmembers(resource, inspect.isfunction)
        if not name.startswith("_") and not inspect.iscoroutinefunction(method)
    }
    assert iterators == set(LISTS) | set(STREAMS)


@pytest.mark.parametrize("name", sorted(LISTS))
async def test_a_list_asks_for_each_page(api: Api, name: str) -> None:
    """Each request names the size, the position after the page before, the order and filters."""
    listing = LISTS[name]
    recorded = snapshot(listing.recording)
    answered = pages(listing, recorded)
    for when, page in answered:
        api.answer(recorded.method, recorded.path, json=page, when=when)

    def two_pages(request: httpx2.Request) -> httpx2.Response:
        # A position that went missing would ask for the first page again, without end.
        if len(api.requests) == len(answered):
            pytest.fail(f"a request after the last page: {request.url}")
        return api(request)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(two_pages)) as http:
        found = [
            item async for item in listing.call(LektoClient(URL, TOKEN, client=http), recorded)
        ]
    assert len(found) == sum(len(page["items"]) for _, page in answered)
    for request, (when, _) in zip(api.requests, answered, strict=True):
        assert (request.method, request.url.path) == (recorded.method, API + recorded.path)
        params = request.url.params
        assert params.get("limit") == str(PAGE_SIZE)
        assert {key: params.get(key) for key in ("cursor", "offset")} == {
            "cursor": when.get("cursor"),
            "offset": when.get("offset"),
        }
        assert {key: params.get(key) for key in listing.order} == listing.order
        assert {key: params.get_list(key) for key in listing.filters} == listing.filters
