# AQRP — Autonomous Quantitative Research Platform



A layered research platform whose long-term purpose is the autonomous discovery,

validation and productionisation of quantitative trading strategies.



**Modules 001–024 are complete**: the foundation and its executable
architecture, the domain model, the configuration engine, the logging framework,
the database layer, the market data loader, the data quality engine, the market
session engine, the resampling engine, the contract-roll and corporate-actions
engine, the feature engineering engine, the indicator engine, the backtest
engine, the execution and transaction-cost models, the portfolio and risk
engine, the strategy engine, the research dataset engine, the data validation
engine, the performance statistics engine, the robustness engine, the
optimisation engine, the experiment archive, the research orchestrator and the
machine-learning layer. Trading logic is
now **declared**, executes, is
realistically costed and is bounded: a rule states the universe, the parameters
and the columns it reads before it runs, is replayed bar by bar against a market
view it cannot read past and cannot reach outside, emits an *intent* rather than
an order, has that intent checked against portfolio-level limits before it can be
submitted, matched under liquidity, latency and time-in-force rules, costed into
nine separate lines, and settled into a book whose accounting identities are
asserted on every bar. Every refused order carries the rule that refused it, the
current value, the projected value and the limit. What these layers deliberately
do *not* do is search — that belongs to the modules above them, and the
separation is machine-enforced.

Alongside them the platform now has a **dataset**: a named, described,
fingerprinted `instrument × timestamp × column` body of evidence that an
experiment is defined against and re-created from a record. It aligns
instruments that do not share a calendar, applies an explicitly declared
missing-data policy, resolves the declared features, indicators and labels
through one dependency graph, accounts for warm-up at both ends, and splits time
chronologically with a purge and an embargo — refusing to build at all when the
purge is narrower than the label horizon. Its identity separates *which dataset*
from *which build of it*, so a vendor's silent restatement of history is
visible.

Above the dataset sits a **gate**. Seventy-seven composable rules ask whether a
dataset can be trusted for a stated purpose, and answer in typed findings that a
scheduler can branch on rather than sentences a person has to read: an inverted
bar, a duplicate instant, a hole the declared calendar does not explain, a label
that reached the feature set, a purge narrower than the label horizon. Leakage
and anomalies sit in their own buckets, for opposite reasons — one because it
must not be buried, the other because it must not be mistaken for a defect. The
verdict is reproducible from its inputs alone, and nothing continues past a fatal
finding.

Above the gate sits the **measurement**. A completed result becomes 137 typed
statistics — returns, risk, the whole drawdown path, risk-adjusted ratios, trade
and distribution statistics, exposure, recorded costs and an optional benchmark —
each carrying its own definition, unit and version. Nothing is assumed: an
annualisation convention is *declared* or every annualised metric is undefined, a
zero denominator produces a status rather than an infinity, a cost the source
never recorded is absent rather than zero, and "the mathematics has no answer" and
"the input was never there" are different statuses. The engine measures; it does
not rank, select or search, and that is machine-checked.

**Module 020** asks the next question: does that measurement survive being
perturbed? Twenty-one checks across fifteen robustness dimensions - sample and
temporal stability, execution-cost and slippage sensitivity, trade influence,
regime stability, data-quality sensitivity, start and end dates - every one of
them applied to scenarios the *caller* wrote down. There is no generator API, no
score, no default pass mark, and no code path by which a perturbation can see a
number before deciding what to do. Every scenario records where its configuration
came from, and one chosen after the performance was seen is recorded as such and
never counted as independent evidence.

**Module 021** is the first layer permitted to *search* — and everything in it
exists so that a search leaves a record. A grid visits exactly the domains that
were declared and never widens one; a random search requires an explicit seed and
an explicit budget and records the generator that consumed them. An objective's
direction is declared, never inferred from a metric's name. Constraints are judged
apart from objectives, so nothing is a penalty coefficient nobody wrote down. An
objective that names a held-out segment is refused when the specification is
built, before a candidate exists. Every candidate is kept - the duplicates, the
invalid configurations, the failures and the infeasible ones - because the trial
count is what every correction above it will need, and no correction and no
significance claim are made here.

**Module 022** keeps the record, and takes no part in what it records. Every
identifier is a digest of content — no clock, no random token, no machine address
— so identical inputs produce identical identifiers anywhere, and a re-run of the
same script is recognisably the same work rather than a second trial. A failed or
refused run can never become a completed one: the transition table makes
`COMPLETED` reachable from `RUNNING` alone. A finalised record cannot be edited; a
correction is a new version standing beside the original. Lineage is stated by a
caller rather than inferred, acyclic by construction and deterministic to
traverse. Reproducibility is *assessed* — `EXACT`, `PARTIAL` or `UNKNOWN` — and
never assumed, with the missing components always named. Comparison describes
differences and never ranks, scores or picks a winner, and no tag is ever derived
from a result. The module imports none of the layers whose work it records, so
there is nothing in it to call.

**Module 023** runs the study, and decides nothing about it. A research plan is a
document — objective, dataset and version, validation requirements, strategy and
parameter sources, execution, portfolio, statistics, robustness and optimisation
configuration, stages, dependencies, budget, seeds, stopping conditions, artefact
requirements — with an identity derived from its content, and no configuration in it
is implicit: a stage whose section the plan never declared is refused before anything
runs. The execution order is a function of the graph alone, so a run four stages wide
and a run one stage at a time produce identical identities, artefacts and ordering.
Budgets count work and never profitability, and exhaustion stops new work while
preserving what completed. A required dependency that failed makes its dependent
*skipped* rather than failed, and no policy can turn a failure into a success.
Resume reuses a completed stage only when its identity — which covers the upstream
outputs it consumed — still matches, and refuses a changed plan or a moved build.
Every alternative it runs was supplied as a declared branch; it cannot invent a
fourth. **It orchestrates research; it does not discover research.**

**Module 024** fits the model, and chooses none of it. A specification names one model
and states every hyperparameter; a value that is a list of candidates or a domain is
refused, because expanding one is generating configurations and that is a search whose
trial count belongs where searches are recorded. Seven structural leakage checks run
before any solver, reusing Module 017's own vocabulary rather than restating it: the
target among the features is caught by fingerprint as well as by name, a purge narrower
than the label's horizon is caught by arithmetic, and a transform that learned from
held-out rows is caught because the fitted pipeline records which partition it learned
from. Every model in the catalogue is closed-form or bounded-iteration with its
tie-breaks written down, so a fit repeated on another machine is the same fit. A metric
that cannot be computed says so and says why, rather than returning a zero somebody will
quote. And the layer cannot import the backtest engine, the statistics engine or the
robustness engine at all — a model that could read a P&L could be fitted to one.
**It provides ML infrastructure; it does not do research.**

**Module 025** is where what was learned is kept. Ten kinds of knowledge stay apart
rather than collapsing into text, and negative results are first-class — the majority of
what a research programme learns is which things did not work. Every claim carries where
it came from, or says `UNKNOWN` explicitly; derived knowledge detached from its source is
refused. A version is immutable, so a retraction preserves what was said and records only
that nobody stands behind it. Two findings that disagree are stored as a disagreement,
with both provenances and both bodies of evidence, and nothing computes which is right.
Retrieval is exact, structural and deterministically ordered — there is no relevance, no
embedding and no similarity anywhere in it. A claim carries a subject, a predicate and an
object, and a six-state lifecycle nothing in the package can drive: a state moves only
when a named person passes a reason, and piling on supporting evidence moves nothing.
**It stores knowledge; it does not conclude anything.**

**Module 026** is where what the programme has *been through* is kept — which is a
different thing from what it knows. A knowledge item is a claim somebody stands behind;
a memory is a record that something happened, was tried, was decided or was left open,
and most memories never become knowledge and should not. Sixteen memory types and five
groundings stay apart, because an observed failure and an inferred failure can read
identically and only the grounding separates them — so it is part of the identity, and
an inference cannot become an observation by being restated. Scope is a path and a
lookup never widens it unless asked. Expiry is deterministic from a state the caller
supplies, and an expired memory is marked rather than deleted. Every recall is on the
ledger and every assembled context records what it left out and why. **It remembers and
recalls; it does not decide anything.**

**Module 027** is the loop that makes the platform autonomous — and the module the
previous twenty-six were shaped to make safe. It proposes a hypothesis from a declared
space, designs a study that honours a charter a person wrote, runs it through Module 023,
interprets the result against a criterion fixed before the run, and records what happened.
Its boundary permits three application packages, so everything it does must survive being
written down as a research plan first. Six doors are nailed shut — lowering the bar,
hidden search, retrying until significant, post-hoc rewriting, unattributable conclusions,
and abandoning a study after seeing it. **It proposes research; it cannot lower the bar it
was given.**

**Module 028** is the last layer before a person. It turns results into documents and
charts, and its prohibition is argued differently from every other one: elsewhere a
judgement made in the wrong layer still leaves an artefact somebody can audit, whereas here
the artefact *is* the report. So nothing sorts by outcome, nothing selects a winner, and an
undefined metric renders as the word "undefined" and its reason rather than as `0.00` —
because a reader cannot tell an invented number from a measured one. Every identifier is
derived from content alone, every sequence keeps the order the caller supplied, and a chart
with a gap in it draws a gap. **It presents results; it does not judge them.**

**Module 029** is how the platform knows how it behaves, and it is two packages in two
layers that cannot see each other. Monitoring records what components reported about
themselves and is forbidden not merely to decide but to **act**: no restart, no
throttle, no page, because an observer that intervenes has stopped observing and the
intervention is attributable to nobody. It cannot even poll — values are handed in,
since a poller perturbs exactly the timings somebody is reading. Benchmarking measures
workloads a caller declared and is forbidden to **choose**: it generates no workload,
tunes no tolerance, ranks no run and invents no baseline. A measurement carries its
samples and their spread and no single number, because no timer supports one.
**It observes and measures; it does not act, and it does not choose.**

**Module 030** is the platform's only live connection to a broker. It carries an
instruction to a MetaTrader 5 terminal and records what came back — connection
lifecycle, symbol resolution, bars and ticks, account state, positions, orders,
deals, and the normalisation of a broker's answer into an execution receipt. Every
broker timestamp keeps the raw integer beside the instant it resolved to, because
most brokers run at UTC+2 or UTC+3 and say so nowhere in the feed; requested and
executed price and volume stay on separate fields, so a partial fill and a slipped
price are readable rather than lost; a timeout is `UNKNOWN`, never filled and never
failed, because the order may exist; and a failed call carries no rows at all,
because a dropped connection and a quiet market must not look alike. It is optional
by construction — the core installs and runs with no terminal. **It connects and
transports; it does not decide what to trade.**

**Module 031** is the platform's public face. One client, sessions, sixteen services
fronting Modules 001–030, one error hierarchy over forty platform exception types,
capability discovery and an API version to pin against. Every service does four
things — check a capability, derive a request identity, call into **one** completed
module, wrap the answer with provenance — and the third is the product. It reads the
identity the producing module already derived rather than minting a second one; it
maps every failure onto a stable code while keeping the original on `cause`; and it
computes nothing at all. There is no global client, no default session, no cache, no
retry and no background worker, and its own guard refuses a service that fronts
nothing, an import of any numeric library, an unbounded loop, a wait, a retry, or
anything mutable at module scope. **It exposes the platform; it does not become
one.**

See [backtesting](BACKTEST.md), [execution and costs](EXECUTION.md),
[portfolio and risk](PORTFOLIO_RISK.md), [strategies](STRATEGIES.md),
[research datasets](DATASETS.md), [data validation](VALIDATION.md),
[performance statistics](STATISTICS.md), [robustness](ROBUSTNESS.md),
[optimisation](OPTIMIZATION.md), [experiment records](EXPERIMENTS.md),
[research orchestration](RESEARCH.md), [machine learning](ML.md), the
[knowledge base](KNOWLEDGE.md), the [memory engine](MEMORY.md),
[autonomous agents](AGENTS.md), [reporting and charting](REPORTING.md),
[monitoring and benchmarking](MONITORING.md),
[MetaTrader 5 connectivity](MT5.md), the [public SDK](SDK.md) and the
[roadmap](ROADMAP.md).



---



## Three commitments



Everything in this repository follows from three commitments, and each one is

made structural rather than aspirational.



**Reproducibility.** Configuration is fingerprinted, every stochastic component

derives its generator from a recorded root seed, and a run manifest captures

version, seed, configuration digest and plugin set *before* any work begins. A

result that cannot be reproduced is not a result.



**No look-ahead bias.** Time is an injected dependency. During a simulation,

"now" is the timestamp of the bar being processed, not the machine's clock — so

a component cannot read a price the engine has not yet reached.



**An executable architecture.** [`architecture.yaml`](ARCHITECTURE.md) declares

the layers, what each may import, and which roadmap module owns each package. A

checker enforces it in pre-commit, in CI and in the test suite. An architecture

that lives only in a document is wrong within a quarter.



---



## Start here



| If you want to… | Read |

|---|---|

| Understand the shape of the system | [Architecture](ARCHITECTURE.md) |

| Know what is built and what is next | [Roadmap](ROADMAP.md) · [Project status](PROJECT_STATUS.md) |

| Contribute code | [Coding standards](CODING_STANDARDS.md) · [Workflow](DEVELOPMENT_WORKFLOW.md) |

| Write tests | [Testing standards](TESTING_STANDARDS.md) |

| Configure a deployment | [Configuration](CONFIGURATION.md) |

| Understand the logs | [Logging](LOGGING.md) |

| Store or query research records | [Database](DATABASE.md) |

| Load a vendor's market data | [Market data loader](DATA.md) |

| Judge or repair a series | [Data quality](QUALITY.md) |
| Work with sessions, calendars or timezones | [Market sessions](SESSIONS.md) |
| Convert between timeframes | [Resampling](RESAMPLING.md) |
| Roll futures or adjust for a split | [Instruments](INSTRUMENTS.md) |
| Turn bars into model inputs | [Features](FEATURES.md) |

| Know why something is the way it is | [Decision records](adr/0001-layered-architecture-with-an-executable-contract.md) |

| See exactly what each module delivered | [Build ledger](BUILD_LEDGER.md) |



---



## First commands



```bash

python -m pip install -e ".[dev]"

```



```bash

aqrp doctor

```



`doctor` resolves configuration, creates and probes the runtime directories,

configures logging, reports the plugin set, probes the database and checks the

worker configuration. If it passes, the deployment can run work.



```bash

aqrp db migrate

```



Creates the schema. Deliberately separate from start-up: bringing a schema

forward is an act with consequences, and a `--help` invocation must not perform

it.



```bash

aqrp data check EURUSD_H1.csv

```



Reports what the loader would read, what it rejected and how the series scores.

It exits non-zero below the quality threshold, which is what makes it usable as

a step in a scheduled ingestion.



```bash

aqrp architecture layers

```



```bash

aqrp config schema

```



Every command accepts `--json`, because a research platform is driven by

schedulers at least as often as by people.

