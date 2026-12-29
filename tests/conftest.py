"""Fixtures: a LektoClient whose requests the test answers, and values made up for it.

Why it is built so: .knowledge/architecture/pylekto-reasons-tests-ci.md.
"""

import json
import traceback
from dataclasses import dataclass, field
from email.parser import BytesParser
from email.policy import HTTP
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx2
import pytest
from pydantic import BaseModel, TypeAdapter
from variants import taken

from pylekto import API_VERSION, APIS, LEKTO_VERSION, LektoClient, _http, models
from pylekto._versions import operation, refuse_unless_taken, variant
from pylekto.models import IdentifierKind

if TYPE_CHECKING:
    from collections.abc import Iterator

ROOT = Path(__file__).resolve().parent.parent
# The recordings of a Lekto of each API pylekto speaks; most tests replay those of the newest.
SNAPSHOTS = ROOT / "tests" / "snapshot"
SNAPSHOT = SNAPSHOTS / API_VERSION
API = "/api/v1"
URL = "https://lekto.example.com"
TOKEN = "lekto_0123456789abcdef"
USER_ID = "0199a3c4-0000-7000-8000-000000000001"
DOCUMENT_ID = "0199a3c4-0000-7000-8000-000000000002"
INSTANCE_ID = "0199a3c4-0000-7000-8000-000000000003"
# The rights of the preset read for a user who is no admin.
READ_RIGHTS = [
    "documents:count",
    "documents:read",
    "master_data:read",
    "rules:read",
    "spaces:read",
    "webhooks:read",
    "lenses:read",
    "push:read",
    "system:read",
]


@cache
def description(api: str) -> dict[str, Any]:
    """Return Lekto's OpenAPI description of ``api``, read once."""
    found: dict[str, Any] = json.loads((ROOT / "apis" / f"{api}.json").read_text("utf-8"))
    return found


# The description of the newest API, for every test that compares pylekto with it.
DESCRIPTION = description(API_VERSION)


def answer_schema(api: str, method: str, operation: str, status: int) -> dict[str, Any]:
    """Return the schema the description of ``api`` names for an answer."""
    paths = description(api)["paths"]
    answer = paths[API + operation][method.lower()]["responses"][str(status)]
    schema: dict[str, Any] = answer["content"]["application/json"]["schema"]
    return schema


def me(**changes: Any) -> dict[str, Any]:
    """Return the answer of ``GET /auth/me`` for Jane Doe with a read token, with ``changes``."""
    return {
        "user": {
            "id": USER_ID,
            "username": "jane",
            "display_name": "Jane Doe",
            "role": "user",
            "active": True,
        },
        "authenticated_with": "token",
        "csrf_token": None,
        "session_expires_at": None,
        "token_scope": "read",
        "rights": READ_RIGHTS,
        "has_password": True,
        "totp_enabled": False,
        "linked_accounts": [],
        "lekto_version": LEKTO_VERSION,
        "api_version": API_VERSION,
        "instance_id": INSTANCE_ID,
        "shortcut_url": None,
        "currency": "EUR",
        "preferences": {"character_keys": True},
    } | changes


@dataclass(frozen=True)
class Snapshot:
    """A request to Lekto and its answer, recorded by ``script/record_snapshot.py``."""

    name: str
    method: str
    operation: str
    path: str
    params: dict[str, Any]
    json: Any
    data: dict[str, str]
    status: int
    body: Any
    text: str | None
    # The answer's headers a client reads and the files of a multipart body; recordings of
    # before have neither (None).
    headers: dict[str, str] | None = None
    files: list[dict[str, str]] | None = None

    def segment(self, index: int) -> str:
        """Return a segment of the path: 1 is the first after ``/``."""
        return self.path.split("/")[index]

    def kind(self, index: int) -> IdentifierKind:
        """Return the segment of the path that names a kind of identifier."""
        return TypeAdapter(IdentifierKind).validate_python(self.segment(index))


def snapshot(name: str, api: str = API_VERSION) -> Snapshot:
    """Read the recording ``tests/snapshot/<api>/<name>.json``, by default of the newest API."""
    recorded = json.loads((SNAPSHOTS / api / f"{name}.json").read_text(encoding="utf-8"))
    return Snapshot(
        name=name,
        method=recorded["method"],
        operation=recorded["operation"],
        path=recorded["path"],
        params=recorded["params"],
        json=recorded["json"],
        data=recorded.get("data", {}),
        status=recorded["status"],
        body=recorded["body"],
        text=recorded.get("text"),
        headers=recorded.get("headers"),
        files=recorded.get("files"),
    )


@dataclass
class Answer:
    """How the fake API answers one method and path."""

    status: int = 200
    json: Any = None
    content: bytes | None = None
    stream: httpx2.AsyncByteStream | None = None
    headers: dict[str, str] = field(default_factory=dict)
    error: Exception | None = None
    when: dict[str, str] = field(default_factory=dict)


class Api:
    """Answers each request by method and path below ``/api/v1``; remembers every request."""

    def __init__(self) -> None:
        """Start without answers."""
        self.answers: dict[tuple[str, str], list[Answer]] = {}
        self.requests: list[httpx2.Request] = []
        self.replayed: set[str] = set()
        self.compared: set[str] = set()

    def answer(self, method: str, path: str, status: int = 200, **answer: Any) -> None:
        """Answer ``method`` on ``path`` (below ``/api/v1``) with ``status`` and ``answer``.

        ``when`` restricts the answer to requests with these query values; the answer added
        last that fits is given.
        """
        self.answers.setdefault((method, API + path), []).append(Answer(status, **answer))

    def replay(self, name: str, api: str = API_VERSION) -> Snapshot:
        """Answer the request of the recording ``name`` as a Lekto of ``api`` did; return it.

        With the headers it recorded; the test must compare its request (:func:`assert_sent`).
        """
        recorded = snapshot(name, api)
        self.replayed.add(name)
        if recorded.text is not None:
            headers = recorded.headers or {"Content-Type": "text/event-stream"}
            content = recorded.text.encode()
            self.answer(
                recorded.method, recorded.path, recorded.status, content=content, headers=headers
            )
        else:
            headers = recorded.headers or {}
            self.answer(
                recorded.method, recorded.path, recorded.status, json=recorded.body, headers=headers
            )
        return recorded

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        """Answer a request as told; an unexpected one, or one without the token, fails the test."""
        self.requests.append(request)
        if request.headers.get("Authorization") != f"Bearer {TOKEN}":
            pytest.fail(f"request without the token: {request.method} {request.url}")
        fitting = [
            answer
            for answer in self.answers.get((request.method, request.url.path), [])
            if all(request.url.params.get(key) == value for key, value in answer.when.items())
        ]
        if not fitting:
            pytest.fail(f"unexpected request: {request.method} {request.url}")
        answer = fitting[-1]
        if answer.error is not None:
            raise answer.error
        return httpx2.Response(
            answer.status,
            json=answer.json,
            content=answer.content,
            stream=answer.stream,
            headers=answer.headers,
        )


# What the newest API takes: each operation with what a client may send to it.
TAKEN = taken(DESCRIPTION)


@pytest.fixture(autouse=True)
def requests_lekto_takes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail a request the newest API lacks, as the check before sending names it."""

    def checked(method: str, path: _http.Path, sent: set[str], *versions: str | None) -> None:
        name = operation(method, path)
        assert name in TAKEN, f"the API has no {name}"
        assert sent <= TAKEN[name], f"{name} takes no {sorted(sent - TAKEN[name])}"
        refuse_unless_taken(method, path, sent, *versions)

    monkeypatch.setattr(_http, "refuse_unless_taken", checked)


@pytest.fixture
def api() -> Iterator[Api]:
    """Return the fake API of the test; fail it if it replayed a recording it did not compare."""
    found = Api()
    yield found
    if unchecked := sorted(found.replayed - found.compared):
        pytest.fail(f"replayed without comparing the request: {unchecked}")


@pytest.fixture
def http(api: Api) -> httpx2.AsyncClient:
    """Return an httpx2 client that sends every request to the fake API."""
    return httpx2.AsyncClient(transport=httpx2.MockTransport(api))


@pytest.fixture
def lekto(http: httpx2.AsyncClient) -> LektoClient:
    """Return a LektoClient on the fake API, not connected."""
    return LektoClient(URL, TOKEN, client=http)


@pytest.fixture(params=list(APIS))
def speaks(request: pytest.FixtureRequest) -> str:
    """Return each API pylekto speaks, one run of the test for each."""
    version: str = request.param
    return version


@pytest.fixture
async def connected(api: Api, lekto: LektoClient, speaks: str) -> LektoClient:
    """Return the LektoClient on the fake API, connected to a Lekto of the API ``speaks``."""
    api.answer("GET", "/auth/me", json=me(api_version=speaks, lekto_version=APIS[speaks]))
    await lekto.connect()
    return lekto


def assert_sent(api: Api, recorded: Snapshot, request: httpx2.Request | None = None) -> None:
    """Assert that a request, the last by default, is the one of the recording.

    Method, path, query, JSON body and, where the recording holds them, the fields of a
    multipart body (text fields with their value, files with name, file name and type).
    """
    api.compared.add(recorded.name)
    request = api.requests[-1] if request is None else request
    assert request.method == recorded.method
    assert request.url.path == API + recorded.path
    sent = {key: request.url.params.get_list(key) for key in request.url.params}
    expected = {
        key: [str(item) for item in value] if isinstance(value, list) else [str(value)]
        for key, value in recorded.params.items()
    }
    assert sent == expected
    if recorded.json is not None:
        assert json.loads(request.content) == recorded.json
    if recorded.files is not None:
        assert form_fields(request) == (recorded.data, recorded.files)


def form_fields(request: httpx2.Request) -> tuple[dict[str, str], list[dict[str, str]]]:
    """Return the text fields and the files a multipart body sends; none for another body."""
    kind = request.headers.get("Content-Type", "")
    if not kind.startswith("multipart/form-data"):
        return {}, []
    head = f"Content-Type: {kind}\r\n\r\n".encode()
    message = BytesParser(policy=HTTP).parsebytes(head + request.content)
    data: dict[str, str] = {}
    files: list[dict[str, str]] = []
    for part in message.iter_parts():
        name = str(part.get_param("name", header="content-disposition"))
        filename = part.get_filename()
        if filename is None:
            payload = part.get_payload(decode=True)
            assert isinstance(payload, bytes)
            data[name] = payload.decode()
        else:
            kind = part.get_content_type()
            files.append({"name": name, "filename": filename, "content_type": kind})
    return data, files


def told(error: BaseException) -> str:
    """Return what an exception shows: its traceback, and each chained exception's text and args.

    A context it suppresses (``from None``) counts too.
    """
    parts = ["".join(traceback.format_exception(error))]
    pending = [error]
    while pending:
        current = pending.pop()
        parts += [type(current).__name__, str(current), repr(current.args)]
        pending += [
            linked for linked in (current.__cause__, current.__context__) if linked is not None
        ]
    return "\n".join(parts)


def plain(answer: object) -> object:
    """Return an answer as JSON values, to compare it with the recorded body."""
    if isinstance(answer, BaseModel):
        return answer.model_dump(mode="json", by_alias=True)
    if isinstance(answer, list):
        return [plain(item) for item in answer]
    return TypeAdapter(type(answer)).dump_python(answer, mode="json")


def described(schema: dict[str, Any], api: str) -> set[type[BaseModel]]:
    """Return the classes in which a Lekto of ``api`` answers a schema of its description."""
    if "$ref" in schema:
        return {variant(getattr(models, schema["$ref"].rsplit("/", 1)[-1]), api)}
    return set().union(*(described(option, api) for option in schema.get("anyOf", [])))


def read(schema: dict[str, Any], answer: object, body: object, api: str) -> object:
    """Return ``body`` read as the class of ``answer``, which must be one ``schema`` names."""
    classes = described(schema, api)
    if not classes:
        return body
    assert isinstance(answer, BaseModel)
    assert type(answer) in classes, f"{type(answer)} is none of {classes}"
    return plain(type(answer).model_validate(body))


def expected(answer: object, recorded: Snapshot, api: str = API_VERSION) -> object:
    """Return the recorded body read as the description of ``api`` names it, as JSON values.

    The answer must be of the class the description names (in its variant for ``api``): a
    method that reads another model, which may take the same body, fails.
    """
    schema = answer_schema(api, recorded.method, recorded.operation, recorded.status)
    if schema.get("type") != "array":
        return read(schema, answer, recorded.body, api)
    assert isinstance(answer, list)
    assert isinstance(recorded.body, list)
    items = zip(answer, recorded.body, strict=True)
    return [read(schema["items"], item, body, api) for item, body in items]
