"""Who and when stand in the vault, not in the repository.

The rule: `.knowledge/process/one-home-per-knowledge.md`.
"""

import hashlib
import re
import shutil
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

ROOT = Path(__file__).resolve().parents[1]
# The digest of the maintainer's name in lower case.
NAME = "cd6f33ab869d39460147064d5c5a72f182f7bb9502ed73f8e239a5a62ff69d42"
WORD = re.compile(r"[^\W\d_]+")
# An issue, a pull request, or a day written as `DD.MM.YYYY`, as a decision's.
MARK = re.compile(r"\b(?:issue|PR) #\d+|\b\d{1,2}\.\d{1,2}\.20\d\d\b", re.IGNORECASE)
# What Lekto wrote and keeps as it was: the descriptions of its older APIs, which still name who
# and when, and its recorded answers, whose documents carry dates.
LEKTO = ("apis/0.16.json", "apis/0.17.json", "tests/snapshot/")


def _texts() -> Iterator[tuple[str, str]]:
    """Yield each text file git tracks, but Lekto's, with its content."""
    git = shutil.which("git")
    assert git is not None
    listed = subprocess.run(
        [git, "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True
    ).stdout.decode()
    for name in listed.split("\0"):
        if not name or name.startswith(LEKTO):
            continue
        try:
            yield name, (ROOT / name).read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue


def _names_the_maintainer(text: str) -> bool:
    """Whether a word of ``text`` is the maintainer's name."""
    words = {word.lower() for word in WORD.findall(text)}
    return any(hashlib.sha256(word.encode()).hexdigest() == NAME for word in words)


def test_no_file_names_who_decided() -> None:
    """Who decided something stands in the vault."""
    named = [name for name, text in _texts() if _names_the_maintainer(text)]
    assert not named, f"the vault says who decided, not: {named}"


def test_no_file_names_an_issue_or_a_day() -> None:
    """When something was decided, and in which issue, stands in the vault."""
    found = [f"{name}: {mark}" for name, text in _texts() for mark in MARK.findall(text)]
    assert not found, "the vault says when and where it was decided:\n" + "\n".join(found)
