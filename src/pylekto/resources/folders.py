"""``/intake-folders`` and ``/folder-rules``: documents that come in from folders.

For admins, from Lekto 0.24.0 on for who has the right ``manage:intake``.
"""

from typing import TYPE_CHECKING, Unpack

from pylekto._http import body, offset_items, query, refuse_unknown
from pylekto._versions import Answer
from pylekto.models import (
    DryRunFileOut,
    FolderCheckBody,
    FolderFileOut,
    FolderFilePageOut,
    FolderFileSummaryOut,
    FolderRuleCreate,
    FolderRuleDryRun,
    FolderRuleOut,
    FolderRulePatch,
    IntakeFolderCreate,
    IntakeFolderOut,
    IntakeFolderPatch,
    PathCheckOut,
)
from pylekto.resources._base import Resource
from pylekto.types import FolderFileFilter

if TYPE_CHECKING:
    import builtins
    from collections.abc import AsyncIterator

    from pylekto.types import Id

_FOLDERS = Answer(list[IntakeFolderOut])
_CHECKS = Answer(list[PathCheckOut])
_FOLDER_RULES = Answer(list[FolderRuleOut])
_DRY_RUN = Answer(list[DryRunFileOut])


class IntakeFoldersResource(Resource):
    """The folders in Lekto's container it takes files from, and the log of those files."""

    async def list(self) -> builtins.list[IntakeFolderOut]:
        """Return every intake folder, by name, with the status of its runs.

        Example::

            for folder in await lekto.intake_folders.list():
                print(folder.name, folder.path, folder.enabled)

        """
        return await self._http.call_as("GET", "/intake-folders", _FOLDERS)

    async def create(self, folder: IntakeFolderCreate) -> IntakeFolderOut:
        """Create an intake folder; a worker reads it from then on.

        Args:
            folder: The name, the path in the container, how often to read it and what then.

        Example::

            folder = await lekto.intake_folders.create(
                IntakeFolderCreate(name="Scanner", path="/intake/scanner")
            )

        """
        return await self._http.call("POST", "/intake-folders", IntakeFolderOut, json=body(folder))

    async def check(self, paths: FolderCheckBody) -> builtins.list[PathCheckOut]:
        """Check what lies at a folder's path and its targets in the container.

        Args:
            paths: The path, what happens to a file taken, the targets, and the folder it is.

        Example::

            checks = await lekto.intake_folders.check(FolderCheckBody(path="/intake/scanner"))

        """
        return await self._http.call_as("POST", "/intake-folders/check", _CHECKS, json=body(paths))

    async def get(self, folder_id: Id) -> IntakeFolderOut:
        """Return an intake folder.

        Args:
            folder_id: The intake folder.

        Example::

            folder = await lekto.intake_folders.get(folder_id)

        """
        return await self._http.get(t"/intake-folders/{folder_id}", IntakeFolderOut)

    async def update(self, folder_id: Id, changes: IntakeFolderPatch) -> IntakeFolderOut:
        """Change an intake folder; only the values set in ``changes`` change.

        Args:
            folder_id: The intake folder.
            changes: The new values.

        Example::

            await lekto.intake_folders.update(folder_id, IntakeFolderPatch(enabled=False))

        """
        return await self._http.call(
            "PATCH", t"/intake-folders/{folder_id}", IntakeFolderOut, json=body(changes)
        )

    async def delete(self, folder_id: Id) -> None:
        """Delete an intake folder with its rules and log; its files and documents stay.

        Args:
            folder_id: The intake folder.

        Example::

            await lekto.intake_folders.delete(folder_id)

        """
        await self._http.call_empty("DELETE", t"/intake-folders/{folder_id}")

    async def scan(self, folder_id: Id) -> None:
        """Read an intake folder now, in the background.

        Args:
            folder_id: The intake folder.

        Example::

            await lekto.intake_folders.scan(folder_id)

        """
        await self._http.call_empty("POST", t"/intake-folders/{folder_id}/scan")

    def files(
        self,
        folder_id: Id,
        *,
        page_size: int | None = None,
        **filters: Unpack[FolderFileFilter],
    ) -> AsyncIterator[FolderFileOut]:
        """Iterate over the log of the files an intake folder brought, page after page.

        Args:
            folder_id: The intake folder.
            page_size: How many files each request fetches.
            **filters: Which files (:class:`pylekto.types.FolderFileFilter`).

        Example::

            async for file in lekto.intake_folders.files(folder_id, outcome=["failed"]):
                print(file.path)

        """
        refuse_unknown(filters, FolderFileFilter)

        async def fetch(offset: int) -> FolderFilePageOut:
            return await self.files_page(folder_id, offset=offset, limit=page_size, **filters)

        return offset_items(fetch)

    async def files_page(
        self,
        folder_id: Id,
        *,
        offset: int | None = None,
        limit: int | None = None,
        **filters: Unpack[FolderFileFilter],
    ) -> FolderFilePageOut:
        """Return one page of the log of the files an intake folder brought.

        Args:
            folder_id: The intake folder.
            offset: Skip so many files.
            limit: How many files the page holds at most.
            **filters: Which files (:class:`pylekto.types.FolderFileFilter`).

        Example::

            page = await lekto.intake_folders.files_page(folder_id, limit=20)
            print(page.total)

        """
        refuse_unknown(filters, FolderFileFilter)

        params = query(offset=offset, limit=limit, **filters)
        return await self._http.get(
            t"/intake-folders/{folder_id}/files", FolderFilePageOut, params=params
        )

    async def files_summary(
        self, folder_id: Id, *, rule_id: Id | None = None
    ) -> FolderFileSummaryOut:
        """Count the files of an intake folder's log by outcome.

        Args:
            folder_id: The intake folder.
            rule_id: Only files this folder rule took.

        Example::

            summary = await lekto.intake_folders.files_summary(folder_id)

        """
        return await self._http.get(
            t"/intake-folders/{folder_id}/files/summary",
            FolderFileSummaryOut,
            params=query(rule_id=rule_id),
        )


class FolderRulesResource(Resource):
    """The folder rules: which files of an intake folder become documents, and for whom."""

    async def list(self) -> builtins.list[FolderRuleOut]:
        """Return every folder rule.

        Example::

            rules = await lekto.folder_rules.list()

        """
        return await self._http.call_as("GET", "/folder-rules", _FOLDER_RULES)

    async def create(self, rule: FolderRuleCreate) -> FolderRuleOut:
        """Create a folder rule.

        Args:
            rule: The intake folder, name, conditions, for whom and in which space.

        Example::

            rule = await lekto.folder_rules.create(FolderRuleCreate.model_validate(definition))

        """
        return await self._http.call("POST", "/folder-rules", FolderRuleOut, json=body(rule))

    async def dry_run(self, rule: FolderRuleDryRun) -> builtins.list[DryRunFileOut]:
        """Show which files of the folder a folder rule would take, without taking them.

        Args:
            rule: The rule to try, and the stored rule it would replace.

        Example::

            files = await lekto.folder_rules.dry_run(FolderRuleDryRun.model_validate(definition))

        """
        return await self._http.call_as("POST", "/folder-rules/dry-run", _DRY_RUN, json=body(rule))

    async def get(self, rule_id: Id) -> FolderRuleOut:
        """Return a folder rule.

        Args:
            rule_id: The folder rule.

        Example::

            rule = await lekto.folder_rules.get(rule_id)

        """
        return await self._http.get(t"/folder-rules/{rule_id}", FolderRuleOut)

    async def update(self, rule_id: Id, changes: FolderRulePatch) -> FolderRuleOut:
        """Change a folder rule; only the values set in ``changes`` change.

        Args:
            rule_id: The folder rule.
            changes: The new values.

        Example::

            await lekto.folder_rules.update(rule_id, FolderRulePatch(enabled=False))

        """
        return await self._http.call(
            "PATCH", t"/folder-rules/{rule_id}", FolderRuleOut, json=body(changes)
        )

    async def delete(self, rule_id: Id) -> None:
        """Delete a folder rule.

        Args:
            rule_id: The folder rule.

        Example::

            await lekto.folder_rules.delete(rule_id)

        """
        await self._http.call_empty("DELETE", t"/folder-rules/{rule_id}")
