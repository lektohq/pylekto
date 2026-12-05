"""Make the labels of the repository the labels of `.github/labels.yml`, with `gh`.

    yq -o=json . .github/labels.yml | python3 .github/scripts/sync_labels.py

Like the action it replaces (micnncim/action-label-syncer, with its default `prune: true`): a
label of the file that the repository lacks is created, one whose description or color differs is
edited, one the file does not name is deleted, one that matches is left alone. `GH_REPO` and
`GH_TOKEN` name the repository and its token.
"""

import json
import re
import subprocess
import sys
from collections.abc import Callable, Sequence
from typing import Any

COLOR = re.compile(r"[0-9a-f]{6}")

type Run = Callable[[Sequence[str]], str]


def gh(args: Sequence[str]) -> str:
    """Run `gh` and return what it prints; a failure raises, so the job fails.

    Its stderr goes through to the log, where the reason of a failure belongs.
    """
    return subprocess.run(["gh", *args], check=True, stdout=subprocess.PIPE, text=True).stdout


def check(label: dict[str, Any]) -> tuple[str, str, str]:
    """Return name, description and color of a label of the file, or raise `ValueError`.

    A missing or empty description is `""`, as the action it replaces read it.
    """
    name = label.get("name")
    if not isinstance(name, str) or not name:
        message = f"a label has no name: {label!r}"
        raise ValueError(message)
    description = label.get("description") or ""
    if not isinstance(description, str):
        message = f"label {name!r}: the description is no text"
        raise TypeError(message)
    color = label.get("color")
    if not isinstance(color, str) or not COLOR.fullmatch(color):
        message = f"label {name!r}: the color is no six-digit hex code"
        raise ValueError(message)
    return name, description, color


def sync(wanted: list[dict[str, Any]], run: Run = gh) -> list[str]:
    """Bring the labels of the repository to `wanted`; return what was done, one line each."""
    checked = [check(label) for label in wanted]
    listed = json.loads(
        run(["label", "list", "--json", "name,description,color", "--limit", "1000"])
    )
    current = {label["name"]: label for label in listed}
    names = {name for name, _, _ in checked}
    done = []
    for name in sorted(current.keys() - names):
        run(["label", "delete", name, "--yes"])
        done.append(f"deleted {name}")
    for name, description, color in checked:
        flags = ["--description", description, "--color", color]
        if name not in current:
            run(["label", "create", name, *flags])
            done.append(f"created {name}")
        elif (current[name]["description"], current[name]["color"]) != (description, color):
            run(["label", "edit", name, *flags])
            done.append(f"edited {name}")
    return done


if __name__ == "__main__":
    for line in sync(json.load(sys.stdin)):
        print(line)
