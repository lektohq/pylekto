"""Tests of users, spaces, identifiers and the master data against the snapshot."""

import json
from collections.abc import Awaitable, Callable
from datetime import date

import pytest

from pylekto import LektoClient, LektoForbiddenError, LektoServerError, LektoValidationError
from pylekto.models import (
    ContactCreate,
    ContactPatch,
    DateTriggerSchema,
    DocumentTypeCreate,
    DocumentTypeOut,
    DocumentTypePatch,
    FieldAssignmentsIn,
    FieldCreate,
    FieldOut,
    FieldPatch,
    IdentifierAttach,
    KeptForGood,
    MemberIn,
    OpenDecisionsIn,
    ProfilePatch,
    ProposalCreate,
    RefIn,
    SpaceCreate,
    SpacePatch,
    TagCreate,
    TagOut,
    TagPatch,
    UserCreate,
    UserPatch,
)

from .conftest import Api, Snapshot, assert_sent, expected, plain, snapshot

type Call = Callable[[LektoClient, Snapshot], Awaitable[object]]


ANSWERS: dict[str, Call] = {
    "users_list": lambda lekto, _: lekto.users.list(),
    "users_create": lambda lekto, r: lekto.users.create(UserCreate.model_validate(r.json)),
    "users_get": lambda lekto, r: lekto.users.get(r.segment(2)),
    "users_update": lambda lekto, r: lekto.users.update(
        r.segment(2), UserPatch.model_validate(r.json)
    ),
    "users_profile": lambda lekto, r: lekto.users.profile(r.segment(2)),
    "users_update_profile": lambda lekto, r: lekto.users.update_profile(
        r.segment(2), ProfilePatch.model_validate(r.json)
    ),
    "users_removal": lambda lekto, r: lekto.users.removal(r.segment(2)),
    "roles_list": lambda lekto, _: lekto.roles.list(),
    "roles_get": lambda lekto, r: lekto.roles.get(r.segment(2)),
    "spaces_list": lambda lekto, _: lekto.spaces.list(),
    "spaces_intake": lambda lekto, _: lekto.spaces.intake(),
    "spaces_create": lambda lekto, r: lekto.spaces.create(SpaceCreate.model_validate(r.json)),
    "spaces_get": lambda lekto, r: lekto.spaces.get(r.segment(2)),
    "spaces_update": lambda lekto, r: lekto.spaces.update(
        r.segment(2), SpacePatch.model_validate(r.json)
    ),
    "spaces_set_member": lambda lekto, r: lekto.spaces.set_member(
        r.segment(2), r.segment(4), MemberIn.model_validate(r.json)
    ),
    "spaces_remove_member": lambda lekto, r: lekto.spaces.remove_member(r.segment(2), r.segment(4)),
    "contacts_list": lambda lekto, _: lekto.contacts.list(document_counts=True),
    "contacts_create": lambda lekto, r: lekto.contacts.create(ContactCreate.model_validate(r.json)),
    "contacts_get": lambda lekto, r: lekto.contacts.get(r.segment(2)),
    "contacts_update": lambda lekto, r: lekto.contacts.update(
        r.segment(2), ContactPatch.model_validate(r.json)
    ),
    "contacts_attach_identifier": lambda lekto, r: lekto.contacts.attach_identifier(
        r.segment(2), IdentifierAttach.model_validate(r.json)
    ),
    "document_types_list": lambda lekto, _: lekto.document_types.list(document_counts=True),
    "document_types_create": lambda lekto, r: lekto.document_types.create(
        DocumentTypeCreate.model_validate(r.json)
    ),
    "document_types_get": lambda lekto, r: lekto.document_types.get(r.segment(2)),
    "document_types_update": lambda lekto, r: lekto.document_types.update(
        r.segment(2), DocumentTypePatch.model_validate(r.json)
    ),
    "document_types_set_fields": lambda lekto, r: lekto.document_types.set_fields(
        r.segment(2), FieldAssignmentsIn.model_validate(r.json)
    ),
    "tags_list": lambda lekto, _: lekto.tags.list(scope="document"),
    "tags_create": lambda lekto, r: lekto.tags.create(TagCreate.model_validate(r.json)),
    "tags_get": lambda lekto, r: lekto.tags.get(r.segment(2)),
    "tags_update": lambda lekto, r: lekto.tags.update(
        r.segment(2), TagPatch.model_validate(r.json)
    ),
    "tags_create_child": lambda lekto, r: lekto.tags.create(TagCreate.model_validate(r.json)),
    "tags_close": lambda lekto, r: lekto.tags.update(r.segment(2), TagPatch.model_validate(r.json)),
    "tags_get_closed_child": lambda lekto, r: lekto.tags.get(r.segment(2)),
    "tags_reopen": lambda lekto, r: lekto.tags.update(
        r.segment(2), TagPatch.model_validate(r.json)
    ),
    "fields_list": lambda lekto, _: lekto.fields.list(),
    "fields_create": lambda lekto, r: lekto.fields.create(FieldCreate.model_validate(r.json)),
    "fields_get": lambda lekto, r: lekto.fields.get(r.segment(2)),
    "fields_values": lambda lekto, r: lekto.fields.values(r.segment(2)),
    "fields_document_count": lambda lekto, r: lekto.fields.document_count(r.segment(2)),
    "fields_update": lambda lekto, r: lekto.fields.update(
        r.segment(2), FieldPatch.model_validate(r.json)
    ),
    "fields_recompute": lambda lekto, r: lekto.fields.recompute(r.segment(2)),
    "fields_computed": lambda lekto, r: lekto.fields.computed(r.segment(2)),
    "fields_switch_preview": lambda lekto, r: lekto.fields.switch_preview(
        r.segment(2), r.json["template"]
    ),
    "document_types_retention_outlook": lambda lekto, r: lekto.document_types.retention_outlook(
        r.segment(2), DateTriggerSchema.model_validate(r.json["retention"])
    ),
    "tags_retention_outlook": lambda lekto, r: lekto.tags.retention_outlook(
        r.segment(2), DateTriggerSchema.model_validate(r.json["retention"])
    ),
    "open_identifiers_page": lambda lekto, _: lekto.open_identifiers.page(limit=5),
    "open_identifiers_search": lambda lekto, r: lekto.open_identifiers.search_page(
        r.json["q"], limit=5
    ),
    "open_identifiers_summary": lambda lekto, _: lekto.open_identifiers.summary(),
    "open_identifiers_get": lambda lekto, r: lekto.open_identifiers.get(r.kind(3), r.segment(4)),
    "identifiers_ref": lambda lekto, r: lekto.identifiers.ref(RefIn.model_validate(r.json)),
    "identifiers_value": lambda lekto, r: lekto.identifiers.value(r.kind(3), r.segment(4)),
    "identifiers_places": lambda lekto, r: lekto.identifiers.places(r.kind(3), r.segment(4)),
    "open_identifiers_decide": lambda lekto, r: lekto.open_identifiers.decide(
        OpenDecisionsIn.model_validate(r.json)
    ),
    "open_identifiers_confirm_recommended": lambda lekto, _: (
        lekto.open_identifiers.confirm_recommended()
    ),
    "document_types_export": lambda lekto, r: lekto.document_types.export(r.segment(2)),
    "document_types_export_without_fields": lambda lekto, r: lekto.document_types.export(
        r.segment(2), fields=False
    ),
    "fields_export": lambda lekto, r: lekto.fields.export(r.segment(2)),
    "tags_export": lambda lekto, r: lekto.tags.export(r.segment(2)),
    "proposals_create": lambda lekto, r: lekto.proposals.create(
        ProposalCreate.model_validate(r.json)
    ),
    "proposals_list": lambda lekto, _: lekto.proposals.list(),
    "proposals_list_document": lambda lekto, r: lekto.proposals.list(
        document_id=r.params["document_id"], status="open"
    ),
    "proposals_get": lambda lekto, r: lekto.proposals.get(r.segment(2)),
    "proposals_reject": lambda lekto, r: lekto.proposals.reject(r.segment(2), r.json["note"]),
}

EMPTY: dict[str, Call] = {
    "spaces_delete": lambda lekto, r: lekto.spaces.delete(r.segment(2)),
    "contacts_delete_logo": lambda lekto, r: lekto.contacts.delete_logo(r.segment(2)),
    "contacts_delete": lambda lekto, r: lekto.contacts.delete(r.segment(2)),
    "document_types_delete": lambda lekto, r: lekto.document_types.delete(r.segment(2)),
    "tags_delete": lambda lekto, r: lekto.tags.delete(r.segment(2)),
    "fields_delete": lambda lekto, r: lekto.fields.delete(r.segment(2)),
}


async def test_remove_own_membership(api: Api, lekto: LektoClient) -> None:
    """Removing oneself from a space answers 204, without the space."""
    space, user = "0199a3c4-0000-7000-8000-0000000000aa", "0199a3c4-0000-7000-8000-0000000000bb"
    api.answer("DELETE", f"/spaces/{space}/members/{user}", 204)
    assert await lekto.spaces.remove_member(space, user) is None


async def test_profile_needs_a_session_beyond_name_mail_aliases(
    api: Api, lekto: LektoClient
) -> None:
    """A token sets only the display name, the e-mail and the aliases; more is forbidden."""
    recorded = api.replay("users_update_profile_refused")
    with pytest.raises(LektoForbiddenError) as raised:
        await lekto.users.update_profile(
            recorded.segment(2), ProfilePatch(birth_date=date(1990, 5, 4))
        )
    assert_sent(api, recorded)
    assert raised.value.reason is not None
    assert raised.value.reason.code == "session_needed_profile"


async def test_close_a_tag_and_open_it_again(api: Api, lekto: LektoClient) -> None:
    """A closed tag says since when; the tag below counts as closed without a time of its own."""
    recorded = api.replay("tags_close")
    closed = await lekto.tags.update(recorded.segment(2), TagPatch(closed=True))
    assert_sent(api, recorded)
    assert closed.closed
    assert closed.closed_at is not None
    recorded = api.replay("tags_get_closed_child")
    child = await lekto.tags.get(recorded.segment(2))
    assert_sent(api, recorded)
    assert child.parent_id == closed.id
    assert child.closed
    assert child.closed_at is None
    recorded = api.replay("tags_reopen")
    opened = await lekto.tags.update(recorded.segment(2), TagPatch(closed=False))
    assert_sent(api, recorded)
    assert not opened.closed
    assert opened.closed_at is None


async def test_the_list_shows_closed_tags(api: Api, lekto: LektoClient) -> None:
    """The list holds a closed tag with its time and the tag below it, closed through it."""
    recorded = api.replay("tags_list")
    closed = {tag.name: tag for tag in await lekto.tags.list(scope="document") if tag.closed}
    assert_sent(api, recorded)
    assert closed["Muster Season 2025"].closed_at is not None
    assert closed["Muster Receipts 2025"].closed_at is None


async def test_only_a_document_tag_closes(api: Api, lekto: LektoClient) -> None:
    """Only a document tag closes: Lekto refuses to close a topic, with its reason."""
    recorded = api.replay("tags_close_refused")
    with pytest.raises(LektoValidationError) as raised:
        await lekto.tags.update(recorded.segment(2), TagPatch(closed=True))
    assert_sent(api, recorded)
    assert raised.value.reason is not None
    assert raised.value.reason.code == "closed_document_tags_only"


async def test_a_type_keeps_its_documents_for_a_period_a_tag_for_good(
    api: Api, lekto: LektoClient
) -> None:
    """A period counts from a date of the document; kept for good, they never expire."""
    recorded = api.replay("document_types_update_retention")
    document_type = await lekto.document_types.update(
        recorded.segment(2), DocumentTypePatch.model_validate(recorded.json)
    )
    assert_sent(api, recorded)
    assert plain(document_type) == expected(document_type, recorded)
    assert isinstance(document_type, DocumentTypeOut)
    assert isinstance(document_type.retention, DateTriggerSchema)
    recorded = api.replay("tags_update_retention")
    tag = await lekto.tags.update(recorded.segment(2), TagPatch.model_validate(recorded.json))
    assert_sent(api, recorded)
    assert plain(tag) == expected(tag, recorded)
    assert isinstance(tag, TagOut)
    assert tag.retention == KeptForGood(never=True)


@pytest.mark.parametrize(
    ("retention", "sent"),
    [(None, None), (KeptForGood(never=True), {"never": True})],
)
async def test_the_outlook_of_no_period_or_of_one_for_good(
    api: Api, lekto: LektoClient, retention: KeptForGood | None, sent: object
) -> None:
    """No period goes as null, one for good as ``never``; types and tags send them alike."""
    recorded = snapshot("tags_retention_outlook")
    type_id = "0199a3c4-0000-7000-8000-0000000000aa"
    api.answer("POST", recorded.path, json=recorded.body)
    api.answer("POST", f"/document-types/{type_id}/retention-outlook", json=recorded.body)
    outlook = await lekto.tags.retention_outlook(recorded.segment(2), retention)
    assert outlook.documents == recorded.body["documents"]
    await lekto.document_types.retention_outlook(type_id, retention)
    assert [json.loads(request.content) for request in api.requests] == [{"retention": sent}] * 2


async def test_a_field_computed_from_a_template(api: Api, lekto: LektoClient) -> None:
    """A field Lekto computes from a template says so and names it; deleting it answers 204."""
    recorded = api.replay("fields_create_template")
    field = await lekto.fields.create(FieldCreate.model_validate(recorded.json))
    assert_sent(api, recorded)
    assert plain(field) == expected(field, recorded)
    assert isinstance(field, FieldOut)
    assert field.assignment == "template"
    assert field.template == recorded.json["template"]
    deleted = api.replay("fields_delete_template")
    await lekto.fields.delete(deleted.segment(2))
    assert_sent(api, deleted)


async def test_logo_not_fetched(api: Api, lekto: LektoClient) -> None:
    """An installation that fetches no logos answers 503."""
    recorded = api.replay("contacts_fetch_logo")
    with pytest.raises(LektoServerError, match="does not fetch logos"):
        await lekto.contacts.fetch_logo(recorded.segment(2))
    assert_sent(api, recorded)


async def test_logos_not_fetched(api: Api, lekto: LektoClient) -> None:
    """An installation that fetches no logos answers 503 to fetching them all."""
    recorded = api.replay("contacts_fetch_logos")
    with pytest.raises(LektoServerError, match="does not fetch logos"):
        await lekto.contacts.fetch_logos()
    assert_sent(api, recorded)


async def test_fetch_logos(api: Api, lekto: LektoClient) -> None:
    """Fetching the missing logos says how many it queued."""
    api.answer("POST", "/contacts/logos/fetch", 202, json={"queued": 3})
    assert (await lekto.contacts.fetch_logos()).queued == 3


async def test_fetch_logo(api: Api, lekto: LektoClient) -> None:
    """Fetching one logo is queued without an answer."""
    contact = "0199a3c4-0000-7000-8000-0000000000cc"
    api.answer("POST", f"/contacts/{contact}/logo/fetch", 202)
    await lekto.contacts.fetch_logo(contact)
    assert api.requests[-1].url.path == f"/api/v1/contacts/{contact}/logo/fetch"


async def test_upload_logo(api: Api, lekto: LektoClient) -> None:
    """A logo goes as the file of a multipart body; the contact comes back."""
    recorded = api.replay("contacts_upload_logo")
    contact = await lekto.contacts.upload_logo(recorded.segment(2), b"\x89PNG made up", "logo.png")
    assert str(contact.id) == recorded.body["id"]
    assert_sent(api, recorded)
    assert b'name="file"; filename="logo.png"' in api.requests[-1].content


async def test_logo(api: Api, lekto: LektoClient) -> None:
    """A logo downloads as bytes."""
    contact = "0199a3c4-0000-7000-8000-0000000000cc"
    api.answer("GET", f"/contacts/{contact}/logo", content=b"RIFF made up WEBP")
    assert await lekto.contacts.logo(contact) == b"RIFF made up WEBP"


async def test_open_identifiers_list_follows_the_total(api: Api, lekto: LektoClient) -> None:
    """``open_identifiers.list`` reads pages until it has as many identifiers as the total."""
    recorded = snapshot("open_identifiers_page")
    items = recorded.body["items"]
    first_page = {**recorded.body, "items": items[:3], "total": 5}
    last_page = {**recorded.body, "items": items[3:5], "total": 5}
    api.answer("GET", "/identifiers/open", json=first_page, when={"offset": "0"})
    api.answer("GET", "/identifiers/open", json=last_page, when={"offset": "3"})
    found = [item.ref async for item in lekto.open_identifiers.list(kind="iban", page_size=3)]
    assert found == [item["ref"] for item in items[:5]]
    assert all(request.url.params.get("kind") == "iban" for request in api.requests)
    assert all(request.url.params.get("limit") == "3" for request in api.requests)


async def test_open_identifiers_list_ends_on_an_empty_page(api: Api, lekto: LektoClient) -> None:
    """A total that shrank while the pages are read does not loop: an empty page ends the list."""
    recorded = snapshot("open_identifiers_page")
    items = recorded.body["items"]
    api.answer("GET", "/identifiers/open", json=recorded.body, when={"offset": "0"})
    empty = {**recorded.body, "items": []}
    api.answer("GET", "/identifiers/open", json=empty, when={"offset": str(len(items))})
    assert len([item async for item in lekto.open_identifiers.list()]) == len(items)
