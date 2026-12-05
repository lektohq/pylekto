"""Tests of the event stream and the reading of server-sent events."""

import time
from contextlib import aclosing
from itertools import pairwise
from typing import TYPE_CHECKING, Any

import httpx2
import pytest

from pylekto import (
    LektoAuthenticationError,
    LektoClient,
    LektoConnectionError,
    LektoError,
    LektoResponseError,
    LektoTimeoutError,
)
from pylekto._http import STREAM_LIMIT
from pylekto._sse import (
    EventTooLongError,
    LineTooLongError,
    ServerSentEvent,
    server_sent_events,
    text_lines,
)

from .conftest import DOCUMENT_ID, Api, assert_sent, told

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterable


STREAM = {"Content-Type": "text/event-stream"}


class FallsSilent(httpx2.AsyncByteStream):
    """A stream that starts, then waits for its next byte longer than the read timeout."""

    def __init__(self, sent: bytes = b": ready\n\n") -> None:
        """Hold what comes before the silence: Lekto's first comment unless told otherwise."""
        self.sent = sent

    async def __aiter__(self) -> AsyncIterator[bytes]:
        """Yield what was sent, then time out as httpx2 does."""
        yield self.sent
        message = "no byte within the read timeout"
        raise httpx2.ReadTimeout(message)


class Endless(httpx2.AsyncByteStream):
    """A stream of chunks that holds back the end of its line, and counts what was read."""

    def __init__(self, size: int, *, end: bytes = b"") -> None:
        """Hold the size of the line in bytes and what ends it, if anything."""
        self.size = size
        self.end = end
        self.read = 0

    async def __aiter__(self) -> AsyncIterator[bytes]:
        """Yield the line as 4 KiB chunks, then its end; without an end, never stop."""
        sent = 0
        while sent < self.size:
            chunk = b"x" * min(4096, self.size - sent)
            sent += len(chunk)
            self.read += len(chunk)
            yield chunk
        yield self.end
        while not self.end:
            self.read += 4096
            yield b"x" * 4096


class Chunks(httpx2.AsyncByteStream):
    """A stream that arrives in the chunks it is given, as the network may cut it."""

    def __init__(self, chunks: list[bytes]) -> None:
        """Hold the chunks."""
        self.chunks = chunks

    async def __aiter__(self) -> AsyncIterator[bytes]:
        """Yield the chunks one by one."""
        for chunk in self.chunks:
            yield chunk


class Closes(httpx2.AsyncByteStream):
    """A stream that holds a text and remembers whether it was closed."""

    def __init__(self, text: str) -> None:
        """Hold the text, not closed yet."""
        self.text = text
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        """Yield the text at once."""
        yield self.text.encode()

    async def aclose(self) -> None:
        """Remember that the response was closed."""
        self.closed = True


async def lines(texts: Iterable[str]) -> AsyncIterator[str]:
    """Yield lines as a stream would."""
    for text in texts:
        yield text


async def read(texts: Iterable[str]) -> list[ServerSentEvent]:
    """Return the events the lines make."""
    return [event async for event in server_sent_events(lines(texts))]


async def test_listen(api: Api, lekto: LektoClient) -> None:
    """``events.listen`` yields each event of the stream as an ``EventMessage``."""
    recorded = api.replay("events_listen")
    events = [event async for event in lekto.events.listen()]
    assert_sent(api, recorded)
    assert [event.type for event in events] == ["document.updated"]
    assert events[0].model_extra == {"fields": ["title"]}
    assert recorded.text is not None
    assert str(events[0].id) in recorded.text


async def test_listen_to_one_document(api: Api, lekto: LektoClient) -> None:
    """``events.listen`` with a document asks for the events of that document only."""
    recorded = api.replay("events_listen_document")
    document = recorded.params["document_id"]
    events = [event async for event in lekto.events.listen(document_id=document)]
    assert_sent(api, recorded)
    assert all(str(event.document_id) == document for event in events)


async def test_listen_calls_back_once_the_stream_flows(api: Api, lekto: LektoClient) -> None:
    """``on_connected`` is called once for all the lines of a stream, before its first event."""
    recorded = api.replay("events_listen")
    seen: list[str] = []
    events = lekto.events.listen(on_connected=lambda: seen.append("connected"))
    first = await anext(events)
    seen.append(first.type)
    assert [event async for event in events] == []
    assert seen == ["connected", "document.updated"]
    assert recorded.text is not None
    assert len(recorded.text.splitlines()) > 1
    assert_sent(api, recorded)


@pytest.mark.parametrize(
    "sent",
    [b": ready\n\n", b": ready\n", b"\n"],
    ids=["Lekto's comment", "one line", "an empty line"],
)
async def test_listen_calls_back_without_an_event(
    api: Api, lekto: LektoClient, sent: bytes
) -> None:
    """The first line is enough, whichever it is: a stream no event comes on is connected too."""
    api.answer("GET", "/events", stream=FallsSilent(sent), headers=STREAM)
    connected: list[bool] = []
    with pytest.raises(LektoTimeoutError):
        [event async for event in lekto.events.listen(on_connected=lambda: connected.append(True))]
    assert connected == [True]


@pytest.mark.parametrize(
    "answer",
    [
        {"status": 401, "json": {"title": "Unauthorized", "status": 401}},
        {"error": httpx2.ConnectTimeout("slow")},
        {"stream": FallsSilent(b""), "headers": STREAM},
        {"stream": FallsSilent(b": rea"), "headers": STREAM},
    ],
    ids=["refused", "not reachable", "held back", "half a line, then silence"],
)
async def test_listen_does_not_call_back_before_a_line(
    api: Api, lekto: LektoClient, answer: dict[str, Any]
) -> None:
    """A refusal, no byte, or half a line before the silence is no line: nothing flows yet."""
    api.answer("GET", "/events", **answer)
    connected: list[bool] = []
    with pytest.raises(LektoError):
        [event async for event in lekto.events.listen(on_connected=lambda: connected.append(True))]
    assert not connected


async def test_listen_ends_with_what_the_callback_raises(api: Api, lekto: LektoClient) -> None:
    """What ``on_connected`` raises reaches the caller as it is, and the stream is closed."""
    stream = Closes(": ready\n\n")
    api.answer("GET", "/events", stream=stream, headers=STREAM)
    failure = httpx2.ReadError("the caller's own")

    def fail() -> None:
        raise failure

    with pytest.raises(httpx2.ReadError) as raised:
        [event async for event in lekto.events.listen(on_connected=fail)]
    assert raised.value is failure
    assert stream.closed


@pytest.mark.parametrize(
    "answer",
    [
        {"content": b"<html>\nSign in\n</html>\n", "headers": {"Content-Type": "text/html"}},
        {"content": b": ready\n\n", "headers": {"Content-Type": "text/event-streams"}},
        {"content": b": ready\n\n"},
        {"status": 302, "content": b"Found\n", "headers": STREAM | {"Location": "/login"}},
        {"status": 204, "headers": STREAM},
    ],
    ids=["a page", "nearly the type", "no type", "a redirect", "no content"],
)
async def test_listen_to_what_is_no_event_stream(
    api: Api, lekto: LektoClient, answer: dict[str, Any]
) -> None:
    """Only a 200 of the type ``text/event-stream`` is a stream: a proxy's page never connects."""
    api.answer("GET", "/events", **answer)
    connected: list[bool] = []
    with pytest.raises(LektoResponseError, match=r"GET /events is no event stream"):
        [event async for event in lekto.events.listen(on_connected=lambda: connected.append(True))]
    assert not connected


@pytest.mark.parametrize(
    "media_type",
    ["text/event-stream; charset=utf-8", "text/event-stream ;charset=utf-8", "Text/Event-Stream"],
)
async def test_listen_to_an_event_stream_named_otherwise(
    api: Api, lekto: LektoClient, media_type: str
) -> None:
    """The type counts without its parameters and whatever its case."""
    recorded = api.replay("events_listen")
    assert recorded.text is not None
    headers = {"Content-Type": media_type}
    api.answer("GET", "/events", content=recorded.text.encode(), headers=headers)

    events = [event async for event in lekto.events.listen()]

    assert [event.type for event in events] == ["document.updated"]
    assert_sent(api, recorded)


async def test_listen_can_be_closed_early(api: Api, lekto: LektoClient) -> None:
    """The stream is a generator: closing it after an event closes Lekto's answer at once."""
    recorded = api.replay("events_listen")
    assert recorded.text is not None
    stream = Closes(recorded.text)
    api.answer("GET", "/events", stream=stream, headers=STREAM)

    async with aclosing(lekto.events.listen()) as events:
        first = await anext(events)
        assert not stream.closed

    assert first.type == "document.updated"
    assert stream.closed
    assert_sent(api, recorded)


async def test_listen_refused(api: Api, lekto: LektoClient) -> None:
    """A stream that Lekto refuses raises with the problem details."""
    api.answer("GET", "/events", 401, json={"title": "Unauthorized", "status": 401})
    with pytest.raises(LektoAuthenticationError):
        [event async for event in lekto.events.listen()]


@pytest.mark.parametrize(
    ("failure", "error"),
    [
        (httpx2.ReadError("broken off"), LektoConnectionError),
        (httpx2.ConnectTimeout("slow"), LektoTimeoutError),
    ],
)
async def test_listen_fails(
    api: Api, lekto: LektoClient, failure: Exception, error: type[LektoConnectionError]
) -> None:
    """A stream that cannot start or breaks off raises a connection error."""
    api.answer("GET", "/events", error=failure)
    with pytest.raises(LektoConnectionError) as raised:
        [event async for event in lekto.events.listen()]
    assert type(raised.value) is error


async def test_listen_to_an_address_that_is_no_url(api: Api) -> None:
    """A stream at an address httpx2 cannot parse raises a connection error."""
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(api)) as http:
        lekto = LektoClient("https://[::1", "lekto_made_up", client=http)
        with pytest.raises(LektoConnectionError, match=r"address is no URL") as raised:
            [event async for event in lekto.events.listen()]
    assert isinstance(raised.value.__cause__, httpx2.InvalidURL)


async def test_listen_to_a_connection_that_falls_silent(api: Api, lekto: LektoClient) -> None:
    """A stream waits 30 s for a byte, twice the 15 s after which Lekto sends a comment."""
    api.answer("GET", "/events", stream=FallsSilent(), headers=STREAM)
    with pytest.raises(LektoTimeoutError, match=r"GET /events in time"):
        [event async for event in lekto.events.listen()]
    timeout = api.requests[-1].extensions["timeout"]
    assert timeout == {"connect": 10.0, "read": 30.0, "write": None, "pool": None}


async def test_listen_to_a_stream_that_cannot_be_decoded(api: Api, lekto: LektoClient) -> None:
    """A stream whose bytes do not match its ``Content-Encoding`` raises a connection error."""
    headers = {"Content-Type": "text/event-stream", "Content-Encoding": "gzip"}
    api.answer("GET", "/events", content=b": ready\n\n", headers=headers)
    with pytest.raises(LektoConnectionError, match=r"GET /events could not be read") as raised:
        [event async for event in lekto.events.listen()]
    assert type(raised.value) is LektoConnectionError
    assert isinstance(raised.value.__cause__, httpx2.DecodingError)


BAKERY = (
    '{"type": "search.meaning_ready", "id": "0199a3c4-0000-7000-8000-000000000009", '
    '"occurred_at": "2026-11-19T08:00:00Z", "query": "Muster Bäckerei"}'
)


@pytest.mark.parametrize(
    ("prefix", "content_type"),
    [
        (b"\xef\xbb\xbf", "text/event-stream"),
        (b"", "text/event-stream; charset=iso-8859-1"),
        (b"", "text/event-stream; charset=utf-16"),
    ],
    ids=["a BOM", "latin-1", "utf-16"],
)
async def test_listen_decodes_the_stream_as_utf_8(
    api: Api, lekto: LektoClient, prefix: bytes, content_type: str
) -> None:
    """A stream is UTF-8 whatever its type says, with one leading BOM stripped."""
    content = prefix + f"data: {BAKERY}\n\n".encode()
    api.answer("GET", "/events", content=content, headers={"Content-Type": content_type})
    events = [event async for event in lekto.events.listen()]
    assert [event.model_extra for event in events] == [{"query": "Muster Bäckerei"}]


async def test_listen_ends_a_line_that_never_ends(api: Api, lekto: LektoClient) -> None:
    """A line that grows past the limit raises a response error without reading much more."""
    stream = Endless(0)
    api.answer("GET", "/events", stream=stream, headers=STREAM)
    with pytest.raises(LektoResponseError, match=r"longer than 1048576 characters") as raised:
        [event async for event in lekto.events.listen()]
    assert "GET /events" in str(raised.value)
    assert "x" * 10 not in str(raised.value)
    assert STREAM_LIMIT < stream.read <= STREAM_LIMIT + 4096


async def test_listen_takes_a_line_of_exactly_the_limit(api: Api, lekto: LektoClient) -> None:
    """The limit counts the characters of a line: one of exactly that many goes through."""
    stream = Endless(STREAM_LIMIT, end=b"\n\n")
    api.answer("GET", "/events", stream=stream, headers=STREAM)
    assert [event async for event in lekto.events.listen()] == []
    assert stream.read == STREAM_LIMIT


@pytest.mark.parametrize("over", [1, 100])
async def test_a_line_just_over_the_limit_that_ends_in_its_chunk(over: int) -> None:
    """A line that passes the limit in the chunk that ends it is too long, not read through."""
    chunks = ["x" * STREAM_LIMIT, "x" * over + "\n"]
    with pytest.raises(LineTooLongError):
        [line async for line in text_lines(lines(chunks), limit=STREAM_LIMIT)]


async def test_a_line_one_over_the_limit_in_one_chunk() -> None:
    """One character over the limit is too long, also when the line comes whole."""
    chunks = ["x" * (STREAM_LIMIT + 1) + "\n"]
    with pytest.raises(LineTooLongError):
        [line async for line in text_lines(lines(chunks), limit=STREAM_LIMIT)]


async def test_listen_refuses_a_line_one_over_the_limit(api: Api, lekto: LektoClient) -> None:
    """One character over the limit ends the stream through ``listen`` as a response error."""
    content = b"x" * (STREAM_LIMIT + 1) + b"\n\n"
    api.answer("GET", "/events", content=content, headers=STREAM)
    with pytest.raises(LektoResponseError, match=r"longer than"):
        [event async for event in lekto.events.listen()]


async def test_listen_counts_characters_not_bytes(api: Api, lekto: LektoClient) -> None:
    """A two-byte character is one character: the line stays below the limit."""
    content = "ä".encode() * STREAM_LIMIT + b"\n\n"
    api.answer("GET", "/events", content=content, headers=STREAM)
    assert [event async for event in lekto.events.listen()] == []


class ManyDataLines(httpx2.AsyncByteStream):
    """One event whose short data lines never end it; fails the test past eight limits."""

    line = b"data: " + b"x" * 1000 + b"\n"

    def __init__(self) -> None:
        """Count what was read."""
        self.read = 0

    async def __aiter__(self) -> AsyncIterator[bytes]:
        """Yield data lines without the blank line that would end the event."""
        while True:
            if self.read > 8 * STREAM_LIMIT:
                pytest.fail(f"read {self.read} bytes into one event, no limit stopped it")
            self.read += len(self.line)
            yield self.line


async def test_listen_ends_an_event_of_many_short_lines(api: Api, lekto: LektoClient) -> None:
    """The data of one event count together: the limit stops it while it is collected."""
    stream = ManyDataLines()
    api.answer("GET", "/events", stream=stream, headers=STREAM)
    with pytest.raises(LektoResponseError, match=r"longer than 1048576 characters") as raised:
        [event async for event in lekto.events.listen()]
    assert "GET /events" in str(raised.value)
    assert "xxxxxxxxxx" not in str(raised.value)
    assert STREAM_LIMIT < stream.read <= STREAM_LIMIT + 16384


async def test_listen_takes_the_data_of_exactly_the_limit(api: Api, lekto: LektoClient) -> None:
    """Data of two lines that together (with the line break) are the limit go through."""
    half = STREAM_LIMIT // 2
    opening = BAKERY[:-1] + " " * (half - len(BAKERY) + 1)
    closing = " " * (STREAM_LIMIT - half - 2) + "}"
    content = f"data: {opening}\ndata: {closing}\n\n".encode()
    assert len(opening) + 1 + len(closing) == STREAM_LIMIT
    api.answer("GET", "/events", content=content, headers=STREAM)
    events = [event async for event in lekto.events.listen()]
    assert [event.model_extra for event in events] == [{"query": "Muster Bäckerei"}]


async def test_listen_refuses_the_data_one_over_the_limit(api: Api, lekto: LektoClient) -> None:
    """One character more in the data of two lines ends the stream as a response error."""
    half = STREAM_LIMIT // 2
    content = f"data: {'x' * half}\ndata: {'x' * (STREAM_LIMIT - half)}\n\n".encode()
    api.answer("GET", "/events", content=content, headers=STREAM)
    with pytest.raises(LektoResponseError, match=r"longer than"):
        [event async for event in lekto.events.listen()]


async def test_the_data_of_an_event_count_their_line_breaks() -> None:
    """Empty data lines are no free memory: each one adds the break that joins it."""
    empty = ["data"] * (STREAM_LIMIT + 2)
    with pytest.raises(EventTooLongError):
        [event async for event in server_sent_events(lines(empty), limit=STREAM_LIMIT)]


def cut(content: bytes, *places: int) -> list[bytes]:
    """Cut the content at the places, as the network may."""
    edges = [0, *places, len(content)]
    return [content[start:end] for start, end in pairwise(edges)]


async def test_listen_decodes_a_character_split_between_chunks(
    api: Api, lekto: LektoClient
) -> None:
    """The two bytes of a character that arrive in two chunks make one character."""
    content = f"data: {BAKERY}\n\n".encode()
    middle = content.index("ä".encode()) + 1
    api.answer("GET", "/events", stream=Chunks(cut(content, middle)), headers=STREAM)
    events = [event async for event in lekto.events.listen()]
    assert [event.model_extra for event in events] == [{"query": "Muster Bäckerei"}]


async def test_listen_strips_a_bom_split_between_chunks(api: Api, lekto: LektoClient) -> None:
    """A BOM that arrives in three chunks is stripped as one."""
    content = b"\xef\xbb\xbf" + f"data: {BAKERY}\n\n".encode()
    api.answer("GET", "/events", stream=Chunks(cut(content, 1, 2)), headers=STREAM)
    events = [event async for event in lekto.events.listen()]
    assert [event.model_extra for event in events] == [{"query": "Muster Bäckerei"}]


async def test_listen_replaces_a_byte_that_is_no_utf_8(api: Api, lekto: LektoClient) -> None:
    """A page in latin-1 (a proxy's) reads with U+FFFD in place of its bytes, no decoding error."""
    content = f"data: {BAKERY}\n\n".encode().replace("ä".encode(), b"\xe4")
    api.answer("GET", "/events", stream=Chunks([content]), headers=STREAM)
    events = [event async for event in lekto.events.listen()]
    assert [event.model_extra for event in events] == [{"query": "Muster B\ufffdckerei"}]


@pytest.mark.parametrize(
    "data",
    ["{broken", '{"type": "document.received", "occurred_at": "2026-11-19T08:00:00Z"}'],
)
async def test_listen_to_an_event_that_is_no_event_message(
    api: Api, lekto: LektoClient, data: str
) -> None:
    """An event whose data is no ``EventMessage`` (a proxy's damage) raises a response error."""
    stream = Closes(f": ready\n\nevent: document.received\ndata: {data}\n\n")
    api.answer("GET", "/events", stream=stream, headers=STREAM)
    with pytest.raises(
        LektoResponseError, match=r"event document.received on GET /events"
    ) as raised:
        [event async for event in lekto.events.listen()]
    assert "ValidationError" not in told(raised.value)
    assert stream.closed


async def test_an_event_that_does_not_fit_shows_none_of_its_data(
    api: Api, lekto: LektoClient
) -> None:
    """The cause names what is missing, not the query pydantic shows from the event's data."""
    query = "Rechnung Muster Bäckerei 12345"
    data = f'{{"type": "search.meaning_ready", "id": "{DOCUMENT_ID}", "query": "{query}"}}'
    stream = f": ready\n\nevent: search.meaning_ready\ndata: {data}\n\n"
    api.answer("GET", "/events", content=stream.encode(), headers=STREAM)
    with pytest.raises(LektoResponseError, match=r"is no EventMessage$") as raised:
        [event async for event in lekto.events.listen()]
    assert query[-16:] not in told(raised.value)
    assert "ValidationError" not in told(raised.value)
    assert str(raised.value.__cause__) == "occurred_at: missing"


@pytest.mark.parametrize(
    ("chunks", "expected"),
    [
        (["one\ntwo\r\nthree\rfour\n"], ["one", "two", "three", "four"]),
        (["one\r", "\ntwo\n"], ["one", "two"]),
        (["one\r", "", "\n\ntwo\n"], ["one", "", "two"]),
        (["one\r", "\r", "two"], ["one", "", "two"]),
        (["on", "e\ntw", "o"], ["one", "two"]),
        (["a\u2028b\u2029c\x85d\x0be\x0cf\x1cg\n"], ["a\u2028b\u2029c\x85d\x0be\x0cf\x1cg"]),
        ([], []),
    ],
    ids=["each ending", "CRLF in two chunks", "an empty chunk", "CR twice", "split", "kin", "none"],
)
async def test_lines_end_as_the_standard_says(chunks: list[str], expected: list[str]) -> None:
    """Only CR, LF and CRLF end a line, wherever the chunks break; the last needs no ending."""
    assert [line async for line in text_lines(lines(chunks))] == expected


async def test_a_long_line_is_read_in_linear_time() -> None:
    """A line of 4 MiB in 4 KiB chunks was copied with each chunk: some 15 s, now milliseconds."""
    line = "x" * 4 * 1024 * 1024
    chunks = [line[start : start + 4096] for start in range(0, len(line), 4096)]
    started = time.perf_counter()
    read = [text async for text in text_lines(lines([*chunks, "\n"]))]
    took = time.perf_counter() - started
    assert read == [line]
    # Timing is the only way to see the cost: the result is the same either way.
    assert took < 2


@pytest.mark.parametrize("separator", ["\u2028", "\u2029", "\x85"])
async def test_listen_to_an_event_with_a_separator_in_its_data(
    api: Api, lekto: LektoClient, separator: str
) -> None:
    """A character that only ``str.splitlines`` takes for a line's end stays in the event."""
    data = (
        '{"type": "search.meaning_ready", "id": "0199a3c4-0000-7000-8000-000000000009", '
        f'"occurred_at": "2026-11-19T08:00:00Z", "query": "first{separator}second"}}'
    )
    text = f": ready\r\n\r\nevent: search.meaning_ready\r\ndata: {data}\r\n\r\n"
    api.answer("GET", "/events", content=text.encode(), headers=STREAM)

    events = [event async for event in lekto.events.listen()]

    assert [event.model_extra for event in events] == [{"query": f"first{separator}second"}]


async def test_a_stream_may_start_with_data() -> None:
    """Data keeps its trailing space; the first event, with no name, is a message."""
    assert await read(["data: a ", ""]) == [ServerSentEvent("message", "a ")]


async def test_events_are_read_as_the_standard_says() -> None:
    """Comments are skipped, data lines joined, an event without data dropped."""
    events = await read(
        [
            ": ready",
            "",
            "event: one",
            "data: first",
            "data:second",
            "",
            "event: empty",
            "",
            "data: third",
            "",
            "data: fourth",
            "",
            "data:  fifth",
            "",
            "data: never ended",
        ]
    )
    assert events == [
        ServerSentEvent("one", "first\nsecond"),
        ServerSentEvent("message", "third"),
        ServerSentEvent("message", "fourth"),
        ServerSentEvent("message", " fifth"),
    ]


async def test_the_fields_id_and_retry_are_passed_over() -> None:
    """Lekto sends an ``id``, but nothing resumes a stream with it: it is skipped like ``retry``."""
    plain = await read(["event: one", "data: first", ""])
    assert plain == [ServerSentEvent("one", "first")]
    assert (
        await read(["id: 7", "event: one", "retry: 3", "id: bad\0id", "data: first", ""]) == plain
    )
