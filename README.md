# pylekto

Async Python client for the [Lekto](https://github.com/lektohq/lekto) DMS REST API.

pylekto reaches every operation of the API an API token may use: `auth` (who calls), `health`,
`version` (and whether a newer Lekto is out), `configuration`, `documents` (with uploads,
downloads, facts, series, page edits, changes of many documents, filters that leave out and
conditions behind a reference, resubmission, retention and hiding), the `trash`, `search`,
`relations`, the master data (`contacts`, `document_types` and `tags` with their retention
periods, `fields` with those computed from a template), `spaces`, `users`,
`identifiers`, the `fact_kinds`, the `open_identifiers`, the `inbox`, the `expected` documents,
`lenses`, `rules` (with templates and dates), `mailboxes`, `mail_rules`, `intake_folders`,
`folder_rules`,
`webhooks`, `push`, the `pipeline`, `jobs`, `automation`, the `classifier` and the `events` as they
happen; `presets` previews and imports setup shared as YAML, and the types, tags, fields, rules,
lenses and webhooks `export` one as a preset. `pylekto.webhooks` receives what Lekto sends to a
webhook.

```python
import asyncio

from pylekto import LektoClient


async def main() -> None:
    async with LektoClient("https://lekto.example.com", "lekto_…") as lekto:
        me = await lekto.auth.me()
        print(me.user.username, me.token_scope)

        async for document in lekto.documents.list(lane=["red"]):
            print(document.title)

        inbox = await lekto.documents.count(in_inbox=True)
        print(inbox.total)

        result = await lekto.search.page("electricity bill", limit=5)
        print([hit.document.title for hit in result.items])

        async for event in lekto.events.listen():  # until the stream ends or raises a LektoError
            print(event.type, event.document_id)


asyncio.run(main())
```

- **Token only.** A personal API token from Lekto; its rights (chosen one by one, or a preset:
  `read`, `read_write`, `upload`) decide what the client may do, and `lekto.auth.me()` names them.
- **Your own httpx2 client** if you like (`LektoClient(url, token, client=...)`): pylekto sends its
  requests with it and leaves it open.
- **Errors raise.** Each subclass of `LektoError` says what went wrong; a refusal carries Lekto's
  problem details with a reason code. pylekto repeats nothing: whether to try again is up to you.
  A redirect is not followed (the token would go to another host) and raises `LektoResponseError`.
  An id that is no part of an address (empty, `.`, `..`, with a slash) raises `ValueError` before
  anything is sent, and so does an empty list as a filter (Lekto would see no filter and take
  every document): leave the filter out. A filter the method does not take (a typo, `ids` for a
  search) raises `TypeError` before anything is sent, as Python does for a keyword argument.
- **A stream says when it flows.** `lekto.events.listen(on_connected=...)` calls back once, when
  the first line of the stream arrives (Lekto sends one right away), before any event. Listening
  again after an error is up to you; the callback tells you that it worked. An answer that is
  no event stream, such as a proxy's sign-in page, raises `LektoResponseError`.
- **New values read.** A choice in the models is `Literal[...] | Unknown`: a value that a newer
  Lekto sends and this pylekto does not know arrives as `pylekto.Unknown` (a `str`) instead of
  failing; `case Unknown():` matches it. The choices themselves (`IdentifierKind`, `JobState`, …)
  are type aliases in `pylekto.models`.
- **Secrets stay hidden.** What Lekto hands out once (a new API token, a webhook's signing
  secret, a TOTP secret, the one-time token of a task) is a `SecretStr`: no `repr`, log or dump
  shows it, and `.get_secret_value()` reads it.
- **Every API from 0.16 on.** pylekto speaks each version of Lekto's API from 0.16 on (until
  1.0, which drops those of the beta): `pylekto.APIS` names each with the Lekto release that
  brought it, `pylekto.API_VERSION` the newest, from `pylekto.LEKTO_VERSION`. Its version names
  that newest API: pylekto `X.Y.Z` speaks the APIs up to `X.Y`. Withdrawn: 0.3.0 (API 0.2) and
  0.4.0 (API 0.3, again as 0.3.1).
  `connect()` reads the API of the Lekto it reaches; from then on pylekto reads each answer in
  that API's shape. Where an older API answers a model otherwise, the model has a variant for
  it (`ContactOutV0_16`, named for the last API that answers so) and a method returns the union
  (`ContactOutAny`, `ContactOut | ContactOutV0_16`): `isinstance` tells which. A variant is what
  that Lekto sends; a field it lacks is no optional field of the newest model. Where a newer API
  only adds fields, the newest model inherits from the variant, so code written for the older
  shape keeps working. A request the connected Lekto does not take yet (an operation, a query
  value or a field it lacks) raises `LektoUnsupportedError` before it is sent, naming the Lekto
  version that takes it.
  Connecting to a Lekto pylekto does not know warns (`LektoVersionWarning`): one older than
  pylekto speaks (update Lekto), or a newer one (update pylekto; until then it is read as the
  newest API pylekto knows). From 1.0 on, a newer MINOR of the same MAJOR only adds and fits. `pylekto.api_fit(lekto.api_version)` returns the same rule as
  `"fits"`, `"newer"` (update pylekto), `"older"` (update Lekto) or `"unknown"` (no or an
  unreadable version).

### Receiving webhooks

Lekto signs what it sends to a webhook (Standard Webhooks) when the webhook has a secret; one
without a secret is unsigned. In whatever web framework receives it:

```python
from pylekto import webhooks
from pylekto.models import TaskAnswerOk


async def receive(headers: dict[str, str], body: bytes) -> None:
    webhooks.verify(headers, body, "whsec_…")  # raises WebhookVerificationError
    asked = webhooks.read_rule_ask(body)  # a model call: read_propose, read_extract
    await webhooks.answer(asked.task, TaskAnswerOk(status="ok", answer={"paid": True}))
```

A request that asks names its task in the signed body (`task`): answer that one. `read_event`
and `read_rule_send` read the bodies that ask nothing. A body of the type `template` (what the
webhook's `body_template` makes) carries no task; `read_task(headers)` reads it from the headers
`lekto-*`, which no signature covers, so pass Lekto's address along:
`answer(task, result, lekto="https://lekto.example.com")` refuses a callback to another scheme,
host or port before anything is sent.

`verify` passes a request that someone replays within the tolerance of five minutes. A request
Lekto repeats is signed anew and passes whenever it comes. Both carry the same `webhook-id`
header: whoever must not handle a request twice keeps the `webhook-id` of those it handled, as
long as Lekto may repeat (for a task, until its deadline).

A body reads as an answer does: a field this pylekto does not know (one a newer Lekto adds) is
ignored, and a body that lacks a field its model requires raises `LektoResponseError`.

## Requirements

Python 3.14 or newer.

## Development

Open the repository in its devcontainer (`.devcontainer/`); it runs `script/setup`, which
installs the dependencies and the Git hooks. Outside the devcontainer, `script/setup` creates a
local `.venv` first.

```sh
uv sync
uv run prek run --all-files   # every check: Ruff, mypy, pytest with coverage, typos, yamllint
```

How the code is built, tested and released: [DEVELOPMENT.md](DEVELOPMENT.md).

## License

MIT, see [LICENSE](https://github.com/lektohq/pylekto/blob/main/LICENSE).
