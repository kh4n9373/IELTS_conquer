"""Import direction between contexts and layers (docs/adr/0001). Reads the source, runs nothing."""

import ast
import sys
from collections.abc import Iterator
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

import pytest

import npa_api

CONTEXTS = {"shared", "grading", "authoring", "delivery", "review", "tutoring", "classroom", "identity"}
# Each layer and the layers it may import, in its own or another context.
LAYERS = {
    "domain": {"domain"},
    "application": {"domain", "application"},
    "infrastructure": {"domain", "application", "infrastructure"},
    "api": {"domain", "application", "api"},
}
# An AI failure must never reach an exam or a score.
NO_TUTORING = {"grading", "authoring", "delivery", "review"}
# Old exam and grading code, exempt from the layer rules but not from this one.
OLD_NO_TUTORING = ("grading/", "exams/", "routes/assignments.py", "routes/attempts.py")
# Wire everything together, so they import anything and no layer imports them.
ENTRY_POINTS = {
    "app.py",
    "bootstrap.py",
    "cli.py",
    "pilot_check.py",
    "server.py",
    "testing.py",
    "worker.py",
}

# Old modules, exempt until their issue moves them. This list only gets shorter.
LEGACY = {
    "core/google.py",
    "core/http.py",
    "core/mailer.py",
    "core/security.py",
    "core/storage.py",
    "exams/image.py",
    "exams/key_import.py",
    "exams/keys.py",
    "exams/pdf.py",
    "exams/readiness.py",
    "exams/regions.py",
    "exams/schema_v1.py",
    "exams/structure.py",
    "explain/batch.py",
    "explain/llm.py",
    "explain/worker.py",
    "grading/regrade.py",
    "grading/release.py",
    "grading/stats.py",
    "ocr/gemini.py",
    "ocr/paddle.py",
    "ocr/provider.py",
    "ocr/worker.py",
    "routes/admin.py",
    "routes/assignments.py",
    "routes/attempts.py",
    "routes/auth.py",
    "routes/chatbot.py",
    "routes/classes.py",
    "routes/consent.py",
    "routes/invites.py",
    "routes/profile.py",
    "routes/test_files.py",
    "routes/test_import.py",
    "routes/test_keys.py",
    "routes/tests.py",
}
# (new module, old module it still needs), both as paths, e.g. ("delivery/api/routes.py", "core/http.py").
LEGACY_IMPORTS: set[tuple[str, str]] = {
    ("delivery/api/assignments.py", "core/http.py"),
    ("delivery/api/attempts.py", "core/http.py"),
}


def module_name(path: str) -> str:
    return ".".join(["npa_api", *Path(path).with_suffix("").parts]).removesuffix(".__init__")


def imported(path: str, source: str) -> Iterator[str]:
    """Absolute dotted names, also from imports inside functions. Dynamic imports are not seen."""
    name = module_name(path)
    package = name if path.endswith("__init__.py") else name.rpartition(".")[0]
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            parents = package.split(".")[: -(node.level - 1) or None] if node.level else []
            base = [*parents, *filter(None, [node.module])]
            yield from (".".join([*base, alias.name]) for alias in node.names)


def place(name: str) -> tuple[str, str] | None:
    """The (context, layer) of a dotted name, or None when it is not inside one."""
    match name.split("."):
        case ["npa_api", context, layer, *_] if context in CONTEXTS and layer in LAYERS:
            return context, layer
    return None


def violations(
    sources: dict[str, str], legacy: set[str], legacy_imports: set[tuple[str, str]]
) -> list[str]:
    found = [f"{path}: listed as old but gone, remove it from the list" for path in legacy - sources.keys()]
    unused = set(legacy_imports)
    graph: dict[str, set[str]] = {}
    for path, source in sources.items():
        if path in legacy and path.startswith(OLD_NO_TUTORING):
            for name in sorted(set(imported(path, source))):
                if f"{name}.".startswith(("npa_api.explain.", "npa_api.tutoring.")):
                    found.append(f"{path}: imports the AI part ({name})")
        if path in legacy | ENTRY_POINTS or (path.endswith("__init__.py") and not source.strip()):
            continue
        here = place(module_name(path))
        if here is None:
            found.append(f"{path}: outside <context>/<layer>/")
            continue
        context, layer = here
        for name in sorted(set(imported(path, source))):
            library = name.split(".")[0]
            if library != "npa_api":
                if layer == "domain" and library not in sys.stdlib_module_names:
                    found.append(f"{path}: domain imports the library {library}")
                if layer == "application" and library in {"psycopg", "psycopg_pool"}:
                    found.append(f"{path}: application imports the database driver {library}")
                continue
            old = next((p for p in legacy if f"{name}.".startswith(f"{module_name(p)}.")), None)
            if old is not None:
                unused.discard((path, old))
                if (path, old) not in legacy_imports:
                    found.append(f"{path}: imports the old module {old}")
                continue
            there = place(name)
            if there is None:
                found.append(f"{path}: imports {name}, which is not a module inside a layer")
                continue
            if there[1] not in LAYERS[layer]:
                found.append(f"{path}: {layer} imports {there[1]} ({name})")
            if there[0] == "tutoring" and context in NO_TUTORING:
                found.append(f"{path}: {context} imports tutoring ({name})")
            if there[0] != context:
                graph.setdefault(context, set()).add(there[0])
                if context == "shared":
                    found.append(f"{path}: shared imports a context ({name})")
    found += [f"{path}: no longer imports {old}, remove it from the list" for path, old in unused]
    try:
        TopologicalSorter(graph).prepare()
    except CycleError as err:
        found.append(f"import cycle between contexts: {' -> '.join(err.args[1])}")
    return found


def test_the_code_follows_the_import_rules() -> None:
    root = Path(npa_api.__file__).parent
    sources = {p.relative_to(root).as_posix(): p.read_text(encoding="utf-8") for p in root.rglob("*.py")}
    assert "app.py" in sources
    assert violations(sources, LEGACY, LEGACY_IMPORTS) == []


ALLOWED = {
    "shared/domain/errors.py": "import dataclasses",
    "grading/domain/rules.py": "from ...shared.domain.errors import DomainError",
    "delivery/domain/assignment.py": "from datetime import datetime\nfrom . import release",
    "delivery/domain/release.py": "",
    "delivery/application/create.py": "from ..domain import assignment\nfrom ...grading.domain import rules",
    "delivery/infrastructure/postgres.py": "import psycopg\nfrom ..application.create import Assignments",
    "delivery/api/routes.py": "import fastapi\nfrom ..application import create",
    "tutoring/application/explain.py": "from ...grading.domain.rules import canonical",
    "delivery/__init__.py": "",
    "bootstrap.py": "from .delivery.infrastructure import postgres\nfrom .tutoring.application import x",
}


def test_allowed_imports_pass() -> None:
    assert violations(ALLOWED, set(), set()) == []


@pytest.mark.parametrize("library", ["fastapi", "pydantic", "psycopg", "httpx", "starlette.requests"])
def test_domain_may_not_import_a_framework(library: str) -> None:
    found = violations({"grading/domain/rules.py": f"import {library}"}, set(), set())
    assert found == [f"grading/domain/rules.py: domain imports the library {library.split('.')[0]}"]


def test_application_may_not_import_the_database_driver() -> None:
    found = violations({"delivery/application/create.py": "from psycopg.rows import dict_row"}, set(), set())
    assert found == ["delivery/application/create.py: application imports the database driver psycopg"]


@pytest.mark.parametrize(
    ("inner", "outer"),
    [
        ("domain", "application"),
        ("domain", "infrastructure"),
        ("domain", "api"),
        ("application", "infrastructure"),
        ("application", "api"),
        ("infrastructure", "api"),
        ("api", "infrastructure"),
    ],
)
def test_an_inner_layer_may_not_import_an_outer_one(inner: str, outer: str) -> None:
    path = f"delivery/{inner}/a.py"
    own = violations({path: f"from ..{outer} import b"}, set(), set())
    assert own == [f"{path}: {inner} imports {outer} (npa_api.delivery.{outer}.b)"]
    other = violations({path: f"from ...shared.{outer}.b import c"}, set(), set())
    assert other == [f"{path}: {inner} imports {outer} (npa_api.shared.{outer}.b.c)"]


@pytest.mark.parametrize("context", ["grading", "authoring", "delivery", "review"])
@pytest.mark.parametrize(
    "source",
    [
        "from ...tutoring.domain import prompt",
        "from npa_api.tutoring.domain import prompt",
        "import npa_api.tutoring.domain.prompt",
        "def late() -> None:\n    from ...tutoring.domain import prompt",
        "def late() -> None:\n    import npa_api.tutoring.domain.prompt as p",
    ],
)
def test_exam_contexts_may_not_import_tutoring(context: str, source: str) -> None:
    path = f"{context}/domain/a.py"
    assert violations({path: source}, set(), set()) == [
        f"{path}: {context} imports tutoring (npa_api.tutoring.domain.prompt)"
    ]


@pytest.mark.parametrize("path", ["grading/stats.py", "exams/keys.py", "routes/attempts.py"])
@pytest.mark.parametrize(
    ("source", "name"),
    [
        ("from ..explain.batch import canon", "npa_api.explain.batch.canon"),
        ("def late() -> None:\n    from .. import explain", "npa_api.explain"),
        ("import npa_api.tutoring.domain.prompt", "npa_api.tutoring.domain.prompt"),
    ],
)
def test_old_exam_code_may_not_import_the_ai_part(path: str, source: str, name: str) -> None:
    assert violations({path: source}, {path}, set()) == [f"{path}: imports the AI part ({name})"]


@pytest.mark.parametrize(
    "source", ["from npa_api import tutoring", "from ...tutoring import *", "from ... import app"]
)
def test_only_modules_inside_a_layer_can_be_imported(source: str) -> None:
    [found] = violations({"delivery/domain/a.py": source}, set(), set())
    assert "is not a module inside a layer" in found


def test_contexts_may_not_import_each_other_in_a_circle() -> None:
    two = {
        "delivery/domain/a.py": "from ...review.domain import b",
        "review/domain/b.py": "def late() -> None:\n    from npa_api.delivery.domain import a",
    }
    [found] = violations(two, set(), set())
    assert found.startswith("import cycle between contexts: ")
    three = {
        "delivery/domain/a.py": "from ...review.domain import b",
        "review/domain/b.py": "from ...classroom.domain import c",
        "classroom/domain/c.py": "from ...delivery.domain import a",
    }
    [found] = violations(three, set(), set())
    assert found.startswith("import cycle between contexts: ")


def test_shared_may_not_import_a_context() -> None:
    [found] = violations({"shared/domain/a.py": "from ...grading.domain import rules"}, set(), set())
    assert found == "shared/domain/a.py: shared imports a context (npa_api.grading.domain.rules)"


@pytest.mark.parametrize("source", ["from ...core import http", "from npa_api.core.http import Ctx"])
def test_a_new_module_may_import_an_old_one_only_when_listed(source: str) -> None:
    path = "delivery/api/routes.py"
    sources = {path: source, "core/http.py": "import fastapi"}
    assert violations(sources, {"core/http.py"}, set()) == [f"{path}: imports the old module core/http.py"]
    assert violations(sources, {"core/http.py"}, {(path, "core/http.py")}) == []


def test_an_entry_that_no_longer_applies_must_be_removed() -> None:
    assert violations({}, {"core/gone.py"}, set()) == [
        "core/gone.py: listed as old but gone, remove it from the list"
    ]
    sources = {"delivery/api/routes.py": "", "core/http.py": ""}
    assert violations(sources, {"core/http.py"}, {("delivery/api/routes.py", "core/http.py")}) == [
        "delivery/api/routes.py: no longer imports core/http.py, remove it from the list"
    ]


@pytest.mark.parametrize("path", ["routes/new.py", "delivery/new.py", "helpers.py", "delivery/__init__.py"])
def test_new_code_must_sit_inside_a_layer(path: str) -> None:
    assert violations({path: "import json"}, set(), set()) == [f"{path}: outside <context>/<layer>/"]
