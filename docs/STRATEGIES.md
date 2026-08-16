# Strategies

Module 016. The layer where a trading idea is finally written down, and the
narrowest one in the platform: it turns what was knowable at an instant into what
an explicitly declared rule wants to do, and stops there.

```
DATA → FEATURES → INDICATORS → STRATEGY → ORDER INTENT
     → PORTFOLIO / RISK → EXECUTION → FILL → PORTFOLIO UPDATE
     → STRATEGY FEEDBACK
```

Module 016 owns exactly one arrow of that: **INDICATORS → STRATEGY → ORDER
INTENT**. Everything to the left is Modules 011 and 012; everything to the right
is Modules 013, 014 and 015. A strategy in this platform cannot fill an order,
cannot price one, cannot move a position and cannot reach the account — not
because it is asked not to, but because it is handed nothing that would let it.

---

## 1. What Module 016 is

A strategy engine, in five parts.

**A declaration.** Every rule states its universe, its typed parameters and the
Module 012 indicators and Module 011 features it reads, before it runs. From that
declaration the platform computes the warm-up, builds exactly the columns the
rule needs, restricts what it can see, and derives an identity that a stored
result can be reconstructed from.

**A bounded context.** `DecisionContext` is the whole of a rule's world. Prices
arrive through Module 013's cursor-bounded views; the universe and the declared
columns are the only things reachable; the account and positions are frozen
records; and the single action available is emitting an *intent*.

**A signal, and separately an intent.** A rule concludes `LONG`. A
`SignalTranslator` decides what that means given what is held, how the study
wants positions sized and whether a bracket is attached. Two rules with identical
signals are therefore comparable, and one rule can be run at two sizings without
editing a line of it.

**Explicit state.** All of a rule's memory lives in one `StrategyState` —
per-instrument signals and cooldowns, named counters, named reals, named flags,
a regime label. It serialises to canonical JSON with a digest, and a rule resumed
from a snapshot produces the decisions a continuous run would have.

**A runner.** `StrategyRunner` satisfies Module 013's strategy protocol, drives
the lifecycle in a fixed order, resolves sizing requests through Module 015, and
journals every conclusion, every submitted request and every request that was
declined before submission — with the reason.

## 2. What Module 016 is not

It is not the strategy-discovery system, and it is structurally incapable of
becoming one.

No strategy generation, mutation, ranking, scoring or selection. No parameter
search of any kind — no grid, no range, no neighbourhood, no sampler. `period =
20` means exactly twenty, and nothing here will ever evaluate nineteen. No
walk-forward, no Monte Carlo, no genetic or evolutionary search, no machine
learning, no research orchestration, and no report that names a best strategy.

`run_strategy` takes one rule and returns one result. N strategies are N calls
made by a caller who records what they tried. The machinery that makes those N
calls belongs to Modules 018–025, which sit above this one.

This is declared in `architecture.yaml` under `boundaries:`, enforced as a
`boundary` violation by the architecture checker, and recorded in
[ADR-0023](adr/0023-a-strategy-is-declared-not-discovered.md). Nine surface tests
in `tests/architecture/test_strategy_boundary.py` back it: no public name
promises a search, no callable takes a collection of strategies or returns a
collection of results, the parameter object cannot enumerate itself, and the
registry exposes no ordering but its names'.

It also reimplements nothing below it. There is no rolling arithmetic in this
package (Module 011 owns it), no calendar or holiday rule (Module 008), no sizing
formula (Module 015), no accounting (Module 013) and no cost model (Module 014).
Five architecture tests read the package's syntax tree to keep it that way.

## 3. Where it sits

Layer **application**. It imports the kernel, the utilities, the domain and —
within its own layer — `features`, `indicators`, `engine`, `portfolio` and
`sessions`. That is the whole list.

It may **not** import `optimization`, `validation`, `ml`, `experiments`,
`research`, `knowledge`, `memory` or `agents`, nor any package owned by a roadmap
module numbered after 016 — including ones that do not exist yet, because
`forbid_later_modules` is derived from the module ordinals.

## 4. Declaring a strategy

```python
from aqrp.indicators import INDICATORS
from aqrp.strategies import Dependencies, Signal, SignalStrategy
from aqrp.strategies.parameters import Constraint, Parameter, ParameterSchema


class MovingAverageCrossover(SignalStrategy):
    STRATEGY_ID = "ma_crossover"
    VERSION = "1.0.0"
    SUMMARY = "Long while the fast average is above the slow one, short below."
    PARAMETERS = ParameterSchema(
        parameters=(
            Parameter.integer("fast", 10, "Length of the fast average.", minimum=1),
            Parameter.integer("slow", 30, "Length of the slow average.", minimum=2),
        ),
        constraints=(Constraint.ordered("fast", "slow", reason="equal averages never cross"),),
    )

    __slots__ = ("_fast_column", "_slow_column")

    def declare(self, parameters):
        fast = INDICATORS.bind("sma", period=parameters.integer("fast"))
        slow = INDICATORS.bind("sma", period=parameters.integer("slow"))
        self._fast_column = fast.column_names()[0]
        self._slow_column = slow.column_names()[0]
        return Dependencies(indicators=(fast, slow))

    def decide(self, context, symbol):
        fast = context.indicator_value(self._fast_column, symbol)
        slow = context.indicator_value(self._slow_column, symbol)
        if fast > slow:
            return Signal.LONG
        if fast < slow:
            return Signal.SHORT
        return Signal.HOLD
```

Four things follow from that declaration without another line being written: the
warm-up is 29 bars, a run builds exactly `indicator_sma_10` and
`indicator_sma_30`, the rule cannot read any other column, and the configuration
has a fingerprint that changes if any parameter, the universe, the code version
or the *version of the `sma` convention itself* changes.

### Parameters

Reused from Module 012 rather than reinvented: `Parameter`, `ParameterSchema`,
`Constraint`, `Relation` and `ParameterType` are the same classes, re-exported
from `aqrp.strategies.parameters` so an author imports from one place. Four kinds
— integer, real, named choice, flag — each with a name, a published default, a
one-sentence description and optional bounds, plus cross-parameter constraints.

`StrategyParameters` is the bound half: a frozen, hashable record of one complete
validated parameterisation, with a fingerprint. **Nothing is corrected.** A value
outside its bounds is refused, not clamped; an undeclared parameter is refused,
not ignored; a violated constraint is refused. And there is no method anywhere
that returns a *different* parameterisation — that is the property
[ADR-0023](adr/0023-a-strategy-is-declared-not-discovered.md) rests on.

One wart, stated rather than hidden: because the schema is Module 012's, a
refused strategy parameter's underlying message says "indicator". The typed
`StrategyParameterError` wrapping it names the strategy, the parameter and every
declared name, so nothing is ambiguous — but the inner wording is Module 012's.

### The universe

Always the caller's. No instrument name appears anywhere in this package, and an
architecture test asserts it. A rule declares `universe=("EURUSD",)` at
construction, the declaration is normalised, sorted and de-duplicated, and a run
that does not carry every declared instrument is refused before the first bar.

## 5. The context API

`DecisionContext` is what `on_bar` receives.

| Group | Members |
|---|---|
| Position in the replay | `index`, `bars_seen`, `is_last_bar`, `now`, `warmup`, `is_warm`, `is_ready(symbol)` |
| Universe | `symbols`, `is_single_instrument` |
| Market data | `market(symbol)`, `bar(symbol)`, `price(symbol, field)`, `closes(symbol)`, `has_bar(symbol)` |
| Declared columns | `indicator(name, symbol)`, `indicator_value(...)`, `feature(name, symbol)`, `feature_value(...)` |
| Portfolio, read-only | `account`, `equity`, `balance`, `free_margin`, `realised_pnl`, `unrealised_pnl`, `gross_exposure`, `net_exposure`, `drawdown`, `position(symbol)`, `quantity(symbol)`, `average_entry(symbol)`, `is_long/is_short/is_flat` |
| Sessions | `session` |
| Own declaration | `spec`, `parameters`, `state` |
| Actions | `signal(...)`, `emit(intent)`, `warn(message)` |

Everything reachable through it is bounded, frozen or both.

* `market()` returns Module 013's `MarketView`: five price columns as
  `SeriesView` objects, each readable only up to the replay cursor. `view[0]` is
  now, `view[-1]` is the previous bar; **there is no spelling for the next bar**,
  and a positive offset raises `LookaheadError` naming the offset.
* `indicator()` and `feature()` refuse a column the rule did not declare, listing
  the ones it did.
* Every accessor refuses an instrument outside the declared universe.
* `account` is a frozen `AccountState`; `position()` returns a frozen domain
  record. A rule that mutated either would be editing the run's accounting, so
  neither can be mutated.
* The engine context is held privately and reachable through **no** public
  member. `dir(DecisionContext)` contains no `engine`, no `submit`, no `buy`, no
  `close` and no order book.

## 6. Signal versus order intent

A `StrategySignal` is a *statement about the market*: at this instant, for this
instrument, this rule's view is long. It carries no size, no price limit and no
order type — a signal that carried a quantity would be an order intent under a
friendlier name, and the first thing anybody would do with it is bypass sizing.

An `OrderIntent` is a *request of a venue*: side, sizing instruction, order type,
price parameters, stop, target, trailing, reduce-only, time in force, purpose,
exit reason, reason and metadata — attributed to a strategy, a version, a signal
and a bar.

### The five signals

| Signal | Meaning | Target |
|---|---|---|
| `LONG` | target exposure is long | `+1` |
| `SHORT` | target exposure is short | `-1` |
| `FLAT` | target exposure is zero | `0` |
| `EXIT` | close the open position **now** | `0`, and terminal |
| `HOLD` | no conclusion at all | `None` |

`HOLD` states no target — `None` rather than zero, because "I have nothing to
say" and "I want to be flat" are different conclusions, and a rule conflating
them would close its position on every quiet bar.

`EXIT` is the only member that is an *instruction* rather than a target, and it
is terminal for its instrument on the bar it is issued. Without that, a rule that
concluded `EXIT` and then `LONG` on one bar would produce a round trip that never
existed at any tradeable price.

### Translation

`TargetPositionTranslator` implements the obvious policy and states it
exhaustively:

| Signal | Currently | Emitted |
|---|---|---|
| `HOLD` | anything | nothing |
| `LONG` | flat | one entry, buy |
| `LONG` | long | nothing — already at target |
| `LONG` | short | a reduce-only close, then one entry, buy |
| `SHORT` | flat | one entry, sell |
| `SHORT` | short | nothing |
| `SHORT` | long | a reduce-only close, then one entry, sell |
| `FLAT` | flat | nothing |
| `FLAT` | long or short | one reduce-only close |
| `EXIT` | flat | nothing |
| `EXIT` | long or short | one reduce-only close, nothing more this bar |

**A reversal is two intents.** A single opposing order sized to exceed the
holding would also reverse the position and Module 013 would net it correctly —
but the close and the entry would then share one size, so the new position's size
would be a function of the old one. Two intents keep the exit at exactly what is
held and the entry at exactly what the sizing instruction asks for, and the
ledger shows both.

The translator holds no cooldown, no minimum holding period and no re-entry
filter. Each of those changes what a rule *concludes*, not how a conclusion is
expressed, and `StrategyState` carries a cooldown for a rule that wants one.

### Refusals

Every one of these is a typed `IntentError` at construction, and **nothing is
repaired**:

a non-finite or non-positive quantity, notional or fraction; a fraction above
one; a price that is `nan`, infinite or not above zero; a limit price on a market
order, or a market order missing one; a stop above a long entry or below a short
one; a bracket on the wrong side of a stated limit or stop price; protection
attached to a reduce-only close; risk-per-trade sizing with no stop; an entry
declaring an exit reason; a purpose the engine owns (`protective`,
`liquidation`); a trailing stop with no distance; a duplicate intent identifier;
an intent attributed to another strategy; an intent stamped with a different
instant from the bar being decided; an intent emitted before the warm-up bar.

### Identifiers

Derived from content, never allocated from a counter. The same rule replayed over
the same bars produces the same signal and intent identifiers — on another
machine, in another process, and in a run resumed from a snapshot. A counter
would give identifiers that depended on how much of the run had already happened.

Two intents that would otherwise collide — a reversal's close and its entry —
differ by purpose, so their digests differ. A rule deliberately emitting two
intents of the same shape on one bar passes a distinct `sequence`.

## 7. Sizing: a request, not a decision

A rule states the basis it was specified in.

| Method | Meaning | Module 015 sizer |
|---|---|---|
| `DEFERRED` | whatever the run's configured sizer decides | *(none)* |
| `FIXED_QUANTITY` | a stated number of contracts or lots | `FixedQuantitySizing` |
| `FIXED_NOTIONAL` | a stated currency value | `FixedNotionalSizing` |
| `PERCENT_EQUITY` | a stated fraction of equity, as notional | `PercentEquitySizing` |
| `RISK_PER_TRADE` | a stated fraction of equity lost at the stop | `RiskPerTradeSizing` |

`aqrp.strategies.sizing` is a *seam and nothing more*: it maps the instruction
onto the Module 015 sizer that implements it, builds the request that sizer
expects, and returns its result unchanged. There is no arithmetic in that module
at all, asserted by parsing its syntax tree.

Three properties follow from the placement:

* **The result is a proposal.** Module 013's venue checks, Module 013's risk
  controls and Module 015's thirteen portfolio limits all still apply, and any of
  them may refuse. A rule cannot size its way past a limit.
* **An unavailable size is an answer.** Module 015 returns "no size, and here is
  why" rather than falling back to a rule that risks an unknown amount. The
  runner records that as a **decline** in the journal; it does not substitute a
  size.
* **Nothing can see history.** `SizingRequest` carries no trades, no returns and
  no drawdown, so a sizer that wanted to grow after a loss could not find out
  that there had been one. Module 015's guarantee, inherited by construction.

`DEFERRED` is the default, and deliberately so: the single largest determinant of
a backtest's headline return must not be a framework default nobody chose.

## 8. Warm-up

Composed, never written down. It is the longest of

* each declared indicator's warm-up, derived from its parameters by Module 012's
  two-operation algebra;
* the declared features' composed warm-up, from Module 011's dependency graph;
* the rule's own stated `history` requirement.

An author who wrote `warmup = 30` beside a two-hundred-period average would be
wrong silently and in the profitable direction, because the first hundred and
seventy decisions would be taken on `nan`.

Enforcement is in two places, and they are different:

* the runner does not call `on_bar` before the warm-up bar, so a rule never has
  to test for `nan` on its own columns;
* `DecisionContext.emit` raises `WarmupError` before the warm-up bar, so an
  intent emitted from *any* hook is subject to the gate.

Per instrument there is a second, stronger check: `is_ready(symbol)` is false
when a declared column is still `nan` at this bar, which happens in a
multi-instrument run for a symbol that was not trading. `SignalStrategy` skips
such an instrument rather than judging it on a stale price.

## 9. Look-ahead protection

Four defences, and each catches something the others do not.

**The bounded view** (inherited from Module 013). Every price a rule can reach
arrives through `SeriesView`, which refuses a positive offset. Catches every leak
anybody would write by accident.

**The declared universe.** A rule may only read an instrument it declared. Stops
a rule written for one market from quietly consuming another's prices — a leak
that is perfectly causal and still produces a result about the wrong thing.

**The declared dependencies.** A rule may only read a column it declared. Without
this a rule's warm-up would be uncomputable, because nobody could say what it
actually depends on.

**The truncation invariant.** Run a rule over the whole series and again over a
prefix; every decision at or before the cut must match. This is the only one that
catches a leak the API cannot: a rule normalising against a statistic of the
whole file reads nothing beyond the cursor and still depends on every bar in it.

The fourth is only worth having if it can fail, so
`tests/fixtures/strategies.py::WholeSeriesRule` is asserted to **fail** it. A
leakage suite whose detector has never been observed failing proves nothing.

## 10. Lifecycle

Two required members and five optional hooks. The runner calls what is there and
records which it found — a run in which `on_fill` existed and a run in which it
did not are different runs.

| Hook | When | Required |
|---|---|---|
| `spec` | — | yes |
| `on_bar(context)` | once per replay instant, after the bar completes and only once warm | yes |
| `initialize(context)` | before the first bar; market data is not readable yet | no |
| `on_fill(context, fill)` | one leg executed | no |
| `on_position_update(context, update)` | exposure moved | no |
| `on_session(context, event)` | a Module 008 session boundary | no |
| `finalize(context)` | after the last bar | no |

**The ordering is fixed.** Per bar: advance the state, observe the session, call
the rule if warm, drain and submit. Per fill: Module 013 moves the book and the
account, tells the portfolio observers, refreshes the position snapshots, calls
`on_fill`, then `on_position_update`, then drains and submits. Two runs of the
same request therefore emit the same intents in the same order.

Intents emitted from `finalize` are recorded as **declined** rather than
submitted: there is no bar left to execute them against, and an order that could
never fill would appear in the ledger as a rejection the rule did not cause.

## 11. Fill feedback

A rule must never assume an intent was filled. It learns from `on_fill`, which
Module 013 now calls — it declared the hook when Module 013 shipped and never
invoked it, which
[ADR-0022](adr/0022-the-engine-calls-the-fill-hook-it-declares.md) records and
fixes. The seam is one method on `StrategyContext` and three guarded lines in the
engine; a strategy without the hook pays one set-membership test per leg, and no
existing result moves.

Inside `on_fill` the position snapshots are current and the account snapshot is
**this bar's mark, taken before the fill** — stated rather than approximated,
because marking mid-bar would assert the accounting identities at an instant the
loop does not otherwise recognise.

`PositionUpdate` says what the exposure was and what it is, with
`was_opened`, `was_closed`, `was_reversed`, `was_increased` and `was_reduced`
computed against Module 013's own flatness epsilon. A reversal is reported as
such rather than as an open plus a close, so a rule cannot double-count entries.

Six feedback shapes are tested: a full fill, a partial fill under a Module 014
liquidity constraint, a venue rejection, a risk rejection from Module 015, a
cancelled order, and an intent declined before submission.

## 12. State, snapshots and replay

`StrategyState` holds five stores and a regime label: per-instrument signals,
per-instrument cooldowns, named integer counters, named finite reals, named
flags. Everything is typed, because a single untyped bag would serialise anything
and therefore validate nothing.

There is **no module-level mutable object** in this package, no class attribute
that accumulates and no cache keyed on anything a rule can reach, so two
instances of one strategy run side by side without seeing each other.

`StateSnapshot` carries canonical JSON, the strategy's identity, the replay index
and a digest over all three. Restoring refuses a snapshot whose payload was
edited, whose index was relabelled, or which came from a different strategy
configuration — a ten/thirty crossover restored from a twelve/twenty-six snapshot
would run, produce plausible numbers, and be neither strategy.

`RunnerSnapshot` adds the session tracker's position, for one reason: a tracker
restored empty would report a boundary on the first bar after a resume that a
continuous run never saw.

The tested property: a rule stepped to bar 29, snapshotted, restored into a fresh
instance and resumed produces **the same conclusions and the same intent
identifiers** from bar 30 onward as a continuous run.

## 13. Determinism

For an identical dataset, indicator and feature configuration, strategy code and
version, parameters, portfolio state and event sequence, the decisions are
identical. Four mechanisms make it so:

* identifiers are derived from content, not allocated;
* instruments are visited in the declared universe's sorted order;
* the per-bar and per-fill orderings are fixed;
* nothing in the package consults global randomness — asserted by a test that
  re-seeds NumPy between two runs and expects no difference.

A rule wanting a stochastic component takes a seed through its typed parameters,
where it lands in the parameter fingerprint and therefore in the run's identity.

## 14. Sessions

Taken entirely from Module 008. `SessionTracker` holds a `SessionEngine`, asks it
for the state at each bar, and reports the difference. Every flag on
`SessionEvent` — `is_open`, `is_weekend`, `is_holiday`, `is_half_day` — is copied
from Module 008's answer. There is no calendar here, no holiday list and no
timezone arithmetic.

Tracking is opt-in: a rule declaring no `SESSION_CALENDAR` gets no tracker and
pays nothing. One declaring one pays a `SessionEngine.state` call per bar, which
is stated here rather than discovered.

## 15. The journal

A backtest result says what happened to the orders that reached the book. It
cannot say what the rule *wanted*, and the difference is where most of the
interesting failures live: a rule whose every intent is refused for size, a rule
that signals five hundred times and emits four intents.

`StrategyJournal` records signals, submitted intents, and intents **declined
before submission** with the reason — the one class of refusal Module 013 never
sees, because a declined intent is one the runner never handed it.

It is bounded. A five-million-bar run over a rule that concludes every bar would
otherwise accumulate five million frozen records and the memory would arrive as a
mysterious plateau. The journal counts everything exactly and stores up to
`capacity` of each kind (100,000 by default), reporting that it truncated.
`journal_capacity=0` counts without storing, which is the setting a long sweep
wants.

## 16. Composition, and what is deliberately absent

A strategy is a *protocol*, not a base class, so composition needs no machinery
here: a rule that wraps another rule holds it, delegates `spec` and `on_bar`, and
is a strategy. The two seams that a wrapper would otherwise have to invent are
provided and are the only ones:

* **`Strategy` and `StrategyLifecycle`** — an object with a `spec` and an
  `on_bar` is a strategy, whatever else it is. A regime wrapper, a session
  filter or a risk overlay is that object holding an inner rule.
* **`SignalTranslator`** — the seam between a conclusion and a request. A study
  that wants a different expression of the same conclusions supplies a different
  translator rather than a different rule, which is what makes the two
  comparable.

Nothing else is provided, and the absence is deliberate. There is **no ensemble,
no voting, no weighting, no blending and no meta-strategy** in this module. Each
of those needs an answer to "which of these rules was right", and answering it
from inside the strategy layer is a selection with no record — which is exactly
what [ADR-0023](adr/0023-a-strategy-is-declared-not-discovered.md) forbids. A
combination of rules whose weights came from measured performance belongs above
the boundary, where the measurement and the selection can both be recorded.

The line is easy to state: a wrapper that decides from *market data* is a
strategy and belongs here; a wrapper that decides from *results* is a search and
does not.


## 17. Reference strategies

Four, and they are **fixtures rather than advice**.

| Rule | Parameters | What it proves |
|---|---|---|
| `buy_and_hold` | none | no dependencies, no warm-up, one entry held to the end — the control against which every other number is read |
| `ma_crossover` | `fast=10`, `slow=30` | two indicator dependencies, a composed warm-up, and reversal |
| `momentum_roc` | `period=20`, `threshold=0.0` | a dead band, a third state, a flat target that closes exactly once |
| `rsi_mean_reversion` | `period=14`, `oversold=30`, `overbought=70`, `cooldown=0` | an explicit exit distinct from a flat target, and state that must survive a snapshot |

**No profitability is claimed, implied or measured.** The parameters are the
published conventional ones, chosen because a reader already knows what they
mean, not because anything was tried. Nothing in the platform ranks these four,
tunes them, or reports a best. The architecture suite asserts the disclaimer is
present and that the words `outperform`, `alpha` and `expected return` appear
nowhere in the catalogue.

None of them names an instrument. Every one takes its universe from the caller.

## 18. Using it

### The short way

```python
from aqrp.strategies import MovingAverageCrossover, run_strategy

run = run_strategy(
    MovingAverageCrossover(universe=("EURUSD",), fast=10, slow=30),
    data={"EURUSD": bars},
    specs={"EURUSD": spec},
)

run.result.summary()  # what happened to the orders that reached the book
run.journal.counts()  # what the rule wanted, including what was declined
```

### With sizing, a bracket, costs and portfolio risk

```python
from aqrp.engine import RiskControls
from aqrp.execution import ReferenceExecutionModel
from aqrp.portfolio import InstrumentRegistry, PortfolioConfig, PortfolioRiskControl, RiskLimits
from aqrp.strategies import SizingInstruction, TargetPositionTranslator, run_strategy

control = PortfolioRiskControl(
    PortfolioConfig(
        initial_capital=100_000.0,
        instruments=InstrumentRegistry.from_specs(specs),
        limits=RiskLimits(max_gross_exposure=2.0, max_daily_loss=0.03),
    ),
    started_at=start,
)

run = run_strategy(
    MovingAverageCrossover(
        universe=("EURUSD",),
        translator=TargetPositionTranslator(
            sizing=SizingInstruction.risk_per_trade(0.01),
            stop_loss_fraction=0.02,
            take_profit_fraction=0.05,
        ),
    ),
    data={"EURUSD": bars},
    specs=specs,
    execution=ReferenceExecutionModel(),
    risk=RiskControls.of(control),
    observers=(control,),
)

control.portfolio.audit.rejection_reasons()  # what risk refused, and why
run.journal.reasons()  # what never reached risk, and why
```

### Building the request without running it

`build_request` returns the `BacktestRequest` and the runner, so a caller who
wants to inspect or modify the wiring can.

## 19. Performance

Measured on an idle development workstation, `pytest -m performance`. These are
*measurements*, not budgets; every assertion in the suite is a floor an order of
magnitude below.

| Operation | Rate |
|---|---|
| Decisions, no dependencies | ~24,000 decisions/s |
| Decisions, two declared indicators | ~10,500 decisions/s |
| Intent generation, with a bracket | ~11,400 intents/s |
| Whole replay, 100K bars, crossover | ~9,700 bars/s |
| Whole replay, one million bars | ~9,200 bars/s (108.5 s) |
| Decisions, five million bars | ~21,000 decisions/s (237.5 s) |
| Indicator integration overhead | ~2.2× the dependency-free path |
| Two instruments versus one | 1.67× |

Scaling is measured rather than assumed: ten times the bars costs under three
times linear on both the decision path and the whole replay, and the cost is
linear in the number of intents. The journal's memory is bounded whatever the
run's length, asserted at 300,000 bars.

## 20. Known limitations

**A feature producing several columns must be declared once per column.** The
declared set is built from each `FeatureSpec.name`, so a multi-output feature is
declared with an alias per output. Indicators do not have this limitation —
`BoundIndicator.column_names()` reports all of them.

**Parameter refusals carry Module 012's wording.** The schema is reused rather
than duplicated, so the inner `ValidationError` says "indicator". The typed
`StrategyParameterError` around it names the strategy and every declared
parameter.

**Session tracking costs a `SessionEngine.state` call per bar.** Module 008 has a
vectorised labelling path; the runner is bar-at-a-time and does not use it. A
session-aware rule over a very long series should expect that cost.

**The runner's generic trading specification is contract size one.** An
instrument for which no `TradingSpec` was supplied gets one, and the run warns —
which is right for a cash equity and wrong by five orders of magnitude for spot
FX. Supply the specs.

**A rule driven directly, outside a runner, is not warm-up gated.** The gate on
`on_bar` lives in the runner; the gate on `emit` lives in the context and applies
everywhere. Driving a rule by hand is a testing path, and it is the path the
harness in `tests/fixtures/strategies.py` uses.

**`initialize` cannot read prices.** It runs before the replay reaches its first
bar, by construction. Seed state there, not indicators.

## 21. Could this make an unsafe backtest look valid?

The question the module is reviewed against, taken in turn.

*Can a rule see information that would not have been available live?* Not through
the API: every price is cursor-bounded, the universe and the columns are
restricted, and there is no accessor that returns a raw array. Through code that
reaches around the API — capturing a series at construction — yes, as in any
framework; that is what the truncation invariant is for, and the control that
fails it is in the suite.

*Can a rule bypass risk?* No. It emits an intent; the runner is the only code
that submits, and everything after that is Module 013's and Module 015's. A rule
holds no reference to the order book, the position book or the account.

*Can a size be quietly larger than asked for?* No. A resolved size is snapped
**down** to the venue's grid, and a size Module 015 declines to compute is
recorded as a decline rather than replaced.

*Can a decision be taken on a warm-up value?* No. The runner gates `on_bar` on
the composed warm-up and the context refuses per-instrument when a declared
column is still `nan`; `emit` raises before the warm-up bar whatever the hook.

*Can a run look quieter than it was?* No. Declines are counted exactly even when
the journal truncates, rejections are in Module 013's ledger, risk refusals are
in Module 015's audit trail, and intents stranded after the last bar are warned
about rather than dropped.

*Can a searched result be mistaken for a written-down one?* Not from this layer,
which cannot search at all — and the identity of every configuration, including
the version of every indicator convention it reads, is in the run's manifest.

## 22. Completion checklist

| Criterion | Status |
|---|---|
| `ruff format --check` | clean |
| `ruff check` | clean |
| `mypy --strict` | clean |
| Architecture contract, including the new boundary | 0 violations |
| Previously completed modules | pass, unchanged |
| Unit, reference, look-ahead and adversarial tests | pass |
| Integration with Modules 011–015 | pass |
| Warm-up, determinism and snapshot/restore tests | pass |
| Performance benchmarks and scaling | measured, linear |
| Coverage gate | **93.06%** branch for `strategies`, against a gate of 85% |
| No `TODO`, placeholder or mock in shipped code | lint-enforced |
| No strategy optimisation, search, ML or research orchestration | boundary-enforced |
