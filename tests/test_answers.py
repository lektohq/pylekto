"""Tests of what every method sends and how it reads Lekto's answer, against the snapshot."""

from typing import TYPE_CHECKING

import pytest

from pylekto import LektoUnsupportedError
from pylekto._apis import OPERATIONS, SENT
from pylekto._versions import operation, version_key

from . import test_documents, test_master_data, test_operations, test_rules
from .conftest import SNAPSHOTS, Snapshot, assert_sent, expected, plain, snapshot

if TYPE_CHECKING:
    from pylekto import LektoClient

    from .conftest import Api
    from .test_documents import Call

MODULES = (test_documents, test_master_data, test_operations, test_rules)
ANSWERS = {name: call for module in MODULES for name, call in module.ANSWERS.items()}
EMPTY = {name: call for module in MODULES for name, call in module.EMPTY.items()}
# Recordings an older API has none of to replay, with the first API that has: of a request it
# answers 422 to, which pylekto cannot refuse before sending (``UNCHECKED`` in test_variants.py),
# or a second one of a request it takes, of an object its snapshot did not make.
UNREFUSED = {
    "documents_bulk_set_field": "0.19",
    "mailboxes_delete_oauth": "0.23",
    "relations_get_found": "0.23",
}


def test_the_tables_share_no_name() -> None:
    """A recording belongs to one table: a name in two would hide one of the methods."""
    names = [
        name for module in MODULES for table in (module.ANSWERS, module.EMPTY) for name in table
    ]
    assert len(names) == len(set(names)) == len(ANSWERS) + len(EMPTY)


@pytest.mark.parametrize("name", sorted(ANSWERS))
async def test_answer(api: Api, connected: LektoClient, speaks: str, name: str) -> None:
    """The method sends the recorded request and reads Lekto's answer in its API's shape.

    An operation an older API lacks is refused before sending.
    """
    if not (SNAPSHOTS / speaks / f"{name}.json").exists():
        await _refused(api, connected, speaks, name, ANSWERS[name])
        return
    recorded = api.replay(name, speaks)
    answer = await ANSWERS[name](connected, recorded)
    assert_sent(api, recorded)
    assert plain(answer) == expected(answer, recorded, speaks)


async def _refused(api: Api, connected: LektoClient, speaks: str, name: str, call: Call) -> None:
    """Check that the API ``speaks`` lacks the recording's request, and that it is refused."""
    newest = snapshot(name)
    first = _first(name, newest)
    assert (version_key(speaks) or (0, 0)) < (version_key(first) or (0, 0))
    if name in UNREFUSED:
        return
    sent = len(api.requests)
    with pytest.raises(LektoUnsupportedError):
        await call(connected, newest)
    assert len(api.requests) == sent


def _first(name: str, newest: Snapshot) -> str:
    """Return the first API with the recording's request: its operation, a query or body value."""
    taken = operation(newest.method, newest.operation)
    if taken in OPERATIONS:
        return OPERATIONS[taken]
    later = SENT.get(taken, {})
    names = [*(f"?{key}" for key in newest.params), *(newest.json or {})]
    values = [later[name] for name in names if name in later]
    if values:
        return max(values, key=lambda api: version_key(api) or (0, 0))
    return UNREFUSED[name]


@pytest.mark.parametrize("name", sorted(EMPTY))
async def test_empty_answer(api: Api, connected: LektoClient, speaks: str, name: str) -> None:
    """The method sends the recorded request; Lekto answers without a body.

    An operation an older API lacks is refused before sending.
    """
    if not (SNAPSHOTS / speaks / f"{name}.json").exists():
        await _refused(api, connected, speaks, name, EMPTY[name])
        return
    recorded = api.replay(name, speaks)
    assert await EMPTY[name](connected, recorded) is None
    assert_sent(api, recorded)
