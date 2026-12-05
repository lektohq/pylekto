# CLAUDE.md

pylekto (technical name `pylekto`, on PyPI) is the async Python client of the Lekto DMS REST API
(`lektohq/lekto`). Python 3.14 only, because Home Assistant requires it. The architecture is
decided in `.knowledge/decisions/2026-11-18-pylekto-architecture.md`, the order of the work in
`.knowledge/plans/pylekto-library.md`.

## Layout

| Path | Content |
| --- | --- |
| `src/pylekto/` | The package (typed: `py.typed`): `client.py` (`LektoClient`), `_http.py` (requests, problem details as exceptions, pages), `_versions.py` (answers in the shapes of the API Lekto speaks, the check before sending), `exceptions.py`, `resources/` (one module per area of the API) |
| `src/pylekto/webhooks.py` | Receiving webhooks: `verify` (Standard Webhooks), `read_*` for each body, `answer` (the task of the signed body; `read_task` reads the unsigned headers of a body `template`, and `answer(..., lekto=)` refuses a callback away from Lekto's address), `download` |
| `src/pylekto/models.py`, `src/pylekto/_apis.py` | The models of the newest API with the variants of the older ones, and their registry (`VARIANTS`) with what the older APIs lack of the requests (`OPERATIONS`, `SENT`); generated from `apis/` by `script/generate_models.py` (datamodel-codegen per API, settings in `pyproject.toml`; `script/variants.py` merges them); never edited by hand |
| `apis/<API>.json`, `src/pylekto/_lekto.py` | Lekto's OpenAPI description of each API pylekto speaks, with the Lekto release that brought it (`info.x-lekto-version`); `APIS` (each API with its release), the newest (`API_VERSION`, whose MAJOR.MINOR is pylekto's own) and its release (`LEKTO_VERSION`) |
| `tests/` | pytest; `tests/ruff.toml` adjusts the rules for tests; `tests/snapshot/<API>/` the recorded answers of a Lekto of each API, one JSON file per request |
| `script/` | `setup` (once: dependencies, Git hooks), `bootstrap` (every start of the devcontainer: dependencies), `generate_models.py` and `variants.py` (the models), `update_openapi.py` (the description of another Lekto release), `record_snapshot.py` and `receiver.py` (the snapshot) |
| `.devcontainer/`, `Dockerfile.dev` | Devcontainer: Python 3.14, uv, gh, Claude Code; the virtual environment lives in `/home/vscode/.local/dev-venv` |
| `.github/` | Workflows (`ci.yml`, `release.yml`, `site.yml` (rebuilds lekto.dev on a release), Release Drafter, labels, stale, lock), labels, templates, `scripts/` (the version of the next release, the test of the action pins) |
| `.knowledge/` | The knowledge in German as small notes with frontmatter: `open/` what is open, `closed/` what is answered; read `INDEX.md` first, `INDEX-archive.md` holds what is done and the history, `README.md` the rules. A link to the private repository `lektohq/lekto-knowledge`, checked out next to this one (`../lekto-knowledge`), shared with lekto and lekto-homeassistant and ignored by this one (see "Working style") |

## Commands

```sh
uv sync
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pytest                    # with coverage; fails below 95 %
uv run typos
uv run yamllint .
uv run prek run --all-files      # every hook at once, as before each commit
python3 -m unittest discover -s .github/scripts   # the next version, the pins of the actions
uv run python script/generate_models.py   # the models from apis/ again
uv run python script/update_openapi.py main 0.17.4   # Lekto's main as its next release: description, version, models
uv run python script/update_openapi.py v0.16.0   # a published Lekto release
```

Run all checks before every commit; `script/setup` installs them as a Git hook (`prek install`).

pylekto speaks every API of Lekto from 0.16 on, up to 1.0, which drops those of the beta
(`.knowledge/decisions/2026-12-03-client-compatibility.md`). pylekto X.Y.Z speaks the APIs up to
X.Y (`API_VERSION`, the newest); Z counts its releases for that API
(`.knowledge/decisions/2026-11-21-pylekto-version.md`). `update_openapi.py` adds an API beside
the others and drops one older than `OLDEST` (with its recordings), the newest always stays. A pylekto of a new API comes before the
Lekto release that brings it (`.knowledge/decisions/2026-11-24-pylekto-before-lekto.md`), so that
release's migration client speaks its own API: take the description from Lekto's `main` with the
version its release draft names (`update_openapi.py main 0.17.4`), record the snapshot from an
image of that commit, release pylekto; Lekto raises its pin and is then published. The Release Drafter gets the version from
`.github/scripts/release_version.py`: one past the highest tag vX.Y.* (a small `v`), so 0.3.0 and
0.4.0, which PyPI holds for the APIs 0.2 and 0.3 and which are withdrawn, are skipped. Publishing a
release on GitHub runs `.github/workflows/release.yml`: it stops unless the tag names
`API_VERSION`, sets the version from the tag, builds the package (`uv build`) and uploads it to
PyPI by Trusted Publishing (environment `release`, no token). The repository carries the version
`0.0.0`. Every action in a workflow is pinned to its commit with the version in a comment (`uses:
actions/checkout@<sha> # v7.0.1`, which Renovate updates); a test in `.github/scripts` fails on a
tag.

## Rules

- The client sends requests and reads the answers, nothing else: no repetitions, no waiting, no
  caching. Errors raise a subclass of `LektoError`; a redirect is followed by no one and is a
  `LektoResponseError` (its target without query); whether to try again is the caller's logic.
- Only API tokens: no sign-in with a password, no session. Endpoints that need a session stay out.
- Every area of the API is a class in `resources/` with explicit methods (`get`, `list`, `create`,
  …) that take and return the generated models under their OpenAPI names. A list that comes in
  pages has `page(...)` (one page, as Lekto answers it) and `list(...)` (an async iterator over
  every item: `_http.cursor_items`, `_http.offset_items`, or `_http.total_items` for a page that
  gives only its total); a second list of the same area is `<name>_page(...)` and `<name>(...)`
  (`search_page`, `search`; a test fails on a page without its iterator). A body that is a
  single required value (`SearchIn.q`, `MoveRequest.space_id`, `RelateIn.document_id`) is passed as that value.
  Path ids are named for what they are (`document_id`, not `id`) and take `UUID` or `str`
  (`types.Id`). A path with values is a template string (`t"/documents/{document_id}"`, never an
  f-string, which a test refuses): `_http.address` percent-encodes each value and raises
  `ValueError` for one no encoding keeps in its segment: an empty one, `.`, `..`, one with `/`
  (Lekto's server decodes `%2F` before it finds the operation) or `\`. Query filters the description gives no model are `TypedDict`s in `types.py`
  (`DocumentFilter`), taken as keyword arguments (an empty list raises `ValueError` before sending: Lekto would see no filter; callers leave it out). Each such method first calls `_http.refuse_unknown(filters, DocumentFilter)`, which raises `TypeError` for a key the type lacks (Lekto ignores an unknown query value; a test fails on a method that does not call it); tests keep the types equal to the description's. A
  choice the description names (`IdentifierKind`, `TagScope`, `JobState`) is a type alias in
  `models.py`, written once, for requests and answers alike. Form fields always go as parts of a
  multipart body (`(None, text)`): Lekto reads them nowhere else.
- What Lekto sends to a webhook is recorded as it came (`tests/snapshot/<API>/webhooks/`, with the secret
  of a webhook deleted at the end): `record_snapshot.py --receiver <url Lekto reaches>
  --receiver-log <file a receiving server writes>`; the tests verify Lekto's real signatures.
- Streams (`GET /events`) are read line by line (`Http.lines`) with a read timeout of 30 s
  (`STREAM`), twice the 15 s after which Lekto sends a keep-alive comment, a line or the data of
  an event (all its `data:` lines) over 1 MiB of characters (`STREAM_LIMIT`, checked while they
  are collected) ends it as `LektoResponseError`, and parsed by `_sse.py`
  as the HTML standard says, its lines too (`text_lines`: only CR, LF and CRLF end one, where
  httpx2's `aiter_lines` also breaks at U+2028 and its kin, which may stand in an event's data); a recording of a stream holds its text (`Recording.listen`, with a
  request that triggers events). `events.listen(on_connected=...)` calls back once, when the first
  line of the stream arrives, whichever it is (Lekto sends `: ready` right away): only a line
  shows that the stream flows, because a proxy may answer 200 and hold the stream back. An
  answer that is no 200 of the type `text/event-stream` (a proxy's page) is no stream:
  `LektoResponseError`, as the HTML standard has a client fail such a connection.
- `models.py` and `_apis.py` are generated; a test fails if they differ from what
  `script/generate_models.py` writes from `apis/`. Ruff and typos leave `models.py` out; mypy
  checks it.
- Older APIs (`.knowledge/decisions/2026-12-03-client-compatibility.md`): a model an older API
  answers otherwise (another default counts, other values of a choice do not) gets a variant
  named for the last API that answers so (`ContactOutV0_16`),
  generated from that API's description: Lekto decides what is required, never pylekto. Where the
  newer shape only adds fields it inherits from the variant; after a break it stands alone. The
  generator checks each variant against the class datamodel-codegen writes for its API. A method
  that answers such a model returns `<Model>Any` (the union) through `_versions.Answer`
  (`call_as`), which reads it in the shape of the API the client connected to (`Http.api`); a test
  fails on a method that names the newest alone. Requests have one shape: one an older Lekto
  does not take (an operation, the name of a query value, a field at the top of a body;
  `_apis.OPERATIONS`, `_apis.SENT`) raises `LektoUnsupportedError` before sending; anything else
  (a field inside a field, a value of a choice, another type, bound or requirement, or a body of
  another kind (JSON, form), also at the top) ends as Lekto's 422, and a test lists each such difference with its reason (`UNCHECKED` in
  `tests/test_variants.py`). A test fails on a request the newest API lacks.
- Every choice (an `enum` of strings, in the models) is `Literal[...] | Unknown`:
  a value a newer Lekto sends and pylekto does not know reads as `pylekto.Unknown` (a `str`)
  instead of failing, and goes back to Lekto as a filter. A plain `str` is no `Unknown`, so type
  checkers keep requests to the known values. Unions with a discriminator stay closed.
- Connecting compares the version of Lekto's API (`api_version` of `GET /auth/me`) with `APIS`
  and warns (`LektoVersionWarning`) when it may not fit, in Lekto versions: one older than the
  oldest (update Lekto), one newer than the newest (update pylekto; read as the newest), from
  `1.0` on not a newer MINOR of the same MAJOR; a Lekto without an API version as well. Lekto's
  own version is not compared. The rule is public as
  `api_fit(api_version)`: `"fits"`, `"newer"`, `"older"` or `"unknown"` (no or an unreadable
  version), so callers such as Home Assistant need not catch the warning.
- Ruff (`select = ["ALL"]`) and mypy (`strict`) report nothing on new or changed code.
- No suppressions (`# noqa`, `# type: ignore` and the like): fix the cause. Only `# noqa: F401` on
  a re-export in an `__init__.py` is allowed without asking.
- Dependencies state lower bounds only (`httpx2>=2.14`); `uv.lock` pins the development
  environment. The library must install beside Home Assistant, which pins its own versions. New
  dependencies need agreement first.
- Tests run against a snapshot of the API, never against a live instance:
  `tests/snapshot/<API>/<name>.json` holds a request and Lekto's answer; the tests replay those of
  the newest API, the method tests (`ANSWERS`, `EMPTY`) those of every API with a client connected
  to it (`connected`); the older ones stay as they were recorded. `script/record_snapshot.py` records
  the newest's from a throwaway Lekto of the release `LEKTO_VERSION` (an image built from Lekto's
  `main` with that version, before the release) filled with the synthetic documents of
  `lekto/examples/documents` (its docstring says how); a new area adds its `Recording`s there.
  In a test, `api.replay(name)` answers the request as Lekto did; `tests/test_snapshot.py` checks
  every recording of every API against the model its description names for its answer, in the
  variant for that API.
  `tests/test_description.py` fails when an operation a token may use has no method, or neither a
  recording nor an entry in its `UNRECORDED` with the reason (a new Lekto release adds one), or
  when a method sends another body than its operation takes (another model, or other fields).
- This repository will be public: every value in code, tests, fixtures, commits and pull requests
  is made up. No real names, companies, IBANs, addresses, numbers, hosts or tokens. The one
  exception: the webhook recordings (`tests/snapshot/<API>/webhooks/`) keep the signing secret and task
  tokens of a deleted webhook on a throwaway instance, and its address `127.0.0.1`, because the
  signature covers the body and the tests verify Lekto's own.
- Comments explain *why* (constraints, surprises, workarounds), never *what*; one short line or
  none. No section or divider comments.
- Keep try clauses minimal: wrap only the statement that can raise, catch only the expected
  exceptions. An `@asynccontextmanager` always uses `try`/`finally`.
- Docstrings: public APIs with a one-line summary, Google-style `Args:` and an `Example::` block
  (reStructuredText, no Markdown fences); private `_` symbols one or two lines on *why* only.

## Labels

Every pull request carries exactly one category label from `.github/labels.yml` (`new-feature`,
`bugfix`, `enhancement`, `refactor`, `performance`, `maintenance`, `ci`, `documentation`,
`dependencies`, `dev-deps`, `breaking-change`); a check fails without one, and the Release Drafter
sorts the release notes by them. Renovate (`renovate.json`, the hosted app) labels its own:
`dependencies`, `dev-deps` (development dependencies, the devcontainer, prek's hooks, the upkeep
of `uv.lock`), `ci` (actions); it suggests a version 10 days after its release at the earliest.
The version follows the API, not the labels: a pull request that brings another `API_VERSION`
starts the next release line, every other release counts Z on. pylekto is in beta like Lekto and
its API: no pull request carries `breaking-change`, even one that breaks. Tobi publishes and tags
the release from the draft (`.knowledge/process/labels.md`).
A pull request a user notices fills the section `## Release notes` of its description with one
sentence on what changes for them; it stands under the title in the release notes.

## Language

Code, comments, commit messages and documentation (README, docstrings) are English. The notes in
`.knowledge/` are German (`.knowledge/process/language.md`).

## Working style

- Plan first (`.knowledge/process/plan-first.md`): read `.knowledge/INDEX.md` first (area
  `pylekto`; `INDEX-archive.md` holds what is done and the history), then the notes the task needs
  and the `process/` notes it touches, named with each rule here; propose a plan, wait for
  approval.
- Decisions, plans, open points, working rules and history live only in the private repository
  `lektohq/lekto-knowledge`, checked out next to this one and linked as `.knowledge` (lekto's
  devcontainer clones and links it; by hand: clone it to `../lekto-knowledge` and
  `ln -s ../lekto-knowledge .knowledge`): `git pull` before working, and commit and push every
  change straight to its `main`
  (`uv run tools/index.py` checks the notes and writes the indexes;
  `.knowledge/process/knowledge-notes.md`); nothing stays only local, and none of it goes into this
  repository. What is open is the list of `.knowledge/open/`; an answered note moves to
  `closed/`. Notes about pylekto carry the area `pylekto` and their `code:` paths the prefix
  `pylekto/`. Docstrings point at notes as `.knowledge/<folder>/<name>.md`.
- If something is unclear or a decision is missing, ask before implementing. Do not deviate from
  the decisions in `.knowledge/decisions/` on your own.
- Push and open a pull request only when Tobi asks; merge after his look and with green CI
  (`.knowledge/process/push-and-merge.md`, `.knowledge/process/check-ci-before-merge.md`).
- Small, thematically separate commits. Keep answers short and precise.
