"""Add the OpenAPI description of a Lekto release to the APIs pylekto speaks; generate the models.

    uv run python script/update_openapi.py v0.16.0
    uv run python script/update_openapi.py main 0.17.4

pylekto is released before the Lekto release whose API it speaks, so the description usually
comes from Lekto's ``main`` (or one of its commits), with the version of the release it will be:
the one its release draft names. A tag of a published release names its version itself.

Writes ``apis/<API>.json`` (with the release's version as ``info.x-lekto-version``;
``info.version`` is the version of the API) beside those of the other APIs pylekto speaks, every
one from ``OLDEST`` on (.knowledge/decisions/2026-12-03-client-compatibility.md): an older one
leaves with its recordings (``tests/snapshot/<API>/``), the newest always stays. Then
``src/pylekto/_lekto.py`` and, through ``generate_models.py``, the models. A new API needs its
recordings (``script/record_snapshot.py``) before the tests pass.
"""

import json
import re
import shutil
import sys
from pathlib import Path

import httpx2

from generate_models import LINE_LENGTH, _mapping, generate

ROOT = Path(__file__).resolve().parent.parent
APIS = ROOT / "apis"
SNAPSHOTS = ROOT / "tests" / "snapshot"
# The first API pylekto speaks beside newer ones; up to 1.0, which drops the beta's.
OLDEST = (0, 16)
SOURCE = "https://raw.githubusercontent.com/lektohq/lekto/{ref}/web/openapi.json"
_TAG = re.compile(r"v(?P<version>\d+\.\d+\.\d+)")
LEKTO_MODULE = (
    '"""The versions of Lekto\'s API that pylekto speaks, and the Lekto release that brought '
    "each.\n"
    "\n"
    "script/update_openapi.py writes this file.\n"
    '"""\n'
    "\n"
    'LEKTO_VERSION = "{version}"\n'
    'API_VERSION = "{api_version}"\n'
    "APIS = {apis}\n"
)


def key(api: str) -> tuple[int, int]:
    """Order versions of the API: ``0.9`` before ``0.16``."""
    major, minor = api.split(".")
    return int(major), int(minor)


def releases() -> dict[str, str]:
    """Return the APIs in ``apis/``, oldest first, each with the Lekto release that brought it."""
    found = {}
    for path in APIS.glob("*.json"):
        info = json.loads(path.read_text(encoding="utf-8"))["info"]
        found[path.stem] = info["x-lekto-version"]
    return dict(sorted(found.items(), key=lambda item: key(item[0])))


def update(ref: str, version: str) -> None:
    """Fetch the description at ``ref`` of Lekto and write the files from it.

    ``ref`` is a tag, a branch or a commit; ``version`` the Lekto release it is or will be.
    """
    response = httpx2.get(SOURCE.format(ref=ref), follow_redirects=True, timeout=30.0)
    response.raise_for_status()
    description = response.json()
    # The file of a release carries the version of the repository (0.0.0.dev0), not its own.
    description["info"]["x-lekto-version"] = version
    api = description["info"]["version"]
    APIS.mkdir(exist_ok=True)
    (APIS / f"{api}.json").write_text(
        json.dumps(description, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    newest = max(releases(), key=key)
    for old in releases():
        if old != newest and key(old) < OLDEST:
            (APIS / f"{old}.json").unlink()
            shutil.rmtree(SNAPSHOTS / old, ignore_errors=True)
    (ROOT / "src/pylekto/_lekto.py").write_text(lekto_module(releases()), encoding="utf-8")
    if not generate():
        message = "datamodel-codegen failed"
        raise SystemExit(message)


def lekto_module(apis: dict[str, str]) -> str:
    """Return ``src/pylekto/_lekto.py`` for the APIs (each with its release), as ruff formats it.

    ``APIS`` on one line while it fits, else an API to a line.
    """
    newest = max(apis, key=key)
    written = json.dumps(apis)
    if len(f"APIS = {written}") > LINE_LENGTH:
        written = _mapping(apis, "").rstrip("\n")
    return LEKTO_MODULE.format(version=apis[newest], api_version=newest, apis=written)


def version_of(ref: str, version: str | None) -> str:
    """Name the Lekto release of the description at ``ref``.

    ``version`` if given, else the one the tag ``ref`` names.
    """
    if version is not None:
        return version
    tag = _TAG.fullmatch(ref)
    if tag is None:
        message = f"{ref} is no release tag: name the version of the release it will be"
        raise SystemExit(message)
    return tag["version"]


if __name__ == "__main__":
    if len(sys.argv) not in {2, 3}:
        raise SystemExit(__doc__)
    ref = sys.argv[1]
    update(ref, version_of(ref, sys.argv[2] if len(sys.argv) == 3 else None))
