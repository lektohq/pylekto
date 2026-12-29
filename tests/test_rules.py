"""Tests of the inbox, the expected documents, the lenses and the rules against the snapshot."""

from collections.abc import Awaitable, Callable
from typing import TypeAliasType, get_args

import pytest

from pylekto import LektoClient, LektoValidationError
from pylekto.models import (
    AnyGroupConditionSchemaOutput,
    ApplyPreviewRequest,
    ApplyRequest,
    ConditionStepOut,
    DocumentDetails,
    InboxGroup,
    LensCreate,
    LensOrder,
    LensPatch,
    Question,
    RuleChange,
    RuleCreate,
    RuleDateSampleIn,
    RuleOut,
    RulePatch,
    TemplatePreviewIn,
)

from .conftest import Api, Snapshot, assert_sent, expected, plain, snapshot

type Call = Callable[[LektoClient, Snapshot], Awaitable[object]]


ANSWERS: dict[str, Call] = {
    "inbox_page": lambda lekto, _: lekto.inbox.page(tab="intervene", limit=5),
    "inbox_page_review": lambda lekto, _: lekto.inbox.page(tab="review", limit=5),
    "inbox_page_grouped": lambda lekto, r: lekto.inbox.page(limit=int(r.params["limit"])),
    "inbox_page_grouped_next": lambda lekto, r: lekto.inbox.page(
        cursor=r.params["cursor"], limit=int(r.params["limit"])
    ),
    "inbox_page_grouped_last": lambda lekto, r: lekto.inbox.page(
        cursor=r.params["cursor"], limit=int(r.params["limit"])
    ),
    "inbox_page_done": lambda lekto, _: lekto.inbox.page(tab="done", limit=1),
    "inbox_order": lambda lekto, _: lekto.inbox.order(),
    "inbox_summary": lambda lekto, _: lekto.inbox.summary(),
    "inbox_mark_seen": lambda lekto, _: lekto.inbox.mark_seen(),
    "expected_list": lambda lekto, _: lekto.expected.list(tz="Europe/Berlin"),
    "lenses_create": lambda lekto, r: lekto.lenses.create(LensCreate.model_validate(r.json)),
    "lenses_list": lambda lekto, _: lekto.lenses.list(),
    "lenses_get": lambda lekto, r: lekto.lenses.get(r.segment(2)),
    "lenses_update": lambda lekto, r: lekto.lenses.update(
        r.segment(2), LensPatch.model_validate(r.json)
    ),
    "lenses_order": lambda lekto, r: lekto.lenses.order(LensOrder.model_validate(r.json)),
    "rules_create": lambda lekto, r: lekto.rules.create(RuleCreate.model_validate(r.json)),
    "rules_list": lambda lekto, _: lekto.rules.list(include_disabled=True),
    "rules_get": lambda lekto, r: lekto.rules.get(r.segment(2)),
    "rules_replace": lambda lekto, r: lekto.rules.replace(
        r.segment(2), RuleChange.model_validate(r.json)
    ),
    "rules_versions": lambda lekto, r: lekto.rules.versions(r.segment(2)),
    "rules_version": lambda lekto, r: lekto.rules.version(r.segment(2), int(r.segment(4))),
    "rules_preview_apply": lambda lekto, r: lekto.rules.preview_apply_page(
        r.segment(2), ApplyPreviewRequest.model_validate(r.json)
    ),
    "rules_hits": lambda lekto, r: lekto.rules.hits(r.segment(2), r.segment(5)),
    "rules_apply": lambda lekto, r: lekto.rules.apply(
        r.segment(2), ApplyRequest.model_validate(r.json)
    ),
    "rules_application": lambda lekto, r: lekto.rules.application(r.segment(2)),
    "rules_update": lambda lekto, r: lekto.rules.update(
        r.segment(2), RulePatch.model_validate(r.json)
    ),
    "templates_preview": lambda lekto, r: lekto.rules.preview_template(
        TemplatePreviewIn.model_validate(r.json)
    ),
    "rules_dates": lambda lekto, _: lekto.rules.dates(),
    "rules_date_sample": lambda lekto, r: lekto.rules.date_sample(
        RuleDateSampleIn.model_validate(r.json)
    ),
    "lenses_export": lambda lekto, r: lekto.lenses.export(r.segment(2)),
    "rules_export": lambda lekto, r: lekto.rules.export(r.segment(2)),
}

EMPTY: dict[str, Call] = {
    "lenses_delete": lambda lekto, r: lekto.lenses.delete(r.segment(2)),
    "rules_delete": lambda lekto, r: lekto.rules.delete(r.segment(2)),
}


async def test_a_rule_of_any_condition_with_a_step_that_ends_it(
    api: Api, lekto: LektoClient
) -> None:
    """A rule's conditions may be any of several, and a step may end it; deleting it answers 204."""
    recorded = api.replay("rules_create_branching")
    rule = await lekto.rules.create(RuleCreate.model_validate(recorded.json))
    assert_sent(api, recorded)
    assert plain(rule) == expected(rule, recorded)
    assert isinstance(rule.conditions, AnyGroupConditionSchemaOutput)
    assert isinstance(rule.actions[0], ConditionStepOut)
    deleted = api.replay("rules_delete_branching")
    await lekto.rules.delete(deleted.segment(2))
    assert_sent(api, deleted)


async def test_a_rule_by_a_date(api: Api, lekto: LektoClient) -> None:
    """A rule may run by a date of the document and notify, resubmit and hide; deleted, 204."""
    recorded = api.replay("rules_create_dated")
    rule = await lekto.rules.create(RuleCreate.model_validate(recorded.json))
    assert_sent(api, recorded)
    assert plain(rule) == expected(rule, recorded)
    assert isinstance(rule, RuleOut)
    assert rule.triggers == ["date"]
    assert rule.date is not None
    assert rule.date.base == "resubmission"
    assert [action.type for action in rule.actions] == ["notify", "set_resubmission", "hide"]
    deleted = api.replay("rules_delete_dated")
    await lekto.rules.delete(deleted.segment(2))
    assert_sent(api, deleted)


async def test_a_rule_applied_asks_a_review_outside_processing(
    api: Api, lekto: LektoClient
) -> None:
    """The document stays green and names the rule that asks; a person confirms the review."""
    recorded = api.replay("rules_create_review")
    rule = await lekto.rules.create(RuleCreate.model_validate(recorded.json))
    assert_sent(api, recorded)
    assert plain(rule) == expected(rule, recorded)
    recorded = api.replay("documents_get_reviewed")
    document = await lekto.documents.get(recorded.segment(2))
    assert_sent(api, recorded)
    assert plain(document) == expected(document, recorded)
    assert isinstance(document, DocumentDetails)
    assert document.lane == "green"
    assert document.reviews is not None
    assert [review.rule_id for review in document.reviews] == [rule.id]
    deleted = api.replay("rules_delete_review")
    await lekto.rules.delete(deleted.segment(2))
    assert_sent(api, deleted)
    recorded = api.replay("documents_confirm_review")
    confirmed = await lekto.documents.confirm(recorded.segment(2))
    assert_sent(api, recorded)
    assert confirmed.id == document.id


async def test_a_lens_of_a_fact(api: Api, lekto: LektoClient) -> None:
    """A lens may filter by a fact, its kind and reference; deleting it answers 204."""
    recorded = api.replay("lenses_create_facts")
    lens = await lekto.lenses.create(LensCreate.model_validate(recorded.json))
    assert_sent(api, recorded)
    assert plain(lens) == expected(lens, recorded)
    assert [fact.kind for fact in lens.filter.facts] == [
        recorded.json["filter"]["facts"][0]["kind"]
    ]
    deleted = api.replay("lenses_delete_facts")
    await lekto.lenses.delete(deleted.segment(2))
    assert_sent(api, deleted)


async def test_inbox_list_follows_the_cursor(api: Api, lekto: LektoClient) -> None:
    """``inbox.list`` yields the entries of every page of a tab."""
    recorded = snapshot("inbox_page")
    api.answer(
        "GET",
        "/inbox",
        json={**recorded.body, "next_cursor": "next"},
        when={"tab": "intervene"},
    )
    api.answer(
        "GET",
        "/inbox",
        json={"items": [], "next_cursor": None},
        when={"tab": "intervene", "cursor": "next"},
    )
    found = [item async for item in lekto.inbox.list(tab="intervene", page_size=5)]
    assert len(found) == len(recorded.body["items"])
    assert [request.url.params.get("cursor") for request in api.requests] == [None, "next"]
    assert all(request.url.params.get("limit") == "5" for request in api.requests)


def known(choice: TypeAliasType) -> list[str]:
    """Return the values a choice of the models knows, in the description's order."""
    values, _ = get_args(choice.__value__)
    literal, _ = get_args(values)
    return list(get_args(literal))


GROUPED = ("inbox_page_grouped", "inbox_page_grouped_next", "inbox_page_grouped_last")


async def test_inbox_list_goes_by_group(api: Api, lekto: LektoClient) -> None:
    """``inbox.list`` follows Lekto's cursors across groups, a yellow document once per question."""
    pages = [snapshot(name) for name in GROUPED]
    for page in pages:
        cursor = page.params.get("cursor")
        api.answer("GET", "/inbox", json=page.body, when={"cursor": cursor} if cursor else {})
    after = pages[-1].body["next_cursor"]
    if after is not None:
        api.answer("GET", "/inbox", json={"items": [], "next_cursor": None}, when={"cursor": after})
    found = [item async for item in lekto.inbox.list(page_size=int(pages[0].params["limit"]))]
    assert [str(item.document.id) for item in found] == [
        item["document"]["id"] for page in pages for item in page.body["items"]
    ]
    order = known(InboxGroup)
    ranks = [order.index(str(item.group)) for item in found]
    assert ranks == sorted(ranks)
    assert pages[0].body["items"][-1]["group"] == "intervene"
    assert {item["group"] for item in pages[1].body["items"]} - {"intervene"}
    yellow = [str(item.group) for item in found if item.document.title == "Muster Review"]
    assert yellow == ["contact", "document_type"]


async def test_a_yellow_document_stands_under_each_question(api: Api, lekto: LektoClient) -> None:
    """A yellow document with two open questions stands in its tab once under each of them."""
    recorded = api.replay("inbox_page_review")
    page = await lekto.inbox.page(tab="review", limit=5)
    assert_sent(api, recorded)
    entries = [item for item in page.items if item.document.title == "Muster Review"]
    assert [item.group for item in entries] == ["contact", "document_type"]
    assert len({item.document.id for item in entries}) == 1
    asked = {check.question for node in entries[0].open for check in node.fields}
    assert {"contact", "document_type"} <= asked


async def test_the_summary_counts_each_question(api: Api, lekto: LektoClient) -> None:
    """The summary counts the groups of what is open, a yellow document once per question."""
    recorded = api.replay("inbox_summary")
    summary = await lekto.inbox.summary()
    assert_sent(api, recorded)
    assert summary.groups["intervene"] == summary.intervene
    assert summary.groups["contact"] >= 1
    assert summary.groups["document_type"] >= 1
    questions = set(known(Question))
    assert sum(count for group, count in summary.groups.items() if group in questions) > (
        summary.review
    )


async def test_done_stands_without_a_group(api: Api, lekto: LektoClient) -> None:
    """What left the inbox stands under done without a group, with how it left."""
    recorded = api.replay("inbox_page_done")
    page = await lekto.inbox.page(tab="done", limit=1)
    assert_sent(api, recorded)
    assert [item.group for item in page.items] == [None]
    assert page.items[0].done is not None
    assert page.next_cursor is not None


async def test_a_cursor_without_its_group_is_refused(api: Api, lekto: LektoClient) -> None:
    """The open inbox refuses a cursor that names no group, such as one of done."""
    recorded = api.replay("inbox_page_cursor_refused")
    assert recorded.params["cursor"] == snapshot("inbox_page_done").body["next_cursor"]
    with pytest.raises(LektoValidationError, match="names no group"):
        await lekto.inbox.page(cursor=recorded.params["cursor"])
    assert_sent(api, recorded)
