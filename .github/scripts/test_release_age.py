"""uv waits as long as Renovate does.

Run with `python3 -m unittest discover -s .github/scripts`. Renovate proposes a release 10 days
after it came out at the earliest (`renovate.json`); uv keeps its own age (`exclude-newer` in
`pyproject.toml`) at every resolution, transitive packages and Renovate's lock runs included.
"""

import json
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class ReleaseAgeTest(unittest.TestCase):
    """The age of a release both wait for."""

    def test_uv_waits_as_long_as_renovate(self) -> None:
        """Renovate, `pyproject.toml` and the lock file name the same days."""
        age = json.loads((ROOT / "renovate.json").read_text(encoding="utf-8"))["minimumReleaseAge"]
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(project["tool"]["uv"]["exclude-newer"], age)
        lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
        self.assertEqual(lock["options"]["exclude-newer-span"], f"P{age.removesuffix(' days')}D")


if __name__ == "__main__":
    unittest.main()
