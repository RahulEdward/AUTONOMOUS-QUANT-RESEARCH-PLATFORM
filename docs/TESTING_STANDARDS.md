# Testing standards

A research platform's tests protect something unusual: not merely that the code
runs, but that the *numbers it produces mean what they claim*. That shapes what
is tested and how.

---

## 1. The four tiers

Selected with pytest markers, declared in `pyproject.toml`. Every test carries
exactly one tier marker.

| Tier | Marker | Runs in | Budget | Rule |
|---|---|---|---|---|
| Unit | `unit` | pre-commit, CI | < 100 ms each | No I/O beyond `tmp_path`, no network, no clock |
| Integration | `integration` | CI | < 2 s each | Several components wired; may touch disk |
| Architecture | `architecture` | pre-commit, CI | < 1 s each | Structural invariants of the codebase |
| Performance | `performance` | `make bench`, scheduled CI | unbounded | Benchmarks and cost budgets |

The default run is `-m "not slow and not performance"`. Performance is excluded
because timing on a shared runner is not a signal.

```bash
python -m pytest -m unit
```

```bash
python -m pytest -m "integration or architecture"
```

```bash
python -m pytest -m performance --benchmark-only
```

### What belongs in each tier

**Unit** — one behaviour of one component, with dependencies injected as plain
objects. If it needs a fixture directory, it is probably an integration test.

**Integration** — the wiring itself: that the composition root produces a
working application, that a CLI command emits the JSON contract it promises,
that an adapter satisfies its port. These catch the failures unit tests
structurally cannot.

**Architecture** — the codebase as data: layering, cycles, package registry,
required documents, dependency-file layering, packaging metadata. They fail the
build for a structural breach exactly as a broken assertion does.

**Performance** — two distinct things. *Benchmarks* record a number for
comparison against a stored baseline and never assert on wall-clock time.
*Budget assertions* assert on algorithmic cost — that series validation is
linear, for instance — which is stable enough across machines to fail on.

---

## 2. Isolation

Three properties, enforced by autouse fixtures in `tests/conftest.py`:

**Hermetic.** No test reads or writes outside its own `tmp_path`.
`clean_environment` strips every `AQRP_*` variable, so a developer with
`AQRP_PROFILE=production` exported gets the same results as CI.

**Isolated.** Logging and log context are global state; `reset_observability`
tears them down around every test. A leaked handler makes an unrelated test fail
later and elsewhere, which is the most expensive kind of failure to diagnose.

**Deterministic.** Time and randomness are injected — `frozen_clock` and
`seed_scope`. A test that reads the wall clock is a test that fails on a leap
second at 3 a.m.

`filterwarnings = ["error"]` turns warnings into failures, so a deprecation is
dealt with when it appears rather than when it becomes a removal.

---

## 3. Naming and structure

Test names state the behaviour asserted, in the language of the domain:

```python
def test_duplicate_timestamps_are_rejected(): ...
def test_slicing_is_half_open_so_consecutive_slices_tile_exactly_once(): ...
def test_failed_start_rolls_back_what_already_started(): ...
```

Not `test_bar_series_1`, not `test_it_works`. A failing test name should tell a
reader what broke without opening the file.

Group with classes named for the unit under test (`TestBarSeries`). Arrange /
act / assert, separated by blank lines. **One behaviour per test** — a test
asserting five things reports only the first failure.

Where a test encodes a non-obvious rule, a comment says *why the rule exists*:

```python
def test_deep_merge_replaces_lists_rather_than_concatenating(self):
    # Concatenation would make it impossible for a profile to *remove* an
    # entry, which is the reason the platform chose replacement.
```

---

## 4. Coverage

**85% branch coverage**, enforced by `fail_under` in `pyproject.toml`.

Coverage is a floor, not a target. It reliably detects untested code and says
nothing about whether the tested code is correct — a suite can reach 100% while
asserting nothing. What is expected instead:

* every error path is exercised, not just the happy path;
* every documented invariant has a test that violates it and expects the error;
* every port guarantee stated in a docstring has a test.

Excluded from measurement (`exclude_also`): `TYPE_CHECKING` blocks, abstract
methods, `Protocol` bodies, `@overload` stubs, `raise NotImplementedError`.

---

## 5. What is worth testing here

Beyond the ordinary, this platform tests things most codebases do not:

**Invariants, adversarially.** A `Bar` whose open lies outside its range, a
series with a duplicate timestamp, an identifier containing `..`. The test
supplies the violation and expects the error.

**Reproducibility.** The same seed and configuration produce the same numbers;
two `SeedScope`s with one root agree; a configuration fingerprint is stable
across loads and independent of absolute paths.

**Absence of look-ahead.** Every component that computes from a series carries a
test proving it cannot read beyond the current bar. This is the one property
whose absence produces results that look excellent and are worthless.

Module 009's streaming resampler was the first: it emits a bar only once the
bucket it belongs to has been passed, and the forming bar is readable but never
returned. Module 011 generalised the check into a *sweep* - every registered
feature is computed over a series and over a truncated prefix of it, and the
overlapping values must agree, so a feature that reads bar `t+1` disagrees at the
truncation point. That sweep is the pattern to copy: it finds the property in a
component nobody thought to test, and its control case - a label, which must
disagree - proves the sweep can fail.

**Structure.** The architecture contract, the document set, the dependency
layering, the packaging metadata.

**Executable documentation.** `tests/unit/test_doctests.py` runs every docstring
example in the package. Modules whose examples need a live project are listed in
`EXCLUDED` with the reason, and a test asserts those exclusions still refer to
real modules.

---

## 6. Fixtures

Shared fixtures live in `tests/conftest.py`; tier-specific ones in the tier's
own `conftest.py`. A fixture used by one module belongs in that module.

Prefer constructing objects directly over loading fixture files: a test that
states the two settings it cares about is clearer than one that reads a YAML
file containing forty.

Never use a network. Never use a real clock. Never depend on test ordering —
`pytest-randomly` is not installed, but any test that would fail under
reordering is already broken.

---

## 7. Adding a test with a change

Every bug fix begins with a test that fails for the reported reason. Every new
public behaviour ships with tests for its success path, its failure paths and
its boundary conditions.

A pull request that changes behaviour without changing tests is asking the
reviewer to take the behaviour on trust.

---

## 8. Running the suite

```bash
make test
```

```bash
python -m pytest -q -m "not performance"
```

```bash
python -m pytest --cov --cov-report=term-missing
```

```bash
python -m pytest tests/unit/test_domain.py::TestBarSeries -v
```

CI runs the full gate — format, lint, types, architecture, tests with coverage
— and the performance tier on a schedule, where a slow run costs nothing.
