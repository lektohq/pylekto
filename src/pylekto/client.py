"""The client of one Lekto instance.

Why it is built so: .knowledge/architecture/pylekto-reasons-http.md.
"""

import os
import warnings
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Self

import httpx2

from pylekto._http import Http, json_object, new_client, parse_as, refuse_token
from pylekto._lekto import API_VERSION, APIS, LEKTO_VERSION
from pylekto._versions import Answer, version_key
from pylekto.exceptions import LektoResponseError, LektoVersionWarning
from pylekto.models import MeAny
from pylekto.resources import (
    AuthResource,
    AutomationResource,
    ClassifierResource,
    ConfigurationResource,
    ContactsResource,
    DocumentsResource,
    DocumentTypesResource,
    EventsResource,
    ExpectedResource,
    FactKindsResource,
    FieldsResource,
    FolderRulesResource,
    HealthResource,
    IdentifiersResource,
    InboxResource,
    IntakeFoldersResource,
    JobsResource,
    LensesResource,
    MailboxesResource,
    MailRulesResource,
    OpenIdentifiersResource,
    PipelineResource,
    PresetsResource,
    ProposalsResource,
    PushResource,
    RelationsResource,
    RolesResource,
    RulesResource,
    SearchResource,
    SpacesResource,
    TagsResource,
    TrashResource,
    UsersResource,
    VersionResource,
    WebhooksResource,
)

if TYPE_CHECKING:
    from collections.abc import Collection
    from types import TracebackType

# The warning names the caller's line, also through ``async with`` (``__aenter__``).
_PACKAGE = (str(Path(__file__).parent) + os.sep,)
# Who calls, in the shape of the API Lekto names in the answer.
_ME: Answer[MeAny] = Answer(MeAny)

type ApiFit = Literal["fits", "newer", "older", "unknown"]


class LektoClient:
    """The client of one Lekto instance, authenticated with an API token.

    pylekto sends requests and reads the answers; it repeats nothing. An error raises a
    :class:`pylekto.LektoError`, and whether to try again is up to the caller.

    Args:
        url: The address of the instance, such as ``https://lekto.example.com``; with a user or a
            password it raises :class:`ValueError`.
        token: A personal API token (``lekto_…``); its rights decide what the client may do.
            An empty one, or one with anything but visible ASCII characters (a blank, a line end,
            an accent), raises :class:`ValueError`.
        client: An httpx2 client to send the requests with, such as one the application shares.
            pylekto never closes it. Without one, pylekto makes its own and closes it in
            :meth:`close`.

    Example::

        async with LektoClient("https://lekto.example.com", "lekto_…") as lekto:
            me = await lekto.auth.me()
            print(me.user.username)

    """

    def __init__(self, url: str, token: str, *, client: httpx2.AsyncClient | None = None) -> None:
        """Prepare the client; nothing is sent before the first request."""
        _refuse_credentials(url)
        refuse_token(token, "The token")
        self._own_client = client is None
        self._client = new_client() if client is None else client
        http = Http(url, token, self._client)
        self._http = http
        self.auth = AuthResource(http)
        self.automation = AutomationResource(http)
        self.classifier = ClassifierResource(http)
        self.configuration = ConfigurationResource(http)
        self.contacts = ContactsResource(http)
        self.document_types = DocumentTypesResource(http)
        self.documents = DocumentsResource(http)
        self.events = EventsResource(http)
        self.expected = ExpectedResource(http)
        self.fact_kinds = FactKindsResource(http)
        self.fields = FieldsResource(http)
        self.folder_rules = FolderRulesResource(http)
        self.health = HealthResource(http)
        self.identifiers = IdentifiersResource(http)
        self.inbox = InboxResource(http)
        self.intake_folders = IntakeFoldersResource(http)
        self.jobs = JobsResource(http)
        self.lenses = LensesResource(http)
        self.mail_rules = MailRulesResource(http)
        self.mailboxes = MailboxesResource(http)
        self.open_identifiers = OpenIdentifiersResource(http)
        self.pipeline = PipelineResource(http)
        self.presets = PresetsResource(http)
        self.proposals = ProposalsResource(http)
        self.push = PushResource(http)
        self.relations = RelationsResource(http)
        self.roles = RolesResource(http)
        self.rules = RulesResource(http)
        self.search = SearchResource(http)
        self.spaces = SpacesResource(http)
        self.tags = TagsResource(http)
        self.trash = TrashResource(http)
        self.users = UsersResource(http)
        self.version = VersionResource(http)
        self.webhooks = WebhooksResource(http)
        self._lekto_version: str | None = None
        self._api_version: str | None = None

    @property
    def lekto_version(self) -> str | None:
        """The version of the Lekto that answered :meth:`connect`; None before.

        Also set when the answer was no :class:`~pylekto.models.Me` and connecting failed, if it
        named the version as text.
        """
        return self._lekto_version

    @property
    def api_version(self) -> str | None:
        """The version of the API that Lekto speaks (see :func:`pylekto.api_fit`); None before.

        Also set when the answer was no :class:`~pylekto.models.Me` and connecting failed, if it
        named the version as text; answers are still read in the shapes of the newest API then.
        """
        return self._api_version

    async def __aenter__(self) -> Self:
        """Connect (:meth:`connect`); a failure closes the client again."""
        try:
            await self.connect()
        except BaseException:
            await self.close()
            raise
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Close the client (:meth:`close`)."""
        await self.close()

    async def connect(self) -> MeAny:
        """Ask who calls and compare the version of Lekto's API with the one pylekto speaks.

        From then on the answers are read in the shapes of Lekto's API (:data:`pylekto.APIS`). A
        version of the API pylekto does not speak (:func:`pylekto.api_fit`) gives a
        :class:`pylekto.LektoVersionWarning` that says what to update; so does a Lekto that names
        no version of its API (before 0.16). The answer is in the shape of the API Lekto names:
        a :class:`~pylekto.models.MeV0_18` without ``preferences`` from a Lekto of API 0.18.
        An address that redirects raises :class:`pylekto.LektoResponseError`, with no warning.

        Example::

            lekto = LektoClient("https://lekto.example.com", "lekto_…")
            me = await lekto.connect()
            print(lekto.lekto_version, lekto.api_version)

        """
        response = await self._http.request("GET", "/auth/me")
        # Read in the shape of the API the answer names (`Me` of 0.18 has no preferences).
        sent = _texts(response)
        try:
            me = parse_as(response, _ME, sent.get("api_version"))
        except LektoResponseError:
            # A Lekto without an API version does not fit the model: warn from what it sent.
            self._api_version = sent.get("api_version")
            self._lekto_version = sent.get("lekto_version")
            _warn_unless_fit(self._api_version, self._lekto_version)
            raise
        _warn_unless_fit(me.api_version, me.lekto_version)
        self._lekto_version = me.lekto_version
        self._api_version = me.api_version
        self._http.api = me.api_version
        self._http.lekto = me.lekto_version
        return me

    async def close(self) -> None:
        """Close the httpx2 client pylekto made; one passed in stays open.

        Example::

            lekto = LektoClient("https://lekto.example.com", "lekto_…")
            try:
                health = await lekto.health.get()
            finally:
                await lekto.close()

        """
        if self._own_client:
            await self._client.aclose()


def _refuse_credentials(url: str) -> None:
    """Raise for an address with a user or a password, before a client of ours is made.

    The message names neither. An address httpx2 cannot read stays for the request, which raises a
    LektoConnectionError.
    """
    try:
        userinfo = httpx2.URL(url).userinfo
    except httpx2.InvalidURL:
        return
    if userinfo:
        message = "The address of Lekto carries a user or a password; the token alone logs in"
        raise ValueError(message)


def _texts(response: httpx2.Response) -> dict[str, str]:
    """Return the text fields of a JSON answer; none of an answer that is no object."""
    body = json_object(response.content)
    return {name: value for name, value in body.items() if isinstance(value, str)}


def _warn_unless_fit(answered: str | None, lekto: str | None) -> None:
    """Warn that pylekto may not speak Lekto's API, saying what to update, unless it fits."""
    fit = api_fit(answered)
    if fit == "fits":
        return
    who = f"Lekto {lekto}" if lekto else "Lekto"
    oldest = min(APIS, key=_order)
    if fit == "newer":
        message = (
            f"{who} speaks the API {answered}, newer than this pylekto knows (up to Lekto "
            f"{LEKTO_VERSION}, the API {API_VERSION}): update pylekto; it reads the answers in "
            "the newest shapes it knows"
        )
    else:
        api = f"the API {answered}" if answered else "no API version"
        message = (
            f"{who} answers with {api}; this pylekto needs Lekto {APIS[oldest]} or newer "
            f"(the APIs {oldest} to {API_VERSION})"
        )
    warnings.warn(message, LektoVersionWarning, skip_file_prefixes=_PACKAGE)


def _order(api: str) -> tuple[int, int]:
    """Order versions of the API pylekto speaks, which are all readable."""
    return version_key(api) or (0, 0)


def api_fit(api_version: str | None) -> ApiFit:
    """Tell whether pylekto speaks a version of Lekto's API, and if not, what to update.

    pylekto speaks every API in :data:`pylekto.APIS`, from 0.16 on, each in its own shapes. From
    ``1.0`` on it also speaks a newer API of the same MAJOR, which only adds. ``"newer"``: Lekto
    speaks a newer API, pylekto needs an update. ``"older"``: Lekto speaks an older API, Lekto
    needs an update. ``"unknown"``: no version or one pylekto cannot read, such as from a Lekto
    before 0.16.

    Args:
        api_version: The version of Lekto's API, such as :attr:`LektoClient.api_version` or
            ``api_version`` of ``GET /auth/me``.

    Example::

        match api_fit(lekto.api_version):
            case "newer":
                print("Update pylekto")
            case "older":
                print("Update Lekto")

    """
    return _fit(api_version, APIS)


def _fit(answered: str | None, spoken: Collection[str]) -> ApiFit:
    """Compare a version against the APIs ``spoken``.

    The rule of the versions: .knowledge/closed/api-version-fas.md.
    """
    server = version_key(answered)
    known = sorted(key for key in map(version_key, spoken) if key is not None)
    if server is None or not known:
        return "unknown"
    oldest, newest = known[0], known[-1]
    if server < oldest:
        return "older"
    if server <= newest or server[0] == newest[0] != 0:
        return "fits"
    return "newer"
