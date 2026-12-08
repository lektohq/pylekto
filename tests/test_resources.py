"""Tests of who calls, the health of Lekto and its version."""

from typing import TYPE_CHECKING

import pytest

from pylekto import API_VERSION, LEKTO_VERSION, LektoClient, LektoResponseError, LektoServerError

from .conftest import assert_sent

if TYPE_CHECKING:
    from .conftest import Api


async def test_me(api: Api, lekto: LektoClient) -> None:
    """``auth.me`` reads the caller."""
    recorded = api.replay("auth_me")
    answer = await lekto.auth.me()
    assert_sent(api, recorded)
    assert str(answer.user.id) == recorded.body["user"]["id"]
    assert answer.user.role == "admin"
    assert answer.token_scope == "read_write"
    assert "admin:count_all" in answer.rights
    assert str(answer.instance_id) == recorded.body["instance_id"]
    assert answer.lekto_version == LEKTO_VERSION
    assert answer.api_version == API_VERSION


async def test_health(api: Api, lekto: LektoClient) -> None:
    """``health.get`` reads the state of Lekto and its services."""
    recorded = api.replay("health")
    health = await lekto.health.get()
    assert_sent(api, recorded)
    assert health.status == "ok"
    assert health.checks == recorded.body["checks"]


async def test_health_unavailable(api: Api, lekto: LektoClient) -> None:
    """``health.get`` returns the state also when Lekto answers 503."""
    checks = {"database": "ok", "object_store": "failed"}
    api.answer("GET", "/health", 503, json={"status": "degraded", "checks": checks})
    health = await lekto.health.get()
    assert health.status == "degraded"
    assert health.checks == checks


async def test_health_of_a_503_page_of_a_proxy(api: Api, lekto: LektoClient) -> None:
    """A 503 whose body is no Health (a proxy's page) is a server error, no response error."""
    api.answer("GET", "/health", 503, content=b"<html>Service Unavailable</html>")
    with pytest.raises(LektoServerError):
        await lekto.health.get()


async def test_health_that_is_no_health(api: Api, lekto: LektoClient) -> None:
    """A 200 whose body is no Health stays a response error."""
    api.answer("GET", "/health", json={"status": "ok"})
    with pytest.raises(LektoResponseError):
        await lekto.health.get()


async def test_version(api: Api, lekto: LektoClient) -> None:
    """``version.get`` reads the versions of Lekto and its API and the newest release."""
    recorded = api.replay("version_get")
    version = await lekto.version.get()
    assert_sent(api, recorded)
    assert version.lekto_version == LEKTO_VERSION
    assert version.api_version == API_VERSION
    assert not version.update_available


async def test_configuration(api: Api, lekto: LektoClient) -> None:
    """``configuration.get`` reads every setting of the API, and the worker's beside it."""
    recorded = api.replay("configuration_get")
    configuration = await lekto.configuration.get()
    assert_sent(api, recorded)
    assert configuration.api.version == LEKTO_VERSION
    secrets = [setting for setting in configuration.settings if setting.secret]
    assert secrets
    assert all(setting.api.value is None for setting in secrets)
