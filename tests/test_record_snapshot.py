"""``script/record_snapshot.py`` against a made-up Lekto: a recording holds what Lekto sent."""

import threading
from typing import TYPE_CHECKING

import httpx2
import record_snapshot

if TYPE_CHECKING:
    from collections.abc import Iterator

URL = "http://127.0.0.1:18000"
DOCUMENT = "/documents/0199a3c4-0000-7000-8000-000000000020"
EVENT = (
    "event: document.updated\n"
    'data: {"type": "document.updated", "title": "Muster\u2028Rechnung"}\n'
    "id: 0199a3c4-0000-7000-8000-000000000030\n\n"
)


class Lekto:
    """A made-up Lekto whose stream tells the change the trigger makes."""

    def __init__(self) -> None:
        """Start with the document unchanged."""
        self.changed = threading.Event()

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        """Answer the check that no job runs, the trigger and the stream."""
        if request.url.path.endswith("/jobs/summary"):
            return httpx2.Response(200, json={"kinds": []})
        if request.method == "PATCH":
            self.changed.set()
            return httpx2.Response(200, json={"title": "Muster Rechnung"})
        headers = {"Content-Type": "text/event-stream"}
        return httpx2.Response(200, content=self.stream(), headers=headers)

    def stream(self) -> Iterator[bytes]:
        """Send ``: ready``, and the event once the document changed."""
        yield b": ready\n\n"
        self.changed.wait(5)
        yield EVENT.encode()


def recorder(lekto: Lekto) -> record_snapshot.Recorder:
    """Return a recorder that sends its requests to ``lekto``."""
    found = record_snapshot.Recorder(URL, "made-up-token")
    found.client = httpx2.Client(
        base_url=f"{URL}/api/v1", transport=httpx2.MockTransport(lekto.handle)
    )
    return found


def test_a_recorded_stream_holds_the_lines_lekto_sent() -> None:
    """A U+2028 in an event's data ends no line: the recording holds the event as it came."""
    recording = record_snapshot.Recording(
        "events_listen",
        "GET",
        "/events",
        "/events",
        listen=0.1,
        trigger=("PATCH", DOCUMENT, {"title": "Muster Rechnung"}),
    )
    status, text = recorder(Lekto()).listen(recording, "/events", {})
    assert status == 200
    assert text == ": ready\n\n" + EVENT
