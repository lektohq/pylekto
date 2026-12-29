"""``/mailboxes`` and ``/mail-rules``: documents that come in by mail.

For admins, from Lekto 0.24.0 on for who has the right ``manage:intake``.
"""

from typing import TYPE_CHECKING, Unpack

from pylekto._http import body, offset_items, query, refuse_unknown
from pylekto._versions import Answer
from pylekto.models import (
    ConnectionTestBody,
    ConnectionTestOut,
    DryRunMailOut,
    MailboxCreate,
    MailboxOutAny,
    MailboxPatch,
    MailOAuthInfo,
    MailOut,
    MailPageOut,
    MailRuleCreate,
    MailRuleDryRun,
    MailRuleOut,
    MailRulePatch,
    MailSummaryOut,
)
from pylekto.resources._base import Resource
from pylekto.types import MailFilter

if TYPE_CHECKING:
    import builtins
    from collections.abc import AsyncIterator

    from pylekto.types import Id

_MAILBOXES: Answer[list[MailboxOutAny]] = Answer(list[MailboxOutAny])
_MAILBOX: Answer[MailboxOutAny] = Answer(MailboxOutAny)
_MAIL_RULES = Answer(list[MailRuleOut])
_DRY_RUN = Answer(list[DryRunMailOut])


class MailboxesResource(Resource):
    """The mailboxes Lekto fetches from (IMAP), and the log of the mails they fetched."""

    async def list(self) -> builtins.list[MailboxOutAny]:
        """Return every mailbox.

        Example::

            for mailbox in await lekto.mailboxes.list():
                print(mailbox.name, mailbox.enabled)

        """
        return await self._http.call_as("GET", "/mailboxes", _MAILBOXES)

    async def oauth(self) -> MailOAuthInfo:
        """Return the redirect URI to enter at a provider that signs in to its mailboxes.

        None without ``LEKTO_PUBLIC_URL``. Signing in itself needs a browser session.

        Example::

            info = await lekto.mailboxes.oauth()
            print(info.redirect_uri)

        """
        return await self._http.get("/mailboxes/oauth", MailOAuthInfo)

    async def create(self, mailbox: MailboxCreate) -> MailboxOutAny:
        """Create a mailbox.

        Args:
            mailbox: The connection, the folders, how often and from when to fetch.

        Example::

            mailbox = await lekto.mailboxes.create(MailboxCreate.model_validate(settings))

        """
        return await self._http.call_as("POST", "/mailboxes", _MAILBOX, json=body(mailbox))

    async def test(self, connection: ConnectionTestBody) -> ConnectionTestOut:
        """Test a connection to a mail server, and list its folders.

        Args:
            connection: Host, port, security and sign-in (or a mailbox's stored password).

        Example::

            result = await lekto.mailboxes.test(ConnectionTestBody.model_validate(settings))

        """
        return await self._http.call(
            "POST", "/mailboxes/test", ConnectionTestOut, json=body(connection)
        )

    async def get(self, mailbox_id: Id) -> MailboxOutAny:
        """Return a mailbox.

        Args:
            mailbox_id: The mailbox.

        Example::

            mailbox = await lekto.mailboxes.get(mailbox_id)

        """
        return await self._http.call_as("GET", t"/mailboxes/{mailbox_id}", _MAILBOX)

    async def update(self, mailbox_id: Id, changes: MailboxPatch) -> MailboxOutAny:
        """Change a mailbox; only the values set in ``changes`` change.

        Args:
            mailbox_id: The mailbox.
            changes: The new values.

        Example::

            await lekto.mailboxes.update(mailbox_id, MailboxPatch(enabled=False))

        """
        return await self._http.call_as(
            "PATCH", t"/mailboxes/{mailbox_id}", _MAILBOX, json=body(changes)
        )

    async def delete(self, mailbox_id: Id) -> None:
        """Delete a mailbox and its mail rules.

        Args:
            mailbox_id: The mailbox.

        Example::

            await lekto.mailboxes.delete(mailbox_id)

        """
        await self._http.call_empty("DELETE", t"/mailboxes/{mailbox_id}")

    async def fetch(self, mailbox_id: Id) -> None:
        """Fetch a mailbox now, in the background.

        Args:
            mailbox_id: The mailbox.

        Example::

            await lekto.mailboxes.fetch(mailbox_id)

        """
        await self._http.call_empty("POST", t"/mailboxes/{mailbox_id}/fetch")

    def mails(
        self,
        mailbox_id: Id,
        *,
        page_size: int | None = None,
        **filters: Unpack[MailFilter],
    ) -> AsyncIterator[MailOut]:
        """Iterate over the log of the mails a mailbox fetched, page after page.

        Args:
            mailbox_id: The mailbox.
            page_size: How many mails each request fetches.
            **filters: Which mails (:class:`pylekto.types.MailFilter`).

        Example::

            async for mail in lekto.mailboxes.mails(mailbox_id, outcome=["failed"]):
                print(mail.subject)

        """
        refuse_unknown(filters, MailFilter)

        async def fetch(offset: int) -> MailPageOut:
            return await self.mails_page(mailbox_id, offset=offset, limit=page_size, **filters)

        return offset_items(fetch)

    async def mails_page(
        self,
        mailbox_id: Id,
        *,
        offset: int | None = None,
        limit: int | None = None,
        **filters: Unpack[MailFilter],
    ) -> MailPageOut:
        """Return one page of the log of the mails a mailbox fetched.

        Args:
            mailbox_id: The mailbox.
            offset: Skip so many mails.
            limit: How many mails the page holds at most.
            **filters: Which mails (:class:`pylekto.types.MailFilter`).

        Example::

            page = await lekto.mailboxes.mails_page(mailbox_id, limit=20)
            print(page.total)

        """
        refuse_unknown(filters, MailFilter)

        params = query(offset=offset, limit=limit, **filters)
        return await self._http.get(t"/mailboxes/{mailbox_id}/mails", MailPageOut, params=params)

    async def mails_summary(self, mailbox_id: Id, *, rule_id: Id | None = None) -> MailSummaryOut:
        """Count the mails of a mailbox's log by outcome.

        Args:
            mailbox_id: The mailbox.
            rule_id: Only mails this mail rule took.

        Example::

            summary = await lekto.mailboxes.mails_summary(mailbox_id)

        """
        return await self._http.get(
            t"/mailboxes/{mailbox_id}/mails/summary", MailSummaryOut, params=query(rule_id=rule_id)
        )


class MailRulesResource(Resource):
    """The mail rules: which mails of a mailbox become documents, for whom, and what then."""

    async def list(self) -> builtins.list[MailRuleOut]:
        """Return every mail rule.

        Example::

            rules = await lekto.mail_rules.list()

        """
        return await self._http.call_as("GET", "/mail-rules", _MAIL_RULES)

    async def create(self, rule: MailRuleCreate) -> MailRuleOut:
        """Create a mail rule.

        Args:
            rule: The mailbox, name, conditions, the parts to take, for whom and what then.

        Example::

            rule = await lekto.mail_rules.create(MailRuleCreate.model_validate(definition))

        """
        return await self._http.call("POST", "/mail-rules", MailRuleOut, json=body(rule))

    async def dry_run(self, rule: MailRuleDryRun) -> builtins.list[DryRunMailOut]:
        """Show which mails of the mailbox a mail rule would take, without taking them.

        Args:
            rule: The rule to try, and the stored rule it would replace.

        Example::

            mails = await lekto.mail_rules.dry_run(MailRuleDryRun.model_validate(definition))

        """
        return await self._http.call_as("POST", "/mail-rules/dry-run", _DRY_RUN, json=body(rule))

    async def get(self, rule_id: Id) -> MailRuleOut:
        """Return a mail rule.

        Args:
            rule_id: The mail rule.

        Example::

            rule = await lekto.mail_rules.get(rule_id)

        """
        return await self._http.get(t"/mail-rules/{rule_id}", MailRuleOut)

    async def update(self, rule_id: Id, changes: MailRulePatch) -> MailRuleOut:
        """Change a mail rule; only the values set in ``changes`` change.

        Args:
            rule_id: The mail rule.
            changes: The new values.

        Example::

            await lekto.mail_rules.update(rule_id, MailRulePatch(enabled=False))

        """
        return await self._http.call(
            "PATCH", t"/mail-rules/{rule_id}", MailRuleOut, json=body(changes)
        )

    async def delete(self, rule_id: Id) -> None:
        """Delete a mail rule.

        Args:
            rule_id: The mail rule.

        Example::

            await lekto.mail_rules.delete(rule_id)

        """
        await self._http.call_empty("DELETE", t"/mail-rules/{rule_id}")
