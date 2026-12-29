"""Tests that the types written by hand match the OpenAPI description."""

import typing
from annotationlib import Format, get_annotations
from typing import Any, ForwardRef, Literal, get_args, get_origin, get_type_hints

from pylekto import models
from pylekto.resources.documents import DocumentsResource
from pylekto.resources.operations import AutomationResource
from pylekto.types import (
    AutomationFilter,
    BulkFilter,
    DeliveryFilter,
    DocumentCounts,
    DocumentFilter,
    EditPart,
    InboxFilter,
    JobFilter,
    ListedFilter,
    MailFilter,
    OpenIdentifierFilter,
    PagePick,
    SearchFilter,
)

from .conftest import API, DESCRIPTION

PATHS = DESCRIPTION["paths"]


def query_names(path: str, method: str = "get") -> set[str]:
    """Return the names of the query parameters of an operation."""
    parameters = PATHS[API + path][method]["parameters"]
    return {parameter["name"] for parameter in parameters if parameter["in"] == "query"}


def test_each_document_filter_is_the_filter_of_its_operations() -> None:
    """Stream, search, bulk and the lists each take their filter: each holds the one before."""
    keys = set(get_type_hints(DocumentFilter))
    assert keys == query_names("/documents/stream")
    search = set(get_type_hints(SearchFilter))
    assert search == keys
    assert search == query_names("/documents/search", "post") - {
        "limit",
        "offset",
        "semantic_ratio",
        "sort",
    }
    listed = set(get_type_hints(ListedFilter))
    assert listed - search == {"ids"}
    assert listed == query_names("/documents/count")
    assert listed == query_names("/documents/facets")
    assert query_names("/documents/sums") - listed == {"sum_field_id"}
    assert query_names("/documents/order") - listed == {"sort", "sort_field_id"}
    assert query_names("/documents") - listed == {
        "cursor",
        "offset",
        "limit",
        "sort",
        "sort_field_id",
    }
    bulk = set(get_type_hints(BulkFilter))
    assert bulk - listed == {"inbox_tab"}
    assert bulk == query_names("/documents/bulk", "post")


def test_each_filter_is_the_one_of_its_lists() -> None:
    """A filter holds what the query of its operations takes besides the place in the list."""
    place = {"cursor", "offset", "limit"}
    for filters, path, method in [
        (InboxFilter, "/inbox", "get"),
        (OpenIdentifierFilter, "/identifiers/open", "get"),
        (OpenIdentifierFilter, "/identifiers/open/search", "post"),
        (JobFilter, "/jobs", "get"),
        (MailFilter, "/mailboxes/{id}/mails", "get"),
        (DeliveryFilter, "/webhooks/{id}/deliveries", "get"),
        (AutomationFilter, "/automation", "get"),
        (AutomationFilter, "/automation/signals", "get"),
        (DocumentCounts, "/contacts", "get"),
        (DocumentCounts, "/document-types", "get"),
        (DocumentCounts, "/fields", "get"),
    ]:
        assert set(get_type_hints(filters)) == query_names(path, method) - place, path
    assert set(get_type_hints(DocumentCounts)) == query_names("/tags") - {"scope"}


def test_edit_parts_are_the_ones_of_the_form() -> None:
    """``EditPart`` and ``PagePick`` hold the keys of the parts of a page edit."""
    form = PATHS[API + "/documents/{id}/edit"]["post"]["requestBody"]["content"]
    part = form["multipart/form-data"]["schema"]["properties"]["parts"]["contentSchema"]["items"]
    assert set(get_type_hints(EditPart)) == set(part["properties"])
    assert set(get_type_hints(PagePick)) == set(part["properties"]["pages"]["items"]["properties"])


def literals(hint: Any) -> tuple[Any, ...]:
    """Return the values of the one ``Literal`` a hint holds, other members of a union aside."""
    found = (
        [hint]
        if get_origin(hint) is Literal
        else [a for a in get_args(hint) if get_origin(a) is Literal]
    )
    assert len(found) == 1, hint
    return get_args(found[0])


def method_hint(method: Any, name: str) -> Any:
    """Return the hint of an argument, whose types the resource imports for type checkers only."""
    hint = get_annotations(method, format=Format.FORWARDREF)[name]
    if isinstance(hint, ForwardRef):
        return hint.evaluate(globals={**vars(models), "typing": typing})
    return hint


def test_the_choices_written_by_hand_are_the_described_ones() -> None:
    """A page's rotation, the measure of the holders and the intake channel of an upload."""
    form = PATHS[API + "/documents/{id}/edit"]["post"]["requestBody"]["content"]
    part = form["multipart/form-data"]["schema"]["properties"]["parts"]["contentSchema"]["items"]
    rotate = part["properties"]["pages"]["items"]["properties"]["rotate"]["enum"]
    assert literals(get_type_hints(PagePick)["rotate"]) == tuple(rotate)

    parameters = PATHS[API + "/automation/holders/cases"]["get"]["parameters"]
    measure = next(p for p in parameters if p["name"] == "measure")["schema"]["anyOf"]
    constants = [option["const"] for option in measure if "const" in option]
    assert literals(method_hint(AutomationResource.holder_cases, "measure")) == tuple(constants)

    upload = PATHS[API + "/documents"]["post"]["requestBody"]["content"]["multipart/form-data"]
    channel = upload["schema"]["properties"]["channel"]["enum"]
    assert literals(method_hint(DocumentsResource.upload, "channel")) == tuple(channel)
