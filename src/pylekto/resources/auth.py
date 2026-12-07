"""``/auth``: who calls. The rest of the area needs a session, which pylekto does not use."""

from pylekto._versions import Answer
from pylekto.models import MeAny
from pylekto.resources._base import Resource

_ME: Answer[MeAny] = Answer(MeAny)


class AuthResource(Resource):
    """Who calls, with which token, on which Lekto."""

    async def me(self) -> MeAny:
        """Return the caller: the user, the rights of the token, the instance and its versions.

        ``rights`` are what the token may (an admin right only while the user is an active admin);
        ``token_scope`` names the preset they match, or is ``None`` for rights chosen one by one.
        ``instance_id`` stays the same for one Lekto instance. ``preferences`` (the user's choices
        of the web UI) come from API 0.19 on: before, the answer is a ``MeV0_18``.

        Example::

            me = await lekto.auth.me()
            if "documents:upload" not in me.rights:
                print(me.user.username, "may not upload")

        """
        return await self._http.call_as("GET", "/auth/me", _ME)
