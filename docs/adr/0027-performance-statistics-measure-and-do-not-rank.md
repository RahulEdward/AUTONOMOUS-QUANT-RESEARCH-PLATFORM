# ADR-0027 — Performance statistics measure, and do not rank

* **Status.** Accepted
* **Date.** 2026-08-18
* **Supersedes.** Nothing.
* **Amends.** Nothing. Module 019's ordinal, package and dependencies are as
  [ADR-0026](0026-data-validation-is-module-018.md) left them; this record adds
  the seventh research boundary and fixes three conventions the module could not
  be built without.

## Context

Modules 013 to 016 produce results. Module 019 is the first module in the platform
whose entire output is a *judgement-shaped number*: a Sharpe ratio, a profit
factor, a maximum drawdown. Everything above it — walk-forward, deflated Sharpe,
probability of backtest overfitting, optimisation, orchestration — consumes those
numbers and does arithmetic on them.

That position creates three problems that had to be resolved before a line was
written.

**A measurement can be chosen after the fact.** Module 013 could only ever choose
*what* to evaluate; Module 016 could only choose what a rule was. A statistics
layer that could reach a search module could choose *which number to report about
a result it had already seen* — and a metric selected because it flattered a run is
indistinguishable in every artefact from a metric somebody wrote down in advance.
Worse, it poisons the corrections: a deflated Sharpe ratio corrects for the number
of trials, and it cannot correct for a trial in the choice of statistic.

**Two numbers under one name are routinely not comparable.** A Sharpe ratio on
daily bars annualised at 252 and the same series annualised at 8 760 differ by a
factor of 5.9. A profit factor with break-even trades in the numerator and one
without them differ. A downside deviation divided by the sample size and one
divided by the shortfall count differ by `sqrt(n/k)`. None of these differences is
visible in the number, and every one of them is larger than most differences
between strategies.

**The absent number is the dangerous one.** A profit factor over a strategy with
no losing trade, a Sharpe ratio over a flat curve, a win rate over a result with
no trades, a market-impact line over a result that never recorded impact. The
convenient answer for all four is `0.0` or `inf`, and both are catastrophic: `0.0`
makes an unmeasured thing look measured and bad, `inf` makes it look measured and
perfect, and both sort.

## Decision

### 1. Module 019 carries the seventh research boundary, and it runs only upward

`aqrp.statistics` may not import `robustness`, `optimization`, `ml`,
`experiments`, `research`, `knowledge`, `memory` or `agents`, nor any package
owned by a roadmap module numbered after 019. Declared in `architecture.yaml`
under `boundaries:` and machine-checked as a fourth class of violation.

The boundary differs from its six siblings in one respect that is worth recording.
Modules 017 and 018 are forbidden the evaluation layers *below* them — the engine,
the cost models, the portfolio, the strategy framework — because a dataset or a
validator that could read a backtest result could be shaped to fit one. Module 019
is **permitted** all of them, because a completed result is precisely what it
reads. The prohibition runs only upward.

What the package must never do is stated positively as well: it does not generate,
mutate, rank, score, select or optimise a strategy; does not search a parameter
space; does not compare two results; does not return a best of anything; does not
choose a benchmark, a period, a subset or a grouping; and does not modify the
result it is handed.

One design consequence is worth naming. `Direction` — the metadata saying which
way is better for a metric — is a namespace of string constants rather than an
enumeration. An enumeration invites a branch, and a module that could branch on
"higher is better" could sort by it, which is the ranking this boundary forbids.

### 2. No convention has a default. Annualisation begins *undeclared*

`AnnualisationPolicy` starts at `AnnualisationBasis.UNDECLARED`, and while it is
there **every annualised metric reports `UNDEFINED`** with "no annualisation
convention was declared" as its reason. There is no 252 anywhere in the package
that is not attached to a named constructor a caller invoked by name.

This is deliberately inconvenient, and the inconvenience is the mechanism. The
alternative — defaulting to 252 — produces a plausible Sharpe ratio for an hourly
series that is 5.9 times too large, and produces it silently, for the caller who
did not know there was a question to answer.

The risk-free rate makes the same choice in the opposite direction: it defaults to
**zero and records that it did**. Zero is a defensible convention and absence is
not, so the result carries `"zero risk-free rate"` rather than nothing.

Every convention that moves a number — the variance divisor, the downside
threshold, the Omega threshold, the tail confidence, the quantile rule, the
kurtosis form — is a field on `StatisticsConfig`, reaches the result identity, and
is rendered into the report header.

### 3. `UNDEFINED` and `NOT_APPLICABLE` are different, and neither is zero

`MetricStatus` has three members.

| | Meaning | Example |
|---|---|---|
| `DEFINED` | There is a number. | A Sharpe ratio over 252 returns. |
| `UNDEFINED` | Every input was present; the mathematics has no answer. | A profit factor with no losing trade. |
| `NOT_APPLICABLE` | An input the metric needs was never in the source. | A win rate over a result with no trades. |

A zero denominator produces `UNDEFINED` with a reason. The infinite form exists —
`UndefinedPolicy.INFINITE` — for external formats that require it, is never the
default, and is recorded in the configuration when a caller sets it.

The distinction is not pedantry. It is the difference between "this strategy never
lost", "this strategy made no trades" and "nobody measured this", and a report that
renders all three as `0.00` has told a reader the same thing about three
completely different situations.

### 4. Recorded economics are analysed; nothing is re-modelled

Cost statistics are sums of lines the source already recorded. Module 014 owns what
trading costs, and this package runs no second cost model — a statistics layer that
re-derived a spread would eventually derive a different one from the execution
layer, and a report whose cost line disagrees with the equity curve beside it is
worse than one with no cost line.

A backtest result records commission, spread and slippage and nets market impact
and venue fees into its fill prices. Those two components are therefore
`NOT_APPLICABLE` unless the caller supplies Module 014's `CostBreakdown` records,
and the report says so in a warning. `impact 0.00` on a result that never measured
impact is indistinguishable from a strategy too small to move the market, and the
difference between the two is whether the strategy survives being scaled.

## Consequences

**A caller must declare an annualisation convention to get an annualised number.**
Sixteen of the 137 metrics are undefined until they do. This will be reported as a
bug at least once; the ADR is the answer.

**Reports carry three statuses and consumers must handle all three.** Module 020's
robustness gates, Module 023's experiment records and Module 028's reports each
have to decide what an absent metric means in their own context. That is the right
place for the decision and the wrong place for a substituted zero;
`MetricValue.or_default` exists for a caller that has made the decision explicitly,
and nothing inside this package calls it.

**Metric identifiers are permanent.** `risk.sharpe` is what a stored row, a report
column, a cache key and a caller's selection all name. A metric's *version* changes
when its quantity changes and invalidates every cached result produced under the
old definition; its identifier does not change at all.

**Namespace and category are separate axes.** `risk.sharpe` sits in the `risk`
namespace because that is where a reader looks, and in the `RISK_ADJUSTED` category
because that is how it is computed. One field cannot answer both questions — the
same argument [ADR-0026](0026-data-validation-is-module-018.md) records for keeping
a validation finding's severity apart from its category.

**Module 020 inherits a measurement it cannot influence.** Deflated Sharpe,
probability of backtest overfitting and every multiple-testing correction rest on
the number this module produced, and the boundary is what makes the correction mean
something: the trial count can be recorded honestly only if the statistic was not
itself a trial.
