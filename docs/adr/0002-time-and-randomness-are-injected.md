# ADR-0002 — Time and randomness are injected, never ambient

* **Status:** Accepted
* **Date:** 2026-08-03
* **Module:** 001

## Context

Two ambient dependencies destroy the two properties this platform exists to
provide.

**Time.** A component that calls `datetime.now()` is untestable and, during a
backtest, wrong: "now" in a simulation is the timestamp of the bar being
processed, not the time on the machine. Worse, a component that can read the
real clock can read data that the simulation has not yet reached. That is
look-ahead bias, it produces results that look excellent, and no amount of code
review reliably catches it.

**Randomness.** A single global seed appears to give reproducibility and does
not. Adding a new consumer of randomness shifts the numbers every existing
consumer sees, so a study's results change when unrelated code is added. Parallel
workers sharing generator state produce results that depend on scheduling. And a
single fold cannot be re-run in isolation.

## Decision

**Time is a `Clock` dependency.** Three implementations: `SystemClock` for
production, `FrozenClock` for deterministic tests, `SimulationClock` for
backtests. The engine advances the simulation clock bar by bar, so every
component asking for "now" sees exactly the instant the strategy sees. All
clocks return timezone-aware UTC; naive datetimes are rejected at every
boundary, never guessed.

**Randomness is derived, not global.** A root seed is recorded once per run. Every
component derives its own generator from that root plus a namespace path:

```python
scope = SeedScope(20260803)
generator = scope.generator("walk_forward", "fold", 3)
```

Derivation is a keyed BLAKE2b digest, so child streams are uncorrelated with
each other and with the root.

## Alternatives considered

**Monkeypatching `datetime.now` in tests.** Rejected. It fixes the test problem
and none of the correctness problem: production code can still read the wall
clock during a simulation.

**A module-level `current_time()` reading a global.** Rejected. It is global
mutable state under another name; two simulations in one process cannot coexist,
and the dependency is invisible in signatures.

**A single global seed via `random.seed()`.** Rejected for the reasons above.
`seed_all` exists solely as a compatibility measure for third-party code that
offers no way to inject a generator, and it *reports* which generators it
managed to seed rather than claiming success.

**Deriving child seeds by incrementing (`root + k`).** Rejected. Nearby seeds
produce correlated streams in several generators, which would quietly bias
results across folds.

## Consequences

**Positive.** Look-ahead bias becomes structurally impossible rather than
discouraged. Any fold can be re-run in isolation and reproduce exactly. Parallel
workers are reproducible. Tests assert on timestamps without flakiness.

**Negative.** Every component needing time or randomness declares it in its
constructor, which is more ceremony than calling a module function — and is the
point: the dependency is visible.

**Neutral.** `utils.timeutils.utc_now()` exists for code with no clock in scope
(CLI entry points, log stamping). Components that can be simulated must not use
it, and review enforces that.
