"""Tests of the documents, the search and the relations against the snapshot."""

import json
from collections.abc import Awaitable, Callable
from datetime import date
from typing import Any
from uuid import UUID

import pytest

from pylekto import LektoClient, LektoConflictError, LektoResponseError, LektoValidationError
from pylekto._http import query
from pylekto.models import (
    BulkRequest,
    ConditionsIn,
    ConfirmRequest,
    DocumentPatch,
    FactDecisionIn,
    ImportedMetadataIn,
    LaterIn,
    ModelCallOut,
    ReprocessRequest,
    ResubmissionIn,
    RetentionIn,
)

from .conftest import DOCUMENT_ID, Api, Snapshot, assert_sent, expected, plain, snapshot

type Call = Callable[[LektoClient, Snapshot], Awaitable[object]]


ANSWERS: dict[str, Call] = {
    "documents_page": lambda lekto, _: lekto.documents.page(limit=5),
    "documents_order": lambda lekto, _: lekto.documents.order(sort="document_date", in_inbox=False),
    "documents_count": lambda lekto, _: lekto.documents.count(),
    "documents_facets": lambda lekto, _: lekto.documents.facets(),
    "documents_sums": lambda lekto, r: lekto.documents.sums(r.params["sum_field_id"]),
    "documents_page_in_inbox": lambda lekto, _: lekto.documents.page(limit=5, in_inbox=True),
    "documents_page_in_inbox_all_users": lambda lekto, _: lekto.documents.page(
        limit=5, in_inbox=True, all_users=True
    ),
    "documents_page_not_in_inbox": lambda lekto, _: lekto.documents.page(limit=5, in_inbox=False),
    "documents_page_not_in_inbox_all_users": lambda lekto, _: lekto.documents.page(
        limit=5, in_inbox=False, all_users=True
    ),
    "documents_count_in_inbox": lambda lekto, _: lekto.documents.count(in_inbox=True),
    "documents_count_in_inbox_all_users": lambda lekto, _: lekto.documents.count(
        in_inbox=True, all_users=True
    ),
    "documents_count_not_in_inbox": lambda lekto, _: lekto.documents.count(in_inbox=False),
    "documents_count_not_in_inbox_all_users": lambda lekto, _: lekto.documents.count(
        in_inbox=False, all_users=True
    ),
    "documents_count_left_out": lambda lekto, r: lekto.documents.count(
        not_contact_id=r.params["not_contact_id"]
    ),
    "documents_count_without": lambda lekto, r: lekto.documents.count(
        contact_id=r.params["contact_id"], without=["contact"]
    ),
    "documents_conditions_ref": lambda lekto, r: lekto.documents.conditions_ref(
        ConditionsIn.model_validate(r.json).conditions
    ),
    "documents_conditions": lambda lekto, r: lekto.documents.conditions(r.segment(3)),
    "documents_page_conditions": lambda lekto, r: lekto.documents.page(
        limit=5, conditions=r.params["conditions"]
    ),
    "documents_stream": lambda lekto, _: lekto.documents.stream(),
    "documents_stream_in_inbox": lambda lekto, _: lekto.documents.stream(in_inbox=True),
    "documents_get": lambda lekto, r: lekto.documents.get(r.segment(2)),
    "documents_text": lambda lekto, r: lekto.documents.text(r.segment(2), limit=400),
    "documents_structure": lambda lekto, r: lekto.documents.structure(r.segment(2)),
    "documents_log": lambda lekto, r: lekto.documents.log(r.segment(2)),
    "documents_facts": lambda lekto, r: lekto.documents.facts(r.segment(2)),
    "documents_place": lambda lekto, r: lekto.documents.place(
        r.segment(2), r.kind(4), r.segment(5)
    ),
    "documents_files": lambda lekto, r: lekto.documents.files(r.segment(2)),
    "documents_reading": lambda lekto, r: lekto.documents.reading(r.segment(2)),
    "documents_review": lambda lekto, r: lekto.documents.review(r.segment(2)),
    "documents_review_yellow": lambda lekto, r: lekto.documents.review(r.segment(2)),
    "documents_origin": lambda lekto, r: lekto.documents.origin(r.segment(2)),
    "documents_exchanges": lambda lekto, r: lekto.documents.exchanges(r.segment(2), "fields"),
    "documents_dry_run": lambda lekto, r: lekto.documents.dry_run(
        r.segment(2), DocumentPatch.model_validate(r.json)
    ),
    "documents_update": lambda lekto, r: lekto.documents.update(
        r.segment(2), DocumentPatch.model_validate(r.json)
    ),
    "documents_decide_fact": lambda lekto, r: lekto.documents.decide_fact(
        r.segment(2), FactDecisionIn.model_validate(r.json)
    ),
    "documents_withdraw_fact": lambda lekto, r: lekto.documents.decide_fact(
        r.segment(2), FactDecisionIn.model_validate(r.json)
    ),
    "documents_reprocess": lambda lekto, r: lekto.documents.reprocess(
        r.segment(2), ReprocessRequest.model_validate(r.json)
    ),
    "documents_confirm": lambda lekto, r: lekto.documents.confirm(
        r.segment(2), ConfirmRequest.model_validate(r.json)
    ),
    "documents_bulk": lambda lekto, r: lekto.documents.bulk(BulkRequest.model_validate(r.json)),
    "documents_bulk_tab": lambda lekto, r: lekto.documents.bulk(
        BulkRequest.model_validate(r.json), inbox_tab="intervene"
    ),
    "documents_bulk_progress": lambda lekto, r: lekto.documents.bulk_progress(r.segment(3)),
    "documents_bulk_set_field": lambda lekto, r: lekto.documents.bulk(
        BulkRequest.model_validate(r.json)
    ),
    "documents_series": lambda lekto, r: lekto.documents.series(r.segment(2), tz=r.params["tz"]),
    "documents_accept": lambda lekto, r: lekto.documents.accept(r.segment(2)),
    "documents_set_resubmission": lambda lekto, r: lekto.documents.set_resubmission(
        r.segment(2), ResubmissionIn.model_validate(r.json)
    ),
    "documents_resubmission": lambda lekto, r: lekto.documents.resubmission(r.segment(2)),
    "documents_resubmit_later": lambda lekto, r: lekto.documents.resubmit_later(
        r.segment(2), LaterIn.model_validate(r.json)
    ),
    "documents_set_retention": lambda lekto, r: lekto.documents.set_retention(
        r.segment(2), RetentionIn.model_validate(r.json)
    ),
    "documents_retention": lambda lekto, r: lekto.documents.retention(r.segment(2)),
    "documents_delete_retention": lambda lekto, r: lekto.documents.delete_retention(r.segment(2)),
    "documents_page_hidden": lambda lekto, _: lekto.documents.page(limit=5, hidden="true"),
    "documents_count_resubmission": lambda lekto, _: lekto.documents.count(
        resubmission=True, hidden="any"
    ),
    "documents_count_expired": lambda lekto, _: lekto.documents.count(expired=True),
    "trash_page": lambda lekto, _: lekto.trash.page(limit=5),
    "trash_count": lambda lekto, _: lekto.trash.count(),
    "trash_restore": lambda lekto, r: lekto.trash.restore(r.segment(2)),
    "fact_kinds_list": lambda lekto, _: lekto.fact_kinds.list(),
    "search_page": lambda lekto, r: lekto.search.page(r.json["q"], limit=5),
    "search_places": lambda lekto, r: lekto.search.places(r.segment(2), r.json["q"]),
    "search_status": lambda lekto, _: lekto.search.status(),
    "search_check": lambda lekto, _: lekto.search.check(),
    "relations_get": lambda lekto, r: lekto.relations.get(r.segment(2)),
    "relations_get_found": lambda lekto, r: lekto.relations.get(r.segment(2)),
    "relations_add": lambda lekto, r: lekto.relations.add(r.segment(2), r.json["document_id"]),
    "relations_remove": lambda lekto, r: lekto.relations.remove(r.segment(2), r.segment(4)),
}

EMPTY: dict[str, Call] = {
    "documents_mark_seen": lambda lekto, r: lekto.documents.mark_seen(r.segment(2)),
    "documents_mark_new": lambda lekto, r: lekto.documents.mark_new(r.segment(2)),
    "documents_move": lambda lekto, r: lekto.documents.move(r.segment(2), r.json["space_id"]),
    "documents_delete": lambda lekto, r: lekto.documents.delete(r.segment(2)),
    "documents_discard": lambda lekto, r: lekto.documents.discard(r.segment(2)),
    "documents_delete_resubmission": lambda lekto, r: lekto.documents.delete_resubmission(
        r.segment(2)
    ),
    "documents_hide": lambda lekto, r: lekto.documents.hide(r.segment(2)),
    "documents_unhide": lambda lekto, r: lekto.documents.unhide(r.segment(2)),
    "trash_purge": lambda lekto, r: lekto.trash.purge(r.segment(3)),
    "search_warm": lambda lekto, _: lekto.search.warm(),
    "search_reindex": lambda lekto, _: lekto.search.reindex(),
}


@pytest.mark.parametrize(
    "name",
    ["documents_confirm_refused", "documents_retry", "documents_vision", "trash_restore_refused"],
)
async def test_refused(api: Api, lekto: LektoClient, name: str) -> None:
    """A document that is not waiting for it refuses with 409 and a reason."""
    recorded = api.replay(name)
    actions: dict[str, Callable[[str], Awaitable[object]]] = {
        "documents_confirm_refused": lekto.documents.confirm,
        "documents_retry": lekto.documents.retry,
        "documents_vision": lekto.documents.vision,
        "trash_restore_refused": lekto.trash.restore,
    }
    with pytest.raises(LektoConflictError) as raised:
        await actions[name](recorded.segment(2))
    assert raised.value.reason is not None
    assert raised.value.reason.code == recorded.body["reason"]["code"]
    assert_sent(api, recorded)


async def test_confirm_with_open_fields(api: Api, lekto: LektoClient) -> None:
    """Confirming without the open fields refuses with 422 and names them."""
    recorded = api.replay("documents_confirm_open_fields")
    with pytest.raises(LektoValidationError) as raised:
        await lekto.documents.confirm(
            recorded.segment(2), ConfirmRequest.model_validate(recorded.json)
        )
    assert raised.value.problem.open_fields == recorded.body["open_fields"]
    assert_sent(api, recorded)


async def test_confirm_without_changes(api: Api, lekto: LektoClient) -> None:
    """Confirming without a request sends an empty one."""
    api.answer(
        "POST", f"/documents/{DOCUMENT_ID}/confirm", 202, json={"id": DOCUMENT_ID, "access": None}
    )
    answer = await lekto.documents.confirm(DOCUMENT_ID)
    assert str(answer.id) == DOCUMENT_ID
    assert json.loads(api.requests[-1].content) == {}


def form(api: Api) -> bytes:
    """Return the multipart body of the last request."""
    request = api.requests[-1]
    assert request.headers["Content-Type"].startswith("multipart/form-data; boundary=")
    return request.content


async def test_upload(api: Api, lekto: LektoClient) -> None:
    """An upload sends the file as the multipart part ``file``; the document comes back."""
    recorded = api.replay("documents_upload")
    answer = await lekto.documents.upload(b"%PDF-1.4 made up", "documents_upload.pdf")
    assert str(answer.id) == recorded.body["id"]
    assert_sent(api, recorded)
    assert b"%PDF-1.4 made up" in form(api)


async def test_upload_with_fields(api: Api, lekto: LektoClient) -> None:
    """An upload sends the file and form fields as multipart parts; metadata as set JSON."""
    accepted = {"id": DOCUMENT_ID, "status_url": f"/api/v1/documents/{DOCUMENT_ID}"}
    api.answer("POST", "/documents", 202, json=accepted)
    space = "0199a3c4-0000-7000-8000-0000000000aa"
    answer = await lekto.documents.upload(
        b"%PDF-1.4 made up",
        "documents_upload.pdf",
        space_id=space,
        channel="migration",
        metadata=ImportedMetadataIn(title="Muster Versicherung", document_date=date(2026, 3, 3)),
    )
    assert str(answer.id) == DOCUMENT_ID
    sent = form(api)
    assert b'name="file"; filename="documents_upload.pdf"' in sent
    assert b"%PDF-1.4 made up" in sent
    assert b'name="space_id"\r\n\r\n' + space.encode() in sent
    assert b'name="channel"\r\n\r\nmigration' in sent
    metadata = b'{"title": "Muster Versicherung", "document_date": "2026-03-03"}'
    assert b'name="metadata"\r\n\r\n' + metadata in sent
    assert b'name="uploaded_by"' not in sent


async def test_add_version(api: Api, lekto: LektoClient) -> None:
    """A new version sends its file."""
    recorded = api.replay("documents_add_version")
    answer = await lekto.documents.add_version(
        recorded.segment(2), b"%PDF-1.4", "documents_add_version.pdf"
    )
    assert str(answer.id) == recorded.body["id"]
    assert_sent(api, recorded)
    assert b'name="file"; filename="documents_add_version.pdf"' in form(api)


async def test_edit_pages(api: Api, lekto: LektoClient) -> None:
    """The pages of a file to add are shown."""
    recorded = api.replay("documents_edit_pages")
    answer = await lekto.documents.edit_pages(
        recorded.segment(2), b"%PDF-1.4", "documents_edit_pages.pdf"
    )
    assert plain(answer) == expected(answer, recorded)
    assert_sent(api, recorded)
    assert b'name="file"; filename="documents_edit_pages.pdf"' in form(api)


async def test_edit(api: Api, lekto: LektoClient) -> None:
    """An edit sends its parts, other documents, the target, files and what was read of them."""
    recorded = snapshot("documents_edit")
    api.answer("POST", recorded.path, recorded.status, json=recorded.body)
    other = "0199a3c4-0000-7000-8000-0000000000bb"
    answer = await lekto.documents.edit(
        recorded.segment(2),
        [{"pages": [{"page": 1, "rotate": 90}], "replaces": True}],
        files=[("more.pdf", b"%PDF-1.4")],
        documents=[UUID(other)],
        target=recorded.segment(2),
        originals={UUID(other): "ab" * 32},
    )
    assert plain(answer) == expected(answer, recorded)
    sent = form(api)
    assert b'name="parts"\r\n\r\n' + recorded.data["parts"].encode() in sent
    assert b'name="documents"\r\n\r\n["' + other.encode() + b'"]' in sent
    assert b'name="target"\r\n\r\n' + recorded.segment(2).encode() in sent
    assert b'name="originals"\r\n\r\n{"' + other.encode() + b'": "' + b"ab" * 32 + b'"}' in sent
    assert b'name="files"; filename="more.pdf"' in sent


async def test_edit_without_files_is_multipart(api: Api, lekto: LektoClient) -> None:
    """An edit without files is still a multipart body: Lekto reads its fields only there."""
    recorded = api.replay("documents_edit")
    await lekto.documents.edit(
        recorded.segment(2), [{"pages": [{"page": 1, "rotate": 90}], "replaces": True}]
    )
    assert_sent(api, recorded)
    assert b'name="parts"\r\n\r\n' + recorded.data["parts"].encode() in form(api)


@pytest.mark.parametrize(
    ("call", "path"),
    [
        (lambda lekto: lekto.documents.original(DOCUMENT_ID), "/original"),
        (lambda lekto: lekto.documents.version_original(DOCUMENT_ID, 2), "/versions/2/original"),
        (lambda lekto: lekto.documents.archive(DOCUMENT_ID), "/archive"),
        (lambda lekto: lekto.documents.preview(DOCUMENT_ID), "/preview"),
        (lambda lekto: lekto.documents.page_image(DOCUMENT_ID, 3), "/pages/3"),
    ],
)
async def test_download(
    api: Api,
    lekto: LektoClient,
    call: Callable[[LektoClient], Awaitable[bytes]],
    path: str,
) -> None:
    """A download returns the bytes of the file."""
    api.answer("GET", f"/documents/{DOCUMENT_ID}{path}", content=b"\x00made up\xff")
    assert await call(lekto) == b"\x00made up\xff"


async def test_a_model_call_leaves_its_exchange(api: Api, lekto: LektoClient) -> None:
    """A model call a webhook served shows what Lekto sent, the answer and the page images."""
    recorded = api.replay("documents_exchanges_model_call")
    answer = await lekto.documents.exchanges(recorded.segment(2), "signal_llm")
    assert_sent(api, recorded)
    assert plain(answer) == expected(answer, recorded)
    assert [type(call) for run in answer for call in run.calls] == [ModelCallOut]


async def test_list_follows_the_cursor(api: Api, lekto: LektoClient) -> None:
    """``list`` yields the documents of every page, each request with the cursor before."""
    recorded = api.replay("documents_page")
    cursor = recorded.body["next_cursor"]
    assert cursor is not None
    api.answer(
        "GET", "/documents", json={"items": [], "next_cursor": None}, when={"cursor": cursor}
    )
    found = [item async for item in lekto.documents.list(page_size=5)]
    assert [str(item.id) for item in found] == [item["id"] for item in recorded.body["items"]]
    assert_sent(api, recorded, api.requests[0])
    assert api.requests[1].url.params.get("cursor") == cursor


async def test_search_list_follows_the_offset(api: Api, lekto: LektoClient) -> None:
    """``search.list`` yields the hits of every page, each request at the next offset."""
    recorded = snapshot("search_page")
    last: dict[str, Any] = {**recorded.body, "items": [], "next_offset": None}
    api.answer("POST", "/documents/search", json={**recorded.body, "next_offset": 5}, when={})
    api.answer("POST", "/documents/search", json=last, when={"offset": "5"})
    found = [hit async for hit in lekto.search.list("Strom", page_size=5)]
    assert len(found) == len(recorded.body["items"])
    assert [request.url.params.get("offset") for request in api.requests] == ["0", "5"]
    assert all(json.loads(request.content) == {"q": "Strom"} for request in api.requests)


async def test_filters_go_in_the_query(api: Api, lekto: LektoClient) -> None:
    """Filters become query values: lists repeated, ids, dates and flags as text."""
    api.answer("GET", "/documents/count", json={"total": 3})
    contact = UUID("0199a3c4-0000-7000-8000-0000000000cc")
    answer = await lekto.documents.count(
        all_users=True,
        in_inbox=False,
        lane=["red", "yellow"],
        contact_id=[contact],
        document_date_from=date(2026, 1, 1),
    )
    assert answer.total == 3
    params = api.requests[-1].url.params
    assert params.get_list("lane") == ["red", "yellow"]
    assert params.get("contact_id") == str(contact)
    assert params.get("document_date_from") == "2026-01-01"
    assert params.get("all_users") == "true"
    assert params.get("in_inbox") == "false"


def test_query_leaves_none_out_and_refuses_the_unknown() -> None:
    """``query`` drops None and refuses a value it cannot write, and an empty list."""
    assert query(a=None, b=False, c=1.5, d=["x"]) == {"b": "false", "c": "1.5", "d": ["x"]}
    with pytest.raises(TypeError, match="no query value"):
        query(e=object())
    with pytest.raises(ValueError, match="an empty list is no filter: leave d out"):
        query(d=[])
    with pytest.raises(ValueError, match="leave d out"):
        query(d=())


async def test_bulk_with_no_ids_is_refused_before_sending(api: Api, lekto: LektoClient) -> None:
    """An empty ``ids`` raises before anything is sent."""
    request = BulkRequest.model_validate({"action": {"kind": "delete"}})
    with pytest.raises(ValueError, match="leave ids out"):
        await lekto.documents.bulk(request, ids=[])
    assert api.requests == []


async def test_stream_refuses_ids_before_sending(api: Api, lekto: LektoClient) -> None:
    """``ids`` is a filter of ``bulk`` alone: the stream would answer for every document."""
    wrong: dict[str, Any] = {"ids": [DOCUMENT_ID]}
    with pytest.raises(TypeError, match="DocumentFilter has no filter 'ids'"):
        await lekto.documents.stream(**wrong)
    assert api.requests == []


async def test_search_refuses_ids_before_sending(api: Api, lekto: LektoClient) -> None:
    """Lekto ignores a query value it does not know, so a search among ids would search all."""
    wrong: dict[str, Any] = {"ids": [DOCUMENT_ID]}
    with pytest.raises(TypeError, match="SearchFilter has no filter 'ids'"):
        await lekto.search.page("Muster", **wrong)
    assert api.requests == []


async def test_bulk_refuses_a_misspelled_filter_before_sending(
    api: Api, lekto: LektoClient
) -> None:
    """A typo in a filter of ``bulk`` would leave it without one, and change every document."""
    request = BulkRequest.model_validate({"action": {"kind": "delete"}})
    wrong: dict[str, Any] = {"contact_ids": [DOCUMENT_ID]}
    with pytest.raises(TypeError, match="BulkFilter has no filter 'contact_ids'"):
        await lekto.documents.bulk(request, **wrong)
    assert api.requests == []


def test_a_list_refuses_an_unknown_filter_when_called(api: Api, lekto: LektoClient) -> None:
    """An iterator refuses at the call, not at the first item."""
    wrong: dict[str, Any] = {"contact_ids": [DOCUMENT_ID]}
    with pytest.raises(TypeError, match="ListedFilter has no filter 'contact_ids'"):
        lekto.documents.list(**wrong)
    assert api.requests == []


async def test_count_with_an_empty_filter_is_refused_before_sending(
    api: Api, lekto: LektoClient
) -> None:
    """An empty list is no filter: Lekto would count every document."""
    with pytest.raises(ValueError, match="leave contact_id out"):
        await lekto.documents.count(contact_id=[])
    assert api.requests == []


async def test_union_answer_that_does_not_fit(api: Api, lekto: LektoClient) -> None:
    """An answer that fits none of the types of a union raises a response error."""
    api.answer("PATCH", f"/documents/{DOCUMENT_ID}", json={"id": "no uuid"})
    with pytest.raises(LektoResponseError, match=r"PATCH .* does not fit"):
        await lekto.documents.update(DOCUMENT_ID, DocumentPatch(title="Muster"))
