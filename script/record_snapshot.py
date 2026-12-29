r"""Record the answers of a Lekto instance as the snapshot the tests replay.

    uv run python script/record_snapshot.py --url http://127.0.0.1:18000 [NAME ...]

The token comes from the environment variable ``PYLEKTO_SNAPSHOT_TOKEN``: an admin's API token
with the preset ``read_write`` (every right). Without names, every recording is made again, in
their order. A whole run needs the instance below with that token, the receiver of webhooks
(``script/receiver.py``) and a second instance; without the last two, their recordings are
skipped.

Never point it at an instance with real documents: the snapshot is public. Use a throwaway Lekto
of the release ``LEKTO_VERSION`` names, filled with the synthetic documents of Lekto's
repository. It records a Lekto on this machine (``127.0.0.1``, ``localhost``, ``::1``) only;
one at any other address needs ``--throwaway``, and is refused before the first request
without it. Before that release, build its image from the commit of Lekto's ``main`` the
description came from, with that version (in Lekto's repository:
``docker build --target runtime --build-arg LEKTO_VERSION=0.24.0 -t lekto:0.24.0 .``), and run it
in place of ``ghcr.io/lektohq/lekto:0.24.0``::

    # the push key, made before the instance starts: the value its first line sets
    docker run --rm --user 1000:1000 -e HOME=/tmp --entrypoint /opt/lekto/venv/bin/lekto \
      ghcr.io/lektohq/lekto:0.24.0 vapid-key
    docker network create lekto-snapshot
    docker run -d --name meili-snapshot --network lekto-snapshot \
      -e MEILI_MASTER_KEY=... -e MEILI_ENV=development getmeili/meilisearch:v1.58.0
    docker run -d --name lekto-snapshot --network lekto-snapshot -p 127.0.0.1:18000:8000 \
      -e LEKTO_SECRET_KEY=... -e LEKTO_ADMIN_USERNAME=admin -e LEKTO_ADMIN_PASSWORD=... \
      -e LEKTO_SESSION_COOKIE_SECURE=false -e LEKTO_MEILISEARCH_URL=http://meili-snapshot:7700 \
      -e LEKTO_MEILISEARCH_API_KEY=... -e LEKTO_PUBLIC_URL=http://127.0.0.1:18000 \
      -e LEKTO_PUSH_VAPID_PRIVATE_KEY=... -e LEKTO_PUSH_SUBJECT=mailto:jane@example.com \
      -e LEKTO_API_MAX_UPLOAD_SIZE=1MiB ghcr.io/lektohq/lekto:0.24.0
    # tasks need the public URL, the address the script answers them at; an upload larger
    # than 1 MiB is refused (413), the synthetic documents are smaller
    # an API token: sign in at http://127.0.0.1:18000/ui, Settings, API tokens (read_write);
    # a role with the right to create contacts and yourself as a member: System, Roles
    python <lekto>/examples/mcp-eval/seed.py --url http://127.0.0.1:18000 --token ... \
      --documents 100
    # wait until the inbox shows nothing in processing; then read the facts of the documents
    # taken over (POST /api/v1/pipeline/read-facts) and wait again; then train the classifier
    # (POST /api/v1/classifier/train) and wait again, else no recording holds a model or a
    # learned identifier

For what Lekto sends to a webhook, ``script/receiver.py`` runs in a container on the same
network (its docstring says how) and writes every request it gets (path, headers and body as one
JSON line) to a file the script reads, kept outside the repository (it holds tokens and
signatures; the docstring of ``receiver.py`` names ``/tmp/lekto-hook/requests.jsonl``):
``--receiver http://<its name>:8080/hook --receiver-log <that file>``. A webhook there also
serves the model call that proposes: the script answers it with ``ok`` and an answer of nulls
and records the exchange that leaves (``documents_exchanges_model_call``). The script answers
each task as the signed body names it, never from the headers ``lekto-*``.

Three recordings come from a second instance of the image, empty, without
``LEKTO_PUSH_VAPID_PRIVATE_KEY`` (push is off: 409), with a vision language model that never
reads by itself (``GET /pipeline`` names it) and without the catalog of presets (503):
``--second <its address>``, with its admin's token in ``PYLEKTO_SNAPSHOT_SECOND_TOKEN``; without
it they are skipped::

    docker run -d --name lekto-snapshot-second --network lekto-snapshot \
      -p 127.0.0.1:18001:8000 -e LEKTO_SECRET_KEY=... -e LEKTO_ADMIN_USERNAME=admin \
      -e LEKTO_ADMIN_PASSWORD=... -e LEKTO_SESSION_COOKIE_SECURE=false \
      -e LEKTO_PUBLIC_URL=http://127.0.0.1:18001 \
      -e LEKTO_VISION_BASE_URL=http://<the receiver's name>:8080/v1 \
      -e LEKTO_VISION_MODEL=muster-vlm -e LEKTO_PRESETS_ENABLED=false \
      ghcr.io/lektohq/lekto:0.24.0

The error answers come from the instance as it is: a token it does not know (401), an id it
does not have (404), the uploaded file again (409), a file over its limit (413), a file of a
type Lekto does not take (415), an empty file and a page size over its limit (422), an eleventh
stream of events while ten are open (429, ``Retry-After``).

A stream of events is recorded from its trigger on (what Lekto hands it before stays out), and
the trigger gives a document the one of two titles it does not have: every run brings the event,
also of a recording made again on its own, and a run without it stops.

Each recording becomes ``tests/snapshot/<API>/<name>.json``, in the folder of the newest API
(those of the older APIs stay as they were recorded): the request (method, path, query, JSON
body; the fields of a multipart body as ``data``, its files as ``files`` with name, file name and
type, without their content) and the answer (status, the headers a client reads, body). The
address of the instance is replaced by the one the tests use.
Many recordings change the instance (they create, change or delete), so the order matters and
the instance is a throwaway one. Uploads send a small PDF the script makes itself.

Why it is built so: .knowledge/architecture/pylekto-reasons-recording.md.
"""

import argparse
import asyncio
import json
import os
import queue
import re
import struct
import sys
import threading
import time
import zlib
from collections.abc import AsyncIterator, Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from pathlib import Path
from typing import Any

import httpx2

from pylekto import API_VERSION, LEKTO_VERSION
from pylekto._http import FILE_TYPE, file_part
from pylekto._sse import text_lines

ROOT = Path(__file__).resolve().parent.parent
# The recordings of the newest API; those of older ones stay as they were recorded.
SNAPSHOT = ROOT / "tests" / "snapshot" / API_VERSION
TESTS_URL = "https://lekto.example.com"
PLACEHOLDER = re.compile(r"\{(\w+)\}")
# Secrets in answers are written as these made-up values (a webhook's signing secret).
REDACTED = {"secret": "whsec_TWFkZSB1cCBmb3IgdGhlIHNuYXBzaG90IQ=="}
# The headers of an answer pylekto reads; the tests answer with them.
HEADERS = ("Content-Type", "Location", "Retry-After")
# How many seconds a new stream must be quiet before its recording starts.
QUIET = 6.0
# Lekto opens a stream with ``: ready`` at once.
READY = 30.0
# The instance takes uploads of 1 MiB at most (LEKTO_API_MAX_UPLOAD_SIZE): this one is refused.
TOO_LARGE = 2 * 1024 * 1024
# An id no instance holds, and a token none issued.
MISSING = "0199a3c4-0000-7000-8000-000000000404"
NOT_ISSUED = "lekto_made_up_and_never_issued"
# Lekto keeps at most so many streams of events of a user open.
STREAMS = 10
# The addresses of this machine.
HERE = {"127.0.0.1", "localhost", "::1"}

type Lookup = Callable[["Recorder"], str]
type Trigger = Callable[["Recorder"], None]


@dataclass
class Recording:
    """One request to record; ``{name}`` in path, query or body is filled by that lookup.

    ``operation`` is the path of the operation in the OpenAPI description below ``/api/v1``.
    ``upload`` sends a file (name and content) as the form field ``file``; ``settle`` waits until
    the document of that lookup is processed before the request is sent. ``listen`` records a
    stream of server-sent events as text: once it is ready and quiet, the ``trigger`` changes
    Lekto, and the stream is read until it is quiet for so many seconds; it must have brought
    the ``events`` (their types, in their order). ``token`` is sent in place of the recorder's,
    ``beside`` streams of events are held open while the request is sent, and ``second`` comes
    from the second instance. ``status`` is the answer the recording is for (any 2xx if none);
    another stops the run before the file is written.
    """

    name: str
    method: str
    path: str
    operation: str
    params: dict[str, Any] = field(default_factory=dict)
    json: Any = None
    data: dict[str, str] = field(default_factory=dict)
    upload: tuple[str, bytes] | None = None
    settle: str | None = None
    listen: float | None = None
    trigger: Trigger | None = None
    events: tuple[str, ...] = ()
    token: str | None = None
    beside: int = 0
    second: bool = False
    status: int | None = None


def parts(fields: dict[str, str], file: tuple[str, bytes] | None) -> list[tuple[str, Any]]:
    """Return form fields and a file as the parts of a multipart body, the fields first.

    The file goes as pylekto sends one.
    """
    found: list[tuple[str, Any]] = [(name, (None, text)) for name, text in fields.items()]
    if file is not None:
        found.append(file_part(file[1], file[0]))
    return found


class Recorder:
    """Sends the recordings to an instance and writes their answers."""

    def __init__(self, url: str, token: str) -> None:
        """Connect to the instance with the token."""
        self.url = url.rstrip("/")
        self.client = httpx2.Client(
            base_url=self.url + "/api/v1",
            headers={"Authorization": f"Bearer {token}"},
            timeout=120.0,
        )
        self.found: dict[str, str] = {}
        self.answers: dict[str, Any] = {}

    def call(self, method: str, path: str, **send: Any) -> Any:
        """Send a request for a lookup; an error stops the recording."""
        response = self.client.request(method, path, **send)
        response.raise_for_status()
        return response.json() if response.content else None

    def value(self, name: str) -> str:
        """Return the value of a placeholder, looked up once."""
        if name not in self.found:
            self.found[name] = LOOKUPS[name](self)
        return self.found[name]

    def fill(self, value: Any) -> Any:
        """Put the values of the lookups in place of the placeholders in a string, list or dict."""
        if isinstance(value, str):
            return PLACEHOLDER.sub(lambda match: self.value(match[1]), value)
        if isinstance(value, list):
            return [self.fill(item) for item in value]
        if isinstance(value, dict):
            return {key: self.fill(item) for key, item in value.items()}
        return value

    def upload(self, filename: str, content: bytes, **fields: str) -> str:
        """Upload a file as a new document, with form fields; return the document's id."""
        return str(self.call("POST", "/documents", files=parts(fields, (filename, content)))["id"])

    def settle(self, document_id: str) -> None:
        """Wait until Lekto has processed a document (at most five minutes)."""

        def processed() -> bool:
            processing = self.call("GET", f"/documents/{document_id}")["processing"]
            return processing is None or processing["status"] != "processing"

        wait_until(processed, 300, f"document {document_id} is still in processing")

    def idle(self) -> None:
        """Wait until Lekto runs no job and has none due (at most five minutes)."""

        def quiet() -> bool:
            kinds = self.call("GET", "/jobs/summary")["kinds"]
            return not any(kind["running"] or kind["due"] for kind in kinds)

        wait_until(quiet, 300, "Lekto still has jobs running or due")

    def listen(
        self, recording: Recording, path: str, params: Any
    ) -> tuple[int, dict[str, str], str]:
        """Record a stream of events from its trigger on; return status, headers and text.

        The stream opens once Lekto is idle. What it brings after ``: ready`` until it is quiet for
        ``QUIET`` seconds stays out.
        """
        self.idle()
        stream = Arriving(self.client, path, params)
        # A stream that failed is closed.
        try:
            ready = stream.ready()
            stream.within(QUIET)
            if recording.trigger is not None:
                recording.trigger(self)
            lines = stream.within(recording.listen or 0.0)
        finally:
            stream.end()
        return stream.status, stream.headers, "\n".join([*ready, *lines]) + "\n"

    def record(self, recording: Recording) -> int:
        """Send one recording and write its file; return the status."""
        if recording.settle is not None:
            self.settle(self.value(recording.settle))
        path = self.fill(recording.path)
        params = self.fill(recording.params)
        if recording.listen is not None:
            status, headers, text = self.listen(recording, path, params)
            brought = event_types(text)
            if brought != list(recording.events):
                message = f"{recording.name}: the stream brought {brought}, not {recording.events}"
                raise SystemExit(message)
            return self.write(recording, path, params, status, headers, text=text)
        body = self.fill(recording.json)
        data = self.fill(recording.data)
        files = []
        if recording.upload is not None:
            filename = recording.upload[0]
            files.append({"name": "file", "filename": filename, "content_type": FILE_TYPE})
        headers = {} if recording.token is None else {"Authorization": f"Bearer {recording.token}"}
        held = [Arriving(self.client, "/events", {}) for _ in range(recording.beside)]
        try:
            for stream in held:
                stream.ready()
            # Sent as a stream.
            with self.client.stream(
                recording.method,
                path,
                params=params,
                json=body,
                files=parts(data, recording.upload) or None,
                headers=headers,
            ) as response:
                if held and response.status_code == HTTPStatus.OK:
                    message = f"{recording.name}: Lekto took an eleventh stream"
                    raise SystemExit(message)
                response.read()
        finally:
            for stream in held:
                stream.close()
            for stream in held:
                stream.end()
        answer = response.json() if response.content else None
        self.answers[recording.name] = answer
        return self.write(
            recording,
            path,
            params,
            response.status_code,
            read_headers(response.headers),
            sent=body,
            data=data,
            files=files,
            body=redact(answer),
        )

    def write(
        self,
        recording: Recording,
        path: str,
        params: Any,
        status: int,
        headers: dict[str, str],
        *,
        sent: Any = None,
        data: Any = None,
        files: list[dict[str, str]] | None = None,
        body: Any = None,
        text: str | None = None,
    ) -> int:
        """Write the file of a recording: the request as sent and the answer; return the status.

        A stream holds its ``text`` instead of a body. The address of the instance becomes the
        one the tests use. An answer other than the recording's ``status`` is not written.
        """
        if recording.status is None:
            expected, fits = "2xx", HTTPStatus.OK <= status < HTTPStatus.MULTIPLE_CHOICES
        else:
            expected, fits = str(recording.status), status == recording.status
        if not fits:
            message = f"{recording.name}: Lekto answered {status}, not {expected}"
            raise SystemExit(message)
        snapshot = {
            "lekto_version": LEKTO_VERSION,
            "method": recording.method,
            "operation": recording.operation,
            "path": path,
            "params": params,
            "json": sent,
            "data": data or {},
            "files": files or [],
            "status": status,
            "headers": headers,
            "body": body,
        }
        if text is not None:
            snapshot["text"] = text
        written = json.dumps(snapshot, indent=2, ensure_ascii=False) + "\n"
        (SNAPSHOT / f"{recording.name}.json").write_text(
            written.replace(self.url, TESTS_URL), encoding="utf-8"
        )
        return status


class Arriving:
    """The lines of a stream of events, read in a thread of their own as they arrive."""

    def __init__(self, client: httpx2.Client, path: str, params: Any) -> None:
        """Open the stream at ``path``."""
        self.lines: queue.Queue[str | None] = queue.Queue()
        self.status = 0
        self.headers: dict[str, str] = {}
        self.ended = False
        self.closing = threading.Event()
        threading.Thread(target=self._read, args=(client, path, params), daemon=True).start()

    def _read(self, client: httpx2.Client, path: str, params: Any) -> None:
        """Put each line in the queue as it comes, ``None`` after the last."""
        timeout = httpx2.Timeout(None, connect=10.0)
        try:
            with client.stream("GET", path, params=params, timeout=timeout) as response:
                self.status = response.status_code
                self.headers = read_headers(response.headers)
                # The lines end as pylekto ends them.
                for line in iter_text_lines(response.iter_text()):
                    if self.closing.is_set():
                        return
                    self.lines.put(line)
        finally:
            self.lines.put(None)

    def next(self, seconds: float) -> str | None:
        """Return the next line; ``None`` if none comes within ``seconds`` or the stream ended."""
        if self.ended:
            return None
        try:
            line = self.lines.get(timeout=seconds)
        except queue.Empty:
            return None
        self.ended = line is None
        return line

    def within(self, seconds: float) -> list[str]:
        """Return the lines that come until none comes for ``seconds`` or the stream ends."""
        found: list[str] = []
        while (line := self.next(seconds)) is not None:
            found.append(line)
        return found

    def ready(self) -> list[str]:
        """Return the lines up to the end of ``: ready``, the comment Lekto opens a stream with."""
        found: list[str] = []
        while (line := self.next(READY)) is not None:
            found.append(line)
            if not line and any(seen.startswith(": ready") for seen in found):
                return found
        message = f"the stream ({self.status}) brought no ': ready' within {READY} s: {found}"
        raise SystemExit(message)

    def close(self) -> None:
        """Have the thread close the stream with the next line it reads (a keep-alive at last)."""
        self.closing.set()

    def end(self) -> None:
        """Close the stream and wait until the thread let go of it."""
        self.close()
        self.within(READY)


def iter_text_lines(chunks: Iterable[str]) -> Iterator[str]:
    """Yield the lines pylekto's ``text_lines`` makes of chunks read without awaiting them."""

    async def given() -> AsyncIterator[str]:
        for chunk in chunks:
            yield chunk

    async def following() -> str:
        return await anext(lines)

    lines = text_lines(given())
    with asyncio.Runner() as runner:
        while True:
            try:
                line = runner.run(following())
            except StopAsyncIteration:
                return
            yield line


def read_headers(headers: httpx2.Headers) -> dict[str, str]:
    """Return the headers of an answer that pylekto reads, by their names in ``HEADERS``."""
    return {name: headers[name] for name in HEADERS if name in headers}


def event_types(text: str) -> list[str]:
    """Return the types of the events in the text of a stream, in their order."""
    return [
        line.partition(":")[2].strip() for line in text.split("\n") if line.startswith("event:")
    ]


def retitle(document: str, *titles: str) -> Trigger:
    """Return a trigger that gives a document the first of ``titles`` it does not have."""

    def trigger(recorder: Recorder) -> None:
        path = recorder.fill(document)
        held = recorder.call("GET", path)["title"]
        title = next(title for title in titles if title != held)
        recorder.call("PATCH", path, json={"title": title})

    return trigger


def wait_until[T](ready: Callable[[], T | None], seconds: int, message: str) -> T:
    """Ask once a second until ``ready`` holds; after ``seconds`` stop with ``message``."""
    for _ in range(seconds):
        found = ready()
        if found:
            return found
        time.sleep(1)
    raise SystemExit(message)


def redact(value: Any) -> Any:
    """Replace the secrets in an answer by made-up values of the same form."""
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, dict):
        return {
            key: REDACTED[key]
            if key in REDACTED and isinstance(item, str) and item
            else redact(item)
            for key, item in value.items()
        }
    return value


def pdf(text: str) -> bytes:
    """Make a one-page PDF that shows ``text`` (Helvetica, A4)."""
    content = f"BT /F1 14 Tf 72 760 Td ({text}) Tj ET".encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>"
        ),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content),
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, obj)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return bytes(out)


def png() -> bytes:
    """Make a 32 by 32 PNG in one colour (a logo)."""
    width = height = 32
    rows = b"".join(b"\x00" + bytes((13, 107, 107)) * width for _ in range(height))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
        )

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


def _document(recorder: Recorder) -> str:
    """Look up the oldest document that shows identifiers (facts to record)."""
    page = recorder.call("GET", "/documents", params={"sort": "created_at", "limit": 40})
    for item in page["items"]:
        if recorder.call("GET", f"/documents/{item['id']}/facts")["identifiers"]:
            return str(item["id"])
    message = "no document shows identifiers"
    raise SystemExit(message)


def _other_document(recorder: Recorder) -> str:
    """Look up the oldest document but the one of ``document``."""
    page = recorder.call("GET", "/documents", params={"sort": "created_at", "limit": 2})
    ids = [str(item["id"]) for item in page["items"]]
    return ids[1] if ids[0] == recorder.value("document") else ids[0]


def _identifier(part: str) -> Lookup:
    """Look up a part (``kind`` or ``value``) of the first identifier of the first document."""

    def lookup(recorder: Recorder) -> str:
        facts = recorder.call("GET", f"/documents/{recorder.value('document')}/facts")
        kept = [item for item in facts["identifiers"] if item["rejected_at"] is None]
        return str(kept[0][part])

    return lookup


def _ref(recorder: Recorder) -> str:
    """Look up the reference to the value of the first identifier of the first document."""
    kind, value = recorder.value("kind"), recorder.value("value")
    answer = recorder.call("POST", "/identifiers/refs", json={"kind": kind, "value": value})
    return str(answer["ref"])


def _space(recorder: Recorder) -> str:
    """Look up the space to move a document to, made on the first run."""
    for space in recorder.call("GET", "/spaces"):
        if space["name"] == "Muster Archive":
            return str(space["id"])
    return str(recorder.call("POST", "/spaces", json={"name": "Muster Archive"})["id"])


def _of_document(name: str) -> Lookup:
    """Look up a value of the first document, such as its contact."""

    def lookup(recorder: Recorder) -> str:
        return str(recorder.call("GET", f"/documents/{recorder.value('document')}")[name])

    return lookup


def _answer(name: str) -> Lookup:
    """Look up the id in the answer of an earlier recording."""

    def lookup(recorder: Recorder) -> str:
        return str(_earlier(recorder, name)["id"])

    return lookup


def _earlier(recorder: Recorder, name: str) -> dict[str, Any]:
    """Return the answer of an earlier recording, which a run of some recordings may lack."""
    answer = recorder.answers.get(name)
    if not isinstance(answer, dict):
        message = f"record {name} in the same run first"
        raise SystemExit(message)
    return answer


def _created(name: str, path: str, key: str, value: str) -> Lookup:
    """Look up an object an earlier recording created, or (on a run again) the one it made."""

    def lookup(recorder: Recorder) -> str:
        answer = recorder.answers.get(name)
        if isinstance(answer, dict) and "id" in answer:
            return str(answer["id"])
        for item in recorder.call("GET", path):
            if item[key] == value:
                return str(item["id"])
        message = f"{name} made nothing at {path}"
        raise SystemExit(message)

    return lookup


def _amount_field(recorder: Recorder) -> str:
    """Look up an amount field the synthetic documents fill."""
    for item in recorder.call("GET", "/fields"):
        if item["data_type"] == "amount":
            return str(item["id"])
    message = "no amount field: seed the synthetic documents first"
    raise SystemExit(message)


def _job(recorder: Recorder) -> str:
    """Look up a job that is done (retrying it is refused)."""
    page = recorder.call("GET", "/jobs", params={"state": "done", "limit": 1})
    return str(page["items"][0]["id"])


def _open(part: str) -> Lookup:
    """Look up a part of the first open identifier that has a contact."""

    def lookup(recorder: Recorder) -> str:
        page = recorder.call("GET", "/identifiers/open", params={"limit": 50})
        item = next(item for item in page["items"] if item["contacts"])
        return str(item["contacts"][0]["id"] if part == "contact" else item[part])

    return lookup


def _tag(name: str, scope: str) -> Lookup:
    """Look up a tag of a scope by its name, made on the first run."""

    def lookup(recorder: Recorder) -> str:
        for tag in recorder.call("GET", "/tags", params={"scope": scope}):
            if tag["name"] == name:
                return str(tag["id"])
        return str(recorder.call("POST", "/tags", json={"name": name, "scope": scope})["id"])

    return lookup


def _yellow(recorder: Recorder) -> str:
    """Look up the yellow document with two open questions, taken over on the first run.

    Taken over from another system with a review of its contact and of its type, it stands in
    the inbox once under each of the two questions.
    """
    page = recorder.call("GET", "/inbox", params={"tab": "review", "limit": 100})
    for item in page["items"]:
        if item["document"]["title"] == YELLOW["title"]:
            return str(item["document"]["id"])
    document = recorder.upload(
        "review.pdf",
        pdf("Muster Rueckfrage 2025"),
        channel="migration",
        metadata=json.dumps(YELLOW),
    )
    recorder.settle(document)
    return document


def _inbox_limit(recorder: Recorder) -> str:
    """Return a page size whose first page of the open inbox ends among the red documents.

    The next page then reaches into the questions of the yellow document.
    """
    recorder.settle(recorder.value("yellow"))
    red = recorder.call("GET", "/inbox/summary")["groups"].get("intervene", 0)
    if red < 2:
        message = f"{red} red documents: the first page would not end among them"
        raise SystemExit(message)
    return str(max(2, red - 1))


def _confirmed(recorder: Recorder) -> str:
    """Confirm the yellow document with a contact and a type; it then stands under done."""
    document = recorder.value("yellow")
    changes = {
        "contact_id": recorder.value("contact"),
        "document_type_id": recorder.value("document_type"),
    }
    recorder.call("POST", f"/documents/{document}/confirm", json={"changes": changes})
    return document


def _twin(recorder: Recorder) -> str:
    """Upload the file of the deleted document again: it comes in red, its file in the trash."""
    document = recorder.upload(*UPLOAD)
    recorder.settle(document)
    return document


def _trashed(recorder: Recorder) -> str:
    """Put the accepted twin in the trash, to restore it or to delete it for good."""
    document = recorder.value("twin_accepted")
    recorder.settle(document)
    recorder.call("DELETE", f"/documents/{document}")
    return document


def _series(recorder: Recorder) -> str:
    """Look up the oldest document that stands in a series."""
    page = recorder.call("GET", "/documents", params={"sort": "created_at", "limit": 100})
    for item in page["items"]:
        if recorder.call("GET", f"/documents/{item['id']}/series", params=TZ):
            return str(item["id"])
    message = "no document stands in a series"
    raise SystemExit(message)


def _day(days: int) -> Lookup:
    """Return the day so many days after today, in UTC: the time zone of the instance."""

    def lookup(_: Recorder) -> str:
        return (datetime.now(UTC).date() + timedelta(days=days)).isoformat()

    return lookup


def _finished_bulk(recorder: Recorder) -> str:
    """Look up the change of a tab of the inbox once it is through: no job runs or is due."""
    recorder.idle()
    return str(_earlier(recorder, "documents_bulk_tab")["id"])


def _filing_rule(recorder: Recorder) -> str:
    """Look up the rule that files into a space with a rule of its own, made on the first run.

    Switched off: it is only previewed.
    """
    for rule in recorder.call("GET", "/rules", params={"include_disabled": "true"}):
        if rule["name"] == FILING_RULE["name"]:
            return str(rule["id"])
    space = recorder.value("space")
    recorder.call("POST", "/rules", json=recorder.fill({**ARRIVAL_RULE, "space_id": space}))
    action = {"type": "set_space", "space_id": space}
    rule = recorder.call("POST", "/rules", json={**FILING_RULE, "actions": [action]})
    return str(rule["id"])


def _computed(recorder: Recorder) -> str:
    """Look up the template field once Lekto has computed it: no job runs or is due."""
    field_id = recorder.value("template_field")
    recorder.idle()
    return field_id


def _reviewed(recorder: Recorder) -> str:
    """Apply the rule that asks a review to the other document; return the document.

    Applied, a rule asks its review of the document outside processing: it keeps its lane.
    """
    rule = recorder.value("review_rule")
    document = recorder.value("other_document")
    version = recorder.call("GET", f"/rules/{rule}")["version"]
    request = {"version": version, "document_ids": [document], "accept_conflicts": []}
    recorder.call("POST", f"/rules/{rule}/apply", json=request)
    recorder.idle()
    return document


def _cursor(name: str) -> Lookup:
    """Look up the cursor to the page after an earlier recording's."""

    def lookup(recorder: Recorder) -> str:
        answer = _earlier(recorder, name)
        if answer["next_cursor"] is None:
            message = f"{name} has no page after it"
            raise SystemExit(message)
        return str(answer["next_cursor"])

    return lookup


def _named(recorder: Recorder, path: str, name: str, **values: Any) -> str:
    """Return the id of the object with a name at a path, made with ``values`` on the first run."""
    for item in recorder.call("GET", path):
        if item["name"] == name:
            return str(item["id"])
    return str(recorder.call("POST", path, json={"name": name, **values})["id"])


def _corrected(recorder: Recorder) -> str:
    """Look up a document Lekto relates to four others by itself, taken over on the first run.

    A corrected statement of a month answers a letter, stands under a contract, and a reminder
    names its number: each relation rests on something else.
    """
    contact = _named(recorder, "/contacts", "Muster Matter")
    page = recorder.call("GET", "/documents", params={"contact_id": contact, "limit": 100})
    made = {item["title"]: str(item["id"]) for item in page["items"]}
    types = {
        "contract": _named(recorder, "/document-types", "Muster Contract", relation_target=True),
        "letter": _named(recorder, "/document-types", "Muster Letter"),
        "statement": _named(recorder, "/document-types", "Muster Statement"),
    }
    period = _named(
        recorder,
        "/fields",
        "Muster Period",
        data_type="period",
        assignment="manual",
        document_type_ids=[types["statement"]],
    )
    for title, kind, day, facts in MATTER:
        if title in made:
            continue
        metadata = {
            "title": title,
            "contact_id": contact,
            "document_type_id": types[kind],
            "document_date": day,
            "fields": {period: FEBRUARY} if kind == "statement" else {},
        }
        made[title] = recorder.upload(
            f"{title.lower().replace(' ', '-')}.pdf",
            pdf(title),
            channel="migration",
            metadata=json.dumps(metadata),
        )
        recorder.settle(made[title])
        for fact, value in facts.items():
            decision = {"action": "add", "kind": fact, "value": value}
            recorder.call("POST", f"/documents/{made[title]}/facts/decisions", json=decision)
    recorder.idle()
    return made["Muster Correction"]


def _catalog_field(recorder: Recorder) -> str:
    """Look up the first English preset of a field in the catalog."""
    paths = sorted(
        entry["path"]
        for entry in recorder.call("GET", "/presets")
        if entry["kind"] == "field" and entry["language"] == "en"
    )
    if not paths:
        message = "the catalog holds no English field"
        raise SystemExit(message)
    return str(paths[0])


LOOKUPS: dict[str, Lookup] = {
    "document": _document,
    "other_document": _other_document,
    "kind": _identifier("kind"),
    "value": _identifier("value"),
    "ref": _ref,
    "space": _space,
    "contact": _of_document("contact_id"),
    "document_type": _of_document("document_type_id"),
    "uploaded": _answer("documents_upload"),
    "finished_bulk": _finished_bulk,
    "conditions_ref": lambda recorder: str(_earlier(recorder, "documents_conditions_ref")["ref"]),
    "open_kind": _open("kind"),
    "open_value": _open("value"),
    "open_ref": _open("ref"),
    "open_contact": _open("contact"),
    "new_user": _created("users_create", "/users", "username", "jane"),
    "new_space": _created("spaces_create", "/spaces", "name", "Muster Household"),
    "new_contact": _created("contacts_create", "/contacts", "name", "Muster Bakery"),
    "amount_field": _amount_field,
    "new_field": _created("fields_create", "/fields", "name", "Muster Number"),
    "new_type": _created("document_types_create", "/document-types", "name", "Muster Policy"),
    "new_tag": _created("tags_create", "/tags", "name", "Muster Tag"),
    "new_lens": _created("lenses_create", "/lenses", "name", "Muster Lens"),
    "filing_rule": _filing_rule,
    "new_rule": _created("rules_create", "/rules?include_disabled=true", "name", "Muster Rule"),
    "rule_tag": _tag("Muster Rule Tag", "document"),
    "branching_rule": _created(
        "rules_create_branching", "/rules?include_disabled=true", "name", "Muster Branching Rule"
    ),
    "fact_lens": _created("lenses_create_facts", "/lenses", "name", "Muster Fact Lens"),
    "application": _answer("rules_apply"),
    "new_mailbox": _created("mailboxes_create", "/mailboxes", "name", "Muster Mailbox"),
    "oauth_mailbox": _created(
        "mailboxes_create_oauth", "/mailboxes", "name", "Muster OAuth Mailbox"
    ),
    "new_mail_rule": _created("mail_rules_create", "/mail-rules", "name", "Muster Mail Rule"),
    "new_folder": _created("intake_folders_create", "/intake-folders", "name", "Muster Folder"),
    "new_folder_rule": _created(
        "folder_rules_create", "/folder-rules", "name", "Muster Folder Rule"
    ),
    "new_webhook": _created("webhooks_create", "/webhooks", "name", "Muster Hook"),
    "new_device": _created("push_add_device", "/push/devices", "name", "Muster Phone"),
    "job": _job,
    "me": lambda recorder: str(recorder.call("GET", "/auth/me")["user"]["id"]),
    "role": lambda recorder: str(recorder.call("GET", "/roles")[0]["id"]),
    "proposal": _answer("proposals_create"),
    "season_tag": _tag("Muster Season 2025", "document"),
    "season_child": _created("tags_create_child", "/tags", "name", "Muster Receipts 2025"),
    "topic_tag": _tag("Muster Topic", "topic"),
    "yellow": _yellow,
    "inbox_limit": _inbox_limit,
    "inbox_cursor": _cursor("inbox_page_grouped"),
    "inbox_cursor_next": _cursor("inbox_page_grouped_next"),
    "confirmed": _confirmed,
    "done_cursor": _cursor("inbox_page_done"),
    "twin_discarded": _twin,
    "twin_accepted": _twin,
    "trashed": _trashed,
    "purged": _trashed,
    "series_document": _series,
    "today": _day(0),
    "next_week": _day(7),
    "template_field": _created("fields_create_template", "/fields", "name", "Muster Due Date"),
    "computed_field": _computed,
    "dated_rule": _created(
        "rules_create_dated", "/rules?include_disabled=true", "name", "Muster Date Rule"
    ),
    "review_rule": _created(
        "rules_create_review", "/rules?include_disabled=true", "name", "Muster Review Rule"
    ),
    "reviewed": _reviewed,
    "catalog_field": _catalog_field,
    "corrected": _corrected,
}

# The metadata of the yellow document: a person is to decide its contact and its type.
YELLOW = {
    "title": "Muster Review",
    "document_date": "2025-03-14",
    "review": [
        {"reason": "Two senders on the first page", "field": "contact"},
        {"reason": "Invoice or reminder?", "field": "document_type"},
    ],
}

FEBRUARY = {"start": "2025-02-01", "end": "2025-02-28"}
# The documents of one matter, in the order they come in: title, type, date, and the facts a
# person adds, as Lekto reads none in a document taken over.
MATTER: tuple[tuple[str, str, str, dict[str, str]], ...] = (
    ("Muster Agreement", "contract", "2024-01-02", {}),
    ("Muster Statement", "statement", "2025-03-03", {}),
    ("Muster Objection", "letter", "2025-03-14", {}),
    (
        "Muster Correction",
        "statement",
        "2025-04-02",
        {"letter_date": "2025-03-14", "invoice_number": "MU-2025-0402"},
    ),
    ("Muster Reminder", "letter", "2025-05-05", {"invoice_number": "MU-2025-0402"}),
)

MAILBOX = {
    "name": "Muster Mailbox",
    "host": "imap.example.com",
    "port": 993,
    "security": "tls",
    "username": "jane@example.com",
    "password": "made-up-password",
    "enabled": False,
}
OAUTH_MAILBOX = {
    "name": "Muster OAuth Mailbox",
    "username": "jane@example.com",
    "oauth": {
        "provider": "google",
        "client_id": "made-up-client",
        "client_secret": "made-up-secret",
    },
    "enabled": False,
}
# Documents without a relation that came neither by mail nor from a folder.
CONDITIONS = {
    "all": [
        {"field": "relation", "op": "missing"},
        {
            "any": [
                {"field": "channel", "op": "is", "value": "mail"},
                {"field": "channel", "op": "is", "value": "folder"},
            ],
            "not": True,
        },
    ]
}
# Switched off; nothing lies at its path in the container.
FOLDER = {"name": "Muster Folder", "path": "/intake/muster", "enabled": False}
FOLDER_CONDITIONS = {"all": [{"field": "file_type", "op": "is", "value": "pdf"}]}
FOLDER_RULE = {
    "folder_id": "{new_folder}",
    "name": "Muster Folder Rule",
    "user_id": "{me}",
    "conditions": FOLDER_CONDITIONS,
}
TZ = {"tz": "Europe/Berlin"}
MAIL_CONDITIONS = {"all": [{"field": "sender", "op": "ends_with", "value": "@muster.example"}]}

RULE = {
    "name": "Muster Rule",
    "priority": 100,
    "scope": "global",
    "triggers": ["ingest", "change"],
    "conditions": {"all": [{"field": "text", "op": "contains", "value": "Muster"}]},
    "actions": [{"type": "add_tags", "tag_ids": ["{rule_tag}"]}],
}

# Switched off: a rule of any condition and a step that ends it unless its conditions hold.
BRANCHING_RULE = {
    "name": "Muster Branching Rule",
    "priority": 110,
    "scope": "global",
    "enabled": False,
    "triggers": ["change"],
    "conditions": {
        "any": [
            {"field": "text", "op": "contains", "value": "Muster"},
            {"field": "channel", "op": "is", "value": "api"},
        ]
    },
    "actions": [
        {
            "type": "condition",
            "conditions": {"all": [{"field": "text", "op": "contains", "value": "Rechnung"}]},
        },
        {"type": "add_tags", "tag_ids": ["{rule_tag}"]},
    ],
}

# The documents the synthetic ones are: taken over from another system.
MIGRATED = {"all": [{"field": "channel", "op": "is", "value": "migration"}]}
# Switched off: by the day of a resubmission it notifies, resubmits a month on and hides.
DATED_RULE = {
    "name": "Muster Date Rule",
    "priority": 120,
    "scope": "global",
    "enabled": False,
    "triggers": ["date"],
    "date": {"base": "resubmission"},
    "conditions": MIGRATED,
    "actions": [
        {"type": "notify", "title": "{{ title }}", "text": "Due on {{ trigger.day }}"},
        {
            "type": "set_resubmission",
            "date": {"base": "run_day", "shift": {"count": 1, "unit": "months"}},
            "note": "Look again",
        },
        {"type": "hide"},
    ],
}
# Switched off: files into a space, whose own rule tags what arrives there.
FILING_RULE = {
    "name": "Muster Filing Rule",
    "priority": 125,
    "scope": "global",
    "enabled": False,
    "triggers": ["change"],
    "conditions": MIGRATED,
}
ARRIVAL_RULE = {
    "name": "Muster Arrival Rule",
    "priority": 100,
    "scope": "space",
    "triggers": ["ingest", "change"],
    "conditions": MIGRATED,
    "actions": [{"type": "add_tags", "tag_ids": ["{rule_tag}"]}],
}
# Asks a review on a change; applied to a document, it asks it outside processing.
REVIEW_RULE = {
    "name": "Muster Review Rule",
    "priority": 130,
    "scope": "global",
    "triggers": ["change"],
    "conditions": MIGRATED,
    "actions": [{"type": "force_review", "reason": "check the contract term of {{ contact }}"}],
}
# A template field: the day 14 days after the document's date.
TEMPLATE_FIELD = {
    "name": "Muster Due Date",
    "data_type": "date",
    "assignment": "template",
    "template": "{{ document_date | shift: '14 days' }}",
    "document_type_ids": ["{document_type}"],
}
# Ten years from the document's date, to the end of that year.
TEN_YEARS = {"base": "document_date", "shift": {"count": 10, "unit": "years"}, "end_of": "year"}

DOCUMENT = "/documents/{document}"
UPLOADED = "/documents/{uploaded}"
# The titles the recordings of the event stream give the document in turn.
TITLES = ("Stromabrechnung 2023-2024", "Stromabrechnung 2023/2024")
# Uploaded once, and once more as a duplicate of the first.
UPLOAD = ("documents_upload.pdf", pdf("Muster Versicherung 12345"))
# The example device of Lekto's description.
PUSH_DEVICE = {
    "endpoint": "https://web.push.apple.com/QGuQyavXutnMH9Byyn6xHn",
    "keys": {
        "auth": "BTBZMqHH6r4Tts7J_aSIgg",
        "p256dh": (
            "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4"
            "bjyPjs7Vd8pZGH6SRpkNtoIAiw4"
        ),
    },
    "name": "Muster Phone",
    "locale": "en",
}

# A preset as a person pastes it: a type in a group of types, a field of the type, and a setting
# Lekto does not know, which the preview leaves out with its reason.
PRESET = """\
document_types:
  - name: Muster Preset Type
    description: A made-up type of the snapshot.
    groups: [Muster Preset Group]
    shelf: 3
fields:
  - name: Muster Preset Amount
    data_type: amount
    document_types: [Muster Preset Type]
tags:
  - name: Muster Preset Group
    scope: document_type
"""

RECORDINGS: list[Recording] = [
    Recording("auth_me", "GET", "/auth/me", "/auth/me"),
    Recording("auth_me_unauthorized", "GET", "/auth/me", "/auth/me", token=NOT_ISSUED, status=401),
    Recording("health", "GET", "/health", "/health"),
    Recording("version_get", "GET", "/version", "/version"),
    Recording("configuration_get", "GET", "/configuration", "/configuration"),
    Recording("documents_page", "GET", "/documents", "/documents", params={"limit": 5}),
    Recording(
        "documents_page_refused",
        "GET",
        "/documents",
        "/documents",
        params={"limit": 100000},
        status=422,
    ),
    Recording(
        "documents_order",
        "GET",
        "/documents/order",
        "/documents/order",
        params={"sort": "document_date", "in_inbox": "false"},
    ),
    Recording("documents_count", "GET", "/documents/count", "/documents/count"),
    Recording("documents_facets", "GET", "/documents/facets", "/documents/facets"),
    Recording(
        "documents_sums",
        "GET",
        "/documents/sums",
        "/documents/sums",
        params={"sum_field_id": ["{amount_field}"]},
    ),
    Recording(
        "documents_page_in_inbox",
        "GET",
        "/documents",
        "/documents",
        params={"limit": 5, "in_inbox": "true"},
    ),
    Recording(
        "documents_page_in_inbox_all_users",
        "GET",
        "/documents",
        "/documents",
        params={"limit": 5, "in_inbox": "true", "all_users": "true"},
    ),
    Recording(
        "documents_page_not_in_inbox",
        "GET",
        "/documents",
        "/documents",
        params={"limit": 5, "in_inbox": "false"},
    ),
    Recording(
        "documents_page_not_in_inbox_all_users",
        "GET",
        "/documents",
        "/documents",
        params={"limit": 5, "in_inbox": "false", "all_users": "true"},
    ),
    Recording(
        "documents_count_in_inbox",
        "GET",
        "/documents/count",
        "/documents/count",
        params={"in_inbox": "true"},
    ),
    Recording(
        "documents_count_in_inbox_all_users",
        "GET",
        "/documents/count",
        "/documents/count",
        params={"in_inbox": "true", "all_users": "true"},
    ),
    Recording(
        "documents_count_not_in_inbox",
        "GET",
        "/documents/count",
        "/documents/count",
        params={"in_inbox": "false"},
    ),
    Recording(
        "documents_count_not_in_inbox_all_users",
        "GET",
        "/documents/count",
        "/documents/count",
        params={"in_inbox": "false", "all_users": "true"},
    ),
    Recording(
        "documents_count_left_out",
        "GET",
        "/documents/count",
        "/documents/count",
        params={"not_contact_id": ["{contact}"]},
    ),
    Recording(
        "documents_count_without",
        "GET",
        "/documents/count",
        "/documents/count",
        params={"contact_id": ["{contact}"], "without": ["contact"]},
    ),
    Recording(
        "documents_conditions_ref",
        "POST",
        "/documents/conditions",
        "/documents/conditions",
        json={"conditions": CONDITIONS},
    ),
    Recording(
        "documents_conditions",
        "GET",
        "/documents/conditions/{conditions_ref}",
        "/documents/conditions/{ref}",
    ),
    Recording(
        "documents_page_conditions",
        "GET",
        "/documents",
        "/documents",
        params={"limit": 5, "conditions": "{conditions_ref}"},
    ),
    Recording("documents_stream", "GET", "/documents/stream", "/documents/stream"),
    Recording(
        "documents_stream_in_inbox",
        "GET",
        "/documents/stream",
        "/documents/stream",
        params={"in_inbox": "true"},
    ),
    Recording("documents_get", "GET", DOCUMENT, "/documents/{id}"),
    Recording(
        "documents_get_missing", "GET", f"/documents/{MISSING}", "/documents/{id}", status=404
    ),
    Recording(
        "documents_text", "GET", DOCUMENT + "/text", "/documents/{id}/text", params={"limit": 400}
    ),
    Recording("documents_structure", "GET", DOCUMENT + "/structure", "/documents/{id}/structure"),
    Recording("documents_log", "GET", DOCUMENT + "/log", "/documents/{id}/log"),
    Recording("documents_facts", "GET", DOCUMENT + "/facts", "/documents/{id}/facts"),
    Recording(
        "documents_place",
        "GET",
        DOCUMENT + "/places/{kind}/{ref}",
        "/documents/{id}/places/{kind}/{ref}",
    ),
    Recording("documents_files", "GET", DOCUMENT + "/files", "/documents/{id}/files"),
    Recording("documents_reading", "GET", DOCUMENT + "/reading", "/documents/{id}/reading"),
    Recording("documents_review", "GET", DOCUMENT + "/review", "/documents/{id}/review"),
    Recording("documents_origin", "GET", DOCUMENT + "/origin", "/documents/{id}/origin"),
    Recording(
        "documents_exchanges",
        "GET",
        DOCUMENT + "/exchanges/fields",
        "/documents/{id}/exchanges/{node}",
    ),
    Recording(
        "documents_dry_run",
        "POST",
        DOCUMENT + "/dry-run",
        "/documents/{id}/dry-run",
        json={"title": "Stromabrechnung 2023/2024"},
    ),
    Recording(
        "search_page",
        "POST",
        "/documents/search",
        "/documents/search",
        params={"limit": 5},
        json={"q": "Strom"},
    ),
    Recording(
        "search_places",
        "POST",
        DOCUMENT + "/search-places",
        "/documents/{id}/search-places",
        json={"q": "Strom"},
    ),
    Recording("search_status", "GET", "/search/status", "/search/status"),
    Recording("search_check", "POST", "/search/check", "/search/check"),
    Recording("search_warm", "POST", "/documents/search/warm", "/documents/search/warm"),
    Recording("relations_get", "GET", DOCUMENT + "/relations", "/documents/{id}/relations"),
    Recording(
        "relations_add",
        "POST",
        DOCUMENT + "/relations",
        "/documents/{id}/relations",
        json={"document_id": "{other_document}"},
    ),
    Recording(
        "relations_remove",
        "DELETE",
        DOCUMENT + "/relations/{other_document}",
        "/documents/{id}/relations/{other_id}",
    ),
    Recording(
        "documents_update",
        "PATCH",
        DOCUMENT,
        "/documents/{id}",
        json={"title": "Stromabrechnung 2023/2024"},
    ),
    Recording("documents_mark_seen", "PUT", DOCUMENT + "/seen", "/documents/{id}/seen"),
    Recording("documents_mark_new", "DELETE", DOCUMENT + "/seen", "/documents/{id}/seen"),
    # Resubmitted today, then later; kept until a day; hidden: each let go of again.
    Recording(
        "documents_set_resubmission",
        "PUT",
        DOCUMENT + "/resubmission",
        "/documents/{id}/resubmission",
        json={"day": "{today}", "note": "Kündigung prüfen"},
    ),
    Recording(
        "documents_resubmission",
        "GET",
        DOCUMENT + "/resubmission",
        "/documents/{id}/resubmission",
    ),
    Recording(
        "documents_resubmit_later",
        "POST",
        DOCUMENT + "/resubmission/later",
        "/documents/{id}/resubmission/later",
        json={"day": "{next_week}"},
    ),
    Recording(
        "documents_set_retention",
        "PUT",
        DOCUMENT + "/retention",
        "/documents/{id}/retention",
        json={"until": "2036-12-31"},
    ),
    Recording("documents_retention", "GET", DOCUMENT + "/retention", "/documents/{id}/retention"),
    Recording("documents_hide", "PUT", DOCUMENT + "/hidden", "/documents/{id}/hidden"),
    Recording(
        "documents_page_hidden",
        "GET",
        "/documents",
        "/documents",
        params={"limit": 5, "hidden": "true"},
    ),
    Recording(
        "documents_count_resubmission",
        "GET",
        "/documents/count",
        "/documents/count",
        params={"resubmission": "true", "hidden": "any"},
    ),
    Recording(
        "documents_count_expired",
        "GET",
        "/documents/count",
        "/documents/count",
        params={"expired": "true"},
    ),
    Recording("documents_unhide", "DELETE", DOCUMENT + "/hidden", "/documents/{id}/hidden"),
    Recording(
        "documents_delete_retention",
        "DELETE",
        DOCUMENT + "/retention",
        "/documents/{id}/retention",
    ),
    Recording(
        "documents_delete_resubmission",
        "DELETE",
        DOCUMENT + "/resubmission",
        "/documents/{id}/resubmission",
    ),
    Recording(
        "documents_confirm_refused",
        "POST",
        DOCUMENT + "/confirm",
        "/documents/{id}/confirm",
        json={},
        status=409,
    ),
    Recording("documents_retry", "POST", DOCUMENT + "/retry", "/documents/{id}/retry", status=409),
    Recording(
        "documents_vision", "POST", DOCUMENT + "/vision", "/documents/{id}/vision", status=409
    ),
    Recording(
        "documents_decide_fact",
        "POST",
        DOCUMENT + "/facts/decisions",
        "/documents/{id}/facts/decisions",
        json={"action": "reject", "kind": "{kind}", "value": "{value}"},
    ),
    Recording(
        "documents_withdraw_fact",
        "POST",
        DOCUMENT + "/facts/decisions",
        "/documents/{id}/facts/decisions",
        json={"action": "withdraw", "kind": "{kind}", "value": "{value}"},
    ),
    Recording(
        "documents_reprocess",
        "POST",
        DOCUMENT + "/reprocess",
        "/documents/{id}/reprocess",
        json={"from_node": "relate"},
    ),
    Recording("documents_upload", "POST", "/documents", "/documents", upload=UPLOAD),
    Recording(
        "documents_upload_duplicate", "POST", "/documents", "/documents", upload=UPLOAD, status=409
    ),
    Recording(
        "documents_upload_too_large",
        "POST",
        "/documents",
        "/documents",
        upload=("documents_upload_too_large.pdf", pdf("Muster Versicherung") + bytes(TOO_LARGE)),
        status=413,
    ),
    Recording(
        "documents_upload_empty",
        "POST",
        "/documents",
        "/documents",
        upload=("documents_upload_empty.pdf", b""),
        status=422,
    ),
    Recording(
        "documents_upload_unsupported",
        "POST",
        "/documents",
        "/documents",
        upload=("documents_upload_unsupported.txt", b"Muster Versicherung 12345\n"),
        status=415,
    ),
    Recording(
        "documents_add_version",
        "POST",
        UPLOADED + "/versions",
        "/documents/{id}/versions",
        upload=("documents_add_version.pdf", pdf("Muster Versicherung 12345, zweite Fassung")),
        settle="uploaded",
    ),
    Recording(
        "documents_edit_pages",
        "POST",
        UPLOADED + "/edit/pages",
        "/documents/{id}/edit/pages",
        upload=("documents_edit_pages.pdf", pdf("Muster Versicherung, Anlage")),
        settle="uploaded",
    ),
    Recording(
        "documents_edit",
        "POST",
        UPLOADED + "/edit",
        "/documents/{id}/edit",
        data={"parts": json.dumps([{"pages": [{"page": 1, "rotate": 90}], "replaces": True}])},
        settle="uploaded",
    ),
    Recording(
        "documents_confirm_open_fields",
        "POST",
        UPLOADED + "/confirm",
        "/documents/{id}/confirm",
        json={"changes": {"title": "Muster Versicherung"}},
        settle="uploaded",
        status=422,
    ),
    Recording(
        "documents_confirm",
        "POST",
        UPLOADED + "/confirm",
        "/documents/{id}/confirm",
        json={
            "changes": {
                "title": "Muster Versicherung",
                "contact_id": "{contact}",
                "document_type_id": "{document_type}",
                "document_date": "2026-10-01",
            }
        },
    ),
    Recording(
        "documents_move",
        "POST",
        UPLOADED + "/move",
        "/documents/{id}/move",
        json={"space_id": "{space}"},
        settle="uploaded",
    ),
    Recording(
        "documents_bulk",
        "POST",
        "/documents/bulk",
        "/documents/bulk",
        json={"document_ids": ["{uploaded}"], "action": {"kind": "confirm"}},
        settle="uploaded",
    ),
    # What nobody deleted cannot be restored: each document is skipped, with why.
    Recording(
        "documents_bulk_tab",
        "POST",
        "/documents/bulk",
        "/documents/bulk",
        params={"inbox_tab": "intervene"},
        json={"action": {"kind": "restore"}},
    ),
    Recording(
        "documents_bulk_progress",
        "GET",
        "/documents/bulk/{finished_bulk}",
        "/documents/bulk/{id}",
    ),
    Recording(
        "documents_bulk_set_field",
        "POST",
        "/documents/bulk",
        "/documents/bulk",
        json={
            "document_ids": ["{uploaded}"],
            "action": {
                "kind": "set_field",
                "field_id": "{amount_field}",
                "value": {"amount": "12.50", "currency": "EUR"},
            },
        },
        settle="uploaded",
    ),
    Recording("documents_delete", "DELETE", UPLOADED, "/documents/{id}", settle="uploaded"),
    # The trash: the deleted document, its file uploaded again (red twins), one twin restored
    # and deleted for good.
    Recording("trash_page", "GET", "/documents/trash", "/documents/trash", params={"limit": 5}),
    Recording("trash_count", "GET", "/documents/trash/count", "/documents/trash/count"),
    Recording(
        "documents_discard",
        "POST",
        "/documents/{twin_discarded}/discard",
        "/documents/{id}/discard",
    ),
    Recording(
        "documents_accept", "POST", "/documents/{twin_accepted}/accept", "/documents/{id}/accept"
    ),
    Recording("trash_restore", "POST", "/documents/{trashed}/restore", "/documents/{id}/restore"),
    # Out of the inbox again, which the recordings below count on.
    Recording("trash_purge", "DELETE", "/documents/trash/{purged}", "/documents/trash/{id}"),
    Recording(
        "trash_restore_refused",
        "POST",
        DOCUMENT + "/restore",
        "/documents/{id}/restore",
        status=409,
    ),
    Recording(
        "documents_series",
        "GET",
        "/documents/{series_document}/series",
        "/documents/{id}/series",
        params=TZ,
    ),
    Recording("fact_kinds_list", "GET", "/fact-kinds", "/fact-kinds"),
    Recording("search_reindex", "POST", "/search/reindex", "/search/reindex"),
    Recording(
        "open_identifiers_page", "GET", "/identifiers/open", "/identifiers/open", {"limit": 5}
    ),
    Recording(
        "open_identifiers_search",
        "POST",
        "/identifiers/open/search",
        "/identifiers/open/search",
        {"limit": 5},
        json={"q": "FernNetz"},
    ),
    Recording(
        "open_identifiers_summary", "GET", "/identifiers/open/summary", "/identifiers/open/summary"
    ),
    Recording(
        "open_identifiers_get",
        "GET",
        "/identifiers/open/{open_kind}/{open_ref}",
        "/identifiers/open/{kind}/{ref}",
    ),
    Recording(
        "identifiers_ref",
        "POST",
        "/identifiers/refs",
        "/identifiers/refs",
        json={"kind": "{kind}", "value": "{value}"},
    ),
    Recording(
        "identifiers_value",
        "GET",
        "/identifiers/refs/{kind}/{ref}",
        "/identifiers/refs/{kind}/{ref}",
    ),
    Recording(
        "identifiers_places",
        "GET",
        "/identifiers/places/{kind}/{ref}",
        "/identifiers/places/{kind}/{ref}",
    ),
    Recording(
        "open_identifiers_decide",
        "POST",
        "/identifiers/open/decisions",
        "/identifiers/open/decisions",
        json={
            "decisions": [
                {
                    "kind": "{open_kind}",
                    "value": "{open_value}",
                    "action": "confirm",
                    "contact_id": "{open_contact}",
                }
            ]
        },
    ),
    Recording(
        "open_identifiers_confirm_recommended",
        "POST",
        "/identifiers/open/recommended",
        "/identifiers/open/recommended",
    ),
    # Users; on a run again, creating Jane Doe answers 409.
    Recording("users_list", "GET", "/users", "/users"),
    Recording(
        "users_create",
        "POST",
        "/users",
        "/users",
        json={"username": "jane", "display_name": "Jane Doe", "role": "user"},
    ),
    Recording("users_get", "GET", "/users/{new_user}", "/users/{id}"),
    Recording("users_update", "PATCH", "/users/{new_user}", "/users/{id}", json={"role": "user"}),
    Recording("users_profile", "GET", "/users/{new_user}/profile", "/users/{id}/profile"),
    Recording(
        "users_update_profile",
        "PATCH",
        "/users/{new_user}/profile",
        "/users/{id}/profile",
        json={"display_name": "Jane Doe"},
    ),
    # A token sets only the display name, the e-mail address and the aliases of a profile.
    Recording(
        "users_update_profile_refused",
        "PATCH",
        "/users/{new_user}/profile",
        "/users/{id}/profile",
        json={"birth_date": "1990-05-04"},
        status=403,
    ),
    Recording("users_removal", "GET", "/users/{new_user}/removal", "/users/{id}/removal"),
    Recording("roles_list", "GET", "/roles", "/roles"),
    Recording("roles_get", "GET", "/roles/{role}", "/roles/{id}"),
    Recording("spaces_list", "GET", "/spaces", "/spaces"),
    Recording("spaces_intake", "GET", "/intake-spaces", "/intake-spaces"),
    Recording(
        "spaces_create",
        "POST",
        "/spaces",
        "/spaces",
        json={"name": "Muster Household", "description": "Made up for the snapshot"},
    ),
    Recording("spaces_get", "GET", "/spaces/{new_space}", "/spaces/{id}"),
    Recording(
        "spaces_update",
        "PATCH",
        "/spaces/{new_space}",
        "/spaces/{id}",
        json={"description": "Shared documents"},
    ),
    Recording(
        "spaces_set_member",
        "PUT",
        "/spaces/{new_space}/members/{new_user}",
        "/spaces/{id}/members/{user_id}",
        json={"role": "edit"},
    ),
    Recording(
        "spaces_remove_member",
        "DELETE",
        "/spaces/{new_space}/members/{new_user}",
        "/spaces/{id}/members/{user_id}",
    ),
    Recording("spaces_delete", "DELETE", "/spaces/{new_space}", "/spaces/{id}"),
    Recording("contacts_list", "GET", "/contacts", "/contacts", params={"document_counts": "true"}),
    # Any document's id serves as from_document_id, here and below.
    Recording(
        "contacts_create",
        "POST",
        "/contacts",
        "/contacts",
        json={
            "name": "Muster Bakery",
            "aliases": ["Bakery Muster"],
            "from_document_id": "{document}",
        },
    ),
    Recording("contacts_get", "GET", "/contacts/{new_contact}", "/contacts/{id}"),
    Recording(
        "contacts_update",
        "PATCH",
        "/contacts/{new_contact}",
        "/contacts/{id}",
        json={"aliases": ["Muster Bakehouse"]},
    ),
    Recording(
        "contacts_attach_identifier",
        "POST",
        "/contacts/{new_contact}/identifiers",
        "/contacts/{id}/identifiers",
        json={"kind": "customer_number", "value": "12345", "from_document_id": "{document}"},
    ),
    Recording(
        "contacts_upload_logo",
        "PUT",
        "/contacts/{new_contact}/logo",
        "/contacts/{id}/logo",
        upload=("logo.png", png()),
    ),
    Recording(
        "contacts_delete_logo", "DELETE", "/contacts/{new_contact}/logo", "/contacts/{id}/logo"
    ),
    Recording(
        "contacts_fetch_logo",
        "POST",
        "/contacts/{new_contact}/logo/fetch",
        "/contacts/{id}/logo/fetch",
        status=503,
    ),
    Recording(
        "contacts_fetch_logos", "POST", "/contacts/logos/fetch", "/contacts/logos/fetch", status=503
    ),
    Recording("contacts_delete", "DELETE", "/contacts/{new_contact}", "/contacts/{id}"),
    Recording("fields_list", "GET", "/fields", "/fields"),
    Recording(
        "fields_create",
        "POST",
        "/fields",
        "/fields",
        json={"name": "Muster Number", "data_type": "text", "document_type_ids": []},
    ),
    Recording("fields_get", "GET", "/fields/{new_field}", "/fields/{id}"),
    Recording("fields_values", "GET", "/fields/{amount_field}/values", "/fields/{id}/values"),
    Recording(
        "fields_document_count",
        "GET",
        "/fields/{amount_field}/documents/count",
        "/fields/{id}/documents/count",
    ),
    Recording(
        "documents_sums_refused",
        "GET",
        "/documents/sums",
        "/documents/sums",
        params={"sum_field_id": ["{new_field}"]},
        status=422,
    ),
    Recording(
        "fields_update",
        "PATCH",
        "/fields/{new_field}",
        "/fields/{id}",
        json={"description": "A made-up number"},
    ),
    # A field Lekto computes from a template, for the documents of one type.
    Recording("fields_create_template", "POST", "/fields", "/fields", json=TEMPLATE_FIELD),
    Recording(
        "fields_recompute",
        "POST",
        "/fields/{template_field}/recompute",
        "/fields/{id}/recompute",
    ),
    Recording(
        "fields_computed", "GET", "/fields/{computed_field}/computed", "/fields/{id}/computed"
    ),
    Recording(
        "fields_switch_preview",
        "POST",
        "/fields/{template_field}/switch-preview",
        "/fields/{id}/switch-preview",
        json={"template": "{{ document_date | shift: '30 days' }}"},
    ),
    Recording("fields_delete_template", "DELETE", "/fields/{template_field}", "/fields/{id}"),
    Recording(
        "document_types_list",
        "GET",
        "/document-types",
        "/document-types",
        params={"document_counts": "true"},
    ),
    Recording(
        "document_types_create",
        "POST",
        "/document-types",
        "/document-types",
        json={"name": "Muster Policy", "from_document_id": "{document}"},
    ),
    Recording("document_types_get", "GET", "/document-types/{new_type}", "/document-types/{id}"),
    Recording(
        "document_types_update",
        "PATCH",
        "/document-types/{new_type}",
        "/document-types/{id}",
        json={"description": "Insurance policies"},
    ),
    Recording(
        "document_types_update_retention",
        "PATCH",
        "/document-types/{new_type}",
        "/document-types/{id}",
        json={"retention": TEN_YEARS},
    ),
    # Of the first document's type, which holds documents: one year would leave some expired.
    Recording(
        "document_types_retention_outlook",
        "POST",
        "/document-types/{document_type}/retention-outlook",
        "/document-types/{id}/retention-outlook",
        json={"retention": {"base": "document_date", "shift": {"count": 1, "unit": "years"}}},
    ),
    Recording(
        "document_types_set_fields",
        "PUT",
        "/document-types/{new_type}/fields",
        "/document-types/{id}/fields",
        json={"fields": [{"field_id": "{new_field}", "required": False}]},
    ),
    # The type with its group and the field set above, then without the field.
    Recording(
        "document_types_export",
        "GET",
        "/document-types/{new_type}/export",
        "/document-types/{id}/export",
    ),
    Recording(
        "document_types_export_without_fields",
        "GET",
        "/document-types/{new_type}/export",
        "/document-types/{id}/export",
        params={"fields": "false"},
    ),
    Recording("fields_export", "GET", "/fields/{new_field}/export", "/fields/{id}/export"),
    # The field goes before its document type.
    Recording("fields_delete", "DELETE", "/fields/{new_field}", "/fields/{id}"),
    Recording(
        "document_types_delete", "DELETE", "/document-types/{new_type}", "/document-types/{id}"
    ),
    Recording(
        "tags_create",
        "POST",
        "/tags",
        "/tags",
        json={"name": "Muster Tag", "scope": "document"},
    ),
    Recording("tags_get", "GET", "/tags/{new_tag}", "/tags/{id}"),
    Recording("tags_update", "PATCH", "/tags/{new_tag}", "/tags/{id}", json={"color": "#0d6b6b"}),
    Recording(
        "tags_update_retention",
        "PATCH",
        "/tags/{new_tag}",
        "/tags/{id}",
        json={"retention": {"never": True}},
    ),
    Recording(
        "tags_retention_outlook",
        "POST",
        "/tags/{new_tag}/retention-outlook",
        "/tags/{id}/retention-outlook",
        json={"retention": TEN_YEARS},
    ),
    Recording("tags_export", "GET", "/tags/{new_tag}/export", "/tags/{id}/export"),
    Recording("tags_delete", "DELETE", "/tags/{new_tag}", "/tags/{id}"),
    # On a run again, creating the tag below answers 409.
    Recording(
        "tags_create_child",
        "POST",
        "/tags",
        "/tags",
        json={"name": "Muster Receipts 2025", "scope": "document", "parent_id": "{season_tag}"},
    ),
    Recording("tags_close", "PATCH", "/tags/{season_tag}", "/tags/{id}", json={"closed": True}),
    # Listed while closed: the list shows a closed tag and one below it.
    Recording("tags_list", "GET", "/tags", "/tags", params={"scope": "document"}),
    Recording("tags_get_closed_child", "GET", "/tags/{season_child}", "/tags/{id}"),
    Recording("tags_reopen", "PATCH", "/tags/{season_tag}", "/tags/{id}", json={"closed": False}),
    Recording(
        "tags_close_refused",
        "PATCH",
        "/tags/{topic_tag}",
        "/tags/{id}",
        json={"closed": True},
        status=422,
    ),
    # Proposed for the first document, then rejected.
    Recording(
        "proposals_create",
        "POST",
        "/proposals",
        "/proposals",
        json={"kind": "contact", "name": "Muster Joinery", "document_id": "{document}"},
    ),
    Recording("proposals_list", "GET", "/proposals", "/proposals"),
    Recording(
        "proposals_list_document",
        "GET",
        "/proposals",
        "/proposals",
        params={"document_id": "{document}", "status": "open"},
    ),
    Recording("proposals_get", "GET", "/proposals/{proposal}", "/proposals/{id}"),
    Recording(
        "proposals_reject",
        "POST",
        "/proposals/{proposal}/reject",
        "/proposals/{id}/reject",
        json={"note": "We have it as Muster Carpentry"},
    ),
    Recording(
        "proposals_reject_refused",
        "POST",
        "/proposals/{proposal}/reject",
        "/proposals/{id}/reject",
        json={"note": ""},
        status=409,
    ),
    # Inbox and expected documents; the yellow document comes only now.
    Recording("inbox_page", "GET", "/inbox", "/inbox", params={"tab": "intervene", "limit": 5}),
    Recording(
        "inbox_page_review",
        "GET",
        "/inbox",
        "/inbox",
        params={"tab": "review", "limit": 5},
        settle="yellow",
    ),
    Recording("inbox_page_grouped", "GET", "/inbox", "/inbox", params={"limit": "{inbox_limit}"}),
    Recording(
        "inbox_page_grouped_next",
        "GET",
        "/inbox",
        "/inbox",
        params={"limit": "{inbox_limit}", "cursor": "{inbox_cursor}"},
    ),
    Recording(
        "inbox_page_grouped_last",
        "GET",
        "/inbox",
        "/inbox",
        params={"limit": "{inbox_limit}", "cursor": "{inbox_cursor_next}"},
    ),
    Recording("inbox_order", "GET", "/inbox/order", "/inbox/order"),
    Recording("inbox_summary", "GET", "/inbox/summary", "/inbox/summary"),
    Recording(
        "documents_review_yellow", "GET", "/documents/{yellow}/review", "/documents/{id}/review"
    ),
    # Done holds no groups: its cursor names none, and the open inbox refuses such a cursor.
    Recording(
        "inbox_page_done",
        "GET",
        "/inbox",
        "/inbox",
        params={"tab": "done", "limit": 1},
        settle="confirmed",
    ),
    Recording(
        "inbox_page_cursor_refused",
        "GET",
        "/inbox",
        "/inbox",
        params={"cursor": "{done_cursor}"},
        status=422,
    ),
    Recording("inbox_mark_seen", "POST", "/inbox/seen", "/inbox/seen"),
    Recording("expected_list", "GET", "/expected", "/expected", params={"tz": "Europe/Berlin"}),
    Recording("lenses_create", "POST", "/lenses", "/lenses", json={"name": "Muster Lens"}),
    Recording("lenses_list", "GET", "/lenses", "/lenses"),
    Recording("lenses_get", "GET", "/lenses/{new_lens}", "/lenses/{id}"),
    Recording(
        "lenses_update",
        "PATCH",
        "/lenses/{new_lens}",
        "/lenses/{id}",
        json={"query": "Muster", "layout": "list"},
    ),
    Recording(
        "lenses_order", "PUT", "/lenses/order", "/lenses/order", json={"ids": ["{new_lens}"]}
    ),
    Recording("lenses_export", "GET", "/lenses/{new_lens}/export", "/lenses/{id}/export"),
    Recording("lenses_delete", "DELETE", "/lenses/{new_lens}", "/lenses/{id}"),
    Recording(
        "lenses_create_facts",
        "POST",
        "/lenses",
        "/lenses",
        json={
            "name": "Muster Fact Lens",
            "filter": {"facts": [{"kind": "{kind}", "ref": "{ref}"}]},
        },
    ),
    Recording("lenses_delete_facts", "DELETE", "/lenses/{fact_lens}", "/lenses/{id}"),
    Recording("rules_create", "POST", "/rules", "/rules", json=RULE),
    Recording("rules_list", "GET", "/rules", "/rules", params={"include_disabled": "true"}),
    Recording("rules_get", "GET", "/rules/{new_rule}", "/rules/{id}"),
    Recording(
        "rules_replace",
        "PUT",
        "/rules/{new_rule}",
        "/rules/{id}",
        json={**RULE, "priority": 90},
    ),
    Recording("rules_versions", "GET", "/rules/{new_rule}/versions", "/rules/{id}/versions"),
    Recording(
        "rules_version", "GET", "/rules/{new_rule}/versions/1", "/rules/{id}/versions/{number}"
    ),
    Recording(
        "rules_preview_apply",
        "POST",
        "/rules/{filing_rule}/apply/preview",
        "/rules/{id}/apply/preview",
        json={"limit": 5},
    ),
    Recording(
        "rules_hits",
        "GET",
        "/rules/{new_rule}/apply/hits/{document}",
        "/rules/{id}/apply/hits/{document_id}",
    ),
    Recording(
        "rules_apply",
        "POST",
        "/rules/{new_rule}/apply",
        "/rules/{id}/apply",
        json={"version": 2, "document_ids": ["{document}"], "accept_conflicts": []},
    ),
    Recording(
        "rules_application", "GET", "/rule-applications/{application}", "/rule-applications/{id}"
    ),
    Recording("rules_update", "PATCH", "/rules/{new_rule}", "/rules/{id}", json={"enabled": False}),
    Recording("rules_export", "GET", "/rules/{new_rule}/export", "/rules/{id}/export"),
    Recording("rules_delete", "DELETE", "/rules/{new_rule}", "/rules/{id}"),
    Recording("rules_create_branching", "POST", "/rules", "/rules", json=BRANCHING_RULE),
    Recording("rules_delete_branching", "DELETE", "/rules/{branching_rule}", "/rules/{id}"),
    # Rules by a date: when they run, which document's date comes next, a rule switched off.
    Recording("rules_dates", "GET", "/rules/dates", "/rules/dates"),
    Recording(
        "rules_date_sample",
        "POST",
        "/rules/dates/sample",
        "/rules/dates/sample",
        json={"date": {"base": "document_date", "shift": {"count": 1, "unit": "years"}}},
    ),
    Recording("rules_create_dated", "POST", "/rules", "/rules", json=DATED_RULE),
    Recording("rules_delete_dated", "DELETE", "/rules/{dated_rule}", "/rules/{id}"),
    # A rule applied asks its review of the other document, which a person then confirms.
    Recording("rules_create_review", "POST", "/rules", "/rules", json=REVIEW_RULE),
    Recording("documents_get_reviewed", "GET", "/documents/{reviewed}", "/documents/{id}"),
    Recording("rules_delete_review", "DELETE", "/rules/{review_rule}", "/rules/{id}"),
    Recording(
        "documents_confirm_review",
        "POST",
        "/documents/{reviewed}/confirm",
        "/documents/{id}/confirm",
        json={},
    ),
    Recording(
        "templates_preview",
        "POST",
        "/templates/preview",
        "/templates/preview",
        json={"template": "{{ title }} ({{ document_date }})", "document_id": "{document}"},
    ),
    # Mailboxes and mail rules (the mailbox is switched off and points at no real server).
    Recording("mailboxes_create", "POST", "/mailboxes", "/mailboxes", json=MAILBOX),
    Recording("mailboxes_list", "GET", "/mailboxes", "/mailboxes"),
    Recording("mailboxes_get", "GET", "/mailboxes/{new_mailbox}", "/mailboxes/{id}"),
    Recording(
        "mailboxes_update",
        "PATCH",
        "/mailboxes/{new_mailbox}",
        "/mailboxes/{id}",
        json={"interval_minutes": 60},
    ),
    Recording(
        "mailboxes_test",
        "POST",
        "/mailboxes/test",
        "/mailboxes/test",
        json={key: MAILBOX[key] for key in ("host", "port", "security", "username", "password")},
    ),
    Recording(
        "mailboxes_fetch",
        "POST",
        "/mailboxes/{new_mailbox}/fetch",
        "/mailboxes/{id}/fetch",
        status=422,
    ),
    Recording(
        "mailboxes_mails_page",
        "GET",
        "/mailboxes/{new_mailbox}/mails",
        "/mailboxes/{id}/mails",
        params={"limit": 5},
    ),
    Recording(
        "mailboxes_mails_summary",
        "GET",
        "/mailboxes/{new_mailbox}/mails/summary",
        "/mailboxes/{id}/mails/summary",
    ),
    Recording(
        "mail_rules_create",
        "POST",
        "/mail-rules",
        "/mail-rules",
        json={
            "mailbox_id": "{new_mailbox}",
            "name": "Muster Mail Rule",
            "user_id": "{me}",
            "conditions": MAIL_CONDITIONS,
        },
    ),
    Recording("mail_rules_list", "GET", "/mail-rules", "/mail-rules"),
    Recording("mail_rules_get", "GET", "/mail-rules/{new_mail_rule}", "/mail-rules/{id}"),
    Recording(
        "mail_rules_update",
        "PATCH",
        "/mail-rules/{new_mail_rule}",
        "/mail-rules/{id}",
        json={"enabled": False},
    ),
    Recording(
        "mail_rules_dry_run",
        "POST",
        "/mail-rules/dry-run",
        "/mail-rules/dry-run",
        json={
            "mailbox_id": "{new_mailbox}",
            "name": "Muster Mail Rule",
            "user_id": "{me}",
            "conditions": MAIL_CONDITIONS,
        },
    ),
    Recording("mail_rules_delete", "DELETE", "/mail-rules/{new_mail_rule}", "/mail-rules/{id}"),
    Recording("mailboxes_delete", "DELETE", "/mailboxes/{new_mailbox}", "/mailboxes/{id}"),
    # A mailbox nobody signed in to yet at its provider.
    Recording("mailboxes_oauth", "GET", "/mailboxes/oauth", "/mailboxes/oauth"),
    Recording("mailboxes_create_oauth", "POST", "/mailboxes", "/mailboxes", json=OAUTH_MAILBOX),
    Recording("mailboxes_delete_oauth", "DELETE", "/mailboxes/{oauth_mailbox}", "/mailboxes/{id}"),
    # Intake folders and folder rules (the folder is switched off and holds nothing).
    Recording("intake_folders_create", "POST", "/intake-folders", "/intake-folders", json=FOLDER),
    Recording("intake_folders_list", "GET", "/intake-folders", "/intake-folders"),
    Recording("intake_folders_get", "GET", "/intake-folders/{new_folder}", "/intake-folders/{id}"),
    Recording(
        "intake_folders_update",
        "PATCH",
        "/intake-folders/{new_folder}",
        "/intake-folders/{id}",
        json={"interval_minutes": 30},
    ),
    Recording(
        "intake_folders_check",
        "POST",
        "/intake-folders/check",
        "/intake-folders/check",
        json={"path": FOLDER["path"], "folder_id": "{new_folder}"},
    ),
    Recording(
        "intake_folders_scan",
        "POST",
        "/intake-folders/{new_folder}/scan",
        "/intake-folders/{id}/scan",
        status=422,
    ),
    Recording(
        "intake_folders_files_page",
        "GET",
        "/intake-folders/{new_folder}/files",
        "/intake-folders/{id}/files",
        params={"limit": 5},
    ),
    Recording(
        "intake_folders_files_summary",
        "GET",
        "/intake-folders/{new_folder}/files/summary",
        "/intake-folders/{id}/files/summary",
    ),
    Recording("folder_rules_create", "POST", "/folder-rules", "/folder-rules", json=FOLDER_RULE),
    Recording("folder_rules_list", "GET", "/folder-rules", "/folder-rules"),
    Recording("folder_rules_get", "GET", "/folder-rules/{new_folder_rule}", "/folder-rules/{id}"),
    Recording(
        "folder_rules_update",
        "PATCH",
        "/folder-rules/{new_folder_rule}",
        "/folder-rules/{id}",
        json={"enabled": False},
    ),
    Recording(
        "folder_rules_dry_run",
        "POST",
        "/folder-rules/dry-run",
        "/folder-rules/dry-run",
        json=FOLDER_RULE,
    ),
    Recording(
        "folder_rules_delete", "DELETE", "/folder-rules/{new_folder_rule}", "/folder-rules/{id}"
    ),
    Recording(
        "intake_folders_delete", "DELETE", "/intake-folders/{new_folder}", "/intake-folders/{id}"
    ),
    # Webhooks (switched off, pointing at no real server).
    Recording(
        "webhooks_create",
        "POST",
        "/webhooks",
        "/webhooks",
        json={
            "name": "Muster Hook",
            "url": "https://hooks.example.com/lekto",
            "event_types": ["document.filed"],
            "signed": True,
            "active": False,
        },
    ),
    Recording("webhooks_list", "GET", "/webhooks", "/webhooks"),
    Recording("webhooks_get", "GET", "/webhooks/{new_webhook}", "/webhooks/{id}"),
    Recording(
        "webhooks_update",
        "PATCH",
        "/webhooks/{new_webhook}",
        "/webhooks/{id}",
        json={"event_types": ["document.filed", "document.lane_changed"]},
    ),
    Recording("webhooks_test", "POST", "/webhooks/{new_webhook}/test", "/webhooks/{id}/test"),
    Recording(
        "webhooks_deliveries_page",
        "GET",
        "/webhooks/{new_webhook}/deliveries",
        "/webhooks/{id}/deliveries",
        params={"limit": 5},
    ),
    Recording(
        "webhooks_deliveries_summary",
        "GET",
        "/webhooks/{new_webhook}/deliveries/summary",
        "/webhooks/{id}/deliveries/summary",
    ),
    Recording(
        "webhooks_renew_secret", "POST", "/webhooks/{new_webhook}/secret", "/webhooks/{id}/secret"
    ),
    Recording(
        "webhooks_stop_signing",
        "DELETE",
        "/webhooks/{new_webhook}/secret",
        "/webhooks/{id}/secret",
    ),
    Recording("webhooks_export", "GET", "/webhooks/{new_webhook}/export", "/webhooks/{id}/export"),
    Recording("webhooks_delete", "DELETE", "/webhooks/{new_webhook}", "/webhooks/{id}"),
    # The catalog is the public repository lektohq/lekto-presets as GitHub serves it then; the
    # second instance has it turned off (503).
    Recording("presets_catalog", "GET", "/presets", "/presets"),
    Recording("presets_catalog_off", "GET", "/presets", "/presets", second=True, status=503),
    Recording(
        "presets_preview",
        "POST",
        "/presets/preview",
        "/presets/preview",
        json={"yaml": PRESET},
    ),
    Recording(
        "presets_preview_catalog",
        "POST",
        "/presets/preview",
        "/presets/preview",
        json={"paths": ["{catalog_field}"]},
    ),
    # On a run again, the things are there already: the import takes them as they are.
    Recording(
        "presets_import",
        "POST",
        "/presets/import",
        "/presets/import",
        json={"yaml": PRESET},
    ),
    # Push notifications: the device is the example of Lekto's description; no test notification is
    # recorded.
    Recording("push_settings", "GET", "/push", "/push"),
    Recording("push_add_device", "POST", "/push/devices", "/push/devices", json=PUSH_DEVICE),
    Recording(
        "push_add_device_refused",
        "POST",
        "/push/devices",
        "/push/devices",
        json=PUSH_DEVICE,
        second=True,
        status=409,
    ),
    Recording("push_devices", "GET", "/push/devices", "/push/devices"),
    Recording("push_remove_device", "DELETE", "/push/devices/{new_device}", "/push/devices/{id}"),
    Recording("push_preferences", "GET", "/push/preferences", "/push/preferences"),
    Recording(
        "push_set_preferences",
        "PUT",
        "/push/preferences",
        "/push/preferences",
        json={"kinds": ["waiting", "job_failed"], "titles": False},
    ),
    Recording("pipeline_get", "GET", "/pipeline", "/pipeline"),
    Recording("pipeline_get_vision", "GET", "/pipeline", "/pipeline", second=True),
    Recording("pipeline_reparse", "POST", "/pipeline/reparse", "/pipeline/reparse"),
    Recording(
        "relations_get_found",
        "GET",
        "/documents/{corrected}/relations",
        "/documents/{id}/relations",
    ),
    Recording("pipeline_relate", "POST", "/pipeline/relate", "/pipeline/relate"),
    Recording("pipeline_render_pages", "POST", "/pipeline/render-pages", "/pipeline/render-pages"),
    Recording("pipeline_read_facts", "POST", "/pipeline/read-facts", "/pipeline/read-facts"),
    Recording("jobs_summary", "GET", "/jobs/summary", "/jobs/summary"),
    Recording("jobs_page", "GET", "/jobs", "/jobs", params={"limit": 5}),
    Recording("jobs_durations", "GET", "/jobs/durations", "/jobs/durations"),
    Recording("jobs_retry", "POST", "/jobs/{job}/retry", "/jobs/{id}/retry", status=409),
    Recording(
        "automation_get",
        "GET",
        "/automation",
        "/automation",
        params={"period": "all", "tz": "Europe/Berlin"},
    ),
    Recording(
        "automation_signals",
        "GET",
        "/automation/signals",
        "/automation/signals",
        params={"period": "all", "tz": "Europe/Berlin"},
    ),
    Recording("automation_holders", "GET", "/automation/holders", "/automation/holders"),
    Recording(
        "automation_holder_cases",
        "GET",
        "/automation/holders/cases",
        "/automation/holders/cases",
        params={"measure": "iban", "outcome": "right"},
    ),
    Recording("classifier_status", "GET", "/classifier", "/classifier"),
    Recording("classifier_models", "GET", "/classifier/models", "/classifier/models"),
    Recording("classifier_train", "POST", "/classifier/train", "/classifier/train"),
    Recording(
        "events_listen",
        "GET",
        "/events",
        "/events",
        listen=5.0,
        trigger=retitle(DOCUMENT, *TITLES),
        events=("document.updated",),
    ),
    Recording(
        "events_listen_document",
        "GET",
        "/events",
        "/events",
        params={"document_id": "{document}"},
        listen=5.0,
        trigger=retitle(DOCUMENT, *TITLES),
        events=("document.updated",),
    ),
    Recording("events_listen_refused", "GET", "/events", "/events", beside=STREAMS, status=429),
]
# The exchange of the model call a webhook served, recorded with the webhooks' requests.
MODEL_CALL = Recording(
    "documents_exchanges_model_call",
    "GET",
    "/documents/{model_document}/exchanges/signal_llm",
    "/documents/{id}/exchanges/{node}",
)


def record_webhook_requests(recorder: Recorder, receiver: str, log: Path) -> None:
    """Record what Lekto sends to a webhook: a rule's question, what it sends, an event.

    A signed webhook at ``receiver`` (an address Lekto reaches, whose requests a server writes
    to ``log`` as JSON lines: path, headers, body) gets ``document.filed``. A rule on arrival by
    the API asks it and then sends to it (a question runs on arrival only). The script uploads a
    PDF, answers the task at its callback and confirms the document, which then is filed. Each
    request becomes ``tests/snapshot/<API>/webhooks/<kind>.json`` with the webhook's secret, which
    holds for nothing once the webhook is deleted at the end, with the rule and the document.
    """
    log.write_text("", encoding="utf-8")
    created = recorder.call(
        "POST",
        "/webhooks",
        json={
            "name": "Muster Receiver",
            "url": receiver,
            "event_types": ["document.filed"],
            "signed": True,
            "body": "full",
        },
    )
    hook, secret = str(created["id"]), str(created["secret"])
    rule: str | None = None
    document: str | None = None
    try:
        rule = str(
            recorder.call(
                "POST",
                "/rules",
                json={
                    "name": "Muster Question",
                    "scope": "global",
                    "triggers": ["ingest"],
                    "conditions": {"all": [{"field": "channel", "op": "is", "value": "api"}]},
                    "actions": [
                        {"type": "ask_webhook", "name": "muster", "webhook_id": hook},
                        {"type": "send_webhook", "webhook_id": hook},
                    ],
                },
            )["id"]
        )
        document = recorder.upload("question.pdf", pdf(f"Muster Frage {time.time_ns()}"))
        answered: set[str] = set()
        _wait_for(log, "rule.ask")
        _answer_tasks(recorder, log, answered)
        recorder.settle(document)
        changes = {
            "title": "Muster Frage",
            "contact_id": recorder.value("contact"),
            "document_type_id": recorder.value("document_type"),
            "document_date": "2026-10-01",
        }
        recorder.call("POST", f"/documents/{document}/confirm", json={"changes": changes})

        def filed() -> bool:
            # Confirming runs the rules again: the rule asks once more before it is filed.
            _answer_tasks(recorder, log, answered)
            return {"rule.send", "document.filed"} <= {_kind(sent) for sent in _requests(log)}

        wait_until(filed, 180, "rule.send or document.filed did not reach the receiver")
    finally:
        if rule is not None:
            recorder.call("DELETE", f"/rules/{rule}")
        recorder.call("DELETE", f"/webhooks/{hook}")
        if document is not None:
            recorder.call("DELETE", f"/documents/{document}")
    _record_model_call(recorder, receiver, log)
    folder = SNAPSHOT / "webhooks"
    folder.mkdir(exist_ok=True)
    model_secret = (log.parent / "model_call_secret").read_text(encoding="utf-8")
    for line in log.read_text(encoding="utf-8").splitlines():
        request = json.loads(line)
        kind = _kind(request)
        signed_with = model_secret if kind.startswith("external.") else secret
        written = json.dumps(
            {"lekto_version": LEKTO_VERSION, "secret": signed_with, **request},
            indent=2,
            ensure_ascii=False,
        )
        name = kind.replace(".", "_")
        # Written as it came, the address too.
        (folder / f"{name}.json").write_text(written + "\n", encoding="utf-8")
        sys.stdout.write(f"recorded {kind}\n")


def _record_model_call(recorder: Recorder, receiver: str, log: Path) -> None:
    """Have a webhook serve as the model call that proposes; record its request and exchange.

    This webhook has a secret of its own; the files of its requests carry it. A PDF is
    uploaded; the task is answered with ``ok`` and an answer of nulls, the exchange it leaves is
    recorded, and the document is deleted with the webhook.
    """
    created = recorder.call(
        "POST",
        "/webhooks",
        json={
            "name": "Muster Model",
            "url": receiver,
            "signed": True,
            "model_call": {"kind": "propose"},
        },
    )
    hook = str(created["id"])
    (log.parent / "model_call_secret").write_text(str(created["secret"]), encoding="utf-8")
    document: str | None = None
    try:
        document = recorder.upload("proposal.pdf", pdf(f"Muster Vorschlag {time.time_ns()}"))
        request = _wait_for(log, "external.propose")
        result = answer_model_call(request)
        sys.stdout.write(f"{_answer_task(recorder, _task(request), result)} model call answered\n")
        recorder.settle(document)
        recorder.found["model_document"] = document
        sys.stdout.write(f"{recorder.record(MODEL_CALL)} {MODEL_CALL.name}\n")
    finally:
        recorder.call("DELETE", f"/webhooks/{hook}")
        if document is not None:
            recorder.call("DELETE", f"/documents/{document}")


def _requests(log: Path) -> list[dict[str, Any]]:
    """Return the requests the receiver wrote so far."""
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]


def _task(request: dict[str, Any]) -> dict[str, str] | None:
    """Return the task the signed body of a request names, or None for a body without one.

    The headers ``lekto-*`` are not read.
    """
    task: dict[str, str] | None = json.loads(request["body"]).get("task")
    return task


def _answer_task(recorder: Recorder, task: dict[str, str] | None, result: dict[str, Any]) -> int:
    """Answer a task at its callback with its token; return the status."""
    if task is None:
        message = "the request names no task in its body"
        raise SystemExit(message)
    response = recorder.client.post(
        task["callback"], json=result, headers={"Authorization": f"Bearer {task['token']}"}
    )
    return response.status_code


def _answer_tasks(recorder: Recorder, log: Path, answered: set[str]) -> None:
    """Answer every task the receiver got that is not answered yet."""
    result = {"status": "ok", "producer": "pylekto snapshot", "answer": {"checked": True}}
    for request in _requests(log):
        task = _task(request)
        if task is None or task["id"] in answered:
            continue
        status = _answer_task(recorder, task, result)
        answered.add(task["id"])
        sys.stdout.write(f"{status} task answered\n")


def answer_model_call(request: dict[str, Any]) -> dict[str, Any]:
    """Return the result of a model call that found nothing: ``ok`` and an answer of nulls.

    The answer follows the schema of the request's signed body.
    """
    schema = json.loads(request["body"])["answer_schema"]
    return {"status": "ok", "producer": "pylekto snapshot", "answer": nulls(schema)}


def nulls(schema: dict[str, Any]) -> Any:
    """Return the answer a JSON schema takes with as little as it allows: null where it may be.

    An object has each of its properties, a list is empty.
    """
    options = schema.get("anyOf", [])
    kinds = schema.get("type", [])
    kinds = kinds if isinstance(kinds, list) else [kinds]
    if "null" in kinds or any(option.get("type") == "null" for option in options):
        return None
    if options:
        return nulls(options[0])
    empty: dict[str, Any] = {"string": "", "integer": 0, "number": 0, "boolean": False, "array": []}
    if kinds == ["object"]:
        return {name: nulls(part) for name, part in schema.get("properties", {}).items()}
    return empty[kinds[0]]


def _kind(request: dict[str, Any]) -> str:
    """Return the kind of a request: its body's type, or the kind of its model call's task."""
    content = json.loads(request["body"])
    if "type" in content:
        return str(content["type"])
    return str(content["task"]["kind"])


def _wait_for(log: Path, kind: str) -> dict[str, Any]:
    """Wait until the receiver's log holds a request of a kind (at most two minutes)."""

    def arrived() -> dict[str, Any] | None:
        return next((request for request in _requests(log) if _kind(request) == kind), None)

    return wait_until(arrived, 120, f"no {kind} request reached the receiver")


def main() -> None:
    """Record the named recordings, or all of them."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", required=True, help="the throwaway Lekto instance")
    parser.add_argument("names", nargs="*", help="the recordings to make (default: all)")
    parser.add_argument(
        "--receiver",
        help="record the requests of a webhook at this address, as Lekto reaches it",
    )
    parser.add_argument("--receiver-log", type=Path, help="where the receiver writes its requests")
    parser.add_argument(
        "--second", help="the second instance: no push, a vision language model, no documents"
    )
    parser.add_argument(
        "--throwaway",
        action="store_true",
        help="record an instance that is not on this machine: it holds nothing real",
    )
    arguments = parser.parse_args()
    if bool(arguments.receiver) != bool(arguments.receiver_log):
        parser.error("--receiver and --receiver-log go together")
    for url in filter(None, (arguments.url, arguments.second)):
        if httpx2.URL(url).host not in HERE and not arguments.throwaway:
            parser.error(f"{url} is not on this machine; name a throwaway with --throwaway")
    unknown = set(arguments.names) - {r.name for r in RECORDINGS}
    if unknown:
        message = f"no such recordings: {', '.join(sorted(unknown))}"
        raise SystemExit(message)
    recorder = connect(arguments.url, "PYLEKTO_SNAPSHOT_TOKEN")
    second = arguments.second and connect(arguments.second, "PYLEKTO_SNAPSHOT_SECOND_TOKEN")
    chosen = [r for r in RECORDINGS if not arguments.names or r.name in arguments.names]
    SNAPSHOT.mkdir(parents=True, exist_ok=True)
    for recording in chosen:
        if not recording.second:
            sys.stdout.write(f"{recorder.record(recording)} {recording.name}\n")
        elif second:
            sys.stdout.write(f"{second.record(recording)} {recording.name} (second)\n")
        else:
            sys.stdout.write(f"skipped {recording.name}: it needs --second\n")
    if arguments.receiver and arguments.receiver_log:
        record_webhook_requests(recorder, arguments.receiver, arguments.receiver_log)


def connect(url: str, variable: str) -> Recorder:
    """Return a recorder of the instance at ``url`` with the token in ``variable``.

    It must run the release of the snapshot.
    """
    token = os.environ.get(variable)
    if not token:
        message = f"{variable} is not set"
        raise SystemExit(message)
    recorder = Recorder(url, token)
    version = recorder.call("GET", "/auth/me")["lekto_version"]
    if version != LEKTO_VERSION:
        message = f"{url} runs Lekto {version}, the snapshot is of {LEKTO_VERSION}"
        raise SystemExit(message)
    return recorder


if __name__ == "__main__":
    main()
