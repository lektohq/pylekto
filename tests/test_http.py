"""Tests of the HTTP layer: errors as exceptions, answers as models, pages of items."""

import copy
from dataclasses import dataclass
from datetime import date
from http import HTTPStatus
from typing import TYPE_CHECKING

import httpx2
import pytest
from pydantic import SecretBytes, SecretStr

from pylekto import (
    LektoApiError,
    LektoAuthenticationError,
    LektoClient,
    LektoConflictError,
    LektoConnectionError,
    LektoForbiddenError,
    LektoNotFoundError,
    LektoRateLimitError,
    LektoResponseError,
    LektoServerError,
    LektoTimeoutError,
    LektoValidationError,
    Unknown,
)
from pylekto._http import (
    _ERRORS,
    _reveal,
    api_error,
    body,
    cursor_items,
    offset_items,
    parse,
)
from pylekto.models import (
    DocumentPatch,
    MailboxPatch,
    PresetWebhookSecretOut,
    Problem,
    RuleCreate,
)

from .conftest import (
    DOCUMENT_ID,
    SNAPSHOT,
    TOKEN,
    URL,
    Api,
    Snapshot,
    assert_sent,
    snapshot,
    told,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (400, LektoApiError),
        (401, LektoAuthenticationError),
        (403, LektoForbiddenError),
        (404, LektoNotFoundError),
        (409, LektoConflictError),
        (413, LektoApiError),
        (422, LektoValidationError),
        (429, LektoRateLimitError),
        (500, LektoServerError),
        (502, LektoServerError),
    ],
)
async def test_status_gives_its_error(
    api: Api, lekto: LektoClient, status: int, error: type[LektoApiError]
) -> None:
    """Each error status raises its own exception, with the status and the title."""
    api.answer("GET", "/auth/me", status, json={"title": "Refused", "status": status})
    with pytest.raises(LektoApiError) as raised:
        await lekto.auth.me()
    assert type(raised.value) is error
    assert raised.value.status == status
    assert str(raised.value) == f"{status} Refused"


async def test_problem_details(api: Api, lekto: LektoClient) -> None:
    """The problem details come with the exception: detail, reason and the errors per field."""
    reason = {"code": "input_too_short", "params": {"min": 1}}
    problem = {
        "title": "Unprocessable Content",
        "status": 422,
        "detail": "name: too short",
        "reason": reason,
        "errors": [{"field": "name", "message": "too short", "reason": reason}],
    }
    api.answer("GET", "/auth/me", 422, json=problem)
    with pytest.raises(LektoValidationError) as raised:
        await lekto.auth.me()
    error = raised.value
    assert str(error) == "422 Unprocessable Content: name: too short"
    assert error.reason is not None
    assert error.reason.code == "input_too_short"
    assert [(e.field, e.reason.code) for e in error.errors] == [("name", "input_too_short")]


async def test_conflict_names_the_existing_document(api: Api, lekto: LektoClient) -> None:
    """A duplicate upload names the document it collided with."""
    problem = {"title": "Conflict", "status": 409, "existing_document_id": DOCUMENT_ID}
    api.answer("GET", "/auth/me", 409, json=problem)
    with pytest.raises(LektoConflictError) as raised:
        await lekto.auth.me()
    assert str(raised.value.existing_document_id) == DOCUMENT_ID
    assert raised.value.errors == []


async def test_error_without_problem_details(api: Api, lekto: LektoClient) -> None:
    """An error page of a proxy gives the status and its phrase."""
    api.answer("GET", "/auth/me", 502, content=b"<html>Bad Gateway</html>")
    with pytest.raises(LektoServerError) as raised:
        await lekto.auth.me()
    assert raised.value.problem.title == "Bad Gateway"
    assert raised.value.problem.detail is None
    assert raised.value.reason is None


async def test_error_with_unknown_reason_keeps_it(api: Api, lekto: LektoClient) -> None:
    """Problem details with a reason the models do not know keep it as an ``Unknown``."""
    problem = {
        "title": "Bad Request",
        "status": 400,
        "detail": "something new",
        "reason": {"code": "made_up_code", "params": {}},
    }
    api.answer("GET", "/auth/me", 400, json=problem)
    with pytest.raises(LektoApiError) as raised:
        await lekto.auth.me()
    assert str(raised.value) == "400 Bad Request: something new"
    assert raised.value.reason is not None
    assert raised.value.reason.code == "made_up_code"
    assert isinstance(raised.value.reason.code, Unknown)


async def test_error_with_other_json_keeps_its_text(api: Api, lekto: LektoClient) -> None:
    """JSON that holds no problem details (a proxy's) keeps its title and detail."""
    api.answer("GET", "/auth/me", 502, json={"title": "Muster Gateway", "detail": "no answer"})
    with pytest.raises(LektoServerError) as raised:
        await lekto.auth.me()
    assert str(raised.value) == "502 Muster Gateway: no answer"
    assert raised.value.reason is None


async def test_an_error_page_of_deeply_nested_json_is_a_server_error(
    api: Api, lekto: LektoClient
) -> None:
    """JSON nested deeper than Python reads gives the status alone, as any page without details."""
    api.answer("GET", "/auth/me", 502, content=b"[" * 100_000 + b"]" * 100_000)
    with pytest.raises(LektoServerError) as raised:
        await lekto.auth.me()
    assert str(raised.value) == "502 Bad Gateway"


async def _first_event(lekto: LektoClient) -> object:
    """Return the first event of a stream; Lekto refuses an eleventh before any comes."""
    return await anext(lekto.events.listen())


# Lekto's own error answers, each with the request that brought it and the error it raises.
REFUSED: dict[
    str, tuple[Callable[[LektoClient, Snapshot], Awaitable[object]], type[LektoApiError]]
] = {
    "auth_me_unauthorized": (lambda lekto, _: lekto.auth.me(), LektoAuthenticationError),
    "documents_get_missing": (
        lambda lekto, recorded: lekto.documents.get(recorded.segment(2)),
        LektoNotFoundError,
    ),
    "documents_page_refused": (
        lambda lekto, recorded: lekto.documents.page(limit=recorded.params["limit"]),
        LektoValidationError,
    ),
    "documents_sums_refused": (
        lambda lekto, recorded: lekto.documents.sums(recorded.params["sum_field_id"]),
        LektoValidationError,
    ),
    "documents_upload_duplicate": (
        lambda lekto, _: lekto.documents.upload(b"%PDF-1.4 made up", "documents_upload.pdf"),
        LektoConflictError,
    ),
    "documents_upload_empty": (
        lambda lekto, _: lekto.documents.upload(b"", "documents_upload_empty.pdf"),
        LektoValidationError,
    ),
    "documents_upload_too_large": (
        lambda lekto, _: lekto.documents.upload(
            b"%PDF-1.4 made up", "documents_upload_too_large.pdf"
        ),
        LektoApiError,
    ),
    "documents_upload_unsupported": (
        lambda lekto, _: lekto.documents.upload(b"made up", "documents_upload_unsupported.txt"),
        LektoApiError,
    ),
    "proposals_reject_refused": (
        lambda lekto, recorded: lekto.proposals.reject(recorded.segment(2)),
        LektoConflictError,
    ),
    "events_listen_refused": (lambda lekto, _: _first_event(lekto), LektoRateLimitError),
}


@pytest.mark.parametrize("name", sorted(REFUSED))
async def test_lekto_refuses(api: Api, lekto: LektoClient, name: str) -> None:
    """Each error answer Lekto gave raises its own error, with its status and problem details."""
    recorded = api.replay(name)
    call, error = REFUSED[name]
    with pytest.raises(LektoApiError) as raised:
        await call(lekto, recorded)
    assert_sent(api, recorded)
    assert type(raised.value) is error
    assert raised.value.status == recorded.status
    assert raised.value.problem.detail == recorded.body["detail"]


@pytest.mark.parametrize(
    ("name", "code"),
    [
        ("documents_upload_empty", "file_empty"),
        ("documents_upload_too_large", "upload_too_large"),
        ("documents_upload_unsupported", "file_type_unsupported"),
    ],
)
async def test_a_refused_file_says_why(api: Api, lekto: LektoClient, name: str, code: str) -> None:
    """Lekto refuses an empty file, one over its limit and one of another type with a reason."""
    recorded = api.replay(name)
    with pytest.raises(LektoApiError) as raised:
        await REFUSED[name][0](lekto, recorded)
    assert_sent(api, recorded)
    assert raised.value.reason is not None
    assert raised.value.reason.code == code


async def test_a_refused_value_is_named(api: Api, lekto: LektoClient) -> None:
    """Lekto names each value it refused, with the reason and its parameters."""
    recorded = api.replay("documents_page_refused")
    with pytest.raises(LektoValidationError) as raised:
        await lekto.documents.page(limit=recorded.params["limit"])
    assert_sent(api, recorded)
    assert [error.field for error in raised.value.errors] == ["limit"]
    assert raised.value.errors[0].reason is not None
    assert raised.value.errors[0].reason.code == "input_too_large"


async def test_a_duplicate_names_the_document_it_collides_with(
    api: Api, lekto: LektoClient
) -> None:
    """The same file again names the document Lekto took first."""
    recorded = api.replay("documents_upload_duplicate")
    with pytest.raises(LektoConflictError) as raised:
        await lekto.documents.upload(b"%PDF-1.4 made up", "documents_upload.pdf")
    assert_sent(api, recorded)
    first = snapshot("documents_upload").body["id"]
    assert str(raised.value.existing_document_id) == first


async def test_too_many_streams_say_how_long_to_wait(api: Api, lekto: LektoClient) -> None:
    """An eleventh stream is refused with the seconds Lekto's ``Retry-After`` names."""
    recorded = api.replay("events_listen_refused")
    with pytest.raises(LektoRateLimitError) as raised:
        await _first_event(lekto)
    assert_sent(api, recorded)
    assert recorded.headers is not None
    assert raised.value.retry_after == float(recorded.headers["Retry-After"])


def test_every_error_is_recorded() -> None:
    """Each error of a status has an answer Lekto gave in the snapshot of the newest API."""
    raised = {
        type(api_error(httpx2.Response(found.status, json=found.body, headers=found.headers)))
        for found in (snapshot(path.stem) for path in SNAPSHOT.glob("*.json"))
        if found.status >= HTTPStatus.BAD_REQUEST
    }
    assert {*_ERRORS.values(), LektoRateLimitError} <= raised


@pytest.mark.parametrize(
    ("header", "seconds"),
    [
        ("7", 7.0),
        ("0.5", 0.5),
        ("-3", 0.0),
        ("Wed, 21 Oct 2026 07:28:00 GMT", None),
        ("inf", None),
        ("-inf", None),
        ("1e999", None),
        ("nan", None),
        (None, None),
    ],
)
async def test_rate_limit_says_how_long_to_wait(
    api: Api, lekto: LektoClient, header: str | None, seconds: float | None
) -> None:
    """``Retry-After`` in seconds becomes ``retry_after``; any other form, or no end, is None."""
    headers = {} if header is None else {"Retry-After": header}
    api.answer("GET", "/auth/me", 429, json={"title": "Too Many", "status": 429}, headers=headers)
    with pytest.raises(LektoRateLimitError) as raised:
        await lekto.auth.me()
    assert raised.value.retry_after == seconds


@pytest.mark.parametrize(
    "make",
    [
        lambda: LektoApiError(Problem(title="Refused", status=400, detail="No")),
        lambda: LektoConflictError(Problem(title="Conflict", status=409)),
        lambda: LektoRateLimitError(Problem(title="Too Many Requests", status=429), 7.0),
    ],
    ids=["api", "conflict", "rate limit"],
)
def test_an_error_survives_a_copy(make: Callable[[], LektoApiError]) -> None:
    """A refusal copies (pickling goes the same way) with its problem details and its notes."""
    # The error is built in the test, not in the parameters.
    error = make()
    error.add_note("made up")
    for other in (copy.copy(error), copy.deepcopy(error)):
        assert other.__notes__ == ["made up"]
        assert type(other) is type(error)
        assert str(other) == str(error)
        assert other.problem == error.problem
        assert vars(other) == vars(error)


@pytest.mark.parametrize(
    ("failure", "error"),
    [
        (httpx2.ConnectError("refused"), LektoConnectionError),
        (httpx2.ReadTimeout("slow"), LektoTimeoutError),
    ],
)
async def test_transport_failure(
    api: Api, lekto: LektoClient, failure: Exception, error: type[LektoConnectionError]
) -> None:
    """A connection that fails or times out raises a connection error, with the cause."""
    api.answer("GET", "/auth/me", error=failure)
    with pytest.raises(LektoConnectionError) as raised:
        await lekto.auth.me()
    assert type(raised.value) is error
    assert raised.value.__cause__ is failure


@pytest.mark.parametrize(
    "url",
    [
        "https://lekto.example.com:8O80",
        "https://[::1",
        "https://lekto.example.com/\x00",
        "https://" + "a" * 70000 + ".example.com",
    ],
)
async def test_an_address_that_is_no_url(url: str) -> None:
    """An address httpx2 cannot parse raises a connection error that does not repeat it."""
    http = httpx2.AsyncClient(transport=httpx2.MockTransport(lambda _: httpx2.Response(200)))
    lekto = LektoClient(url, TOKEN, client=http)
    with pytest.raises(LektoConnectionError, match=r"address is no URL") as raised:
        await lekto.connect()
    assert type(raised.value) is LektoConnectionError
    assert isinstance(raised.value.__cause__, httpx2.InvalidURL)
    assert url not in str(raised.value)


async def test_connection_that_is_refused_says_so(api: Api, lekto: LektoClient) -> None:
    """A connection that fails is "not reachable", with the kind of failure and no address."""
    api.answer("GET", "/auth/me", error=httpx2.ConnectError("refused"))
    with pytest.raises(LektoConnectionError, match=r"^Lekto is not reachable: ConnectError$"):
        await lekto.auth.me()


async def test_answer_that_cannot_be_decoded(api: Api, lekto: LektoClient) -> None:
    """A body that does not match its ``Content-Encoding`` raises a connection error."""
    api.answer("GET", "/auth/me", content=b"no gzip", headers={"Content-Encoding": "gzip"})
    with pytest.raises(
        LektoConnectionError, match=r"GET /api/v1/auth/me could not be read"
    ) as raised:
        await lekto.auth.me()
    assert type(raised.value) is LektoConnectionError
    assert isinstance(raised.value.__cause__, httpx2.DecodingError)


async def test_redirects_in_a_circle(api: Api) -> None:
    """A client passed in that follows redirects raises a connection error on a loop of them."""
    api.answer("GET", "/auth/me", 302, headers={"Location": f"{URL}/api/v1/auth/me"})
    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(api), follow_redirects=True
    ) as http:
        lekto = LektoClient(URL, TOKEN, client=http)
        with pytest.raises(LektoConnectionError, match=r"could not be read") as raised:
            await lekto.auth.me()
    assert type(raised.value) is LektoConnectionError
    assert isinstance(raised.value.__cause__, httpx2.TooManyRedirects)


REDIRECTS = [301, 302, 307, 308]


@pytest.mark.parametrize("status", REDIRECTS)
async def test_a_redirected_call_raises(api: Api, lekto: LektoClient, status: int) -> None:
    """A redirect is not followed and no answer to read."""
    api.answer("GET", "/auth/me", status, headers={"Location": "https://elsewhere.example.com/x"})
    with pytest.raises(LektoResponseError, match=r"GET /api/v1/auth/me is a redirect to https"):
        await lekto.auth.me()


@pytest.mark.parametrize("status", REDIRECTS)
async def test_a_redirected_call_without_a_body_raises(
    api: Api, lekto: LektoClient, status: int
) -> None:
    """A delete that was redirected did not happen."""
    api.answer("DELETE", f"/documents/{DOCUMENT_ID}", status, headers={"Location": "/login"})
    with pytest.raises(LektoResponseError, match=r"DELETE .* is a redirect to /login$"):
        await lekto.documents.delete(DOCUMENT_ID)


@pytest.mark.parametrize("status", REDIRECTS)
async def test_a_redirected_download_is_no_file(api: Api, lekto: LektoClient, status: int) -> None:
    """The body of a redirect is not the file."""
    api.answer("GET", f"/documents/{DOCUMENT_ID}/original", status, content=b"Moved")
    with pytest.raises(LektoResponseError, match=r"original is a redirect$"):
        await lekto.documents.original(DOCUMENT_ID)


async def test_a_redirect_names_its_target_without_query_fragment_or_login(
    api: Api, lekto: LektoClient
) -> None:
    """The target may carry credentials in its query, fragment or login: none is named."""
    target = "https://jane:secret@elsewhere.example.com/login?token=12345#frag"
    api.answer("GET", "/auth/me", 302, headers={"Location": target})
    with pytest.raises(LektoResponseError) as raised:
        await lekto.auth.me()
    assert str(raised.value).endswith("is a redirect to https://elsewhere.example.com/login")


async def test_a_redirect_without_a_readable_target(api: Api, lekto: LektoClient) -> None:
    """A missing or unreadable ``Location`` leaves the target out."""
    api.answer("GET", "/auth/me", 302, headers={"Location": "http://exa[mple.com/"})
    with pytest.raises(LektoResponseError, match=r"is a redirect$"):
        await lekto.auth.me()


@pytest.mark.parametrize(
    ("value", "sent"),
    [
        ("a?b=c#d", "a%3Fb%3Dc%23d"),
        ("a%2Fb", "a%252Fb"),
        ("ä b", "%C3%A4%20b"),
        (DOCUMENT_ID, DOCUMENT_ID),
    ],
)
async def test_a_path_value_stays_in_its_segment(
    api: Api, lekto: LektoClient, value: str, sent: str
) -> None:
    """A value put in a path is percent-encoded, so it reaches no other operation."""
    api.answer("DELETE", f"/documents/{value}", 204)
    await lekto.documents.delete(value)
    assert api.requests[-1].url.raw_path == f"/api/v1/documents/{sent}".encode()


@pytest.mark.parametrize("value", ["", ".", "..", "../users", "a/b", "a\\b"])
async def test_a_path_value_that_is_none(api: Api, lekto: LektoClient, value: str) -> None:
    """An empty value, one that leads up and one with a slash are refused before a request."""
    with pytest.raises(ValueError, match="no path value"):
        await lekto.documents.get(value)
    assert api.requests == []


async def test_answer_the_models_do_not_describe(api: Api, lekto: LektoClient) -> None:
    """An answer that does not fit the model raises a response error."""
    api.answer("GET", "/auth/me", json={"user": None})
    with pytest.raises(LektoResponseError, match=r"GET /api/v1/auth/me does not fit"):
        await lekto.auth.me()


def test_an_answer_that_does_not_fit_shows_no_secret() -> None:
    """The cause names the field and the error, not the end of the signing secret pydantic shows."""
    secret = "whsec_TWFkZSB1cCBmb3IgYSByZXZpZXchIDEyMzQ1"
    request = httpx2.Request("POST", f"{URL}/api/v1/made-up")
    response = httpx2.Response(201, json={"secret": secret}, request=request)
    with pytest.raises(
        LektoResponseError,
        match=r"^Lekto's answer to POST /api/v1/made-up is no PresetWebhookSecretOut$",
    ) as raised:
        parse(response, PresetWebhookSecretOut)
    assert secret[-16:] not in told(raised.value)
    assert "ValidationError" not in told(raised.value)
    assert str(raised.value.__cause__) == "name: missing"


async def test_an_answer_in_the_shape_of_an_api_shows_no_title(
    api: Api, lekto: LektoClient
) -> None:
    """An answer read through its union (``call_as``) names what does not fit, not the title."""
    title = "Kündigung Muster Versicherung 12345"
    document = snapshot("documents_get").body
    answer = {key: value for key, value in document.items() if key not in {"lane", "title"}}
    api.answer("POST", f"/documents/{DOCUMENT_ID}/confirm", json=answer | {"title": title})
    with pytest.raises(LektoResponseError, match=r"/confirm does not fit$") as raised:
        await lekto.documents.confirm(DOCUMENT_ID)
    assert title[-16:] not in told(raised.value)
    assert "ValidationError" not in told(raised.value)
    assert "DocumentDetails.lane: missing" in str(raised.value.__cause__)


async def test_an_error_status_whose_body_does_not_fit_shows_none_of_it(
    api: Api, lekto: LektoClient
) -> None:
    """An accepted error status with a body no model reads is the API's error, with no body."""
    api.answer("GET", "/health", 503, json={"page": "Muster Proxy 12345"})
    with pytest.raises(LektoServerError, match=r"^503 Service Unavailable$") as raised:
        await lekto.health.get()
    assert "Muster Proxy" not in told(raised.value)
    assert "ValidationError" not in told(raised.value)


# A list that does not end is cut off after this many requests.
FETCH_LIMIT = 20


@dataclass
class CursorPage:
    """A page of a list with a cursor."""

    items: list[int]
    next_cursor: str | None


@dataclass
class OffsetPage:
    """A page of a list with an offset."""

    items: list[int]
    next_offset: int | None


async def test_cursor_items() -> None:
    """Every item of every page, the cursor of each page handed to the next request."""
    pages = {None: CursorPage([1, 2], "b"), "b": CursorPage([3], "c"), "c": CursorPage([], None)}
    asked: list[str | None] = []

    async def fetch(cursor: str | None) -> CursorPage:
        asked.append(cursor)
        return pages[cursor]

    assert [item async for item in cursor_items(fetch)] == [1, 2, 3]
    assert asked == [None, "b", "c"]


async def test_offset_items() -> None:
    """Every item of every page, from offset 0 to where the last page ends."""
    pages = {0: OffsetPage([1, 2], 2), 2: OffsetPage([3], None)}
    asked: list[int] = []

    async def fetch(offset: int) -> OffsetPage:
        asked.append(offset)
        return pages[offset]

    assert [item async for item in offset_items(fetch)] == [1, 2, 3]
    assert asked == [0, 2]


async def test_a_cursor_that_stays_ends_the_list() -> None:
    """A page that names its own cursor as the next one would be asked for for ever."""
    fetched: list[str | None] = []

    async def fetch(cursor: str | None) -> CursorPage:
        fetched.append(cursor)
        if len(fetched) > FETCH_LIMIT:
            pytest.fail(f"{len(fetched)} requests, cursors {fetched[:4]} ..., and still going")
        return CursorPage([1, 2], "same")

    with pytest.raises(LektoResponseError, match=r"does not move on"):
        [item async for item in cursor_items(fetch)]
    assert fetched == [None, "same"]


async def test_a_cursor_that_comes_back_ends_the_list() -> None:
    """Pages that point at each other (a, b, a, ...) end the list as a cursor that stays does."""
    fetched: list[str | None] = []

    async def fetch(cursor: str | None) -> CursorPage:
        fetched.append(cursor)
        if len(fetched) > FETCH_LIMIT:
            pytest.fail(f"{len(fetched)} requests, cursors {fetched[:6]} ..., and still going")
        return CursorPage([1], "b" if cursor == "a" else "a")

    with pytest.raises(LektoResponseError, match=r"does not move on"):
        [item async for item in cursor_items(fetch)]
    assert fetched == [None, "a", "b"]


@pytest.mark.parametrize(
    ("following", "asked"),
    [({0: 0}, [0]), ({0: 2, 2: 2}, [0, 2]), ({0: 2, 2: 1, 1: 2}, [0, 2])],
    ids=["the same at once", "the same later", "back to an earlier one"],
)
async def test_an_offset_that_does_not_advance_ends_the_list(
    following: dict[int, int], asked: list[int]
) -> None:
    """A ``next_offset`` no larger than the offset asked for ends the list as well."""
    fetched: list[int] = []

    async def fetch(offset: int) -> OffsetPage:
        fetched.append(offset)
        if len(fetched) > FETCH_LIMIT:
            pytest.fail(f"{len(fetched)} requests, offsets {fetched[:4]} ..., and still going")
        return OffsetPage([1], following[offset])

    with pytest.raises(LektoResponseError, match=r"does not move on"):
        [item async for item in offset_items(fetch)]
    assert fetched == asked


def test_body_sends_secrets_and_only_what_was_set() -> None:
    """A body holds the values set, secrets as they are, ids and dates as JSON."""
    mailbox = MailboxPatch(password=SecretStr("made-up-password"), interval_minutes=60)
    assert body(mailbox) == {"password": "made-up-password", "interval_minutes": 60}
    patch = DocumentPatch(contact_id=None, document_date=date(2026, 10, 1))
    assert body(patch) == {"contact_id": None, "document_date": "2026-10-01"}
    assert _reveal([SecretBytes(b"made up")]) == [b"made up"]


def test_body_sends_a_field_by_its_alias() -> None:
    """A condition with ``not`` goes as ``not``, the name Lekto reads, not as ``not_``."""
    rule = snapshot("rules_create").json
    rule["conditions"] = rule["conditions"] | {"not": True}
    sent = body(RuleCreate.model_validate(rule))
    assert sent["conditions"]["not"] is True
    assert "not_" not in sent["conditions"]
