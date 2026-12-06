"""The label sync does what the action it replaces did.

Run with `python3 -m unittest discover -s .github/scripts`.
"""

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import sync_labels

CURRENT = [
    {"name": "keep", "description": "Stays as it is.", "color": "0052cc"},
    {"name": "change", "description": "Old text.", "color": "ee0701"},
    {"name": "extra", "description": "Not in the file.", "color": "fef2c0"},
]
WANTED = [
    {"name": "keep", "description": "Stays as it is.", "color": "0052cc"},
    {"name": "change", "description": "New text.", "color": "ee0701"},
    {"name": "new", "description": "Not there yet.", "color": "0e8a16"},
]


class FakeGh:
    """A `gh` that lists the labels it was given and records every other call."""

    def __init__(self, current: list[dict[str, str]]) -> None:
        """Take the labels to list; no call is recorded yet."""
        self.current = current
        self.calls: list[list[str]] = []

    def __call__(self, args: Sequence[str]) -> str:
        """Answer a listing with the labels as JSON and record any other call."""
        if args[:2] == ["label", "list"]:
            return json.dumps(self.current)
        self.calls.append(list(args))
        return ""


class SyncLabelsTest(unittest.TestCase):
    """What the sync calls `gh` with for the labels it has and the labels it wants."""

    def test_deletes_what_the_file_lacks_then_creates_and_edits(self) -> None:
        """A label the file lacks is deleted, a changed one edited, a new one created."""
        gh = FakeGh(CURRENT)
        done = sync_labels.sync(WANTED, gh)
        self.assertEqual(done, ["deleted extra", "edited change", "created new"])
        self.assertEqual(
            gh.calls,
            [
                ["label", "delete", "extra", "--yes"],
                ["label", "edit", "change", "--description", "New text.", "--color", "ee0701"],
                ["label", "create", "new", "--description", "Not there yet.", "--color", "0e8a16"],
            ],
        )

    def test_a_label_that_matches_makes_no_call(self) -> None:
        """Labels that are as the file wants them make no call."""
        gh = FakeGh(WANTED)
        self.assertEqual(sync_labels.sync(WANTED, gh), [])
        self.assertEqual(gh.calls, [])

    def test_a_color_that_is_no_hex_code_stops_before_any_call(self) -> None:
        """A color that is no hex code raises before `gh` is called."""
        gh = FakeGh(CURRENT)
        wanted = [{"name": "odd", "description": "", "color": "1234"}]
        with self.assertRaises(ValueError):
            sync_labels.sync(wanted, gh)
        self.assertEqual(gh.calls, [])

    def test_a_label_without_a_description_is_created_with_an_empty_one(self) -> None:
        """A label without a description is created with an empty one."""
        gh = FakeGh(CURRENT[2:])
        wanted = [{"name": "new", "color": "0e8a16"}]
        self.assertEqual(sync_labels.sync(wanted, gh), ["deleted extra", "created new"])
        self.assertEqual(
            gh.calls[1], ["label", "create", "new", "--description", "", "--color", "0e8a16"]
        )

    def test_a_null_description_is_an_empty_one(self) -> None:
        """A description of null is passed as an empty one."""
        gh = FakeGh(CURRENT[2:])
        wanted = json.loads('[{"name": "new", "description": null, "color": "0e8a16"}]')
        sync_labels.sync(wanted, gh)
        self.assertEqual(
            gh.calls[1], ["label", "create", "new", "--description", "", "--color", "0e8a16"]
        )

    def test_a_label_that_is_wrong_stops_before_any_call(self) -> None:
        """A label without name or color, or with a description that is no text, raises first."""
        odd_labels: list[dict[str, Any]] = [
            {"name": "", "description": "", "color": "0e8a16"},
            {"description": "", "color": "0e8a16"},
            {"name": "odd", "description": 5, "color": "0e8a16"},
            {"name": "odd", "description": ""},
        ]
        for odd in odd_labels:
            with self.subTest(odd=odd):
                gh = FakeGh(CURRENT)
                wanted = [{"name": "fine", "description": "", "color": "0e8a16"}, odd]
                with self.assertRaises((ValueError, TypeError)):
                    sync_labels.sync(wanted, gh)
                self.assertEqual(gh.calls, [])

    def test_the_reason_gh_gives_for_a_failure_reaches_the_log(self) -> None:
        """What `gh` writes to stderr when it fails reaches the script's own stderr."""
        with tempfile.TemporaryDirectory() as bin_dir:
            fake = Path(bin_dir) / "gh"
            fake.write_text("#!/bin/sh\necho 'HTTP 403: not accessible' >&2\nexit 1\n")
            fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
            run = subprocess.run(
                [sys.executable, str(Path(__file__).with_name("sync_labels.py"))],
                input="[]",
                capture_output=True,
                text=True,
                env={**os.environ, "PATH": bin_dir + os.pathsep + os.environ["PATH"]},
                check=False,
            )
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("not accessible", run.stderr)


if __name__ == "__main__":
    unittest.main()
