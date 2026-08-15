"""Structural tests for the database layer.

Two invariants that documentation cannot enforce and that a reviewer would have
to hold in their head across two thousand lines:

* **No repository interpolates a caller's value into SQL.** The package
  suppresses ruff's ``S608`` at the package level (see ``pyproject.toml``), so
  something has to take responsibility for the property that suppression
  assumes. That is this file.
* **Every repository declares what it owns.** A repository without a table, an
  identifier or a description is one nobody can use correctly.

Both are checked by reading the source, not by running it - a runtime test
would only cover the paths it happened to exercise.
"""

from __future__ import annotations

import ast
import inspect
import re
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from aqrp.database.dialects import quote_identifier
from aqrp.database.repositories import ALL_REPOSITORIES
from aqrp.database.repository import Repository
from aqrp.database.schema import ALL_TABLES
from aqrp.ports.repository import ReadRepository, WriteRepository, required_methods

if TYPE_CHECKING:
    from collections.abc import Iterator

pytestmark = pytest.mark.architecture

#: Names whose value may be interpolated into a statement. Each is either a
#: dialect constant or a function that validates what it returns.
_SAFE_CALLS = frozenset(
    {
        "quote_identifier",
        "parameters",
        "limit_offset",
        "placeholder",
        "column_type",
        "insert",
    }
)

#: Locals that hold an already-validated SQL fragment: a joined list of quoted
#: identifiers, a clause compiled by `Query`, a schema-declared literal. Listed
#: by name so that introducing a new one is a visible edit to this file rather
#: than an inference the test makes on its own.
_SAFE_FRAGMENTS = frozenset(
    {
        "assignments",
        "body",
        "clause",
        "columns",
        "constraint",
        "grouped",
        "limit",
        "names",
        "order",
        "placeholder",
        "targets",
        "unique",
        "where",
    }
)

#: An f-string is treated as SQL when its literal text contains one of these.
#: The same heuristic ruff's S608 uses, applied here so the test judges the
#: statements and not the package's log messages and error text.
_SQL_KEYWORDS = re.compile(
    r"\b(SELECT|INSERT|UPDATE|DELETE|CREATE|DROP|ALTER|FROM|WHERE|VALUES|"
    r"ON CONFLICT|GROUP BY|ORDER BY|SET)\b"
)


def is_sql(node: ast.JoinedStr) -> bool:
    """Return whether an f-string looks like a SQL statement.

    Args:
        node: The f-string node.

    Returns:
        ``True`` when its literal parts contain a SQL keyword.
    """
    literal = "".join(part.value for part in node.values if isinstance(part, ast.Constant))
    return bool(_SQL_KEYWORDS.search(literal.upper()))


def database_sources(root: Path) -> Iterator[Path]:
    """Yield every source file in the database package.

    Args:
        root: The repository root.

    Yields:
        Each ``.py`` file under ``src/aqrp/database``.
    """
    yield from sorted((root / "src" / "aqrp" / "database").rglob("*.py"))


def interpolations(node: ast.JoinedStr) -> list[ast.expr]:
    """Return the expressions interpolated into an f-string.

    Args:
        node: The f-string node.

    Returns:
        One expression per ``{...}`` slot.
    """
    return [part.value for part in node.values if isinstance(part, ast.FormattedValue)]


def is_safe_interpolation(expression: ast.expr) -> bool:  # noqa: PLR0911
    """Return whether an interpolated expression cannot carry caller data.

    Args:
        expression: The interpolated expression.

    Returns:
        ``True`` when it is a validated identifier, a dialect placeholder, a
        literal, or arithmetic on an ``int``.

    The whitelist is deliberately narrow. Anything not on it fails the test,
    which is the correct default for a rule about injection: a new pattern
    should require someone to look at it.
    """
    match expression:
        case ast.Call(func=ast.Name(id=name)) if name in _SAFE_CALLS:
            return True
        case ast.Call(func=ast.Attribute(attr=name)) if name in _SAFE_CALLS:
            return True
        case ast.Attribute(attr=name) if name in _SAFE_CALLS:
            return True
        case ast.Constant():
            return True
        case ast.Call(func=ast.Name(id="int")):
            return True
        # Locals holding an already-validated fragment: a joined list of quoted
        # identifiers, a compiled clause, an int cast. Named so the pattern is
        # visible at the call site rather than inferred.
        case ast.Name(id=name) if name in _SAFE_FRAGMENTS:
            return True
        # `Column.default` is a SQL literal declared in `schema.py`; it never
        # holds caller data, and the schema tests assert every declaration.
        case ast.Attribute(attr="default"):
            return True
        case _:
            return False


class TestNoSqlInjection:
    def test_no_statement_interpolates_an_unvalidated_expression(self, request):
        # The property the package-level S608 suppression assumes. Without this
        # test the suppression would be a promise nobody checks.
        offenders: list[str] = []

        for path in database_sources(request.config.rootpath):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if not isinstance(node, ast.JoinedStr) or not is_sql(node):
                    continue
                offenders.extend(
                    f"{path.name}:{expression.lineno} "
                    f"{ast.dump(expression, annotate_fields=False)[:80]}"
                    for expression in interpolations(node)
                    if not is_safe_interpolation(expression)
                )

        assert offenders == [], "unvalidated f-string interpolation:\n" + "\n".join(offenders)

    def test_identifier_quoting_rejects_anything_unexpected(self):
        from aqrp.core.errors import ValidationError  # noqa: PLC0415

        for hostile in ('a"b', "a;b", "a b", "a-b", "", "table--"):
            with pytest.raises(ValidationError):
                quote_identifier(hostile)

    def test_every_schema_identifier_survives_quoting(self):
        # If a declared name could not be quoted, the schema could not be
        # created - so this is really a check that the charset rule and the
        # naming convention agree.
        for table in ALL_TABLES:
            quote_identifier(table.name)
            for column in table.columns:
                quote_identifier(column.name)
            for index in table.all_indexes():
                quote_identifier(index.name)


class TestRepositoryContract:
    def test_every_repository_declares_a_table_and_identifier(self):
        for repository in ALL_REPOSITORIES:
            assert repository.table is not None, repository.__name__
            assert repository.identifier, repository.__name__
            assert repository.table.has_column(repository.identifier), repository.__name__

    def test_every_repository_is_a_repository(self):
        for repository in ALL_REPOSITORIES:
            assert issubclass(repository, Repository)

    def test_every_repository_implements_describe(self):
        # Abstract on the base class, so this cannot silently regress - but a
        # repository inheriting someone else's description would pass that and
        # fail this.
        descriptions = {
            repository.__name__: repository.describe.__qualname__ for repository in ALL_REPOSITORIES
        }
        for name, qualname in descriptions.items():
            assert qualname.startswith(name), f"{name} does not define its own describe()"

    def test_no_two_repositories_own_the_same_table(self):
        tables = [repository.table.name for repository in ALL_REPOSITORIES]
        assert len(set(tables)) == len(tables)

    def test_the_repository_count_matches_the_declared_scope(self):
        # Module 005 promises seventeen repositories. Asserted so that removing
        # one is a deliberate act with a failing test attached.
        assert len(ALL_REPOSITORIES) == 17

    def test_the_base_repository_satisfies_both_ports(self):
        for protocol in (ReadRepository, WriteRepository):
            for method in required_methods(protocol):
                assert hasattr(Repository, method), f"{protocol.__name__}.{method}"

    def test_every_public_method_is_documented(self):
        for repository in ALL_REPOSITORIES:
            for name, member in inspect.getmembers(repository, inspect.isfunction):
                if name.startswith("_"):
                    continue
                assert member.__doc__, f"{repository.__name__}.{name}"


class TestLayerBoundary:
    def test_the_database_package_imports_nothing_from_the_application_layer(self, request):
        # The architecture checker enforces this from the contract; asserted
        # here too because a database that reaches up into strategies or
        # optimisation is the specific mistake this layering exists to prevent,
        # and the failure message should say so.
        forbidden = re.compile(
            r"from aqrp\.(engine|execution|portfolio|strategies|indicators|features"
            r"|optimization|validation|statistics|ml|research|agents|knowledge|memory"
            r"|experiments|benchmarking|reporting|charting|bootstrap|interfaces)\b"
        )
        for path in database_sources(request.config.rootpath):
            text = path.read_text(encoding="utf-8")
            match = forbidden.search(text)
            assert match is None, f"{path.name} imports upward: {match.group(0)}"

    def test_the_ports_package_imports_nothing_from_the_database(self, request):
        # The inversion point: if ports imported the implementation, the
        # abstraction would be decorative.
        path = request.config.rootpath / "src" / "aqrp" / "ports" / "repository.py"
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        # Imports, not prose: the module docstring names the concrete
        # repository to explain what the port is for, and a text search would
        # flag that as a violation.
        imported = {
            node.module
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module
        }
        imported |= {
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
        }
        assert not any(name.startswith("aqrp.database") for name in imported)
