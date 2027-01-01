# CLAUDE.md

pylekto (`pylekto`, on PyPI) is the async Python client of the Lekto DMS REST API
(`lektohq/lekto`); Python 3.14 only, as Home Assistant requires.

## Knowledge

The knowledge lives in the private vault `lektohq/lekto-knowledge`, checked out beside this
repository at `../lekto-knowledge` and linked as `.knowledge/` (lekto's
`.devcontainer/siblings.sh` clones and links it; by hand: clone it there and
`ln -s ../lekto-knowledge .knowledge`). Read `.knowledge/INDEX.md` first (area `pylekto`), then
the notes the task needs and the `process/` notes it touches; `.knowledge/decisions/` is binding,
the architecture is `.knowledge/architecture/pylekto-client.md`. Commit and push every change to
the vault straight to its `main`.

Each piece of knowledge has one home (`.knowledge/process/one-home-per-knowledge.md`):

| Where | For | Content |
| --- | --- | --- |
| `README.md` | users (GitHub, PyPI) | what pylekto does and how to use it |
| `DEVELOPMENT.md` | developers | how the code is built, tested and released; its rules |
| docstrings, comments | developers | what the code does, briefly; `.knowledge/<folder>/<name>.md` |
| `.knowledge/` | the maintainer and Claude | why, who and when: decisions, plans, open points, process, history |

Why, who and when stand in the vault only, nowhere in this repository; `tests/test_one_home.py`
holds it.

## Rules

- Plan first and wait for approval, then build in the chat; ask when a decision is missing
  (`.knowledge/process/plan-first.md`, `.knowledge/process/build-in-chat.md`).
- Push, open a pull request or merge only when asked; merge as a squash with green CI
  (`.knowledge/process/push-and-merge.md`). A pull request carries one label and fills
  `## Release notes` when a user notices it (`.knowledge/process/labels.md`,
  `.knowledge/process/release-notes.md`).
- This repository is public: no real data, only made-up values
  (`.knowledge/process/public-repo-hygiene.md`).
- New dependencies need agreement; the library states lower bounds only
  (`.knowledge/process/dependencies.md`).
- Chat in German; code, commits, pull requests and documentation in English
  (`.knowledge/process/language.md`).
- Small, separate commits. Keep answers short.

## Checks

Before every commit (`script/setup` installs them as a Git hook):

```sh
uv run prek run --all-files                       # Ruff, mypy, pytest (coverage ≥ 95 %), typos, yamllint
python3 -m unittest discover -s .github/scripts   # the next version, pins, the age of a release
```

## Layout

| Path | Content |
| --- | --- |
| `src/pylekto/` | the package ([DEVELOPMENT.md](DEVELOPMENT.md)) |
| `apis/` | Lekto's OpenAPI description of each API pylekto speaks |
| `tests/` | pytest against the recorded answers of Lekto (`tests/snapshot/<API>/`) |
| `script/` | setup, the models, the descriptions, the snapshot |
| `.github/` | workflows, labels, templates, `scripts/` |
| `.devcontainer/`, `Dockerfile.dev` | the devcontainer |
