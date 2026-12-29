"""``/webhooks``: the endpoints Lekto tells about events and asks for tasks."""

from typing import TYPE_CHECKING, Unpack

from pylekto._http import body, offset_items, query, refuse_unknown
from pylekto._versions import Answer
from pylekto.models import (
    DeliveryOut,
    DeliveryPageOut,
    DeliverySummaryOut,
    PresetExportOut,
    WebhookCreate,
    WebhookCreatedAny,
    WebhookOutAny,
    WebhookPatch,
)
from pylekto.resources._base import Resource
from pylekto.types import DeliveryFilter

if TYPE_CHECKING:
    import builtins
    from collections.abc import AsyncIterator

    from pylekto.types import Id

_CREATED: Answer[WebhookCreatedAny] = Answer(WebhookCreatedAny)
_WEBHOOK: Answer[WebhookOutAny] = Answer(WebhookOutAny)
_WEBHOOKS: Answer[list[WebhookOutAny]] = Answer(list[WebhookOutAny])


class WebhooksResource(Resource):
    """The webhooks: where Lekto sends events and tasks, signed, and the log of the deliveries.

    To receive what they send, see :mod:`pylekto.webhooks`.
    """

    async def list(self, *, owner: Id | None = None) -> builtins.list[WebhookOutAny]:
        """Return the caller's webhooks, or those of another user (admins).

        Args:
            owner: The user whose webhooks to list.

        Example::

            hooks = await lekto.webhooks.list()

        """
        return await self._http.call_as("GET", "/webhooks", _WEBHOOKS, params=query(owner=owner))

    async def create(self, webhook: WebhookCreate) -> WebhookCreatedAny:
        """Create a webhook; the answer holds its secret, which Lekto never shows again.

        The webhook belongs to the token that creates it: revoking the token deletes it.

        Args:
            webhook: The name, address, events, whether it is signed, headers and body.

        Example::

            created = await lekto.webhooks.create(
                WebhookCreate(name="n8n", url="https://n8n.example.com/webhook/lekto")
            )
            if created.secret is not None:  # None for an unsigned webhook
                store(created.secret.get_secret_value())

        """
        return await self._http.call_as("POST", "/webhooks", _CREATED, json=body(webhook))

    async def get(self, webhook_id: Id) -> WebhookOutAny:
        """Return a webhook.

        Args:
            webhook_id: The webhook.

        Example::

            hook = await lekto.webhooks.get(webhook_id)

        """
        return await self._http.call_as("GET", t"/webhooks/{webhook_id}", _WEBHOOK)

    async def update(self, webhook_id: Id, changes: WebhookPatch) -> WebhookOutAny:
        """Change a webhook or switch it on or off; only the values set in ``changes`` change.

        Args:
            webhook_id: The webhook.
            changes: The new values.

        Example::

            await lekto.webhooks.update(webhook_id, WebhookPatch(active=False))

        """
        return await self._http.call_as(
            "PATCH", t"/webhooks/{webhook_id}", _WEBHOOK, json=body(changes)
        )

    async def delete(self, webhook_id: Id) -> None:
        """Delete a webhook.

        Args:
            webhook_id: The webhook.

        Example::

            await lekto.webhooks.delete(webhook_id)

        """
        await self._http.call_empty("DELETE", t"/webhooks/{webhook_id}")

    async def renew_secret(self, webhook_id: Id) -> WebhookCreatedAny:
        """Give a webhook a new secret; the old one stays valid for a while.

        Args:
            webhook_id: The webhook.

        Example::

            renewed = await lekto.webhooks.renew_secret(webhook_id)
            store(renewed.secret)

        """
        return await self._http.call_as("POST", t"/webhooks/{webhook_id}/secret", _CREATED)

    async def stop_signing(self, webhook_id: Id) -> WebhookOutAny:
        """Send a webhook's requests unsigned from now on.

        Args:
            webhook_id: The webhook.

        Example::

            await lekto.webhooks.stop_signing(webhook_id)

        """
        return await self._http.call_as("DELETE", t"/webhooks/{webhook_id}/secret", _WEBHOOK)

    async def test(self, webhook_id: Id) -> DeliveryOut:
        """Send a webhook a test request and return how it went.

        Args:
            webhook_id: The webhook.

        Example::

            delivery = await lekto.webhooks.test(webhook_id)
            print(delivery.outcome, delivery.status_code)

        """
        return await self._http.call("POST", t"/webhooks/{webhook_id}/test", DeliveryOut)

    def deliveries(
        self,
        webhook_id: Id,
        *,
        page_size: int | None = None,
        **filters: Unpack[DeliveryFilter],
    ) -> AsyncIterator[DeliveryOut]:
        """Iterate over the delivery log of a webhook, page after page.

        Args:
            webhook_id: The webhook.
            page_size: How many deliveries each request fetches.
            **filters: Which deliveries (:class:`pylekto.types.DeliveryFilter`).

        Example::

            async for delivery in lekto.webhooks.deliveries(webhook_id, outcome=["gave_up"]):
                print(delivery.event_type)

        """
        refuse_unknown(filters, DeliveryFilter)

        async def fetch(offset: int) -> DeliveryPageOut:
            return await self.deliveries_page(webhook_id, offset=offset, limit=page_size, **filters)

        return offset_items(fetch)

    async def deliveries_page(
        self,
        webhook_id: Id,
        *,
        offset: int | None = None,
        limit: int | None = None,
        **filters: Unpack[DeliveryFilter],
    ) -> DeliveryPageOut:
        """Return one page of the delivery log of a webhook.

        Args:
            webhook_id: The webhook.
            offset: Skip so many deliveries.
            limit: How many deliveries the page holds at most.
            **filters: Which deliveries (:class:`pylekto.types.DeliveryFilter`).

        Example::

            page = await lekto.webhooks.deliveries_page(webhook_id, limit=20)

        """
        refuse_unknown(filters, DeliveryFilter)

        params = query(offset=offset, limit=limit, **filters)
        return await self._http.get(
            t"/webhooks/{webhook_id}/deliveries", DeliveryPageOut, params=params
        )

    async def deliveries_summary(
        self, webhook_id: Id, *, event_type: str | None = None
    ) -> DeliverySummaryOut:
        """Count the deliveries of a webhook by outcome.

        Args:
            webhook_id: The webhook.
            event_type: Only deliveries of this event.

        Example::

            summary = await lekto.webhooks.deliveries_summary(webhook_id)

        """
        return await self._http.get(
            t"/webhooks/{webhook_id}/deliveries/summary",
            DeliverySummaryOut,
            params=query(event_type=event_type),
        )

    async def export(self, webhook_id: Id) -> PresetExportOut:
        """Return the webhook as a preset: YAML without ids, URLs or secrets.

        Args:
            webhook_id: The webhook.

        Example::

            text = (await lekto.webhooks.export(webhook_id)).yaml

        """
        return await self._http.call("GET", t"/webhooks/{webhook_id}/export", PresetExportOut)
