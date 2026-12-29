"""``/proposals``: names proposed as master data by who may not create it."""

from typing import TYPE_CHECKING

from pylekto._http import body, query
from pylekto._versions import Answer
from pylekto.models import ProposalCreate, ProposalOut
from pylekto.resources._base import Resource

if TYPE_CHECKING:
    import builtins

    from pylekto.models import ProposalStatus
    from pylekto.types import Id

_PROPOSALS = Answer(list[ProposalOut])


class ProposalsResource(Resource):
    """The contacts, document types and document tags proposed for documents.

    Who may create the kind (``manage:contacts_create``, ``manage:document_types_create``,
    ``manage:tags_create``) decides. Creating it with ``from_proposal_id`` accepts a proposal, as
    ``contacts.create(ContactCreate(name=proposal.name, from_proposal_id=proposal.id))`` does.
    """

    async def list(
        self, *, document_id: Id | None = None, status: ProposalStatus | None = None
    ) -> builtins.list[ProposalOut]:
        """Return the proposals the caller may decide, or those made for a document.

        Args:
            document_id: Those made for this document, for who reads it.
            status: Only those with this status; default: the open ones, or every one with
                ``document_id``.

        Example::

            for proposal in await lekto.proposals.list():
                print(proposal.kind, proposal.name)

        """
        params = query(document_id=document_id, status=status)
        return await self._http.call_as("GET", "/proposals", _PROPOSALS, params=params)

    async def create(self, proposal: ProposalCreate) -> ProposalOut:
        """Propose a name for a document the caller edits.

        One proposal per kind and name: the caller joins the one there is, which opens again if it
        was rejected.

        Args:
            proposal: The kind, the name and the document.

        Example::

            proposal = await lekto.proposals.create(
                ProposalCreate(kind="contact", name="Muster GmbH", document_id=document_id)
            )

        """
        return await self._http.call("POST", "/proposals", ProposalOut, json=body(proposal))

    async def get(self, proposal_id: Id) -> ProposalOut:
        """Return a proposal, for who may create its kind or reads one of its documents.

        Args:
            proposal_id: The proposal.

        Example::

            proposal = await lekto.proposals.get(proposal_id)
            print(proposal.status, proposal.note)

        """
        return await self._http.get(t"/proposals/{proposal_id}", ProposalOut)

    async def reject(self, proposal_id: Id, note: str = "") -> ProposalOut:
        """Reject a proposal; its name is not created.

        One that is not open raises :class:`pylekto.LektoConflictError`.

        Args:
            proposal_id: The proposal.
            note: Why; who proposed it sees it at their documents.

        Example::

            await lekto.proposals.reject(proposal_id, "We have it as Muster GmbH.")

        """
        return await self._http.call(
            "POST", t"/proposals/{proposal_id}/reject", ProposalOut, json={"note": note}
        )
