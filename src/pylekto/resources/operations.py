"""Running Lekto: notifications, the pipeline, jobs, the automation's report, the classifier."""

from typing import TYPE_CHECKING, Literal, Unpack

from pylekto._http import body, offset_items, query, refuse_unknown
from pylekto._versions import Answer
from pylekto.models import (
    AutomationOut,
    ClassifierModelOut,
    ClassifierStatusOutAny,
    HolderCasesOutAny,
    HolderOutcome,
    HoldersOut,
    JobDurationsOutAny,
    JobOutAny,
    JobPageOutAny,
    JobsSummaryOutAny,
    PipelineOutAny,
    PushDeviceIn,
    PushDeviceOut,
    PushPreferencesBody,
    PushPreferencesBodyAny,
    PushPreferencesOut,
    PushSettingsOut,
    PushTestOut,
    QueuedOut,
    SignalsOut,
)
from pylekto.resources._base import Resource
from pylekto.types import AutomationFilter, JobFilter

if TYPE_CHECKING:
    import builtins
    from collections.abc import AsyncIterator

    from pylekto.models import IdentifierKind
    from pylekto.types import Id

_DEVICES = Answer(list[PushDeviceOut])
_DURATIONS: Answer[JobDurationsOutAny] = Answer(JobDurationsOutAny)
_HOLDER_CASES: Answer[HolderCasesOutAny] = Answer(HolderCasesOutAny)
_JOB: Answer[JobOutAny] = Answer(JobOutAny)
_JOB_PAGE: Answer[JobPageOutAny] = Answer(JobPageOutAny)
_JOBS_SUMMARY: Answer[JobsSummaryOutAny] = Answer(JobsSummaryOutAny)
_MODELS = Answer(list[ClassifierModelOut])
_CLASSIFIER: Answer[ClassifierStatusOutAny] = Answer(ClassifierStatusOutAny)
_PIPELINE: Answer[PipelineOutAny] = Answer(PipelineOutAny)
# Lekto before 0.24.0 answers what it is sent, without the kinds it offers.
_PREFERENCES: Answer[PushPreferencesOut | PushPreferencesBodyAny] = Answer(
    PushPreferencesOut | PushPreferencesBodyAny
)


class PushResource(Resource):
    """Push notifications: the caller's devices and what they are told about."""

    async def settings(self) -> PushSettingsOut:
        """Return whether this server sends notifications, and its public key.

        Example::

            settings = await lekto.push.settings()

        """
        return await self._http.get("/push", PushSettingsOut)

    async def devices(self) -> builtins.list[PushDeviceOut]:
        """Return the caller's devices that receive notifications.

        Example::

            devices = await lekto.push.devices()

        """
        return await self._http.call_as("GET", "/push/devices", _DEVICES)

    async def add_device(self, device: PushDeviceIn) -> PushDeviceOut:
        """Receive notifications on a device (its Web Push subscription).

        Args:
            device: The subscription's endpoint and keys, a name and the language.

        Example::

            device = await lekto.push.add_device(PushDeviceIn.model_validate(subscription))

        """
        return await self._http.call("POST", "/push/devices", PushDeviceOut, json=body(device))

    async def remove_device(self, device_id: Id) -> None:
        """Receive no notifications on a device any more.

        Args:
            device_id: The device.

        Example::

            await lekto.push.remove_device(device_id)

        """
        await self._http.call_empty("DELETE", t"/push/devices/{device_id}")

    async def test_device(self, device_id: Id) -> PushTestOut:
        """Send a device a test notification.

        Args:
            device_id: The device.

        Example::

            result = await lekto.push.test_device(device_id)

        """
        return await self._http.call("POST", t"/push/devices/{device_id}/test", PushTestOut)

    async def preferences(self) -> PushPreferencesOut | PushPreferencesBodyAny:
        """Return what the caller is told about.

        Example::

            preferences = await lekto.push.preferences()

        """
        return await self._http.call_as("GET", "/push/preferences", _PREFERENCES)

    async def set_preferences(
        self, preferences: PushPreferencesBody
    ) -> PushPreferencesOut | PushPreferencesBodyAny:
        """Choose what the caller is told about.

        Args:
            preferences: The kinds of notification, and whether they show titles.

        Example::

            await lekto.push.set_preferences(
                PushPreferencesBody(kinds=["waiting"], titles=False)
            )

        """
        return await self._http.call_as(
            "PUT", "/push/preferences", _PREFERENCES, json=body(preferences)
        )


class PipelineResource(Resource):
    """The processing graph, and running parts of it again for every document.

    Running them is for admins, from Lekto 0.24.0 on for who has the right ``manage:system``.
    """

    async def get(self) -> PipelineOutAny:
        """Return the processing graph: its nodes, lanes and the steps between them.

        Example::

            pipeline = await lekto.pipeline.get()

        """
        return await self._http.call_as("GET", "/pipeline", _PIPELINE)

    async def reparse(self) -> QueuedOut:
        """Read the text of every document again, in the background.

        Example::

            queued = await lekto.pipeline.reparse()

        """
        return await self._http.call("POST", "/pipeline/reparse", QueuedOut)

    async def relate(self) -> QueuedOut:
        """Find the relations of every document again, in the background.

        Example::

            queued = await lekto.pipeline.relate()

        """
        return await self._http.call("POST", "/pipeline/relate", QueuedOut)

    async def render_pages(self) -> QueuedOut:
        """Render the missing page images, in the background.

        Example::

            queued = await lekto.pipeline.render_pages()

        """
        return await self._http.call("POST", "/pipeline/render-pages", QueuedOut)

    async def read_facts(self) -> QueuedOut:
        """Read the facts of every document again, in the background.

        Example::

            queued = await lekto.pipeline.read_facts()

        """
        return await self._http.call("POST", "/pipeline/read-facts", QueuedOut)


class JobsResource(Resource):
    """The jobs of the worker: what waits, runs, failed.

    Retrying one is for admins, from Lekto 0.24.0 on for who has the right ``manage:system``.
    """

    async def summary(self) -> JobsSummaryOutAny:
        """Count the jobs by kind and state.

        Example::

            summary = await lekto.jobs.summary()

        """
        return await self._http.call_as("GET", "/jobs/summary", _JOBS_SUMMARY)

    def list(
        self, *, page_size: int | None = None, **filters: Unpack[JobFilter]
    ) -> AsyncIterator[JobOutAny]:
        """Iterate over the jobs, page after page.

        Args:
            page_size: How many jobs each request fetches.
            **filters: Which jobs (:class:`pylekto.types.JobFilter`).

        Example::

            async for job in lekto.jobs.list(state=["failed"]):
                print(job.kind, job.error)

        """
        refuse_unknown(filters, JobFilter)

        async def fetch(offset: int) -> JobPageOutAny:
            return await self.page(offset=offset, limit=page_size, **filters)

        return offset_items(fetch)

    async def page(
        self,
        *,
        offset: int | None = None,
        limit: int | None = None,
        **filters: Unpack[JobFilter],
    ) -> JobPageOutAny:
        """Return one page of the jobs.

        Args:
            offset: Skip so many jobs.
            limit: How many jobs the page holds at most.
            **filters: Which jobs (:class:`pylekto.types.JobFilter`).

        Example::

            page = await lekto.jobs.page(state=["failed"], limit=20)

        """
        refuse_unknown(filters, JobFilter)

        params = query(offset=offset, limit=limit, **filters)
        return await self._http.call_as("GET", "/jobs", _JOB_PAGE, params=params)

    async def durations(self) -> JobDurationsOutAny:
        """Return how long the jobs wait and run, by kind.

        Example::

            durations = await lekto.jobs.durations()

        """
        return await self._http.call_as("GET", "/jobs/durations", _DURATIONS)

    async def retry(self, job_id: Id) -> JobOutAny:
        """Try a failed job again.

        Args:
            job_id: The job.

        Example::

            job = await lekto.jobs.retry(job_id)

        """
        return await self._http.call_as("POST", t"/jobs/{job_id}/retry", _JOB)


class AutomationResource(Resource):
    """How well Lekto worked by itself: lanes, signals and the holders of identifiers."""

    async def get(self, **filters: Unpack[AutomationFilter]) -> AutomationOut:
        """Return how the automation did: documents by lane, over time.

        Args:
            **filters: Which documents (:class:`pylekto.types.AutomationFilter`).

        Example::

            report = await lekto.automation.get(period="30d", tz="Europe/Berlin")

        """
        refuse_unknown(filters, AutomationFilter)

        return await self._http.get("/automation", AutomationOut, params=query(**filters))

    async def signals(self, **filters: Unpack[AutomationFilter]) -> SignalsOut:
        """Return how often each signal hit.

        Args:
            **filters: Which documents (:class:`pylekto.types.AutomationFilter`).

        Example::

            signals = await lekto.automation.signals(period="12m")

        """
        refuse_unknown(filters, AutomationFilter)

        return await self._http.get("/automation/signals", SignalsOut, params=query(**filters))

    async def holders(self) -> HoldersOut:
        """Return how the holders Lekto found compare with the decisions at the contacts.

        Example::

            holders = await lekto.automation.holders()

        """
        return await self._http.get("/automation/holders", HoldersOut)

    async def holder_cases(
        self, measure: IdentifierKind | Literal["recommendation"], outcome: HolderOutcome
    ) -> HolderCasesOutAny:
        """Return the decisions behind one number of :meth:`holders`.

        Args:
            measure: The kind of identifier, or ``recommendation``.
            outcome: Which outcome to show the cases of.

        Example::

            cases = await lekto.automation.holder_cases("iban", "learned_rejected")

        """
        params = query(measure=measure, outcome=outcome)
        return await self._http.call_as(
            "GET", "/automation/holders/cases", _HOLDER_CASES, params=params
        )


class ClassifierResource(Resource):
    """The classifier that proposes contact and document type from the text."""

    async def status(self) -> ClassifierStatusOutAny:
        """Return the classifier's state: its model, accuracy and whether it trains.

        A Lekto of the API 0.18 or newer names a threshold per field (``thresholds``); an older
        one answers with the one ``threshold`` of all fields.

        Example::

            status = await lekto.classifier.status()

        """
        return await self._http.call_as("GET", "/classifier", _CLASSIFIER)

    async def models(self) -> builtins.list[ClassifierModelOut]:
        """Return every model trained.

        Example::

            models = await lekto.classifier.models()

        """
        return await self._http.call_as("GET", "/classifier/models", _MODELS)

    async def train(self) -> None:
        """Train the classifier, in the background.

        Example::

            await lekto.classifier.train()

        """
        await self._http.call_empty("POST", "/classifier/train")
