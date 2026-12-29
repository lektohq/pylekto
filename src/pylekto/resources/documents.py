"""``/documents``: the documents, their files, text, facts and processing."""

import json
from typing import TYPE_CHECKING, Any, Literal, Unpack

from pylekto._http import Part, Upload, body, cursor_items, file_part, query, refuse_unknown
from pylekto._versions import Answer
from pylekto.models import (
    BulkOperationOutAny,
    BulkRequest,
    ConditionsOut,
    ConfirmRequest,
    DocumentAccepted,
    DocumentChangedAny,
    DocumentCountOut,
    DocumentDetailsAny,
    DocumentFacetsOut,
    DocumentFilesOut,
    DocumentListSort,
    DocumentOrderOut,
    DocumentOutOfReach,
    DocumentPageAny,
    DocumentPatch,
    DocumentPreviewOutAny,
    DocumentSumsOut,
    DocumentTextOut,
    EditedDocumentsAny,
    ExchangeNode,
    FactDecisionIn,
    FactsOutAny,
    LaterIn,
    ListedDocumentAny,
    LogEntryAny,
    OriginOutAny,
    PagePreviews,
    PlaceOutAny,
    ReadingOutAny,
    ReprocessRequest,
    ResubmissionIn,
    ResubmissionState,
    RetentionIn,
    RetentionState,
    ReviewOutAny,
    RunExchangeOutAny,
    SeriesPlaceOut,
    StreamOutAny,
)
from pylekto.resources._base import Resource
from pylekto.types import BulkFilter, DocumentFilter, ListedFilter

if TYPE_CHECKING:
    import builtins
    from collections.abc import AsyncIterator, Mapping, Sequence
    from uuid import UUID

    from pylekto.models import (
        AllGroupFilterConditionSchemaInput,
        AnyGroupFilterConditionSchemaInput,
        IdentifierKind,
        ImportedMetadataIn,
    )
    from pylekto.types import EditPart, Id

_CHANGED: Answer[DocumentChangedAny | DocumentOutOfReach] = Answer(
    DocumentChangedAny | DocumentOutOfReach
)
_CONFIRMED: Answer[DocumentDetailsAny | DocumentOutOfReach] = Answer(
    DocumentDetailsAny | DocumentOutOfReach
)
_BULK: Answer[BulkOperationOutAny] = Answer(BulkOperationOutAny)
_LOG: Answer[list[LogEntryAny]] = Answer(list[LogEntryAny])
_EXCHANGES: Answer[list[RunExchangeOutAny]] = Answer(list[RunExchangeOutAny])
_READING: Answer[ReadingOutAny] = Answer(ReadingOutAny)
_STRUCTURE = Answer(dict[str, Any])
_DETAILS: Answer[DocumentDetailsAny] = Answer(DocumentDetailsAny)
_FACTS: Answer[FactsOutAny] = Answer(FactsOutAny)
_PREVIEW: Answer[DocumentPreviewOutAny] = Answer(DocumentPreviewOutAny)
_EDITED: Answer[EditedDocumentsAny] = Answer(EditedDocumentsAny)
_ORIGIN: Answer[OriginOutAny] = Answer(OriginOutAny)
_PAGE: Answer[DocumentPageAny] = Answer(DocumentPageAny)
_PLACE: Answer[PlaceOutAny] = Answer(PlaceOutAny)
_REVIEW: Answer[ReviewOutAny] = Answer(ReviewOutAny)
_SERIES: Answer[SeriesPlaceOut | None] = Answer(SeriesPlaceOut | None)
_STREAM: Answer[StreamOutAny] = Answer(StreamOutAny)


class DocumentsResource(Resource):
    """The documents the token's user may see, and what Lekto read in them."""

    def list(
        self,
        *,
        sort: DocumentListSort | None = None,
        sort_field_id: Id | None = None,
        page_size: int | None = None,
        **filters: Unpack[ListedFilter],
    ) -> AsyncIterator[ListedDocumentAny]:
        """Iterate over every document the filters take, page after page.

        Args:
            sort: The order; ``field`` or ``-field`` sorts by ``sort_field_id``.
            sort_field_id: The field to sort by.
            page_size: How many documents each request fetches.
            **filters: Which documents (:class:`pylekto.types.ListedFilter`).

        Example::

            async for document in lekto.documents.list(lane=["red"], sort="-created_at"):
                print(document.id, document.title)

        """
        refuse_unknown(filters, ListedFilter)

        async def fetch(cursor: str | None) -> DocumentPageAny:
            return await self.page(
                cursor=cursor,
                limit=page_size,
                sort=sort,
                sort_field_id=sort_field_id,
                **filters,
            )

        return cursor_items(fetch)

    async def page(
        self,
        *,
        cursor: str | None = None,
        offset: int | None = None,
        limit: int | None = None,
        sort: DocumentListSort | None = None,
        sort_field_id: Id | None = None,
        **filters: Unpack[ListedFilter],
    ) -> DocumentPageAny:
        """Return one page of documents; ``next_cursor`` leads to the next.

        Args:
            cursor: Where the page starts: the ``next_cursor`` of the page before.
            offset: Skip so many documents (pages by number); with ``cursor``, after it.
            limit: How many documents the page holds at most.
            sort: The order; ``field`` or ``-field`` sorts by ``sort_field_id``.
            sort_field_id: The field to sort by.
            **filters: Which documents (:class:`pylekto.types.ListedFilter`).

        Example::

            page = await lekto.documents.page(limit=20, in_inbox=True)
            more = await lekto.documents.page(cursor=page.next_cursor, limit=20, in_inbox=True)

        """
        refuse_unknown(filters, ListedFilter)

        params = query(
            cursor=cursor,
            offset=offset,
            limit=limit,
            sort=sort,
            sort_field_id=sort_field_id,
            **filters,
        )
        return await self._http.call_as("GET", "/documents", _PAGE, params=params)

    async def order(
        self,
        *,
        sort: DocumentListSort | None = None,
        sort_field_id: Id | None = None,
        **filters: Unpack[ListedFilter],
    ) -> DocumentOrderOut:
        """Return the ids of the documents :meth:`list` gives, in its order, without reading them.

        The first 1000; ``total`` counts all that match.

        Args:
            sort: The order; ``field`` or ``-field`` sorts by ``sort_field_id``.
            sort_field_id: The field to sort by.
            **filters: Which documents (:class:`pylekto.types.ListedFilter`).

        Example::

            order = await lekto.documents.order(lane=["yellow"], sort="-created_at")
            following = order.ids[order.ids.index(document.id) + 1]

        """
        refuse_unknown(filters, ListedFilter)

        params = query(sort=sort, sort_field_id=sort_field_id, **filters)
        return await self._http.get("/documents/order", DocumentOrderOut, params=params)

    async def count(self, **filters: Unpack[ListedFilter]) -> DocumentCountOut:
        """Count the documents the filters take.

        Args:
            **filters: Which documents (:class:`pylekto.types.ListedFilter`).

        Example::

            red = await lekto.documents.count(lane=["red"])
            print(red.total)

        """
        refuse_unknown(filters, ListedFilter)

        return await self._http.get("/documents/count", DocumentCountOut, params=query(**filters))

    async def facets(self, **filters: Unpack[ListedFilter]) -> DocumentFacetsOut:
        """Count the documents per value of each filter, within the filters given.

        Args:
            **filters: Which documents (:class:`pylekto.types.ListedFilter`).

        Example::

            facets = await lekto.documents.facets(lane=["yellow"])

        """
        refuse_unknown(filters, ListedFilter)

        return await self._http.get("/documents/facets", DocumentFacetsOut, params=query(**filters))

    async def sums(
        self, sum_field_id: Sequence[Id], **filters: Unpack[ListedFilter]
    ) -> DocumentSumsOut:
        """Add up amount and number fields over the documents the filters take, as a lens does.

        An amount adds up per currency. A field of another data type answers 422.

        Args:
            sum_field_id: The fields to add up, one to ten.
            **filters: Which documents (:class:`pylekto.types.ListedFilter`).

        Example::

            sums = await lekto.documents.sums([amount_id], lane=["green"])
            for total in sums.sums:
                print(total.currency, total.total, total.documents)

        """
        refuse_unknown(filters, ListedFilter)

        params = query(sum_field_id=sum_field_id, **filters)
        return await self._http.get("/documents/sums", DocumentSumsOut, params=params)

    async def stream(self, **filters: Unpack[DocumentFilter]) -> StreamOutAny:
        """Return the documents of the stream view, by lane.

        Args:
            **filters: Which documents (:class:`pylekto.types.DocumentFilter`).

        Example::

            stream = await lekto.documents.stream(in_inbox=True)
            print([lane.kind for lane in stream.lanes])

        """
        refuse_unknown(filters, DocumentFilter)

        params = query(**filters)
        return await self._http.call_as("GET", "/documents/stream", _STREAM, params=params)

    async def conditions_ref(
        self, conditions: AllGroupFilterConditionSchemaInput | AnyGroupFilterConditionSchemaInput
    ) -> ConditionsOut:
        """Return the reference that stands for conditions in a filter (``conditions``).

        Only the caller opens it; the same conditions give the same reference.

        Args:
            conditions: A group of conditions, as those of a rule, with lenses among them.

        Example::

            sealed = await lekto.documents.conditions_ref(
                AllGroupFilterConditionSchemaInput(
                    all=[FilterConditionSchema(field="relation", op="missing")]
                )
            )
            documents = lekto.documents.list(conditions=sealed.ref)

        """
        return await self._http.call(
            "POST", "/documents/conditions", ConditionsOut, json={"conditions": body(conditions)}
        )

    async def conditions(self, ref: str) -> ConditionsOut:
        """Return the conditions a reference stands for.

        Args:
            ref: The reference, from :meth:`conditions_ref` or an address.

        Example::

            sealed = await lekto.documents.conditions(ref)
            print(sealed.conditions)

        """
        return await self._http.get(t"/documents/conditions/{ref}", ConditionsOut)

    async def get(self, document_id: Id) -> DocumentDetailsAny:
        """Return a document with its metadata, fields and state.

        Args:
            document_id: The document.

        Example::

            document = await lekto.documents.get(document_id)
            print(document.title, document.lane)

        """
        return await self._http.call_as("GET", t"/documents/{document_id}", _DETAILS)

    async def upload(
        self,
        file: Upload,
        filename: str,
        *,
        space_id: Id | None = None,
        channel: Literal["migration"] | None = None,
        uploaded_by: Id | None = None,
        metadata: ImportedMetadataIn | None = None,
    ) -> DocumentAccepted:
        """Upload a file; Lekto processes it in the background.

        A file that lies in Lekto already raises :class:`pylekto.LektoConflictError` with the
        document it collided with, if the caller may read it.

        Args:
            file: The content: PDF, JPEG, PNG, TIFF or a mail (``.eml``), as bytes or a file.
            filename: The name of the file.
            space_id: The space it goes to; default: the uploader's personal space.
            channel: ``migration`` for imports from another system (admins only).
            uploaded_by: The user named as uploader (admins only).
            metadata: With ``channel="migration"``: the metadata the document comes with
                (admins only).

        Example::

            with open("invoice.pdf", "rb") as file:
                accepted = await lekto.documents.upload(file, "invoice.pdf")
            print(accepted.id)

        """
        fields = {
            "space_id": space_id,
            "channel": channel,
            "uploaded_by": uploaded_by,
            "metadata": None if metadata is None else json.dumps(body(metadata)),
        }
        parts = [file_part(file, filename)]
        parts += [(name, (None, str(value))) for name, value in fields.items() if value is not None]
        return await self._http.call("POST", "/documents", DocumentAccepted, files=parts)

    async def update(
        self, document_id: Id, changes: DocumentPatch, *, confirm: bool | None = None
    ) -> DocumentChangedAny | DocumentOutOfReach:
        """Change a document's metadata; only the values set in ``changes`` change.

        Args:
            document_id: The document.
            changes: The new values.
            confirm: Whether the change confirms the document (default: Lekto's).

        Example::

            changed = await lekto.documents.update(document_id, DocumentPatch(title="Rent"))

        """
        return await self._http.call_as(
            "PATCH",
            t"/documents/{document_id}",
            _CHANGED,
            params=query(confirm=confirm),
            json=body(changes),
        )

    async def dry_run(
        self, document_id: Id, changes: DocumentPatch, *, confirm: bool | None = None
    ) -> DocumentPreviewOutAny:
        """Show what a change of the metadata would do, without making it.

        Args:
            document_id: The document.
            changes: The new values.
            confirm: Whether the change would confirm the document.

        Example::

            preview = await lekto.documents.dry_run(document_id, DocumentPatch(title="Rent"))

        """
        return await self._http.call_as(
            "POST",
            t"/documents/{document_id}/dry-run",
            _PREVIEW,
            params=query(confirm=confirm),
            json=body(changes),
        )

    async def delete(self, document_id: Id) -> None:
        """Delete a document.

        Args:
            document_id: The document.

        Example::

            await lekto.documents.delete(document_id)

        """
        await self._http.call_empty("DELETE", t"/documents/{document_id}")

    async def accept(self, document_id: Id) -> DocumentDetailsAny:
        """Take in a document that came in red because its file lies in the trash.

        It is processed from the nodes after receiving; the one in the trash stays there.

        Args:
            document_id: The red document.

        Example::

            document = await lekto.documents.accept(document_id)

        """
        return await self._http.call_as("POST", t"/documents/{document_id}/accept", _DETAILS)

    async def discard(self, document_id: Id) -> None:
        """Delete a document that came in red because its file lies in the trash, for good.

        Args:
            document_id: The red document.

        Example::

            await lekto.documents.discard(document_id)

        """
        await self._http.call_empty("POST", t"/documents/{document_id}/discard")

    async def move(self, document_id: Id, space_id: Id) -> None:
        """Move a document to another space.

        Args:
            document_id: The document.
            space_id: The space it goes to.

        Example::

            await lekto.documents.move(document_id, space_id)

        """
        await self._http.call_empty(
            "POST", t"/documents/{document_id}/move", json={"space_id": str(space_id)}
        )

    async def original(self, document_id: Id) -> bytes:
        """Download the original file of the current version.

        Args:
            document_id: The document.

        Example::

            content = await lekto.documents.original(document_id)

        """
        return await self._http.download(t"/documents/{document_id}/original")

    async def version_original(self, document_id: Id, number: int) -> bytes:
        """Download the original file of a version.

        Args:
            document_id: The document.
            number: The version, from 1.

        Example::

            first = await lekto.documents.version_original(document_id, 1)

        """
        return await self._http.download(t"/documents/{document_id}/versions/{number}/original")

    async def archive(self, document_id: Id) -> bytes:
        """Download the archive PDF (PDF/A with a text layer).

        Args:
            document_id: The document.

        Example::

            pdf = await lekto.documents.archive(document_id)

        """
        return await self._http.download(t"/documents/{document_id}/archive")

    async def preview(self, document_id: Id) -> bytes:
        """Download the preview image of the first page (WebP).

        Args:
            document_id: The document.

        Example::

            image = await lekto.documents.preview(document_id)

        """
        return await self._http.download(t"/documents/{document_id}/preview")

    async def page_image(self, document_id: Id, number: int) -> bytes:
        """Download the image of one page (WebP).

        Args:
            document_id: The document.
            number: The page, from 1.

        Example::

            image = await lekto.documents.page_image(document_id, 2)

        """
        return await self._http.download(t"/documents/{document_id}/pages/{number}")

    async def text(
        self, document_id: Id, *, offset: int | None = None, limit: int | None = None
    ) -> DocumentTextOut:
        """Return the recognised text, or a part of it.

        Args:
            document_id: The document.
            offset: Where the part starts, in characters.
            limit: How many characters it holds at most.

        Example::

            text = await lekto.documents.text(document_id)
            print(text.text)

        """
        return await self._http.get(
            t"/documents/{document_id}/text",
            DocumentTextOut,
            params=query(offset=offset, limit=limit),
        )

    async def structure(self, document_id: Id) -> dict[str, Any]:
        """Return the parsed structure of the text (its form is Lekto's own).

        Args:
            document_id: The document.

        Example::

            structure = await lekto.documents.structure(document_id)

        """
        return await self._http.call_as("GET", t"/documents/{document_id}/structure", _STRUCTURE)

    async def exchanges(
        self, document_id: Id, node: ExchangeNode
    ) -> builtins.list[RunExchangeOutAny]:
        """Return what a node sent to the language model and what came back.

        Args:
            document_id: The document.
            node: ``ocr``, ``signal_llm`` or ``fields``.

        Example::

            for exchange in await lekto.documents.exchanges(document_id, "fields"):
                print([call.model for call in exchange.calls])

        """
        return await self._http.call_as(
            "GET", t"/documents/{document_id}/exchanges/{node}", _EXCHANGES
        )

    async def log(self, document_id: Id) -> builtins.list[LogEntryAny]:
        """Return the processing log: each node, its outcome and its reasons.

        Args:
            document_id: The document.

        Example::

            for entry in await lekto.documents.log(document_id):
                print(entry.node, entry.outcome)

        """
        return await self._http.call_as("GET", t"/documents/{document_id}/log", _LOG)

    async def retry(self, document_id: Id) -> DocumentDetailsAny:
        """Repeat the node that failed.

        Args:
            document_id: The document.

        Example::

            document = await lekto.documents.retry(document_id)

        """
        return await self._http.call_as("POST", t"/documents/{document_id}/retry", _DETAILS)

    async def vision(self, document_id: Id) -> DocumentDetailsAny:
        """Have the vision language model read the document.

        Args:
            document_id: The document.

        Example::

            document = await lekto.documents.vision(document_id)

        """
        return await self._http.call_as("POST", t"/documents/{document_id}/vision", _DETAILS)

    async def reprocess(self, document_id: Id, request: ReprocessRequest) -> DocumentDetailsAny:
        """Process the document again from a node.

        Args:
            document_id: The document.
            request: The node to start from.

        Example::

            await lekto.documents.reprocess(document_id, ReprocessRequest(from_node="ocr"))

        """
        return await self._http.call_as(
            "POST", t"/documents/{document_id}/reprocess", _DETAILS, json=body(request)
        )

    async def facts(self, document_id: Id) -> FactsOutAny:
        """Return what the document shows of its contact: identifiers, codes, roles.

        Args:
            document_id: The document.

        Example::

            facts = await lekto.documents.facts(document_id)

        """
        return await self._http.call_as("GET", t"/documents/{document_id}/facts", _FACTS)

    async def decide_fact(self, document_id: Id, decision: FactDecisionIn) -> FactsOutAny:
        """Decide about a fact of the document: confirm, reject or correct it.

        Args:
            document_id: The document.
            decision: What to do with which fact.

        Example::

            facts = await lekto.documents.decide_fact(document_id, decision)

        """
        return await self._http.call_as(
            "POST", t"/documents/{document_id}/facts/decisions", _FACTS, json=body(decision)
        )

    async def place(self, document_id: Id, kind: IdentifierKind, ref: str) -> PlaceOutAny:
        """Return where an identifier stands in the document.

        Args:
            document_id: The document.
            kind: The kind of the identifier, such as ``iban``.
            ref: The reference to its value (from the facts or ``identifiers``).

        Example::

            place = await lekto.documents.place(document_id, "iban", ref)

        """
        return await self._http.call_as(
            "GET", t"/documents/{document_id}/places/{kind}/{ref}", _PLACE
        )

    async def series(self, document_id: Id, *, tz: str | None = None) -> SeriesPlaceOut | None:
        """Return where a document stands in its series, or ``None`` if it stands in none.

        Args:
            document_id: The document.
            tz: The IANA time zone the months of the series are counted in.

        Example::

            place = await lekto.documents.series(document_id, tz="Europe/Berlin")
            if place is not None:
                print(place.cadence, place.next_date)

        """
        return await self._http.call_as(
            "GET", t"/documents/{document_id}/series", _SERIES, params=query(tz=tz)
        )

    async def files(self, document_id: Id) -> DocumentFilesOut:
        """Return the document's files and their metadata.

        Args:
            document_id: The document.

        Example::

            files = await lekto.documents.files(document_id)

        """
        return await self._http.get(t"/documents/{document_id}/files", DocumentFilesOut)

    async def reading(self, document_id: Id) -> ReadingOutAny:
        """Return how the text was read: the way, its confidence, the vision model's offer.

        Args:
            document_id: The document.

        Example::

            reading = await lekto.documents.reading(document_id)

        """
        return await self._http.call_as("GET", t"/documents/{document_id}/reading", _READING)

    async def review(self, document_id: Id) -> ReviewOutAny:
        """Return what the model proposed for the document.

        Args:
            document_id: The document.

        Example::

            review = await lekto.documents.review(document_id)

        """
        return await self._http.call_as("GET", t"/documents/{document_id}/review", _REVIEW)

    async def confirm(
        self, document_id: Id, request: ConfirmRequest | None = None
    ) -> DocumentDetailsAny | DocumentOutOfReach:
        """Confirm a document from the inbox, with changes if given.

        Args:
            document_id: The document.
            request: Changes, whether to accept the suggestions, where to resume.

        Example::

            await lekto.documents.confirm(document_id)

        """
        request = request if request is not None else ConfirmRequest()
        return await self._http.call_as(
            "POST", t"/documents/{document_id}/confirm", _CONFIRMED, json=body(request)
        )

    async def mark_seen(self, document_id: Id) -> None:
        """Mark a document as seen.

        Args:
            document_id: The document.

        Example::

            await lekto.documents.mark_seen(document_id)

        """
        await self._http.call_empty("PUT", t"/documents/{document_id}/seen")

    async def mark_new(self, document_id: Id) -> None:
        """Mark a document as new again.

        Args:
            document_id: The document.

        Example::

            await lekto.documents.mark_new(document_id)

        """
        await self._http.call_empty("DELETE", t"/documents/{document_id}/seen")

    async def resubmission(self, document_id: Id) -> ResubmissionState:
        """Return a document's resubmission and the rules by its date that reach the document.

        Editors of its space and admins; a reader is refused (:class:`pylekto.LektoForbiddenError`).

        Args:
            document_id: The document.

        Example::

            state = await lekto.documents.resubmission(document_id)
            if state.resubmission is not None:
                print(state.resubmission.day, state.resubmission.note)

        """
        return await self._http.get(t"/documents/{document_id}/resubmission", ResubmissionState)

    async def set_resubmission(
        self, document_id: Id, resubmission: ResubmissionIn
    ) -> ResubmissionState:
        """Set the day a document's editors want to look at it again, with a note.

        It replaces the one the document has; a day before today is refused
        (:class:`pylekto.LektoValidationError`).

        Args:
            document_id: The document.
            resubmission: The day and the note.

        Example::

            await lekto.documents.set_resubmission(
                document_id, ResubmissionIn(day=date(2027, 3, 1), note="Has the refund come?")
            )

        """
        return await self._http.call(
            "PUT",
            t"/documents/{document_id}/resubmission",
            ResubmissionState,
            json=body(resubmission),
        )

    async def delete_resubmission(self, document_id: Id) -> None:
        """Remove a document's resubmission.

        Args:
            document_id: The document.

        Example::

            await lekto.documents.delete_resubmission(document_id)

        """
        await self._http.call_empty("DELETE", t"/documents/{document_id}/resubmission")

    async def resubmit_later(self, document_id: Id, later: LaterIn) -> ResubmissionState:
        """Move a due resubmission (today or before) to a later day, as "Later" in the inbox does.

        The reviews the rules by the date ``resubmission`` asked for end; nothing is confirmed.
        Without a due resubmission Lekto refuses (:class:`pylekto.LektoConflictError`).

        Args:
            document_id: The document.
            later: The new day, and a new note (``None`` keeps the one it has).

        Example::

            await lekto.documents.resubmit_later(document_id, LaterIn(day=date(2027, 4, 1)))

        """
        return await self._http.call(
            "POST",
            t"/documents/{document_id}/resubmission/later",
            ResubmissionState,
            json=body(later),
        )

    async def retention(self, document_id: Id) -> RetentionState:
        """Return a document's retention date and every period that holds for it.

        Args:
            document_id: The document.

        Example::

            state = await lekto.documents.retention(document_id)
            if state.retention is not None:
                print(state.retention.until)

        """
        return await self._http.get(t"/documents/{document_id}/retention", RetentionState)

    async def set_retention(self, document_id: Id, retention: RetentionIn) -> RetentionState:
        """Set a document's retention date by hand: a day (``until``) or for good (``never``).

        It holds over every period, an earlier day too, until :meth:`delete_retention`.

        Args:
            document_id: The document.
            retention: The day, or for good.

        Example::

            await lekto.documents.set_retention(document_id, RetentionIn(until=date(2036, 12, 31)))

        """
        return await self._http.call(
            "PUT", t"/documents/{document_id}/retention", RetentionState, json=body(retention)
        )

    async def delete_retention(self, document_id: Id) -> RetentionState:
        """Let go of the retention date set by hand: the document's periods give it again.

        Args:
            document_id: The document.

        Example::

            state = await lekto.documents.delete_retention(document_id)

        """
        return await self._http.call(
            "DELETE", t"/documents/{document_id}/retention", RetentionState
        )

    async def hide(self, document_id: Id) -> None:
        """Hide a document: it leaves lists, searches, counts, lenses and the stream.

        Filters with ``hidden`` find it again; rules read, change and run it as before.

        Args:
            document_id: The document.

        Example::

            await lekto.documents.hide(document_id)

        """
        await self._http.call_empty("PUT", t"/documents/{document_id}/hidden")

    async def unhide(self, document_id: Id) -> None:
        """Show a hidden document again.

        Args:
            document_id: The document.

        Example::

            await lekto.documents.unhide(document_id)

        """
        await self._http.call_empty("DELETE", t"/documents/{document_id}/hidden")

    async def origin(self, document_id: Id) -> OriginOutAny:
        """Return where the document came from: upload, mail or migration.

        Args:
            document_id: The document.

        Example::

            origin = await lekto.documents.origin(document_id)

        """
        return await self._http.call_as("GET", t"/documents/{document_id}/origin", _ORIGIN)

    async def add_version(self, document_id: Id, file: Upload, filename: str) -> DocumentDetailsAny:
        """Replace the document's file with a new version.

        Args:
            document_id: The document.
            file: The new content: PDF, JPEG, PNG or TIFF.
            filename: The name of the file.

        Example::

            document = await lekto.documents.add_version(document_id, content, "scan.pdf")

        """
        return await self._http.call_as(
            "POST",
            t"/documents/{document_id}/versions",
            _DETAILS,
            files=[file_part(file, filename)],
        )

    async def edit_pages(self, document_id: Id, file: Upload, filename: str) -> PagePreviews:
        """Show the pages of a file that an edit could add to the document.

        Args:
            document_id: The document.
            file: The file: PDF, JPEG, PNG or TIFF.
            filename: The name of the file.

        Example::

            pages = await lekto.documents.edit_pages(document_id, content, "more.pdf")

        """
        return await self._http.call(
            "POST",
            t"/documents/{document_id}/edit/pages",
            PagePreviews,
            files=[file_part(file, filename)],
        )

    async def edit(
        self,
        document_id: Id,
        parts: Sequence[EditPart],
        *,
        files: Sequence[tuple[str, Upload]] = (),
        documents: Sequence[Id] = (),
        target: Id | None = None,
        originals: Mapping[UUID, str] | Mapping[str, str] | None = None,
    ) -> EditedDocumentsAny:
        """Edit the pages: reorder, rotate, split, merge, take pages from other files.

        Args:
            document_id: The document.
            parts: Each a list of pages and whether it replaces the document; every other part
                becomes a new document.
            files: Files whose pages the parts take (sources 1, 2, …), as name and content.
            documents: Other documents whose pages the parts take (the sources after the files).
            target: In a merge, the document the replacing part makes the next version of.
            originals: The files the pages were chosen from: the ``sha256`` read of this document
                and of each in ``documents``, by its id. If one has another file by now, Lekto
                changes nothing (:class:`pylekto.LektoConflictError`).

        Example::

            split = await lekto.documents.edit(
                document_id,
                [{"pages": [{"page": 1}], "replaces": True}, {"pages": [{"page": 2}]}],
            )

        """
        sent = [{**part, "pages": [*part["pages"]]} for part in parts]
        fields: list[tuple[str, Part]] = [("parts", (None, json.dumps(sent)))]
        if documents:
            fields.append(("documents", (None, json.dumps([str(other) for other in documents]))))
        if target is not None:
            fields.append(("target", (None, str(target))))
        if originals is not None:
            read = {str(document): sha256 for document, sha256 in originals.items()}
            fields.append(("originals", (None, json.dumps(read))))
        fields += [file_part(content, name, "files") for name, content in files]
        return await self._http.call_as(
            "POST", t"/documents/{document_id}/edit", _EDITED, files=fields
        )

    async def bulk(
        self, request: BulkRequest, **filters: Unpack[BulkFilter]
    ) -> BulkOperationOutAny:
        """Change many documents at once, in the background.

        Args:
            request: The action, and the documents by id or by a search.
            **filters: Which documents, if ``request`` names none by id
                (:class:`pylekto.types.BulkFilter`).

        Example::

            operation = await lekto.documents.bulk(request, lane=["yellow"])
            progress = await lekto.documents.bulk_progress(operation.id)

        """
        refuse_unknown(filters, BulkFilter)

        return await self._http.call_as(
            "POST", "/documents/bulk", _BULK, params=query(**filters), json=body(request)
        )

    async def bulk_progress(self, operation_id: Id) -> BulkOperationOutAny:
        """Return the progress of a change of many documents.

        Args:
            operation_id: The change, as :meth:`bulk` returned it.

        Example::

            progress = await lekto.documents.bulk_progress(operation.id)
            print(progress.done, progress.total)

        """
        return await self._http.call_as("GET", t"/documents/bulk/{operation_id}", _BULK)
