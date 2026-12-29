"""Receiving what Lekto sends to a webhook: check its signature, read its body, answer a task.

Lekto signs a webhook's requests as Standard Webhooks says (https://www.standardwebhooks.com),
if the webhook has a secret (``whsec_…``): the headers ``webhook-id``, ``webhook-timestamp`` and
``webhook-signature`` (``v1,<base64 HMAC-SHA256 of id.timestamp.body>``; several while a
renewed secret still has its predecessor). What the body holds depends on what the webhook is
for: events, a rule's step that sends or asks, a model call. A request that asks is a task: its
signed body names it (``task``: where and with which one-time token to answer it, and until when).

Example::

    from pylekto import webhooks

    webhooks.verify(request.headers, request.body, secret)
    asked = webhooks.read_rule_ask(request.body)
    await webhooks.answer(asked.task, TaskAnswerOk(status="ok", answer={"paid": True}))

Why it is built so: .knowledge/architecture/pylekto-reasons-http.md.
"""

import base64
import binascii
import hashlib
import hmac
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import httpx2
from pydantic import BaseModel, SecretStr, TypeAdapter, ValidationError

from pylekto._apis import VARIANTS
from pylekto._http import body, exchange, http_client, refuse_token, without_input
from pylekto.exceptions import LektoResponseError, WebhookVerificationError
from pylekto.models import (
    EventBodyAny,
    ExtractContext,
    ModelCallTask,
    ProposeContextAny,
    RuleAskBody,
    RuleSendBody,
    SentTask,
    TaskAnswer,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

_KEY_PREFIX = "whsec_"
_SIGNATURE_VERSION = "v1"
# How far the timestamp of a request may lie from now; it does not stop a repeated request.
TOLERANCE = timedelta(minutes=5)
_PROPOSE: TypeAdapter[ProposeContextAny] = TypeAdapter(ProposeContextAny)
_EVENT: TypeAdapter[EventBodyAny] = TypeAdapter(EventBodyAny)


def verify(
    headers: Mapping[str, str],
    content: bytes,
    secret: str | Sequence[str],
    *,
    tolerance: timedelta = TOLERANCE,
    now: datetime | None = None,
) -> None:
    """Check that Lekto signed a request with the webhook's secret, and not too long ago.

    Raises :class:`pylekto.WebhookVerificationError` if not: then do not trust the request.
    A ``secret`` that is no webhook secret raises a ``ValueError``, whatever the request.
    A request that someone replays passes within the tolerance; one Lekto repeats is signed anew
    and passes whenever it comes. Both carry the same ``webhook-id``: whoever must not handle one
    twice keeps the ids of those it handled, as long as Lekto may repeat (for a task, until its
    deadline).

    Args:
        headers: The request's headers (any case).
        content: The request's body, exactly as it came.
        secret: The webhook's secret (``whsec_…``), or several while one replaces another.
        tolerance: How far the request's timestamp may lie from now.
        now: The time to compare with; default: the clock.

    Example::

        webhooks.verify(request.headers, await request.body(), secret)

    """
    # The secret is read first, whatever the request.
    keys = [_key(key) for key in ([secret] if isinstance(secret, str) else secret)]
    named = _named(headers)
    message_id = named.get("webhook-id")
    timestamp = named.get("webhook-timestamp")
    signatures = named.get("webhook-signature")
    if not message_id or not timestamp or not signatures:
        message = "the request is not signed: webhook-id, -timestamp or -signature is missing"
        raise WebhookVerificationError(message)
    try:
        sent = int(timestamp)
    except ValueError:
        message = f"webhook-timestamp is no number: {timestamp!r}"
        raise WebhookVerificationError(message) from None
    moment = now if now is not None else datetime.now(UTC)
    if abs(int(moment.timestamp()) - sent) > tolerance.total_seconds():
        message = "the request's timestamp lies too far from now"
        raise WebhookVerificationError(message)
    signed = f"{message_id}.{timestamp}.".encode() + content
    expected = [base64.b64encode(hmac.new(key, signed, hashlib.sha256).digest()) for key in keys]
    for entry in signatures.split():
        version, _, value = entry.partition(",")
        if version == _SIGNATURE_VERSION and any(
            hmac.compare_digest(value.encode(), digest) for digest in expected
        ):
            return
    message = "no signature of the request matches the secret"
    raise WebhookVerificationError(message)


def _named(headers: Mapping[str, str]) -> dict[str, str]:
    """Return the headers by their names in lower case: a framework may hand them in any case."""
    return {name.lower(): value for name, value in headers.items()}


def _key(secret: str) -> bytes:
    """Return the key of a webhook's secret: the bytes of its base64 after ``whsec_``."""
    if not secret.startswith(_KEY_PREFIX):
        message = "not a webhook secret: it does not start with whsec_"
        raise ValueError(message)
    try:
        key = base64.b64decode(secret.removeprefix(_KEY_PREFIX), validate=True)
    except binascii.Error:
        message = "not a webhook secret: no base64 after whsec_"
        raise ValueError(message) from None
    if not key:
        # An empty key is no secret.
        message = "not a webhook secret: no key after whsec_"
        raise ValueError(message)
    return key


def _read[M: BaseModel](content: bytes | str, model: type[M]) -> M:
    """Read a webhook's body as a model; one that does not fit raises LektoResponseError.

    A body an older Lekto sends in another shape is read as ``<Model>Any``; read as the model
    alone it raises :class:`TypeError`.
    """
    if model in VARIANTS:
        message = f"older APIs send {model.__name__} otherwise: read {model.__name__}Any"
        raise TypeError(message)
    try:
        # Fields the model does not know are ignored.
        return model.model_validate_json(content, extra="ignore")
    except ValidationError as error:
        cause = without_input(error)
    message = f"the webhook's body is no {model.__name__}"
    raise LektoResponseError(message) from cause


def _read_any[T](content: bytes | str, adapter: TypeAdapter[T], name: str) -> T:
    """Read a webhook's body as ``<Model>Any``: the newest shape it fits best.

    One that fits none raises LektoResponseError.
    """
    try:
        # Fields the model does not know are ignored.
        return adapter.validate_json(content, extra="ignore")
    except ValidationError as error:
        cause = without_input(error)
    message = f"the webhook's body is no {name}"
    raise LektoResponseError(message) from cause


def read_event(content: bytes | str) -> EventBodyAny:
    """Read the body of an event (body ``thin`` or ``full``).

    A Lekto before 0.23.0 sends it in an older shape (``EventBodyV0_20``).

    Args:
        content: The request's body.

    Example::

        event = webhooks.read_event(await request.body())
        print(event.type, event.document_id)

    """
    return _read_any(content, _EVENT, "EventBody")


def read_rule_send(content: bytes | str) -> RuleSendBody:
    """Read the body of a rule's step that sends (``rule.send``).

    Args:
        content: The request's body.

    Example::

        sent = webhooks.read_rule_send(await request.body())
        print(sent.rule.name)

    """
    return _read(content, RuleSendBody)


def read_rule_ask(content: bytes | str) -> RuleAskBody:
    """Read the body of a rule's step that asks (``rule.ask``, a task).

    Args:
        content: The request's body.

    Example::

        asked = webhooks.read_rule_ask(await request.body())
        print(asked.rule.name, asked.task.deadline)

    """
    return _read(content, RuleAskBody)


def read_propose(content: bytes | str) -> ProposeContextAny:
    """Read the body of a model call that proposes contact, type and fields (a task).

    A Lekto before 0.22.0 sends it with ``fact_roles`` (``ProposeContextV0_19``).

    Args:
        content: The request's body.

    Example::

        context = webhooks.read_propose(await request.body())

    """
    return _read_any(content, _PROPOSE, "ProposeContext")


def read_extract(content: bytes | str) -> ExtractContext:
    """Read the body of a model call that reads fields (a task).

    Args:
        content: The request's body.

    Example::

        context = webhooks.read_extract(await request.body())

    """
    return _read(content, ExtractContext)


@dataclass(frozen=True)
class Task:
    """A task from the headers ``lekto-*``: where and with which one-time token to answer it.

    The token is a ``SecretStr``, as the one of a task in a signed body.
    """

    id: str
    callback: str
    token: SecretStr
    deadline: datetime | None


def read_task(headers: Mapping[str, str]) -> Task | None:
    """Return the task of a request from its headers ``lekto-*``, or None for none.

    For a body of the type ``template``, which carries no task; any other body that asks carries
    it signed. Lekto's signature does not cover the headers ``lekto-*``: whoever uses them gives
    :func:`answer` Lekto's address (``lekto=``). A deadline that is no time raises
    :class:`pylekto.LektoResponseError`.

    Args:
        headers: The request's headers (any case).

    Example::

        task = webhooks.read_task(request.headers)
        if task is not None:
            await webhooks.answer(task, result, lekto="https://lekto.example.com")

    """
    named = _named(headers)
    task_id = named.get("lekto-task-id")
    callback = named.get("lekto-callback")
    token = named.get("lekto-task-token")
    if not task_id or not callback or not token:
        return None
    return Task(task_id, callback, SecretStr(token), _deadline(named.get("lekto-deadline")))


def _deadline(header: str | None) -> datetime | None:
    """Read ``lekto-deadline`` (ISO 8601 with its zone), as the body's ``task.deadline`` is."""
    if header is None:
        return None
    try:
        deadline = datetime.fromisoformat(header)
    except ValueError:
        deadline = None
    if deadline is None or deadline.tzinfo is None:
        message = f"the webhook's lekto-deadline is no time with a zone: {header!r}"
        raise LektoResponseError(message)
    return deadline


async def answer(
    task: Task | SentTask | ModelCallTask,
    result: TaskAnswer,
    *,
    lekto: str | None = None,
    client: httpx2.AsyncClient | None = None,
) -> None:
    """Answer a task at its callback, with its one-time token.

    Lekto refuses an answer to a stale run or one given already (409), an unknown or expired
    token (401) and an answer that does not fit (422); each raises its LektoApiError. Given
    ``lekto``, a callback with another scheme, host or port raises
    :class:`pylekto.WebhookVerificationError` before anything is sent; an empty token, or one
    with a character other than visible ASCII (a blank or a line end at its edge too), raises a
    ``ValueError``.

    Args:
        task: The task of the signed body (``asked.task``, ``context.task``), or of
            :func:`read_task`.
        result: A ``TaskAnswerOk`` with the ``answer``, or a ``TaskAnswerError`` with a ``reason``.
        lekto: Lekto's address, as for :class:`pylekto.LektoClient`; needed for a task of
            :func:`read_task`, whose headers no signature covers.
        client: An httpx2 client to send it with; default: one made for the moment.

    Example::

        asked = webhooks.read_rule_ask(await request.body())
        await webhooks.answer(asked.task, TaskAnswerOk(status="ok", answer={"paid": True}))

    """
    if lekto is not None:
        _refuse_elsewhere(task.callback, lekto)
    token = task.token.get_secret_value()
    refuse_token(token, "The task's token")
    headers = {"Authorization": f"Bearer {token}"}
    async with http_client(client) as http:
        await exchange(http, "POST", task.callback, headers, json=body(result))


def _origin(url: str) -> tuple[str, str]:
    """Return scheme and host with port as httpx2 sends: no default port, login or upper case."""
    parsed = httpx2.URL(url)
    return parsed.scheme, parsed.netloc.decode("ascii")


def _refuse_elsewhere(callback: str, lekto: str) -> None:
    """Refuse a callback outside Lekto's address: from an unsigned header, it may lead anywhere."""
    try:
        expected = _origin(lekto)
    except httpx2.InvalidURL:
        expected = ("", "")
    if expected[0] not in {"http", "https"} or not expected[1]:
        message = "lekto is no address of Lekto: it needs http or https and a host"
        raise ValueError(message)
    try:
        scheme, host = _origin(callback)
    except httpx2.InvalidURL:
        message = "the task's callback is no URL"
        raise WebhookVerificationError(message) from None
    if (scheme, host) != expected:
        message = f"the task's callback leads to {scheme}://{host}, not to Lekto's address"
        raise WebhookVerificationError(message)


async def download(url: str, *, client: httpx2.AsyncClient | None = None) -> bytes:
    """Download a file a model call links (signed, valid until the task's deadline).

    Args:
        url: The link from the model call's body, with its ``expires`` and ``signature``.
        client: An httpx2 client to send it with; default: one made for the moment.

    Example::

        content = await webhooks.download(context.document.page_images[0])

    """
    async with http_client(client) as http:
        return (await exchange(http, "GET", url, {})).content
