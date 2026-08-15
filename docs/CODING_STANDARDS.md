# Coding standards

Everything here is enforced by tooling wherever tooling can enforce it. The
configuration lives in [`pyproject.toml`](../pyproject.toml) — one file, so a
contributor reads one place to learn the whole quality contract.

Rules that cannot be automated are stated with their reason. A rule without a
reason is a rule that will be worked around.

---

## 1. Language and runtime

**Python 3.12**, pinned as `>=3.12,<3.13`.

Why pinned at both ends: 3.12 gives PEP 695 type parameters, `StrEnum`, and the
`assert_never` exhaustiveness pattern the domain relies on. The upper bound is
not conservatism — the pinned numeric stack does not yet support 3.13, and a
research platform whose numeric layer silently changes version is a platform
whose results silently change.

Language features actively used:

| Feature | Where and why |
|---|---|
| PEP 695 `type` aliases and `class C[T]` | Lazily evaluated, so `JSONValue` can be self-referential |
| `StrEnum` | Serialises straight into YAML, JSON and logs with no conversion |
| `match` + `assert_never` | Exhaustiveness over closed enums, checked at build time |
| `contextvars` | Ambient log context that propagates into async tasks and cannot leak upward |
| `Protocol` | Structural typing at the ports boundary, so adapters never import the platform |
| `from __future__ import annotations` | Required in every module (lint-enforced) |

---

## 2. Formatting

`ruff format` — the single formatter. Line length **100**, double quotes,
4-space indent, magic trailing commas respected.

Never hand-format to defeat the formatter. If output reads badly, the code
usually wants restructuring rather than different whitespace.

---

## 3. Linting

`ruff check` with a broad rule set (see `[tool.ruff.lint]`). Rules that matter
most in this codebase:

| Rules | Why they are on |
|---|---|
| `D` (pydocstyle, Google) | Every public callable is documented, or the build fails |
| `ANN` | Every signature is annotated |
| `FIX`, `ERA` | **No `TODO`, no `FIXME`, no commented-out code may be committed** |
| `DTZ` | Naive datetimes are a correctness bug here, not a style issue |
| `S` (bandit) | Security defects fail the build |
| `T20` | No `print` — the platform logs |
| `TID252` | No relative imports; an absolute import names the layer it crosses |
| `PTH` | `pathlib`, never `os.path` |
| `EM`, `TRY` | Exception messages are assigned before raising, so tracebacks stay readable |
| `PGH` | No blanket `# noqa`, no bare `# type: ignore` |

### Suppressions

A suppression must name the rule and give a reason on the same line:

```python
np.random.seed(root)  # noqa: NPY002 - legacy API is the global generator
```

Blanket `# noqa` is rejected by `PGH`. `RUF100` removes suppressions that have
stopped applying, so the set stays honest.

---

## 4. Typing

`mypy --strict` over `src/aqrp`, plus `warn_unreachable`, `redundant-expr` and
`ignore-without-code`. **The package ships `py.typed`**, so downstream projects
and plugin authors type-check against it.

* Annotate everything. `Any` is permitted only in the container, the serialiser
  and the plugin boundary — the three places where the type genuinely is not
  known — and must be deliberate.
* Prefer `Protocol` to inheritance for contracts.
* Use `Result[T, E]` for expected failure and exceptions for exceptional
  failure (see §6).
* `assert_never` for exhaustiveness over closed enums, so adding a member
  fails the build rather than silently falling through.

---

## 5. Naming

| Kind | Convention | Example |
|---|---|---|
| Package / module | `lower_snake_case`, singular | `aqrp.domain.instrument` |
| Class | `PascalCase` | `BarSeries`, `WalkForwardValidator` |
| Function / method | `lower_snake_case`, verb-first | `load_bars`, `derive_seed` |
| Constant | `UPPER_SNAKE_CASE` | `TRADING_DAYS_PER_YEAR` |
| Private | leading underscore | `_resolve_paths` |
| Type variable | `T`, `K`, `V`, or descriptive | `T_co` |
| Boolean | reads as a predicate | `is_intraday`, `cache_enabled` |
| Test | `test_<behaviour_being_asserted>` | `test_duplicate_timestamps_are_rejected` |

Domain vocabulary is fixed and used consistently: *instrument* (never
"ticker"/"asset"), *timeframe* (never "resolution"/"interval"), *bar* (never
"candle"), *run* (one execution), *experiment* (a question and its runs),
*study* (a hypothesis with its search and gates).

---

## 6. Errors

Every deliberately raised error derives from `PlatformError`, which buys a
single `except` at each boundary, structured machine-readable context, and a
stable code.

```python
if not path.is_file():
    message = "required configuration file not found"
    raise ConfigurationError(message, context={"path": str(path)})
```

Rules:

1. **Message assigned before `raise`** (`EM`) — keeps tracebacks readable.
2. **Context is structured**, never interpolated into the message. Research runs
   are analysed after the fact from JSON logs, and grep-able prose is not enough.
3. **Wrap, never swallow.** `raise ... from exc`, or pass `cause=`.
4. **Never catch bare `Exception`** outside a declared boundary (`BLE`). The
   permitted boundaries are the CLI entry point, the event bus and the
   lifecycle manager, each with a comment saying why.
5. **Enrich rather than replace.** `error.with_context(**values)` keeps the
   original type as the error crosses a layer.

### Errors versus results

* **Raise** when the failure invalidates the operation: misconfiguration,
  corrupt data, broken invariant.
* **Return `Result`** when the caller handles failure as part of normal
  operation: per-candidate, per-symbol, per-fold outcomes.

A run producing tens of thousands of expected rejections must not produce tens
of thousands of exceptions.

---

## 7. Logging

Full rules in [`LOGGING.md`](LOGGING.md). The standards that are enforced:

* Obtain loggers through `get_logger(__name__)` — never `logging.getLogger`.
* Structured data goes in `extra=`, never interpolated into the message.
* Never log a secret. Secrets are `SecretStr`, whose `repr` is masked.
* Choose the channel deliberately: application, research, experiment,
  performance, audit.
* Log levels mean something: `DEBUG` for developers, `INFO` for facts an
  operator wants, `WARNING` for degraded-but-continuing, `ERROR` for an
  operation that failed, `CRITICAL` for the platform being unable to continue.

---

## 8. Documentation

Google-style docstrings, enforced by `pydocstyle` through ruff.

Every public callable documents `Args`, `Returns` and `Raises`. Every module
opens with a docstring explaining *what it is for and why it exists* — not a
restatement of its name.

**Docstring examples are tests.** `tests/unit/test_doctests.py` executes every
one, so an example that drifts fails the build. An unexecuted example is worse
than none: it is confidently wrong.

Comments explain *why*, never *what*. If a comment is needed to explain what
code does, rename something.

---

## 9. Testing

Full rules in [`TESTING_STANDARDS.md`](TESTING_STANDARDS.md). In short: four
tiers (`unit`, `integration`, `architecture`, `performance`), 85% branch
coverage as a floor rather than a target, and tests named after the behaviour
they assert.

---

## 10. Dependencies

* Every direct dependency is declared in a `.in` file **with a written
  justification**, and locked in the corresponding `.txt`.
* Upper bounds are mandatory for libraries that gate on major versions.
* Adding a runtime dependency is an architectural decision: it becomes a
  permanent liability for a platform intended to run for years.
* The layers are supersets: `docs` and `dev` ⊃ `test` ⊃ runtime, so a test
  environment is never missing something production has.

---

## 11. Versioning

Semantic Versioning 2.0.0, with a platform-specific reading:

| Bump | Means |
|---|---|
| **Major** | A breaking change to the public API, the plugin contract, or the on-disk experiment record format |
| **Minor** | A completed roadmap module, or new capability that is backward compatible |
| **Patch** | Fixes and internal improvements with no API change |

`0.x` is pre-1.0: minor versions may break, and each break is recorded in
`CHANGELOG.md` with a migration note.

Two additional guarantees, because research results outlive code:

* **Stored experiment records are forward-readable.** A record written by an
  older version must remain readable; a format change requires a migration.
* **Completed modules stay compatible.** A later module may not require changes
  to an earlier one; if it appears to, the design is wrong or the earlier
  module needs a documented, changelogged revision.

---

## 12. Branching

`main` is always releasable and is protected: no direct pushes (enforced by a
pre-commit hook and by branch protection).

```
main
 └── feature/<module>-<slug>     new capability
 └── fix/<slug>                  bug fixes
 └── docs/<slug>                 documentation only
 └── chore/<slug>                tooling, dependencies, CI
```

One branch per unit of review. A branch that changes three unrelated things
gets a review of the least interesting one.

---

## 13. Commit messages

Conventional Commits, because the format is machine-readable and drives the
changelog:

```
<type>(<scope>): <subject>

<body — why, not what>

<footer — breaking changes, issue references>
```

Types: `feat`, `fix`, `docs`, `test`, `refactor`, `perf`, `build`, `ci`,
`chore`.
Scope: the package or module, e.g. `config`, `domain`, `module-002`.

```
feat(config): resolve unmentioned path fields against the project root

A deployment that omitted the `paths` section kept the model's relative
defaults, so output landed relative to the process working directory —
which differs between a shell, a notebook and a scheduler.

Refs: ADR-0003
```

Rules: subject in the imperative, under 72 characters, no trailing period. The
body explains *why*. A breaking change is announced with `BREAKING CHANGE:` in
the footer and requires a changelog entry.

---

## 14. Prohibited

These fail the build:

* `TODO`, `FIXME`, `XXX` in committed code (`FIX`). Track work in the roadmap
  or an issue, not in a comment nobody will read.
* Commented-out code (`ERA`). Version control remembers it.
* Placeholder implementations, `pass`-bodied "later" functions, mock objects
  outside tests.
* `print` in library code (`T20`).
* Naive datetimes (`DTZ`).
* Relative imports (`TID252`).
* Bare `except:` or unjustified `except Exception` (`BLE`).
* Blanket `# noqa` or bare `# type: ignore` (`PGH`).
* Secrets in code, configuration, tests or fixtures.
