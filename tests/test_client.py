"""Tests of LektoClient: connecting, the version, the token, closing."""

import asyncio
import re
import warnings

import httpx2
import pytest
from variants import key

from pylekto import (
    API_VERSION,
    APIS,
    LEKTO_VERSION,
    ApiFit,
    LektoAuthenticationError,
    LektoClient,
    LektoResponseError,
    LektoVersionWarning,
    api_fit,
)
from pylekto._http import TIMEOUT
from pylekto.client import _fit
from pylekto.models import MeV0_18

from .conftest import TOKEN, URL, Api, me


async def test_connect_reads_the_versions(api: Api, http: httpx2.AsyncClient) -> None:
    """Connecting asks who calls and keeps the versions; the same API warns nothing."""
    api.answer("GET", "/auth/me", json=me())
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        async with LektoClient(URL, TOKEN, client=http) as lekto:
            assert lekto.lekto_version == LEKTO_VERSION
            assert lekto.api_version == API_VERSION


async def test_connect_to_an_answer_of_deeply_nested_json(api: Api, lekto: LektoClient) -> None:
    """An answer nested deeper than Python reads is no Me: a response error, as any other."""
    api.answer("GET", "/auth/me", content=b"[" * 100_000 + b"]" * 100_000)
    with (
        pytest.warns(LektoVersionWarning, match=r"no API version"),
        pytest.raises(LektoResponseError),
    ):
        await lekto.connect()


@pytest.mark.parametrize("status", [301, 302, 307, 308])
async def test_connecting_through_a_redirect_names_no_old_lekto(
    api: Api, lekto: LektoClient, status: int
) -> None:
    """A redirect says where the address leads, not that Lekto is too old: no warning."""
    api.answer("GET", "/auth/me", status, headers={"Location": "https://elsewhere.example.com/"})
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with pytest.raises(LektoResponseError, match=r"is a redirect to https://elsewhere"):
            await lekto.connect()


async def test_an_api_version_that_is_no_text_is_no_version(api: Api, lekto: LektoClient) -> None:
    """A number where the version should stand is no version: a warning, then the response error."""
    api.answer("GET", "/auth/me", json=me(api_version=0.18))
    with (
        pytest.warns(LektoVersionWarning, match=r"no API version"),
        pytest.raises(LektoResponseError),
    ):
        await lekto.connect()


async def test_another_lekto_with_the_same_api_warns_nothing(api: Api, lekto: LektoClient) -> None:
    """Another Lekto release that speaks the same API needs no warning."""
    api.answer("GET", "/auth/me", json=me(lekto_version="0.99.0"))
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        answer = await lekto.connect()
    assert answer.lekto_version == "0.99.0"
    assert lekto.lekto_version == "0.99.0"


async def test_another_api_warns(api: Api, lekto: LektoClient) -> None:
    """An API version that may not fit gives a warning that names both versions."""
    api.answer("GET", "/auth/me", json=me(lekto_version="0.99.0", api_version="0.98"))
    with pytest.warns(
        LektoVersionWarning,
        match=rf"^Lekto 0\.99\.0 speaks the API 0\.98, newer than .*{API_VERSION}.*update pylekto",
    ):
        answer = await lekto.connect()
    assert answer.api_version == "0.98"
    assert lekto.api_version == "0.98"


async def test_an_older_api_warns_to_update_lekto(api: Api, lekto: LektoClient) -> None:
    """An API older than every one pylekto speaks names the Lekto it needs."""
    api.answer("GET", "/auth/me", json=me(lekto_version="0.1.0", api_version="0.1"))
    oldest = min(APIS, key=key)
    with pytest.warns(
        LektoVersionWarning,
        match=rf"^Lekto 0\.1\.0 answers with the API 0\.1; this pylekto needs Lekto "
        rf"{re.escape(APIS[oldest])} or newer",
    ):
        await lekto.connect()


async def test_connecting_reads_answers_in_lektos_api(api: Api, lekto: LektoClient) -> None:
    """After connecting, the answers are read in the shapes of the API Lekto speaks."""
    assert lekto._http.api is None
    api.answer("GET", "/auth/me", json=me())
    await lekto.connect()
    assert lekto._http.api == API_VERSION


async def test_a_lekto_of_api_0_18_is_read_without_preferences(
    api: Api, lekto: LektoClient
) -> None:
    """``Me`` of 0.18 has no ``preferences``: connecting reads it as that, without a warning."""
    older = me(api_version="0.18", lekto_version="0.20.2")
    del older["preferences"]
    api.answer("GET", "/auth/me", json=older)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        answer = await lekto.connect()
    assert type(answer) is MeV0_18
    api.answer("GET", "/auth/me", json=older)
    assert type(await lekto.auth.me()) is MeV0_18


async def test_the_warning_names_the_callers_line(api: Api, lekto: LektoClient) -> None:
    """The warning points at the code that connects, not at pylekto."""
    api.answer("GET", "/auth/me", json=me(api_version="0.98"))
    with pytest.warns(LektoVersionWarning) as caught:
        await lekto.connect()
    assert [warning.filename for warning in caught] == [__file__]


async def test_the_warning_names_the_line_that_enters(api: Api, lekto: LektoClient) -> None:
    """Through ``async with`` the warning points at that line as well."""
    api.answer("GET", "/auth/me", json=me(api_version="0.98"))
    with pytest.warns(LektoVersionWarning) as caught:
        await lekto.__aenter__()
    assert [warning.filename for warning in caught] == [__file__]


async def test_a_lekto_without_an_api_version_warns(api: Api, lekto: LektoClient) -> None:
    """A Lekto before 0.16 names no API version: the warning says why its answer does not fit."""
    answer = me(lekto_version="0.15.5")
    del answer["api_version"]
    api.answer("GET", "/auth/me", json=answer)
    with (
        pytest.warns(LektoVersionWarning, match=r"0\.15\.5 answers with no API version"),
        pytest.raises(LektoResponseError),
    ):
        await lekto.connect()


async def test_an_answer_of_the_same_api_that_is_no_me_warns_nothing(
    api: Api, lekto: LektoClient
) -> None:
    """An answer that names pylekto's API but does not fit raises without a warning."""
    api.answer("GET", "/auth/me", json={"api_version": API_VERSION, "lekto_version": "0.99.0"})
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with pytest.raises(LektoResponseError):
            await lekto.connect()
    assert lekto.api_version == API_VERSION
    assert lekto.lekto_version == "0.99.0"


async def test_a_newer_lekto_whose_me_changed_is_told_as_newer(
    api: Api, lekto: LektoClient
) -> None:
    """The versions Lekto named stay after the failure, so ``api_fit`` still tells the direction."""
    answer = {"api_version": "0.99", "lekto_version": "0.99.0", "user": None}
    api.answer("GET", "/auth/me", json=answer)
    with pytest.warns(LektoVersionWarning, match=r"newer"), pytest.raises(LektoResponseError):
        await lekto.connect()
    assert api_fit(lekto.api_version) == "newer"
    assert lekto.lekto_version == "0.99.0"


async def test_a_name_of_a_version_that_is_no_text_is_not_kept(
    api: Api, lekto: LektoClient
) -> None:
    """Only text counts as a version: the failed connect keeps nothing else."""
    api.answer("GET", "/auth/me", json={"api_version": 0.99, "lekto_version": ["0.99.0"]})
    with pytest.warns(LektoVersionWarning), pytest.raises(LektoResponseError):
        await lekto.connect()
    assert lekto.api_version is None
    assert lekto.lekto_version is None


@pytest.mark.parametrize(
    "url",
    [
        "https://jane:made-up@lekto.example.com",
        "https://jane@lekto.example.com",
        "https://:made-up@lekto.example.com/base",
        "https://jane:made[up@lekto.example.com",
        "https://jane:made]up@lekto.example.com",
        "https://jan\uff1ae:made-up@lekto.example.com",
    ],
    ids=["user and password", "user", "password", "bracket", "closing bracket", "fullwidth colon"],
)
def test_an_address_with_a_user_or_a_password_is_refused(url: str) -> None:
    """httpx2 would send them as Basic authentication in place of the token."""
    with pytest.raises(ValueError, match=r"user or a password") as raised:
        LektoClient(url, TOKEN)
    assert "jane" not in str(raised.value)
    assert "made-up" not in str(raised.value)
    assert "made[up" not in str(raised.value)


@pytest.mark.parametrize(
    "url",
    [
        "https://lekto.example.com",
        "http://[::1]:8000",
        "https://lekto.example.com/a@b",
        "https://[::1",
    ],
    ids=["a host", "IPv6 and a port", "an @ in the path", "no URL (left to the request)"],
)
def test_an_address_without_a_user_is_taken(url: str) -> None:
    """An ``@`` in the path, or a port and an IPv6 address, is no user information."""
    LektoClient(url, TOKEN)


@pytest.mark.parametrize(
    "token",
    [
        "lekto_0123456789abcdé",
        "lekto_0123\xa0456",
        "lekto_0123456789 ",
        " lekto_0123456789",
        "lekto_0123 456789",
        "lekto_0123456789\n",
        "\nlekto_0123456789",
        "lekto_0123\n456789",
        "lekto_0123456789\t",
        "\tlekto_0123456789",
        "lekto_0123\t456789",
        "lekto_0123\x00456789",
        "lekto_0123\x7f456789",
        "",
    ],
)
def test_a_token_a_header_cannot_carry_is_refused(token: str) -> None:
    """Only visible ASCII passes: a blank, a line end or an accent would fail at sending."""
    with pytest.raises(ValueError, match="is empty or holds a character other than") as raised:
        LektoClient(URL, token)
    assert "lekto_0123" not in str(raised.value)
    assert raised.value.__cause__ is None


def test_the_versions_are_read_only(lekto: LektoClient) -> None:
    """Only connecting sets the versions of a client."""
    for name in ("lekto_version", "api_version"):
        with pytest.raises(AttributeError):
            setattr(lekto, name, "0.1")


@pytest.mark.parametrize("content", [b"<html>Muster Proxy</html>", b'["Muster Proxy"]'])
async def test_an_answer_that_is_no_object_warns(
    api: Api, lekto: LektoClient, content: bytes
) -> None:
    """A page that is no JSON (a proxy's), or no object, names no API version either."""
    api.answer("GET", "/auth/me", content=content)
    with (
        pytest.warns(LektoVersionWarning, match=r"^Lekto answers with no API version"),
        pytest.raises(LektoResponseError),
    ):
        await lekto.connect()


@pytest.mark.parametrize(
    ("answered", "spoken", "fit"),
    [
        ("0.2", ["0.2"], "fits"),
        ("0.3", ["0.2"], "newer"),
        ("0.1", ["0.2"], "older"),
        ("1.0", ["0.2"], "newer"),
        ("0.2", ["1.0"], "older"),
        ("1.0", ["1.0"], "fits"),
        ("1.1", ["1.0"], "fits"),
        ("1.3", ["1.1"], "fits"),
        ("1.0", ["1.1"], "older"),
        ("2.0", ["1.0"], "newer"),
        ("2.0", ["1.5"], "newer"),
        ("1.0", ["2.0"], "older"),
        ("1.9", ["2.0"], "older"),
        ("0.10", ["0.9"], "newer"),
        ("0.16", ["0.16", "0.17", "0.18"], "fits"),
        ("0.17", ["0.16", "0.17", "0.18"], "fits"),
        ("0.15", ["0.16", "0.17"], "older"),
        ("0.19", ["0.16", "0.18"], "newer"),
        ("1.0.1", ["1.0"], "unknown"),
        ("v1.0", ["1.0"], "unknown"),
        ("", ["1.0"], "unknown"),
        ("\u0660.\u0662", ["0.2"], "unknown"),
        ("9" * 5000 + ".1", ["1.0"], "unknown"),
        (None, ["1.0"], "unknown"),
        ("0.2", [], "unknown"),
    ],
)
def test_how_api_versions_fit(answered: str | None, spoken: list[str], fit: ApiFit) -> None:
    """Each API pylekto speaks fits; from 1.0 also a newer MINOR of the same MAJOR."""
    assert _fit(answered, spoken) == fit


@pytest.mark.parametrize(
    ("answered", "fit"),
    [(API_VERSION, "fits"), (None, "unknown"), ("next", "unknown")],
)
def test_api_fit_compares_with_the_api_pylekto_speaks(answered: str | None, fit: ApiFit) -> None:
    """The public rule takes API_VERSION as its side; no version or an unreadable one is unknown."""
    assert api_fit(answered) == fit


@pytest.mark.parametrize("url", [URL, URL + "/"])
async def test_requests_go_below_the_api_with_the_token(
    api: Api, http: httpx2.AsyncClient, url: str
) -> None:
    """Every request goes below /api/v1 of the address and carries the token."""
    api.answer("GET", "/auth/me", json=me())
    await LektoClient(url, TOKEN, client=http).auth.me()
    request = api.requests[-1]
    assert str(request.url) == URL + "/api/v1/auth/me"
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"


async def test_shared_client_stays_open(api: Api, http: httpx2.AsyncClient) -> None:
    """A client passed in keeps its settings and stays open."""
    api.answer("GET", "/auth/me", json=me())
    async with LektoClient(URL, TOKEN, client=http):
        pass
    assert not http.is_closed
    assert "Authorization" not in http.headers


async def test_own_client_is_closed() -> None:
    """The client pylekto makes itself is closed with it."""
    lekto = LektoClient(URL, TOKEN)
    await lekto.close()
    assert lekto._client.is_closed


async def test_own_client_has_the_timeout() -> None:
    """The client pylekto makes itself waits for the time pylekto sets, not forever."""
    lekto = LektoClient(URL, TOKEN)
    try:
        assert lekto._client.timeout == TIMEOUT
    finally:
        await lekto.close()


async def test_failed_connect_closes_own_client(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    """A refused connect closes the client pylekto made and raises."""
    made: list[httpx2.AsyncClient] = []
    original = httpx2.AsyncClient

    def client(**settings: object) -> httpx2.AsyncClient:
        made.append(original(transport=httpx2.MockTransport(api)))
        assert "timeout" in settings
        return made[-1]

    monkeypatch.setattr(httpx2, "AsyncClient", client)
    api.answer("GET", "/auth/me", 401, json={"title": "Unauthorized", "status": 401})
    with pytest.raises(LektoAuthenticationError):
        async with LektoClient(URL, TOKEN):
            pytest.fail("connected with an unknown token")
    assert made[0].is_closed


async def test_cancelled_connect_closes_own_client(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A task cancelled while connecting closes the client pylekto made, too."""
    made: list[httpx2.AsyncClient] = []
    original = httpx2.AsyncClient

    def client(**_: object) -> httpx2.AsyncClient:
        made.append(original(transport=httpx2.MockTransport(api)))
        return made[-1]

    monkeypatch.setattr(httpx2, "AsyncClient", client)
    api.answer("GET", "/auth/me", error=asyncio.CancelledError())
    with pytest.raises(asyncio.CancelledError):
        async with LektoClient(URL, TOKEN):
            pytest.fail("connected although cancelled")
    assert made[0].is_closed
