"""``/configuration``: the settings the API and the worker read."""

from pylekto.models import ConfigurationOut
from pylekto.resources._base import Resource


class ConfigurationResource(Resource):
    """Lekto's settings, as the API and the worker read them (admins only)."""

    async def get(self) -> ConfigurationOut:
        """Return every setting with its value, its source and its default.

        Needs an admin (403 otherwise). A secret shows only whether it is set and the file it
        came from. ``worker`` is the worker's own report from its last start; ``differs`` marks a
        setting it reads otherwise than the API. Read only: the settings come from the
        environment and the configuration file.

        Example::

            configuration = await lekto.configuration.get()
            for setting in configuration.settings:
                if setting.differs:
                    print(setting.name, setting.api.value, setting.worker and setting.worker.value)

        """
        return await self._http.get("/configuration", ConfigurationOut)
