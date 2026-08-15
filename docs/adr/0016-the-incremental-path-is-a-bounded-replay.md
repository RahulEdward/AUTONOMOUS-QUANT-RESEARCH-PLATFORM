# ADR-0016 — The incremental path is a bounded replay, not a per-indicator recurrence

* **Status:** accepted
* **Date:** 2026-08-11
* **Supersedes:** nothing
* **Amends:** nothing

---

## Context

A batch pipeline computes a whole series at once. A live engine has one new bar
and needs one new value. `PROJECT_STATUS.md` recorded this as one of two
decisions waiting for Module 012:

> A live engine updates one bar at a time and a pipeline computes a whole series
> at once, and the two must be proved equal. The feature engine has no
> incremental path at all, so this is new surface rather than an extension, and
> where it lives — a parallel class, a mode on the definition, a generator —
> should be recorded before it is written.

The requirement behind it is sharper than "support streaming". An indicator that
says one thing in a backtest and another in production is worse than one that
says neither, because the disagreement is discovered by trading it. Whatever the
incremental path is, its output must be *provably* the batch output.

Module 011 already has a chunked mode: `FeaturePipeline.stream` prepends the
previous `warmup` rows to each chunk and emits only that chunk's own rows. That
is exact for a bounded window and geometrically convergent for an exponential
one, and it is the right shape for a file that does not fit in memory. It is not
the shape a live feed has, which is one bar.

---

## Decision

**`IndicatorStream` keeps the last `history` bars and recomputes the indicator
over them, emitting the final value.** `history` defaults to the indicator's
warm-up plus one, which is the smallest buffer that can produce a value.

There is one implementation of every indicator, and the incremental path calls
it. Nothing is written twice, so nothing can drift.

For an indicator whose value at bar *t* depends only on bars in
`[t - warmup, t]` — which is what a declared, finite warm-up *means* — the
replayed value is not approximately the whole-series value, it **is** the
whole-series value. The suite asserts it for every indicator declaring
`StreamingSemantics.EXACT`, to within 1e-12, over three hundred bars.

---

## The alternative, and why it was rejected

**A per-indicator recurrence** is what most technical-analysis libraries do:
each indicator carries a small state object and an `update(bar)` method
implementing the incremental form of its own arithmetic.

It is faster — `O(1)` per bar rather than `O(history)` — and it is thirty-eight
second implementations of arithmetic that already exists. Each one can disagree
with its vectorised twin, and the disagreements are exactly the kind that
survive review: a Wilder average whose incremental form seeds from the first
observation while the vectorised form seeds from a simple mean produces a
plausible oscillator that is not RSI, and the difference is a quarter of the
answer after fifty bars.

The standing quality gate on duplicate implementations forbids it, and this is
the case the gate exists for. Two copies of one computation agree until one of
them is fixed.

The cost is real and is stated rather than hidden. An update over a twenty-bar
buffer is measured at about 140 microseconds — some seven thousand bars a second.
That is three orders of magnitude slower per bar than the vectorised path and
three orders of magnitude faster than any live feed delivers, which is the trade
being made. An indicator whose warm-up ran to thousands of bars would be a
different trade; `IndicatorStream.history` is a property a caller reads rather
than a number they discover.

---

## What is not exact, and what kind of not-exact it is

A single boolean would be a promise that holds for two thirds of the catalogue.
`StreamingSemantics` names three cases:

**`EXACT`** — a bounded window. The replay reproduces the whole-series answer
bar for bar. Twenty-nine of the thirty-eight shipped indicators.

**`CONVERGENT`** — an exponential recursion. The buffer's seed is formed
`history` bars ago rather than at the start of the series, so the residual is
the seed difference multiplied by `(1 - alpha)^(history - period)`: it decays
geometrically in the buffer length and never reaches zero. Raising `history`
shrinks it, and the suite asserts that it does. The exponential averages, the
Wilder-smoothed indicators, and everything built on them.

**`ANCHORED`** — a running total from a fixed origin: on-balance volume, the
accumulation/distribution line, a session-anchored volume-weighted average
price. The replay reproduces the *changes* and not the level, because the level
is whatever accumulated before the buffer began. This is not convergence — a
longer buffer does not shrink the difference toward zero, it merely moves the
origin — and calling it convergent would be the dishonesty.

`IndicatorStream.is_exact` answers the question directly, and the class refuses
nothing. A converging value is what a live engine actually has, and refusing to
produce one would push every caller into writing the recurrence this decision
exists to avoid.

---

## Where it lives

A **parallel class**, `aqrp.indicators.streaming.IndicatorStream`, rather than a
mode on the definition or a generator.

A mode on the definition would put per-bar state on a frozen dataclass that is
shared between threads and embedded in a cache key. A generator would make the
buffer's contents unobservable and would give a live engine no way to reset
after a feed outage — which is the operation that matters most, because
continuing across a gap computes a window spanning the outage and produces a
value measured over a different sample from every other value in the series.

A class carries the buffer, exposes `history`, `seen`, `semantics` and
`is_exact`, iterates its own buffer for inspection, and has a `reset`.

---

## Consequences

* `IndicatorStream` refuses a buffer shorter than the indicator's warm-up plus
  one: a stream that can never produce a value is a configuration error, not a
  stream that is quiet.
* The stream computes against a bare context — bars only, no auxiliary columns
  and no reference series. An indicator that read a whole-series column here
  would be reading data a live feed has not delivered, which is the look-ahead
  the class exists to avoid.
* Bars are validated by `BarChunk` on the way in, so an out-of-order bar from a
  reconnecting feed is refused rather than silently scrambling a window.
* `tests/performance/test_indicator_benchmarks.py` asserts the cost is linear in
  the series rather than quadratic — the failure mode of a buffer that silently
  grew, which produces correct numbers and cannot be seen by a correctness test.
* Module 011 is unchanged. Its chunked `stream` remains the answer for a large
  file; this is the answer for a live bar.
