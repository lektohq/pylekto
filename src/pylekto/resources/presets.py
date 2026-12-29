"""``/presets``: setup shared as YAML, from a pasted text or Lekto's catalog."""

from typing import TYPE_CHECKING

from pylekto._http import body
from pylekto._versions import Answer
from pylekto.models import PresetCatalogEntryOut, PresetImportOutAny, PresetPreviewOut
from pylekto.resources._base import Resource

if TYPE_CHECKING:
    from pylekto.models import PresetIn

_CATALOG: Answer[list[PresetCatalogEntryOut]] = Answer(list[PresetCatalogEntryOut])
_IMPORTED: Answer[PresetImportOutAny] = Answer(PresetImportOutAny)


class PresetsResource(Resource):
    """Presets: document types, fields, tags, rules, lenses and webhooks as YAML.

    A preset comes pasted (``PresetIn.yaml``) or as files of the catalog, the repository
    ``lektohq/lekto-presets`` Lekto reads (``PresetIn.paths``). A preview says what an import
    would do; an import carries it out, with the decisions given, all or nothing. Each area's
    ``export`` gives one thing as a preset.
    """

    async def catalog(self) -> list[PresetCatalogEntryOut]:
        """Return the presets of the catalog, each with what it holds and needs.

        Raises :class:`pylekto.LektoServerError` (503) when the catalog is turned off or out of
        reach; its reason says which.

        Example::

            paths = [entry.path for entry in await lekto.presets.catalog()]

        """
        return await self._http.call_as("GET", "/presets", _CATALOG)

    async def preview(self, preset: PresetIn) -> PresetPreviewOut:
        """Plan the import of a preset without changing anything.

        Args:
            preset: The YAML or the paths of the catalog, and decisions other than the plan's.

        Example::

            plan = await lekto.presets.preview(PresetIn(paths=["fields/en/amount.yaml"]))

        """
        return await self._http.call(
            "POST", "/presets/preview", PresetPreviewOut, json=body(preset)
        )

    async def import_(self, preset: PresetIn) -> PresetImportOutAny:
        """Import a preset as its preview plans it, with the decisions given; all or nothing.

        Args:
            preset: The YAML or the paths of the catalog, and decisions other than the plan's.

        Example::

            imported = await lekto.presets.import_(PresetIn(yaml=text))

        """
        return await self._http.call_as("POST", "/presets/import", _IMPORTED, json=body(preset))
