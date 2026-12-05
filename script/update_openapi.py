"""Add the OpenAPI description of a Lekto release to the APIs pylekto speaks; generate the models.

    uv run python script/update_openapi.py v0.16.0
    uv run python script/update_openapi.py main 0.17.4 [--replace]

pylekto is released before the Lekto release whose API it speaks, so the description usually
comes from Lekto's ``main`` (or one of its commits), with the version of the release it will be:
the one its release draft names. A tag of a published release names its version itself.

Writes ``apis/<API>.json`` (with the release's version as ``info.x-lekto-version``;
``info.version`` is the version of the API) beside those of the other APIs pylekto speaks, every
one from ``OLDEST`` on (.knowledge/decisions/2026-12-03-client-compatibility.md): an older one
leaves with its recordings (``tests/snapshot/<API>/``), the newest always stays. Then
``src/pylekto/_lekto.py`` and, through ``generate_models.py``, the models; nothing if the models
do not build. Another release for an API ``apis/`` holds takes ``--replace``. A new API needs its
recordings (``script/record_snapshot.py``) before the tests pass.
"""

import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any

import httpx2

from generate_models import LINE_LENGTH, _mapping, targets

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


def described() -> dict[str, dict[str, Any]]:
    """Return the descriptions in ``apis/``, oldest first, by their API."""
    found = {
        path.stem: json.loads(path.read_text(encoding="utf-8")) for path in APIS.glob("*.json")
    }
    return dict(sorted(found.items(), key=lambda item: key(item[0])))


def fetch(ref: str) -> dict[str, Any]:
    """Return Lekto's description at ``ref``, a tag, a branch or a commit."""
    response = httpx2.get(SOURCE.format(ref=ref), follow_redirects=True, timeout=30.0)
    response.raise_for_status()
    found: dict[str, Any] = response.json()
    return found


def update(description: dict[str, Any], version: str, *, replace: bool = False) -> None:
    """Write the files from ``description``; ``version`` is the Lekto release it is or will be.

    Stops before it changes the release that brought an API in ``apis/`` (``APIS`` names it, and
    Home Assistant's minimum follows), unless ``replace``, and before it adds an API older than
    ``OLDEST`` beside a newer one. Builds the models before it changes any file.
    """
    # The file of a release carries the version of the repository (0.0.0.dev0), not its own.
    description = {**description, "info": {**description["info"], "x-lekto-version": version}}
    api = description["info"]["version"]
    descriptions = described()
    before = descriptions.get(api, {}).get("info", {}).get("x-lekto-version", version)
    if before != version and not replace:
        message = f"Lekto {before} brought the API {api}, not {version}: --replace changes it"
        raise SystemExit(message)
    descriptions[api] = description
    newest = max(descriptions, key=key)
    kept = {
        name: descriptions[name]
        for name in sorted(descriptions, key=key)
        if name == newest or key(name) >= OLDEST
    }
    if api not in kept:
        message = f"the API {api} is older than {'.'.join(map(str, OLDEST))}, the oldest to keep"
        raise SystemExit(message)
    files = {
        APIS / f"{api}.json": json.dumps(description, indent=2, ensure_ascii=False) + "\n",
        ROOT / "src/pylekto/_lekto.py": lekto_module(
            {name: found["info"]["x-lekto-version"] for name, found in kept.items()}
        ),
        **targets(kept),
    }
    APIS.mkdir(exist_ok=True)
    for old in descriptions.keys() - kept.keys():
        (APIS / f"{old}.json").unlink()
        shutil.rmtree(SNAPSHOTS / old, ignore_errors=True)
    for path, text in files.items():
        path.write_text(text, encoding="utf-8")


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
    arguments = [argument for argument in sys.argv[1:] if argument != "--replace"]
    if len(arguments) not in {1, 2}:
        raise SystemExit(__doc__)
    ref = arguments[0]
    update(
        fetch(ref),
        version_of(ref, arguments[1] if len(arguments) == 2 else None),
        replace="--replace" in sys.argv[1:],
    )
