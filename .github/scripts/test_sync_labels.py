"""The label sync does what the action it replaces did: `python3 -m unittest discover -s
.github/scripts`."""

import json
import unittest
from collections.abc import Sequence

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
        self.current = current
        self.calls: list[list[str]] = []

    def __call__(self, args: Sequence[str]) -> str:
        if args[:2] == ["label", "list"]:
            return json.dumps(self.current)
        self.calls.append(list(args))
        return ""


class SyncLabelsTest(unittest.TestCase):
    def test_deletes_what_the_file_lacks_then_creates_and_edits(self) -> None:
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
        gh = FakeGh(WANTED)
        self.assertEqual(sync_labels.sync(WANTED, gh), [])
        self.assertEqual(gh.calls, [])

    def test_a_color_that_is_no_hex_code_stops_before_any_call(self) -> None:
        gh = FakeGh(CURRENT)
        wanted = [{"name": "odd", "description": "", "color": "1234"}]
        with self.assertRaises(ValueError):
            sync_labels.sync(wanted, gh)
        self.assertEqual(gh.calls, [])


if __name__ == "__main__":
    unittest.main()
