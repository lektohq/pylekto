"""Types of the requests that the OpenAPI description gives no model: query filters and parts.

The bodies of most requests are models in :mod:`pylekto.models`; what a request carries in its
query, and the parts of a page edit (sent as form fields), are described here.

Why it is built so: .knowledge/architecture/pylekto-reasons-http.md.
"""

from collections.abc import Sequence
from datetime import date
from typing import Literal, NotRequired, TypedDict
from uuid import UUID

from pylekto.models import (
    Channel,
    DecidedVia,
    DeliveryOutcome,
    FolderOutcome,
    HiddenFilter,
    IdentifierKind,
    InboxTab,
    JobKind,
    JobState,
    LaneFilter,
    MailOutcome,
    OpenInboxTab,
    OpenSource,
    Period,
    Without,
)

# The id of an object: a UUID, or its text.
type Id = UUID | str


class DocumentFilter(TypedDict, total=False):
    """Which documents the stream or a search takes.

    Every key narrows the documents; values in a list mean any of them, those of a ``not_…``
    list none of them, and an empty list is refused (``ValueError``: leave the key out for no
    filter). A search takes a :class:`SearchFilter`, the same; a list, its order, its count, its
    sums and its facets a :class:`ListedFilter`, which adds ``ids``; a change of many documents a
    :class:`BulkFilter`, which adds ``inbox_tab`` as well.

    Example::

        stream = await lekto.documents.stream(lane=["red"], document_type_id=[invoices])
        print([lane.kind for lane in stream.lanes])

    """

    all_users: bool
    """Every user's documents instead of the caller's reach (admins)."""
    contact_id: Sequence[Id]
    document_type_id: Sequence[Id]
    tag_id: Sequence[Id]
    space_id: Sequence[Id]
    lane: Sequence[LaneFilter]
    field_id: Id
    """Documents that have a value for this field."""
    field_from: date
    """With ``field_id`` of a date or period field: its value lies on or after this day (a
    period: ends on or after it)."""
    field_to: date
    """With ``field_id`` of a date or period field: its value lies on or before this day (a
    period: starts on or before it)."""
    contact_group_id: Sequence[Id]
    document_type_group_id: Sequence[Id]
    topic_id: Sequence[Id]
    document_date_from: date
    document_date_to: date
    fact: Sequence[str]
    """Facts the document has, as ``kind:ref`` (``ref`` from ``identifiers.ref``) or ``kind``
    alone for any value of the kind."""
    not_contact_id: Sequence[Id]
    """None of these contacts; a document without a contact stays."""
    not_document_type_id: Sequence[Id]
    not_tag_id: Sequence[Id]
    """None of these tags, nor one below them."""
    not_space_id: Sequence[Id]
    not_contact_group_id: Sequence[Id]
    not_document_type_group_id: Sequence[Id]
    not_topic_id: Sequence[Id]
    without: Sequence[Without]
    """Kinds a document may also lack: with values of the kind, one of them or none; alone,
    only documents without one (``tags``: all chosen tags, or none at all)."""
    conditions: str
    """Conditions as the rules have them, by their reference from
    ``documents.conditions_ref``; only the caller's own opens."""
    in_inbox: bool
    """Documents open in the caller's inbox (``True``) or not (``False``), as each document's
    ``in_inbox`` marks them and ``GET /inbox/summary`` counts them: in processing, to review, to
    intervene, or new and not seen by the caller since; in the spaces the caller edits, with
    ``all_users`` in every user's inbox, with the caller's own seen marks."""
    hidden: HiddenFilter
    """The hidden documents: left out (``"false"``, Lekto's default), only they (``"true"``),
    or both (``"any"``)."""
    expired: bool
    """Documents whose retention date has come, today or before (``True``), or those without
    one or with a later one (``False``)."""
    resubmission: bool
    """Documents with a resubmission set (``True``) or without one (``False``), as their
    editors see it: in a space the caller only reads, a document counts as without one."""


class SearchFilter(DocumentFilter, total=False):
    """Which documents a search takes: a :class:`DocumentFilter`.

    Example::

        page = await lekto.search.page("electricity", in_inbox=True)

    """


class ListedFilter(SearchFilter, total=False):
    """Which documents a list, its order, its count, its sums or its facets take.

    A :class:`SearchFilter` and ``ids``, which the stream and the search do not take. An empty
    ``ids`` is refused as well.

    Example::

        inbox = await lekto.documents.count(in_inbox=True)
        print(inbox.total)

    """

    ids: Sequence[str]
    """Documents by id: the whole id, or its end of at least 8 characters."""


class BulkFilter(ListedFilter, total=False):
    """Which documents a change of many documents takes: a :class:`ListedFilter` and a tab.

    Example::

        operation = await lekto.documents.bulk(request, inbox_tab="new", hidden="any")

    """

    inbox_tab: OpenInboxTab
    """Documents under this tab of the caller's inbox, with ``all_users`` of every user's. The
    tab lists the hidden ones too: take them with ``hidden="any"``. Not beside ``in_inbox``."""


class InboxFilter(TypedDict, total=False):
    """Which entries of the inbox a list takes.

    Example::

        async for item in lekto.inbox.list(tab="review", all_users=True):
            print(item.document.title)

    """

    tab: InboxTab
    """The tab; default: everything open, by group."""
    all_users: bool
    """Every user's inbox (admins)."""


class OpenIdentifierFilter(TypedDict, total=False):
    """Which open identifiers a list or a search takes.

    Example::

        page = await lekto.open_identifiers.page(kind="iban", recommended=True)

    """

    source: OpenSource
    """Only those learned from confirmed documents, or only suggested ones."""
    kind: IdentifierKind
    """Only identifiers of this kind."""
    recommended: bool
    """Only those their documents recommend for a contact."""


class JobFilter(TypedDict, total=False):
    """Which jobs a list takes.

    An empty list raises ``ValueError``: leave the key out for no filter.

    Example::

        async for job in lekto.jobs.list(state=["failed"], kind="pipeline.node"):
            print(job.error)

    """

    state: Sequence[JobState]
    """Only jobs in these states."""
    kind: JobKind
    """Only jobs of this kind, such as ``pipeline.node``."""


class MailFilter(TypedDict, total=False):
    """Which mails of a mailbox's log a list takes.

    An empty list raises ``ValueError``: leave the key out for no filter.

    Example::

        page = await lekto.mailboxes.mails_page(mailbox_id, outcome=["failed"])

    """

    outcome: Sequence[MailOutcome]
    """Only mails with these outcomes."""
    rule_id: Id
    """Only mails this mail rule took."""


class FolderFileFilter(TypedDict, total=False):
    """Which files of an intake folder's log a list takes.

    An empty list raises ``ValueError``: leave the key out for no filter.

    Example::

        page = await lekto.intake_folders.files_page(folder_id, outcome=["failed"])

    """

    outcome: Sequence[FolderOutcome]
    """Only files with these outcomes."""
    rule_id: Id
    """Only files this folder rule took."""


class DeliveryFilter(TypedDict, total=False):
    """Which deliveries of a webhook's log a list takes.

    An empty list raises ``ValueError``: leave the key out for no filter.

    Example::

        page = await lekto.webhooks.deliveries_page(webhook_id, outcome=["gave_up"])

    """

    outcome: Sequence[DeliveryOutcome]
    """Only deliveries with these outcomes."""
    event_type: str
    """Only deliveries of this event."""


class AutomationFilter(TypedDict, total=False):
    """Which documents a report of the automation looks at.

    An empty list raises ``ValueError``: leave the key out for no filter.

    Example::

        report = await lekto.automation.get(channel=["mail"], period="30d", tz="Europe/Berlin")

    """

    channel: Sequence[Channel]
    """Only documents that came in these ways."""
    period: Period
    """The time to look back on."""
    tz: str
    """The IANA time zone the days and months are counted in."""
    via: DecidedVia
    """Only the decisions made in Lekto itself (``session``) or over an API token (``token``)."""


class DocumentCounts(TypedDict, total=False):
    """Whether a list of master data counts the documents of each item.

    Example::

        for contact in await lekto.contacts.list(document_counts=True):
            print(contact.name, contact.document_count)

    """

    document_counts: bool
    """Count the documents of each item."""
    all_users: bool
    """Count every user's documents, not only the caller's reach (admins)."""


class PagePick(TypedDict):
    """One page of a part of a page edit."""

    page: int
    """The page of the source, from 1; an image's frames."""
    source: NotRequired[int]
    """0 (the default): the document's original; 1, 2, …: the files sent along, then the
    originals of the other documents, in their order."""
    rotate: NotRequired[Literal[0, 90, 180, 270]]
    """Degrees clockwise, beyond how the page is shown now."""


class EditPart(TypedDict):
    """One part of a page edit: its pages, and whether it replaces the document."""

    pages: Sequence[PagePick]
    """Its pages in their order; each page goes in one part at most."""
    replaces: NotRequired[bool]
    """It becomes the document's next version; every other part becomes a new document."""
