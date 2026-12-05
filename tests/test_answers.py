"""Tests of what every method sends and how it reads Lekto's answer, against the snapshot."""

from typing import TYPE_CHECKING

import pytest

from . import test_documents, test_master_data, test_operations, test_rules
from .conftest import assert_sent, expected, plain

if TYPE_CHECKING:
    from pylekto import LektoClient

    from .conftest import Api

MODULES = (test_documents, test_master_data, test_operations, test_rules)
ANSWERS = {name: call for module in MODULES for name, call in module.ANSWERS.items()}
EMPTY = {name: call for module in MODULES for name, call in module.EMPTY.items()}


def test_the_tables_share_no_name() -> None:
    """A recording belongs to one table: a name in two would hide one of the methods."""
    names = [
        name for module in MODULES for table in (module.ANSWERS, module.EMPTY) for name in table
    ]
    assert len(names) == len(set(names)) == len(ANSWERS) + len(EMPTY)


@pytest.mark.parametrize("name", sorted(ANSWERS))
async def test_answer(api: Api, connected: LektoClient, speaks: str, name: str) -> None:
    """The method sends the recorded request and reads Lekto's answer in its API's shape."""
    recorded = api.replay(name, speaks)
    answer = await ANSWERS[name](connected, recorded)
    assert_sent(api, recorded)
    assert plain(answer) == expected(answer, recorded, speaks)


@pytest.mark.parametrize("name", sorted(EMPTY))
async def test_empty_answer(api: Api, connected: LektoClient, speaks: str, name: str) -> None:
    """The method sends the recorded request; Lekto answers without a body."""
    recorded = api.replay(name, speaks)
    assert await EMPTY[name](connected, recorded) is None
    assert_sent(api, recorded)
