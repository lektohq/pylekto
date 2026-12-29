"""``/configuration``: the settings the API and the worker read."""

from pylekto._versions import Answer
from pylekto.models import ConfigurationOutAny
from pylekto.resources._base import Resource

_CONFIGURATION: Answer[ConfigurationOutAny] = Answer(ConfigurationOutAny)


class ConfigurationResource(Resource):
    """Lekto's settings, as the API and the worker read them."""

    async def get(self) -> ConfigurationOutAny:
        """Return every setting with its value, its source and its default.

        For admins, from Lekto 0.24.0 on for who has the right ``manage:system`` (403 otherwise).
        A secret shows only whether it is set and the file it came from. ``worker`` is the
        worker's own report from its last start; ``differs`` marks a setting it reads otherwise
        than the API. Read only: the settings come from the environment and the configuration
        file.

        Example::

            configuration = await lekto.configuration.get()
            for setting in configuration.settings:
                if setting.differs:
                    print(setting.name, setting.api.value, setting.worker and setting.worker.value)

        """
        return await self._http.call_as("GET", "/configuration", _CONFIGURATION)
