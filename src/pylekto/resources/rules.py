"""``/rules`` and ``/templates``: what Lekto does with documents by itself, and its templates."""

from typing import TYPE_CHECKING

from pylekto._http import body, cursor_items, query
from pylekto._versions import Answer
from pylekto.exceptions import LektoResponseError
from pylekto.models import (
    ApplyPreviewItemOutAny,
    ApplyPreviewOutAny,
    ApplyPreviewRequest,
    ApplyRequest,
    PresetExportOut,
    RuleApplicationOutAny,
    RuleChange,
    RuleCreate,
    RuleDateSampleIn,
    RuleDateSampleOut,
    RuleDatesOut,
    RuleOutAny,
    RulePatch,
    RuleVersionOutAny,
    TemplatePreviewIn,
    TemplatePreviewOutAny,
    TextHitsOut,
)
from pylekto.resources._base import Resource

if TYPE_CHECKING:
    import builtins
    from collections.abc import AsyncIterator

    from pylekto.models import RuleScope
    from pylekto.types import Id

_APPLICATION: Answer[RuleApplicationOutAny] = Answer(RuleApplicationOutAny)
_RULES: Answer[list[RuleOutAny]] = Answer(list[RuleOutAny])
_VERSIONS: Answer[list[RuleVersionOutAny]] = Answer(list[RuleVersionOutAny])
_RULE: Answer[RuleOutAny] = Answer(RuleOutAny)
_VERSION: Answer[RuleVersionOutAny] = Answer(RuleVersionOutAny)
_PREVIEW: Answer[ApplyPreviewOutAny] = Answer(ApplyPreviewOutAny)
_TEMPLATE: Answer[TemplatePreviewOutAny] = Answer(TemplatePreviewOutAny)
_SAMPLE: Answer[RuleDateSampleOut | None] = Answer(RuleDateSampleOut | None)


class RulesResource(Resource):
    """The rules: conditions and actions Lekto applies to documents, with their versions."""

    async def list(
        self,
        *,
        scope: RuleScope | None = None,
        space_id: Id | None = None,
        include_disabled: bool | None = None,
        all_users: bool | None = None,
    ) -> builtins.list[RuleOutAny]:
        """Return the rules the caller may see, in the order Lekto applies them.

        Args:
            scope: Only global rules, or only those of spaces.
            space_id: Only the rules of this space.
            include_disabled: Whether the disabled rules are listed too; Lekto's default is that
                they are.
            all_users: The rules of every space (admins).

        Example::

            for rule in await lekto.rules.list(include_disabled=True):
                print(rule.name, rule.enabled)

        """
        params = query(
            scope=scope,
            space_id=space_id,
            include_disabled=include_disabled,
            all_users=all_users,
        )
        return await self._http.call_as("GET", "/rules", _RULES, params=params)

    async def create(self, rule: RuleCreate) -> RuleOutAny:
        """Create a rule.

        Args:
            rule: The name, priority, triggers, conditions, actions and scope.

        Example::

            rule = await lekto.rules.create(RuleCreate.model_validate(definition))

        """
        return await self._http.call_as("POST", "/rules", _RULE, json=body(rule))

    async def get(self, rule_id: Id) -> RuleOutAny:
        """Return a rule.

        Args:
            rule_id: The rule.

        Example::

            rule = await lekto.rules.get(rule_id)

        """
        return await self._http.call_as("GET", t"/rules/{rule_id}", _RULE)

    async def replace(self, rule_id: Id, rule: RuleChange) -> RuleOutAny:
        """Replace a rule's definition; the rule gets a new version.

        Args:
            rule_id: The rule.
            rule: The whole new definition.

        Example::

            rule = await lekto.rules.replace(rule_id, RuleChange.model_validate(definition))

        """
        return await self._http.call_as("PUT", t"/rules/{rule_id}", _RULE, json=body(rule))

    async def update(self, rule_id: Id, changes: RulePatch) -> RuleOutAny:
        """Enable or disable a rule.

        Args:
            rule_id: The rule.
            changes: Whether it is enabled.

        Example::

            await lekto.rules.update(rule_id, RulePatch(enabled=False))

        """
        return await self._http.call_as("PATCH", t"/rules/{rule_id}", _RULE, json=body(changes))

    async def delete(self, rule_id: Id) -> None:
        """Delete a rule.

        Args:
            rule_id: The rule.

        Example::

            await lekto.rules.delete(rule_id)

        """
        await self._http.call_empty("DELETE", t"/rules/{rule_id}")

    async def versions(self, rule_id: Id) -> builtins.list[RuleVersionOutAny]:
        """Return every version of a rule.

        Args:
            rule_id: The rule.

        Example::

            versions = await lekto.rules.versions(rule_id)

        """
        return await self._http.call_as("GET", t"/rules/{rule_id}/versions", _VERSIONS)

    async def version(self, rule_id: Id, number: int) -> RuleVersionOutAny:
        """Return one version of a rule.

        Args:
            rule_id: The rule.
            number: The version, from 1.

        Example::

            first = await lekto.rules.version(rule_id, 1)

        """
        return await self._http.call_as("GET", t"/rules/{rule_id}/versions/{number}", _VERSION)

    def preview_apply(
        self, rule_id: Id, *, page_size: int | None = None
    ) -> AsyncIterator[ApplyPreviewItemOutAny]:
        """Iterate over every document a rule would change, page after page.

        It yields the items only. The version and the totals stand on the page
        (:meth:`preview_apply_page`), and the version :meth:`apply` needs comes from there. If
        the rule changes while its pages are read, a page names another version than the first
        and the iterator raises :class:`~pylekto.LektoResponseError`.

        Args:
            rule_id: The rule.
            page_size: How many documents each request looks at; Lekto's default if omitted.

        Example::

            async for item in lekto.rules.preview_apply(rule_id):
                print(item.title, item.changes)

        """
        versions: set[int] = set()

        async def fetch(cursor: str | None) -> ApplyPreviewOutAny:
            values = {"cursor": cursor, "limit": page_size}
            request = ApplyPreviewRequest.model_validate(
                {key: value for key, value in values.items() if value is not None}
            )
            page = await self.preview_apply_page(rule_id, request)
            if versions and page.version not in versions:
                text = (
                    f"The rule changed while its preview was read: version {min(versions)} "
                    f"on the first page, version {page.version} on a later one"
                )
                raise LektoResponseError(text)
            versions.add(page.version)
            return page

        return cursor_items(fetch)

    async def preview_apply_page(
        self, rule_id: Id, request: ApplyPreviewRequest
    ) -> ApplyPreviewOutAny:
        """Show one page of what applying a rule to the existing documents would change.

        Args:
            rule_id: The rule.
            request: Where the page of documents starts, and how many it holds.

        Example::

            page = await lekto.rules.preview_apply_page(rule_id, ApplyPreviewRequest(limit=50))
            more = await lekto.rules.preview_apply_page(
                rule_id, ApplyPreviewRequest(cursor=page.next_cursor, limit=50)
            )

        """
        return await self._http.call_as(
            "POST", t"/rules/{rule_id}/apply/preview", _PREVIEW, json=body(request)
        )

    async def hits(self, rule_id: Id, document_id: Id) -> TextHitsOut:
        """Return where a rule's text conditions hit a document.

        Args:
            rule_id: The rule.
            document_id: The document.

        Example::

            hits = await lekto.rules.hits(rule_id, document_id)

        """
        return await self._http.get(t"/rules/{rule_id}/apply/hits/{document_id}", TextHitsOut)

    async def apply(self, rule_id: Id, request: ApplyRequest) -> RuleApplicationOutAny:
        """Apply a version of a rule to existing documents, in the background.

        Args:
            rule_id: The rule.
            request: The version, the documents and the conflicts to accept.

        Example::

            application = await lekto.rules.apply(rule_id, request)
            progress = await lekto.rules.application(application.id)

        """
        return await self._http.call_as(
            "POST", t"/rules/{rule_id}/apply", _APPLICATION, json=body(request)
        )

    async def dates(self) -> RuleDatesOut:
        """Return when the rules with the trigger ``date`` run each day: the time and time zone.

        Example::

            dates = await lekto.rules.dates()
            print(dates.time, dates.time_zone)

        """
        return await self._http.get("/rules/dates", RuleDatesOut)

    async def date_sample(self, request: RuleDateSampleIn) -> RuleDateSampleOut | None:
        """Return the document a trigger ``date``, saved or not, reaches next.

        The one whose date reaches the trigger's day next, today included; if no document's day
        comes, the one whose day passed last (``passed``); ``None`` if no document has the date.
        Only documents within reach count.

        Args:
            request: The trigger and the space of a space rule.

        Example::

            shift = DateShiftSchema(count=-14, unit="days")
            trigger = DateTriggerSchema(base="field", field_id=cancellable_by, shift=shift)
            sample = await lekto.rules.date_sample(RuleDateSampleIn(date=trigger))
            if sample is not None:
                print(sample.title, sample.reached)

        """
        return await self._http.call_as("POST", "/rules/dates/sample", _SAMPLE, json=body(request))

    async def application(self, application_id: Id) -> RuleApplicationOutAny:
        """Return the progress of applying a rule.

        Args:
            application_id: The application, as :meth:`apply` returned it.

        Example::

            progress = await lekto.rules.application(application_id)

        """
        return await self._http.call_as("GET", t"/rule-applications/{application_id}", _APPLICATION)

    async def preview_template(self, template: TemplatePreviewIn) -> TemplatePreviewOutAny:
        """Check a template and render it with a document.

        Args:
            template: The template, its purpose and the document to render it with.

        Example::

            preview = await lekto.rules.preview_template(
                TemplatePreviewIn(template="{{ title }}", document_id=document_id)
            )

        """
        return await self._http.call_as(
            "POST", "/templates/preview", _TEMPLATE, json=body(template)
        )

    async def export(self, rule_id: Id) -> PresetExportOut:
        """Return the rule as a preset: YAML without ids, URLs or secrets.

        Args:
            rule_id: The rule.

        Example::

            text = (await lekto.rules.export(rule_id)).yaml

        """
        return await self._http.call("GET", t"/rules/{rule_id}/export", PresetExportOut)
