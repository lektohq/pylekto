"""Server-sent events: the lines of a ``text/event-stream`` as events."""

import asyncio
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import AsyncIterable, AsyncIterator, Iterable, Iterator

_LINE_END = re.compile(r"\r\n|\n|\r")


class LineTooLongError(Exception):
    """An open line grew past the limit given to :func:`text_lines`."""


@dataclass(frozen=True)
class ServerSentEvent:
    """One event of a stream: its type, its data and the id the server gave it."""

    event: str
    data: str
    id: str | None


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


async def server_sent_events(lines: AsyncIterable[str]) -> AsyncIterator[ServerSentEvent]:
    """Yield the events the lines of a stream make, as the HTML standard reads them.

    A blank line ends an event; lines that start with ``:`` are comments; several ``data`` lines
    join with line breaks; an event without data is no event.
    """
    event, last_id = "", None
    data: list[str] = []
    async for line in lines:
        if not line:
            if data:
                yield ServerSentEvent(event or "message", "\n".join(data), last_id)
            event, data = "", []
            continue
        if line.startswith(":"):
            continue
        name, _, value = line.partition(":")
        value = value.removeprefix(" ")
        if name == "event":
            event = value
        elif name == "data":
            data.append(value)
        elif name == "id" and "\0" not in value:
            last_id = value


def iter_text_lines(chunks: Iterable[str]) -> Iterator[str]:
    """Yield the lines :func:`text_lines` makes of chunks read without awaiting them.

    script/record_snapshot.py reads a stream so: its recording holds the lines pylekto reads.
    """

    async def given() -> AsyncIterator[str]:
        for chunk in chunks:
            yield chunk

    async def following() -> str:
        return await anext(lines)

    lines = text_lines(given())
    with asyncio.Runner() as runner:
        while True:
            try:
                yield runner.run(following())
            except StopAsyncIteration:
                return
