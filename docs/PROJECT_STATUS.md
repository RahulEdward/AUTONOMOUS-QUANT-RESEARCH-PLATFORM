# Project status

Current state of the platform. Updated at the close of every module and whenever
a gate result changes.

* **Version:** 0.8.0 (Modules 014-031 unreleased)
* **As of:** 2026-08-26
* **Complete:** Modules 001–031
* **Next module:** 032 — REST API & Dashboard Backend (not started)
* **Roadmap:** the planned tail was renumbered 019–035 by
  [ADR-0026](adr/0026-data-validation-is-module-018.md), which inserted data
  validation at 018 and moved the planned robustness module onto the
  `robustness` package; ordinals 022 and 023 were then swapped by
  [ADR-0030](adr/0030-experiment-tracking-is-module-022.md), which moved
  experiment tracking ahead of the machine-learning layer; and ordinals 023 and
  024 were swapped by
  [ADR-0032](adr/0032-research-orchestration-is-module-023.md), which moved
  research orchestration ahead of it in turn and dropped orchestration's declared
  dependency on `ml`. Every module moved was `planned`; no completed module has
  ever been renumbered, merged or removed. Module 024's own declared dependencies
  were corrected from `[11, 20]` to `[17, 18]` by
  [ADR-0034](adr/0034-modelling-computes-and-does-not-search.md), which also denied
  it the evaluation layers beneath it. Module 025's ordinals and dependencies were
  left untouched by
  [ADR-0035](adr/0035-knowledge-is-stored-and-not-concluded.md), which records that
  its declared dependency on Modules 022 and 023 is realised through identifiers
  rather than imports — the same shape Module 022's own boundary already has.
  Module 026's ordinals and dependencies were likewise left untouched by
  [ADR-0036](adr/0036-memory-remembers-and-does-not-decide.md), which renames it
  from "Long-Term Memory" to "Memory Engine", withdraws its planned
  relevance-ranking and automatic-summarisation criteria as capabilities the
  module contract forbids, and records that its dependency on Module 025 **is** a
  real import edge — the first between two application packages — confined to a
  single module. Module 026 was then **extended in place** on 2026-08-24 by
  [ADR-0037](adr/0037-the-memory-engine-vocabulary-is-extended-not-replaced.md),
  against a revised memory-engine contract that arrived headed "Module 027". It was
  not renumbered: Module 027 is Autonomous Research Agents, and the revision itself
  forbids the memory engine an agent loop. The extension adds five memory types, five
  relationship roles plus one alias, a rejection vocabulary, two identity registers,
  three contract value objects and two structured records; it changes no existing
  identifier, removes no name and relaxes no refusal. **Module 025 was then extended
  in place** on 2026-08-24 by
  [ADR-0039](adr/0039-the-knowledge-base-gains-a-claim-model.md), against a revised
  knowledge-engine contract that arrived headed "Module 028". It was not renumbered:
  Module 028 is Reporting & Charting, Module 026 imports `aqrp.knowledge` by name and
  Module 027 cites it, and the revision's own clauses forbid duplicating the
  primitives a second knowledge package would duplicate. The extension adds a
  structured claim and a six-state claim lifecycle, an evidence stance on its own
  identity register, counter-evidence as a type, three kinds of temporal validity,
  five statement shapes, three relation kinds, a **categorical** assurance label in
  place of an ordered confidence, an eleven-defect quality report that repairs
  nothing, and nine named lookups; it changes no existing identifier, removes no name
  and relaxes no refusal. Module 028 was **not** affected: it is Reporting & Charting,
  and it was built separately and on its own terms — see below. **The planned tail
  was renumbered again** on 2026-08-25 by
  [ADR-0041](adr/0041-measurement-observes-and-does-not-steer.md): Monitoring &
  Benchmarking is delivered as Module 029 because the contract asked for it under that
  ordinal and the completed set must be a contiguous prefix, so REST API moves to 030,
  the export half of the old Monitoring & Telemetry survives as a new Module 031, and
  Modules 032–034 keep their numbers. No completed module moved, and nothing planned was
  dropped. The precedent is [ADR-0026](adr/0026-data-validation-is-module-018.md).
  **And once more** on 2026-08-26 by
  [ADR-0042](adr/0042-the-connector-transports-and-does-not-decide.md), which inserted
  **MT5 Integration & Market Connectivity at 030** because the completed set must stay a
  contiguous prefix: REST API moves to 031, Telemetry Export to 032, the MetaTrader 5
  Expert Advisor Export to 033, the SDK to 034, Deployment to 035 and the deferred
  time-series store to 036. The `mt5` package moves with the *connectivity* module and
  the EA generator now extends it rather than owning it — generating a strategy's code
  and holding the connection that trades it are two jobs. Again every module moved was
  `planned`; no completed module has ever been renumbered, merged or removed.
  **And a fifth time** on 2026-08-26 by
  [ADR-0043](adr/0043-the-sdk-exposes-and-does-not-implement.md), which brought the
  **SDK forward to 031** for the same contiguous-prefix reason. The old Module 034,
  *Public SDK & Plugin Ecosystem*, owned two packages answering two questions and is
  **split**: the SDK half becomes Module 031 with `sdk`, and the plugin half stays in
  the tail as Module 035 with `extensions`, now depending on 031. REST API moves to
  032, Telemetry Export to 033, the EA export to 034, Deployment to 036 and the
  time-series store to 037. Every module moved was `planned`.

---

## Gate results

All verified on the current tree.

| Gate | Command | Result |
|---|---|---|
| Format | `ruff format --check .` | clean |
| Lint | `ruff check .` | All checks passed |
| Types | `mypy` (strict) | No issues in 340 source files |
| Architecture | `python scripts/check_architecture.py` | 340 modules, 1,664 internal imports, **0 violations** (layer, boundary, cycle, package) |
| Tests | `pytest -m "not performance"` | **4725 passed**, 5 skipped, 153 deselected |
| Tests (performance tier) | `pytest -m performance` | **153 collected**, including Module 016's fourteen; all pass, the five-million-bar one at 238 s |
| Coverage | branch, gate 85% | **90.62%** overall for Modules 001–016; **93.06%** for `strategies`, **99.54%** for `execution`, **92.79%** for `portfolio`, **92.27%** for `engine`, **99.45%** for `indicators`. `datasets` is not yet covered — Module 017 shipped as a build-only phase and its suite is deferred to the platform-wide validation pass |
| Configuration | all five profiles | Resolve, validate, and fingerprint distinctly |
| Docstring examples | `tests/unit/test_doctests.py` | Every example executes and matches |

### Module 018 gate results

Verified on the current tree after Module 018 closed.

| Gate | Command | Result |
|---|---|---|
| Format | `ruff format --check src/aqrp/validation` | clean |
| Lint | `ruff check src/aqrp/validation` | All checks passed |
| Types | `mypy --strict src/aqrp/validation src/aqrp/robustness` | No issues in 29 source files |
| Architecture | `python scripts/check_architecture.py` | 369 modules, 1,840 internal imports, **0 violations** |
| Architecture tests | `pytest tests/architecture` | **259 passed** |
| Rules registered | `len(default_registry())` | **77**, no identifier collision |
| Determinism | two runs, one dataset build, one configuration | identical report identity and fingerprint |
| Tests | *none* | Module 018 shipped as a **build-only** phase; its four tiers are deferred to the platform-wide validation pass. See the build ledger's Module 018 entry, §8 |

### Module 019 gate results

Verified on the current tree after Module 019 closed.

| Gate | Command | Result |
|---|---|---|
| Format | `ruff format --check src/aqrp/statistics` | clean |
| Lint | `ruff check src/aqrp/statistics src/aqrp/interfaces/cli` | All checks passed |
| Types | `mypy --strict src/aqrp/statistics` | No issues in 35 source files |
| Architecture | `python scripts/check_architecture.py` | 404 modules, 2,049 internal imports, **0 violations** |
| Architecture tests | `pytest tests/architecture` | **259 passed** |
| Metrics registered | `len(default_registry())` | **137**, no identifier collision, every namespace declared |
| Docstring examples | `pytest tests/unit/test_doctests.py -k statistics` | **34 passed** |
| Determinism | two runs, one backtest result, one configuration | identical result identity and fingerprint, hot and cold |
| Tests | *none* | Module 019 shipped as a **build-only** phase; its four tiers are deferred to the platform-wide validation pass. See the build ledger's Module 019 entry, §8 |

One pre-existing performance assertion fails on this workstation and is
unrelated to Module 018:
`tests/performance/test_strategy_benchmarks.py::TestDecisionThroughput::test_a_rule_reading_two_indicators`
measures 7,166 decisions/s against a 10,000/s floor. It exercises Module 016,
which cannot import `validation` at all — the boundary forbids it — and the
figure is a raw-speed measurement of the machine.

### Module 020 gate results

Verified on the current tree after Module 020 closed.

| Gate | Command | Result |
|---|---|---|
| Format | `ruff format --check src/aqrp/robustness src/aqrp/interfaces/cli` | 44 files already formatted |
| Lint | `ruff check src/aqrp/robustness src/aqrp/interfaces/cli` | All checks passed |
| Types | `mypy --strict src/aqrp/robustness src/aqrp/interfaces/cli/commands/robustness.py` | No issues in 27 source files |
| Architecture | `python scripts/check_architecture.py` | 430 modules, 2,232 internal imports, **0 violations** |
| Architecture tests | `pytest tests/architecture` | **259 passed** (the completed-module prefix assertion extended to `[1..20]`) |
| Checks registered | `len(default_registry())` | **21**, no identifier collision, spanning all 15 families and 11 perturbation kinds |
| Docstring examples | `pytest tests/unit/test_doctests.py -k robustness` | **25 passed** |
| Determinism | two analyses, one baseline, one configuration, hot and cold contexts | identical `result_id` and `fingerprint()` |
| Regression | `pytest -m "not performance"` | **4811 passed**, 5 skipped, 153 deselected — no pre-existing test changed behaviour |
| Tests | *none* | Module 020 shipped as a **build-only** phase; its four tiers are deferred to the platform-wide validation pass. See the build ledger's Module 020 entry, §8 |

### Module 021 gate results

Verified on the current tree after Module 021 closed.

| Gate | Command | Result |
|---|---|---|
| Format | `ruff format --check src/aqrp/optimization src/aqrp/interfaces/cli` | 43 files already formatted |
| Lint | `ruff check src/aqrp/optimization src/aqrp/interfaces/cli` | All checks passed |
| Types | `mypy --strict src/aqrp/optimization src/aqrp/interfaces/cli/commands/optimization.py` | No issues in 25 source files |
| Architecture | `python scripts/check_architecture.py` | 454 modules, 2,396 internal imports, **0 violations** |
| Architecture tests | `pytest tests/architecture` | **259 passed** (the completed-module prefix assertion extended to `[1..21]`) |
| Searchers registered | `default_registry().ids()` | **2** — `grid` (enumerative) and `random` (stochastic), each with its definition and its limitations |
| Objectives available | `OptimizationEngine().available_objectives()` | **137** Module 019 metrics, none of whose `direction` field is read |
| Docstring examples | `pytest tests/unit/test_doctests.py -k optimization` | **23 passed** (49 examples) |
| Determinism | two runs, one specification, one context | identical `result_id`, identical `fingerprint()`, identical selection |
| Parallelism | the same run at width 1 and width 4 | identical candidate order and identical selection |
| Caching | two identical runs sharing one cache | 36 hits, 36 stores; the cached run's fingerprint identical to the run that filled it |
| Regression | `pytest -m "not performance"` | **4834 passed**, 5 skipped, 153 deselected — no pre-existing test changed behaviour |
| Tests | *none* | Module 021 shipped as a **build-only** phase; its four tiers are deferred to the platform-wide validation pass. See the build ledger's Module 021 entry, §8 |

### Module 026 gate results

Verified on the current tree after Module 026 closed.

| Gate | Command | Result |
|---|---|---|
| Format | `ruff format --check .` | all files already formatted |
| Lint | `ruff check .` | All checks passed |
| Types | `mypy` (strict) | No issues in **573** source files |
| Architecture | `python scripts/check_architecture.py` | **573** modules, **3,164** internal imports, **0 violations** |
| Architecture tests | `pytest tests/architecture` | **259 passed** (the completed-module prefix assertion extended to `[1..26]` — the only pre-existing test changed) |
| Boundary | the fourteenth boundary, `memory-remembers-and-does-not-decide` | declared, cites [ADR-0036](adr/0036-memory-remembers-and-does-not-decide.md), **0 violations**; `aqrp.memory` imports **exactly one application package** — `aqrp.knowledge`, confined to `aqrp.memory.knowledge_link` |
| Decision guard | `verify_no_inference_surface()` | **1,833 public names inspected** against 49 forbidden fragments, 0 claiming a forbidden capability; the guard is proven to fail on `rank_by_relevance`, `embed_memory`, `semantic_search`, `resolve_conflict`, `auto_classify_memory`, `select_best_memory`, `truth_score`, `most_useful_memory`, `what_to_remember` and `forget_stale_memories` |
| Docstring examples | `pytest --doctest-modules src/aqrp/memory` | **174 passed** |
| Determinism | the same recording built twice, 10 ms apart | identical `item_id` and `version_id`; `created_at` differs and reaches no digest |
| Grounding | `OBSERVED` claimed with no author or no source | refused with `GroundingError`; `reground` produces revision *n+1* with an **identical content fingerprint** |
| Retention | the same sweep replayed against the same `RetentionState` | identical expired set; the expired original remains readable and unchanged |
| Eviction | two working sets given the same memories in the same order | identical eviction order, tie-breaks included |
| Round trip | `from_dict(x.to_dict())` over every record type | equal in every case; `export_memory` byte-stable across repeats; an unknown document key is refused |
| Snapshot | capture → restore → re-capture | identical `fingerprint` and `snapshot_id`; a hand-edited digest is refused |
| Persistence | `FilesystemMemoryStore` reopened on the same directory | versions, episodes, ledger position and state fingerprint all identical |
| Index vs scan | the same query with and without the index | identical version list **in identical order** |
| Manual smoke check | 169 assertions across 21 groups | **169/169 passed** — see the build ledger's Module 026 entry |

### Module 027 gate results

Verified on the current tree after Module 027 closed.

| Gate | Command | Result |
|---|---|---|
| Format | `ruff format --check .` | clean |
| Lint | `ruff check .` | All checks passed |
| Types | `mypy --strict src/aqrp/agents` | No issues in **13** source files |
| Architecture | `python scripts/check_architecture.py` | **586** modules, **3,237** internal imports, **0 violations** |
| Architecture tests | `pytest tests/architecture` | **259 passed** (the completed-module prefix assertion extended to `[1..27]` — the only pre-existing test changed) |
| Boundary | the fifteenth, `an-agent-proposes-and-cannot-lower-the-bar` | declared, cites [ADR-0038](adr/0038-an-agent-proposes-and-cannot-lower-the-bar.md), **0 violations**; `aqrp.agents` imports **exactly three** application packages — `research`, `knowledge`, `memory` |
| Decision guard | `verify_no_inference_surface()` | **293 public names** inspected against **45** forbidden fragments, 0 claiming a forbidden capability; proven to fail on `rank_hypotheses`, `best_hypothesis`, `optimal_plan`, `profitable_strategy`, `winner`, `recommend_next`, `llm_propose`, `embedding_lookup`, `relax_charter`, `skip_validation_gate` and `weaken_bar` |
| Docstring examples | `pytest --doctest-modules src/aqrp/agents` | **43 passed**, including a full end-to-end agent loop |
| Determinism | two agents, same charter, same space, same runner | identical `as-` session identifier and identical **proposal and action ledger fingerprints** |
| Charter immutability | `strengthened()` asked to weaken a requirement, then a criterion | `BarLoweredError` both times; the original charter unchanged and its `ac-` identifier stable |
| Door 1 | a template asking for less than the charter | **zero submissions**, three `REFUSED` actions, three `BLOCKED` proposals, and a trial count that still reads three |
| Door 2 | a conclusion reporting fewer trials than proposed | `HiddenSearchError`; discards counted at full weight |
| Door 3 | a charter permitting two proposals | stopped at two and recorded `PROPOSALS_EXHAUSTED` as **`EXHAUSTED`, not `FAILED`** |
| Door 4 | an interpretation against a hypothesis whose metric moved | `HypothesisError` |
| Door 5 | an agent claiming `OBSERVED`, and writing knowledge under a memory-only charter | `ForbiddenCapabilityError` both times |
| Door 6 | `abandon_cycle` from each phase | accepted from `PROPOSE` and `DESIGN`; **refused from `RUN` and `INTERPRET`**, and refused without a reason |
| Smoke checks | 95 assertions across two scripts | **95/95 passed** — see the build ledger's Module 027 entry, §7 |
| Tests | *none* | Module 027 shipped as a **build-only** phase; its tiers are deferred to the platform-wide validation pass. **Build verification is not equivalent to full behavioural proof** |

### Module 026 extension gate results

Verified on the current tree after the ADR-0037 extension closed on 2026-08-24.

| Gate | Command | Result |
|---|---|---|
| Format | `ruff format --check .` | **720 files** already formatted |
| Lint | `ruff check .` | All checks passed |
| Types | `mypy` (strict) | No issues in **574** source files |
| Architecture | `python scripts/check_architecture.py` | **574** modules, **3,170** internal imports, **0 violations** |
| Architecture tests | `pytest tests/architecture` | **259 passed**, unchanged — the boundary needed no edit, because `aqrp.memory.relations` imports nothing outside the package |
| Boundary | `memory-remembers-and-does-not-decide` | unchanged and still **0 violations**; `aqrp.memory` still imports **exactly one** application package, still from `knowledge_link` alone |
| Decision guard | `verify_no_inference_surface()` | **1,981 public names** inspected against **53** forbidden fragments, 0 claiming a forbidden capability; the four fragments added by rev. §29 are proven to fail on `best_strategy`, `best_model`, `profitable`, `optimal_config`, `winner` and `recommended` |
| Docstring examples | `pytest --doctest-modules src/aqrp/memory` | **187 passed** (up from 174) |
| Doctests + architecture | `pytest tests/unit/test_doctests.py tests/architecture` | **773 passed** |
| Tests | `pytest -m "not performance"` | **4,953 passed**, 5 skipped, 153 deselected — **no existing test modified** |
| Identity stability | the full suite over unchanged `MEMORY_ENGINE_VERSION` / `MEMORY_SCHEMA_VERSION` | passes unmodified, which is the evidence that adding enum members, registers and defaulted fields altered no existing identifier |
| Link identity | a symmetric role recorded from both directions | one `mn-` identifier; a directional role recorded both ways gives two |
| Relationship refusals | self-relation, incompatible pair, three-node cycle | each raises `MemoryRelationError`; **nothing is dropped, reordered or repaired**, and the cycle diagnostic is deterministic |
| Record refusals | `resolved` with no resolution reference, negative `recurrence_count`, blank rejection reason, blank experience outcome | each refused at construction |
| Contract surface | the seventeen names rev. §4 requires | all present; the eleven memory types rev. §4 requires all present |
| Tests (dedicated) | *none* | **Module 026's dedicated tests remain deferred**, as rev. §27 instructs. Build verification is not equivalent to full behavioural proof |
| Regression | `pytest -m "not performance"` | **4952 passed**, 5 skipped, 153 deselected — no pre-existing test changed behaviour |
| Tests | *none* | Module 026 shipped as a **build-only** phase; its tiers are deferred to the platform-wide validation pass |

### Module 031 gate results

Verified on the current tree after Module 031 closed on 2026-08-26.

| Gate | Command | Result |
|---|---|---|
| Format | `ruff format --check .` | clean |
| Lint | `ruff check .` | All checks passed |
| Types | `mypy --strict src/aqrp/sdk` | No issues in **19** source files |
| Architecture | `python scripts/check_architecture.py` | **676** modules, **3,720** internal imports, **0 violations** |
| Architecture tests | `pytest tests/architecture` | **259 passed**; the completed-module prefix assertion extended to `[1..31]` — the only pre-existing test changed |
| Boundary | the twenty-first, `the-sdk-exposes-and-does-not-implement` | declared, citing [ADR-0043](adr/0043-the-sdk-exposes-and-does-not-implement.md), **0 violations**. The only boundary that cannot work by restricting reach: `sdk` is permitted every module beneath it, and is denied `interfaces` (the CLI is a consumer of the same services, not a dependency) and `extensions` |
| Later modules | `forbid_later_modules: true` | Modules 032+ own `extensions`, `infrastructure` and `timeseries`; none is imported, and none may be **named** as a delegation target either |
| Import scan | source scan over all 19 files | every `aqrp.*` import is a completed-module package; no `aqrp.interfaces`, no `aqrp.extensions`, no `aqrp.timeseries` |
| Delegation guard | `verify_delegation()` | **18 service→module edges** verified; every service declares a real, importable target inside Modules 001–030. Proven to fail on a service declaring none, and on one naming `aqrp.extensions` **as a string** |
| Computation guard | `verify_no_computation_surface()` | **19 files** read; no `numpy`, `pandas`, `scipy`, `sklearn`, `torch`, `statistics`, `random`, `threading`, `asyncio`, `multiprocessing` or `concurrent.futures`; no `while True`, `time.sleep`, `lru_cache`, `atexit` or retry construct. Proven to fail on each, and proven **not** to trip on docstring prose discussing them |
| Global-state guard | `verify_no_global_state()` | **19 modules** walked; no module-level client, session or mutable container. No `get_session`, `get_client`, `default_client` or module-level `connect` exists |
| Error mapping | 9 platform exception types | each maps to its stable code and **keeps its origin** — type, module, message and platform context on `cause`, chained. An `SDKError` is not double-wrapped |
| Failure handling | every service method | no path converts a failure into a successful response; a `Response` is constructible only from completed work |
| Identity determinism | the same call twice, keys reordered | **identical `sk-`**; different arguments give a different one; **stable across processes** (verified in a subprocess); no clock, pid or hostname in any digest |
| Provenance | an artefact with and without an identity | the module's own identity carried **verbatim**; an artefact publishing none gets an **empty** identity, never a minted one |
| Distinguishable states | `ok`, `partial`, `unavailable`, `skipped`, `failed` | all five preserved; only `ok` reports `is_ok` |
| Versioning | three numbers | `api` 1.0, `sdk` 1.0.0, `platform` 0.8.0 — distinct fields. An unserved API version is refused **at construction**; a `minimum_sdk` below the build is refused |
| Deprecation | `@deprecated` | annotates and changes nothing; a `removed_in` that is not a later **major** is refused; a deprecation with no replacement is refused. **Zero deprecations declared in API 1.0** |
| Capability discovery | import-based | all 16 service capabilities available; `MT5` available **without** the vendor wheel; `MT5_TERMINAL` reported separately; every absence states a reason |
| Restricted clients | a client granted only `statistics` | gets exactly that; every withheld capability states why. Requesting an unavailable capability is a **configuration error at construction** |
| MT5 surface | 12 transport operations | every one refuses with no connection; `connect` without the vendor wheel raises `SDKCapabilityError` naming `mt5_terminal`; a replayed transport connects with **no terminal at all**; an action/method mismatch is **refused, not corrected** |
| Credentials | `ConnectionConfig` | no password field; nothing in the package reads an environment variable for one |
| Real delegation | `StatisticsService.available_metrics()` | returns a `Response` carrying Module 019's own engine version, the `sk-` request identity and the platform version |
| Docstring examples | `pytest --doctest-modules src/aqrp/sdk` | **39 passed** |
| Documentation | every public service and operation | all 16 classes and every public operation carry a docstring; `docs/SDK.md` documents each of the sixteen by name |
| Manual smoke check | 186 assertions across 11 groups | **186/186 passed** — see the build ledger's Module 031 entry |
| Regression | `pytest -m "not performance and not slow"` | **5,054 passed**, 5 skipped, 153 deselected — the only pre-existing test changed is the contract's completed-module range |
| Tests (dedicated) | *none* | Module 031 shipped as a **build-only** phase, as its contract instructs. **Build verification is not equivalent to full behavioural proof**, and no service method has been exercised against a live platform run — see [SDK.md](SDK.md) §14 |

### Module 030 gate results

Verified on the current tree after Module 030 closed on 2026-08-26.

| Gate | Command | Result |
|---|---|---|
| Format | `ruff format --check .` | clean |
| Lint | `ruff check .` | All checks passed |
| Types | `mypy --strict src/aqrp/mt5` | No issues in **19** source files |
| Architecture | `python scripts/check_architecture.py` | **658** modules, **3,609** internal imports, **0 violations** |
| Architecture tests | `pytest tests/architecture` | **259 passed**; the completed-module prefix assertion extended to `[1..30]` — the only pre-existing test changed |
| Boundary | the twentieth, `mt5-connects-and-does-not-decide` | declared, citing [ADR-0042](adr/0042-the-connector-transports-and-does-not-decide.md), **0 violations**. `aqrp.mt5` statically imports **`aqrp.core`, `aqrp.utils`, `aqrp.domain` and itself, and nothing else** — verified by an AST-free source scan over all 19 files |
| Later modules | `forbid_later_modules: true` | Modules 031+ own `sdk`, `extensions`, `infrastructure` and `timeseries`; none is imported |
| Import isolation | a clean subprocess running `import aqrp.mt5` | **`MetaTrader5` absent from `sys.modules`**; no decision package (`engine`, `strategies`, `optimization`, `research`, `agents`, `ml`, `knowledge`, `memory`, `experiments`, `portfolio`, `validation`, `robustness`, `datasets`, `statistics`, `reporting`, `charting`) loaded |
| Optional dependency | `load_metatrader5()` with the package blocked | raises `MT5PackageUnavailableError`; the wheel **is** installed on this machine, so the absent path was exercised by blocking the import rather than by relying on the environment |
| Decision guard | `verify_no_decision_surface()` | **1,571 public names** inspected against **41** forbidden fragments, 0 claiming a forbidden capability; proven to fail on `size_position_from_equity`, `generate_signal`, `optimise_entry` and `compute_trailing_stop`. The first of those **found a real gap during the smoke run** and three `size_*` fragments were added |
| Execution guard | `check_execution_is_not_invented()` | wired into every `ExecutionReceipt`; a rejection carrying an execution, a `FILLED` with a shortfall, and an `UNKNOWN` carrying figures are each refused |
| Data guard | `check_data_is_not_fabricated()` | wired into every batch; a `TIMEOUT` batch carrying bars is refused |
| Value guard | `check_value_is_not_invented()` | wired into every account reading; observed-with-no-number and unavailable-with-a-number are each refused |
| Identity guard | `check_identity_matches()` | a response echoing another connection's identity raises `MT5IdentityMismatchError` at `open()` |
| No retry, no sleep, no thread | source scan over all 19 files | no `retry`/`retries`/`backoff` identifier, no `time.sleep`, no `asyncio.sleep`, no `threading`, no `while True` |
| Broker time | `MT5TimeBase` at +180 minutes | raw integer preserved on every bar; `server_time` keeps the **+03:00** offset rather than being rewritten to UTC; an undeclared offset serialises as `"unknown"`, never `0` |
| Request determinism | the same request built twice, keys in a different order, an hour apart | **identical `mq-`**; a different `idempotency_key` gives a different one — which is what makes a duplicate submission detectable |
| Batch identity | a batch and the same bars reversed | **different `mb-`** — delivery order is part of the evidence |
| Partial fills | retcode `10009` with 0.4 of 1.0 dealt | classified **`PARTIALLY_FILLED`**, not `FILLED`; requested 1.0 and executed 0.4 on separate fields; `unfilled_volume` 0.6; slippage derivable from requested vs executed price |
| Timeouts | an order send that timed out | **`UNKNOWN`**; no executed price or volume on the record; attaching one is refused |
| Rejections | retcode `10019` | not executed, no executed volume, broker retcode preserved, classified `INSUFFICIENT_FUNDS`; retcode `99999` classified `OTHER` and kept verbatim |
| Ticket distinctness | a deal naming an order and a position | `(999001, 777001, 555001)` on three separately named fields; an unknown order-type code is **refused**, not defaulted to `BUY` |
| Absences | a flat account, an unreported equity, an unset stop-loss | `MarginLevel` **`UNDEFINED`** not `0`; equity `UNAVAILABLE` with a reason not `0.0`; `stop_loss` **`None`** not `0.0` |
| Failure vs empty | an uncovered replay window | status not OK, **0 rows**, a stated reason — never an empty success a caller would read as a quiet market |
| Capabilities | an undeclared tick-history call | `MT5CapabilityError`, not an empty array |
| Credentials | `MT5ConnectionConfig` with a password | absent from `to_dict`, absent from `repr`, `str` is `<redacted>`, and **not an input to the `mc-` identity** — two configs differing only in credential are the same session |
| Docstring examples | `pytest --doctest-modules src/aqrp/mt5` | **48 passed** |
| Manual smoke check | 116 assertions across 10 groups | **116/116 passed** — see the build ledger's Module 030 entry |
| Regression | `pytest -m "not performance and not slow"` | **5,037 passed**, 5 skipped, 153 deselected — the only pre-existing test changed is the contract's completed-module range |
| Tests (dedicated) | *none* | Module 030 shipped as a **build-only** phase, as its contract instructs; its tiers are deferred to the platform-wide validation pass. **Build verification is not equivalent to full behavioural proof**, and `MetaTrader5Transport` has not been exercised against a running terminal — see [MT5.md](MT5.md) §9 |

### Module 029 gate results

Verified on the current tree after Module 029 closed on 2026-08-25.

| Gate | Command | Result |
|---|---|---|
| Format | `ruff format --check .` | **792 files** already formatted |
| Lint | `ruff check .` | All checks passed |
| Types | `mypy` (strict) | No issues in **640** source files |
| Architecture | `python scripts/check_architecture.py` | **640** modules, **3,515** internal imports, **0 violations** |
| Architecture tests | `pytest tests/architecture` | **259 passed**; the completed-module prefix assertion extended to `[1..29]` — the only pre-existing test changed |
| Boundaries | the eighteenth and nineteenth, `monitoring-observes-and-does-not-act` and `benchmarking-measures-and-does-not-choose` | both declared, both citing [ADR-0041](adr/0041-measurement-observes-and-does-not-steer.md), **0 violations**. `aqrp.monitoring` imports **no application package at all**; `aqrp.benchmarking` imports **exactly one**, `statistics`, confined to one file. The two halves are in different layers and cannot import each other in either direction |
| Layer separation | AST walk over both packages | `benchmarking` imports no `aqrp.monitoring` module and `monitoring` imports no `aqrp.benchmarking` module; **neither imports `socket`, `platform` or `os`**, and neither references `gethostname`, `getpid`, `environ`, `uname` or `getenv` |
| Action guard | `verify_no_action_surface()` | **451 public names** inspected against **32** forbidden fragments, 0 claiming a forbidden capability; proven to fail on `restart_worker`, `autoscale_pool`, `alert_on_latency`, `infer_health_state`, `rank_workers` and `smooth_series` |
| Selection guard | `verify_no_selection_surface()` | **599 public names** inspected against **25** forbidden fragments, 0 claiming a forbidden capability; proven to fail on `fastest_run`, `rank_runs`, `generate_workload`, `tune_thresholds`, `select_best_config`, `extrapolate_scaling` and `leaderboard` |
| Tolerance guard | `check_tolerance_is_declared()` | a declared tolerance passes; sources describing themselves as *tuned from observed variance*, *auto-derived* and *learned from history* are each refused |
| Health guard | `check_health_is_reported_not_computed()` | **4 states**, every one reportable by a component; a member only a threshold could produce would fail |
| Metric guard | `check_metrics_declare_their_environment_sensitivity()` | **13 metrics**, each declaring its unit, regression direction and environment sensitivity |
| Value guards | `check_observation_is_not_invented()`, `check_measurement_is_not_invented()` | wired into every `MonitorMetric` and every `BenchmarkMeasurement`, including `from_dict` — a reading on an absence, an absence with no reason, and a present value carrying nothing are each refused |
| Docstring examples | `pytest --doctest-modules src/aqrp/monitoring src/aqrp/benchmarking` | **82 passed** |
| Manual smoke check | 156 assertions across 14 groups | **156/156 passed** — see the build ledger's Module 029 entry |
| Declared identity | the same workload and configuration, two different callables | **identical `bs-`**; adding four warm-ups gives a different one |
| Clock independence | the same observation with a different `observed_at` | **identical `qm-`**; the same for snapshots, runs and baselines |
| Scope in identity | the same reading in two declared scopes | two `qm-` identifiers |
| Order in identity | a two-point series with its points reversed | **different `qs-`** |
| Uncertainty | a measurement at n=3 and one at n=1 | spread reported at three; **`standard_deviation is None`** at one, never zero; **no `value` property exists on the record** |
| Absences | unavailable, skipped and failed measurements; unavailable and skipped observations | all carry no samples and a required reason; serialise as JSON `null`; render as the word and its reason, **never as `0`** |
| Runner fidelity | a spec declaring 3 repeats and 1 warm-up | exactly 3 samples per metric; every one of 7 requested metrics measured |
| Failure handling | a workload that raises | a run is returned with **every** requested metric `FAILED` and the exception on the record; `strict=True` raises instead |
| Reproducibility | matching and absent result fingerprints | `REPRODUCED` when they match; **`NOT_CHECKED`** when the workload supplied none, never `REPRODUCED` |
| Baseline refusals | a missing baseline | `get` returns `None`, `require` raises `BaselineError`; **no `get_or_create` exists**; no fallback to another environment or revision |
| Comparison | slower, unchanged, faster, cross-environment, missing-measurement | `REGRESSED`, `WITHIN_TOLERANCE`, `IMPROVED`, `INCOMPARABLE`, **`INDETERMINATE`** — never `WITHIN_TOLERANCE` for a missing measurement |
| Tolerance in identity | the same two runs at 0% and 10% tolerance | two `bc-` identifiers, and two different outcomes |
| Buffers | a full collector and a full cache | both **refuse** rather than evicting; `reset` and `clear` report how much they dropped |
| Regression | `pytest -m "not performance"` | **5,019 passed**, 5 skipped, 153 deselected — the only pre-existing test changed is the contract's completed-module range; the increase over 4,995 is the new docstring examples |
| Tests (dedicated) | *none* | Module 029 shipped as a **build-only** phase, as its contract instructs; its tiers are deferred to the platform-wide validation pass. **Build verification is not equivalent to full behavioural proof** |

### Module 028 gate results

Verified on the current tree after Module 028 closed on 2026-08-25.

| Gate | Command | Result |
|---|---|---|
| Format | `ruff format --check .` | **767 files** already formatted |
| Lint | `ruff check .` | All checks passed |
| Types | `mypy` (strict) | No issues in **616** source files |
| Architecture | `python scripts/check_architecture.py` | **616** modules, **3,403** internal imports, **0 violations** |
| Architecture tests | `pytest tests/architecture` | **259 passed**; the completed-module prefix assertion extended to `[1..28]` — the only pre-existing test changed |
| Boundaries | the sixteenth and seventeenth, `a-report-presents-and-does-not-judge` and `charting-draws-and-does-not-decide` | both declared, both citing [ADR-0040](adr/0040-a-report-presents-and-does-not-judge.md), **0 violations**. `aqrp.charting` imports **no application package at all**; `aqrp.reporting` imports **exactly one**, `charting`, which Module 028 also owns. The edge between them runs one way and is declared rather than inferred |
| Judgement guard | `verify_no_judgement_surface()` | **1,158 public names** across both packages inspected against **36** forbidden fragments, 0 claiming a forbidden capability; the guard is proven to fail on `rank_by_sharpe`, `best_strategy`, `select_best_candidate`, `profitable_runs`, `recommend_allocation`, `interpolate_gaps`, `verdict_for`, `winner`, `leaderboard` and `summarise_section` |
| Vocabulary guard | `check_status_vocabulary_is_complete()` | **6 members** inspected; `ValueStatus` and `PointStatus` both still carry three, and both still name the same number of absences |
| Value guard | `check_value_is_not_invented()` | wired into every `ReportValue` construction, including `from_dict` — a number on an absence, text on an absence, a defined value carrying nothing and an absence with no reason are each refused |
| Ordering guard | `check_order_is_declared()` | a multi-row results table with no stated `row_order` is refused; a single-row or empty table passes |
| Docstring examples | `pytest --doctest-modules src/aqrp/reporting src/aqrp/charting` | **71 passed** |
| Manual smoke check | 114 assertions across 12 groups | **114/114 passed** — see the build ledger's Module 028 entry |
| Determinism, charts | the same specification rendered twice | byte-identical SVG and byte-identical canonical JSON; the JSON render rebuilds to the **same `ch-`** |
| Determinism, reports | the same report rendered twice | byte-identical in both formats; the JSON render rebuilds to the **same `rd-`** |
| Clock independence | the same report with a different `generated_at` and a different `producer` | **identical `rd-`** — neither reaches a digest |
| Context in identity | the same declaration at precision 3 and precision 1 | same `sp-`, **different `rd-`** |
| Caveat in identity | the same report with one warning removed | **different `sp-`** |
| Order in identity | the same report with two sections swapped | **different `sp-`** |
| Absences | an undefined and a not-applicable metric through panel, table, JSON and Markdown | rendered as `undefined (reason)` and `n/a (reason)`; serialised as JSON `null`; **never as `0` and never as a blank** |
| Gap handling | an equity curve with one undefined point | the SVG emits **two paths**, not one — the line breaks rather than bridging |
| Ordering | a three-row candidate table supplied out of alphabetical and numerical order | rendered in the supplied order in Markdown, with the stated `row_order` printed beneath |
| Regression | `pytest -m "not performance"` | **4,995 passed**, 5 skipped, 153 deselected — the only pre-existing test changed is the contract's completed-module range assertion, extended to `[1..28]`; the increase over 4,971 is the new docstring examples |
| Tests (dedicated) | *none* | Module 028 shipped as a **build-only** phase, as its contract instructs; its tiers are deferred to the platform-wide validation pass. **Build verification is not equivalent to full behavioural proof** |

### Module 025 extension gate results

Verified on the current tree after the ADR-0039 extension closed on 2026-08-24.

| Gate | Command | Result |
|---|---|---|
| Format | `ruff format --check .` | **741 files** already formatted |
| Lint | `ruff check .` | All checks passed |
| Types | `mypy` (strict) | No issues in **592** source files |
| Architecture | `python scripts/check_architecture.py` | **592** modules, **3,281** internal imports, **0 violations** |
| Architecture tests | `pytest tests/architecture` | **259 passed**, unchanged — the boundary needed no edit, because every module added imports only within `aqrp.knowledge`, `aqrp.core` and `aqrp.utils` |
| Boundary | `knowledge-stores-and-does-not-conclude` | unchanged and still **0 violations**; `aqrp.knowledge` still imports **no application package at all**. Module 025's ordinal, dependencies and packages are untouched, and **Module 028 remains Reporting & Charting and remains planned** |
| Conclusion guard | `verify_no_search_surface()` | **1,565 public names** inspected (up from 1,146) against **45** forbidden fragments, 0 claiming a forbidden capability; the four fragments added here are proven to fail on `auto_promote_claim`, `count_evidence_for`, `infer_state_from_evidence` and `verdict_for`, alongside the existing `rank_by_relevance` and `confidence_of` |
| Ordering guard | `check_assurance_is_not_ordered()` | **7 members** inspected; no `SortField` names the assurance, no member's value is a number in disguise — so no query can rank on it |
| Docstring examples | `pytest --doctest-modules src/aqrp/knowledge` | **106 passed** (up from 69) |
| Manual smoke check | 110 assertions across 11 groups | **110/110 passed** — see the build ledger's ADR-0039 entry |
| Identity stability | every existing identity function over unchanged inputs | byte-identical; `_digest` and all nine original registers are untouched, which is why `KNOWLEDGE_ENGINE_VERSION` and `KNOWLEDGE_SCHEMA_VERSION` are deliberately unbumped |
| Claim identity | the same triple with scope keys in two orders | one `kq-`; a different scope gives a different one; state, assurance, evidence and validity reach no identity |
| Attestation identity | the same evidence filed for and against one claim | **two `kx-` identifiers**, one `ke-`; `recorded_at` reaches neither |
| Claim lifecycle | six states, `transition_to` only | a blank reason, a blank author, re-entering `PROPOSED` and leaving `RETRACTED` are each refused; **attaching evidence never moves a state** |
| Evidence separation | supporting and opposing attestations on one claim | held in two separately-typed tuples; supporting evidence filed as counter-evidence is refused; **nothing counts or compares them** |
| Temporal refusals | a backwards validity interval, a backwards observation interval | each refused at construction and **not swapped**; an unstated bound stays unbounded and no clock is read |
| Retrieval determinism | the nine named lookups, called twice | identical version lists **in identical order**; `find_by_subject` is exact and case-sensitive by default; `find_by_validity` reads a caller-supplied instant |
| Inspection | eleven codes over a deliberately defective archive | reported, sorted and de-duplicated; the same archive inspected twice describes identically; **the records are byte-identical before and after** — nothing is repaired |
| Regression | `pytest -m "not performance"` | **4,971 passed**, 5 skipped, 153 deselected — **no pre-existing test modified**; the increase over Module 027's 4,953 is the new docstring examples |
| Tests (dedicated) | *none* | **Module 025's dedicated tests remain deferred**, as rev. §24 instructs. **Build verification is not equivalent to full behavioural proof** |

### Module 025 gate results

Verified on the current tree after Module 025 closed.

| Gate | Command | Result |
|---|---|---|
| Format | `ruff format --check .` | **689** files already formatted |
| Lint | `ruff check .` | All checks passed |
| Types | `mypy` (strict) | No issues in **547** source files |
| Architecture | `python scripts/check_architecture.py` | **547** modules, **3,002** internal imports, **0 violations** |
| Architecture tests | `pytest tests/architecture` | **259 passed** (the completed-module prefix assertion extended to `[1..25]` — the only pre-existing test changed) |
| Boundary | the thirteenth boundary, `knowledge-stores-and-does-not-conclude` | declared, cites [ADR-0035](adr/0035-knowledge-is-stored-and-not-concluded.md), **0 violations**; `aqrp.knowledge` imports **no application package at all** — only `aqrp.core` and `aqrp.utils` |
| Conclusion guard | `verify_no_search_surface()` | **1,146 public names inspected** against 41 forbidden fragments, 0 claiming a forbidden capability; the guard is proven to fail on `rank_by_relevance`, `embed_content`, `semantic_search`, `resolve_conflict`, `auto_tag_item`, `select_best_claim`, `truth_score`, `train_classifier`, `similarity_of` and `confidence_for` |
| Docstring examples | `pytest --doctest-modules src/aqrp/knowledge` | **69 passed** |
| Determinism | the same statement built twice, 10 ms apart | identical `item_id` and `version_id`; `created_at` differs and reaches no digest |
| Provenance | a changed `dataset_version`, same words | different `version_id`, identical `content_fingerprint` |
| Round trip | `from_dict(x.to_dict())` over all eight record types | equal in every case; `export_knowledge` byte-stable across repeats; an unknown document key is refused |
| Snapshot | capture → restore → re-capture | identical `fingerprint` and `snapshot_id`; a hand-edited digest is refused with `SnapshotError` |
| Index vs scan | the same query with and without the index | identical version list **in identical order** |
| Manual smoke check | 106 assertions across 18 groups | **106/106 passed** — see the build ledger's Module 025 entry |
| Regression | `pytest -m "not performance"` | **4926 passed**, 5 skipped, 153 deselected — no pre-existing test changed behaviour |
| Tests | *none* | Module 025 shipped as a **build-only** phase; its four tiers are deferred to the platform-wide validation pass |

### Module 024 gate results

Verified on the current tree after Module 024 closed.

| Gate | Command | Result |
|---|---|---|
| Format | `ruff format --check .` | 668 files already formatted |
| Lint | `ruff check .` | All checks passed |
| Types | `mypy` (strict) | No issues in **529** source files |
| Architecture | `python scripts/check_architecture.py` | **529** modules, **2,904** internal imports, **0 violations** |
| Architecture tests | `pytest tests/architecture` | **259 passed** (the completed-module prefix assertion extended to `[1..24]` — the only pre-existing test changed) |
| Boundary | the twelfth boundary, `modelling-computes-and-does-not-search` | declared, cites [ADR-0034](adr/0034-modelling-computes-and-does-not-search.md), **0 violations**; `aqrp.ml` imports no `engine`, `execution`, `portfolio`, `strategies`, `statistics`, `robustness`, `optimization`, `experiments` or `research` |
| Search guard | `verify_no_search_surface()` | **1,148 public names inspected**, 0 claiming a forbidden capability; the guard is proven to fail on `tune_hyperparameters` |
| Docstring examples | `pytest --doctest-modules src/aqrp/ml` | **71 passed** |
| Determinism | the same specification fitted twice, in two pipelines | identical `fit_id`, `artifact_id`, fitted coefficients and result fingerprint; timestamps recorded on both and in neither digest |
| Round trip | `ModelArtifact.from_json(artifact.to_json())` | identical identity, byte-identical re-serialisation; a hand-edited parameter is refused with `ArtifactIncompatibleError` |
| Leakage | seven structural checks | each demonstrated to fire on a constructed violation, and the pipeline demonstrated to refuse rather than fit |
| Manual smoke check | 51 assertions across 13 groups | **51/51 passed** — see the build ledger's Module 024 entry |
| Regression | `pytest -m "not performance"` | **4908 passed**, 5 skipped, 153 deselected — no pre-existing test changed behaviour |
| Tests | *none* | Module 024 shipped as a **build-only** phase; its four tiers are deferred to the platform-wide validation pass |

### Module 023 gate results

Verified on the current tree after Module 023 closed.

| Gate | Command | Result |
|---|---|---|
| Format | `ruff format --check .` | 29 new files already formatted |
| Lint | `ruff check .` | All checks passed |
| Types | `mypy` (strict) | No issues in **503** source files |
| Architecture | `python scripts/check_architecture.py` | **502** modules, **2,746** internal imports, **0 violations** |
| Boundary | the eleventh boundary, `orchestration-executes-a-plan-and-does-not-discover-one` | declared, cites [ADR-0033](adr/0033-orchestration-executes-a-plan-and-does-not-discover-one.md), **0 violations**; `aqrp.research` imports no `ml`, `knowledge`, `memory` or `agents` |
| Search guard | `verify_no_search_surface()` | **1,249 public names inspected**, 0 claiming a forbidden capability; the guard is proven to fail on `select_best_candidate` |
| Docstring examples | `pytest --doctest-modules src/aqrp/research` | **58 passed** |
| Determinism | the same plan executed twice, in two orchestrators, with two contexts | identical `plan_version`, `run_id`, result fingerprint, lineage fingerprint and artefact identities |
| Parallel equivalence | the same plan at width 1 and width 4 | identical run state, stage order, every stage fingerprint and every artefact identity; the plan version is unchanged by the execution mode |
| Round trip | `ResearchPlan.from_json(plan.to_json())` | identical `plan_version`; an edited document is refused |
| Checkpoint | `Checkpoint.from_json(checkpoint.to_json())` | identical digest; resume onto a revised plan raises `CheckpointIncompatibleError` |
| Manual smoke check | 51 assertions across the 13 steps of §21 of the module brief | **51/51 passed**, driving a real Module 013 backtest over 40 bars and a real Module 019 measurement — see the build ledger's Module 023 entry |
| Regression | `pytest -m "not performance"` | **4883 passed**, 5 skipped, 153 deselected — the completed-module prefix assertion extended to `[1..23]` is the only pre-existing test changed |
| Tests | *none* | Module 023 shipped as a **build-only** phase; its four tiers are deferred to the platform-wide validation pass |

### Module 022 gate results

Verified on the current tree after Module 022 closed.

| Gate | Command | Result |
|---|---|---|
| Format | `ruff format --check .` | 611 files already formatted |
| Lint | `ruff check .` | All checks passed |
| Types | `mypy` (strict) | No issues in **475** source files |
| Architecture | `python scripts/check_architecture.py` | **475** modules, **2,544** internal imports, **0 violations** |
| Architecture tests | `pytest tests/architecture` | **259 passed** (the completed-module prefix assertion extended to `[1..22]` — the only pre-existing test changed) |
| Boundary | the tenth boundary, `recording-does-not-perform-research` | declared, cites [ADR-0031](adr/0031-module-022-records-research-and-does-not-perform-it.md), **0 violations**; `aqrp.experiments` imports no `engine`, `execution`, `portfolio`, `strategies`, `datasets`, `validation`, `statistics`, `robustness`, `optimization` or `ml` |
| Docstring examples | `pytest tests/unit/test_doctests.py -k experiments` | **23 passed**; `pytest --doctest-modules src/aqrp/experiments` runs **37 doctested docstrings holding 116 examples** |
| Determinism | two `ExperimentSpec` values built field-for-field in two processes, with different tags, metadata and provenance | identical `experiment_id`, `experiment_version`, `fingerprint()` and derived `run_id` |
| Round trip | `ResearchRecord.from_json(record.to_json())` | equal record, identical `fingerprint()`, byte-identical re-serialisation |
| Integrity | `verify_archive` over a completed study | 14 checks, **0 issues**; a record with a hand-edited identifier is reported as `identity_mismatch` and left unchanged |
| Manual smoke check | 21 steps, §20 of the module brief | **21/21 passed** — see the build ledger's Module 022 entry |
| Regression | `pytest -m "not performance"` | **4855 passed**, 5 skipped, 153 deselected — no pre-existing test changed behaviour |
| Tests | *none* | Module 022 shipped as a **build-only** phase; its four tiers are deferred to the platform-wide validation pass |

### Measured performance

From `pytest -m performance`, on an idle development workstation. These are
*measurements*, not budgets — the number that matters is the trend. The
session and resampling figures are the lower of two runs that agreed within
about 20%; the same suite run alongside the rest of the performance tier
measures three to four times slower, which is why every assertion is a floor an
order of magnitude below.

| Operation | Rate |
|---|---|
| Delimited (CSV) load | ~85,000 bars/s |
| Columnar (Parquet) load | ~3,200,000 bars/s |
| Quality analysis | ~3,000,000 bars/s |
| Cleaning (conservative) | ~74,000,000 bars/s |
| Streaming 1M rows | peak 24.3 MiB |
| Parquet, 4 threads vs 1 | 1.2–1.5× (recorded, not asserted) |
| Session labelling, 11 sessions | ~830,000 bars/s |
| Session masks, 2 sessions | ~7,300,000 bars/s |
| Session features | ~590,000 bars/s |
| Session statistics | ~930,000 bars/s |
| Local dates, 20 years of one zone | ~16,000,000 bars/s |
| Resample 1m → 1h | ~16,000,000 bars/s |
| Resample 10M bars, 1m → 1h | ~23,000,000 bars/s |
| Resample 1m → 1d (calendar) | ~6,300,000 bars/s |
| Ticks → 1m | ~17,500,000 bars/s |
| Chunked resample, streaming source | ~8,900,000 bars/s |
| Resample validation | ~165,000,000 bars/s |
| Resample 4 series, 4 threads vs 1 | 1.38× |
| Adjust one million bars | ~19,100,000 bars/s |
| Invert one million bars | ~18,400,000 bars/s |
| Stitch 8 contracts, 2M bars | ~3,700,000 bars/s |
| Validate a stitched series | ~7,900,000 bars/s |
| `rolling_mean`, window 5 / 500 | ~25,300,000 / ~20,200,000 bars/s |
| `rolling_std`, window 100 | ~9,300,000 bars/s |
| `rolling_slope`, window 20 | ~29,400,000 bars/s |
| `ewm_mean`, span 20 | ~15,300,000 bars/s |
| `rolling_median`, window 20 | ~2,500,000 bars/s |
| Four features x 1M bars | ~10,900,000 values/s |
| Whole catalogue, 77 columns x 1M bars | ~4,900,000 values/s |
| Streaming 2M bars, peak frame | ~4,100,000 bars/s, 1.5 MiB |
| Features, 4 workers vs 1 | 1.57× (recorded, not asserted) |
| `sma`, 1M bars | ~29,500,000 bars/s |
| `sma`, period 20 / 200 | ~22,000,000 / ~20,200,000 bars/s |
| `ema` / `atr` / `rsi` / `adx`, 1M bars | ~10.8 / ~8.2 / ~4.8 / ~2.2 M bars/s |
| Bollinger bands, 5 outputs x 1M bars | ~26,300,000 values/s |
| Whole indicator catalogue, 54 columns x 1M bars | ~10,500,000 values/s |
| Indicator cache, cold vs warm | 539 ms -> 0.5 ms |
| Indicator stream, 20-bar buffer | ~140 us/bar |
| Backtest, flat replay | ~30,000 bars/s |
| Backtest, one position held throughout | ~26,000 bars/s |
| Backtest, 5,000 trades over 100,000 bars | ~18,000 bars/s |
| Backtest with two precomputed indicators | ~25,000 bars/s |
| Backtest, trade processing | ~3,100 trades/s |
| Backtest, one million bars | 34.7 s |
| Backtest, five million bars | 183.7 s, 191 MiB of equity columns |
| Equity curve | 40 bytes/bar |
| Backtest, streamed vs precomputed indicators | 11x |
| Execution, matching orders against bars | ~250,000 orders/s |
| Execution, full five-component cost breakdown | ~125,000 fills/s |
| Execution, engine charge channel | ~206,000 fills/s |
| Execution, commission forwarding | ~639,000 calls/s |
| Re-costing, 100K fills | ~53,000 fills/s |
| Re-costing, 1M fills | ~54,000 fills/s (18.5 s) |
| Re-costing, report comparison | ~10,400,000 compares/s |
| Cost layer overhead on a full run | 1.02× |
| Portfolio, 100K fills across 50 instruments | ~97,700 fills/s (1.0 s) |
| Portfolio, 1M fills across 50 instruments | ~43,500 fills/s (23.0 s) |
| Portfolio, risk checks with 7 limits | ~10,300 checks/s |
| Portfolio, marks with 4 open positions | ~6,300 marks/s |
| Portfolio, snapshot with `to_dict()`, 16 positions | ~2,000 snapshots/s |
| Portfolio, marks with 10,000 open positions | 0.21 s each (~4.8 marks/s) |
| Strategy decisions, no declared dependencies | ~24,000 decisions/s |
| Strategy decisions, two declared indicators | ~10,500 decisions/s |
| Strategy intent generation, with a bracket | ~11,400 intents/s |
| Strategy replay, 100K bars, crossover | ~9,700 bars/s (10.3 s) |
| Strategy replay, one million bars | ~9,200 bars/s (108.5 s) |
| Strategy, indicator integration overhead | 2.23× the dependency-free path |
| Strategy, two instruments versus one | 1.67× |
| Strategy decision path, peak | 495 bytes/bar (the harness retains every step) |
| Strategy decisions, five million bars | ~21,000 decisions/s (237.5 s) |

Module 016's scaling is measured on both paths: ten times the bars costs 9.92×
on the decision path and 10.10× on the whole replay, and the cost is linear in
the number of intents. The journal's storage is bounded at 300,000 bars while
its counts stay exact — 299,995 signals counted, 200,000 records stored.

Scaling, measured rather than assumed: re-costing is 11.1× for 10× the fills;
matching is 1.00× against an order already 500M filled versus one not started;
a full engine run with all five cost components is 9.6× for 10× the bars. The
engine's linearity survived Module 014 intact. Applying portfolio fills is
linear in their number and **flat in the book size** — a fill is O(1) and does
not build a snapshot — marking is linear in the open positions, and a risk check
does not slow as the audit trail grows. The 1M-fill figure is 2.2× the 100K
figure per unit of work, which is garbage-collector pressure from the 250,000
immutable trade records the run accumulates rather than a super-linear path.
Repeated runs of the execution and portfolio benchmarks vary by roughly 30% on
this machine, which is why every assertion is a floor an order of magnitude
below.

Reproduce them all:

```bash
python scripts/validate_foundation.py
```

---

## Module progress

| # | Module | Status | Complexity |
|---:|---|---|:---:|
| 001 | Foundation & Architecture | **complete** | L |
| 002 | Core Types & Domain Models | **complete** | XL |
| 003 | Configuration Engine | **complete** | L |
| 004 | Enterprise Logging Framework | **complete** | L |
| 005 | Database Layer | **complete** | XL |
| 006 | Enterprise Market Data Loader | **complete** | XL |
| 007 | Data Cleaning & Data Quality Engine | **complete** | XL |
| 008 | Market Session Engine | **complete** | XL |
| 009 | Resampling Engine | **complete** | L |
| 010 | Contract Roll & Corporate Actions Engine | **complete** | XL |
| 011 | Feature Engineering Engine | **complete** | XL |
| 012 | Indicator Engine | **complete** | L |
| 013 | Backtest Engine Core | **complete** | XL |
| 014 | Execution & Transaction Cost Models | **complete** | L |
| 015 | Portfolio Accounting & Risk | **complete** | L |
| 016 | Strategy Framework | **complete** | XL |
| 017 | Research Dataset Engine | **complete** | L |
| 018 | Data Validation & Quality Engine | **complete** | L |
| 019 | Performance Statistics | **complete** | L |
| 020 | Strategy Validation & Robustness | **complete** | XL |
| 021 | Optimization Engine | **complete** | XL |
| 022 | Experiment Tracking & Research Records | **complete** | XL |
| 023 | Research Orchestration | **complete** | XL |
| 024 | Machine Learning Layer | **complete** | XL |
| 025 | Knowledge Base | **complete** | L |
| 026 | Memory Engine | **complete** | M |
| 027 | Autonomous Research Agents | **complete** | XL |
| 028 | Reporting & Charting | **complete** | L |
| 029 | Monitoring & Benchmarking | **complete** | L |
| 030 | MT5 Integration & Market Connectivity | **complete** | L |
| 031 | SDK & Public Platform Interface | **complete** | L |
| 032 | REST API & Dashboard Backend | planned | L |
| 033 | Telemetry Export & Alerting | planned | M |
| 034 | MetaTrader 5 Expert Advisor Export | planned | L |
| 035 | Plugin & Extension Ecosystem | planned | M |
| 036 | Deployment & Operational Hardening | planned | L |
| 037 | Columnar Time-Series Store | planned | M |

**31 of 37 complete.** `aqrp architecture modules` prints this from the contract.

> The roadmap has been renumbered five times. At 0.2.0, Modules 002 and 003
> became the domain model and the configuration engine
> ([ADR-0006](adr/0006-renumber-the-roadmap-for-domain-models-and-configuration.md));
> at 0.3.0, Modules 004 and 005 became the logging framework and the database
> layer ([ADR-0009](adr/0009-renumber-the-roadmap-for-logging-and-database.md));
> at 0.4.0, the single "Data Layer" module was split into the loader (006) and
> the quality engine (007)
> ([ADR-0010](adr/0010-renumber-the-roadmap-for-the-data-loader-and-quality-engine.md)).
> Each time the reason was dependency ordering, not relabelling: the roadmap's
> edges must point at earlier modules, and appending would have made a
> foundational module a dependency of something numbered below it. ADR-0010 also
> answers ADR-0009's suggestion that a third conflict should end the ordinals,
> and explains why it does not. At 0.5.0 the single "Market Model" module became
> the session engine (008) and the resampling engine (009), with its contract-roll
> and corporate-action work moved to a new 010
> ([ADR-0012](adr/0012-renumber-the-roadmap-for-the-session-and-resampling-engines.md)).
> At 0.6.0 the planned Module 010 was split - the rolls and actions stayed at 010
> and the deferred time-series store became a new Module 033
> ([ADR-0013](adr/0013-split-the-instrument-lifecycle-module.md)) - and the two
> planned computation modules were transposed, so that the indicator engine is
> built on the feature engine rather than the other way round
> ([ADR-0014](adr/0014-features-before-indicators.md)). Neither change touched a
> completed module, so neither required an ADR under the standing rule; both have
> one because each rejects a real alternative.

---

## What works today

**Command line**

```bash
aqrp doctor                    # diagnose a deployment end to end
aqrp config show|validate|sources|schema
aqrp architecture check|layers|modules
aqrp plugins list|discover
aqrp db migrate|status|check|history|backup|vacuum
aqrp data inspect|load|check|convert
aqrp sessions at|day|calendars|holidays|profile|resample
aqrp instruments roots|contract|expirations|adjust
aqrp features list|describe|build
aqrp indicators list|search|inspect|validate|run|benchmark
aqrp dataset describe|build|manifest|split
aqrp paths
aqrp version
```

Every command accepts `--json`.

**Domain model** — 46 models and 21 enumerations covering market structure,
market data, execution, signals, indicators, features, strategies, experiments,
optimisation, validation, metrics, portfolios, datasets, knowledge and
artefacts. Every one validates at construction, round-trips through JSON,
publishes a JSON Schema and carries a versioned storage envelope.

```python
from aqrp.domain import Bar, Strategy, WalkForwardResult

Bar.from_envelope(bar.to_envelope()) == bar  # True
Strategy.json_schema()["required"]  # published schema
```

**Configuration engine** — five profiles, a manager with caching and explicit
reload, semantic validation as a graded report, typed module sections, schema
versioning, environment detection, secret providers and an encryption seam.

```python
from aqrp.config import ConfigManager

manager = ConfigManager.create(profile="research")
manager.registry.register("data", DataConfig, owner="module-006")
manager.validate_sections()
manager.reload()
```

**Logging framework** — six channels, a `TRACE` level, asynchronous delivery
behind a bounded queue, daily or size rotation with compression and retention,
per-logger policy that can be undone, operation middleware and automatic crash
reports on every thread.

```python
from aqrp.observability.logging import LoggingMiddleware, research_scope

with research_scope(experiment_id="exp-1"):
    with LoggingMiddleware(logger, slow_threshold_ms=5000).operation("sweep"):
        ...  # started / completed / failed, with duration and context
```

**Database layer** — SQLite and PostgreSQL dialects, a connection pool, a Unit
of Work owning every transaction boundary, one generic repository inherited by
seventeen concrete ones, checksummed migrations, and backup, restore, vacuum and
integrity tooling.

```python
from aqrp.database import Database, atomic, migrate
from aqrp.database.repositories import ExperimentRepository, TradeRepository

migrate(database)
with atomic(database) as unit:
    unit.repository(ExperimentRepository).add({...})
    unit.repository(TradeRepository).record_batch(trades)  # atomic together
```

Verified at 50,000 trades written in one transaction and streamed back without
materialising the result.

**Market data loader** — ten source formats, dialect and column sniffing with
evidence on every decision, streaming readers with chunking, cancellation,
checkpoints and resume, a size-bounded cache, one-pass profiling, and an
eleven-kind rejection taxonomy thresholded on rate rather than count.

```python
from aqrp.data import DataLoader, LoadOptions

for chunk in DataLoader(LoadOptions()).stream("EURUSD_M1.csv"):
    ...  # one chunk in memory, whatever the file's size
```

Verified across CSV, MetaTrader 5, European semicolon/comma-decimal,
TradingView epoch, headerless, gzip, zip, Parquet, Arrow IPC and SQLite - the
same series out of every one. See [DATA.md](DATA.md).

**Data quality engine** — eleven rules in four families, twenty-six finding
kinds in three severities, a cleaning pipeline whose every correction is
audited, and a 0-100 score that anything fatal forces to zero.

```python
from aqrp.quality import analyse, clean, score_report

report = analyse(chunks)
if not report.is_usable:
    chunks, cleaning = clean(chunks)
    print(cleaning.audit.lines())  # every correction, or nothing happened
```

Verified on a clean weekend-observing FX series (100.0, informational findings
only) and on the same series with six injected faults (unusable, each fault
named, and usable again after cleaning). See [QUALITY.md](QUALITY.md).

**Market session engine** - four reference frames, daylight-saving transition
discovery, trading calendars as rules across thirteen venues, seven kinds of
session definition, catalogues for all seven asset classes, and a vectorised
labelling path.

```python
from aqrp.sessions import SessionEngine, session_features

engine = SessionEngine.for_forex()
engine.state(moment).label  # 'london'
engine.minutes_until_close("london", moment)
features = session_features(chunk, engine)  # one column per session
```

Verified against every 2026 clock change in four zones, and against the published
NYSE 2026 calendar. A million bars label in about a second across eleven
sessions. See [SESSIONS.md](SESSIONS.md).

**Resampling engine** - eighteen timeframes from tick to monthly, three kinds of
bucket boundary, four execution modes that agree, per-bar provenance and
six-invariant output validation.

```python
from aqrp.resampling import resample

result = resample(chunk, "1d", "1m", timezone="America/New_York")
result.metadata.completeness  # what each bar was actually built from
result.report.summary()  # and what the conversion did
```

Verified that a New York day is 23 hours on the spring-forward Sunday and 25 on
the fall-back, that February has 28 days and 29 in a leap year, and that the four
modes produce identical bars at a million rows. Ten million bars convert at about
15 million bars/second. See [RESAMPLING.md](RESAMPLING.md).

**Contract roll and corporate actions engine** - futures expirations as rules
across six roots, seven roll triggers with confirmation and a delivery buffer,
one invertible adjustment algebra covering rolls and thirteen corporate-action
kinds, per-bar contract provenance, and identity timelines through ticker changes
and delistings.

```python
from aqrp.instruments import PreparationSpec, RollRule, RollTrigger, prepare_continuous

result = prepare_continuous(
    quotes,
    PreparationSpec(
        "ES",
        roll=RollRule(
            trigger=RollTrigger.OPEN_INTEREST,
            confirmation_days=3,
        ),
    ),
)
result.continuous.symbols()  # which contract each bar came from
result.unadjusted()  # what was actually printed
result.report.lines()  # every correction, and everything skipped
```

Verified that a random six-factor schedule round-trips to 1e-12, that the three
adjustment methods disagree materially over a year of ES contracts, and that the
same split applied twice raises. See [INSTRUMENTS.md](INSTRUMENTS.md).

**Feature engineering engine** - eighty-nine features in twelve families over one
vectorised kernel set, a dependency graph with composed warm-up, three execution
modes that agree, a fingerprinted specification and a byte-bounded cache.

```python
from aqrp.features import FeatureContext, FeaturePipeline

pipeline = FeaturePipeline.of(
    "returns.log",
    ("volatility.atr", {"window": 14}),
    ("transform.zscore", {"window": 60}, ("volatility_atr_14",)),
)
result = pipeline.build(FeatureContext(chunk=bars))
result.frame.trimmed().to_matrix()  # inputs only; labels excluded
pipeline.fingerprint()  # the identity of this feature set
```

Verified that all 84 non-label features agree with themselves on a truncated
series - the check that finds look-ahead in a feature nobody thought about - and
that a label does not, so the check is known to be capable of failing. See
[FEATURES.md](FEATURES.md).

**Indicator engine** - thirty-eight published conventions producing fifty-four
columns, every one of them a *binding* to Module 011's kernels rather than a
second implementation, with a derived warm-up, a declared streaming guarantee and
a bar-at-a-time path that replays the vectorised computation.

```python
from aqrp.indicators import INDICATORS, IndicatorPipeline, IndicatorStream

INDICATORS.metadata("macd")  # version, parameters, outputs, formula, reference
result = IndicatorPipeline.of("rsi", ("macd", {"fast": 8, "slow": 21})).build(context)
result.values("macd", "histogram")  # by name and output
IndicatorStream(INDICATORS.bind("rsi")).update(...)  # one bar at a time
```

Verified against two independent references - explicit loops written from the
published formulas, and a forty-bar series whose every value is closed-form - and
swept against a truncated series with a forward-looking control asserted to fail
the sweep. Every declared warm-up equals the measured one exactly, across all 54
columns. See [INDICATORS.md](INDICATORS.md).

**Backtest engine** - the replay loop. A strategy is called once per bar with a
view of the market it cannot read past, its orders become live on the next bar,
and the result carries the manifest that identifies it.

```python
from aqrp.engine import BacktestRequest, CostModel, TradingSpec, run_backtest

result = run_backtest(
    BacktestRequest(
        data={"EURUSD": bars},
        strategy=Crossover(),
        specs={"EURUSD": TradingSpec.forex("EURUSD")},
        indicators=(("sma", {"period": 10}), ("sma", {"period": 30})),
        costs=CostModel.retail_forex(),
    )
)
result.summary()  # what happened
result.manifest.fingerprint()  # and what produced it
```

Verified against reference fixtures in which every expected figure is derived by
hand from the prices; against a truncation invariant checked at four cut points,
with a control asserted to fail it; and against an adversarial suite of `nan`
prices, gaps, ambiguous bars, insolvency and impossible orders. It evaluates and
does not search, and that is machine-checked in both directions. See
[BACKTEST.md](BACKTEST.md).

Three runnable examples are in [`examples/`](../examples).

---

## What Module 014 delivered

**Execution and transaction-cost models.** The distance between deciding to
trade and having traded, as separate composable objects rather than one class:
three spread models, three slippage models, three market-impact models, three
commission shapes, three fee shapes, six liquidity constraints, three latency
models and a time-in-force policy — each with one responsibility and its own
fingerprint.

```python
from aqrp.execution import (
    ExecutionProfile,
    ParticipationLimit,
    ReferenceExecutionModel,
    TransactionCostModel,
    order_stream_from_result,
    recost,
)

profile = ExecutionProfile(
    execution=ReferenceExecutionModel(liquidity=ParticipationLimit(maximum_participation=0.05)),
    costs=TransactionCostModel(spread=FixedSpread(points=0.0002)),
)
result = run_backtest(profile.apply(request))

# and then, without replaying a bar:
stream = order_stream_from_result(result, specs=specs)
dearer = recost(stream, TransactionCostModel(spread=FixedSpread(points=0.0006)))
```

The headline capability is that last pair of lines. A recorded order stream is
re-priced under a different cost model without re-running the strategy: the
stream's digest proves the decisions did not move, and the economics do. That is
the comparison a researcher usually means, and re-running the engine does not
give it — a rule reacting to different costs is a different experiment.

The open decision Module 013 left — what happens to a partially filled order's
unfilled remainder — is resolved: it follows the order's time in force, keeps
its original terms, is never re-priced, and never fills once cancelled. That
last property is enforced twice, because Module 013's expiry sweep cannot reach
the second matching pass that same-bar fill timing performs at one index
([ADR-0020](adr/0020-a-partially-filled-remainder-follows-its-time-in-force.md)).

Two minimal seams were opened in Module 013 and are recorded in
[ADR-0019](adr/0019-module-014-extends-two-module-013-seams.md): the commission
protocol gained two *optional* arguments, forwarded only to a model that
declares them and resolved once per run rather than once per fill; and
`RejectionReason` gained `INSUFFICIENT_LIQUIDITY`. Nothing else in Module 013
changed, its accounting still carries three cost buckets, and a commission model
written before this module still works unmodified — asserted by test.

Verified against 89 reference figures derived by hand from the fixture prices;
against an equivalence sweep showing the reference execution model reproduces
`ImmediateExecutionModel` exactly under its defaults; against symmetry checks
across sides, sizes, prices and win/loss; and against 109 adversarial tests of
negative costs, extreme costs, missing volume, huge and tiny orders, unseeded
stochastic models and malformed schedules. See [EXECUTION.md](EXECUTION.md).

---

## What Module 015 delivered

**The book of record, and the gate in front of it.** What is held, what it is
worth, and whether the next order may proceed — answered *before* execution, and
updated from fills rather than from orders.

```python
control = PortfolioRiskControl(
    PortfolioConfig(
        initial_capital=100_000.0,
        instruments=InstrumentRegistry.from_specs(specs, groups={"ES": "index"}),
        limits=RiskLimits(
            max_gross_exposure=2.0,
            max_concentration=0.4,
            max_daily_loss=0.03,
            max_drawdown=0.20,
        ),
    ),
    started_at=start,
    strategy_id=rule.strategy_id,
)

result = run_backtest(
    BacktestRequest(
        data=bars,
        strategy=rule,
        specs=specs,
        risk=RiskControls.of(control),  # the gate
        observers=(control,),  # the book
    )
)
```

One object fills both roles on purpose: a gate reading a different book from the
one the fills moved would be enforcing limits against a portfolio that does not
exist.

The property that matters most is that **risk is evaluated on the projected
portfolio** — current state plus proposed order. A book at 80% of its exposure
limit passes every check that reads the current state, and so does the order
that takes it to 110%; a rule reading only the current state permits its own
limit to be exceeded exactly once, per limit, per run.

Thirteen configurable limits, each an independent object carrying its unit, its
current value, its projected value and its configured limit — plus two that are
not policies and are always applied. Four deterministic risk states in which
only the two *loss* limits halt, a halt never refuses a protective exit, and a
reversal counts as risk-increasing because it ends with exposure the other way.

Module 013's accounting engine is **reused rather than reimplemented**: its
three identities are asserted on every mark by the same code that asserts them
inside a backtest, and the integration suite reconciles equity, realised profit,
commission, spread, slippage and used margin against a real run. Positions come
in two explicit models — netting by default, hedging as a separate policy with a
stated FIFO close rule — never mixed.

Nothing is fabricated: no correlation without data, no exchange rate without a
source, no sector inferred from a ticker, no stop invented for an order that
declared none, no invalid limit clamped into range, no duplicate fill absorbed.
Each of those is reported as what it is — unavailable, unknown, unmeasurable, or
an error.

One narrow Module 013 seam was opened and is recorded in
[ADR-0021](adr/0021-the-engine-notifies-a-portfolio-observer.md): a
`PortfolioObserver` protocol with exactly two hooks and one defaulted request
field. An observer is *told*, never asked — the engine ignores every return
value, and a test reads the engine's own source to prove it. `RiskContext` was
deliberately **not** widened, and the ADR records why the three alternatives
were rejected.

Verified against seventeen reference fixtures whose every expected value was
derived by hand from the arithmetic; against adversarial attempts to split an
order past a cap, evade a limit through a second instrument, launder a halt with
a zero-size order, rewind the drawdown peak with a stale mark, or credit the
account with a negative cost; and against look-ahead tests that inject a future
fill, a future price and a future exchange rate and prove none of them reaches
an earlier figure. See [PORTFOLIO_RISK.md](PORTFOLIO_RISK.md).

---

## What Module 016 delivered

**A trading idea, finally written down — and the narrowest layer in the platform
around it.** A rule declares its universe, its typed parameters and the
indicators and features it reads; from that declaration the warm-up is composed,
the run's columns are built, the context is restricted and the configuration's
identity is derived.

```python
from aqrp.strategies import (
    MovingAverageCrossover,
    SizingInstruction,
    TargetPositionTranslator,
    run_strategy,
)

run = run_strategy(
    MovingAverageCrossover(
        universe=("EURUSD",),
        fast=10,
        slow=30,
        translator=TargetPositionTranslator(
            sizing=SizingInstruction.risk_per_trade(0.01),
            stop_loss_fraction=0.02,
        ),
    ),
    data={"EURUSD": bars},
    specs=specs,
    risk=RiskControls.of(control),
    observers=(control,),
)

run.result.summary()  # what happened to the orders that reached the book
run.journal.counts()  # what the rule wanted, including what was declined
```

**What it can do.** Declare a universe, typed bounded parameters with
cross-parameter constraints, and Module 012 indicators and Module 011 features as
dependencies. Read prices through Module 013's cursor-bounded views, and nothing
else. Conclude a `Signal`, and have a `SignalTranslator` express it as an
`OrderIntent` with a stated sizing basis and bracket. Keep deterministic state
that serialises with a digest and resumes to the decisions a continuous run would
have made. Receive fills, position updates and Module 008 session boundaries.
Journal every conclusion, every submitted request and every request declined
before submission.

**What it cannot do.** Read an instrument or a column it did not declare. Reach
the engine context, the order book, the position book or the account. Emit an
intent before its composed warm-up bar. Size its way past a limit. Repair a
malformed order intent. Generate, mutate, rank, score or select a strategy, or
vary a parameter it was given.

**The one Module 013 change.** The engine has declared a
`StrategyLifecycle.on_fill` hook since Module 013 shipped, recorded it in every
run manifest, and never called it. It now does — after the book and the account
have moved and after the portfolio observers have been told, with the position
snapshots refreshed first. A strategy without the hook pays one set-membership
test per leg, and the 4,375-test suite that existed before Module 016 passes
unchanged. Recorded in
[ADR-0022](adr/0022-the-engine-calls-the-fill-hook-it-declares.md).

**Verified by** a hand-derived twelve-bar table that fixes every first signal,
entry, reversal and bracket figure; cross-checks of all three indicator-reading
reference rules against explicit loops written from the published formulas,
including Wilder's average; a truncation invariant over every reference rule at
four cut points, with a whole-series-normalising control asserted to *fail* it;
eighteen malformed order intents each refused with a typed error; six fill
feedback shapes including a partial fill, a venue rejection, a Module 015 risk
rejection and an intent declined before submission; and a snapshot taken
mid-replay, restored into a fresh instance, and asserted to produce identical
conclusions and identical intent identifiers thereafter. See
[STRATEGIES.md](STRATEGIES.md).

---

## What Module 017 delivered

**A dataset.** Everything below this module answers a question about *one
series*; everything above it asks a question about *a body of evidence*. Module
017 is the join, and it exists so that validation, ML, experiment tracking and
research orchestration do not each define one.

```python
spec = DatasetSpec(
    name="eurusd-momentum",
    universe=("EURUSD",),
    timeframe="1h",
    start=start,
    end=end,
    source=source.identity,
    missing=MissingDataSpec(policy=MissingPolicy.PRESERVE),
    indicators=(IndicatorRequest.of("rsi", period=14),),
    features=(FeatureSpec.of("volatility.atr", window=14),),
    labels=(LabelSpec.of("labels.forward_return", horizon=5),),
    split=SplitSpec.fractional(train=0.6, validation=0.2, test=0.2, purge_bars=5),
)

dataset = DatasetBuilder(spec).build(source)

dataset.features()  # what a rule may read
dataset.labels()  # what it may not
dataset.usable()  # the rows a model may be fitted on
dataset.segment(SplitRole.TEST)  # purged and embargoed already
dataset.snapshot.to_json()  # and exactly what produced all of it
```

**Two identities, not one.** `dataset_id` is derived from the configuration
alone — the specification, the schema it produced and the source's identity — so
two builds a year apart from one recipe share it. `dataset_version` incorporates
the content digest and the engine's version. A vendor who restates six months of
history leaves the symbols, the timeframe, the coverage and every recipe
untouched; the identifier is unchanged and the version is not, and that
difference is the only place the restatement is visible. Neither reads a clock.

**Features and labels are separated in three places, not one.** A
forward-looking factory is refused under `features` and required under `labels`,
checked against Module 011's registry before a bar is read; every column's
`is_forward_looking` is derived from its role rather than from a flag an author
could forget; and `Dataset.view` *raises* if a label is named without
`allow_labels=True`. `training_view()` is the one method whose name says it
returns a frame containing a target.

**Nothing important is inferred, and one thing can be manufactured.** There is
no default missing-data policy and no default alignment for a multi-instrument
universe. Of the four policies exactly one can produce a value the market did
not — and it must name the columns it applies to, may never name a price column,
counts every value it produces, and makes every rendering of the dataset carry
`CONTAINS INVENTED DATA`.

**Three alignment policies, each a set operation over the instruments' own
instants.** Union, intersection, or one named instrument's timeline — never a
generated calendar, which would invent an instant on every holiday the
platform's rules do not know about. Every instrument carries a `present`
provenance column, so an absent bar and a genuinely `nan` price stay
distinguishable.

**Warm-up is accounted at both ends.** Three starts — raw, dependency, effective
research — and two ends, the second of which is where the label horizon stops a
dataset being computable. Recorded whatever the policy does to the frame, per
column and in aggregate, with `widest_columns` naming the feature eating the
sample.

**A split that would leak is refused.** Segments are contiguous, ordered and
non-overlapping; there is no shuffle option; the purge removes rows from the end
of a segment and the embargo from the start of the next; and a labelled dataset
whose purge is narrower than its label horizon raises rather than building. Those
training rows would carry labels computed from bars inside the following segment,
and nothing in any resulting equity curve, metric or report would show it.

**No computation was reimplemented.** The read is a protocol's, the adjustment
arithmetic is Module 010's, and every feature, indicator and label is one Module
011 specification resolved through Module 012's registry — one dependency graph,
one composed warm-up, one byte-bounded cache, one leak check. There is no rolling
arithmetic, no calendar, no adjustment factor and no indicator recurrence in the
package.

**Nothing in Modules 001–016 changed.** No seam was opened, no protocol widened,
no default altered. The 4,710-test suite that existed before Module 017 passes
unchanged. See [DATASETS.md](DATASETS.md).

---

## What does not exist yet

Trading logic is declared, executes, is realistically costed, and is bounded by
portfolio limits; there is a dataset for a study to be defined against, a gate
that judges it, a statistics suite that measures the result, a robustness layer
that perturbs it, an optimiser that searches over it and records what it
searched, and an archive that records the whole thing with lineage and a
reproducibility assessment. There is no ML layer (023) and no research
orchestration, agents, reporting, API or MT5 export. Nothing yet **consumes** the
trial count Modules 020 and 021 publish: no multiple-testing correction, no
deflated statistic and no probability of backtest overfitting exists anywhere in
the platform — Module 022 records the count and, like the two modules that
produce it, applies no correction to it.

Nothing **re-executes** a recorded run either. Module 022 assesses whether the
inputs needed to set one up again were recorded and says `EXACT`, `PARTIAL` or
`UNKNOWN`; actually re-running one means invoking the engine, the cost models,
the portfolio and possibly a search, which is Module 024's
([ADR-0031](adr/0031-module-022-records-research-and-does-not-perform-it.md) §4).

The engine ships reference implementations of the cost, sizing and risk
protocols because it cannot run without them. Module 014 extended the cost and
execution ones into a catalogue; Module 015 has now extended the sizing and risk
ones into portfolio-level equivalents. The engine's own `FixedQuantitySizer`,
`MarginCheck` and friends remain, and are still the right default for a run that
wants no portfolio.

What Modules 002–013 delivered are the *types* those modules will move, the
*settings* they will read, the *log channels* they will report through, the
*store* they will persist to, the *data* they will run on, the *time* they will
run in, the *series* they will read, the *inputs* they will model and the
*conventions* they will name them by —
deliberately, and in that order, because each is harder to retrofit than the one
after it. A domain model added after the code that uses it is a domain model
shaped by whatever was convenient at the time; a persistence layer added
afterwards is a schema shaped by whatever was already in memory.

The database schema anticipates that work: `trades`, `signals`,
`optimization_jobs`, `validation_results` and the rest exist and are queryable,
but nothing writes to them yet — including the engine, which returns its result
in memory. Module 022 does not write to them either: its reference storage is a
directory of canonical JSON files behind a `RecordStore` protocol, and a
relational implementation of that protocol is left for whoever needs one
([ADR-0030](adr/0030-experiment-tracking-is-module-022.md) §3).

Thirteen packages remain declared and documented with their scope and boundary
rules, and contain no implementation.

---

## Package implementation status

| Layer | Package | State |
|---|---|---|
| 0 kernel | `core` | implemented |
| 1 utility | `utils`, `architecture` | implemented |
| 2 domain | `domain` | **complete for Modules 001–002**, plus `BarChunk` from 006 ([ADR-0011](adr/0011-the-columnar-chunk-is-a-domain-type.md)) |
| 3 configuration | `config` | **complete for Modules 001–003** |
| 4 observability | `observability` | **complete for Modules 001 and 004** |
| 5 ports | `ports` | storage, market-data, experiment and repository contracts declared |
| 6 application | `quality` | **complete for Module 007** |
| 6 application | `sessions` | **complete for Module 008** |
| 6 application | `resampling` | **complete for Module 009** |
| 6 application | `instruments` | **complete for Module 010** |
| 6 application | `features` | **complete for Module 011** |
| 6 application | `indicators` | **complete for Module 012** |
| 6 application | `engine` | **complete for Module 013** |
| 6 application | `execution` | **complete for Module 014** |
| 6 application | `portfolio` | **complete for Module 015** |
| 6 application | `strategies` | **complete for Module 016** |
| 6 application | `datasets` | **complete for Module 017** |
| 6 application | `experiments` | **complete for Module 022** |
| 6 application | `validation` | **complete for Module 018** |
| 6 application | `statistics` | **complete for Module 019** |
| 6 application | `robustness` | **complete for Module 020** |
| 6 application | `optimization` | **complete for Module 021** |
| 6 application | `research` | **complete for Module 023** |
| 6 application | `ml` | **complete for Module 024** |
| 6 application | `knowledge` | **complete for Module 025** |
| 6 application | `memory` | **complete for Module 026** |
| 6 application | `agents`, `benchmarking`, `reporting`, `charting` | declared |
| 7 infrastructure | `infrastructure` | filesystem adapters implemented |
| 7 infrastructure | `database` | **complete for Module 005** |
| 7 infrastructure | `data` | **complete for Module 006** |
| 7 infrastructure | `monitoring`, `mt5`, `timeseries` | declared |
| 8 extensibility | `plugins` | implemented |
| 8 extensibility | `extensions` | declared |
| 9 composition | `bootstrap` | implemented |
| 10 interfaces | `interfaces` | CLI implemented; API declared |
| 10 interfaces | `sdk` | declared |

---

## Known limitations

**The encryption seam ships no cryptography.** `NullCipher` protects nothing and
reports `encrypts = False`; an encrypted value is refused while it is installed.
Key management and algorithm choice are deployment properties, and bundling a
primitive would bind every future deployment to it. See
[`aqrp/config/encryption.py`](../src/aqrp/config/encryption.py).

**Dynamic reload is manual, not watched.** `ConfigManager.reload` must be
called. A file watcher that swapped configuration mid-run would change a study's
parameters halfway through, which produces a number describing nothing.

**No configuration migrations exist yet.** `CONFIG_SCHEMA_VERSION` is 1 and
`aqrp.config.versioning.MIGRATIONS` is empty. The machinery is in place and
tested so that the first schema change is a two-line addition rather than a
design exercise under pressure. The *database* schema is at version 1 with its
initial migration applied and checksummed.

**PostgreSQL is implemented but unproven.** `PostgresDialect` generates correct
DDL, placeholders, upserts and pagination, and its output is unit-tested by
comparison against SQLite's. No live connection has been exercised, because no
driver is installed in the verification environment. `connect` fails with a
`DatabaseError` naming the package to install rather than an obscure
`ImportError`. Treat it as ready to try, not as tested.

**Payload fields cannot be queried.** Anything filtered, sorted or joined on
gets a real column; everything else lives in a JSON `payload` and is read back
whole. PostgreSQL's `JSONB` operators would support filtering it and SQLite's
would not, and a query that works on one backend and not the other is worse
than one that works on neither. See
[ADR-0008](adr/0008-hand-rolled-persistence-with-a-json-payload-column.md).

**No cross-table foreign keys.** Tables refer to each other by indexed domain
identifier. `integrity_check` sweeps for orphans and reports them instead. The
trade is deliberate — bulk-load ordering and partial archives — and is recorded
in ADR-0008 §3.

**Asynchronous logging can lose records on a hard kill.** The queue is bounded
and drops are counted and reported by `aqrp doctor`, but a `SIGKILL` discards
whatever is still queued. Off by default for that reason; production accepts the
trade.

**Memory figures are Unix-only.** `resource.getrusage` does not exist on
Windows, so `peak_memory_mib` is omitted rather than fabricated there. CPU time
and thread counts are available everywhere. Adding `psutil` would close the gap
and was rejected: a native extension to decorate a log line is a bad trade.

**One accounting model, and Module 015 kept it.** Balance is settled cash,
equity is balance plus unrealised, and margin is notional over leverage. At
`leverage = 1.0` this is a cash account, so one model covers both — but a
cash-equities account's *settled* cash does not fall when a position is opened,
and a report expecting it to will still be disappointed.
`PortfolioSnapshot.to_domain()` produces the cash-after-buying view for a
consumer that needs it.

**There is still no margin call.** An account reaching zero equity is recorded,
warned about, and allowed to continue so the rest of the series stays visible.
Module 015 *reports* a maintenance deficit (`MarginReport.is_deficient`) and
halts new risk past a drawdown or daily-loss threshold, but it liquidates
nothing: forced liquidation is a venue's decision and a strategy's response, and
a risk engine that closed positions on a flag would be trading.

**Stop-based portfolio limits cannot be enforced inside a run.** `RiskContext`
carries no stop loss, so `PortfolioRiskControl` refuses to be constructed with
`max_order_risk` or `max_portfolio_risk` configured, rather than passing every
order through a limit it cannot measure. Both are fully enforceable on the
standalone path. See
[PORTFOLIO_RISK.md §20](PORTFOLIO_RISK.md#20-known-limitations).

**Marking a very large book is expensive.** A portfolio snapshot builds an
immutable record per position, including the domain-model conversion; at 10,000
open positions that is about 0.21 s per mark. It is linear and measured, and
`PortfolioEngine.equity` is the cheap path for a caller that only needs the
number.

**No financing, borrow cost, dividend accrual or roll financing.** Module 014
names these as unmodelled and Module 015 can express them as `CashEvent` values,
but neither has a hook that fires on a bar where nothing trades. The gap is
unchanged and now has two modules pointing at it.

**The engine's own execution model still models no latency, no queue position
and no venue rejection.** `ImmediateExecutionModel` fills whatever the bar's
range allows, in full, with no delay. That is unchanged and deliberate: Module
014's `ReferenceExecutionModel` supplies latency, liquidity constraints and
venue refusals, and reproduces the Module 013 model exactly under its defaults.
Queue position remains unmodelled anywhere — a bar carries no book.

**A liquidity cap is per order, not a shared per-bar budget.** Two orders on the
same bar may each take the full participation cap, so a run with many
simultaneous orders in one instrument fills more than a single book would have
allowed. Keeping every cost model a pure function of order, bar and instrument
is Module 014's completion criterion and what makes re-costing possible; a
shared budget would make a fill depend on which other orders happened to exist.
The error is in the optimistic direction and is stated in
[EXECUTION.md](EXECUTION.md) §15.

**The engine's in-run cost view is three buckets, not five.** Module 014's fees
ride the commission channel and its market impact rides the slippage channel, so
`result.costs()` shows `commission` including fees and `slippage` including
impact. `recost` recovers the exact five-way split, and an integration test
asserts the two reconcile. Adding a fourth bucket would change Module 013's
asserted accounting identities to carry information already recoverable
([ADR-0019](adr/0019-module-014-extends-two-module-013-seams.md)).

**No per-bar cost accrual.** Overnight financing, borrow cost on a short,
dividend adjustments and futures roll financing accrue on bars where nothing
trades, and the engine has no hook that fires there. They are named in
`aqrp.execution.fees.UNAVAILABLE`, appear in every fee schedule's fingerprint,
and belong to Module 015.

**Sub-bar latency does not exist.** A bar series contains no path inside its
interval, so `LatencyModel` returns whole bars and a sub-bar delay costs one
whole bar, rounded up. On a daily series that is a day. A study needing
realistic latency needs intraday data, not a finer model.

**A market-impact coefficient is not shipped.** `LinearImpact` and
`SquareRootImpact` have no default `coefficient`. The functional forms are
published; the constants are venue-, instrument- and period-specific and must be
estimated from execution records the platform does not have.

**A protective stop does not go through the execution model.** Module 013
evaluates stops, targets and trailing stops in its own exit step, so Module
014's `GapPolicy` governs stop *orders* and not protective *levels*, which
always use the engine's conservative reading.

**A stop-limit order is tested against one bar.** The stop must trigger and the
limit must be touched within the same bar. With no path inside a bar there is no
way to know whether the limit was reachable *after* the trigger, and assuming it
was is the optimistic reading.

**Module 017 ships without its own test suite.** It was built as a deliberate
build-only phase: the implementation, the documentation and the architecture
record are complete, and the unit, integration, adversarial, look-ahead and
performance suites are deferred to the platform-wide validation pass that runs
once the remaining modules exist. Sixteen doctested examples across the package
execute and match, the four CLI commands were exercised end to end against a
real file, and every gate but coverage of `datasets` is green — but the module's
own behavioural suite does not exist yet, and its absence is a scheduling
decision rather than an assertion that the code is proved.

**A dataset build is not streaming.** Aligning every instrument and computing the
whole feature graph means a build's peak memory is the size of the dataset. Every
*read* of a built dataset is bounded — views, chunks, cursors and time windows
are all NumPy views. A study whose dataset does not fit builds it over a narrower
coverage with `DatasetSpec.narrowed`, which is a *different* dataset with a
different identity; that is the correct answer rather than a limitation dressed
up as one.

**Continuous futures must be prepared before they reach a dataset.** A
`DatasetSource.read` returns one series and `prepare_continuous` needs one
`ContractQuotes` per contract, so the futures path runs outside the builder and
its result is handed in through `InMemorySource`. The equity path — splits,
dividends and the thirteen corporate-action kinds — runs inside the builder from
a supplied `ActionSchedule`. Either way the adjustment is recorded in the
research snapshot.

**A higher timeframe's bar duration is nominal.** `TimeframeView` close instants
are the opening stamp plus `Timeframe.seconds`, so a session-anchored daily bar
that was nine hours on a half day is treated as twenty-four. The alignment stays
right-open and therefore cannot leak; it is conservative on a short day, in that
a coarse bar becomes visible slightly later than it strictly could.

**There is no `aqrp backtest` command.** Every other completed module ships CLI
commands; this one cannot, because a backtest needs a strategy and a strategy is
a Python object rather than a string. It arrives with Module 016.

**One domain model remains a specification rather than an implementation.**
`Strategy` describes; it does not compute. Its executable protocol arrives with
Module 016 — and the *engine's* strategy protocol, which is a different type with
a different job, is declared in `aqrp.engine.protocols`
([ADR-0018](adr/0018-the-engine-declares-the-protocols-it-consumes.md)). `Feature` is backed by `aqrp.features.FeatureSpec` and `Indicator`
by `aqrp.indicators.BoundIndicator`, which are the executable forms; the domain
models remain the *recorded* forms a stored experiment carries.

**Lunar holidays are not computed.** `XHKG` and `XSES` ship their solar-dated
closures only; Lunar New Year, Hari Raya, Vesak Day and the rest follow calendars
the platform does not implement. Both say so in their `notes`, and
`with_extra_holidays` is the supported way to add them per year. The Tokyo
equinox holidays are astronomical and are approximated to their long-run dates.

**One trading calendar per venue, not per product.** CME's complexes differ on
Good Friday and on the holiday-eve closes; the conservative full closure is used.
A deployment where that matters registers a product-specific calendar.

**A CFD has no venue of its own.** The platform models the underlying's hours and
records that an issuer's may be narrower. Inventing a broker-specific schedule
would be a fiction the results could not be corrected for.

**No parallelism within a single resampled series.** A series cannot be split
without first deciding where its buckets fall, which is the work; parallelism is
across series. The chunked mode is the answer for one large file, and it produces
identical bars.

**Monetary values are `float` in the domain.** Prices, quantities and P&L are
floats throughout, matching `Bar` and the numeric stack. The schema follows
suit: money columns are `REAL`, and `ColumnType.DECIMAL` exists for the
settlement figures that will need it. Quantisation with `Decimal` at settlement
is Module 015's responsibility — one representation with a single conversion
point rather than two meeting in the middle of every calculation.

**Streaming is exact only for bounded-window features.** An exponential average,
a running maximum and a cumulative sum depend on every earlier bar, so a chunked
build converges to the whole-series answer geometrically rather than matching it.
The five affected definitions declare `unbounded_memory` and
`FeaturePipeline.unbounded_features` lists them; a study that needs those exactly
builds the whole series.

**A difference-adjusted history can go below zero.** That is the documented cost
of the Panama method over a long series, and it is reported as a warning rather
than refused — refusing would silently force every caller onto the ratio method.
A logarithm or a percentage return over the affected stretch is undefined.

**Corporate actions must be supplied.** The platform ships no vendor feed and no
reader for one. `ActionSchedule` is the shape; obtaining the data is a
deployment's concern, and an unsupplied action is a series with an uncorrected
step in it that nothing can detect.

**Rolls need per-contract history, not a continuous file.** A vendor's
pre-stitched continuous series cannot be re-rolled, because the individual
contracts' prices and volumes are what a roll rule reads. A deployment with only
a stitched file can adjust it but cannot change its roll.

**The filesystem stores remain the artefact path.** `DocumentStore` and
`BlobStore` hold per-run artefacts; the database holds what must be queried
*across* runs. Neither replaces the other, and Module 006 will decide which
ingested data lands where.

**`research.max_workers` is not yet acted on.** Validated, and required to be
explicit in production and to be 1 in deterministic profiles, but no parallel
executor consumes it until Module 022. `resampling.parallel_workers` is acted on
today, across series.

**Lock files are hand-maintained in `pip-compile` format.** They pin the exact
versions these modules were verified against; `pip-tools` is not installed in
the verification environment, so `make deps-compile` is untested.

---

## Environment verified against

| | |
|---|---|
| Python | 3.12.10 (CPython) |
| Platform | Windows 11 |
| pydantic | 2.13.4 |
| PyYAML | 6.0.3 |
| typer / rich | 0.27.0 / 15.0.0 |
| numpy / pandas | 2.4.6 / 3.0.5 |
| pytest | 9.1.1 |
| ruff / mypy | 0.16.1 / 2.3.0 |

CI additionally runs the suite on Linux and macOS.

---

## Entry points for the next module

Module 027 (Autonomous Research Agents) begins from:

* `aqrp.memory.assemble_context` — the thing an agent actually needs before it acts. It
  returns a `MemoryContext` recording what was included, **what was excluded and why**,
  the selection policy, and the store's snapshot fingerprint, and it writes a `RECALLED`
  ledger event per included memory. An agent whose reasoning rests on an assembled context
  can be audited; one that queried the store directly cannot;
* `aqrp.memory.MemoryRetrieval` — one named method per retrieval dimension, every one
  taking the ordering as an argument. **Module 026 supplies no relevance and no place to
  put one** ([ADR-0036](adr/0036-memory-remembers-and-does-not-decide.md)): `MemorySortField`
  has thirteen members and all thirteen are fields the record carries, and
  `check_ordering_is_declared` refuses anything else. A relevance function belongs in
  `agents`, where it can be **named, versioned and recorded in the run manifest** — which
  is the whole reason it was kept out of the layer below;
* `aqrp.memory.MemoryEpisode` — an agent's propose → design → run → interpret → record
  cycle is an episode. `record()` appends events under caller-declared ordinals and
  `conclude()` takes identifiers of memories the agent wrote. **Nothing reads an episode
  and produces a conclusion**, so an agent's conclusions stay attributable to the agent;
* `aqrp.memory.MemoryGrounding` and `check_grounding` — an agent's inferences are
  `INFERRED` and stay that way. Claiming `OBSERVED` needs an author and a source, and
  `ActorKind.AGENT` exists so the author can be the agent by name;
* `aqrp.memory.WorkingMemory` — the bounded set an agent carries within a run, with
  declared capacity and deterministic eviction. §8's "do not allow an implicit *AI decides
  what to remember* policy" is the constraint an agent inherits, not one it may relax;
* `aqrp.memory.MemoryConsolidator` and `aqrp.memory.promote_to_knowledge` — the path from a
  run's episodic memory to a durable knowledge claim, with the content supplied at every
  step and the provenance refusing to be built without its sources;
* `aqrp.memory.MemoryLedger` — every recall an agent made is on the record, in order, with
  the reason. An agent's action is auditable because the memory it acted on is;
* `architecture.yaml` — set module 027's `status` to `in_progress`. Note that both
  `knowledge` (025) and `memory` (026) forbid `agents`: the agent layer calls down into
  both and neither can ever reach back into it.

---

Module 023 (Machine-Learning Layer) begins from:

* `aqrp.experiments.ExperimentTracker` — every fit is a run, every model is an
  artefact, and the seed, feature fingerprint and data window the module's own
  completion criteria demand are the reproducibility envelope this module already
  defines. A second, private recording mechanism inside `ml` is the thing
  [ADR-0030](adr/0030-experiment-tracking-is-module-022.md) moved the ordinals to
  prevent;
* `aqrp.experiments.ArtifactType.GENERIC` and the `producer_module` field — a
  serialised model is recorded as a *reference* with the digest its own trainer
  computed, because Module 022 never opens an artefact's payload;
* `aqrp.datasets.SplitSpec` and `SplitPlan` — purged and embargoed splits already
  resolved against a real timeline, which the criterion "splits are purged and
  embargoed by construction" should reuse rather than reimplement;
* `aqrp.optimization.searchers.base` — the ask/tell protocol Bayesian
  optimisation arrives through. The surrogate is Module 023's; the search loop
  stays in Module 021, which may not import `ml`
  ([ADR-0029](adr/0029-optimisation-searches-and-records-every-candidate.md) §6);
* `architecture.yaml` — set module 023's `status` to `in_progress`. Note that
  `experiments` (022) forbids `ml`: the archive records a fit and can never start
  one.


Module 018 (Performance Statistics) begins from:

* `aqrp.engine.result.BacktestResult` — the equity curve as columns, the three
  ledgers, and the manifest that identifies the run. Every statistic Module 018
  computes is a function of these and of nothing else, which is what lets a
  recorded result be re-measured without being re-run;
* `aqrp.engine.metrics` — the core figures the engine already computes because
  it cannot return a result without them. Module 018 extends rather than
  replaces them, and each new metric must publish its annualisation convention
  in its own metadata rather than in prose;
* `aqrp.strategies.StrategyRun` — the pairing of a result with the strategy's
  own journal. A trade statistic answers "what happened"; the journal answers
  "what was wanted and refused", and a statistics layer that reported only the
  first would make a rule whose every order was declined look like a rule that
  never signalled;
* `aqrp.portfolio.DrawdownTracker` and `DailyRiskTracker` — drawdown and daily
  loss already computed under stated conventions. Module 018 must reuse them
  rather than growing a second definition of a peak;
* `architecture.yaml` — set module 018's `status` to `in_progress`. `statistics`
  is forbidden to `engine`, `execution`, `portfolio`, `strategies` **and**
  `datasets`, and not the other way round.

Module 020 (Strategy Validation & Robustness) additionally begins from
`aqrp.datasets.SplitSpec` and `SplitPlan`: the purge and embargo abstraction is
already there, resolved deterministically against a real timeline and refused
outright when a purge is narrower than a label horizon. Combinatorial purged
cross-validation, walk-forward windows and nested schemes are Module 020's to
*build on* that, not to reimplement.

Module 017 left nothing open and closed nothing that was. It named five
limitations rather than working around them: the *build* is not streaming
(every read of a built dataset is bounded, and a study whose dataset does not fit
narrows the specification, which correctly produces a different dataset);
continuous futures must be prepared outside the builder, because a source read
returns one series and `prepare_continuous` needs one per contract; corporate
actions are supplied rather than fetched, inherited from Module 010; a higher
timeframe's bar duration is nominal, which is conservative rather than leaky;
and a forward fill cannot tell a closure from an outage, which only the `present`
column distinguishes. All five are recorded in
[DATASETS.md §17](DATASETS.md#17-known-limitations).

Module 016's one open decision is now moot for datasets and still open for
strategies: where a **multi-output feature's** extra columns are declared.
Module 017 reads them from the built frame's own metadata rather than from a
declaration, which works because it computes before it describes; Module 016
cannot, because it must restrict a context before anything is computed.

Two limitations inherited from earlier modules remain open: `RiskContext`
carries no stop loss — though a Module 016 rule now *does* declare its stops, so
the standalone `PortfolioEngine.evaluate` path can be given them — and Module
014's four holding costs still have no per-bar accrual hook.

See [`ROADMAP.md`](ROADMAP.md) for its deliverables and completion criteria, and
[`DEVELOPMENT_WORKFLOW.md`](DEVELOPMENT_WORKFLOW.md#7-adding-a-module) for the
shape of starting one.
