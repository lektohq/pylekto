"""``script/record_snapshot.py`` against a made-up Lekto: a recording holds what Lekto sent."""

import json
import threading
from typing import TYPE_CHECKING

import httpx2
import pytest
import record_snapshot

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
EARLIER = (
    "event: classifier.trained\n"
    'data: {"type": "classifier.trained", "number": 4}\n'
    "id: 0199a3c4-0000-7000-8000-000000000031\n\n"
)


class Lekto:
    """A made-up Lekto whose stream tells the change of a document's title."""

    def __init__(self, *, earlier: bool = False, tells: bool = True) -> None:
        """Hold the first title; ``earlier`` sends an event of before, ``tells`` the change."""
        self.title = TITLES[0]
        self.titles: list[str] = []
        self.earlier = earlier
        self.tells = tells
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
        """Send ``: ready``, maybe an event of before it, and the event of the change."""
        yield b": ready\n\n"
        if self.earlier:
            yield EARLIER.encode()
        self.changed.wait(5)
        self.changed.clear()
        if self.tells:
            yield EVENT.encode()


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
    status, text = recorder(Lekto()).listen(LISTEN, "/events", {})
    assert status == 200
    assert text == ": ready\n\n" + EVENT


def test_a_recorded_stream_leaves_out_what_came_before_its_trigger() -> None:
    """Lekto hands a new stream an event of just before it opened: no recording holds it."""
    _, text = recorder(Lekto(earlier=True)).listen(LISTEN, "/events", {})
    assert text == ": ready\n\n" + EVENT


def test_each_run_changes_the_title() -> None:
    """The trigger sets the title the document does not have, so each run brings an event."""
    lekto = Lekto()
    found = recorder(lekto)
    texts = [found.listen(LISTEN, "/events", {})[1] for _ in range(3)]
    assert lekto.titles == [TITLES[1], TITLES[0], TITLES[1]]
    assert texts == [": ready\n\n" + EVENT] * 3


def test_a_stream_without_its_event_stops_the_run(tmp_path: Path) -> None:
    """A recording whose stream lacks the event it is for is not written."""
    with pytest.raises(SystemExit, match=r"brought \[\], not \('document.updated',\)"):
        recorder(Lekto(tells=False)).record(LISTEN)
    assert not list(tmp_path.iterdir())
    assert recorder(Lekto()).record(LISTEN) == 200
    assert json.loads((tmp_path / "events_listen.json").read_text())["text"].endswith(EVENT)
