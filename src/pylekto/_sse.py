"""Server-sent events: the lines of a ``text/event-stream`` as events."""

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import AsyncIterable, AsyncIterator

_LINE_END = re.compile(r"\r\n|\n|\r")


class LineTooLongError(Exception):
    """An open line grew past the limit given to :func:`text_lines`."""


class EventTooLongError(Exception):
    """The data of one event grew past the limit given to :func:`server_sent_events`."""


@dataclass(frozen=True)
class ServerSentEvent:
    """One event of a stream: its type and its data."""

    event: str
    data: str


async def text_lines(chunks: AsyncIterable[str], *, limit: int | None = None) -> AsyncIterator[str]:
    """Yield the lines of a stream's text, ended by CR, LF or CRLF alone, as the standard says.

    httpx2 ends a line wherever ``str.splitlines`` does, so also at U+2028, U+2029 and U+0085,
    which may stand in the data of an event and would tear it apart. A line longer than
    ``limit`` characters raises :class:`LineTooLongError` as soon as it grows past it; without a
    limit a line has none.
    """
    # Pieces of the open line: joined at its end, so a long line is not copied with each chunk.
    pieces: list[str] = []
    size = 0
    after_cr = False
    async for chunk in chunks:
        if not chunk:
            continue
        # A CR ends its line at once; an LF that opens the next chunk is the rest of a CRLF.
        text = chunk.removeprefix("\n") if after_cr else chunk
        after_cr = chunk.endswith("\r")
        start = 0
        for end in _LINE_END.finditer(text):
            pieces.append(text[start : end.start()])
            _within(limit, size + end.start() - start)
            yield "".join(pieces)
            pieces = []
            size = 0
            start = end.end()
        pieces.append(text[start:])
        size += len(text) - start
        _within(limit, size)
    if rest := "".join(pieces):
        yield rest


def _within(limit: int | None, size: int) -> None:
    """Raise for an open line of ``size`` characters that is over the limit."""
    if limit is not None and size > limit:
        raise LineTooLongError


async def server_sent_events(
    lines: AsyncIterable[str], *, limit: int | None = None
) -> AsyncIterator[ServerSentEvent]:
    """Yield the events the lines of a stream make, as the HTML standard reads them.

    A blank line ends an event; lines that start with ``:`` are comments; several ``data`` lines
    join with line breaks; an event without data is no event. Other fields (``id``, ``retry``) are
    skipped: nothing resumes a stream with them. Data of more than ``limit`` characters (the
    joined text) raise :class:`EventTooLongError` as soon as they grow past it, as many short
    lines fill memory like one long one.
    """
    event = ""
    data: list[str] = []
    size = 0
    async for line in lines:
        if not line:
            if data:
                yield ServerSentEvent(event or "message", "\n".join(data))
            event, data, size = "", [], 0
            continue
        if line.startswith(":"):
            continue
        name, _, value = line.partition(":")
        value = value.removeprefix(" ")
        if name == "event":
            event = value
        elif name == "data":
            size += len(value) + bool(data)
            if limit is not None and size > limit:
                raise EventTooLongError
            data.append(value)
