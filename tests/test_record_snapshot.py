"""``script/record_snapshot.py`` against a made-up Lekto: a recording holds what Lekto sent."""

import json
import threading
import time
from typing import TYPE_CHECKING, Any

import httpx2
import pytest
import record_snapshot

from pylekto import LEKTO_VERSION

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

URL = "http://127.0.0.1:18000"
DOCUMENT = "/documents/0199a3c4-0000-7000-8000-000000000020"
TITLES = ("Muster Rechnung 2024", "Muster Rechnung 2025")
EVENT = (
    "event: document.updated\n"
    'data: {"type": "document.updated", "title": "Muster\u2028Rechnung"}\n'
    "id: 0199a3c4-0000-7000-8000-000000000030\n\n"
)
KEEP_ALIVE = ": keep-alive\n\n"
EARLIER = (
    "event: classifier.trained\n"
    'data: {"type": "classifier.trained", "number": 4}\n'
    "id: 0199a3c4-0000-7000-8000-000000000031\n\n"
)


class Lekto:
    """A made-up Lekto whose stream tells the change of a document's title."""

    def __init__(
        self,
        *,
        earlier: bool = False,
        tells: bool = True,
        ready: bool = True,
        more: bool = False,
        keeps: int = 0,
    ) -> None:
        """Hold the first title; what the stream sends besides the change, see :meth:`stream`."""
        self.title = TITLES[0]
        self.titles: list[str] = []
        self.earlier = earlier
        self.tells = tells
        self.ready = ready
        self.more = more
        self.keeps = keeps
        self.changed = threading.Event()

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        """Answer the check that no job runs, the document, its change and the stream."""
        if request.url.path.endswith("/jobs/summary"):
            return httpx2.Response(200, json={"kinds": []})
        if request.method == "PATCH":
            self.title = json.loads(request.content)["title"]
            self.titles.append(self.title)
            self.changed.set()
        if request.url.path.endswith(DOCUMENT):
            return httpx2.Response(200, json={"title": self.title})
        headers = {"Content-Type": "text/event-stream"}
        return httpx2.Response(200, content=self.stream(), headers=headers)

    def stream(self) -> Iterator[bytes]:
        """Send ``: ready``, maybe an event of before it, and the event of the change.

        Without ``ready`` the stream ends at once; ``more`` sends another event after the
        change, ``keeps`` so many keep-alive comments a tenth of a second apart.
        """
        if not self.ready:
            return
        yield b": ready\n\n"
        if self.earlier:
            yield EARLIER.encode()
        self.changed.wait(5)
        self.changed.clear()
        if self.tells:
            yield EVENT.encode()
        if self.more:
            yield EARLIER.encode()
        for _ in range(self.keeps):
            time.sleep(0.1)
            yield KEEP_ALIVE.encode()


@pytest.fixture(autouse=True)
def quick(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Wait a tenth of a second for a quiet stream, and write recordings aside."""
    monkeypatch.setattr(record_snapshot, "QUIET", 0.1)
    monkeypatch.setattr(record_snapshot, "SNAPSHOT", tmp_path)


def recorder(lekto: Lekto) -> record_snapshot.Recorder:
    """Return a recorder that sends its requests to ``lekto``."""
    found = record_snapshot.Recorder(URL, "made-up-token")
    found.client = httpx2.Client(
        base_url=f"{URL}/api/v1", transport=httpx2.MockTransport(lekto.handle)
    )
    return found


LISTEN = record_snapshot.Recording(
    "events_listen",
    "GET",
    "/events",
    "/events",
    listen=0.1,
    trigger=record_snapshot.retitle(DOCUMENT, *TITLES),
    events=("document.updated",),
)


def test_a_recorded_stream_holds_the_lines_lekto_sent() -> None:
    """A U+2028 in an event's data ends no line: the recording holds the event as it came."""
    status, headers, text = recorder(Lekto()).listen(LISTEN, "/events", {})
    assert status == 200
    assert headers == {"Content-Type": "text/event-stream"}
    assert text == ": ready\n\n" + EVENT


def test_a_recorded_stream_leaves_out_what_came_before_its_trigger() -> None:
    """Lekto hands a new stream an event of just before it opened: no recording holds it."""
    _, _, text = recorder(Lekto(earlier=True)).listen(LISTEN, "/events", {})
    assert text == ": ready\n\n" + EVENT


def test_each_run_changes_the_title() -> None:
    """The trigger sets the title the document does not have, so each run brings an event."""
    lekto = Lekto()
    found = recorder(lekto)
    texts = [found.listen(LISTEN, "/events", {})[2] for _ in range(3)]
    assert lekto.titles == [TITLES[1], TITLES[0], TITLES[1]]
    assert texts == [": ready\n\n" + EVENT] * 3


def test_a_stream_without_its_event_stops_the_run(tmp_path: Path) -> None:
    """A recording whose stream lacks the event it is for is not written."""
    with pytest.raises(SystemExit, match=r"brought \[\], not \('document.updated',\)"):
        recorder(Lekto(tells=False)).record(LISTEN)
    assert not list(tmp_path.iterdir())
    assert recorder(Lekto()).record(LISTEN) == 200
    written = json.loads((tmp_path / "events_listen.json").read_text())
    assert written["text"].endswith(EVENT)
    assert written["headers"] == {"Content-Type": "text/event-stream"}


def test_a_stream_without_ready_stops_the_run(tmp_path: Path) -> None:
    """A stream that does not open with ``: ready`` (a proxy's) is no recording."""
    with pytest.raises(SystemExit, match="brought no ': ready'"):
        recorder(Lekto(ready=False)).record(LISTEN)
    assert not list(tmp_path.iterdir())


def test_an_event_more_than_its_own_stops_the_run(tmp_path: Path) -> None:
    """A stream that brings another event after the trigger's is not written."""
    with pytest.raises(SystemExit, match=r"brought \['document.updated', 'classifier.trained'\]"):
        recorder(Lekto(more=True)).record(LISTEN)
    assert not list(tmp_path.iterdir())


def test_a_stream_whose_trigger_fails_is_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    """The stream's thread ends with the next line once its trigger failed: none comes after."""
    lekto = Lekto(keeps=3)
    opened: list[record_snapshot.Arriving] = []

    class Kept(record_snapshot.Arriving):
        def __init__(self, *arguments: Any) -> None:
            super().__init__(*arguments)
            opened.append(self)

    def fails(_: record_snapshot.Recorder) -> None:
        lekto.changed.set()
        message = "the trigger failed"
        raise RuntimeError(message)

    monkeypatch.setattr(record_snapshot, "Arriving", Kept)
    failing = record_snapshot.Recording("events_listen", "GET", "/events", "/events", trigger=fails)
    with pytest.raises(RuntimeError, match="the trigger failed"):
        recorder(lekto).listen(failing, "/events", {})
    assert KEEP_ALIVE.rstrip() not in opened[0].within(2)
    assert opened[0].ended


def run(monkeypatch: pytest.MonkeyPatch, *arguments: str) -> list[httpx2.Request]:
    """Run the script with ``arguments`` against a Lekto of the release; return what it sent."""
    sent: list[httpx2.Request] = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        sent.append(request)
        return httpx2.Response(200, json={"lekto_version": LEKTO_VERSION})

    real = httpx2.Client

    def client(**options: Any) -> httpx2.Client:
        return real(**options, transport=httpx2.MockTransport(handle))

    monkeypatch.setattr(httpx2, "Client", client)
    monkeypatch.setenv("PYLEKTO_SNAPSHOT_TOKEN", "made-up-token")
    monkeypatch.setattr("sys.argv", ["record_snapshot.py", *arguments, "auth_me"])
    record_snapshot.main()
    return sent


def test_an_instance_on_another_machine_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Only a Lekto on this machine is recorded without more: nothing goes elsewhere."""
    sent: list[httpx2.Request] = []
    with pytest.raises(SystemExit):
        sent = run(monkeypatch, "--url", "https://dms.example.com")
    assert not sent
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "arguments",
    [
        ("--url", "http://127.0.0.1:18000"),
        ("--url", "http://localhost:18000"),
        ("--url", "http://[::1]:18000"),
        ("--url", "https://dms.example.com", "--throwaway"),
    ],
)
def test_an_instance_here_or_a_throwaway_one_is_recorded(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, arguments: tuple[str, ...]
) -> None:
    """A Lekto on this machine, or one named a throwaway, is recorded."""
    sent = run(monkeypatch, *arguments)
    assert [request.url.path for request in sent] == ["/api/v1/auth/me"] * 2
    assert (tmp_path / "auth_me.json").exists()


class Answers:
    """A made-up Lekto that answers every request alike and keeps the last one."""

    def __init__(self, status: int, headers: dict[str, str], body: object) -> None:
        """Answer with ``status``, ``headers`` and the JSON ``body``."""
        self.answer = (status, headers, body)
        self.sent: httpx2.Request | None = None

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        """Keep the request; answer as told."""
        self.sent = request
        status, headers, body = self.answer
        return httpx2.Response(status, json=body, headers=headers)


def answered(lekto: Answers) -> record_snapshot.Recorder:
    """Return a recorder that sends its requests to ``lekto``."""
    found = record_snapshot.Recorder(URL, "made-up-token")
    found.client = httpx2.Client(
        base_url=f"{URL}/api/v1", transport=httpx2.MockTransport(lekto.handle)
    )
    return found


def test_a_recording_holds_the_headers_a_client_reads(tmp_path: Path) -> None:
    """``Retry-After`` and the type of the answer are kept; headers pylekto never reads are not."""
    problem = {"title": "Too Many Requests", "status": 429}
    headers = {"Retry-After": "30", "Content-Type": "application/problem+json", "Server": "x"}
    lekto = Answers(429, headers, problem)
    recording = record_snapshot.Recording("events_refused", "GET", "/events", "/events")
    assert answered(lekto).record(recording) == 429
    written = json.loads((tmp_path / "events_refused.json").read_text())
    assert written["headers"] == {"Content-Type": "application/problem+json", "Retry-After": "30"}
    assert written["body"] == problem


def test_a_recording_holds_the_form_it_sent_without_the_file(tmp_path: Path) -> None:
    """Each text field with its value; the file with its name and type, not its content."""
    lekto = Answers(202, {}, {"id": "0199a3c4-0000-7000-8000-000000000040"})
    recording = record_snapshot.Recording(
        "documents_upload",
        "POST",
        "/documents",
        "/documents",
        data={"channel": "migration"},
        upload=("muster.pdf", b"%PDF-1.4 made up"),
    )
    assert answered(lekto).record(recording) == 202
    assert lekto.sent is not None
    assert b"%PDF-1.4 made up" in lekto.sent.content
    text = (tmp_path / "documents_upload.json").read_text()
    written = json.loads(text)
    assert written["data"] == {"channel": "migration"}
    assert written["files"] == [
        {"name": "file", "filename": "muster.pdf", "content_type": "application/octet-stream"}
    ]
    assert "PDF-1.4" not in text
    assert written["headers"] == {"Content-Type": "application/json"}
