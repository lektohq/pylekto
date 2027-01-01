"""Generate the models from Lekto's OpenAPI description, with every choice open to new values.

    uv run python script/generate_models.py [--check]

datamodel-codegen writes ``src/pylekto/models.py`` from ``apis/`` with the settings in
``pyproject.toml``. Before, every enum of strings in a copy of the description also admits
:class:`pylekto.Unknown` (``Literal[...] | Unknown``): a newer Lekto may send a value this
pylekto does not know (.knowledge/closed/pylekto-tolerant-enums-fas.md). ``--check`` changes
nothing and fails if ``models.py`` differs.

Why it is built so: .knowledge/architecture/pylekto-reasons-generator.md.
"""

import contextlib
import importlib.util
import json
import re
import sys
import tempfile
from copy import deepcopy
from pathlib import Path
from typing import Any

from datamodel_code_generator.__main__ import Exit, main
from pydantic import BaseModel

from variants import ASIDE, DATA, align, key, settle, since, variants

ROOT = Path(__file__).resolve().parent.parent
# The schema of ``Unknown``: a file of its own beside the description, whose models
# datamodel-codegen imports instead of writing them.
UNKNOWN = {"$ref": "unknown.json#/$defs/Unknown"}
UNKNOWN_FILE = {"$defs": {"Unknown": {"type": "string"}}}
IMPORTED = ["--external-ref-mapping", "unknown.json=pylekto._unknown"]
# The signed links Lekto hands out: kept off the repr of their model.
HIDDEN = frozenset(
    {
        ("ModelCallDocument", "page_images"),
        ("ModelCallDocument", "structure"),
    }
)
# The secrets an API before 0.18 hands out unmarked: read as a password in each API.
PASSWORDS = frozenset(
    {
        ("ModelCallTask", "token"),
        ("SentTask", "token"),
        ("TokenCreated", "token"),
        ("TotpSetupOut", "otpauth_uri"),
        ("TotpSetupOut", "secret"),
        ("WebhookCreated", "secret"),
    }
)
# How a field of HIDDEN reaches its model: datamodel-codegen passes ``x-repr`` on to ``Field``.
REPR = ["--field-extra-keys-without-x-prefix", "x-repr"]


def opened(node: object) -> object:
    """Return a part of the description with every enum of strings in it open to new values."""
    if isinstance(node, list):
        return [opened(item) for item in node]
    if not isinstance(node, dict):
        return node
    if node.get("type") == "string" and "enum" in node:
        rest = {key: value for key, value in node.items() if key not in {"type", "enum"}}
        return {**rest, "anyOf": [{"type": "string", "enum": node["enum"]}, UNKNOWN]}
    return {key: _keyword(key, value) for key, value in node.items()}


def _keyword(key: str, value: object) -> object:
    """Open the schemas below a keyword; data (a default may look like a schema) stays as it is."""
    if key == "properties" and isinstance(value, dict):
        return {name: opened(schema) for name, schema in value.items()}
    return value if key in DATA else opened(value)


def hidden(description: dict[str, Any]) -> dict[str, Any]:
    """Return ``description`` with each field of ``HIDDEN`` kept off its model's repr.

    The field stays text or a list of texts.
    """
    found = deepcopy(description)
    schemas = found.get("components", {}).get("schemas", {})
    for component, name in HIDDEN:
        fields = schemas.get(component, {}).get("properties", {})
        if name in fields:
            fields[name] = {**fields[name], "x-repr": False}
    return found


def marked(description: dict[str, Any]) -> dict[str, Any]:
    """Return ``description`` with each field of ``PASSWORDS`` marked ``format: password``.

    The newest API marks them so itself; marked, an older one reads them as the same
    ``SecretStr``, and the field needs no variant.
    """
    found = deepcopy(description)
    schemas = found.get("components", {}).get("schemas", {})
    for component, name in PASSWORDS:
        fields = schemas.get(component, {}).get("properties", {})
        if name in fields:
            fields[name] = _password(fields[name])
    return found


def _password(field: dict[str, Any]) -> dict[str, Any]:
    """Return the schema of a field with its text marked as a password, in an ``anyOf`` too."""
    if field.get("type") == "string":
        return {**field, "format": "password"}
    if "anyOf" in field:
        return {**field, "anyOf": [_password(member) for member in field["anyOf"]]}
    return field


def apis() -> dict[str, dict[str, Any]]:
    """Return the descriptions of the APIs pylekto speaks (``apis/<API>.json``), oldest first."""
    found = {
        path.stem: json.loads(path.read_text(encoding="utf-8"))
        for path in (ROOT / "apis").glob("*.json")
    }
    return dict(sorted(found.items(), key=lambda item: key(item[0])))


def module(description: dict[str, Any], directory: Path) -> str:
    """Return the module datamodel-codegen writes for ``description``, every choice opened."""
    source = directory / "openapi.json"
    output = directory / "models.py"
    source.write_text(json.dumps(opened(hidden(description))), encoding="utf-8")
    (directory / "unknown.json").write_text(json.dumps(UNKNOWN_FILE), encoding="utf-8")
    arguments = ["--input", str(source), "--output", str(output), *REPR, *IMPORTED]
    # Run in the repository, where the settings of datamodel-codegen stand.
    with contextlib.chdir(ROOT):
        result = main(arguments)
    if result != Exit.OK:
        message = "datamodel-codegen failed"
        raise SystemExit(message)
    return output.read_text(encoding="utf-8")


def build(descriptions: dict[str, dict[str, Any]]) -> tuple[str, str]:
    """Return ``models.py`` and ``_apis.py`` for the APIs ``descriptions`` (by version).

    The newest API's models, the variants of the older ones beside them with an alias
    ``<Model>Any`` for each model that has some, and the registry of the variants and of what an
    older API lacks of the requests (``variants.since``). A field only the newest API requires is
    required in each (``variants.settle``), and a model it only names otherwise has its name in
    each (``variants.align``). Checks that each variant reads as the class
    datamodel-codegen wrote for its API, and each newest class with variants as the newest API's.
    """
    descriptions = align(settle({api: marked(item) for api, item in descriptions.items()}))
    # The modules are written inside the repository.
    with tempfile.TemporaryDirectory(dir=ROOT, prefix=".generate-") as directory:
        modules = {}
        for api, description in descriptions.items():
            place = Path(directory) / api
            place.mkdir()
            modules[api] = module(description, place)
        source, registry = variants(modules, descriptions)
        aliases = [
            f"type {name}Any = {' | '.join([name, *(variant for _, variant in reversed(found))])}"
            for name, found in sorted(registry.items())
        ]
        if aliases:
            source = source.rstrip("\n") + "\n\n\n" + "\n".join(aliases) + "\n"
        merged = loaded(source, Path(directory) / "merged.py")
        newest = max(descriptions, key=key)
        raw: dict[str, Any] = {}
        for name, found in registry.items():
            for api, variant in [*found, (newest, name)]:
                if api not in raw:
                    raw[api] = loaded(modules[api], Path(directory) / api / "models.py")
                expected = getattr(raw[api], name).model_json_schema()
                actual = getattr(merged, variant).model_json_schema()
                if _comparable(actual) != _comparable(expected):
                    message = f"{variant} does not read as {name} of the API {api}"
                    raise SystemExit(message)
    return source, registry_module(registry, *since(descriptions))


def _comparable(schema: Any, *, names: bool = False) -> Any:
    """Return a JSON schema as a variant must keep it.

    Texts (titles, descriptions, examples), a deprecation, the values of a choice and the order of
    required fields aside, and the names of the models it holds without their suffix, in each
    reference too (a discriminator's mapping holds some): a variant holds the variants of the API
    it is for. Data (a default) stays as it is. With ``names``, the keys of ``schema`` are the
    names of properties, which stay whatever they are.
    """
    if isinstance(schema, dict):
        if not names and "anyOf" in schema:
            schema = {**schema, "anyOf": _opened_choice(schema["anyOf"])}
        return {
            item_key: (
                item
                if item_key in DATA and not names
                else sorted(item)
                if item_key == "required" and not names
                else _definitions(item)
                if item_key == "$defs" and not names
                else _comparable(item, names=item_key == "properties" and not names)
            )
            for item_key, item in schema.items()
            if names or item_key not in ASIDE
        }
    if isinstance(schema, list):
        return [_comparable(item) for item in schema]
    if isinstance(schema, str) and schema.startswith(REFERENCE):
        return _unsuffixed(schema)
    return schema


def _opened_choice(members: list[Any]) -> list[Any]:
    """Return the members of an ``anyOf`` without the values of a choice, which reads any.

    A choice, ``Literal[...] | Unknown``, is a string of some values (``enum``, ``const``) or any.
    """
    if ANY_TEXT not in members:
        return members
    return [
        {item_key: item for item_key, item in member.items() if item_key not in VALUES}
        if member.get("type") == "string"
        else member
        for member in members
    ]


def _definitions(definitions: dict[str, Any]) -> dict[str, Any]:
    """Return the models a schema holds by their names without suffix.

    Two of one name would hide one another: a variant that holds the newest model beside its copy.
    """
    found: dict[str, Any] = {}
    named: dict[str, str] = {}
    for name, definition in definitions.items():
        plain = _unsuffixed(name)
        if plain in named:
            message = f"the variant holds {' and '.join(sorted([named[plain], name]))}"
            raise SystemExit(message)
        named[plain] = name
        found[plain] = _comparable(definition)
    return found


def _unsuffixed(name: str) -> str:
    """Return a name (of a model, or a reference to it) without the suffix of a variant."""
    return SUFFIX.sub("", name)


SUFFIX = re.compile(r"V[0-9]+_[0-9]+$")
REFERENCE = "#/$defs/"
# ``Unknown`` in a JSON schema, and the values of a choice beside it.
ANY_TEXT = {"type": "string"}
VALUES = frozenset({"enum", "const"})


def loaded(source: str, path: Path) -> Any:
    """Return ``source`` imported as a module from ``path``, each of its models finished.

    pydantic finishes a model that names one defined below it from the module in
    ``sys.modules``, which holds this one only while it loads.
    """
    path.write_text(source, encoding="utf-8")
    name = f"_generated_{path.parent.name}"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        message = f"cannot load {path}"
        raise SystemExit(message)
    loaded_module = importlib.util.module_from_spec(spec)
    sys.modules[name] = loaded_module
    try:
        spec.loader.exec_module(loaded_module)
        for value in vars(loaded_module).values():
            if (
                isinstance(value, type)
                and issubclass(value, BaseModel)
                and value.__module__ == name
            ):
                value.model_rebuild()
    finally:
        del sys.modules[name]
    return loaded_module


def registry_module(
    registry: dict[str, list[tuple[str, str]]],
    operations: dict[str, str],
    sent: dict[str, dict[str, str]],
) -> str:
    """Return the source of ``_apis.py``, as ruff formats it.

    Each newest model with its variants; the operations an older API lacks and, per operation,
    what it lacks of what a client sends, each with the first API that has it.
    """
    entries = "".join(_entry(name, found) for name, found in sorted(registry.items()))
    imports = "from pylekto import models\n\n" if entries else ""
    return (
        REGISTRY_HEADER
        + imports
        + "if TYPE_CHECKING:\n    from pydantic import BaseModel\n\n"
        + "VARIANTS: dict[type[BaseModel], tuple[tuple[str, type[BaseModel]], ...]] = {"
        + ("\n" + entries if entries else "")
        + "}\n"
        + "\n# The operations an older API lacks: the first API that has each.\n"
        + "OPERATIONS: dict[str, str] = "
        + _mapping(operations, "")
        + "\n# Per operation, what an older API lacks of the query (``?name``) and the body.\n"
        + "SENT: dict[str, dict[str, str]] = "
        + _mapping(sent, "")
    )


def _entry(name: str, found: list[tuple[str, str]]) -> str:
    """Return a model's line in ``VARIANTS``, as ruff formats it.

    A single variant on one line where it fits: its tuple's comma is no magic trailing comma.
    """
    if len(found) == 1:
        api, variant = found[0]
        line = f'    models.{name}: (("{api}", models.{variant}),),'
        if len(line) <= LINE_LENGTH:
            return line + "\n"
    return (
        f"    models.{name}: (\n"
        + "".join(f'        ("{api}", models.{variant}),\n' for api, variant in found)
        + "    ),\n"
    )


LINE_LENGTH = 100  # ruff's, in pyproject.toml


def _mapping(values: dict[str, Any], indent: str) -> str:
    """Return a dict of texts (or of such dicts) as ruff formats it, one entry to a line."""
    if not values:
        return "{}\n"
    inner = indent + "    "
    lines = "".join(
        f'{inner}"{name}": '
        + (_mapping(value, inner).rstrip("\n") if isinstance(value, dict) else f'"{value}"')
        + ",\n"
        for name, value in values.items()
    )
    return "{\n" + lines + indent + "}\n"


REGISTRY_HEADER = '''# Generated by script/generate_models.py from apis/; do not edit.
"""What the older APIs pylekto speaks answer and take otherwise than the newest.

For each newest model, its variants as (the last API that answers in that shape, its class),
oldest first; the requests an older API does not take yet, with the first API that does.
"""

from typing import TYPE_CHECKING

'''


def targets(descriptions: dict[str, dict[str, Any]]) -> dict[Path, str]:
    """Return ``models.py`` and ``_apis.py`` for the APIs ``descriptions``, by their paths."""
    models_source, registry_source = build(descriptions)
    return {
        ROOT / "src" / "pylekto" / "models.py": models_source,
        ROOT / "src" / "pylekto" / "_apis.py": registry_source,
    }


def generate(*, check: bool = False) -> bool:
    """Write ``models.py`` and ``_apis.py``; with ``check`` only say whether they are so."""
    written = targets(apis())
    if check:
        return all(
            path.exists() and path.read_text(encoding="utf-8") == text
            for path, text in written.items()
        )
    for path, text in written.items():
        path.write_text(text, encoding="utf-8")
    return True


if __name__ == "__main__":
    sys.exit(0 if generate(check="--check" in sys.argv[1:]) else 1)
