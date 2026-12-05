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

COLOR = re.compile(r"[0-9a-f]{6}")

type Run = Callable[[Sequence[str]], str]


def gh(args: Sequence[str]) -> str:
    """Run `gh` and return what it prints; a failure raises, so the job fails."""
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout


def sync(wanted: list[dict[str, str]], run: Run = gh) -> list[str]:
    """Bring the labels of the repository to `wanted`; return what was done, one line each."""
    for label in wanted:
        if not COLOR.fullmatch(label["color"]):
            message = f"label {label['name']!r}: the color is no six-digit hex code"
            raise ValueError(message)
    listed = json.loads(
        run(["label", "list", "--json", "name,description,color", "--limit", "1000"])
    )
    current = {label["name"]: label for label in listed}
    names = {label["name"] for label in wanted}
    done = []
    for name in sorted(current.keys() - names):
        run(["label", "delete", name, "--yes"])
        done.append(f"deleted {name}")
    for label in wanted:
        name, description, color = label["name"], label["description"], label["color"]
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
