"""Tests that pylekto reaches every operation of the OpenAPI description a token may use."""

import ast
import importlib
import importlib.util
import json
import sys
import typing
from pathlib import Path
from typing import TYPE_CHECKING, Any

import variants

from pylekto import API_VERSION, _versions
from pylekto import types as handwritten

from .conftest import DESCRIPTION, ROOT, SNAPSHOT

if TYPE_CHECKING:
    from collections.abc import Iterator
    from types import ModuleType

PATHS = DESCRIPTION["paths"]
SCHEMAS = DESCRIPTION["components"]["schemas"]
METHODS = {"get", "post", "put", "patch", "delete"}
CREDENTIALS = {"token", "taskToken", "fileSignature"}

type Operation = tuple[str, str]

# pylekto signs in with nothing but an API token.
SIGN_IN: set[Operation] = {
    ("POST", "/auth/login"),
    ("GET", "/auth/oidc"),
    ("GET", "/auth/oidc/login"),
    ("GET", "/auth/oidc/callback"),
}

# Lekto names the address of these in a webhook's request; pylekto.webhooks sends them there.
BY_URL: set[Operation] = {
    ("POST", "/external/tasks/{}/result"),
    ("GET", "/external/tasks/{}/files/{}"),
}

# No recording holds these; their tests answer with made-up values.
UNRECORDED: dict[Operation, str] = {
    ("GET", "/contacts/{}/logo"): "a file",
    ("GET", "/documents/{}/archive"): "a file",
    ("GET", "/documents/{}/original"): "a file",
    ("GET", "/documents/{}/pages/{}"): "a file",
    ("GET", "/documents/{}/preview"): "a file",
    ("GET", "/documents/{}/versions/{}/original"): "a file",
    ("POST", "/push/devices/{}/test"): "the notification would go to the push service",
    ("POST", "/external/tasks/{}/result"): "the recording answers tasks without pylekto",
    ("GET", "/external/tasks/{}/files/{}"): "a file",
}

# Recordings of the newest API no test replays, with the reason; another test reads each.
UNREPLAYED: dict[str, str] = {}

# What the client's HTTP layer offers; these send GET, the others take the method first.
_GETS = {"get", "download", "lines"}
_SENDS = {"call", "call_as", "call_empty", "request"}
# The keyword argument of the HTTP layer that sends a body of each media type.
_BODIES = {"application/json": "json", "multipart/form-data": "files"}


def description() -> set[Operation]:
    """Return the operations a token, a task's token or a file's signature reaches."""
    found: set[Operation] = set()
    for path, item in PATHS.items():
        for method, operation in item.items():
            if method not in METHODS:
                continue
            schemes = {name for need in operation.get("security", []) for name in need}
            key = (method.upper(), _versions.operation_path(path))
            if schemes & CREDENTIALS or (not schemes and key not in SIGN_IN):
                found.add(key)
    return found


def _path(node: ast.expr) -> str:
    """Return a path as the code writes it, with ``{}`` for each value put in.

    A path with values is a template string, whose values the HTTP layer encodes; an f-string
    would put them in as they are.
    """
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    assert isinstance(node, ast.TemplateStr), ast.unparse(node)
    return "".join(
        part.value if isinstance(part, ast.Constant) and isinstance(part.value, str) else "{}"
        for part in node.values
    )


def sends() -> Iterator[tuple[ast.AsyncFunctionDef, ast.Call, Operation]]:
    """Yield each request the methods of ``pylekto.resources`` send: method, call, operation."""
    for module in (ROOT / "src" / "pylekto" / "resources").glob("*.py"):
        for function in ast.walk(ast.parse(module.read_text(encoding="utf-8"))):
            if not isinstance(function, ast.AsyncFunctionDef):
                continue
            for node in ast.walk(function):
                if not (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Attribute)
                    and node.func.value.attr == "_http"
                ):
                    continue
                if node.func.attr in _GETS:
                    yield function, node, ("GET", _path(node.args[0]))
                elif node.func.attr in _SENDS:
                    method = node.args[0]
                    assert isinstance(method, ast.Constant), ast.unparse(method)
                    assert isinstance(method.value, str), ast.unparse(method)
                    yield function, node, (method.value, _path(node.args[1]))


def resources() -> set[Operation]:
    """Return the operations the methods of ``pylekto.resources`` send, read from their code."""
    return {operation for _, _, operation in sends()}


def request_bodies() -> dict[Operation, dict[str, Any]]:
    """Return the schema of the request body of each operation that takes one, by media type."""
    return {
        (method.upper(), _versions.operation_path(path)): {
            media: content.get("schema")
            for media, content in operation["requestBody"]["content"].items()
        }
        for path, item in PATHS.items()
        for method, operation in item.items()
        if method in METHODS and "requestBody" in operation
    }


def _named(schema: dict[str, Any]) -> str:
    """Return the name of a schema the description refers to."""
    return str(schema["$ref"]).rsplit("/", 1)[-1]


def _check_json(function: ast.AsyncFunctionDef, sent: ast.expr, schema: dict[str, Any]) -> None:
    """Check a JSON body against its schema: a model of its name, or a dict of its fields.

    A body that is a single required value is passed as that value, and sent as a dict.
    """
    where = function.name
    if isinstance(sent, ast.Dict):
        fields = SCHEMAS[_named(schema)]
        keys: set[object] = set()
        for key in sent.keys:
            assert isinstance(key, ast.Constant), where
            keys.add(key.value)
        assert set(fields.get("required", [])) <= keys <= set(fields["properties"]), where
        return
    assert isinstance(sent, ast.Call), where
    assert isinstance(sent.func, ast.Name), where
    assert sent.func.id == "body", where
    model = sent.args[0]
    assert isinstance(model, ast.Name), where
    parameters = {argument.arg: argument for argument in function.args.args}
    annotation = parameters[model.id].annotation
    # An optional body (``ConfirmRequest | None``) is sent as the empty model when left out.
    if isinstance(annotation, ast.BinOp) and ast.unparse(annotation.right) == "None":
        annotation = annotation.left
    assert isinstance(annotation, ast.Name), where
    assert annotation.id == _named(schema), where


def _query_names(function: ast.AsyncFunctionDef, call: ast.Call) -> set[str]:
    """Return the query names a request sends: the keywords of ``query(...)`` and its spreads."""
    params = next((keyword.value for keyword in call.keywords if keyword.arg == "params"), None)
    if params is None:
        return set()
    if isinstance(params, ast.Name):
        assigned = [
            node.value
            for node in ast.walk(function)
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name) and target.id == params.id for target in node.targets
            )
        ]
        assert len(assigned) == 1, function.name
        params = assigned[0]
    assert isinstance(params, ast.Call), function.name
    assert isinstance(params.func, ast.Name), function.name
    assert params.func.id == "query", function.name
    names = {keyword.arg for keyword in params.keywords if keyword.arg is not None}
    arguments = [*function.args.kwonlyargs, *function.args.args]
    annotations = {
        argument.arg: argument.annotation
        for argument in [*arguments, function.args.kwarg]
        if argument
    }
    for spread in (keyword.value for keyword in params.keywords if keyword.arg is None):
        assert isinstance(spread, ast.Name), function.name
        unpack = annotations[spread.id]
        assert isinstance(unpack, ast.Subscript), function.name
        assert isinstance(unpack.slice, ast.Name), function.name
        names |= set(typing.get_type_hints(getattr(handwritten, unpack.slice.id)))
    return names


def _part_names(function: ast.AsyncFunctionDef) -> set[str]:
    """Return the names of the multipart parts a method builds, read from its code."""
    names: set[str] = set()
    for node in ast.walk(function):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "file_part"
        ):
            field = node.args[2] if len(node.args) > 2 else None
            names.add("file" if field is None else ast.literal_eval(field))
        elif isinstance(node, ast.Tuple) and len(node.elts) == 2:
            name, part = node.elts
            if isinstance(part, ast.Tuple) and ast.unparse(part.elts[0]) == "None":
                if isinstance(name, ast.Constant):
                    names.add(str(name.value))
                else:
                    # Parts built from a dict of fields: its keys are the names.
                    names |= {
                        str(key.value)
                        for mapping in ast.walk(function)
                        if isinstance(mapping, ast.Dict)
                        for key in mapping.keys
                        if isinstance(key, ast.Constant)
                    }
    return names


def _described_query(operation: Operation) -> set[str]:
    """Return the query parameters the description names for an operation."""
    method, path = operation
    return {
        parameter["name"]
        for raw, item in PATHS.items()
        if _versions.operation_path(raw) == path and method.lower() in item
        for parameter in item[method.lower()].get("parameters", [])
        if parameter["in"] == "query"
    }


def _described_parts(operation: Operation) -> set[str]:
    """Return the fields of the multipart form an operation takes."""
    return {
        name
        for media, schema in request_bodies().get(operation, {}).items()
        if media == "multipart/form-data"
        for name in schema["properties"]
    }


def recorded() -> set[Operation]:
    """Return the operations the snapshot holds a recording of."""
    found: set[Operation] = set()
    for path in SNAPSHOT.glob("*.json"):
        recording = json.loads(path.read_text(encoding="utf-8"))
        found.add((recording["method"], _versions.operation_path(recording["operation"])))
    return found


def test_sign_in_is_what_needs_no_credential() -> None:
    """Only the sign-in and the health check need no credential; the sign-in stays out."""
    open_ = {
        (method.upper(), _versions.operation_path(path))
        for path, item in PATHS.items()
        for method, operation in item.items()
        if method in METHODS and operation.get("security") == []
    }
    assert open_ == SIGN_IN | {("GET", "/health")}


def test_every_operation_has_a_method() -> None:
    """A method of a resource sends each operation, but those at an address from a webhook."""
    assert description() >= BY_URL
    assert resources() == description() - BY_URL


def test_the_generator_and_the_check_before_sending_name_an_operation_alike() -> None:
    """``_apis`` names what an older API lacks as the generator does; pylekto looks it up so.

    Named apart, the check before sending would find nothing and refuse nothing.
    """
    named = {
        _versions.operation(method, path)
        for path, item in PATHS.items()
        for method in item
        if method in METHODS
    }
    assert set(variants.taken(DESCRIPTION)) == named
    assert {_versions.operation(method, path) for method, path in resources()} <= named


def test_every_body_is_the_described_one() -> None:
    """A method sends the body its operation takes, as the model the description names."""
    bodies = request_bodies()
    for function, call, operation in sends():
        taken = bodies.get(operation, {})
        sent = {keyword.arg: keyword.value for keyword in call.keywords}
        assert {_BODIES[media] for media in taken} == sent.keys() & set(_BODIES.values()), (
            function.name
        )
        if "json" in sent:
            _check_json(function, sent["json"], taken["application/json"])


def test_every_operation_is_recorded_or_listed() -> None:
    """The snapshot holds each operation, or the list of unrecorded ones says why not."""
    assert not recorded() & UNRECORDED.keys()
    assert recorded() | UNRECORDED.keys() == description()


def _replays(function: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[ast.expr]:
    """Yield the name given to each ``replay`` in a test, as it is written.

    A recording of an older API, named by a constant, is no replay of the newest one's.
    """
    for call in ast.walk(function):
        if (
            isinstance(call, ast.Call)
            and isinstance(call.func, ast.Attribute)
            and call.func.attr == "replay"
        ):
            older = [*call.args[1:], *(keyword.value for keyword in call.keywords)]
            fixed = [
                api.value
                for api in older
                if isinstance(api, ast.Constant) and api.value != API_VERSION
            ]
            if not fixed:
                yield call.args[0]


def replayed_in(source: str, module: ModuleType) -> set[str]:
    """Return the recordings the tests of ``module``, written as ``source``, replay.

    Only functions pytest collects count: a helper that no test calls replays nothing.
    """
    names: set[str] = set()
    for function in ast.parse(source).body:
        if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        if not function.name.startswith("test_"):
            continue
        marks = getattr(getattr(module, function.name), "pytestmark", [])
        for given in _replays(function):
            if isinstance(given, ast.Constant) and isinstance(given.value, str):
                names.add(given.value)
                continue
            names |= {
                value
                for mark in marks
                if mark.name == "parametrize" and mark.args[0] == ast.unparse(given)
                for value in mark.args[1]
            }
    return names


def replayed() -> set[str]:
    """Return the recordings the tests replay (``api.replay``), read from their code.

    A name a test takes as a parameter comes from its ``parametrize``; so it holds also when only
    some tests run, and a name in a string elsewhere replays nothing.
    """
    names: set[str] = set()
    for path in Path(__file__).parent.glob("test_*.py"):
        module = importlib.import_module(f"tests.{path.stem}")
        names |= replayed_in(path.read_text(encoding="utf-8"), module)
    return names


def test_a_replay_counts_only_in_a_test_pytest_collects_for_the_newest_api(
    tmp_path: Path,
) -> None:
    """A helper nobody calls, and a replay of a fixed older API, replay nothing of the newest."""
    source = """
import pytest


def test_the_newest(api):
    api.replay("one")


async def test_a_parameter(api, name):
    api.replay(name)


def helper(api):
    api.replay("two")


def test_an_older_api(api):
    api.replay("three", "0.16")
    api.replay("four", api="0.16")


def test_the_newest_by_name(api):
    api.replay("five", API_VERSION)
    api.replay("six", api=API_VERSION)


def test_any_api(api, speaks):
    api.replay("seven", speaks)


test_a_parameter.pytestmark = [pytest.mark.parametrize("name", ["eight", "nine"])]
"""
    path = tmp_path / "test_made_up.py"
    path.write_text(source, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("test_made_up", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["test_made_up"] = module
    try:
        spec.loader.exec_module(module)
    finally:
        del sys.modules["test_made_up"]
    assert replayed_in(source, module) == {"one", "five", "six", "seven", "eight", "nine"}


def test_every_recording_is_replayed() -> None:
    """Each recording of the newest API is replayed by a test, which compares its request.

    The fixture ``api`` fails a test that replays a recording without comparing what it sent.
    What Lekto sent to a webhook is read by ``test_webhooks``, file by file.
    """
    names = {path.stem for path in SNAPSHOT.glob("*.json")}
    found = replayed()
    assert UNREPLAYED.keys() <= names - found
    unreplayed = sorted(names - found - UNREPLAYED.keys())
    assert not unreplayed, f"no test replays {unreplayed}"


def test_every_query_is_the_described_one() -> None:
    """A method offers each query parameter its operation takes, and no other."""
    for function, call, operation in sends():
        assert _query_names(function, call) == _described_query(operation), (
            function.name,
            operation,
        )


def _unpacked() -> Iterator[tuple[ast.FunctionDef | ast.AsyncFunctionDef, str, str]]:
    """Yield each method with ``**name: Unpack[Type]``: the method, ``name`` and ``Type``."""
    for module in (ROOT / "src" / "pylekto" / "resources").glob("*.py"):
        for function in ast.walk(ast.parse(module.read_text(encoding="utf-8"))):
            if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            annotation = function.args.kwarg and function.args.kwarg.annotation
            if isinstance(annotation, ast.Subscript) and ast.unparse(annotation.value) == "Unpack":
                assert function.args.kwarg, function.name
                yield function, function.args.kwarg.arg, ast.unparse(annotation.slice)


def test_every_filter_is_checked_against_its_type() -> None:
    """A method that takes filters as ``Unpack[Type]`` refuses any key of another type itself."""
    unchecked = [
        function.name
        for function, name, kind in _unpacked()
        if not any(
            isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Call)
            and ast.unparse(node.value.func) == "refuse_unknown"
            and [ast.unparse(argument) for argument in node.value.args] == [name, kind]
            for node in function.body
        )
    ]
    assert not unchecked
    assert len(list(_unpacked())) > 0


def test_every_form_is_the_described_one() -> None:
    """A method sends the parts of the form its operation takes, and no other."""
    for function, call, operation in sends():
        if any(keyword.arg == "files" for keyword in call.keywords):
            assert _part_names(function) == _described_parts(operation), (function.name, operation)
