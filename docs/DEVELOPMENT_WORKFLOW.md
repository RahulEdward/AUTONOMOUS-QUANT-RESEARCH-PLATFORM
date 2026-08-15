# Development workflow

How a change gets from an idea to `main` without degrading the platform.

---

## 1. Setting up

```bash
git clone <repository> && cd backtest
python -m venv .venv
```

```bash
. .venv/Scripts/activate
```

```bash
python -m pip install -e ".[dev]"
```

```bash
make hooks
```

Verify:

```bash
make validate
```

That runs every module acceptance gate — structure, documentation,
dependencies, configuration, architecture, format, lint, types, tests — and
prints one line per gate.

---

## 2. The daily loop

```bash
git switch -c feature/module-002-ingestion
```

Write the failing test first, then the code, then run the fast gate:

```bash
make check
```

`make check` is format → lint → types → architecture → tests, in that order, so
the cheapest failure is reported first.

Individual gates:

| Command | Gate |
|---|---|
| `make format` | Apply `ruff format` |
| `make lint` | `ruff format --check` and `ruff check` |
| `make types` | `mypy --strict` |
| `make arch` | The architecture contract |
| `make test` | Unit, integration and architecture tiers |
| `make cov` | Tests with the coverage gate |
| `make bench` | The performance tier |

---

## 3. Pre-commit

`make hooks` installs a fast gate that must stay fast enough never to tempt
anyone into `--no-verify`:

* whitespace, line endings, large files, private keys, merge conflicts
* `ruff format` and `ruff check --fix`
* `mypy` over `src/aqrp`
* the architecture contract
* the unit and architecture test tiers

It also refuses direct commits to `main` and `develop`.

If a hook fails, fix the cause. `--no-verify` moves the failure to CI, where it
costs everyone's time instead of yours.

---

## 4. Branching

`main` is always releasable and is protected.

```
feature/<module>-<slug>    new capability
fix/<slug>                 bug fixes
docs/<slug>                documentation only
chore/<slug>               tooling, dependencies, CI
```

One branch per unit of review. A branch changing three unrelated things gets a
review of the least interesting one.

---

## 5. Commits

Conventional Commits — see
[`CODING_STANDARDS.md §13`](CODING_STANDARDS.md). The body explains *why*; the
diff already shows what.

---

## 6. Review

A pull request states what changed, why, and how it was verified. CI must be
green before review, not during it.

A reviewer checks, in this order:

1. **Does it belong where it is?** Layer violations are caught automatically;
   *conceptual* misplacement is not. A statistic living in the engine passes the
   checker and is still wrong.
2. **Are the tests adversarial?** Does anything test the failure paths, not
   only the happy path?
3. **Is the reasoning recorded?** A non-obvious decision needs a comment saying
   why, or an ADR if alternatives were rejected.
4. **Does it keep earlier modules working, unchanged?**
5. **Is the public surface documented** as an operator would need it?

---

## 7. Adding a module

A roadmap module is a unit of delivery, and starting one has a defined shape:

1. **Declare it.** Its packages already exist in `architecture.yaml`; confirm
   the layer assignment still makes sense and update `status` to `in_progress`.
2. **Write the package docstring first.** Scope, planned surface, boundary. If
   that cannot be written clearly, the design is not ready.
3. **Write the port before the implementation** if the module touches the
   outside world. The contract, with its guarantees, comes first.
4. **Build inward-out**: domain types, then application logic against the port,
   then the adapter.
5. **Meet the completion criteria** in `ROADMAP.md`, plus the inherited ones.
6. **Update** `CHANGELOG.md`, `PROJECT_STATUS.md`, `BUILD_LEDGER.md`, and
   `architecture.yaml` (`status: complete`).

### Backward compatibility

A later module may not require changes to an earlier one. If it appears to, one
of two things is true: the design is wrong, or the earlier module has a genuine
defect. The second case is legitimate and requires:

* an entry in `CHANGELOG.md` under the version that changes it;
* a note in `ARCHITECTURE.md` if the structure changed;
* an ADR if alternatives were considered and rejected;
* the earlier module's tests still passing, or a documented migration.

Never silently redesign a completed module.

### Splitting, merging and renumbering

The roadmap's shape is allowed to change. What is not allowed is changing it
quietly.

**Splitting a module or adding a new one needs no ceremony beyond the usual.**
If a module turns out to contain two subjects, or a subject turns out to need a
module of its own, that is the architecture asserting itself and the roadmap
should follow. Update `architecture.yaml`, `ROADMAP.md` and `PROJECT_STATUS.md`,
and say so in `CHANGELOG.md`.

**Merging, removing or renumbering a *completed* module requires an ADR.** Not a
changelog line, not a commit message: a record in [`docs/adr/`](adr/) that states

1. **the reason** — what about the current shape does not work, in terms of a
   failure it causes rather than a preference;
2. **the impact** — every module, package, document and public name affected;
3. **the migration plan** — what a reader of the old numbering does, and what
   happens to anything that referenced it;
4. **backward compatibility** — what still imports, what still runs, and what
   does not.

The asymmetry is deliberate. A module that has been *delivered* has results,
records and documents pointing at it, and its number appears in the build ledger
and in every ADR written since. Adding to the roadmap costs a reader nothing;
rewriting what a delivered module *was* costs them the ability to read anything
written before the change.

**Module count is never a reason on its own.** "Keeping it at thirty" is not an
architectural argument, and a merge performed to preserve a count produces one
package with two unrelated public surfaces and a hidden dependency between them.
Separation of concerns wins; the ordinals follow the dependency graph, which is
why they have moved four times — see
[ADR-0012](adr/0012-renumber-the-roadmap-for-the-session-and-resampling-engines.md).

---

## 8. Dependencies

Adding a runtime dependency is an architectural decision — it becomes a
permanent liability for a platform intended to run for years.

1. Add it to the appropriate `.in` file **with a written justification**.
2. Recompile the locks:

```bash
make deps-compile
```

3. Sync your environment:

```bash
make deps-sync
```

4. Note it in `CHANGELOG.md` if it is a runtime dependency.

Layering is a superset chain: `docs`/`dev` ⊃ `test` ⊃ runtime, so a test
environment is never missing something production has.

---

## 9. Releasing

1. Confirm `main` is green and `make validate` passes.
2. Bump `__version__` in `src/aqrp/__about__.py` per
   [`CODING_STANDARDS.md §11`](CODING_STANDARDS.md).
3. Move `CHANGELOG.md`'s *Unreleased* section under the new version with a date.
4. Update `PROJECT_STATUS.md`.
5. Tag `v<version>` and push. CI builds and publishes the artefacts.

Two guarantees hold across releases because research results outlive code:
stored experiment records stay forward-readable, and completed modules stay
compatible.

---

## 10. Continuous integration

`.github/workflows/ci.yml` runs on every push and pull request:

| Job | What it does |
|---|---|
| `quality` | `ruff format --check`, `ruff check` |
| `types` | `mypy --strict` |
| `architecture` | `scripts/check_architecture.py` |
| `test` | Full suite with the coverage gate |
| `build` | Builds the distribution and verifies its metadata |
| `acceptance` | `scripts/validate_foundation.py` — every gate, one report |

`benchmarks.yml` runs the performance tier on a schedule, where a slow run costs
nothing and timing noise can be averaged.

---

## 11. Troubleshooting

**The architecture check fails after I added a module.** Read the violation: it
names the importing module, its layer, and what it reached for. Either the
import is wrong, or the package is in the wrong layer. Changing
`architecture.yaml` to permit it is occasionally right — and is a decision that
belongs in review, which is exactly why the contract is a file.

**A test passes locally and fails in CI.** Almost always ambient state: an
`AQRP_*` variable, a leftover `var/` directory, or a stale
`config/local.yaml`. The `clean_environment` fixture covers the first; check the
other two.

**`aqrp` is not found.** The console script needs an install. Use
`python -m aqrp` from a source checkout, or `pip install -e .`.

**Configuration behaves unexpectedly.** `aqrp config sources` shows which layers
exist and which contributed; `aqrp config show` shows what the platform actually
believes.
