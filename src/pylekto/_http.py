"""Requests to Lekto's REST API: the token, problem details as exceptions, pages of items."""

import codecs
import json
import re
from collections.abc import (
    AsyncGenerator,
    AsyncIterator,
    Awaitable,
    Callable,
    Collection,
    Mapping,
    Sequence,
)
from contextlib import asynccontextmanager
from datetime import date
from http import HTTPStatus
from math import isfinite
from string.templatelib import Template
from typing import IO, Any, ClassVar, Protocol, TypedDict, Unpack
from urllib.parse import quote, urlsplit, urlunsplit
from uuid import UUID

import httpx2
from pydantic import BaseModel, SecretBytes, SecretStr, TypeAdapter, ValidationError

from pylekto._apis import VARIANTS
from pylekto._sse import LineTooLongError, text_lines
from pylekto._versions import API_PATH, Answer, read_as, refuse_unless_taken
from pylekto.exceptions import (
    LektoApiError,
    LektoAuthenticationError,
    LektoConflictError,
    LektoConnectionError,
    LektoForbiddenError,
    LektoNotFoundError,
    LektoRateLimitError,
    LektoResponseError,
    LektoServerError,
    LektoTimeoutError,
    LektoValidationError,
)
from pylekto.models import Problem

# Only for the clients pylekto makes itself; a client passed in keeps its own settings.
TIMEOUT = httpx2.Timeout(30.0, connect=10.0)
# Also on a client passed in: twice the 15 s after which Lekto sends a comment (": ping").
STREAM = httpx2.Timeout(None, connect=10.0, read=30.0)
# Writes ids, dates and the like as JSON (for request bodies).
_JSON: TypeAdapter[Any] = TypeAdapter(Any)
# Lekto recognises a file by its content, not by the type a client names.
FILE_TYPE = "application/octet-stream"
# The longest open line, and the most data of one event, in decoded characters (>= 1 byte each).
STREAM_LIMIT = 1024 * 1024
EVENT_STREAM = "text/event-stream"

_TOKEN = re.compile(r"[!-~]+")

# A path below ``/api/v1``: a template (``t"/documents/{document_id}"``) wherever it holds values.
type Path = str | Template
type Params = Mapping[str, str | Sequence[str]]
type Upload = bytes | IO[bytes]
# A multipart part: a file (name, content, type) or a form field (None, its text).
type Part = tuple[str, Upload, str] | tuple[None, str]
type Files = Sequence[tuple[str, Part]]


def file_part(file: Upload, filename: str, field: str = "file") -> tuple[str, Part]:
    """Return a file as a part of a multipart body, under the name of its form field."""
    return field, (filename, file, FILE_TYPE)


_ERRORS: dict[int, type[LektoApiError]] = {
    HTTPStatus.UNAUTHORIZED: LektoAuthenticationError,
    HTTPStatus.FORBIDDEN: LektoForbiddenError,
    HTTPStatus.NOT_FOUND: LektoNotFoundError,
    HTTPStatus.CONFLICT: LektoConflictError,
    HTTPStatus.UNPROCESSABLE_ENTITY: LektoValidationError,
}


class Send(TypedDict, total=False):
    """What a request carries besides method and path.

    ``files`` makes a ``multipart/form-data`` body; form fields go in it as ``(None, text)``,
    because Lekto reads them only there.
    """

    params: Params
    json: Any
    files: Files
    accept: Collection[int]


class Http:
    """Sends requests to one Lekto instance with its API token.

    The httpx2 client may be shared with the rest of an application: the base URL and the token go
    with each request, the client's own settings stay as they are.
    """

    def __init__(self, url: str, token: str, client: httpx2.AsyncClient) -> None:
        """Remember where the API lies, the token and the client that sends the requests."""
        self._api = url.rstrip("/") + API_PATH
        self._headers = {"Authorization": f"Bearer {token}"}
        self._client = client
        # The version of the API Lekto speaks, once connecting read it: answers are read in its
        # shapes (``_versions``); before, and for a Lekto that names none, in the newest.
        self.api: str | None = None
        # The version of that Lekto, for the message of a request it does not take yet.
        self.lekto: str | None = None

    async def request(self, method: str, path: Path, **send: Unpack[Send]) -> httpx2.Response:
        """Send a request below ``/api/v1``; an error status raises, unless it is in ``accept``.

        A request the Lekto connected to does not take yet raises :class:`LektoUnsupportedError`
        before it is sent.
        """
        refuse_unless_taken(method, path, _sent(send), self.api, self.lekto)
        url = self._api + address(path)
        return await exchange(self._client, method, url, self._headers, **send)

    async def get[M: BaseModel](self, path: Path, model: type[M], **send: Unpack[Send]) -> M:
        """GET a JSON answer as a model."""
        return await self.call("GET", path, model, **send)

    async def call[M: BaseModel](
        self, method: str, path: Path, model: type[M], **send: Unpack[Send]
    ) -> M:
        """Send a request and read its JSON answer as a model."""
        return parse(await self.request(method, path, **send), model)

    async def call_as[T](
        self, method: str, path: Path, answer: Answer[T], **send: Unpack[Send]
    ) -> T:
        """Send a request and read its JSON answer as a type that is no model: a list, a union."""
        return parse_as(await self.request(method, path, **send), answer, self.api)

    async def call_empty(self, method: str, path: Path, **send: Unpack[Send]) -> None:
        """Send a request whose answer has no body (204, or 202 without one)."""
        await self.request(method, path, **send)

    async def download(self, path: Path) -> bytes:
        """GET the bytes of a file."""
        return (await self.request("GET", path)).content

    async def lines(self, path: Path, *, params: Params | None = None) -> AsyncGenerator[str]:
        """GET an event stream and yield its lines as they come, until Lekto ends it.

        Lekto may send no event for long but keeps the stream alive with comments: after 30 s
        without a byte it raises :class:`LektoTimeoutError`. An answer that is no event stream,
        such as the page of a proxy, raises :class:`LektoResponseError`; so does a line that grows
        past :data:`STREAM_LIMIT` characters.
        """
        refuse_unless_taken("GET", path, _sent({"params": params or {}}), self.api, self.lekto)
        target = address(path)
        try:
            async with self._client.stream(
                "GET", self._api + target, params=params, headers=self._headers, timeout=STREAM
            ) as response:
                if response.is_error:
                    await response.aread()
                    raise api_error(response)
                if not _is_event_stream(response):
                    text = f"Lekto's answer to GET {target} is no event stream"
                    raise LektoResponseError(text)
                async for line in text_lines(_utf_8(response.aiter_bytes()), limit=STREAM_LIMIT):
                    yield line
        except LineTooLongError as error:
            text = (
                f"A line of Lekto's answer to GET {target} is longer than {STREAM_LIMIT} characters"
            )
            raise LektoResponseError(text) from error
        except httpx2.InvalidURL as error:
            raise _no_url(error) from error
        except httpx2.RequestError as error:
            raise _request_error(error, "GET", target) from error


async def _utf_8(chunks: AsyncIterator[bytes]) -> AsyncIterator[str]:
    """Decode a stream as the HTML standard says: UTF-8, one leading BOM stripped.

    httpx2 would follow the ``charset`` of the header, which a proxy may change.
    """
    decoder = codecs.getincrementaldecoder("utf-8-sig")(errors="replace")
    async for chunk in chunks:
        yield decoder.decode(chunk)
    yield decoder.decode(b"", final=True)


def _sent(send: Send) -> set[str]:
    """Return what a request carries, as ``_apis.SENT`` names it: ``?name``, body fields."""
    names = {f"?{name}" for name in send.get("params", {})}
    content = send.get("json")
    if isinstance(content, dict):
        names |= set(content)
    names |= {name for name, _ in send.get("files", ())}
    return names


async def exchange(
    client: httpx2.AsyncClient,
    method: str,
    url: str,
    headers: Mapping[str, str],
    **send: Unpack[Send],
) -> httpx2.Response:
    """Send a request to Lekto; a failed connection, redirect or error status raises a LektoError.

    A redirect is never followed (the token would go to another host) and is no answer:
    :class:`LektoResponseError`.
    """
    try:
        response = await client.request(
            method,
            url,
            params=send.get("params"),
            json=send.get("json"),
            files=send.get("files"),
            headers=headers,
        )
    except httpx2.InvalidURL as error:
        raise _no_url(error) from error
    except httpx2.RequestError as error:
        raise _request_error(error, method, httpx2.URL(url).path) from error
    if response.status_code in send.get("accept", ()):
        return response
    if HTTPStatus.MULTIPLE_CHOICES <= response.status_code < HTTPStatus.BAD_REQUEST:
        raise _redirect_error(response, method, httpx2.URL(url).path)
    if response.is_error:
        raise api_error(response)
    return response


def _redirect_error(response: httpx2.Response, method: str, path: str) -> LektoResponseError:
    """Return the exception for a redirect, naming its target without query, fragment or login."""
    try:
        parts = urlsplit(response.headers.get("Location", ""))
    except ValueError:
        parts = urlsplit("")
    shown = urlunsplit((parts.scheme, parts.netloc.rpartition("@")[2], parts.path, "", ""))
    where = f" to {shown}" if shown else ""
    return LektoResponseError(f"Lekto's answer to {method} {path} is a redirect{where}")


def _is_event_stream(response: httpx2.Response) -> bool:
    """Tell a stream as the HTML standard does: a 200 of the type ``text/event-stream``."""
    media_type = response.headers.get("Content-Type", "").partition(";")[0].strip().lower()
    return response.status_code == HTTPStatus.OK and media_type == EVENT_STREAM


def _no_url(error: httpx2.InvalidURL) -> LektoConnectionError:
    """Return the exception for an address httpx2 cannot parse; it may carry credentials."""
    return LektoConnectionError(f"Lekto's address is no URL: {type(error).__name__}")


def _request_error(error: httpx2.RequestError, method: str, path: str) -> LektoConnectionError:
    """Return the exception for a request that failed in httpx2.

    A body it cannot decode, or a loop of redirects, is no ``TransportError`` but fails it too.
    """
    if isinstance(error, httpx2.TimeoutException):
        return LektoTimeoutError(f"Lekto did not answer {method} {path} in time")
    if isinstance(error, httpx2.TransportError):
        return LektoConnectionError(f"Lekto is not reachable: {type(error).__name__}")
    return LektoConnectionError(
        f"Lekto's answer to {method} {path} could not be read: {type(error).__name__}"
    )


def new_client() -> httpx2.AsyncClient:
    """Make the httpx2 client pylekto sends with where none is passed in."""
    return httpx2.AsyncClient(timeout=TIMEOUT)


@asynccontextmanager
async def http_client(client: httpx2.AsyncClient | None) -> AsyncIterator[httpx2.AsyncClient]:
    """Yield the client given, or one made for the moment and closed afterwards."""
    if client is not None:
        yield client
        return
    own = new_client()
    try:
        yield own
    finally:
        await own.aclose()


def address(path: Path) -> str:
    """Write a path with each value of its template as one segment, percent-encoded.

    A value never leaves its segment: an id with ``?`` in it would add a query, one with ``/``
    reach another operation.
    """
    if isinstance(path, str):
        return path
    return "".join(part if isinstance(part, str) else _segment(part.value) for part in path)


def _segment(value: object) -> str:
    """Encode one path value, or refuse one that no encoding keeps in its segment.

    An empty one names another operation; httpx2 resolves ``.`` and ``..``; Lekto's server
    decodes ``%2F`` before it finds the operation, and a proxy may read a backslash as ``/``.
    """
    text = str(value)
    if text in {"", ".", ".."} or "/" in text or "\\" in text:
        message = f"no path value: {text!r}"
        raise ValueError(message)
    return quote(text, safe="")


class _Typed(Protocol):
    """What a ``TypedDict`` class knows of its keys, inherited ones included."""

    __required_keys__: ClassVar[frozenset[str]]
    __optional_keys__: ClassVar[frozenset[str]]


def refuse_unknown(filters: Mapping[str, object], kind: type[_Typed]) -> None:
    """Raise ``TypeError`` for a filter ``kind`` does not name, before it is sent.

    Only the type checker reads ``**filters: Unpack[...]``, and Lekto ignores a query value it does
    not know, so a typo or a filter of another operation would silently take every document.
    """
    known = kind.__required_keys__ | kind.__optional_keys__
    for name in filters:
        if name not in known:
            message = f"{kind.__name__} has no filter {name!r}"
            raise TypeError(message)


def query(**values: object) -> dict[str, str | list[str]]:
    """Turn query values into what Lekto reads: ids, dates and flags as text; None is left out.

    An empty list raises ``ValueError``: it would send no value, and Lekto, which then sees no
    filter, takes every document.
    """
    params: dict[str, str | list[str]] = {}
    for name, value in values.items():
        if value is None:
            continue
        if isinstance(value, Sequence) and not isinstance(value, str):
            if not value:
                message = f"an empty list is no filter: leave {name} out"
                raise ValueError(message)
            params[name] = [_text(item) for item in value]
        else:
            params[name] = _text(value)
    return params


def _text(value: object) -> str:
    """Write one query value as Lekto reads it."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, UUID | str | int | float):
        return str(value)
    message = f"no query value: {value!r}"
    raise TypeError(message)


def body(model: BaseModel) -> Any:
    """Return the JSON of a request body: only the values set, so a change sends no others.

    Secrets (a mailbox's password) go as they are: pydantic would write them as ``**********``.
    """
    values = model.model_dump(mode="python", by_alias=True, exclude_unset=True)
    return _JSON.dump_python(_reveal(values), mode="json")


def _reveal(value: object) -> object:
    """Put the values of the secrets in a dumped model in place of the secrets."""
    if isinstance(value, SecretStr | SecretBytes):
        return value.get_secret_value()
    if isinstance(value, dict):
        return {key: _reveal(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_reveal(item) for item in value]
    return value


def parse[M: BaseModel](response: httpx2.Response, model: type[M]) -> M:
    """Read a JSON answer as a model; one that does not fit raises :class:`LektoResponseError`.

    An error status the request accepted whose body does not fit raises the API's error for it
    (:func:`api_error`) instead.

    A model an older API answers in another shape is read as ``<Model>Any`` through
    ``call_as`` with an ``Answer`` instead; read as itself it raises :class:`TypeError`.
    """
    if model in VARIANTS:
        message = f"older APIs answer {model.__name__} otherwise: read Answer({model.__name__}Any)"
        raise TypeError(message)
    try:
        return model.model_validate_json(response.content)
    except ValidationError as error:
        cause = without_input(error)
    raise _unfit(response, f"is no {model.__name__}") from cause


def parse_as[T](response: httpx2.Response, answer: Answer[T], api: str | None = None) -> T:
    """Read a JSON answer as a type, in the shapes of the API ``api`` (an ``Answer``).

    One that does not fit raises :class:`LektoResponseError`; an accepted error status whose body
    does not fit raises the API's error for it (:func:`api_error`) instead.
    """
    try:
        return read_as(response.content, answer, api)
    except ValidationError as error:
        cause = without_input(error)
    raise _unfit(response, "does not fit") from cause


def without_input(error: ValidationError) -> ValueError:
    """Return where and how a value does not fit its model, without the value, as a cause.

    pydantic's error quotes what Lekto sent (a secret, a title), some kinds in their message too
    (``union_tag_invalid``, ``uuid_parsing``). Raise the exception it causes outside the
    ``except``, which would keep the error as its context.
    """
    found = (
        f"{'.'.join(str(part) for part in detail['loc']) or 'the whole'}: {detail['type']}"
        for detail in error.errors(include_url=False, include_context=False, include_input=False)
    )
    return ValueError("; ".join(found))


def _unfit(response: httpx2.Response, how: str) -> LektoApiError | LektoResponseError:
    """Return the exception for an answer the models do not describe.

    An error status a request accepts has a body that fits no model when a proxy answered it.
    """
    if response.is_error:
        return api_error(response)
    request = response.request
    return LektoResponseError(f"Lekto's answer to {request.method} {request.url.path} {how}")


def api_error(response: httpx2.Response) -> LektoApiError:
    """Build the exception for an error status, with the problem details of the answer."""
    problem = _problem(response)
    status = response.status_code
    if status == HTTPStatus.TOO_MANY_REQUESTS:
        return LektoRateLimitError(problem, _retry_after(response.headers.get("Retry-After")))
    if status >= HTTPStatus.INTERNAL_SERVER_ERROR:
        return LektoServerError(problem)
    return _ERRORS.get(status, LektoApiError)(problem)


def _problem(response: httpx2.Response) -> Problem:
    """Read the problem details; a body that holds none (a proxy's page) gives the status alone."""
    try:
        return Problem.model_validate_json(response.content)
    except ValidationError:
        pass
    title = response.reason_phrase or "Error"
    body = json_object(response.content)
    title = body["title"] if isinstance(body.get("title"), str) else title
    detail = body["detail"] if isinstance(body.get("detail"), str) else None
    return Problem(title=title, status=response.status_code, detail=detail)


def json_object(content: bytes) -> dict[str, Any]:
    """Return the JSON object in a body; an empty one for anything else.

    JSON nested deeper than Python's limit raises :class:`RecursionError`, no ``ValueError``.
    """
    try:
        body = json.loads(content)
    except ValueError, RecursionError:
        return {}
    return body if isinstance(body, dict) else {}


def _retry_after(header: str | None) -> float | None:
    """Seconds from a ``Retry-After`` header that holds a number; ``inf`` and ``nan`` are none."""
    try:
        seconds = float(header) if header is not None else None
    except ValueError:
        return None
    return max(seconds, 0.0) if seconds is not None and isfinite(seconds) else None


class CursorPage[T](Protocol):
    """A page of a list that continues with a cursor (documents, the inbox)."""

    @property
    def items(self) -> Sequence[T]:
        """The items of this page."""
        ...

    @property
    def next_cursor(self) -> str | None:
        """Where the next page starts; None on the last."""
        ...


class OffsetPage[T](Protocol):
    """A page of a list that continues at an offset (jobs, deliveries, mails)."""

    @property
    def items(self) -> Sequence[T]:
        """The items of this page."""
        ...

    @property
    def next_offset(self) -> int | None:
        """Where the next page starts; None on the last."""
        ...


class TotalPage[T](Protocol):
    """A page of a list that says how many items it holds in all (open identifiers)."""

    @property
    def items(self) -> Sequence[T]:
        """The items of this page."""
        ...

    @property
    def total(self) -> int:
        """How many items the list holds in all."""
        ...


async def cursor_items[T](
    fetch: Callable[[str | None], Awaitable[CursorPage[T]]],
) -> AsyncIterator[T]:
    """Every item of a list, page after page; ``fetch`` gets the cursor (None for the first).

    A cursor that comes back, not only one that stays, would repeat pages for ever: it raises.
    """
    seen: set[str | None] = set()

    def unseen(before: str | None, after: str | None) -> bool:
        seen.add(before)
        return after not in seen

    async for page in _pages(None, fetch, lambda _, page: page.next_cursor, unseen):
        for item in page.items:
            yield item


async def offset_items[T](fetch: Callable[[int], Awaitable[OffsetPage[T]]]) -> AsyncIterator[T]:
    """Every item of a list, page after page; ``fetch`` gets the offset (0 for the first)."""
    async for page in _pages(
        0, fetch, lambda _, page: page.next_offset, lambda before, after: after > before
    ):
        for item in page.items:
            yield item


async def total_items[T](fetch: Callable[[int], Awaitable[TotalPage[T]]]) -> AsyncIterator[T]:
    """Every item of a list that gives its total instead of the next offset (open identifiers).

    An empty page ends it too: the total may shrink while the pages are read.
    """
    async for page in _pages(0, fetch, _offset_below_total):
        for item in page.items:
            yield item


def _offset_below_total(offset: int, page: TotalPage[Any]) -> int | None:
    """Return the offset after a page, or None once it was empty or reached the total."""
    after = offset + len(page.items)
    return after if page.items and after < page.total else None


async def _pages[P, G](
    start: P,
    fetch: Callable[[P], Awaitable[G]],
    following: Callable[[P, G], P | None],
    advances: Callable[[P, P], bool] | None = None,
) -> AsyncIterator[G]:
    """Yield page after page from ``start``; ``following`` names the next position, or None.

    A next position that ``advances`` does not accept would repeat a page for ever: it raises.
    """
    position = start
    while True:
        page = await fetch(position)
        yield page
        after = following(position, page)
        if after is None:
            return
        if advances is not None and not advances(position, after):
            message = "Lekto's list does not move on: its next position is not past this one"
            raise LektoResponseError(message)
        position = after


def refuse_token(token: str, name: str) -> None:
    """Refuse a token no header carries; its text stays out of the error and its cause."""
    if not _TOKEN.fullmatch(token):
        message = f"{name} is empty or holds a character other than visible ASCII"
        raise ValueError(message)
