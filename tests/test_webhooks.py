"""Tests of receiving webhooks: signatures, bodies and tasks, with requests Lekto really sent."""

import base64
import hmac
import json
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit, urlunsplit

import httpx2
import pytest
from pydantic import SecretStr

from pylekto import (
    API_VERSION,
    LektoAuthenticationError,
    LektoConflictError,
    LektoError,
    LektoResponseError,
    WebhookVerificationError,
    _versions,
    models,
    webhooks,
)
from pylekto.models import TaskAnswerError, TaskAnswerOk

from .conftest import SNAPSHOTS, told

if TYPE_CHECKING:
    from collections.abc import Callable

    from pydantic import BaseModel

EVERY_API = sorted(
    (folder.name, path.stem)
    for folder in SNAPSHOTS.iterdir()
    for path in (folder / "webhooks").glob("*.json")
)


def recorded(name: str, api: str = API_VERSION) -> dict[str, Any]:
    """Return a request Lekto sent to a webhook: its headers, body and the webhook's secret."""
    path = SNAPSHOTS / api / "webhooks" / f"{name}.json"
    request: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return request


def sent_at(request: dict[str, Any]) -> datetime:
    """Return the time a recorded request was signed."""
    headers = {name.lower(): value for name, value in request["headers"].items()}
    return datetime.fromtimestamp(int(headers["webhook-timestamp"]), UTC)


@pytest.mark.parametrize(("api", "name"), EVERY_API)
def test_lekto_signs_as_pylekto_checks(api: str, name: str) -> None:
    """Every request a Lekto of each API sent passes the check with its webhook's secret."""
    request = recorded(name, api)
    webhooks.verify(
        request["headers"], request["body"].encode(), request["secret"], now=sent_at(request)
    )


def test_the_example_of_standard_webhooks() -> None:
    """The signature of the example in the Standard Webhooks specification passes."""
    headers = {
        "Webhook-Id": "msg_p5jXN8AQM9LWM0D4loKWxJek",
        "Webhook-Timestamp": "1614265330",
        "Webhook-Signature": "v1,g0hM9SsE+OTPJTGt/tmIKtSyZlE3uFJELVlNIOLJ1OE=",
    }
    webhooks.verify(
        headers,
        b'{"test": 2432232314}',
        "whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw",
        now=datetime.fromtimestamp(1614265330, UTC),
    )


def changed(request: dict[str, Any], **headers: str) -> dict[str, str]:
    """Return the headers of a request with some of them changed or, given as '', left out."""
    sent = {name.lower(): value for name, value in request["headers"].items()}
    sent.update(headers)
    return {name: value for name, value in sent.items() if value}


@pytest.mark.parametrize(
    ("headers", "content", "message"),
    [
        ({}, b"{}", "no signature"),
        ({"webhook-signature": ""}, None, "not signed"),
        ({"webhook-timestamp": "yesterday"}, None, "no number"),
        ({"webhook-timestamp": "1" + "0" * 400}, None, "too far"),
        ({"webhook-timestamp": "-" + "9" * 400}, None, "too far"),
        ({"webhook-signature": "v1,AAAA"}, None, "no signature"),
        ({"webhook-signature": "v2,AAAA"}, None, "no signature"),
    ],
)
def test_what_fails_the_check(headers: dict[str, str], content: bytes | None, message: str) -> None:
    """A changed body, a missing or wrong signature or timestamp fails the check."""
    request = recorded("rule_send")
    with pytest.raises(WebhookVerificationError, match=message):
        webhooks.verify(
            changed(request, **headers),
            content if content is not None else request["body"].encode(),
            request["secret"],
            now=sent_at(request),
        )


def test_a_request_too_old_or_from_the_future_fails() -> None:
    """A request signed more than five minutes from now fails, either way."""
    request = recorded("rule_send")
    for shift in (timedelta(minutes=6), -timedelta(minutes=6)):
        with pytest.raises(WebhookVerificationError, match="too far"):
            webhooks.verify(
                request["headers"],
                request["body"].encode(),
                request["secret"],
                now=sent_at(request) + shift,
            )
    webhooks.verify(
        request["headers"],
        request["body"].encode(),
        request["secret"],
        now=sent_at(request) + timedelta(minutes=6),
        tolerance=timedelta(minutes=10),
    )


def test_a_request_signed_exactly_at_the_tolerance_passes() -> None:
    """The limit itself passes; a second beyond it fails, either way."""
    request = recorded("rule_send")
    limit = timedelta(minutes=5)
    for shift in (limit, -limit):
        webhooks.verify(
            request["headers"],
            request["body"].encode(),
            request["secret"],
            now=sent_at(request) + shift,
        )
        with pytest.raises(WebhookVerificationError, match="too far"):
            webhooks.verify(
                request["headers"],
                request["body"].encode(),
                request["secret"],
                now=sent_at(request) + shift + timedelta(seconds=1 if shift > timedelta() else -1),
            )


def test_secrets_while_one_replaces_another() -> None:
    """With several secrets, one that signed the request passes; another secret alone fails."""
    request = recorded("document_filed")
    other = "whsec_" + base64.b64encode(b"another made-up secret").decode()
    for secrets in ([other, request["secret"]], [request["secret"], other]):
        webhooks.verify(request["headers"], request["body"].encode(), secrets, now=sent_at(request))
    with pytest.raises(WebhookVerificationError):
        webhooks.verify(request["headers"], request["body"].encode(), other, now=sent_at(request))
    signatures = changed(request)["webhook-signature"]
    several = changed(request, **{"webhook-signature": f"v1,AAAA {signatures}"})
    webhooks.verify(several, request["body"].encode(), request["secret"], now=sent_at(request))


@pytest.mark.parametrize("secret", ["no prefix", "whsec_not base64!", "whsec_"])
def test_a_secret_that_is_none(secret: str) -> None:
    """A secret that is not a webhook's is a mistake of the caller."""
    request = recorded("rule_send")
    with pytest.raises(ValueError, match="not a webhook secret"):
        webhooks.verify(request["headers"], request["body"].encode(), secret, now=sent_at(request))
    with pytest.raises(ValueError, match="not a webhook secret"):
        webhooks.verify({}, b"", [request["secret"], secret])


def test_the_signature_is_compared_in_constant_time(monkeypatch: pytest.MonkeyPatch) -> None:
    """The signatures are compared with hmac.compare_digest, as Standard Webhooks asks."""
    calls: list[tuple[bytes, bytes]] = []
    compare = hmac.compare_digest

    def counting(left: bytes, right: bytes) -> bool:
        calls.append((left, right))
        return compare(left, right)

    monkeypatch.setattr(hmac, "compare_digest", counting)
    request = recorded("rule_send")
    webhooks.verify(
        request["headers"], request["body"].encode(), request["secret"], now=sent_at(request)
    )
    assert calls


@pytest.mark.parametrize("version", ["v2", "v1a"])
def test_only_version_one_signatures_count(version: str) -> None:
    """A valid HMAC under another version than v1 does not pass."""
    request = recorded("rule_send")
    headers = changed(request)
    _, _, value = headers["webhook-signature"].partition(",")
    headers["webhook-signature"] = f"{version},{value}"
    with pytest.raises(WebhookVerificationError, match="no signature"):
        webhooks.verify(headers, request["body"].encode(), request["secret"], now=sent_at(request))


def test_the_base64_of_a_secret_is_read_strictly() -> None:
    """A secret whose base64 holds a character outside the alphabet is none."""
    request = recorded("rule_send")
    with pytest.raises(ValueError, match="not a webhook secret"):
        webhooks.verify(
            request["headers"], request["body"].encode(), "whsec_QUJD REVG", now=sent_at(request)
        )


def test_bodies_read_as_their_models() -> None:
    """Each body Lekto sent reads as the model of its kind."""
    event = webhooks.read_event(recorded("document_filed")["body"])
    assert event.type == "document.filed"
    assert event.document is not None
    sent = webhooks.read_rule_send(recorded("rule_send")["body"].encode())
    assert sent.rule.name == "Muster Question"
    asked = webhooks.read_rule_ask(recorded("rule_ask")["body"])
    assert asked.task.token.get_secret_value().startswith("lkt_")
    proposal = webhooks.read_propose(recorded("external_propose")["body"])
    assert proposal.task.kind == "external.propose"


BODIES: dict[str, type[BaseModel]] = {
    "document_filed": models.EventBody,
    "rule_send": models.RuleSendBody,
    "rule_ask": models.RuleAskBody,
    "external_propose": models.ProposeContext,
}


@pytest.mark.parametrize(("api", "name"), EVERY_API)
def test_bodies_hold_only_listed_values(api: str, name: str) -> None:
    """What a Lekto of each API sent holds only values it lists: it reads strictly, no Unknown."""
    model = _versions.variant(BODIES[name], api)
    model.model_validate_json(recorded(name, api)["body"], strict=True)


READERS: dict[str, Callable[[bytes | str], BaseModel]] = {
    "document_filed": webhooks.read_event,
    "rule_send": webhooks.read_rule_send,
    "rule_ask": webhooks.read_rule_ask,
    "external_propose": webhooks.read_propose,
}


@pytest.mark.parametrize("name", sorted(READERS))
def test_a_body_with_fields_pylekto_does_not_know(name: str) -> None:
    """A field a newer Lekto adds, at the top or in a nested model, is ignored, as in an answer."""
    content = json.loads(recorded(name)["body"])
    content["added_by_a_newer_lekto"] = True
    content["document"]["added_by_a_newer_lekto"] = {"made": "up"}
    read = READERS[name](json.dumps(content))
    assert read == READERS[name](recorded(name)["body"])


@pytest.mark.parametrize(
    ("name", "required"),
    [
        ("document_filed", "id"),
        ("rule_send", "rule"),
        ("rule_ask", "task"),
        ("external_propose", "document"),
    ],
)
def test_a_body_without_a_required_field(name: str, required: str) -> None:
    """A body that lacks a field its model requires stays no body of its kind."""
    content = json.loads(recorded(name)["body"])
    content["added_by_a_newer_lekto"] = True
    del content[required]
    with pytest.raises(LektoResponseError, match="body is no"):
        READERS[name](json.dumps(content))


def test_extract_reads_as_its_model() -> None:
    """A model call that reads fields reads as ExtractContext.

    The body is made here from the parts it shares with the recorded proposal, with the name of a
    document type.
    """
    proposal = json.loads(recorded("external_propose")["body"])
    content = {
        "contract": "extract-ext-1",
        "task": {**proposal["task"], "kind": "external.extract"},
        "document": proposal["document"],
        "document_type": proposal["document_types"][0]["name"],
        "fields": proposal["fields"],
        "answer_schema": proposal["answer_schema"],
    }
    context = webhooks.read_extract(json.dumps(content))
    assert context.task.kind == "external.extract"
    assert context.document_type == proposal["document_types"][0]["name"]


def test_a_body_whose_task_does_not_fit_shows_no_token() -> None:
    """A task without its deadline names the field, not the token pydantic shows before it."""
    token = "lkt_made-up-token-of-a-task-12345"
    content = json.loads(recorded("rule_ask")["body"])
    content["task"] = {**content["task"], "token": token}
    del content["task"]["deadline"]
    with pytest.raises(
        LektoResponseError, match=r"^the webhook's body is no RuleAskBody$"
    ) as raised:
        webhooks.read_rule_ask(json.dumps(content))
    assert token[-16:] not in told(raised.value)
    assert "ValidationError" not in told(raised.value)
    assert str(raised.value.__cause__) == "task.deadline: missing"


def test_a_body_of_another_kind() -> None:
    """A body that is not of the kind read raises a response error."""
    with pytest.raises(LektoResponseError, match="no RuleAskBody"):
        webhooks.read_rule_ask(recorded("document_filed")["body"])


def test_the_token_is_not_in_the_repr() -> None:
    """The one-time token stays out of a log line or a traceback that shows the task."""
    task = webhooks.read_task(recorded("rule_ask")["headers"])
    assert task is not None
    assert task.token.get_secret_value() not in repr(task)


def test_task_from_the_headers() -> None:
    """A request that asks names its task in the headers; one that does not, none."""
    asked = recorded("rule_ask")
    task = webhooks.read_task(asked["headers"])
    assert task is not None
    content = webhooks.read_rule_ask(asked["body"])
    assert task.id == str(content.task.id)
    assert task.token == content.task.token
    assert task.callback == content.task.callback
    assert task.deadline == content.task.deadline
    assert task.deadline.tzinfo is not None
    assert webhooks.read_task(recorded("rule_send")["headers"]) is None


@pytest.mark.parametrize("missing", ["lekto-task-id", "lekto-callback", "lekto-task-token"])
def test_task_with_a_header_missing(missing: str) -> None:
    """A request that lacks any one of the task's headers names no task."""
    headers = {name.lower(): value for name, value in recorded("rule_ask")["headers"].items()}
    del headers[missing]
    assert webhooks.read_task(headers) is None


@pytest.mark.parametrize("deadline", ["soon", "2026-11-24T10:32:44", "2026-11-24"])
def test_task_with_a_deadline_that_is_no_time(deadline: str) -> None:
    """A deadline pylekto cannot read, or one without a zone, is no answer of its models."""
    headers = {name.lower(): value for name, value in recorded("rule_ask")["headers"].items()}
    with pytest.raises(LektoResponseError, match=f"is no time with a zone: '{deadline}'"):
        webhooks.read_task(headers | {"lekto-deadline": deadline})


def test_task_without_a_deadline() -> None:
    """A task whose request names no deadline has none."""
    headers = {name.lower(): value for name, value in recorded("rule_ask")["headers"].items()}
    del headers["lekto-deadline"]
    task = webhooks.read_task(headers)
    assert task is not None
    assert task.deadline is None


TASK = webhooks.Task(
    id="0199a3c4-0000-7000-8000-0000000000aa",
    callback="https://lekto.example.com/api/v1/external/tasks/0199a3c4-0000-7000-8000-0000000000aa/result",
    token=SecretStr("lkt_made-up-token"),
    deadline=None,
)


async def test_answer() -> None:
    """An answer goes to the callback with the task's token, as JSON."""
    sent: list[httpx2.Request] = []

    def lekto(request: httpx2.Request) -> httpx2.Response:
        sent.append(request)
        return httpx2.Response(204)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(lekto)) as client:
        result = TaskAnswerOk(status="ok", producer="Muster Flow", answer={"paid": True})
        await webhooks.answer(TASK, result, client=client)
    assert sent[0].method == "POST"
    assert str(sent[0].url) == TASK.callback
    assert sent[0].headers["Authorization"] == "Bearer lkt_made-up-token"
    assert json.loads(sent[0].content) == {
        "status": "ok",
        "producer": "Muster Flow",
        "answer": {"paid": True},
    }


@pytest.mark.parametrize(
    ("status", "error"), [(401, LektoAuthenticationError), (409, LektoConflictError)]
)
async def test_answer_refused(status: int, error: type[Exception]) -> None:
    """An answer to an unknown token or a stale task raises its error."""

    def lekto(_: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(status, json={"title": "Refused", "status": status})

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(lekto)) as client:
        with pytest.raises(error):
            await webhooks.answer(TASK, TaskAnswerError(status="error", reason="no"), client=client)


ELSEWHERE = "https://elsewhere.example.com/collect"


def nowhere(request: httpx2.Request) -> httpx2.Response:
    """Fail a test that sends anything."""
    pytest.fail(f"sent {request.method} {request.url}")


def origin(url: str) -> str:
    """Return the scheme and the host with its port of an address, as Lekto's address."""
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, "", "", ""))


async def test_a_changed_header_does_not_change_the_task() -> None:
    """The headers lekto-* no signature covers do not lead the answer of a verified request."""
    request = recorded("rule_ask")
    content = request["body"].encode()
    headers = changed(
        request, **{"lekto-callback": ELSEWHERE, "lekto-task-token": "lkt_made-up-token"}
    )
    webhooks.verify(headers, content, request["secret"], now=sent_at(request))
    asked = webhooks.read_rule_ask(content)
    sent: list[httpx2.Request] = []

    def lekto(request: httpx2.Request) -> httpx2.Response:
        sent.append(request)
        return httpx2.Response(204)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(lekto)) as client:
        await webhooks.answer(
            asked.task,
            TaskAnswerOk(status="ok", answer=None),
            lekto=origin(asked.task.callback),
            client=client,
        )
    assert [str(request.url) for request in sent] == [asked.task.callback]
    assert sent[0].headers["Authorization"] == f"Bearer {asked.task.token.get_secret_value()}"


async def test_a_callback_elsewhere_from_the_headers_is_refused() -> None:
    """With Lekto's address, a task from changed headers is not answered; nothing goes out."""
    request = recorded("rule_ask")
    content = request["body"].encode()
    headers = changed(request, **{"lekto-callback": ELSEWHERE})
    webhooks.verify(headers, content, request["secret"], now=sent_at(request))
    task = webhooks.read_task(headers)
    assert task is not None
    lekto = origin(webhooks.read_rule_ask(content).task.callback)
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(nowhere)) as client:
        with pytest.raises(WebhookVerificationError, match=r"elsewhere\.example\.com,") as raised:
            await webhooks.answer(
                task, TaskAnswerOk(status="ok", answer=None), lekto=lekto, client=client
            )
    assert task.token.get_secret_value() not in str(raised.value)


@pytest.mark.parametrize(
    ("lekto", "callback"),
    [
        ("https://lekto.example.com", "https://lekto.example.com:443/api/v1/external/tasks/1"),
        ("https://lekto.example.com:443/", "https://lekto.example.com/api/v1/external/tasks/1"),
        ("https://LEKTO.example.com/dms", "https://lekto.example.com/dms/api/v1/external/tasks/1"),
        ("http://lekto.example.com:80", "http://lekto.example.com/api/v1/external/tasks/1/result"),
        ("http://lekto.example.com:8000", "http://lekto.example.com:8000/api/v1/external/tasks/1"),
    ],
)
async def test_a_callback_to_lekto_is_answered(lekto: str, callback: str) -> None:
    """A callback with Lekto's scheme, host and port is answered; a default port is the same."""
    sent: list[httpx2.Request] = []

    def answering(request: httpx2.Request) -> httpx2.Response:
        sent.append(request)
        return httpx2.Response(204)

    task = webhooks.Task(
        id="1", callback=callback, token=SecretStr("lkt_made-up-token"), deadline=None
    )
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(answering)) as client:
        await webhooks.answer(
            task, TaskAnswerOk(status="ok", answer=None), lekto=lekto, client=client
        )
    assert len(sent) == 1


@pytest.mark.parametrize(
    ("callback", "message"),
    [
        ("http://lekto.example.com/api/v1/external/tasks/1/result", "http://lekto.example.com,"),
        ("https://lekto.example.com:8443/api/v1/external/tasks/1", "lekto.example.com:8443,"),
        ("https://elsewhere.example.com/api/v1/external/tasks/1", "elsewhere.example.com,"),
        ("https://lekto.example.com.example.org/api/v1/external", "lekto.example.com.example.org,"),
        ("https://lkt_made-up-token@elsewhere.example.com/", "https://elsewhere.example.com,"),
        ("http://[::1", "no URL"),
    ],
)
async def test_a_callback_elsewhere_is_refused(callback: str, message: str) -> None:
    """Another scheme, host or port than Lekto's is refused before anything is sent."""
    task = webhooks.Task(
        id="1", callback=callback, token=SecretStr("lkt_made-up-token"), deadline=None
    )
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(nowhere)) as client:
        with pytest.raises(WebhookVerificationError, match=re.escape(message)) as raised:
            await webhooks.answer(
                task,
                TaskAnswerOk(status="ok", answer=None),
                lekto="https://lekto.example.com",
                client=client,
            )
    assert "lkt_" not in str(raised.value)


@pytest.mark.parametrize("lekto", ["lekto.example.com", "ftp://lekto.example.com", "http://[::1"])
async def test_lekto_that_is_no_address(lekto: str) -> None:
    """An address of Lekto without an http(s) scheme and a host is a mistake of the caller."""
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(nowhere)) as client:
        with pytest.raises(ValueError, match="no address of Lekto"):
            await webhooks.answer(
                TASK, TaskAnswerOk(status="ok", answer=None), lekto=lekto, client=client
            )


@pytest.mark.parametrize(
    "token",
    [
        "lkt_made-up-tokén",
        "lkt_made-up\xa0token",
        "lkt_made-up-token ",
        " lkt_made-up-token",
        "lkt_made-up token",
        "lkt_made-up-token\n",
        "\nlkt_made-up-token",
        "lkt_made-up\ntoken",
        "lkt_made-up-token\t",
        "\tlkt_made-up-token",
        "lkt_made-up\ttoken",
        "lkt_made-up\x00token",
    ],
)
async def test_a_task_token_a_header_cannot_carry(token: str) -> None:
    """A token no header can carry, as a framework may read one, is refused unsent."""
    task = webhooks.Task(id="1", callback=TASK.callback, token=SecretStr(token), deadline=None)
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(nowhere)) as client:
        with pytest.raises(ValueError, match="is empty or holds a character other than") as raised:
            await webhooks.answer(task, TaskAnswerOk(status="ok", answer=None), client=client)
    assert "made-up" not in str(raised.value)
    assert raised.value.__cause__ is None


async def test_an_empty_task_token_is_refused() -> None:
    """A token of no character is no token a header carries."""
    task = webhooks.Task(id="1", callback=TASK.callback, token=SecretStr(""), deadline=None)
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(nowhere)) as client:
        with pytest.raises(ValueError, match="is empty or holds a character other than"):
            await webhooks.answer(task, TaskAnswerOk(status="ok", answer=None), client=client)


@pytest.mark.parametrize("status", [301, 302, 307, 308])
async def test_a_redirect_is_no_delivered_answer(status: int) -> None:
    """Lekto never saw an answer that was redirected: it raises."""

    def proxy(_: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(status, headers={"Location": "https://elsewhere.example.com/"})

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(proxy)) as client:
        with pytest.raises(LektoResponseError, match=r"is a redirect to https://elsewhere"):
            await webhooks.answer(TASK, TaskAnswerOk(status="ok", answer=None), client=client)


@pytest.mark.parametrize("status", [301, 302, 307, 308])
async def test_a_redirect_is_no_file(status: int) -> None:
    """The body of a redirect is not the file."""

    def proxy(_: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(status, headers={"Location": "/login"}, text="Moved")

    link = "https://lekto.example.com/api/v1/external/tasks/1/files/content.json?signature=x"
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(proxy)) as client:
        with pytest.raises(LektoResponseError, match=r"is a redirect to /login$"):
            await webhooks.download(link, client=client)


async def test_download_uses_the_client_given() -> None:
    """A client passed in sends the request and stays open."""
    sent: list[httpx2.Request] = []

    def lekto(request: httpx2.Request) -> httpx2.Response:
        sent.append(request)
        return httpx2.Response(200, content=b"RIFF made up WEBP")

    link = "https://lekto.example.com/api/v1/external/tasks/1/files/pages/1.webp?signature=x"
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(lekto)) as client:
        assert await webhooks.download(link, client=client) == b"RIFF made up WEBP"
        assert not client.is_closed
    assert [str(request.url) for request in sent] == [link]


async def test_a_callback_that_is_no_url() -> None:
    """A callback httpx2 cannot parse, from an unsigned header, raises a LektoError."""
    task = webhooks.read_task(
        {"lekto-task-id": "1", "lekto-callback": "http://[::1", "lekto-task-token": "lkt_x"}
    )
    assert task is not None
    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(lambda _: httpx2.Response(204))
    ) as client:
        with pytest.raises(LektoError):
            await webhooks.answer(task, TaskAnswerOk(status="ok", answer=None), client=client)


async def test_a_link_that_is_no_url() -> None:
    """A link httpx2 cannot parse raises a LektoError."""
    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(lambda _: httpx2.Response(204))
    ) as client:
        with pytest.raises(LektoError):
            await webhooks.download("http://[::1", client=client)


async def test_answer_and_download_with_a_client_of_their_own(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without a client, each makes one for the moment and closes it again."""
    made: list[httpx2.AsyncClient] = []
    original = httpx2.AsyncClient

    def lekto(request: httpx2.Request) -> httpx2.Response:
        if request.method == "GET":
            return httpx2.Response(200, content=b"RIFF made up WEBP")
        return httpx2.Response(204)

    def client(**settings: object) -> httpx2.AsyncClient:
        assert "timeout" in settings
        made.append(original(transport=httpx2.MockTransport(lekto)))
        return made[-1]

    monkeypatch.setattr(httpx2, "AsyncClient", client)
    await webhooks.answer(TASK, TaskAnswerOk(status="ok", answer=None))
    link = (
        "https://lekto.example.com/api/v1/external/tasks/1/files/pages/1.webp?expires=1&signature=x"
    )
    assert await webhooks.download(link) == b"RIFF made up WEBP"
    assert len(made) == 2
    assert all(client.is_closed for client in made)
