"""Tests that every iterator asks for each page with its size, position, order and filters."""

import annotationlib
import inspect
import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, get_args

import httpx2
import pytest

from pylekto import LektoClient, LektoResponseError, models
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
    position: Literal["cursor", "offset", "total", "body"]
    call: Callable[[LektoClient, Snapshot], AsyncIterator[object]]
    # The query values the order of the call sends with every page.
    order: dict[str, str] = field(default_factory=dict)
    # The query values of the filters the call passes, sent with every page.
    filters: dict[str, list[str]] = field(default_factory=dict)
    # The body of every request: the words of a search, none for a GET.
    body: Callable[[Snapshot], dict[str, Any] | None] = lambda _: None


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
    "IntakeFoldersResource.files": Listing(
        "intake_folders_files_page",
        "offset",
        lambda lekto, r: lekto.intake_folders.files(
            r.segment(2), page_size=PAGE_SIZE, outcome=["failed"], rule_id=RULE_ID
        ),
        filters={"outcome": ["failed"], "rule_id": [RULE_ID]},
    ),
    "JobsResource.list": Listing(
        "jobs_page",
        "offset",
        lambda lekto, _: lekto.jobs.list(page_size=PAGE_SIZE, state=["failed"], kind="mail.fetch"),
        filters={"state": ["failed"], "kind": ["mail.fetch"]},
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
    "OpenIdentifiersResource.search": Listing(
        "open_identifiers_search",
        "total",
        lambda lekto, r: lekto.open_identifiers.search(
            r.json["q"], page_size=PAGE_SIZE, kind="iban"
        ),
        filters={"kind": ["iban"]},
        body=lambda r: {"q": r.json["q"]},
    ),
    "RulesResource.preview_apply": Listing(
        "rules_preview_apply",
        "body",
        lambda lekto, r: lekto.rules.preview_apply(r.segment(2), page_size=PAGE_SIZE),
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
        lambda r: {"q": r.json["q"]},
    ),
    "TrashResource.list": Listing(
        "trash_page",
        "cursor",
        lambda lekto, _: lekto.trash.list(page_size=PAGE_SIZE, all_users=True),
        filters={"all_users": ["true"]},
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


@pytest.mark.parametrize(
    "name", sorted(name for name, one in LISTS.items() if one.position != "body")
)
async def test_a_list_asks_for_each_page(api: Api, name: str) -> None:
    """Each request names the size, the position after the page before, the order and filters."""
    listing = LISTS[name]
    recorded = snapshot(listing.recording)
    answered = pages(listing, recorded)
    for when, page in answered:
        api.answer(recorded.method, recorded.path, json=page, when=when)

    def two_pages(request: httpx2.Request) -> httpx2.Response:
        # A request after the last page fails the test.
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
        sent = json.loads(request.content) if request.content else None
        assert sent == listing.body(recorded)


@pytest.mark.parametrize("page_size", [PAGE_SIZE, None])
async def test_a_list_with_its_position_in_the_body_asks_for_each_page(
    page_size: int | None,
) -> None:
    """Each request names the position after the page before and the size, in its body."""
    listing = LISTS["RulesResource.preview_apply"]
    recorded = snapshot(listing.recording)
    bodies: list[dict[str, Any]] = []

    def answer(request: httpx2.Request) -> httpx2.Response:
        assert (request.method, request.url.path) == (recorded.method, API + recorded.path)
        assert not request.url.params
        bodies.append(json.loads(request.content))
        if len(bodies) > 2:
            pytest.fail("a request after the last page")
        return httpx2.Response(
            200, json={**recorded.body, "next_cursor": CURSOR if len(bodies) == 1 else None}
        )

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(answer)) as http:
        found = [
            item
            async for item in LektoClient(URL, TOKEN, client=http).rules.preview_apply(
                recorded.segment(2), page_size=page_size
            )
        ]
    assert len(found) == 2 * len(recorded.body["items"])
    sizes = {} if page_size is None else {"limit": page_size}
    assert bodies == [sizes, {"cursor": CURSOR, **sizes}]


async def test_a_preview_whose_rule_changes_between_pages_ends() -> None:
    """Pages of two versions are no one preview: the first page's items come, then it raises."""
    recorded = snapshot(LISTS["RulesResource.preview_apply"].recording)
    pages = [
        {**recorded.body, "version": 2, "next_cursor": CURSOR},
        {**recorded.body, "version": 3, "next_cursor": None},
    ]

    def answer(_: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, json=pages.pop(0))

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(answer)) as http:
        preview = LektoClient(URL, TOKEN, client=http).rules.preview_apply(recorded.segment(2))
        found = [await anext(preview) for _ in recorded.body["items"]]
        with pytest.raises(LektoResponseError, match=r"version 2 .* version 3") as raised:
            await anext(preview)
    assert len(found) == len(recorded.body["items"])
    assert "changed while" in str(raised.value)


async def test_a_preview_of_one_version_runs_through() -> None:
    """Pages that name the same version are one preview."""
    recorded = snapshot(LISTS["RulesResource.preview_apply"].recording)
    pages = [
        {**recorded.body, "version": 2, "next_cursor": CURSOR},
        {**recorded.body, "version": 2, "next_cursor": None},
    ]

    def answer(_: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, json=pages.pop(0))

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(answer)) as http:
        lekto = LektoClient(URL, TOKEN, client=http)
        found = [item async for item in lekto.rules.preview_apply(recorded.segment(2))]
    assert len(found) == 2 * len(recorded.body["items"])


def answers_a_page(method: Callable[..., object]) -> bool:
    """Whether a method's return model holds items and a way to the next page."""
    answer = annotationlib.get_annotations(method, format=annotationlib.Format.STRING)["return"]
    model = models.__dict__.get(answer)
    # A model with a variant is answered as ``<Model>Any``, an alias of the union.
    named = getattr(model, "__value__", model)
    members = get_args(named) or (named,)
    return any(
        "items" in fields and bool({"next_cursor", "next_offset", "total"} & fields.keys())
        for fields in (getattr(member, "model_fields", {}) for member in members)
    )


def test_a_page_with_a_variant_counts_as_a_page(monkeypatch: pytest.MonkeyPatch) -> None:
    """A method that answers ``<Model>Any``, the union of a page and its variant, is a page."""
    type Alias = models.JobPageOut | models.Me
    type Alone = models.JobPageOut
    monkeypatch.setattr(models, "JobPageOutAny", Alias, raising=False)
    monkeypatch.setattr(models, "JobPageOutAlone", Alone, raising=False)

    async def page() -> object:
        raise NotImplementedError

    async def page_any() -> object:
        raise NotImplementedError

    async def page_alone() -> object:
        raise NotImplementedError

    async def not_a_page() -> object:
        raise NotImplementedError

    # The names are set as text, as the guard reads them.
    page.__annotations__ = {"return": "JobPageOut"}
    page_any.__annotations__ = {"return": "JobPageOutAny"}
    page_alone.__annotations__ = {"return": "JobPageOutAlone"}
    not_a_page.__annotations__ = {"return": "Me"}
    assert answers_a_page(page)
    assert answers_a_page(page_any)
    assert answers_a_page(page_alone)
    assert not answers_a_page(not_a_page)


def test_every_page_method_has_an_iterator_that_calls_it() -> None:
    """A method that answers a page has an iterator in its resource that calls it."""
    pagers = {
        f"{resource.__name__}.{name}": (resource, name)
        for resource in Resource.__subclasses__()
        for name, method in inspect.getmembers(resource, inspect.iscoroutinefunction)
        if not name.startswith("_") and answers_a_page(method)
    }
    assert pagers
    without = sorted(
        key
        for key, (resource, name) in pagers.items()
        if not any(
            f"self.{name}(" in inspect.getsource(method)
            for _, method in inspect.getmembers(resource, inspect.isfunction)
            if not inspect.iscoroutinefunction(method)
        )
    )
    assert without == []
