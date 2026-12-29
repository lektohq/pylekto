"""``/roles``: the rights beyond a user's own, and who has them (admins)."""

from typing import TYPE_CHECKING

from pylekto._versions import Answer
from pylekto.models import RoleOut
from pylekto.resources._base import Resource

if TYPE_CHECKING:
    import builtins

    from pylekto.types import Id

_ROLES = Answer(list[RoleOut])


class RolesResource(Resource):
    """The roles: each gives its members rights (``manage:…``).

    Creating, changing and deleting one needs a session, not a token.
    """

    async def list(self) -> builtins.list[RoleOut]:
        """Return every role, by name.

        Example::

            for role in await lekto.roles.list():
                print(role.name, role.rights, role.members)

        """
        return await self._http.call_as("GET", "/roles", _ROLES)

    async def get(self, role_id: Id) -> RoleOut:
        """Return a role with its rights and members.

        Args:
            role_id: The role.

        Example::

            role = await lekto.roles.get(role_id)

        """
        return await self._http.get(t"/roles/{role_id}", RoleOut)
