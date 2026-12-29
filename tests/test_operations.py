"""Tests of mail, webhooks, push, pipeline, jobs, automation and classifier against the snapshot."""

from collections.abc import Awaitable, Callable

import pytest

from pylekto import LektoClient, LektoConflictError, LektoServerError, LektoValidationError
from pylekto.models import (
    ConnectionTestBody,
    FolderCheckBody,
    FolderRuleCreate,
    FolderRuleDryRun,
    FolderRulePatch,
    IntakeFolderCreate,
    IntakeFolderPatch,
    MailboxCreate,
    MailboxPatch,
    MailRuleCreate,
    MailRuleDryRun,
    MailRulePatch,
    PresetIn,
    PushDeviceIn,
    PushPreferencesBody,
    VisionOut,
    WebhookCreate,
    WebhookPatch,
)

from .conftest import Api, Snapshot, assert_sent, expected, plain, snapshot

type Call = Callable[[LektoClient, Snapshot], Awaitable[object]]


ANSWERS: dict[str, Call] = {
    "mailboxes_create": lambda lekto, r: lekto.mailboxes.create(
        MailboxCreate.model_validate(r.json)
    ),
    "mailboxes_create_oauth": lambda lekto, r: lekto.mailboxes.create(
        MailboxCreate.model_validate(r.json)
    ),
    "mailboxes_oauth": lambda lekto, _: lekto.mailboxes.oauth(),
    "mailboxes_list": lambda lekto, _: lekto.mailboxes.list(),
    "mailboxes_get": lambda lekto, r: lekto.mailboxes.get(r.segment(2)),
    "mailboxes_update": lambda lekto, r: lekto.mailboxes.update(
        r.segment(2), MailboxPatch.model_validate(r.json)
    ),
    "mailboxes_test": lambda lekto, r: lekto.mailboxes.test(
        ConnectionTestBody.model_validate(r.json)
    ),
    "mailboxes_mails_page": lambda lekto, r: lekto.mailboxes.mails_page(r.segment(2), limit=5),
    "mailboxes_mails_summary": lambda lekto, r: lekto.mailboxes.mails_summary(r.segment(2)),
    "mail_rules_create": lambda lekto, r: lekto.mail_rules.create(
        MailRuleCreate.model_validate(r.json)
    ),
    "mail_rules_list": lambda lekto, _: lekto.mail_rules.list(),
    "mail_rules_get": lambda lekto, r: lekto.mail_rules.get(r.segment(2)),
    "mail_rules_update": lambda lekto, r: lekto.mail_rules.update(
        r.segment(2), MailRulePatch.model_validate(r.json)
    ),
    "mail_rules_dry_run": lambda lekto, r: lekto.mail_rules.dry_run(
        MailRuleDryRun.model_validate(r.json)
    ),
    "intake_folders_create": lambda lekto, r: lekto.intake_folders.create(
        IntakeFolderCreate.model_validate(r.json)
    ),
    "intake_folders_list": lambda lekto, _: lekto.intake_folders.list(),
    "intake_folders_get": lambda lekto, r: lekto.intake_folders.get(r.segment(2)),
    "intake_folders_update": lambda lekto, r: lekto.intake_folders.update(
        r.segment(2), IntakeFolderPatch.model_validate(r.json)
    ),
    "intake_folders_check": lambda lekto, r: lekto.intake_folders.check(
        FolderCheckBody.model_validate(r.json)
    ),
    "intake_folders_files_page": lambda lekto, r: lekto.intake_folders.files_page(
        r.segment(2), limit=5
    ),
    "intake_folders_files_summary": lambda lekto, r: lekto.intake_folders.files_summary(
        r.segment(2)
    ),
    "folder_rules_create": lambda lekto, r: lekto.folder_rules.create(
        FolderRuleCreate.model_validate(r.json)
    ),
    "folder_rules_list": lambda lekto, _: lekto.folder_rules.list(),
    "folder_rules_get": lambda lekto, r: lekto.folder_rules.get(r.segment(2)),
    "folder_rules_update": lambda lekto, r: lekto.folder_rules.update(
        r.segment(2), FolderRulePatch.model_validate(r.json)
    ),
    "folder_rules_dry_run": lambda lekto, r: lekto.folder_rules.dry_run(
        FolderRuleDryRun.model_validate(r.json)
    ),
    "webhooks_create": lambda lekto, r: lekto.webhooks.create(WebhookCreate.model_validate(r.json)),
    "webhooks_list": lambda lekto, _: lekto.webhooks.list(),
    "webhooks_get": lambda lekto, r: lekto.webhooks.get(r.segment(2)),
    "webhooks_update": lambda lekto, r: lekto.webhooks.update(
        r.segment(2), WebhookPatch.model_validate(r.json)
    ),
    "webhooks_test": lambda lekto, r: lekto.webhooks.test(r.segment(2)),
    "webhooks_deliveries_page": lambda lekto, r: lekto.webhooks.deliveries_page(
        r.segment(2), limit=5
    ),
    "webhooks_deliveries_summary": lambda lekto, r: lekto.webhooks.deliveries_summary(r.segment(2)),
    "webhooks_renew_secret": lambda lekto, r: lekto.webhooks.renew_secret(r.segment(2)),
    "webhooks_stop_signing": lambda lekto, r: lekto.webhooks.stop_signing(r.segment(2)),
    "push_settings": lambda lekto, _: lekto.push.settings(),
    "push_add_device": lambda lekto, r: lekto.push.add_device(PushDeviceIn.model_validate(r.json)),
    "push_devices": lambda lekto, _: lekto.push.devices(),
    "push_preferences": lambda lekto, _: lekto.push.preferences(),
    "push_set_preferences": lambda lekto, r: lekto.push.set_preferences(
        PushPreferencesBody.model_validate(r.json)
    ),
    "pipeline_get": lambda lekto, _: lekto.pipeline.get(),
    "pipeline_reparse": lambda lekto, _: lekto.pipeline.reparse(),
    "pipeline_relate": lambda lekto, _: lekto.pipeline.relate(),
    "pipeline_render_pages": lambda lekto, _: lekto.pipeline.render_pages(),
    "pipeline_read_facts": lambda lekto, _: lekto.pipeline.read_facts(),
    "jobs_summary": lambda lekto, _: lekto.jobs.summary(),
    "jobs_page": lambda lekto, _: lekto.jobs.page(limit=5),
    "jobs_durations": lambda lekto, _: lekto.jobs.durations(),
    "automation_get": lambda lekto, _: lekto.automation.get(period="all", tz="Europe/Berlin"),
    "automation_signals": lambda lekto, _: lekto.automation.signals(
        period="all", tz="Europe/Berlin"
    ),
    "automation_holders": lambda lekto, _: lekto.automation.holders(),
    "automation_holder_cases": lambda lekto, _: lekto.automation.holder_cases("iban", "right"),
    "classifier_status": lambda lekto, _: lekto.classifier.status(),
    "classifier_models": lambda lekto, _: lekto.classifier.models(),
    "webhooks_export": lambda lekto, r: lekto.webhooks.export(r.segment(2)),
    "presets_catalog": lambda lekto, _: lekto.presets.catalog(),
    "presets_preview": lambda lekto, r: lekto.presets.preview(PresetIn.model_validate(r.json)),
    "presets_preview_catalog": lambda lekto, r: lekto.presets.preview(
        PresetIn.model_validate(r.json)
    ),
    "presets_import": lambda lekto, r: lekto.presets.import_(PresetIn.model_validate(r.json)),
}

EMPTY: dict[str, Call] = {
    "mail_rules_delete": lambda lekto, r: lekto.mail_rules.delete(r.segment(2)),
    "mailboxes_delete": lambda lekto, r: lekto.mailboxes.delete(r.segment(2)),
    "mailboxes_delete_oauth": lambda lekto, r: lekto.mailboxes.delete(r.segment(2)),
    "folder_rules_delete": lambda lekto, r: lekto.folder_rules.delete(r.segment(2)),
    "intake_folders_delete": lambda lekto, r: lekto.intake_folders.delete(r.segment(2)),
    "webhooks_delete": lambda lekto, r: lekto.webhooks.delete(r.segment(2)),
    "push_remove_device": lambda lekto, r: lekto.push.remove_device(r.segment(3)),
    "classifier_train": lambda lekto, _: lekto.classifier.train(),
}


async def test_the_pipeline_names_its_vision_model(api: Api, lekto: LektoClient) -> None:
    """A Lekto with a vision language model names it, and when it reads without being asked."""
    recorded = api.replay("pipeline_get_vision")
    pipeline = await lekto.pipeline.get()
    assert_sent(api, recorded)
    assert plain(pipeline) == expected(pipeline, recorded)
    assert isinstance(pipeline.vision, VisionOut)
    assert pipeline.vision.read == "request"


async def test_paused_mailbox_is_not_fetched(api: Api, lekto: LektoClient) -> None:
    """Fetching a paused mailbox is refused with a reason."""
    recorded = api.replay("mailboxes_fetch")
    with pytest.raises(LektoValidationError) as raised:
        await lekto.mailboxes.fetch(recorded.segment(2))
    assert_sent(api, recorded)
    assert raised.value.reason is not None
    assert raised.value.reason.code == "mailbox_paused"


async def test_fetch(api: Api, lekto: LektoClient) -> None:
    """Fetching an active mailbox is queued without an answer."""
    mailbox = "0199a3c4-0000-7000-8000-0000000000aa"
    api.answer("POST", f"/mailboxes/{mailbox}/fetch", 202)
    await lekto.mailboxes.fetch(mailbox)
    assert api.requests[-1].url.path == f"/api/v1/mailboxes/{mailbox}/fetch"


async def test_paused_intake_folder_is_not_read(api: Api, lekto: LektoClient) -> None:
    """Reading a paused intake folder is refused with a reason."""
    recorded = api.replay("intake_folders_scan")
    with pytest.raises(LektoValidationError) as raised:
        await lekto.intake_folders.scan(recorded.segment(2))
    assert_sent(api, recorded)
    assert raised.value.reason is not None
    assert raised.value.reason.code == "folder_paused"


async def test_scan(api: Api, lekto: LektoClient) -> None:
    """Reading an active intake folder is queued without an answer."""
    folder = "0199a3c4-0000-7000-8000-0000000000ab"
    api.answer("POST", f"/intake-folders/{folder}/scan", 202)
    await lekto.intake_folders.scan(folder)
    assert api.requests[-1].url.path == f"/api/v1/intake-folders/{folder}/scan"


async def test_push_off(api: Api, lekto: LektoClient) -> None:
    """A server without notifications refuses a device."""
    recorded = api.replay("push_add_device_refused")
    with pytest.raises(LektoConflictError) as raised:
        await lekto.push.add_device(PushDeviceIn.model_validate(recorded.json))
    assert_sent(api, recorded)
    assert raised.value.reason is not None
    assert raised.value.reason.code == "push_off"


async def test_test_device(api: Api, lekto: LektoClient) -> None:
    """A test notification says how the push service took it."""
    device = "0199a3c4-0000-7000-8000-0000000000bb"
    api.answer("POST", f"/push/devices/{device}/test", json={"outcome": "delivered"})
    assert (await lekto.push.test_device(device)).outcome == "delivered"


async def test_retry_of_a_job_that_did_not_fail(api: Api, lekto: LektoClient) -> None:
    """Only a failed job can be tried again."""
    recorded = api.replay("jobs_retry")
    with pytest.raises(LektoConflictError, match="only a failed job"):
        await lekto.jobs.retry(recorded.segment(2))
    assert_sent(api, recorded)


async def test_retry(api: Api, lekto: LektoClient) -> None:
    """A failed job tried again comes back."""
    recorded = snapshot("jobs_page")
    job = recorded.body["items"][0]
    api.answer("POST", f"/jobs/{job['id']}/retry", json=job)
    assert str((await lekto.jobs.retry(job["id"])).id) == job["id"]


async def test_jobs_list_follows_the_offset(api: Api, lekto: LektoClient) -> None:
    """``jobs.list`` yields the jobs of every page, with the filters in each request."""
    recorded = snapshot("jobs_page")
    last = {**recorded.body, "next_offset": None}
    api.answer("GET", "/jobs", json=recorded.body, when={"offset": "0"})
    api.answer("GET", "/jobs", json=last, when={"offset": str(recorded.body["next_offset"])})
    found = [
        job async for job in lekto.jobs.list(state=["done"], kind="pipeline.node", page_size=5)
    ]
    assert len(found) == 2 * len(recorded.body["items"])
    assert all(request.url.params.get_list("state") == ["done"] for request in api.requests)
    assert all(request.url.params.get("kind") == "pipeline.node" for request in api.requests)


async def test_deliveries_and_mails_iterate(api: Api, lekto: LektoClient) -> None:
    """The delivery log of a webhook and the mail log of a mailbox are iterated page by page."""
    deliveries = snapshot("webhooks_deliveries_page")
    mails = snapshot("mailboxes_mails_page")
    api.answer("GET", deliveries.path, json=deliveries.body)
    api.answer("GET", mails.path, json=mails.body)
    webhook, mailbox = deliveries.segment(2), mails.segment(2)
    found = [item async for item in lekto.webhooks.deliveries(webhook, outcome=["delivered"])]
    assert len(found) == len(deliveries.body["items"])
    assert api.requests[-1].url.params.get_list("outcome") == ["delivered"]
    found_mails = [item async for item in lekto.mailboxes.mails(mailbox, outcome=["failed"])]
    assert len(found_mails) == len(mails.body["items"])
    assert api.requests[-1].url.params.get_list("outcome") == ["failed"]


async def test_the_catalog_turned_off(api: Api, lekto: LektoClient) -> None:
    """An installation without the catalog of presets answers 503 with its reason."""
    recorded = api.replay("presets_catalog_off")
    with pytest.raises(LektoServerError) as raised:
        await lekto.presets.catalog()
    assert_sent(api, recorded)
    assert raised.value.status == 503
    assert raised.value.reason is not None
    assert raised.value.reason.code == recorded.body["reason"]["code"]
