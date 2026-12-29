"""The models of the older APIs pylekto speaks, as variants beside the newest.

pylekto speaks every API of Lekto from 0.16 on
(.knowledge/decisions/2026-12-03-client-compatibility.md). datamodel-codegen writes a module for
each; this module merges them into one: the newest API's module as it is, and before each model that
an older API answers in another shape, that shape as a class of its own, named for the last API that
answers it so (``ContactOutV0_15``). A variant is the older class as generated, not the newest with
optional fields.

- **Which models:** those a client reads (answers, and what Lekto sends to a webhook), whose shape
  differs: their schema without texts, examples, deprecations and the values of choices (pylekto
  reads values it does not know as ``Unknown``), defaults included, with the shapes of the models
  they name. A model that holds a changed one changes with it. A field an older API only leaves
  out of its required ones is no difference (``settle``), nor is another name for a model of
  the same shape (``align``).
- **Inheritance:** where a newer shape only adds fields and keeps the others and its
  configuration as they were, its class inherits from the older one and declares the new fields
  alone (``ContactOut(ContactOutV0_15)``); after a break it stands alone.
- **Names an older class uses** (its aliases, the classes it names) are the newest module's where
  they have the same shape there, by the same rule, and so does every name they use, all the way
  down; else they come along with the same suffix, before the first variant that uses them. The
  check of each variant (``generate_models``) follows the rule as well.
- ``variants()`` also returns the registry: for each newest class, its variants with the last API
  each answers.

Why it is built so: .knowledge/architecture/pylekto-reasons-generator.md.
"""

import ast
import io
import json
import re
import tokenize
from copy import deepcopy
from dataclasses import dataclass, field
from textwrap import dedent
from typing import TYPE_CHECKING, Any, TypeGuard

from datamodel_code_generator.reference import ModelResolver

from pylekto import _versions

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

SCHEMAS = "#/components/schemas/"
# What only explains a field: aside in the description, pydantic's schema and ``Field`` alike.
ASIDE = frozenset({"title", "description", "examples", "summary", "example", "deprecated"})
# Values, not schemas: a default may be a dict with a key ``title``.
DATA = frozenset({"default", "const", "enum", "examples", "example"})
_METHODS = frozenset({"get", "put", "post", "delete", "patch"})
_RESOLVER = ModelResolver()


def class_name(component: str) -> str:
    """Return the name datamodel-codegen gives the class of a component.

    ``RuleOut-Output`` is ``RuleOutOutput``.
    """
    return _RESOLVER.get_class_name(component, unique=False).name


def key(api: str) -> tuple[int, int]:
    """Order versions of the API: ``0.9`` before ``0.16``; an unreadable one is an error."""
    found = _versions.version_key(api)
    if found is None:
        message = f"not a version of the API: {api!r}"
        raise ValueError(message)
    return found


def suffix(api: str) -> str:
    """Return the suffix of a variant answered up to ``api``: ``0.15`` is ``V0_15``."""
    return "V" + api.replace(".", "_")


def _outline(value: Any, *, names: bool = False) -> Any:
    """Return ``value`` without what only explains it and the values of a choice.

    Property names stay, and so does data (a default) as it is; the order of required fields
    goes. A choice is an enum of strings, which reads any value (``Unknown``).
    """
    if isinstance(value, dict):
        choice = not names and value.get("type") == "string"
        return {
            item_key: item
            if item_key in DATA and not names
            else sorted(item)
            if item_key == "required" and not names
            else _outline(item, names=item_key == "properties" and not names)
            for item_key, item in value.items()
            if names or (item_key not in ASIDE and not (choice and item_key == "enum"))
        }
    if isinstance(value, list):
        return [_outline(item) for item in value]
    return value


def _refs(value: Any) -> set[str]:
    """Return the components ``value`` names."""
    if isinstance(value, dict):
        found: set[str] = set()
        for item_key, item in value.items():
            if item_key == "$ref" and isinstance(item, str) and item.startswith(SCHEMAS):
                found.add(item.removeprefix(SCHEMAS))
            else:
                found |= _refs(item)
        return found
    if isinstance(value, list):
        return set().union(*(_refs(item) for item in value))
    return set()


def shapes(description: Mapping[str, Any]) -> dict[str, str]:
    """Return each component's shape: its outline with the shapes of what it names, as text.

    A component it names stands as its shape, not its name: a component renamed in the same
    shape changes none. The components of a cycle share one shape, in which they name each other.
    """
    schemas = description.get("components", {}).get("schemas", {})
    named = {name: sorted(_refs(schema)) for name, schema in schemas.items()}
    shaped: dict[str, Any] = {}
    for cycle in _cycles(named):
        shape = {name: _shaped_refs(_outline(schemas[name]), shaped, cycle) for name in cycle}
        if len(cycle) == 1:
            shape = next(iter(shape.values()))
        shaped |= dict.fromkeys(cycle, shape)
    return {name: json.dumps(shape, sort_keys=True) for name, shape in shaped.items()}


def _shaped_refs(value: Any, shaped: Mapping[str, Any], cycle: set[str]) -> Any:
    """Return ``value`` with each component it names outside ``cycle`` as that one's shape."""
    if isinstance(value, dict):
        reference = value.get("$ref")
        if isinstance(reference, str) and reference.startswith(SCHEMAS):
            name = reference.removeprefix(SCHEMAS)
            if name not in cycle and name in shaped:
                return {**value, "$ref": shaped[name]}
        return {key: _shaped_refs(item, shaped, cycle) for key, item in value.items()}
    if isinstance(value, list):
        return [_shaped_refs(item, shaped, cycle) for item in value]
    return value


def _cycles(named: Mapping[str, list[str]]) -> list[set[str]]:
    """Return the components by the cycles they stand in, each after the cycles it names.

    Tarjan's strongly connected components; a component in no cycle stands alone.
    """
    order: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    found: list[set[str]] = []

    def visit(name: str) -> None:
        order[name] = low[name] = len(order)
        stack.append(name)
        for ref in named[name]:
            if ref not in order and ref in named:
                visit(ref)
                low[name] = min(low[name], low[ref])
            elif ref in stack:
                low[name] = min(low[name], order[ref])
        if low[name] == order[name]:
            cycle = stack[stack.index(name) :]
            del stack[stack.index(name) :]
            found.append(set(cycle))

    for name in named:
        if name not in order:
            visit(name)
    return found


def read_models(description: Mapping[str, Any]) -> set[str]:
    """Return the components a client reads: answers and what Lekto sends to webhooks."""
    schemas = description.get("components", {}).get("schemas", {})
    roots: set[str] = set()
    for item in description.get("paths", {}).values():
        for method, operation in item.items():
            if method in _METHODS:
                roots |= _refs(operation.get("responses", {}))
    for item in description.get("webhooks", {}).values():
        for method, operation in item.items():
            if method in _METHODS:
                roots |= _refs(operation.get("requestBody", {}))
    found: set[str] = set()
    todo = list(roots)
    while todo:
        name = todo.pop()
        if name in found:
            continue
        found.add(name)
        todo += _refs(schemas.get(name, {})) - found
    return found


def settled(older: Mapping[str, Any], newest: Mapping[str, Any]) -> set[tuple[str, str]]:
    """Return the fields of the read models that only ``newest`` requires, by their component.

    Each in the same outline in both, its default aside.
    """
    before, after = (item.get("components", {}).get("schemas", {}) for item in (older, newest))
    found: set[tuple[str, str]] = set()
    for component in read_models(older) & read_models(newest) & before.keys() & after.keys():
        old, new = before[component], after[component]
        fields = old.get("properties", {})
        for name in set(new.get("required", [])) - set(old.get("required", [])):
            if name in fields and _typed(fields[name]) == _typed(new["properties"][name]):
                found.add((component, name))
    return found


def _typed(field: Mapping[str, Any]) -> Any:
    """Return the outline of a field without its default."""
    return _outline({key: value for key, value in field.items() if key != "default"})


def settle(descriptions: Mapping[str, Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """Return ``descriptions`` with each field of ``settled`` required in the older APIs too.

    With the default it has in the newest one, or none.
    """
    newest = descriptions[max(descriptions, key=key)]
    found: dict[str, dict[str, Any]] = {}
    for api, description in descriptions.items():
        found[api] = deepcopy(dict(description))
        for component, name in sorted(settled(description, newest)):
            schema = found[api]["components"]["schemas"][component]
            after = newest["components"]["schemas"][component]["properties"][name]
            schema["required"] = [*schema.get("required", []), name]
            schema["properties"][name].pop("default", None)
            if "default" in after:
                schema["properties"][name]["default"] = after["default"]
    return found


def renamed(older: Mapping[str, Any], newest: Mapping[str, Any]) -> dict[str, str]:
    """Return the components ``older`` names otherwise than ``newest``, with their name there.

    Those of one shape in both, named at the same place of a component both have.
    """
    before, after = (item.get("components", {}).get("schemas", {}) for item in (older, newest))
    old, new = shapes(older), shapes(newest)
    found: dict[str, set[str]] = {}
    for component in sorted(before.keys() & after.keys()):
        for was, now in _paired(_outline(before[component]), _outline(after[component])):
            if was not in after and old[was] == new[now] == old.get(now, new[now]):
                found.setdefault(was, set()).add(now)
    return {was: names.pop() for was, names in found.items() if len(names) == 1}


def _paired(old: Any, new: Any) -> set[tuple[str, str]]:
    """Return the components two outlines name at the same place, each by another name."""
    if isinstance(old, dict) and isinstance(new, dict):
        was, now = old.get("$ref"), new.get("$ref")
        if isinstance(was, str) and isinstance(now, str) and was != now:
            return {(was.removeprefix(SCHEMAS), now.removeprefix(SCHEMAS))}
        return set().union(*(_paired(old[name], new[name]) for name in old.keys() & new.keys()))
    if isinstance(old, list) and isinstance(new, list) and len(old) == len(new):
        return set().union(*(_paired(*pair) for pair in zip(old, new, strict=True)))
    return set()


def align(descriptions: Mapping[str, Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """Return ``descriptions`` with each component of ``renamed`` under its newest name."""
    newest = descriptions[max(descriptions, key=key)]
    found: dict[str, dict[str, Any]] = {}
    for api, description in descriptions.items():
        text = json.dumps(description)
        names = renamed(description, newest)
        for was, now in names.items():
            text = text.replace(json.dumps(SCHEMAS + was), json.dumps(SCHEMAS + now))
        found[api] = json.loads(text)
        schemas = found[api].get("components", {}).get("schemas", {})
        for was, now in names.items():
            schemas.setdefault(now, schemas[was])
            del schemas[was]
    return found


@dataclass
class Module:
    """A generated module: its source, the top-level definitions in it and what it imports."""

    source: str
    lines: list[str] = field(init=False)
    defined: dict[str, ast.stmt] = field(init=False)
    imported: dict[str, tuple[str, str]] = field(init=False)
    after_imports: int = field(init=False)
    ends: dict[str, int] = field(init=False)

    def __post_init__(self) -> None:
        """Index the top-level classes and type aliases, and the names imported (with whence).

        A type alias's docstring follows it.
        """
        self.lines = self.source.splitlines()
        self.defined = {}
        self.imported = {}
        self.after_imports = 0
        self.ends = {}
        body = ast.parse(self.source).body
        for node, following in zip(body, [*body[1:], None], strict=True):
            if isinstance(node, ast.ClassDef):
                self.defined[node.name] = node
            elif isinstance(node, ast.TypeAlias) and isinstance(node.name, ast.Name):
                self.defined[node.name.id] = node
                if _docstring(following):
                    self.ends[node.name.id] = following.end_lineno or following.lineno
            elif isinstance(node, ast.ImportFrom) and node.module:
                for alias in node.names:
                    self.imported[alias.asname or alias.name] = (node.module, alias.name)
                self.after_imports = node.end_lineno or node.lineno

    def text(self, name: str) -> str:
        """Return the source of the definition ``name``, a type alias's with its docstring."""
        node = self.defined[name]
        return "\n".join(self.lines[node.lineno - 1 : self.ends.get(name, node.end_lineno)])

    def uses(self, name: str) -> set[str]:
        """Return the top-level names the definition ``name`` uses."""
        return {
            node.id
            for node in ast.walk(self.defined[name])
            if isinstance(node, ast.Name) and node.id in self.defined and node.id != name
        }

    def imports(self, name: str) -> set[str]:
        """Return the imported names the definition ``name`` uses."""
        return {
            node.id
            for node in ast.walk(self.defined[name])
            if isinstance(node, ast.Name) and node.id in self.imported
        }

    def outline(self, name: str) -> str:
        """Return the definition ``name`` without its texts and the values of its choices.

        Its texts are docstrings and what ``Field`` takes of ``ASIDE`` (titles, examples, a
        deprecation); a choice is ``Literal[...] | Unknown``.
        """
        node = deepcopy(self.defined[name])
        for item in ast.walk(node):
            if isinstance(item, ast.ClassDef):
                item.body = [statement for statement in item.body if not _docstring(statement)]
            elif _field(item):
                item.keywords = [word for word in item.keywords if word.arg not in ASIDE]
            for choice in _choices(item):
                choice.slice = ast.Tuple(elts=[], ctx=ast.Load())
        for item in ast.walk(node):
            for key, value in ast.iter_fields(item):
                if isinstance(value, list):
                    setattr(item, key, [_plain(element) for element in value])
                else:
                    setattr(item, key, _plain(value))
        return ast.dump(node)


def _choices(node: ast.AST) -> list[ast.Subscript]:
    """Return the ``Literal[...]`` beside ``Unknown`` in a union: a choice, which reads any value.

    A ``Literal`` alone stays: a discriminator's, which reads its value only.
    """
    members = _union(node)
    if not any(isinstance(member, ast.Name) and member.id == "Unknown" for member in members):
        return []
    return [
        member
        for member in members
        if isinstance(member, ast.Subscript)
        and isinstance(member.value, ast.Name)
        and member.value.id == "Literal"
    ]


def _union(node: ast.AST) -> list[ast.AST]:
    """Return the members of a union written with ``|``, which nests to the left."""
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return [*_union(node.left), *_union(node.right)]
    return [node]


def _field(node: object) -> TypeGuard[ast.Call]:
    """Whether ``node`` calls ``Field``, where datamodel-codegen puts the texts of a field."""
    return (
        isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "Field"
    )


def _plain(node: Any) -> Any:
    """Return ``node`` without an ``Annotated`` that holds nothing but empty fields.

    datamodel-codegen writes a field with nothing but texts as ``Annotated[str, Field(...)]``, one
    without any as ``str``.
    """
    if (
        isinstance(node, ast.Subscript)
        and isinstance(node.value, ast.Name)
        and node.value.id == "Annotated"
        and isinstance(node.slice, ast.Tuple)
        and all(
            _field(extra) and not extra.args and not extra.keywords for extra in node.slice.elts[1:]
        )
    ):
        return node.slice.elts[0]
    return node


def _docstring(node: ast.AST | None) -> TypeGuard[ast.Expr]:
    """Whether ``node`` is a docstring, as datamodel-codegen writes a schema's description."""
    return (
        isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    )


def _renamed(text: str, names: Mapping[str, str]) -> str:
    """Return ``text`` with every name of ``names`` replaced where it stands in the code.

    Not in a string.
    """
    lines = text.splitlines(keepends=True)
    found = [
        token
        for token in tokenize.generate_tokens(io.StringIO(text).readline)
        if token.type == tokenize.NAME and token.string in names
    ]
    for token in reversed(found):
        (row, start), (_, end) = token.start, token.end
        lines[row - 1] = lines[row - 1][:start] + names[token.string] + lines[row - 1][end:]
    return "".join(lines)


def _fields(cls: ast.ClassDef, lines: list[str]) -> dict[str, str]:
    """Return a class's fields by name: each its source with the docstring after it."""
    found: dict[str, str] = {}
    body = cls.body
    for index, node in enumerate(body):
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            end = node.end_lineno or node.lineno
            following = body[index + 1] if index + 1 < len(body) else None
            if _docstring(following):
                end = following.end_lineno or end
            found[node.target.id] = "\n".join(lines[node.lineno - 1 : end])
    return found


def _signature(field_source: str) -> str:
    """Return what an override must keep of a field: its type and default, not its docstring.

    Read from the syntax.
    """
    match ast.parse(dedent(field_source)).body:
        case [ast.AnnAssign(annotation=annotation, value=value), *_]:
            return ast.dump(annotation) + (f" = {ast.dump(value)}" if value else "")
    message = f"no field: {field_source}"
    raise ValueError(message)


def _head(class_source: str) -> list[str]:
    """Return the lines of a class before its fields: its docstring and its ``model_config``.

    All of its body where it has no fields.
    """
    match ast.parse(class_source).body:
        case [ast.ClassDef(body=[first, *_] as body), *_]:
            ends = [node.lineno - 1 for node in body if isinstance(node, ast.AnnAssign)]
            return class_source.splitlines()[
                first.lineno - 1 : min(ends, default=body[-1].end_lineno)
            ]
    message = f"no class: {class_source}"
    raise ValueError(message)


def _config(class_source: str) -> str | None:
    """Return the ``model_config`` of a class as syntax, None for none: a subclass inherits it."""
    for node in ast.walk(ast.parse(class_source)):
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "model_config" for target in node.targets
        ):
            return ast.dump(node.value)
    return None


@dataclass
class _Form:
    """One shape of a model over a run of APIs: the last API answering it, and its source."""

    last: str
    text: str
    fields: dict[str, str]


class _Merger:
    """Merges the modules of the APIs (each by its version) into one; see :func:`variants`."""

    def __init__(
        self, modules: Mapping[str, str], descriptions: Mapping[str, Mapping[str, Any]]
    ) -> None:
        self.apis = sorted(modules, key=key)
        self.newest_api = self.apis[-1]
        self.parsed = {api: Module(modules[api]) for api in self.apis}
        self.newest = self.parsed[self.newest_api]
        self.shaped = {api: shapes(descriptions[api]) for api in self.apis}
        self.read = set().union(*(read_models(descriptions[api]) for api in self.apis))
        self.runs = self._runs()
        # The class each changed model has in an older API: the variant of its run.
        self.in_api = {
            (name, api): name + suffix(group[-1])
            for name, groups in self.runs.items()
            for group in groups[:-1]
            for api in group
        }
        self.kept = {api: self._kept(api) for api in self.apis[:-1]}
        self.copied: dict[str, str] = {}
        self.aliased = {api: self._aliased(api) for api in self.apis[:-1]}
        # What the merged module imports beyond the newest module, by the name it binds.
        self.importing: dict[str, tuple[str, str]] = {}

    def _aliased(self, api: str) -> dict[str, str]:
        """Return the names ``api``'s module imports that the newest one binds otherwise.

        The same name from elsewhere, or a definition of its own. An import the newest module binds
        under another name (``date`` beside ``date as date_aliased``) keeps its own.
        """
        return {
            local: local + suffix(api)
            for local, target in self.parsed[api].imported.items()
            if self.newest.imported.get(local, target) != target or local in self.newest.defined
        }

    def _note_imports(self, api: str, name: str) -> None:
        """Note what the definition ``name`` of ``api``'s module imports beyond the newest."""
        module = self.parsed[api]
        for local in module.imports(name):
            merged = self.aliased[api].get(local, local)
            if self.newest.imported.get(merged) != module.imported[local]:
                self.importing[merged] = module.imported[local]

    def _kept(self, api: str) -> set[str]:
        """Return the names of ``api``'s module that are the newest module's in the merged one.

        Those of the same shape there, texts aside, that use only names kept too: a name that
        holds a changed one changes with it, and the names of a cycle stay or go together.
        """
        module = self.parsed[api]
        kept = {
            name
            for name in module.defined
            if (name, api) not in self.in_api
            and name in self.newest.defined
            and module.outline(name) == self.newest.outline(name)
        }
        while dropped := {name for name in kept if not module.uses(name) <= kept}:
            kept -= dropped
        return kept

    def _runs(self) -> dict[str, list[list[str]]]:
        """Return each read model of the newest API with its runs of equal shape, if several.

        By the name of its class, which is not always the component's (``RuleOut-Output``). Over
        the APIs that have the model: one in between that lacks it answers it never.
        """
        runs: dict[str, list[list[str]]] = {}
        for component in sorted(self.read & set(self.shaped[self.newest_api])):
            name = class_name(component)
            for api in self.apis:
                if component in self.shaped[api] and name not in self.parsed[api].defined:
                    message = f"{component} has no class in the module of the API {api}"
                    raise SystemExit(message)
            if not isinstance(self.newest.defined[name], ast.ClassDef):
                continue
            groups: list[list[str]] = []
            for api in (api for api in self.apis if component in self.shaped[api]):
                if groups and self.shaped[api][component] == self.shaped[groups[-1][-1]][component]:
                    groups[-1].append(api)
                else:
                    groups.append([api])
            if len(groups) > 1:
                runs[name] = groups
        return runs

    def bring(self, api: str, name: str) -> str:
        """Return the name that ``name`` of ``api``'s module has in the merged one."""
        if (name, api) in self.in_api:
            return self.in_api[name, api]
        if name in self.kept[api]:
            return name
        module = self.parsed[api]
        new_name = name + suffix(api)
        if new_name not in self.copied:
            self.copied[new_name] = ""  # taken before its uses, which may lead back to it
            self._note_imports(api, name)
            renames = self.aliased[api] | self.renames(api, module.uses(name)) | {name: new_name}
            self.copied[new_name] = _renamed(module.text(name), renames)
        return new_name

    def renames(self, api: str, used: Iterable[str]) -> dict[str, str]:
        """Return the names ``used`` in ``api``'s module with the names they get when merged."""
        return {used_name: self.bring(api, used_name) for used_name in used}

    def forms(self, name: str) -> list[_Form]:
        """Return the forms of a changed model, oldest first, the newest last."""
        found: list[_Form] = []
        for group in self.runs[name][:-1]:
            api = group[-1]
            module = self.parsed[api]
            self._note_imports(api, name)
            renames = (
                self.aliased[api]
                | self.renames(api, module.uses(name))
                | {name: name + suffix(api)}
            )
            own = {
                field_name: _renamed(source, renames)
                for field_name, source in _fields(_class(module, name), module.lines).items()
            }
            found.append(_Form(api, _renamed(module.text(name), renames), own))
        newest = _Form(
            self.newest_api,
            self.newest.text(name),
            _fields(_class(self.newest, name), self.newest.lines),
        )
        return [*found, newest]

    def merge(self) -> tuple[str, dict[str, list[tuple[str, str]]]]:
        """Return the merged source and the registry of the variants."""
        texts: dict[str, list[str]] = {}
        registry: dict[str, list[tuple[str, str]]] = {}
        for name in self.runs:
            chain = self.forms(name)
            texts[name] = _chained(name, chain)
            registry[name] = [(form.last, name + suffix(form.last)) for form in chain[:-1]]
        return self._assembled(texts), registry

    def _assembled(self, texts: Mapping[str, list[str]]) -> str:
        """Return the newest module with each changed class replaced by its forms.

        The forms stand oldest first; a name copied from an older module stands before the first
        forms that use it, after the copies it uses itself. Not before the first definition. What
        only older modules import follows the newest module's imports.
        """
        replace: dict[int, tuple[int, list[str]]] = {}
        for name, blocks in texts.items():
            node = self.newest.defined[name]
            replace[node.lineno - 1] = (
                node.end_lineno or node.lineno,
                "\n\n\n".join(blocks).splitlines(),
            )
        out: list[str] = []
        index = 0
        lines = self.newest.lines
        placed: set[str] = set()
        while index < len(lines):
            if index == self.newest.after_imports:
                out += [
                    f"from {module} import {name}" + (f" as {local}" if local != name else "")
                    for local, (module, name) in sorted(self.importing.items())
                ]
            if index in replace:
                end, block = replace[index]
                needed = self._needed("\n".join(block), placed)
                if needed:
                    out += [*"\n\n\n".join(self.copied[name] for name in needed).splitlines()]
                    out += ["", ""]
                out += block
                index = end
                continue
            out.append(lines[index])
            index += 1
        return "\n".join(out) + "\n"

    def _needed(self, text: str, placed: set[str]) -> list[str]:
        """Return the copies ``text`` uses that are not ``placed`` yet, each after its own."""
        if not self.copied:
            return []
        pattern = re.compile(r"\b(" + "|".join(map(re.escape, self.copied)) + r")\b")
        found: list[str] = []
        for match in pattern.finditer(text):
            name = match.group(1)
            if name not in placed:
                placed.add(name)
                found += self._needed(self.copied[name], placed)
                found.append(name)
        return found


def _class(module: Module, name: str) -> ast.ClassDef:
    """Return the class ``name`` of ``module``."""
    node = module.defined[name]
    if not isinstance(node, ast.ClassDef):
        message = f"{name} is no class"
        raise TypeError(message)
    return node


def _chained(name: str, chain: list[_Form]) -> list[str]:
    """Return the classes of a model's forms, oldest first.

    Each inherits from the one before where it keeps its ``model_config`` and the type and
    default of every field of it, and only adds; with its own docstring.
    """
    blocks: list[str] = []
    for index, form in enumerate(chain):
        class_name = name if index == len(chain) - 1 else name + suffix(form.last)
        before = chain[index - 1] if index else None
        if (
            before is None
            or _config(before.text) != _config(form.text)
            or not all(
                field_name in form.fields
                and _signature(form.fields[field_name]) == _signature(source)
                for field_name, source in before.fields.items()
            )
        ):
            blocks.append(form.text)
            continue
        added = [
            source
            for field_name, source in form.fields.items()
            if field_name not in before.fields or source != before.fields[field_name]
        ]
        body = "\n".join([*_head(form.text), *added]).rstrip("\n") or "    pass"
        blocks.append(f"class {class_name}({name + suffix(before.last)}):\n{body}")
    return blocks


def variants(
    modules: Mapping[str, str], descriptions: Mapping[str, Mapping[str, Any]]
) -> tuple[str, dict[str, list[tuple[str, str]]]]:
    """Merge the modules of the APIs (each by its version) into the source of one.

    Returns that source and the registry: each newest class with its variants, as
    ``(last API, class name)``, oldest first. With one API, its module as it is.
    """
    if len(modules) == 1:
        return next(iter(modules.values())), {}
    return _Merger(modules, descriptions).merge()


def taken(description: Mapping[str, Any]) -> dict[str, set[str]]:
    """Return the operations of an API, as ``_versions.operation`` names them, with what they take.

    What a client may send to it: its query parameters (``?name``) and the fields at the top of
    its body (JSON or the form fields of a multipart one), behind a reference and in every member
    of a union, so also of one that may be left out.
    """
    schemas = description.get("components", {}).get("schemas", {})
    found: dict[str, set[str]] = {}
    for path, item in description.get("paths", {}).items():
        for method, operation in item.items():
            if method not in _METHODS:
                continue
            sent = found.setdefault(_versions.operation(method, path), set())
            sent |= {
                f"?{parameter['name']}"
                for parameter in operation.get("parameters", [])
                if isinstance(parameter, dict) and parameter.get("in") == "query"
            }
            for kind in ("application/json", "multipart/form-data"):
                schema = operation.get("requestBody", {}).get("content", {}).get(kind, {})
                sent |= _top(schema.get("schema", {}), schemas)
    return found


def _top(schema: Mapping[str, Any], schemas: Mapping[str, Any]) -> set[str]:
    """Return the fields at the top of a body, however it names its model.

    A body may be left out (``anyOf`` or ``oneOf`` with null) or be a component that is so.
    """
    found = set(schema.get("properties", {}))
    reference = schema.get("$ref", "")
    if reference.startswith(SCHEMAS):
        found |= _top(schemas.get(reference.removeprefix(SCHEMAS), {}), schemas)
    for member in [*schema.get("anyOf", []), *schema.get("oneOf", []), *schema.get("allOf", [])]:
        found |= _top(member, schemas)
    return found


def since(
    descriptions: Mapping[str, Mapping[str, Any]],
) -> tuple[dict[str, str], dict[str, dict[str, str]]]:
    """Return what the older APIs pylekto speaks lack, with the first API that has it.

    The operations (``PATCH /contacts/{}``) and, per operation, what a client sends to it that
    the operation's own first API lacks: a query parameter (``?via``) or a field of its body
    (``version``). Stops at one that an API between two that have it lacks.
    """
    apis = sorted(descriptions, key=key)
    takes = {api: taken(descriptions[api]) for api in apis}
    first_operation: dict[str, str] = {}
    first_sent: dict[str, dict[str, str]] = {}
    for name in sorted({name for found in takes.values() for name in found}):
        having = _unbroken(name, [api for api in apis if name in takes[api]], apis)
        first_operation[name] = having[0]
        for item in sorted({item for api in having for item in takes[api][name]}):
            with_item = [api for api in having if item in takes[api][name]]
            first_sent.setdefault(name, {})[item] = _unbroken(
                f"{name} with {item}", with_item, having
            )[0]
    oldest = apis[0]
    operations = {name: api for name, api in sorted(first_operation.items()) if api != oldest}
    sent = {
        name: dict(sorted(later.items()))
        for name, values in sorted(first_sent.items())
        if (later := {item: api for item, api in values.items() if api != first_operation[name]})
    }
    return operations, sent


def _unbroken(entry: str, having: list[str], among: list[str]) -> list[str]:
    """Return ``having``, the APIs of ``among`` with ``entry``; stop if one between lacks it."""
    between = among[among.index(having[0]) : among.index(having[-1]) + 1]
    if between != having:
        lacking = ", ".join(api for api in between if api not in having)
        message = f"{entry} is missing from the API {lacking} between {having[0]} and {having[-1]}"
        raise SystemExit(message)
    return having
