"""``script/record_snapshot.py`` against a made-up Lekto: a recording holds what Lekto sent."""

import json
import threading
import time
from http import HTTPStatus
from typing import TYPE_CHECKING, Any

import httpx2
import pytest
import receiver
import record_snapshot

from pylekto import LEKTO_VERSION

from .conftest import SNAPSHOT

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

URL = "http://127.0.0.1:18000"
SECOND = "http://127.0.0.1:18001"
# httpx2's own client, which a test of the script's main replaces by one on a made-up Lekto.
CLIENT = httpx2.Client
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


class Held:
    """The streams a made-up Lekto holds open, counted as Lekto counts them."""

    def __init__(self) -> None:
        """Start with no stream open."""
        self.open = 0
        self.lock = threading.Lock()

    def serve(self, lines: Iterator[bytes]) -> Iterator[bytes]:
        """Send ``lines`` as a stream that counts as open until its reader closes it.

        It counts only after a short pause, before ``: ready``.
        """
        time.sleep(0.1)
        with self.lock:
            self.open += 1
        try:
            yield from lines
        finally:
            with self.lock:
                self.open -= 1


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
        alive: bool = False,
    ) -> None:
        """Hold the first title; what the stream sends besides the change, see :meth:`stream`."""
        self.title = TITLES[0]
        self.titles: list[str] = []
        self.earlier = earlier
        self.tells = tells
        self.ready = ready
        self.more = more
        self.keeps = keeps
        self.alive = alive
        self.kept = 0
        self.changed = threading.Event()
        self.held = Held()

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
        return httpx2.Response(200, content=self.held.serve(self.stream()), headers=headers)

    def stream(self) -> Iterator[bytes]:
        """Send ``: ready``, maybe an event of before it, and the event of the change.

        Without ``ready`` the stream ends at once; ``more`` sends another event after the
        change, ``keeps`` so many keep-alive comments a tenth of a second apart, ``alive`` one
        each third of a second until the stream is closed (longer than a quiet stream lasts).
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
            self.kept += 1
            yield KEEP_ALIVE.encode()
        while self.alive:
            time.sleep(0.3)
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


def test_a_recorded_stream_is_closed_once_it_is_recorded() -> None:
    """Lekto counts a stream as open until it is closed, and refuses an eleventh: none is."""
    lekto = Lekto(alive=True)
    _, _, text = recorder(lekto).listen(LISTEN, "/events", {})
    assert text == ": ready\n\n" + EVENT
    assert lekto.held.open == 0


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


def test_a_stream_whose_trigger_fails_is_closed() -> None:
    """The stream's thread ends with the next line once its trigger failed: none comes after."""
    lekto = Lekto(keeps=3)

    def fails(_: record_snapshot.Recorder) -> None:
        lekto.changed.set()
        message = "the trigger failed"
        raise RuntimeError(message)

    failing = record_snapshot.Recording("events_listen", "GET", "/events", "/events", trigger=fails)
    with pytest.raises(RuntimeError, match="the trigger failed"):
        recorder(lekto).listen(failing, "/events", {})
    assert lekto.kept <= 1
    assert lekto.held.open == 0


def run(
    monkeypatch: pytest.MonkeyPatch,
    *arguments: str,
    sent: list[httpx2.Request] | None = None,
    second: str = LEKTO_VERSION,
    second_token: bool = True,
) -> list[httpx2.Request]:
    """Run the script with ``arguments`` against a Lekto of the release; return what it sent.

    The instance at ``SECOND`` runs the release ``second``, its token is set only with
    ``second_token``; ``sent`` collects the requests also of a run that stops.
    """
    sent = [] if sent is None else sent

    def handle(request: httpx2.Request) -> httpx2.Response:
        sent.append(request)
        version = second if str(request.url).startswith(SECOND) else LEKTO_VERSION
        return httpx2.Response(200, json={"lekto_version": version})

    def client(**options: Any) -> httpx2.Client:
        return CLIENT(**options, transport=httpx2.MockTransport(handle))

    monkeypatch.setattr(httpx2, "Client", client)
    monkeypatch.setenv("PYLEKTO_SNAPSHOT_TOKEN", "made-up-token")
    if second_token:
        monkeypatch.setenv("PYLEKTO_SNAPSHOT_SECOND_TOKEN", "made-up-second-token")
    else:
        monkeypatch.delenv("PYLEKTO_SNAPSHOT_SECOND_TOKEN", raising=False)
    monkeypatch.setattr("sys.argv", ["record_snapshot.py", *arguments, "auth_me"])
    record_snapshot.main()
    return sent


@pytest.mark.parametrize(
    "arguments",
    [
        ("--url", "https://dms.example.com"),
        ("--url", "http://127.0.0.1:18000", "--second", "https://dms.example.com"),
    ],
)
def test_an_instance_on_another_machine_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, arguments: tuple[str, ...]
) -> None:
    """Only a Lekto on this machine is recorded without more: nothing goes elsewhere."""
    sent: list[httpx2.Request] = []
    with pytest.raises(SystemExit):
        run(monkeypatch, *arguments, sent=sent)
    assert sent == []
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
    """``Retry-After``, ``Location`` and the type of the answer are kept; others are not."""
    problem = {"title": "Too Many Requests", "status": 429}
    headers = {
        "Retry-After": "30",
        "Content-Type": "application/problem+json",
        "Location": "/api/v1/events",
        "Server": "x",
    }
    lekto = Answers(429, headers, problem)
    recording = record_snapshot.Recording("events_refused", "GET", "/events", "/events", status=429)
    assert answered(lekto).record(recording) == 429
    written = json.loads((tmp_path / "events_refused.json").read_text())
    assert written["headers"] == {
        "Content-Type": "application/problem+json",
        "Location": "/api/v1/events",
        "Retry-After": "30",
    }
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


def test_an_upload_sends_its_form_fields_and_the_file(tmp_path: Path) -> None:
    """A lookup uploads as a recording does: the fields as parts, then the file with its type."""
    lekto = Answers(202, {}, {"id": "0199a3c4-0000-7000-8000-000000000042"})
    uploaded = answered(lekto).upload("muster.pdf", b"%PDF-1.4 made up", channel="migration")
    assert uploaded == "0199a3c4-0000-7000-8000-000000000042"
    assert lekto.sent is not None
    content = lekto.sent.content
    assert content.index(b'name="channel"\r\n\r\nmigration') < content.index(b"%PDF-1.4 made up")
    assert b'filename="muster.pdf"\r\nContent-Type: application/octet-stream' in content
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("lookup", [record_snapshot._answer, record_snapshot._cursor])
def test_a_lookup_of_a_recording_not_made_in_this_run_names_it(
    lookup: Callable[[str], record_snapshot.Lookup],
) -> None:
    """A run of some recordings stops on one that needs an answer of another, and says which."""
    found = answered(Answers(200, {}, {}))
    with pytest.raises(SystemExit, match=r"^record documents_upload in the same run first$"):
        lookup("documents_upload")(found)


def test_a_duplicate_that_is_none_stops_the_run(tmp_path: Path) -> None:
    """Made again on its own, the upload of a duplicate is taken: no file holds that answer."""
    accepted = {"id": "0199a3c4-0000-7000-8000-000000000041"}
    duplicate = next(
        recording
        for recording in record_snapshot.RECORDINGS
        if recording.name == "documents_upload_duplicate"
    )
    with pytest.raises(SystemExit, match="documents_upload_duplicate: Lekto answered 202, not 409"):
        answered(Answers(202, {}, accepted)).record(duplicate)
    assert not list(tmp_path.iterdir())


def test_a_recording_is_written_only_with_the_status_it_is_for(tmp_path: Path) -> None:
    """Without a status named, any of 2xx, no redirect; a refusal only with its own."""
    plain = record_snapshot.Recording("auth_me", "GET", "/auth/me", "/auth/me")
    with pytest.raises(SystemExit, match="auth_me: Lekto answered 404, not 2xx"):
        answered(Answers(404, {}, {"title": "Not Found", "status": 404})).record(plain)
    with pytest.raises(SystemExit, match="auth_me: Lekto answered 307, not 2xx"):
        answered(Answers(307, {"Location": "/auth/me/"}, {})).record(plain)
    refused = record_snapshot.Recording("auth_me", "GET", "/auth/me", "/auth/me", status=401)
    with pytest.raises(SystemExit, match="auth_me: Lekto answered 403, not 401"):
        answered(Answers(403, {}, {"title": "Forbidden", "status": 403})).record(refused)
    assert not list(tmp_path.iterdir())
    assert answered(Answers(201, {}, {})).record(plain) == 201
    assert answered(Answers(401, {}, {"title": "Unauthorized", "status": 401})).record(refused)
    assert json.loads((tmp_path / "auth_me.json").read_text())["status"] == 401


def test_each_recording_names_the_status_of_its_file() -> None:
    """A refusal in the snapshot is made again only as that refusal; any other is a 2xx."""
    for recording in [*record_snapshot.RECORDINGS, record_snapshot.MODEL_CALL]:
        status = json.loads((SNAPSHOT / f"{recording.name}.json").read_text())["status"]
        if recording.status is None:
            assert HTTPStatus(status).is_success, recording.name
        else:
            assert status == recording.status, recording.name


def test_a_recording_sends_the_token_it_names() -> None:
    """A token Lekto never issued goes in place of the recorder's."""
    lekto = Answers(401, {}, {"title": "Unauthorized", "status": 401})
    recording = record_snapshot.Recording(
        "auth_me_unauthorized", "GET", "/auth/me", "/auth/me", token="made-up-unknown", status=401
    )
    assert answered(lekto).record(recording) == 401
    assert lekto.sent is not None
    assert lekto.sent.headers["Authorization"] == "Bearer made-up-unknown"


class Crowded:
    """A made-up Lekto that refuses a stream while ten are open, as Lekto does."""

    def __init__(self) -> None:
        """Start with no stream open."""
        self.held = Held()
        self.requests = 0
        self.asked = threading.Event()

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        """Open a stream while fewer than ten are open; refuse one more."""
        assert request.url.path.endswith("/events")
        with self.held.lock:
            self.requests += 1
        if self.requests > record_snapshot.STREAMS:
            self.asked.set()
        if self.held.open >= record_snapshot.STREAMS:
            problem = {"title": "Too Many Requests", "status": 429}
            return httpx2.Response(429, json=problem, headers={"Retry-After": "30"})
        headers = {"Content-Type": "text/event-stream"}
        return httpx2.Response(200, content=self.held.serve(self.stream()), headers=headers)

    def stream(self) -> Iterator[bytes]:
        """Send ``: ready``, and a keep-alive once the eleventh was asked for."""
        yield b": ready\n\n"
        self.asked.wait(5)
        yield KEEP_ALIVE.encode()


def test_a_recording_beside_open_streams_holds_them_until_it_is_answered(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Ten streams are open while the request is sent; each has ended once it is recorded."""
    lekto = Crowded()
    opened: list[record_snapshot.Arriving] = []

    class Kept(record_snapshot.Arriving):
        def __init__(self, *arguments: Any) -> None:
            super().__init__(*arguments)
            opened.append(self)

    monkeypatch.setattr(record_snapshot, "Arriving", Kept)
    found = record_snapshot.Recorder(URL, "made-up-token")
    found.client = httpx2.Client(
        base_url=f"{URL}/api/v1", transport=httpx2.MockTransport(lekto.handle)
    )
    recording = record_snapshot.Recording(
        "events_listen_refused",
        "GET",
        "/events",
        "/events",
        beside=record_snapshot.STREAMS,
        status=429,
    )
    assert found.record(recording) == 429
    assert len(opened) == record_snapshot.STREAMS
    assert all(stream.ended for stream in opened)
    assert lekto.held.open == 0
    written = json.loads((tmp_path / "events_listen_refused.json").read_text())
    assert written["headers"] == {"Content-Type": "application/json", "Retry-After": "30"}


class Roomy:
    """A made-up Lekto that opens every stream and keeps it alive, as with a higher limit."""

    def __init__(self) -> None:
        """Keep the streams alive until told to stop."""
        self.stop = threading.Event()

    def handle(self, _: httpx2.Request) -> httpx2.Response:
        """Open the stream."""
        headers = {"Content-Type": "text/event-stream"}
        return httpx2.Response(200, content=self.stream(), headers=headers)

    def stream(self) -> Iterator[bytes]:
        """Send ``: ready``, then a keep-alive a fifth of a second apart."""
        yield b": ready\n\n"
        while not self.stop.is_set():
            time.sleep(0.2)
            yield KEEP_ALIVE.encode()


def test_a_lekto_that_takes_an_eleventh_stream_stops_the_run(tmp_path: Path) -> None:
    """The eleventh stream is not read to its end, which never comes: the run stops at once."""
    lekto = Roomy()
    found = record_snapshot.Recorder(URL, "made-up-token")
    found.client = httpx2.Client(
        base_url=f"{URL}/api/v1", transport=httpx2.MockTransport(lekto.handle)
    )
    recording = record_snapshot.Recording(
        "events_listen_refused", "GET", "/events", "/events", beside=record_snapshot.STREAMS
    )
    stopped: list[BaseException] = []

    def record() -> None:
        try:
            found.record(recording)
        except SystemExit as error:
            stopped.append(error)

    thread = threading.Thread(target=record, daemon=True)
    thread.start()
    thread.join(5)
    waits = thread.is_alive()
    lekto.stop.set()
    assert not waits, "the recording still waits: it reads the eleventh stream to its end"
    assert [str(error) for error in stopped] == [
        "events_listen_refused: Lekto took an eleventh stream"
    ]
    assert not list(tmp_path.iterdir())


def test_a_recording_of_the_second_instance_is_sent_there(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``--second`` takes the recordings of the second instance; without it they are skipped."""
    sent = run(monkeypatch, "--url", URL, "--second", SECOND, "pipeline_get_vision")
    assert [str(request.url) for request in sent] == [
        f"{URL}/api/v1/auth/me",
        f"{SECOND}/api/v1/auth/me",
        f"{URL}/api/v1/auth/me",
        f"{SECOND}/api/v1/pipeline",
    ]
    assert sent[-1].headers["Authorization"] == "Bearer made-up-second-token"
    assert (tmp_path / "pipeline_get_vision.json").exists()
    (tmp_path / "pipeline_get_vision.json").unlink()
    sent = run(monkeypatch, "--url", URL, "pipeline_get_vision")
    assert [request.url.path for request in sent] == ["/api/v1/auth/me"] * 2
    assert not (tmp_path / "pipeline_get_vision.json").exists()


def test_a_second_instance_of_another_release_stops_the_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The second instance runs the snapshot's release too: else nothing is recorded."""
    sent: list[httpx2.Request] = []
    with pytest.raises(SystemExit, match=f"{SECOND} runs Lekto 0.19.0, the snapshot is of"):
        run(monkeypatch, "--url", URL, "--second", SECOND, sent=sent, second="0.19.0")
    assert [str(request.url) for request in sent] == [
        f"{URL}/api/v1/auth/me",
        f"{SECOND}/api/v1/auth/me",
    ]
    assert not list(tmp_path.iterdir())


def test_a_second_instance_without_its_token_stops_the_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Without ``PYLEKTO_SNAPSHOT_SECOND_TOKEN`` nothing goes to the second instance."""
    sent: list[httpx2.Request] = []
    with pytest.raises(SystemExit, match="PYLEKTO_SNAPSHOT_SECOND_TOKEN is not set"):
        run(monkeypatch, "--url", URL, "--second", SECOND, sent=sent, second_token=False)
    assert [str(request.url) for request in sent] == [f"{URL}/api/v1/auth/me"]
    assert not list(tmp_path.iterdir())


def test_a_model_call_is_answered_as_its_schema_takes_it() -> None:
    """The recorded request of a model call gets ``ok`` and each property its schema requires."""
    request = json.loads((SNAPSHOT / "webhooks" / "external_propose.json").read_text())
    schema = json.loads(request["body"])["answer_schema"]
    result = record_snapshot.answer_model_call(request)
    assert result["status"] == "ok"
    assert set(result["answer"]) == set(schema["properties"]) >= set(schema["required"])
    assert result["answer"]["sender"] == {"value": None, "evidence": None}
    assert result["answer"]["tags"] == []


def test_an_answer_of_nulls_takes_what_the_schema_allows() -> None:
    """Null where a value may be null; an object with each property; an empty list."""
    schema = {
        "type": "object",
        "properties": {
            "sender": {
                "type": "object",
                "properties": {"value": {"type": ["string", "null"]}},
            },
            "document_type": {
                "anyOf": [{"type": "string", "enum": ["Rechnung"]}, {"type": "null"}]
            },
            "tags": {"type": "array", "items": {"type": "string"}},
            "language": {"anyOf": [{"type": "string"}, {"type": "integer"}]},
            "pages": {"type": "integer"},
            "share": {"type": "number"},
            "checked": {"type": "boolean"},
        },
    }
    assert record_snapshot.nulls(schema) == {
        "sender": {"value": None},
        "document_type": None,
        "tags": [],
        "language": "",
        "pages": 0,
        "share": 0,
        "checked": False,
    }


def test_a_task_is_answered_as_its_signed_body_names_it() -> None:
    """The callback and the token of the body; the headers ``lekto-*`` are not read."""
    task = {"id": "t1", "callback": f"{URL}/api/v1/external/tasks/t1/result", "token": "lkt_body"}
    request = {
        "headers": {"lekto-callback": "https://elsewhere.example.com/", "lekto-task-token": "x"},
        "body": json.dumps({"type": "rule.ask", "task": task}),
    }
    lekto = Answers(204, {}, None)
    result = {"status": "ok", "producer": "pylekto snapshot", "answer": {}}
    assert (
        record_snapshot._answer_task(answered(lekto), record_snapshot._task(request), result) == 204
    )
    assert lekto.sent is not None
    assert str(lekto.sent.url) == task["callback"]
    assert lekto.sent.headers["Authorization"] == "Bearer lkt_body"
    event = {"headers": {"lekto-task-id": "t2"}, "body": json.dumps({"type": "document.filed"})}
    assert record_snapshot._task(event) is None
    with pytest.raises(SystemExit, match="names no task"):
        record_snapshot._answer_task(answered(lekto), None, result)


def test_the_receiver_writes_each_request_as_the_script_reads_it(tmp_path: Path) -> None:
    """Path, headers in their own case and the body as text, a line each; every answer is 200."""
    log = tmp_path / "requests.jsonl"
    task = {"id": "t", "callback": f"{URL}/api/v1/external/tasks/t/result", "token": "made-up"}
    bodies = [{"type": "rule.ask", "task": task}, {"type": "document.filed", "title": "Muster"}]
    with receiver.Receiver(("127.0.0.1", 0), log) as server:
        serving = threading.Thread(target=server.serve_forever)
        serving.start()
        try:
            address = f"http://127.0.0.1:{server.server_address[1]}/hook"
            answers = [
                httpx2.post(address, json=body, headers={"webhook-id": f"msg_{index}"})
                for index, body in enumerate(bodies)
            ]
        finally:
            server.shutdown()
            serving.join()
    assert [(answer.status_code, answer.content) for answer in answers] == [(200, b"")] * 2
    requests = record_snapshot._requests(log)
    assert [request["path"] for request in requests] == ["/hook"] * 2
    assert [request["headers"]["webhook-id"] for request in requests] == ["msg_0", "msg_1"]
    assert requests[0]["headers"]["Content-Type"] == "application/json"
    assert [json.loads(request["body"]) for request in requests] == bodies
    assert record_snapshot._task(requests[0]) == task
    assert [record_snapshot._kind(request) for request in requests] == [
        "rule.ask",
        "document.filed",
    ]


def test_a_secret_is_redacted_but_a_flag_of_the_same_name_is_kept() -> None:
    """A webhook's secret becomes the made-up one; ``secret: true`` of a setting stays."""
    answer = {"secret": "whsec_real", "settings": [{"name": "secret_key", "secret": True}]}
    assert record_snapshot.redact(answer) == {
        "secret": record_snapshot.REDACTED["secret"],
        "settings": [{"name": "secret_key", "secret": True}],
    }
