# ADR-0015 — An indicator is a feature with a bound parameterisation

* **Status:** accepted
* **Date:** 2026-08-11
* **Supersedes:** nothing
* **Amends:** [ADR-0014](0014-features-before-indicators.md)

---

## Context

[ADR-0014](0014-features-before-indicators.md) settled the *dependency* between
Modules 011 and 012: indicators are built on the feature engine's kernels and
not the other way round, and the boundary between the two is convention rather
than computation. It did not settle the mechanism. An indicator engine that
merely `import`s `aqrp.features.kernels` satisfies the letter of that decision
and gets almost none of its value.

Five things Module 011 already does are things an indicator set needs:

| What | Where it lives |
|---|---|
| Ordering a set by its dependencies | `features.graph.build_graph` |
| Composing warm-up along a chain | the same |
| Keying a cache on a recipe and an input | `features.cache.cache_key` |
| Executing vectorised, level-parallel or chunk-streamed | `features.pipeline` |
| Validating a frame for leakage, warm-up, constants and infinities | `features.validation` |

Each of the five is between one hundred and four hundred lines, each is tested,
and each has a subtlety that took a defect to find — the composed warm-up sums
rather than maximises, the streaming overlap is exact only for bounded windows,
the measured warm-up overrides the declared one. Writing a second copy of any of
them for indicators would produce two implementations that agree until one is
fixed.

There is also a requirement none of those five addresses on its own:
composability. A study wants the z-score of an RSI, an EMA of an ATR, an RSI of
a derived feature, and an indicator computed from the output of another
indicator. Every one of those is a dependency edge between two columns, which
is exactly what `features.graph` resolves — but only for things it knows about.

---

## Decision

**Every indicator registers its computation as a Module 011 feature**, through
`register_feature`, under the reserved factory family `indicator`.
`IndicatorRegistry` wraps `FeatureRegistry` rather than paralleling it: to
register an indicator is to register a feature, and there is no second path.

Concretely, `aqrp.indicators.registry._as_feature` adapts an
`IndicatorDefinition` into a `FeatureDefinition` whose

* `name` is `indicator.<name>`;
* `defaults` are the parameter schema's defaults, so Module 011 refuses a
  misspelled parameter at plan time as well as at bind time;
* `warmup` is the bound indicator's derived warm-up, so Module 011's graph
  composes it with everything downstream;
* `outputs` are the indicator's declared output suffixes;
* `compute` **binds before it computes**, so a specification that reached a
  pipeline without passing through `IndicatorDefinition.bind` is still validated
  against the schema.

`IndicatorPipeline` is a thin façade over `FeaturePipeline` that binds by
indicator name and reads results back by output name.
`IndicatorPipeline.features()` returns the underlying feature pipeline, so
anything Module 011 does that the façade does not wrap is one call away rather
than reimplemented.

`IndicatorCache` wraps `FeatureCache` for storage, eviction and accounting, and
adds only the parts of a key an indicator has and a feature does not: the
convention's **version**, the **symbol** and the **timeframe**.

`FeatureRegistry` gains one method — `unregister` — which is the symmetric half
of `register` and is what lets an extension be withdrawn. It is additive,
changes no existing behaviour, and is recorded in the changelog.

---

## Why the family prefix

The factory namespace `indicator.*` is reserved. Three things follow from it:

**A collision is impossible.** An indicator and a feature can never claim one
factory name, so importing `aqrp.indicators` cannot change what an existing
study means by `volatility.atr`.

**The listing is exact.** `aqrp features list --family indicator` is the
indicator catalogue, and `REGISTRY.names(family="indicator")` is the same set as
`INDICATORS.list()` — asserted by a test, because a set that drifted would mean
one of the two registries had grown an entry the other could not describe.

**The kind still records the computation.** ADR-0014 observed that `FeatureKind`
has no `INDICATOR` member, deliberately: an indicator belongs to whichever
family its arithmetic does. That holds. `indicator.atr` is a
`FeatureKind.VOLATILITY` feature; `indicator.bollinger_bands` is one too, while
belonging to the `CHANNEL` *category*. The kind describes the computation, the
category describes the question, and the namespace records that a convention is
attached.

---

## What this buys

**Composability with no special cases.** An indicator that reads another column
takes it as an input, and Module 011's graph orders the two and composes their
warm-ups. A sixty-bar z-score of a fourteen-bar ATR is not meaningful for 73
bars, and the frame knows it, without a line of Module 012 code being involved.

**The look-ahead sweep for free.** Module 011's leak check is structural — the
kind determines `leaks`, labels are excluded from the input matrix, and the test
suite recomputes over a truncated prefix. An indicator inherits all of it.

**One cache, one eviction policy, one set of statistics.** A study that mixes
features and indicators has one byte ceiling rather than two competing ones.

**A plugin's indicator is a first-class indicator.** `register_indicator` is the
only path, exactly as `register_feature` is the only path for a feature, so a
deployment's own convention is validated, warmed up, ordered, cached and swept
identically.

---

## What was rejected

**A parallel registry holding indicator implementations.** It would have needed
its own graph, its own cache, its own execution modes and its own validation —
about a thousand lines duplicating five tested components — and composing an
indicator with a feature would then have needed a bridge between the two
registries, which is the place a warm-up would eventually be composed twice or
not at all.

**A snapshot registry seeded from Module 011's.** Copying the shipped feature
definitions into a registry private to Module 012 would keep the global registry
untouched, at the cost of freezing the catalogue at import time: a plugin
registering a feature afterwards would be invisible to indicators, and a study
mixing the two would have to know which registry to ask.

**Registering under each computation's own family** — `trend.sma`,
`momentum.rsi`. It reads better and it is unsafe: `momentum.relative_strength`
already exists as the *computation*, and a catalogue that mixed conventions with
computations in one namespace would make the distinction ADR-0014 draws
invisible at exactly the point a caller has to make it.

**Making `FeatureKind` gain an `INDICATOR` member.** ADR-0014 rejected this and
nothing here changes the argument: an average true range is a volatility
computation whoever asks for it, and a kind that said "indicator" would stop a
study selecting every volatility column.

---

## Consequences

* Importing `aqrp.indicators` adds 38 factories to `aqrp.features.REGISTRY`.
  `aqrp features list` shows them; `aqrp features list --family indicator` is
  the indicator catalogue seen from Module 011's side.
* `FeatureRegistry.unregister` exists. Module 011's public surface grew by one
  method; nothing it already did changed.
* An indicator's column name carries the namespace: `indicator_rsi_14`,
  `indicator_bollinger_bands_2_20_upper`. Verbose, and self-describing in a
  frame of two hundred columns.
* `tests/unit/test_indicators.py::TestArchitecture` asserts the bridge in both
  directions — every indicator is a registered feature, and every
  `indicator.*` factory is a registered indicator.
* A study may name an indicator either way. `IndicatorPipeline.of("rsi")` and
  `FeaturePipeline.of(("indicator.rsi", {"period": 14}))` compute the same
  column, and the integration suite asserts it.
