# Architecture

This document explains the structure of the platform: what each layer is for,
what it is forbidden to do, and what would go wrong without it. The structure
itself is declared in [`architecture.yaml`](../architecture.yaml) and enforced
by `aqrp architecture check`, `scripts/check_architecture.py`, a pre-commit hook
and `tests/architecture/`. This document is the reasoning; the YAML is the law.

---

## 1. The problem this shape solves

A quantitative research platform fails in characteristic ways, and each layer
here exists to make one of those failures structurally impossible rather than
merely discouraged.

| Failure mode | What makes it impossible here |
|---|---|
| A backtest silently uses future information | Time is injected; during simulation "now" is the current bar's timestamp |
| A daily bar is an hour out of phase for half the year | Calendar boundaries come from a local date in a stated zone, never from dividing the epoch |
| A session-conditional result measures the wrong session | Sessions are rules in a named zone; every conversion happens in one place, and the two ill-defined local times are resolved by policy |
| A result cannot be reproduced | Configuration is fingerprinted; seeds are derived from a recorded root; a manifest is written before work starts |
| Research code cannot be tested without a database | The application layer talks only to `ports`; adapters are substituted with in-memory doubles |
| A vendor change ripples through the codebase | Vendor code exists only in `infrastructure`, behind a port |
| The architecture decays | The contract is executable and runs on every commit |
| A misconfiguration is discovered hours into a run | Configuration is validated at start-up; unknown keys are errors |
| Extension code silently changes results | Plugins are recorded in the run manifest; by default a plugin failure aborts start-up |

---

## 2. The layer stack

Eleven layers, numbered from the dependency-free kernel outward to the delivery
edge. **A layer may import only from layers below it**, and only those it names
explicitly in `may_import`.

```mermaid
graph TD
    L10["10 · interfaces<br/><i>cli · api · sdk</i>"]
    L9["9 · composition<br/><i>bootstrap</i>"]
    L8["8 · extensibility<br/><i>plugins · extensions</i>"]
    L7["7 · infrastructure<br/><i>data · database · monitoring · mt5 · timeseries</i>"]
    L6["6 · application<br/><i>research · strategies · engine · …</i>"]
    L5["5 · ports<br/><i>protocols</i>"]
    L4["4 · observability<br/><i>logging · metrics · timing</i>"]
    L3["3 · configuration<br/><i>config</i>"]
    L2["2 · domain<br/><i>value objects</i>"]
    L1["1 · utility<br/><i>utils · architecture</i>"]
    L0["0 · kernel<br/><i>core</i>"]

    L10 --> L9
    L9 --> L8
    L9 --> L7
    L8 --> L6
    L7 --> L5
    L6 --> L5
    L6 --> L4
    L5 --> L2
    L4 --> L3
    L3 --> L1
    L2 --> L1
    L1 --> L0
```

### Layer 0 — kernel (`core`)

Primitives every other layer may speak: the error taxonomy, `Result`,
identifiers, deterministic seeding, the `Clock` abstraction, component
lifecycle, the registry and the dependency-injection container.

**Imports nothing from `aqrp`.** The moment the kernel depends on configuration
or logging, every module in the platform inherits that dependency, and unit
tests stop being unit tests. It also contains **no domain knowledge** — nothing
here knows what a price is.

*Without it:* each subsystem invents its own error type, its own notion of
"now", and its own way of wiring dependencies, and none of them compose.

### Layer 1 — utility (`utils`, `architecture`)

Pure helpers: paths, time, hashing, serialisation, text, collections, dynamic
import — plus the platform's own structural verifier. The test for membership:
*could this be lifted into a standalone library without dragging a platform
concept with it?*

*Without it:* every layer grows a private `_utils.py`, and three subtly
different deep-merge implementations decide configuration precedence
differently.

### Layer 2 — domain (`domain`)

The quantitative model: `Instrument`, `Timeframe`, `Bar`, `BarSeries`, and the
closed enums of the trading vocabulary. Every type is frozen and validates at
construction, so an object either exists and is valid or was never built.

*Without it:* bars are dicts, `"1h"` and `"H1"` become two cache keys for one
dataset, and a bar whose open lies outside its range reaches an optimiser and
produces a plausible, wrong answer.

### Layer 3 — configuration (`config`)

Layered resolution, typed validation, provenance and fingerprinting. Deliberately
below observability, because the logging topology is built *from* validated
configuration. Configuration therefore never logs — a config layer that logged
would need logging configured before configuration could be read.

*Without it:* settings are read from `os.environ` at point of use, no run can
state what configuration produced it, and a typo is discovered at hour three.

### Layer 4 — observability (`observability`)

Logging, metrics and timing. Instrumentation is *injected, never imported*: a
component receives a logger factory and a metrics registry rather than reaching
for a global, which is what lets a test assert on what a component reported.

Six channels separate output with different readers at the source. Records carry
ambient context — run, experiment, correlation — on context variables rather
than on function signatures, so an identifier threaded through forty call sites
is threaded through none. Crash reports capture the state a terminal no longer
has once the process is gone.

*Without it:* a long run is a black box, and "why did this take nine hours?"
has no answer.

### Layer 5 — ports (`ports`)

Protocols the application layer depends on and the infrastructure layer
implements. **This is the inversion point of the architecture.** Ports are
`typing.Protocol` classes, so an adapter satisfies one structurally, without
importing this package and without inheriting from platform code.

Guarantees live in the protocol, not in any implementation: half-open time
ranges, no look-ahead, idempotent deletes.

The ports are deliberately *narrower* than their implementations. A port is a
statement about what callers need, not a mirror of what the adapter offers:
`ReadRepository` has five methods, while the concrete repository has thirty.
Bulk upsert and duplicate detection are operational concerns, and putting them
in the port would oblige every in-memory double to implement them.

*Without it:* research code imports a database client, and no study can be
tested without one.

### Layer 6 — application

Every quantitative capability: data quality, the engine, execution and cost
models, portfolio accounting, strategies, research datasets, indicators,
features, optimisation, validation, statistics, ML, research orchestration,
agents, knowledge, memory, experiments, research, benchmarking, reporting and
charting.

Talks to the outside world exclusively through `ports`.

Eleven substantial members today, and all of them are here for one reason: each
answers a question that is a *judgement about markets* rather than an I/O
concern, and each must be usable against a series from any source - including one
an application assembled itself.

`quality`: eleven rules that judge a series and a pipeline that repairs what can
be repaired. Placing it here is what forced `BarChunk` into the domain layer
([ADR-0011](adr/0011-the-columnar-chunk-is-a-domain-type.md)): layer 6 may not
import layer 7, and the checker said so before a human did.

`sessions`: when markets are open, in whose clock, and what part of the trading
day a bar belongs to. Calendars as rules rather than tables; the two ill-defined
local times resolved by stated policy; and a vectorised labelling path, because
labelling seven million bars against eleven sessions one at a time takes minutes
and is therefore never done.

`resampling`: converting between timeframes, with the provenance to prove what
each output bar was built from. It sits above `sessions` inside the layer -
permitted, because layer 6 declares `allow_intra_layer` - and the dependency is
strictly one-directional: a daily bar needs a timezone and sometimes a session,
and no session needs a resampler.

`instruments`: what an instrument's price history *means* over twenty years -
which contracts a continuous futures series is stitched from, what a split does
to an equity's past, and what the series is called after the company changes its
name. It is here rather than in layer 7 because roll policy and adjustment
policy are judgements about markets and must be applicable to a series an
application assembled itself; the *store* those series live in is a layer-7
concern and is Module 035's
([ADR-0013](adr/0013-split-the-instrument-lifecycle-module.md)).

`features`: the vectorised kernels, the dependency graph and the catalogue that
turn bars into model inputs, with the specification fingerprinted so a feature
set is reproducible from a record. `indicators` sits above it inside the layer,
not below: an indicator is a named feature with a published convention, and
building the conventions first would have grown a second implementation of every
rolling computation
([ADR-0014](adr/0014-features-before-indicators.md)).

The edge is more than a permitted import. Every indicator registers its
computation *in* the feature registry, under a reserved factory family, so the
dependency ordering, the composed warm-up, the byte-bounded cache, the three
execution modes and the leak check exist once rather than twice - and an
indicator composes with a feature through the same graph that orders two
features ([ADR-0015](adr/0015-indicators-are-bound-features.md)). What
`indicators` adds is the part that is genuinely its own: the seeding rules, the
published defaults, the reference values that prove them, and a bar-at-a-time
path that replays the vectorised computation over a bounded buffer rather than
reimplementing it as a recurrence
([ADR-0016](adr/0016-the-incremental-path-is-a-bounded-replay.md)).

`engine`: the replay loop, and the layer every future research module will take
its numbers from. That position is what shapes it. It is forbidden to import any
of those modules — including the members of its own layer numbered after it,
which the layer table would otherwise permit — so the strategy and
execution-model protocols it consumes are declared *by it*, and Modules 014 and
016 will satisfy them
([ADR-0018](adr/0018-the-engine-declares-the-protocols-it-consumes.md)). The
consumer owning the interface is the ordinary reading of dependency inversion;
what makes it non-negotiable here is that `ports` may not name a layer-6 type,
so filing the strategy protocol there would drag a mutable, single-bar-lifetime
context down into the immutable domain layer.

It reaches `sessions`, `resampling`, `instruments`, `features` and `indicators`
inside the layer and market data through `ports`, and it never reads a file: a
backtest and a live loop differ in their adapter, not in their engine. See
[boundaries](#boundaries-the-prohibitive-rule),
[ADR-0017](adr/0017-the-backtest-engine-evaluates-and-does-not-search.md) and
[`BACKTEST.md`](BACKTEST.md).

`execution`: the catalogue satisfying those protocols — spread, slippage, market
impact, commission, fees, liquidity, latency and the fate of an unfilled
remainder. It imports `engine` and the reverse is forbidden, which is the
direction ADR-0018 declared. It carries its own boundary for the same reason the
engine does: an execution layer that could reach a research module could choose
its cost assumptions to suit the strategy being evaluated, and a cost model
selected to flatter a result leaves no trace in an equity curve. It holds no
portfolio state, so every model is a pure function of order, bar and instrument
— which is what lets a recorded order stream be re-priced under a different
broker without re-running the strategy. See [`EXECUTION.md`](EXECUTION.md),
[ADR-0019](adr/0019-module-014-extends-two-module-013-seams.md) and
[ADR-0020](adr/0020-a-partially-filled-remainder-follows-its-time-in-force.md).

`portfolio`: the book of record and the gate in front of it — positions, capital,
exposure, leverage, margin, drawdown, daily loss, thirteen configurable limits
and four risk states. It reuses Module 013's accounting engine rather than
writing a second one, and satisfies its `RiskControl` and `PortfolioObserver`
protocols. It carries its own boundary, and the argument is sharper than the
execution layer's: a cost model chosen to flatter a result leaves no trace in an
equity curve, and a *limit* relaxed to admit the trade it was about to refuse
leaves no trace anywhere — the run simply looks like one that was never near its
limits.

Its position above `execution` is a real dependency direction rather than an
ordinal: `execution` may not import it, precisely because holding no portfolio
state is what makes a recorded stream re-costable. Risk is evaluated on the
*projected* portfolio — current state plus proposed order — because a rule that
read only the current state would permit its own limit to be exceeded exactly
once. The one Module 013 seam it needed is one protocol and one defaulted request
field ([ADR-0021](adr/0021-the-engine-notifies-a-portfolio-observer.md)). See
[`PORTFOLIO_RISK.md`](PORTFOLIO_RISK.md).

`strategies`: the layer where a trading idea is finally written down, and the
narrowest one here. It turns what was knowable at an instant into an order
*intent* and stops. Every rule declares its universe, its typed parameters and
the indicators and features it reads, and from that declaration the warm-up is
composed, the run's columns are built, the context is restricted and the
configuration's identity is derived — including the version of every Module 012
convention the rule reads, so a change to what "RSI(14)" means changes the
strategy. It is the only member of the layer that reaches five others
(`features`, `indicators`, `engine`, `portfolio`, `sessions`) and it
reimplements none of them: there is no rolling arithmetic, no calendar, no sizing
formula, no accounting and no cost model in the package, each asserted by reading
its syntax tree.

It carries the layer's fourth boundary, and the argument is different in kind
from the three below it. Modules 014 and 015 could distort *how a rule was
measured*; a strategy layer that could reach a search module could distort *what
the rule is*, and a rule selected from ten thousand candidates is
indistinguishable in every artefact the platform produces from a rule somebody
wrote down. The one Module 013 seam it needed is a hook the engine had already
declared and never called
([ADR-0022](adr/0022-the-engine-calls-the-fill-hook-it-declares.md)). See
[`STRATEGIES.md`](STRATEGIES.md) and
[ADR-0023](adr/0023-a-strategy-is-declared-not-discovered.md).

`datasets`: the join between "one series" and "a body of evidence". Everything
below it answers a question about a single instrument's history; everything above
it asks a question about a body of evidence, and all four of those modules -
validation, ML, experiment tracking, research orchestration - need the same
answers to the same six questions. So alignment, missing data, adjustment,
warm-up, feature/label separation and splits are decided *once*, here, and
recorded in a specification that fingerprints the version of every Module 012
convention it reads. It computes nothing: the read is a protocol's, the
adjustment arithmetic is Module 010's, and every feature, indicator and label is
one Module 011 graph resolved through Module 012's registry.

`validation`: the quality-control layer between a built dataset and everything
that would draw a conclusion from it. It answers one question - can this dataset
be trusted for the intended research purpose? - as seventy-seven composable rules
across fourteen families, each producing typed findings rather than sentences,
graded by a named profile, ordered deterministically, and gated by an explicit
`require_valid()` that fails closed. It computes nothing: the calendar is Module
008's, the adjustment record is Module 010's, the feature metadata is Module
011's and 012's, and the dataset is Module 017's. What it owns is the join
between what was declared, what was recorded and what actually arrived.

It carries the layer's sixth boundary, and it is Module 017's argument applied
one layer up: a validator that could read a backtest result could have its
thresholds moved until it certified whatever made money, and a threshold fitted
to a return series is indistinguishable in every artefact from one somebody wrote
down in advance. It is therefore forbidden the four evaluation layers below it,
the performance statistics beside them, and every research module above it. Its
ordinal required inserting a module and renumbering seventeen planned ones, and
moving the planned robustness module off the `validation` package it had reserved
([ADR-0026](adr/0026-data-validation-is-module-018.md)). See
[`VALIDATION.md`](VALIDATION.md).

`statistics`: the measurement layer. It turns a completed result into 137 typed,
deterministic performance statistics - returns, risk, the whole drawdown path,
risk-adjusted ratios, trade and distribution statistics, exposure, recorded costs
and an optional benchmark comparison - each declaring its own definition, unit,
inputs and version. It computes nothing anybody else owns: the result is Module
013's, the recorded economics are Module 014's, the trades are the domain's, and
the calendar a session grain would need is Module 008's and is therefore not
derived here. What it owns is the arithmetic, and the conventions that arithmetic
is meaningless without.

Three of its rules are worth stating at this level, because every layer above
inherits them. **No convention has a default**: annualisation begins *undeclared*
and every annualised metric is undefined until a caller names 252, 8 760 or a
calendar-time basis by name. **A missing number is never a zero**: `UNDEFINED`
(the mathematics has no answer) and `NOT_APPLICABLE` (the source never held the
input) are separate statuses, and a zero denominator produces a status rather than
an infinity. **Recorded economics are analysed, never re-modelled**: a cost
component a result did not record is absent, not `0.00`.

It carries the layer's seventh boundary, and it was the first to run solely
upward ([ADR-0027](adr/0027-performance-statistics-measure-and-do-not-rank.md)).
See [`STATISTICS.md`](STATISTICS.md).

#### Module 020 - strategy validation and robustness

`aqrp.robustness` asks whether a completed result stays credible under
perturbations **the caller specified**. Twenty-one checks across fifteen
dimensions, each applied to explicitly written scenarios; three derivation
primitives that never touch their input; every number from Module 019 and every
cost from Module 014 or from what the source recorded.

Four of its rules are worth stating at this level. **Every perturbation is a value
the caller wrote down** - there is no `sweep`, `grid` or generator API, so a
scenario nobody specified cannot exist. **No perturbation can see a measurement**,
which is what makes the first rule enforceable rather than merely requested.
**Provenance is recorded and an undeclared one is not assumed innocent** - a
scenario chosen after the performance was seen is never counted as independent
evidence. **There is no score and no default threshold**, because a single summary
number can be sorted and a layer that sorts strategies is a selection mechanism.

Two limitations travel in every result document rather than only in the
documentation: no multiple-testing correction is applied, and no significance
claim of any kind is made.

It carries the layer's eighth boundary
([ADR-0028](adr/0028-robustness-validates-and-does-not-search.md)).
See [`ROBUSTNESS.md`](ROBUSTNESS.md).

#### Module 021 - optimisation engine

`aqrp.optimization` is the first module in the platform that is **allowed** to
search, and its whole design follows from what that permission costs. It
orchestrates the layers below it - Module 016 for the rule, 013/014/015 for the
evaluation, 017 for the split vocabulary, 018 for the data gate, 019 for every
number and 020 for the robustness gate - and it reimplements none of them.

Five of its rules are worth stating at this level. **The declared domain is never
widened**: a grid enumerates exactly the parameters, bounds and steps somebody
wrote down - no refinement pass, no zoom into a promising region - and a real
interval with no step is refused rather than silently discretised. **An
objective's direction is declared, never inferred**: Module 019's `direction`
field is renderer metadata and nothing here branches on it. **Constraints are
judged apart from objectives**, so no penalty coefficient exists anywhere and a
metric the run could not measure never satisfies a constraint. **A held-out
segment is refused at specification time**, before a candidate exists, and is not
even measured under the default access policy - `SplitRole.is_selection_surface`,
which Module 017 wrote for this purpose, is what decides. **Nothing is
discarded**: duplicates, invalid configurations, failures, timeouts and infeasible
candidates all appear in the result with their stage and their reason, because the
trial count is the input to every correction the layers above it will apply.

The searcher protocol is ask/tell so that adaptive, population and multi-fidelity
methods can be added without the engine changing; Bayesian optimisation is
deliberately *not* here, because a surrogate is a fitted model and models belong to
Module 023.

Two limitations travel in every result document: no multiple-testing correction is
applied, and no significance claim of any kind is made.

It carries the layer's ninth boundary
([ADR-0029](adr/0029-optimisation-searches-and-records-every-candidate.md)).
See [`OPTIMIZATION.md`](OPTIMIZATION.md).

`experiments`: the recording layer, and the platform's witness. It holds the
research record — the specification, the run and its lifecycle, every artefact,
the lineage between them, the reproducibility envelope and the notes people wrote
— under identifiers that are digests of content and contain no clock, no random
token and no machine address, so identical inputs produce identical identifiers
anywhere.

Its boundary is the widest in the platform and it is the only one that points
*downward* as well as upward. Modules 019, 020 and 021 are each permitted the
evaluation layers beneath them because reading completed evidence is their job;
this module is denied them because it never reads evidence at all. Every result
arrives as a canonical payload the caller produced by calling `describe()` on it,
which is what makes the module structurally incapable of invoking the work it
records. A recorder that can invoke a search can decide which searches exist, and
a study the archive proposed is indistinguishable in every artefact from one a
person planned. What is left to it — the kernel, the utilities, the domain model,
configuration, observability and `ports` — is exactly enough to fingerprint a
payload, validate it and store it, and not enough to produce one.

Three things follow, and each is enforced rather than advised: `COMPLETED` is
reachable only from `RUNNING`, so a failed run can never be re-recorded as a
successful one; a finalised record is immutable and a correction is a new version
naming the one it supersedes; and comparison returns differences and never a
ranking, because an ordering computed over the whole archive is a selection with
no trial count behind it.

It carries the layer's tenth boundary
([ADR-0031](adr/0031-module-022-records-research-and-does-not-perform-it.md)).
See [`EXPERIMENTS.md`](EXPERIMENTS.md).

`research`: the orchestration layer, and the top of the application layer. It takes
a formally declared `ResearchPlan` — objective, dataset and version, validation
requirements, strategy source, parameter source, execution, portfolio, statistics,
robustness and optimisation configuration, stages, dependencies, budget, seeds,
stopping conditions and artefact requirements — and executes it by calling the
modules beneath it in one deterministic order, under a declared budget, with a
complete record of what happened.

Its boundary is shaped like Module 021's rather than like the eight below it. What
it forbids is not *calling* a research module — orchestrating them is precisely its
job, and it is permitted every evaluation and research layer beneath it, up to and
including the optimiser and the recording layer — but *originating* the research.
It never generates or mutates a strategy, never generates, widens, expands or
samples a parameter set, never ranks, scores or selects a result, never fits a
model, never decides a profitability threshold, and never alters a plan to improve
what it produced. Every alternative it runs was supplied as a declared branch; every
stage it runs was declared as a step.

That prohibition cannot be enforced by the import checker alone, because at least
six of the thirteen forbidden capabilities need no import: building a parameter grid
is a nested loop, and ranking is a sort with a key. So it is enforced three times
over — a plan is checked before it runs, every call into Module 021 is checked at the
moment it is made, and the package's own public surface is walked for a callable
whose name claims a capability it must not have. The third is exposed as
`aqrp research verify` and is proven to fail, because a guard that has never been
observed to fail is not known to be a guard.

Four things follow, and each is enforced rather than advised: no configuration is
implicit, so a stage whose section the plan never declared is refused before anything
runs; the execution order is a function of the graph alone, so a run at width four
and a run at width one produce identical identities, artefacts and ordering; a stage
may read only the outputs of steps it declared a dependency on, so the lineage is a
complete account rather than a plausible one; and no failure is ever converted into a
success, because `COMPLETED` is reachable only from `RUNNING` in both of its state
machines.

It carries the layer's eleventh boundary
([ADR-0033](adr/0033-orchestration-executes-a-plan-and-does-not-discover-one.md)).
See [`RESEARCH.md`](RESEARCH.md).

`ml`: the modelling layer, and the first module in the platform that *fits* anything.
Every module before it computes something determined by its inputs; a model has
parameters chosen by looking at data, and that changes the shape of the risk.

Its boundary therefore points **downward** as well as upward, like Modules 017 and 018
and unlike Modules 019 to 021 — and the downward half is the substantive one. A
modelling layer that could import the backtest engine, the statistics engine or the
robustness engine could have a feature set, a hyperparameter or a decision threshold
chosen because of what it did to a P&L. Every artefact would look identical: the same
dataset identity, the same seed, the same recorded configuration. Nothing anywhere would
say the configuration was reached by looking at the answer.

Upward it may not search. Twelve capabilities are forbidden by name — hyperparameter
search of any kind, automated tuning, generating or expanding a configuration space,
selecting a best model, ranking models, feature selection that changes the fit, reading a
trading result, deciding a threshold from a metric, generating a strategy, rule or
parameter set, running an autonomous loop, modifying a research plan. Each is a *search*,
each produces a trial count, and a search that does not record its trial count is not
auditable. That is Module 021's discipline and none of this module's.

Three things follow, and each is enforced rather than advised: a specification carries
values and never a domain, so expanding one is impossible rather than discouraged; a
transform learns from the training partition alone and records which partition it learned
from; and a metric that cannot be computed returns a status rather than a number, because
`0.0` for an undefined metric is how a nonsense figure reaches a report and stays there.

`knowledge`: the storage layer for what the programme has learned, and the first module
in the platform that stores a **claim** rather than a measurement. A backtest result is
what the replay produced; "feature X carries no signal after costs" is something a person
asserts, on evidence, and it can be wrong.

Its boundary is the widest in the platform — the entire application layer, downward and
upward alike — but the argument that makes it necessary is not the usual one about
imports. The dangerous thing a knowledge base does is not *call* something; it is
*conclude* something from the records it already holds, and there are exactly three doors.
Relevance: the moment retrieval returns "the best matches first", the base decides which
of the things it holds a researcher sees, silently, forever. Conflict resolution: prefer
the recent, prefer the larger sample, prefer more supporting evidence — each defensible
somewhere, each wrong elsewhere, and each once encoded applied to every disagreement the
base ever holds. Automatic labels: a base that could compute a quality label would
eventually promote a claim to `VERIFIED` because the arithmetic was satisfied, at which
point nobody can be asked what they checked.

All three are worse than ordinary research bias because they leave no trace. An
over-fitted strategy at least has a suspicious equity curve; a base that quietly ranked,
quietly resolved and quietly promoted produces records that look exactly like records a
careful person wrote.

So it does none of them. `SortField` has nine members and each is a field the record
carries, so an ordering built from them cannot be a relevance score — and the assurance
label added in 2026 deliberately is *not* among them, so it cannot become one either.
`ConflictState` has `OPEN` and `DORMANT` and no `RESOLVED`. `check_quality_label` refuses an unattributed
promotion. And the package imports `aqrp.core` and `aqrp.utils` and nothing else from the
platform: every reference to another module's work is an opaque identifier, which is what
keeps a neutral record neutral.

It carries the layer's thirteenth boundary
([ADR-0035](adr/0035-knowledge-is-stored-and-not-concluded.md)).

**Extended on 2026-08-24** against a revised knowledge-engine contract that arrived
numbered "Module 028" — an ordinal already spent on *Reporting & Charting*. It was
implemented as an extension of Module 025 rather than a renumbering or a second package
([ADR-0039](adr/0039-the-knowledge-base-gains-a-claim-model.md)), on the precedent
ADR-0037 set for the memory engine. It added a structured claim with a
subject/predicate/object and a six-state lifecycle every move of which requires a named
author and a reason; an evidence *stance* on its own `kx-` register, so the same table
cited for and against one claim stays two records; three kinds of time kept apart from
the record's creation time; a **categorical** assurance label, because `confidence` has
been a forbidden name fragment here since the module shipped and an ordered one would be
ranking by the back door; and a quality report over eleven named defects that repairs
none of them. No existing identifier changed and no refusal was relaxed.

See [`KNOWLEDGE.md`](KNOWLEDGE.md).

`memory`: what the programme has *been through*, as distinct from what it knows. A
knowledge item is a claim somebody stands behind; a memory is a record that something
happened, was tried, was decided or was left open — and most memories never become
knowledge and should not. The value of "we tried ridge on 40 raw features in run 118
and it went nowhere" is not that it is true about the world; it is that somebody does
not spend the week again.

Four properties make it a separate package rather than a second record type in the
knowledge base: memory is **scoped** to a lifecycle, **bounded** by capacity,
**expiring** by policy, and **episodic**. A knowledge base with any of the four would
be broken — a retention policy on a knowledge item would eventually delete a finding
because a session ended.

Its boundary is Module 025's with exactly one package removed. `knowledge` is
permitted, because memory consolidates *into* the knowledge base and a memory layer
denied that import would grow a second knowledge store; the import is confined to
`aqrp.memory.knowledge_link`, the only module in the package that names
`aqrp.knowledge`, so the whole dependency is auditable by reading one file. It is the
first import edge between two application packages in the platform, and it runs one
way: Module 025's own boundary forbids it `memory`.

What it refuses is *deciding*, and the list is longer than the knowledge base's because
a memory engine is the natural home for exactly the machinery a research platform must
not have. Five doors open by themselves if nobody nails them shut. **Relevance** — the
obvious design for a memory layer feeding an agent is "return the most relevant
memories", and every version of it means the engine decides what the agent sees.
**Deciding what to remember** — a bounded set has to drop things, and the moment the
rule is anything but a declared priority and a declared ordinal, the memories it drops
are by construction the ones nobody notices are missing. **Inference laundering** — an
inference and an observation can have identical content, so a store that let the
grounding be edited would quietly convert guesses into observations. **Automatic
conclusions** — read an episode's events, write the lesson, and the lesson is cited as
though a person stood behind it. **Reading a success as a result** — one step from
"these are the things that work" to a ranking, and one more to a strategy.

So it does none of them. `MemorySortField` has thirteen members and each is a field the
record carries. Grounding is part of the version identity and `check_grounding` refuses
an unwitnessed `OBSERVED`. Eviction is `(priority, sequence, identity)` and expiry runs
from a `RetentionState` the caller supplies, so nothing here reads a clock. An assembled
context records what it **excluded** and why, and none of the seven reasons is "not
relevant enough".

Extended on 2026-08-24 against a revised memory-engine contract
([ADR-0037](adr/0037-the-memory-engine-vocabulary-is-extended-not-replaced.md)), which
arrived headed "Module 027" — the ordinal this platform gives to autonomous agents, and a
capability the revision itself forbids the memory engine. It was extended in place rather
than renumbered or duplicated. The additions widen what a caller may *record* and never
what the engine may conclude: sixteen memory types instead of eleven; relationships as
first-class `mn-` edges that refuse blank endpoints, forbidden self-relations, incompatible
duplicate edges and cycles under the six roles that run one way — **repairing none of
them**; a rejection record with **no method that returns the survivors**; an experience
record with **no `conclusion` field**; a failure record whose `recurrence_count` the caller
supplies and nothing maintains; and four more forbidden name fragments — `optimal`,
`profitab`, `recommend`, `winner`. The boundary itself needed no edit.

It carries the layer's fourteenth boundary
([ADR-0036](adr/0036-memory-remembers-and-does-not-decide.md)).

`agents`: the loop that makes the platform autonomous, and the module the previous
twenty-six were shaped to make safe. Every boundary from ADR-0020 onward says *this
layer does not decide*, because something eventually has to and the bet is that it
happens in one place where it can be audited. **This is that place**, and the danger is
not what it imports.

Its boundary permits three application packages — `research`, `knowledge`, `memory` —
and denies every other one. The agent cannot run a backtest, call the optimiser, fit a
model or touch a dataset, **because everything it does must survive being written down
as a `ResearchPlan` first**. It therefore inherits Module 023's budget, DAG, seeds,
checkpoints, cancellation and lineage for free: the audit trail is not something the
module adds, it is something it cannot avoid.

Six doors are nailed shut, each refusing and none repairing: lowering the bar (a frozen
charter, checked on every design), hidden search (an append-only proposal ledger that
counts discards), retrying until significant (bounded by the charter, counted at
submission), post-hoc rewriting (the hypothesis fingerprinted before the run, with the
metric inside it), unattributable conclusions (no path to `OBSERVED`), and abandoning a
study after seeing it — the sixth, which surfaced during the build. It carries the
layer's fifteenth boundary
([ADR-0038](adr/0038-an-agent-proposes-and-cannot-lower-the-bar.md)).
See [`AGENTS.md`](AGENTS.md).

`reporting` and `charting`: the last layer before a person, and the only module owning
two packages. Everything the platform has computed since Module 001 arrives here and
becomes a document somebody reads, quotes in a meeting, and acts on.

Its prohibition is argued differently from every other one in this layer, and the
difference is worth stating because it is not the usual upward argument. Everywhere else,
a judgement made in the wrong place still leaves a trace: an over-fitted strategy has a
suspicious equity curve, an undeclared search shows up as a trial count that does not
match the ledger, a knowledge base that resolved a contradiction still holds both claims.
Reporting has no such backstop, because **the artefact is the report**. A table sorted by
Sharpe ratio, an undefined metric printed as `0.00`, or a one-line summary of what a study
"showed" each produces a page indistinguishable from one a careful analyst wrote — and the
reader who acts on it has nothing left to check it against.

So it does none of them. Every displayable value is a `ReportValue` that is either present
or is an explained absence, checked in the constructor and therefore on read-back too.
Every sequence is inside its record's identity, which turns "nothing here re-orders
results" into a property that can be checked rather than promised. Warnings and limitations
are inside the report identity, so a document with a caveat removed is a different
document. A chart is a specification with a content-derived `ch-`, rendering is separate,
and a joined series **breaks** at a gap rather than bridging it.

It carries the layer's **sixteenth and seventeenth** boundaries — one per package, so the
one-way edge between them is readable off the contract rather than inferred from the
imports. `charting` imports no application package at all; `reporting` imports exactly one,
`charting`. The declared dependency on Modules 019 and 022 is conceptual, realised through
identifiers and caller-supplied values, on the precedent of Modules 022 and 025
([ADR-0040](adr/0040-a-report-presents-and-does-not-judge.md)).
See [`REPORTING.md`](REPORTING.md).

`monitoring` and `benchmarking`: Module 029, and the only module owning packages in two
different layers. `monitoring` is **infrastructure** and `benchmarking` is
**application**, so the layer rules deny each the other in both directions — the two
halves of one module genuinely cannot see each other. That is why each carries its own
guard: a shared one would have to reach across the boundary at runtime through
`importlib`, invisible to the static checker, which is exactly the quiet edge the
contract exists to prevent. The visible cost is a parallel absence vocabulary in each
package and a hundred lines of serialisation helpers written twice, and that cost is
what a boundary honestly costs.

`monitoring`'s prohibition is narrower than every other one in this layer stack. From
ADR-0017 onward each boundary says *this layer does not decide*; this one says it does
not **act**. It never restarts, throttles, scales, drains, kills, alerts or pages,
because an observer that intervenes has stopped observing and the intervention is
attributable to nobody. It also never polls — a collector is handed values and reads no
clock, no `/proc` and no process table, since a poller runs inside the process it
measures and perturbs exactly the timings somebody is trying to read. Health is
something a component reports about itself, never something inferred from a metric,
because inference needs a threshold and the threshold would be this layer's.

`benchmarking`'s prohibition is that it never **chooses**. It does not generate,
discover or sweep workloads; it does not tune a tolerance, because one derived from
observed variance widens each time the system gets slower until the suite can no longer
fail; it does not rank runs or select a fastest; it does not fit a complexity class; and
it never invents a baseline, in particular never adopting the run being checked as the
thing to check it against. It is permitted exactly one application package,
`aqrp.statistics`, for `summarise`, confined to one file — reporting a benchmark as a
distribution rather than a number is the module's central guarantee, and Module 019
already gets the edges right.

It carries the layer's **eighteenth and nineteenth** boundaries, one per package
([ADR-0041](adr/0041-measurement-observes-and-does-not-steer.md)).
See [`MONITORING.md`](MONITORING.md).
See [`MEMORY.md`](MEMORY.md).

It carries the layer's twelfth boundary
([ADR-0034](adr/0034-modelling-computes-and-does-not-search.md)).
See [`ML.md`](ML.md).

It carries the layer's fifth boundary, and the argument is the sharpest of the
five. The four below it could distort how one rule is *expressed* or *measured*;
a dataset decides what the world **was** for every rule measured on it, so a
sample chosen to suit an answer contaminates not one result but every result
derived from it - including the validation that was meant to catch a chosen rule.
It is therefore forbidden the research modules above it *and* the four evaluation
layers below it, because a dataset engine that could evaluate a rule while
building could turn a convenience into an objective function
([ADR-0025](adr/0025-a-dataset-is-constructed-not-searched.md)). Its ordinal
required inserting a module and shifting seventeen planned ones
([ADR-0024](adr/0024-the-research-dataset-engine-is-module-017.md)). See
[`DATASETS.md`](DATASETS.md).

*Without it:* logic accumulates in CLI commands and HTTP handlers, reachable
only through the interface that happens to host it.

### Layer 7 — infrastructure

Concrete adapters: filesystem, the relational store, market-data vendors,
telemetry sinks, MetaTrader 5. The only place allowed to know that files,
sockets, SQL and vendors exist.

`database`, `data`, `monitoring` and `mt5` are the substantial members today;
`timeseries` is declared and reserved for Module 036, which is where the indexed bar
store lives and why it is not in `instruments`
([ADR-0013](adr/0013-split-the-instrument-lifecycle-module.md)).

`database`: a connection pool, a Unit of Work that owns every transaction
boundary, a generic repository that seventeen concrete repositories inherit, and
the one module in the platform that knows SQL differs between backends.

`data`: the market-data loader. Ten wire formats, the sniffing that works out
which one arrived and how it is spelled, and three readers that turn any of them
into the same columnar chunks. It is infrastructure in the strict sense - it is
the only place that knows a CSV has a delimiter, that Parquet has a footer, or
that a ZIP's central directory lives at the end of the file.

`mt5`: the MetaTrader 5 connector (Module 030). The only package in AQRP that
knows a broker terminal exists, and the only one holding a live connection. It is
optional by construction: `import aqrp.mt5` pulls in nothing from the vendor, whose
wheel is Windows-only and needs a running terminal, and the dependency is resolved
in one function at send time. Its own layer siblings are denied it - see the
boundary discussion below.

**Infrastructure may not import the application layer.** An adapter knows the
port it implements and the domain types crossing it; it never knows which use
case is calling.

*Without it:* vendor quirks leak upward and a vendor migration touches
everything.

### Layer 8 — extensibility (`plugins`, `extensions`)

The plugin contract and the sanctioned namespace for optional subsystems. The
contract is small on purpose: identity plus one `setup` call. A plugin gets no
start-up hook and no chance to patch internals; anything long-lived registers
as a lifecycle component and is governed like first-party code.

*Without it:* firm-specific code is carried as a fork, and the fork diverges.

### Layer 9 — composition (`bootstrap`)

The composition root: the only package permitted to know about every layer at
once. It reads configuration, prepares the workspace, configures logging, wires
the container, loads plugins and seals. It **chooses and connects; it never
computes**.

*Without it:* concrete implementations are chosen at import time throughout the
codebase, and the dependency graph can only be discovered by running the
program.

### Layer 10 — interfaces (`interfaces`, `sdk`)

Delivery: the CLI, the public SDK (Module 031) and the REST API and dashboard
backend from Module 032. Thin by contract.

`sdk` is the substantial member today: sixteen services fronting Modules 001-030,
a stable error contract over forty platform exception types, an API version to pin
and capability discovery. It is the platform's public face and it computes nothing -
see the boundary discussion above.

*Without it:* the platform is a library with no operable surface.

---

## 3. Dependency rules, precisely

1. **Downward only.** `may_import` may name only lower-indexed layers; the
   contract loader rejects a table that violates this, so the stack cannot
   silently stop being hierarchical.
2. **Intra-layer imports** are permitted where the layer declares
   `allow_intra_layer`. Cycles are caught separately.
3. **No cycles at module level.** Detected with Tarjan's algorithm over the
   full import graph. Imports guarded by `if TYPE_CHECKING:` still count for
   layering — a type dependency is a design dependency — but are excluded from
   cycle detection, since they impose no runtime ordering constraint.
4. **No relative imports.** Enforced by lint (`TID252`). An absolute import
   states which layer it crosses; a relative one hides it.
5. **Every package is declared.** A directory under `src/aqrp` that
   `architecture.yaml` does not declare is a violation, and so is a declared
   package with no directory. Adding a package is a deliberate architectural
   act.
6. **Every package is owned by exactly one roadmap module.**
7. **A declared boundary overrides all of the above.** Where the layer table
   says what a package *may* import, a boundary says what it must *never*
   import — and is checked even where the layering rules permit it.

### Boundaries: the prohibitive rule

Rules 1–6 are permissive. They enumerate what is allowed, and `allow_intra_layer`
is a single switch covering every pairing inside a layer. That is the right shape
for a stack and the wrong shape for separating two members of one layer.

Layer 6 needs exactly that separation. The backtest engine (013) is the
evaluation layer every research module takes its numbers from; the optimiser
(021), the ML layer (022), the research orchestrator (024) and the agents (027)
are the modules that *search*. All four are the engine's siblings in layer 6, so
`engine` importing `optimization` is a permitted import as far as layering is
concerned — and it is the one import that must never happen, because an engine
that can choose what it evaluated produces results whose selection bias cannot be
reconstructed.

A `boundaries:` entry in `architecture.yaml` states the prohibition:

```yaml
boundaries:
  - name: the-backtest-engine-evaluates-and-does-not-search
    module: 13
    packages: [engine]
    must_not_import: [strategies, optimization, validation, ml, ...]
    forbid_later_modules: true
    adr: docs/adr/0017-the-backtest-engine-evaluates-and-does-not-search.md
    reason: >-
      ...
```

`forbid_later_modules` is the half that keeps working. It forbids every package
owned by a module numbered above the one being protected — and since the ordinals
are a topological order of the dependency graph, a research module invented next
year is numbered above the engine and is therefore forbidden before anyone
remembers to add it to a list.

A breach is a `boundary` violation, reported with the boundary's stated reason
and its ADR. Three properties are enforced on the declaration itself, at load
time: a boundary must name real packages, must state a reason, and must cite a
decision record that exists. A prohibition whose reason has been deleted is a
prohibition somebody deletes next.

Twenty-one boundaries are declared today: around `engine` (013), `execution` (014),
`portfolio` (015), `strategies` (016), `datasets` (017), `validation` (018),
`statistics` (019), `robustness` (020), `optimization` (021), `experiments`
(022), `research` (023), `ml` (024), `knowledge` (025), `memory` (026), `agents` (027),
`reporting` and `charting` (028), `monitoring` and `benchmarking` (029), `mt5` (030)
and `sdk` (031).

Modules 022 and 023 are the pair worth reading together. Module 022 is denied the
layers beneath it because it never reads evidence; Module 023 is *granted* them
because running them is its job. What each forbids is the thing its own access makes
easy: the recorder must not take part, and the runner must not decide what to run.

Module 025's is the widest, and it is the one whose real subject the import checker
cannot see. Forbidding the application layer stops the knowledge base *running*
research; it does nothing about the base *concluding* things from records it already
holds, which needs no import at all. That half is enforced inside the package by
`aqrp.knowledge.guard`, at four moments — every write, every version, every query and
on demand across the package's own 1,565 public names.

Module 026's is the same shape with one package permitted and a longer list of refusals
behind it, for the reason given above: it is the layer Module 027 will ask "what have
we already tried?", and an agent acting on a silently-ordered view of memory produces
reasoning that looks sound and rests on a selection nobody recorded. `aqrp.memory.guard`
runs at five moments — every write's grounding, every imported document's declared type,
every version's content, every retrieval's ordering, and on demand across the package's
own 1,833 public names.
The last four are not copies of the first. Module 014 sits *between* the engine and every research module, so it is
the layer a search would reach through — and because a cost model can turn a
losing rule profitable without touching a single price, it is an attractive place
to reach. Module 015 is more attractive still: it is the layer that says *no*.
A cost assumption chosen to flatter a result at least changes the equity curve;
a limit widened to admit the trade it was about to refuse changes nothing
visible at all, and the run becomes indistinguishable from one that was never
near its limits.

Module 016 is different in kind rather than in degree. The three below it could
distort *how a rule was measured*; a strategy layer that could reach a search
module could distort *what the rule is*. A rule selected from ten thousand
candidates and a rule somebody wrote down produce the same specification, the
same identity, the same manifest and the same equity curve, and warrant
completely different confidence — the only thing separating them is a record of
the search, and the point of the boundary is that the search cannot happen in
that layer at all.

Module 017 is different again, and it is the only boundary that also forbids
layers *below* the module it protects. Modules 013–016 could distort how one rule
is expressed or measured; a dataset decides what the world was for every rule
measured on it. A chosen sample is therefore shared contamination — it taints the
validation gate as thoroughly as the result the gate was checking. It is
forbidden `engine`, `execution`, `portfolio` and `strategies` as well as every
later module, because a dataset engine that could evaluate a rule while building
one has an objective function, and "keep the features whose warm-up costs least
sample" stops being a heuristic and becomes a search.

Module 030's is the only boundary in the platform that guards a **live broker
connection**, and it is the only one that forbids its own layer's siblings.
`monitoring` is denied because an adapter reporting on itself is marking its own
homework, which is the same argument Module 029's boundary already makes from the
other side. `data` and `database` are denied because a connector that could persist
what it fetched would be an ingestion path with a broker attached, bypassing the
loader and the quality engine every other input passes through — Module 030 hands
its batches to a caller, and where they go next is that caller's decision and their
record.

What makes it different in kind is what the checker cannot see. Every other
boundary protects the *integrity of a result*; this one protects an *account*. The
six prohibitions are named in the boundary's `reason` and guarded at runtime by
`aqrp.mt5.guard`: no signal or instrument choice, no sizing, no invented stop or
target, no martingale/grid/trailing loop, no retry, and no fabrication of data or
outcomes. The loops are named individually because each lives naturally at a
connector — "the last one lost, send double" needs nothing but a terminal and a
memory of the previous fill — so naming them means adding one fails a check rather
than merely disappointing a reviewer. Recorded in
[ADR-0042](adr/0042-the-connector-transports-and-does-not-decide.md).

Module 031's is the only boundary in the platform that **cannot work by restricting
reach**. The SDK sits in layer 10 and is permitted every package beneath it, which is
correct: fronting them is its entire job. So it restricts two siblings and then checks
something else entirely. `interfaces` is denied because both packages are in layer 10
with `allow_intra_layer`, so `sdk` importing the CLI is permitted by layering and must
never happen — the CLI is a *consumer* of the same application services, not a
dependency, and an SDK that reached into it would make every command-line change a
breaking change for every external integration. `extensions` is denied because the
dependency runs the other way: an extension consumes the public API a third-party
plugin consumes, and must have no privileged standing inside the contract.

The prohibition that matters is **do not grow an implementation**, and no import
checker can see it. An SDK is the most natural place in a platform for logic to
accumulate, because every convenience anybody asks for is one method away: *run these
forty configurations and give me the best*, *fetch the data and size the trade*, *retry
if the broker was busy*. Each is reasonable alone and each moves a decision out of the
layer built to record it. So every service does exactly four things — check a
capability, derive a request identity, call into **one** module from 001–030, wrap the
answer with provenance — through a single funnel, and `aqrp.sdk.guard` checks four
structural properties the contract cannot: that every service declares a real delegation
target inside the completed set, that the package imports no numeric or concurrency
library, that it contains no unbounded loop, wait, retry or cache, and that it holds
nothing mutable at module scope. Recorded in
[ADR-0043](adr/0043-the-sdk-exposes-and-does-not-implement.md).

Module 018 shares Module 017's shape and sharpens its argument. A dataset
chosen to suit an answer contaminates every result computed on it; a *validator*
tuned to suit an answer contaminates the one mechanism that was supposed to
catch that. So the same prohibition applies, and it additionally forbids
`statistics`: the moment a rule threshold can be moved while watching a Sharpe
ratio, the validator has an objective function
([ADR-0026](adr/0026-data-validation-is-module-018.md)).

Module 019 runs the other way, and it is the first of two that do. It
is *permitted* the four evaluation layers below it, because a completed result is
precisely what it reads; the prohibition runs only upward. What it must not reach
is a search, and the reason is the sharpest form of ADR-0017's argument: every
number this platform will ever rank, deflate or correct for multiple testing is
produced here, so a metric that could be chosen after seeing the run it describes
makes every correction above it meaningless — the trial count can be recorded
honestly only if the statistic was not itself a trial
([ADR-0027](adr/0027-performance-statistics-measure-and-do-not-rank.md)).

Module 020 is the eighth, it runs upward like Module 019, and it is the boundary
that matters most - because this is the layer a search would most naturally grow
inside. The three below it could each distort *one* thing: what was evaluated,
what a rule *was*, which number was reported. A robustness layer can choose **the
test itself**, and "the result survives +50% slippage" and "+50% is the largest
multiplier it survives" produce byte-identical tables. So the prohibition is
backed by a structural property rather than by a rule alone: a *perturbation* is
handed a specification and a context and has no path to a measurement, so it
cannot be chosen to produce a good one. There is no scenario-generator API
anywhere in the package, no robustness score, and no default pass mark
([ADR-0028](adr/0028-robustness-validates-and-does-not-search.md)).

Module 021 is the ninth, and it is shaped differently from the eight below it,
because it is the module all of them were pointing at: what it forbids is not
searching but searching *without a record*, and searching with anything it did not
declare. It runs upward like Modules 019 and 020, and its prohibition on `ml` is
doing real work rather than restating the ordinal - Bayesian optimisation is the
obvious next searcher and it is a fitted surrogate model, so a search layer that
could import a model could grow one inside itself, and a candidate proposed by a
model nobody recorded is indistinguishable in every artefact from one an
enumeration reached
([ADR-0029](adr/0029-optimisation-searches-and-records-every-candidate.md)).

See [ADR-0017](adr/0017-the-backtest-engine-evaluates-and-does-not-search.md),
[ADR-0023](adr/0023-a-strategy-is-declared-not-discovered.md),
[ADR-0026](adr/0026-data-validation-is-module-018.md),
[ADR-0027](adr/0027-performance-statistics-measure-and-do-not-rank.md),
[ADR-0028](adr/0028-robustness-validates-and-does-not-search.md),
[ADR-0029](adr/0029-optimisation-searches-and-records-every-candidate.md),
[`BACKTEST.md`](BACKTEST.md), [`EXECUTION.md`](EXECUTION.md),
[`PORTFOLIO_RISK.md`](PORTFOLIO_RISK.md), [`STRATEGIES.md`](STRATEGIES.md),
[`DATASETS.md`](DATASETS.md), [`VALIDATION.md`](VALIDATION.md),
[`STATISTICS.md`](STATISTICS.md), [`ROBUSTNESS.md`](ROBUSTNESS.md) and
[`OPTIMIZATION.md`](OPTIMIZATION.md).

### The module dependency graph

```mermaid
graph LR
    M1["001 Foundation & Architecture"] --> M2["002 Core Types & Domain Models"]
    M1["001 Foundation & Architecture"] --> M3["003 Configuration Engine"]
    M2["002 Core Types & Domain Models"] --> M3["003 Configuration Engine"]
    M1["001 Foundation & Architecture"] --> M4["004 Enterprise Logging Framework"]
    M3["003 Configuration Engine"] --> M4["004 Enterprise Logging Framework"]
    M1["001 Foundation & Architecture"] --> M5["005 Database Layer"]
    M2["002 Core Types & Domain Models"] --> M5["005 Database Layer"]
    M3["003 Configuration Engine"] --> M5["005 Database Layer"]
    M4["004 Enterprise Logging Framework"] --> M5["005 Database Layer"]
    M2["002 Core Types & Domain Models"] --> M6["006 Enterprise Market Data Loader"]
    M3["003 Configuration Engine"] --> M6["006 Enterprise Market Data Loader"]
    M4["004 Enterprise Logging Framework"] --> M6["006 Enterprise Market Data Loader"]
    M5["005 Database Layer"] --> M6["006 Enterprise Market Data Loader"]
    M2["002 Core Types & Domain Models"] --> M7["007 Data Cleaning & Data Quality Engine"]
    M3["003 Configuration Engine"] --> M7["007 Data Cleaning & Data Quality Engine"]
    M4["004 Enterprise Logging Framework"] --> M7["007 Data Cleaning & Data Quality Engine"]
    M2["002 Core Types & Domain Models"] --> M8["008 Market Session Engine"]
    M3["003 Configuration Engine"] --> M8["008 Market Session Engine"]
    M4["004 Enterprise Logging Framework"] --> M8["008 Market Session Engine"]
    M6["006 Enterprise Market Data Loader"] --> M8["008 Market Session Engine"]
    M2["002 Core Types & Domain Models"] --> M9["009 Resampling Engine"]
    M3["003 Configuration Engine"] --> M9["009 Resampling Engine"]
    M4["004 Enterprise Logging Framework"] --> M9["009 Resampling Engine"]
    M6["006 Enterprise Market Data Loader"] --> M9["009 Resampling Engine"]
    M8["008 Market Session Engine"] --> M9["009 Resampling Engine"]
    M2["002 Core Types & Domain Models"] --> M10["010 Contract Roll & Corporate Actions Engine"]
    M3["003 Configuration Engine"] --> M10["010 Contract Roll & Corporate Actions Engine"]
    M4["004 Enterprise Logging Framework"] --> M10["010 Contract Roll & Corporate Actions Engine"]
    M6["006 Enterprise Market Data Loader"] --> M10["010 Contract Roll & Corporate Actions Engine"]
    M8["008 Market Session Engine"] --> M10["010 Contract Roll & Corporate Actions Engine"]
    M2["002 Core Types & Domain Models"] --> M11["011 Feature Engineering Engine"]
    M3["003 Configuration Engine"] --> M11["011 Feature Engineering Engine"]
    M4["004 Enterprise Logging Framework"] --> M11["011 Feature Engineering Engine"]
    M6["006 Enterprise Market Data Loader"] --> M11["011 Feature Engineering Engine"]
    M8["008 Market Session Engine"] --> M11["011 Feature Engineering Engine"]
    M9["009 Resampling Engine"] --> M11["011 Feature Engineering Engine"]
    M6["006 Enterprise Market Data Loader"] --> M12["012 Indicator Engine"]
    M8["008 Market Session Engine"] --> M12["012 Indicator Engine"]
    M9["009 Resampling Engine"] --> M12["012 Indicator Engine"]
    M11["011 Feature Engineering Engine"] --> M12["012 Indicator Engine"]
    M6["006 Enterprise Market Data Loader"] --> M13["013 Backtest Engine Core"]
    M8["008 Market Session Engine"] --> M13["013 Backtest Engine Core"]
    M9["009 Resampling Engine"] --> M13["013 Backtest Engine Core"]
    M11["011 Feature Engineering Engine"] --> M13["013 Backtest Engine Core"]
    M12["012 Indicator Engine"] --> M13["013 Backtest Engine Core"]
    M13["013 Backtest Engine Core"] --> M14["014 Execution & Transaction Cost Models"]
    M13["013 Backtest Engine Core"] --> M15["015 Portfolio Accounting & Risk"]
    M14["014 Execution & Transaction Cost Models"] --> M15["015 Portfolio Accounting & Risk"]
    M8["008 Market Session Engine"] --> M16["016 Strategy Framework"]
    M11["011 Feature Engineering Engine"] --> M16["016 Strategy Framework"]
    M12["012 Indicator Engine"] --> M16["016 Strategy Framework"]
    M13["013 Backtest Engine Core"] --> M16["016 Strategy Framework"]
    M14["014 Execution & Transaction Cost Models"] --> M16["016 Strategy Framework"]
    M15["015 Portfolio Accounting & Risk"] --> M16["016 Strategy Framework"]
    M6["006 Enterprise Market Data Loader"] --> M17["017 Research Dataset Engine"]
    M8["008 Market Session Engine"] --> M17["017 Research Dataset Engine"]
    M9["009 Resampling Engine"] --> M17["017 Research Dataset Engine"]
    M10["010 Contract Roll & Corporate Actions Engine"] --> M17["017 Research Dataset Engine"]
    M11["011 Feature Engineering Engine"] --> M17["017 Research Dataset Engine"]
    M12["012 Indicator Engine"] --> M17["017 Research Dataset Engine"]
    M7["007 Data Cleaning & Data Quality Engine"] --> M18["018 Data Validation & Quality Engine"]
    M8["008 Market Session Engine"] --> M18["018 Data Validation & Quality Engine"]
    M10["010 Contract Roll & Corporate Actions Engine"] --> M18["018 Data Validation & Quality Engine"]
    M11["011 Feature Engineering Engine"] --> M18["018 Data Validation & Quality Engine"]
    M12["012 Indicator Engine"] --> M18["018 Data Validation & Quality Engine"]
    M17["017 Research Dataset Engine"] --> M18["018 Data Validation & Quality Engine"]
    M13["013 Backtest Engine Core"] --> M19["019 Performance Statistics"]
    M14["014 Execution & Transaction Cost Models"] --> M19["019 Performance Statistics"]
    M15["015 Portfolio Accounting & Risk"] --> M19["019 Performance Statistics"]
    M13["013 Backtest Engine Core"] --> M20["020 Strategy Validation & Robustness"]
    M14["014 Execution & Transaction Cost Models"] --> M20["020 Strategy Validation & Robustness"]
    M16["016 Strategy Framework"] --> M20["020 Strategy Validation & Robustness"]
    M17["017 Research Dataset Engine"] --> M20["020 Strategy Validation & Robustness"]
    M18["018 Data Validation & Quality Engine"] --> M20["020 Strategy Validation & Robustness"]
    M19["019 Performance Statistics"] --> M20["020 Strategy Validation & Robustness"]
    M13["013 Backtest Engine Core"] --> M21["021 Optimization Engine"]
    M14["014 Execution & Transaction Cost Models"] --> M21["021 Optimization Engine"]
    M15["015 Portfolio Accounting & Risk"] --> M21["021 Optimization Engine"]
    M16["016 Strategy Framework"] --> M21["021 Optimization Engine"]
    M17["017 Research Dataset Engine"] --> M21["021 Optimization Engine"]
    M18["018 Data Validation & Quality Engine"] --> M21["021 Optimization Engine"]
    M19["019 Performance Statistics"] --> M21["021 Optimization Engine"]
    M20["020 Strategy Validation & Robustness"] --> M21["021 Optimization Engine"]
    M1["001 Foundation & Architecture"] --> M22["022 Experiment Tracking & Research Records"]
    M2["002 Core Types & Domain Models"] --> M22["022 Experiment Tracking & Research Records"]
    M3["003 Configuration Engine"] --> M22["022 Experiment Tracking & Research Records"]
    M4["004 Enterprise Logging Framework"] --> M22["022 Experiment Tracking & Research Records"]
    M11["011 Feature Engineering Engine"] --> M23["023 Machine Learning Layer"]
    M20["020 Strategy Validation & Robustness"] --> M23["023 Machine Learning Layer"]
    M20["020 Strategy Validation & Robustness"] --> M24["024 Research Orchestration"]
    M21["021 Optimization Engine"] --> M24["024 Research Orchestration"]
    M22["022 Experiment Tracking & Research Records"] --> M24["024 Research Orchestration"]
    M23["023 Machine Learning Layer"] --> M24["024 Research Orchestration"]
    M22["022 Experiment Tracking & Research Records"] --> M25["025 Knowledge Base"]
    M24["024 Research Orchestration"] --> M25["025 Knowledge Base"]
    M25["025 Knowledge Base"] --> M26["026 Memory Engine"]
    M24["024 Research Orchestration"] --> M27["027 Autonomous Research Agents"]
    M25["025 Knowledge Base"] --> M27["027 Autonomous Research Agents"]
    M26["026 Memory Engine"] --> M27["027 Autonomous Research Agents"]
    M19["019 Performance Statistics"] --> M28["028 Reporting & Charting"]
    M22["022 Experiment Tracking & Research Records"] --> M28["028 Reporting & Charting"]
    M1["001 Foundation & Architecture"] --> M29["029 Monitoring & Benchmarking"]
    M4["004 Enterprise Logging Framework"] --> M29["029 Monitoring & Benchmarking"]
    M13["013 Backtest Engine Core"] --> M29["029 Monitoring & Benchmarking"]
    M19["019 Performance Statistics"] --> M29["029 Monitoring & Benchmarking"]
    M1["001 Foundation & Architecture"] --> M30["030 MT5 Integration & Market Connectivity"]
    M2["002 Core Types & Domain Models"] --> M30["030 MT5 Integration & Market Connectivity"]
    M3["003 Configuration Engine"] --> M30["030 MT5 Integration & Market Connectivity"]
    M30["030 MT5 Integration & Market Connectivity"] --> M31["031 SDK & Public Platform Interface"]
    M31["031 SDK & Public Platform Interface"] --> M32["032 REST API & Dashboard Backend"]
    M24["024 Research Orchestration"] --> M32["032 REST API & Dashboard Backend"]
    M28["028 Reporting & Charting"] --> M32["032 REST API & Dashboard Backend"]
    M29["029 Monitoring & Benchmarking"] --> M33["033 Telemetry Export & Alerting"]
    M32["032 REST API & Dashboard Backend"] --> M33["033 Telemetry Export & Alerting"]
    M16["016 Strategy Framework"] --> M34["034 MetaTrader 5 Expert Advisor Export"]
    M20["020 Strategy Validation & Robustness"] --> M34["034 MetaTrader 5 Expert Advisor Export"]
    M30["030 MT5 Integration & Market Connectivity"] --> M34["034 MetaTrader 5 Expert Advisor Export"]
    M31["031 SDK & Public Platform Interface"] --> M35["035 Plugin & Extension Ecosystem"]
    M32["032 REST API & Dashboard Backend"] --> M36["036 Deployment & Operational Hardening"]
    M33["033 Telemetry Export & Alerting"] --> M36["036 Deployment & Operational Hardening"]
    M2["002 Core Types & Domain Models"] --> M37["037 Columnar Time-Series Store"]
    M5["005 Database Layer"] --> M37["037 Columnar Time-Series Store"]
    M6["006 Enterprise Market Data Loader"] --> M37["037 Columnar Time-Series Store"]
```


---

## 4. Runtime start-up sequence

`create_application` runs the same steps in the same order every time, and the
order is not arbitrary.

```mermaid
sequenceDiagram
    participant Caller as CLI / SDK
    participant Boot as bootstrap
    participant Cfg as config
    participant WS as Workspace
    participant Log as observability
    participant DI as Container
    participant Plug as plugins
    participant DB as database

    Caller->>Boot: create_application(profile, overrides)
    Boot->>Cfg: load_config()
    Cfg-->>Boot: validated config + provenance + fingerprint
    Boot->>WS: prepare()
    WS-->>Boot: directories created and probed writable
    Boot->>Log: configure_logging(config.logging, log_dir)
    Log-->>Boot: sinks active
    Boot->>DI: build_container(loaded, workspace)
    DI-->>Boot: Database registered (pool not yet open)
    Boot->>Plug: load_all(container, config)
    Plug-->>Boot: plugin metadata
    Boot->>DI: seal()
    Boot-->>Caller: Application
    Caller->>Boot: start()
    Boot->>DB: Database.start() (first component, last stopped)
```

Why this order:

1. **Configuration first** — nothing else can be decided until it is known, and
   it must fail before anything has been created.
2. **Workspace second** — directories exist and are provably writable *before*
   a twelve-hour sweep starts, not at its first checkpoint.
3. **Logging third** — from here on every failure is reported through
   configured sinks rather than to a bare stderr.
4. **Container fourth** — the graph is built from configuration.
5. **Plugins fifth** — extension code registers into that graph.
6. **Seal last** — the binding set becomes a property of the deployment rather
   than of import order.

The database is *registered* during wiring and *started* by `Application.start`,
first of the lifecycle components and therefore last to stop: everything that
persists anything depends on the pool being open, and on it staying open until
they have finished writing.

**Migrations are not part of start-up.** Bringing a schema forward is a
deliberate act with a report attached; running it during wiring would mean a
`--help` invocation could migrate a production database. `aqrp db migrate` owns
that decision.

---

## 5. Cross-cutting design choices

### Dependency injection without magic

The container does three things: hold bindings, resolve them with a declared
lifetime, and refuse a cycle while naming the path it found. There is no
signature inspection and no auto-wiring, because auto-wiring moves wiring
errors from start-up to first use and turns the dependency graph into something
you can only discover by running the program. Registration lives in one
readable file, `bootstrap/wiring.py`.

Three lifetimes: `SINGLETON` (one per container tree), `SCOPED` (one per run or
request), `TRANSIENT` (fresh each time).

### Errors versus results

Two mechanisms, with a rule for choosing:

* **Raise a `PlatformError`** when the failure invalidates the operation:
  misconfiguration, corrupt dataset, broken invariant.
* **Return a `Result`** when the caller is expected to handle failure as part
  of normal operation: per-candidate, per-symbol, per-fold outcomes.

The second exists because a research run produces tens of thousands of expected
failures, and exceptions are the wrong tool for them — they are expensive, they
unwind context the caller wanted, and they invite blanket handlers.

### Determinism

Seeds are *derived*, not global: a root seed is recorded once per run, and every
component derives its own generator from that root plus a namespace path. This
gives three properties a single global seed cannot — components are
order-independent, parallel workers are reproducible, and a single fold can be
re-run in isolation and produce identical numbers.

### Immutability

The domain model and the configuration tree are frozen. Mutable configuration
makes a run depend on execution order; a mutable bar makes its validated
invariants meaningless.

---

## 6. Change control

Changing the architecture means changing `architecture.yaml`, and that change
is visible in review. In addition:

* a structural change requires an entry in [`CHANGELOG.md`](../CHANGELOG.md);
* a decision with rejected alternatives requires a record in
  [`docs/adr/`](adr/);
* modules must remain backward compatible with earlier completed modules —
  see [`docs/DEVELOPMENT_WORKFLOW.md`](DEVELOPMENT_WORKFLOW.md).

### The roadmap may grow freely and may not shrink quietly

**Creating a module, or splitting one, needs only the ordinary record.** If a
module turns out to hold two subjects, or a subject turns out to need a module,
the roadmap follows the architecture rather than the other way round. Nothing
about the module count is load-bearing.

**Merging, removing or renumbering a *completed* module requires an ADR** that
states four things: the reason, the impact, the migration plan, and what remains
backward compatible. This is a stronger requirement than the general "record a
decision with rejected alternatives" above, and it is not satisfied by a
changelog entry.

The asymmetry is the point. A delivered module has results, records and
documents pointing at it, and its number appears in the build ledger and in
every decision record written since. Adding to the roadmap costs a reader
nothing. Rewriting what a delivered module *was* costs them the ability to read
anything written before the change — and the platform's whole claim is that a
result can be trusted six months later.

**Preserving a module count is never an architectural reason.** A merge
performed to keep a round number produces one package with two unrelated public
surfaces and a real dependency hidden inside it, which is precisely what the
layer contract exists to prevent. Separation of concerns decides; the ordinals
are a topological order of the dependency graph and follow it. They have moved
four times for that reason, most recently in
[ADR-0012](adr/0012-renumber-the-roadmap-for-the-session-and-resampling-engines.md).
The two changes at 0.6.0 - splitting the planned Module 010 and swapping the
two planned computation modules - touched no completed module and are recorded
in [ADR-0013](adr/0013-split-the-instrument-lifecycle-module.md) and
[ADR-0014](adr/0014-features-before-indicators.md).

The layer split between `configuration` (3) and `observability` (4) is an
example of the contract doing its job: the checker rejected an import that the
original single `platform` layer had permitted, and the split
([ADR-0005](adr/0005-split-configuration-and-observability-layers.md)) is the
result.
