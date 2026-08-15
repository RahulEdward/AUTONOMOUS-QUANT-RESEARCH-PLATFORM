# Indicators

How the platform turns Module 011's kernels into the *named conventions* a
strategy asks for, and how it proves that each one is the convention it claims
to be.

Module 012 owns [`aqrp.indicators`](../src/aqrp/indicators). This document is
the reasoning and the operator's reference; the docstrings are the API.

---

## 1. What this module owns, in one sentence

**Convention, not computation.**

A rolling standard deviation has no canonical window and is a *feature*. A
Bollinger band has one — twenty periods, two standard deviations, and the
*population* estimator — and being wrong about any of the three makes the output
not a Bollinger band. That distinction is
[ADR-0014](adr/0014-features-before-indicators.md), and this module is the side
of it that carries the published names.

Every rolling mean, exponential average, extreme, sum and division in this
package is a call into `aqrp.features.kernels`. Nothing here computes a mean. An
architecture test reads the catalogue's source and fails the build if a module
reaches for NumPy's own reductions instead.

What is added is the part that is genuinely an indicator's:

* the **defaults** practitioners mean by the name — RSI(14), MACD(12, 26, 9);
* the **seeding rule** a recursive average starts from;
* the **estimator** a dispersion uses;
* the **edge conventions** — whether a channel includes the current bar, what a
  tie resolves to, what happens when a denominator vanishes;
* the **reference values** that prove all of the above;
* the **incremental path** a live engine needs and a batch pipeline does not.

---

## 2. The mechanism: an indicator is a bound feature

Each indicator registers its computation in Module 011's registry under the
reserved `indicator` family. That is
[ADR-0015](adr/0015-indicators-are-bound-features.md), and everything in the
rest of this document follows from it.

```python
IndicatorPipeline.of("rsi")  # the indicator façade
FeaturePipeline.of(("indicator.rsi", {"period": 14}))  # the same column
```

Both compute `indicator_rsi_14`, and the integration suite asserts they agree.
An indicator is therefore ordered by the same dependency graph, warmed up by the
same composition, cached by the same key, validated by the same checks and
composed with features by the same pipeline — and none of those five exists
twice.

The practical consequence is that **composition needs no special cases**:

```python
FeaturePipeline.of(
    ("indicator.atr", {"period": 14}),
    ("indicator.ema", {"period": 10}, ("indicator_atr_14",)),  # EMA of an ATR
    ("transform.zscore", {"window": 60}, ("indicator_ema_10",)),  # z-score of that
)
```

Warm-up composes along the whole chain: 14, then 14 + 9, then 14 + 9 + 59.

---

## 3. The contract

Every indicator declares all of this, and the registry publishes it:

| | |
|---|---|
| `name`, `version` | The convention's identity. The version changes when the *numbers* change, never when the code is tidied |
| `category` | What question it answers: trend, momentum, volatility, volume, price, channel |
| `summary`, `formula`, `reference` | What it measures, how, and where the convention comes from |
| `schema` | Every parameter, its type, its bounds and the rules relating it to others |
| `outputs` | Each series it produces, with a stable name, a description, a dtype, its own warm-up and its own look-ahead class |
| `look_ahead` | `causal`, `forward_looking` or `label_generating` |
| `streaming` | `exact`, `convergent` or `anchored` |
| `vectorised`, `deterministic` | Both true throughout the shipped catalogue, declared so a study can assert rather than assume |
| `reuses` | The Module 011 kernels it binds to — machine-readable, and resolved by a test |
| `accepts_input` | Whether it can be applied to another column instead of a price field |

```bash
aqrp indicators inspect macd --json
```

A **definition** is a declaration; a **binding** is a decision. Binding validates
one parameterisation, and the binding is what a study records, what a cache keys
on and what a pipeline computes.

---

## 4. The catalogue

Thirty-eight conventions producing fifty-four columns.
`aqrp indicators list` prints the live registry, which is the only reliable
answer once a plugin has extended it.

| Category | Members |
|---|---|
| `trend` | SMA, EMA, WMA, HMA, DEMA, TEMA, MACD, ADX, Aroon, linear regression, linear regression slope |
| `momentum` | RSI, stochastic, stochastic RSI, ROC, momentum, Williams %R, CCI, ultimate oscillator |
| `volatility` | true range, ATR, standard deviation, historical volatility |
| `channel` | Bollinger bands, Keltner channels, Donchian channels |
| `volume` | OBV, accumulation/distribution, VWAP, volume SMA, volume ratio, money flow index |
| `price` | typical price, median price, weighted close, high-low range, close-to-close return, log return |

**The bands, the directional indicators and the signal lines are *outputs*, not
entries.** `macd.signal`, `adx.plus_di`, `bollinger_bands.upper`,
`donchian_channels.lower` and `keltner_channels.upper` are each addressable by
name and carry their own description, warm-up and look-ahead class. Registering
an upper band as a separate indicator would compute its own middle line, which
is the same arithmetic written twice — and the second copy is the one that would
be fixed a month later than the first.

```python
result = IndicatorPipeline.of("macd", "bollinger_bands").build(context)
result.values("macd", "histogram")
result.values("bollinger_bands", "percent_b")
```

**Two conventions are bindings rather than implementations.** The close-to-close
return and the log return *are* Module 011's `returns.simple` and `returns.log`
at a stated horizon, so they call the registered feature rather than recomputing
it. That is the strongest available form of the no-duplication rule: there is one
implementation, and the indicator is a name and a default pointed at it.

---

## 5. The conventions, stated

Where implementations disagree, the platform makes one choice, documents it,
makes it deterministic, and proves it against a reference. These are the choices
that change the numbers.

### EMA initialisation

**Seeded from the simple mean of the first `period` observations**, then
recursed with `alpha = 2 / (period + 1)`.

Module 011's `ewm_mean` seeds from the first finite observation — pandas'
`ewm(adjust=False)`. That is the right default for a *feature*: no minimum
history, a value at every bar, no claim about which window is standard. It is
not the EMA a chart draws.

The two disagree for a long time. With a fourteen-period Wilder decay the seed
still carries about `(13/14)^n` of the answer: a quarter of it after fifty bars
and a tenth after a hundred. An RSI seeded either way is a plausible-looking
oscillator; only one of them is RSI.

`aqrp.indicators.smoothing` holds exactly this one idea, and holds it once:

```python
seeded = sma_seed(true_range, 14)  # everything before the seed becomes nan
average = wilder_mean(seeded, 14)  # Module 011's recursion, unchanged
```

`sma_seed` replaces the first `period` observations with their mean, at the
position of the *last* of them. Module 011's recursion starts at the first
finite observation and seeds itself from it, so feeding it that series **is** the
published convention — expressed without a second recursion existing anywhere.

### Wilder smoothing

The same seeding, with `alpha = 1 / period`. Equivalent to a `2n - 1` span,
which is the commonest off-by-one in the subject — which is why
`aqrp.features.kernels.wilder_mean` is its own function and nothing here
converts between the two.

Used by RSI, ATR, ADX and everything built on them.

### The true range at the first bar

**Undefined.** A true range names the previous close, so a fourteen-period
average true range is defined from bar fourteen and not bar thirteen — which is
where every reference implementation puts it.

Module 011's `FeatureContext.true_range` instead fills the first bar with the
bar's own range, which is the right choice for a feature: it is defined, it is
correct, and it stops a warm-up bar propagating into every average built on it.
Both answers are right for their purpose, and the difference between them is
exactly the kind of convention this module owns.

### Bollinger dispersion

**Population** — dividing by `n`, not `n - 1`. That is Bollinger's own definition
and every charting package's.

It is *not* the platform's default elsewhere: Module 011 uses the sample form,
because a rolling window is a sample of a longer process and the population form
biases dispersion downward by `(n-1)/n`. At twenty periods the sample band is
about 2.5% wider — a quarter of a band width, and enough to change which bars
touch it. The parameter is explicit, the default is the published one, and a
test asserts the two disagree.

### Donchian channels include the current bar

The charting convention. It makes the channel a description of the window rather
than a breakout signal: a bar that sets a new high *is* the upper band, so
`close >= upper` is true by construction rather than informative.

A breakout study wants the channel as it stood before the bar, which is
`transform.lag` at one period — a composition, not a second indicator.

### Aroon's window is `period + 1` bars

The indicator counts *bars since* an extreme, so a fourteen-period Aroon looks at
fifteen bars: the current one and the fourteen before it. An implementation using
`period` bars reports 100 one bar too eagerly. **A tie resolves to the most
recent bar** — a fresh high that equals the previous high is a fresh high.

### Historical volatility states its annualisation

Module 011 refuses to annualise at all, because the bars-per-year figure depends
on the instrument's calendar and a feature that guessed one would encode a
convention no reader could see. An indicator may guess, provided it says so:
`periods_per_year` defaults to 252 and appears in the metadata, the column name
and the cache key.

### VWAP is session-anchored

A volume-weighted average price is a *session* measure — it is what an execution
desk is benchmarked against for that day — so it resets at each local calendar
date, reckoned in the context's own timezone. A rolling-window VWAP is a
different quantity and is Module 011's `volume.vwap_distance`; it is not
duplicated here.

### A vanishing denominator is `nan`

A window in which the price never moved has no relative strength, no position
within its range and no deviation from its mean. The three plausible substitutes
— 0, 50 and 100 — are all values a study would read as information, and one of
them is the value the indicator takes at its most extreme. `safe_divide`
produces the honest answer without anything in the catalogue deciding.

### Unreported volume

Zero volume is treated as *unreported* rather than as "nothing traded" — Module
011's judgement, followed rather than re-litigated. The exception is the two
running totals, where a non-finite contribution is nothing rather than a poison:
`cumulative_sum` makes that choice for the same reason `rolling_sum` makes it
inside a window.

---

## 6. Warm-up is derived, never written down

Each output declares its warm-up as a function of the bound parameters, built
from two operations in `aqrp.indicators.warmup`:

```python
chain(a, b)  # stages applied one after another: their warm-ups ADD
longest(a, b)  # branches computed side by side: take the LARGEST
```

MACD's signal line, for instance, is

```python
chain(longest(exponential(fast), exponential(slow)), exponential(signal))
```

— 25 + 8 = 33 bars at the published defaults, and *not* 26. Taking the maximum
instead is the error Module 011's graph exists to prevent, and writing the
derivation out with these two functions makes it visible in the definition rather
than hidden in a constant.

Three statements generate every warm-up in the catalogue: a simple average of
`n` values is defined from the `n`-th bar; an average seeded from a simple mean
inherits that warm-up; and a quantity needing a previous bar starts one bar
later.

**The indicator's warm-up is the longest of its outputs'**, because a row is
usable only when every one of its columns is. Module 011's graph then composes
that with everything downstream.

The suite asserts something stronger than "the declaration is safe": for every
shipped indicator at its **published defaults**, and for every one of its
outputs, the declared warm-up is *exactly* the position of the first finite
value. A declaration larger than the truth discards usable data; one smaller
feeds a model rows computed from a partial window, and only the second is
invisible.

At other parameterisations the declaration is a bound rather than an identity,
and the bound holds in the direction that matters: the declared value is never
*less* than the measured one. It can be more, because at a degenerate
parameterisation a value can be undefined for data reasons rather than window
reasons — a one-period directional index is undefined at an inside bar, and no
function of the parameters can know whether the second bar of a series is one.
The pipeline records the larger of the declared and the measured warm-up for
exactly this case.

---

## 7. Look-ahead

Every shipped indicator is `causal`, and the claim is checked in two ways.

**Structurally.** The declared look-ahead class is checked against the feature
kind the computation registers under. Module 011 derives `leaks` from the kind
rather than from a flag an author can forget, so an indicator that declared
itself causal while registering as a label — or the reverse — is refused at
construction.

**By sweep.** Every registered indicator is computed twice, once over a series
and once over a truncated prefix of it, and the overlapping values must agree to
1e-9. An indicator that read bar `t+1` would disagree at the truncation point.
This is the check that finds look-ahead in an indicator nobody thought about.

The sweep's **control case** is asserted too: a deliberately forward-looking
indicator is registered in an isolated registry and required to *disagree*, so
the sweep is known to be capable of failing.

---

## 8. Execution

| Mode | Shape | Agreement |
|---|---|---|
| vectorised | the whole series at once | the reference |
| parallel | each dependency level across threads | **identical**, asserted |
| chunked stream | chunk by chunk with a warm-up overlap | **identical** for bounded windows |
| bar at a time | a buffer of `warmup + 1` bars, replayed | **identical** for bounded windows |

The first three are Module 011's, unchanged. The fourth is
`IndicatorStream`, and it is
[ADR-0016](adr/0016-the-incremental-path-is-a-bounded-replay.md):

```python
stream = IndicatorStream(INDICATORS.bind("rsi", period=14))
for bar in feed:
    update = stream.update(timestamp=..., open=..., high=..., low=..., close=..., volume=...)
    update.value
```

**It replays rather than recurses.** Thirty-eight per-indicator update rules
would be `O(1)` per bar and would be thirty-eight second implementations of
arithmetic that already exists — each able to drift from its vectorised twin, in
exactly the way a differently seeded Wilder average drifts. There is one
implementation, and the incremental path calls it.

The cost is stated rather than hidden: about 140 microseconds per bar for a
twenty-bar buffer, or some seven thousand bars a second. Three orders of
magnitude slower per bar than the vectorised path, and three orders of magnitude
faster than any live feed delivers.

### What is not exact says which kind of not-exact it is

`StreamingSemantics` names three cases, because one word covering all three
would be a guarantee that holds for one:

**`exact`** — a bounded window. The replay *is* the whole-series answer. Most of
the catalogue.

**`convergent`** — an exponential recursion. The buffer's seed is formed
`history` bars ago, so the residual decays geometrically in the buffer length
and never reaches zero. Raising `history` shrinks it, and a test asserts that it
does.

**`anchored`** — a running total from a fixed origin: OBV, the
accumulation/distribution line, a session VWAP. The replay reproduces the
*changes* and not the level. This is not convergence — a longer buffer moves the
origin rather than shrinking the difference — and calling it convergent would be
the dishonesty.

```python
IndicatorPipeline.of("sma", "ema", "obv").inexact_indicators  # ('ema', 'obv')
IndicatorStream(INDICATORS.bind("rsi")).is_exact  # False
```

---

## 9. Parameters

Strongly typed, bounded, and checked against each other. **Nothing is silently
corrected.**

```python
INDICATORS.validate("macd", {"fast": 30})
# ValidationError: these indicator parameters are an incompatible combination
#   left='fast=30', right='slow=26', reason='the fast average must be shorter …'
```

| Refused | Because |
|---|---|
| `perid=14` | A misspelling that silently used the default is a study reporting one parameterisation and computing another |
| `period=0` | Not clamped to 1; a zero-length window is how an empty column is produced |
| `multiplier=-2` | Not clamped to 2; a negative multiplier is a band drawn inside out |
| `multiplier=inf` | An infinity survives every later operation |
| `period=True` | Python says `True == 1`, which would quietly become a one-bar average |
| `period=14.5` | A different period, not a different spelling of one |
| `fast=30, slow=26` | Named as an incompatible combination, with the reason |

`period=14.0` **is** accepted and narrowed to `14`: JSON has no integer type, so
a stored specification round-trips `14` as `14.0` and refusing it would make
every record unreadable.

---

## 10. Caching

`IndicatorCache` wraps Module 011's `FeatureCache` for storage, eviction and
accounting — there is one byte-bounded LRU in the platform, not two — and adds
the parts of a key an indicator has and a feature does not.

The key covers: **indicator name, version, parameters, inputs, symbol,
timeframe, dataset digest, execution configuration.**

Three of those are the reason the class exists:

* **the version**, because two versions of one convention produce different
  numbers under the same name;
* **the symbol and the timeframe**, because a `FeatureContext` carries bars and
  not a name, and two currency pairs loaded over the same span with the same bar
  count share a derived digest — which is the case in which serving one's
  average true range for the other is undetectable.

```python
cache = IndicatorCache()
values = cache.compute(bound, context, symbol="EURUSD", timeframe="1m")
```

A **partial hit is treated as a miss**. Returning some of a Bollinger band's
five columns and recomputing the rest would produce a set of columns that never
coexisted.

Measured cold against warm over 500,000 bars and four indicators: **539 ms → 0.5
ms**.

---

## 11. Reference validation

The completion criterion is that every convention matches a reference, and a
reference is only a reference if it was written *without* the implementation.
There are two, and neither shares a line of code with `aqrp.indicators`.

**Explicit loops, written from the published formulas.**
`tests/unit/test_indicator_reference.py::Naive` is `O(n·w)` Python transcribed
from the definitions: every window summed explicitly, every recurrence written
out. Twenty-four of the thirty-eight conventions are compared against it over a
random four-hundred-bar series, to 1e-9 - every one whose arithmetic a loop can
restate, which is all of them except the six that are a single subtraction and
the eight whose loop would be a transcription of the same three lines.

**An analytic fixture.** `tests/fixtures/indicator_reference.json` holds a
forty-bar series whose every indicator value is closed-form — the close is the
integers 1 to 40, the high one above and the low one below — together with the
value each convention takes at the last bar and the derivation in one sentence.
Forty-nine expectations covering all thirty-eight indicators, each checkable
with a pencil:

| Indicator | Value at bar 40 | Because |
|---|---|---|
| `sma(5)` | 38 | the mean of five consecutive integers is the middle one |
| `ema(5)` | 38 | seeded at `c-2`, the recursion holds `c-2` exactly on a unit ramp |
| `wma(10)` | 37 | a linearly weighted mean of a unit ramp is `c - (n-1)/3` |
| `macd` | 7 | `EMA(12) = c-5.5` and `EMA(26) = c-12.5`, so the line is constant |
| `rsi(14)` | 100 | a strictly rising series has no losses |
| `atr(14)` | 2 | every true range is the constant bar range |
| `adx(14)` | 100 | `+DM` is 1 and `-DM` is 0 at every bar |
| `cci(20)` | 126.67 | deviation 9.5 over `0.015 × 5` |
| `stochastic` | 93.33 | the close sits 14 above a low, in a range of 15 |
| `stochastic_rsi` | *undefined* | a constant RSI has no range to sit in |

The two catch different things. The loops catch an error in the general case;
the fixture catches an error a second implementation would make too — a misread
formula, a wrong constant, an off-by-one in a seeding rule.

And two **controls**, so the references are known to be capable of failing: an
EMA seeded Module 011's way must *disagree* with the published one, and a
Bollinger band on the sample estimator must disagree with the population one.

---

## 12. Edge cases

Every one of these is exercised across the whole catalogue:

| Case | Behaviour |
|---|---|
| `nan` at the start | The column recovers; a leading gap does not poison it |
| An isolated `nan` | Only the windows containing it are `nan` |
| A constant price | RSI, the stochastic and the CCI are `nan`, not 0, 50 or 100 |
| A zero-range bar | Contributes nothing to accumulation/distribution |
| Zero volume | Unreported, so a volume average is `nan` rather than zero |
| Price levels of 1e-8 and 1e8 | Every indicator stays finite; nothing produces an infinity |
| Insufficient history | All warm-up, no error |
| Duplicate timestamps | Computed as the bars they are; refusing them is Module 007's job |

---

## 13. The extension point

There is exactly one path, and the shipped catalogue uses it:

```python
from aqrp.features.kernels import rolling_max, rolling_min, safe_divide
from aqrp.features.spec import FeatureKind
from aqrp.indicators import (
    IndicatorCategory,
    IndicatorDefinition,
    IndicatorOutput,
    Parameter,
    ParameterSchema,
    register_indicator,
    warmup,
)
from aqrp.indicators.sources import series_for


def _compute(context, bound):
    period = bound.integer("period")
    values = series_for(context, bound)
    highest = rolling_max(values, period)
    lowest = rolling_min(values, period)
    return {"": safe_divide(values - lowest, highest - lowest)}


register_indicator(
    IndicatorDefinition(
        name="range_position",
        version="1.0.0",
        category=IndicatorCategory.MOMENTUM,
        kind=FeatureKind.MOMENTUM,
        summary="Where the price sits in its trailing range, as a fraction.",
        schema=ParameterSchema(
            parameters=(Parameter.integer("period", 20, "Bars the range covers."),)
        ),
        outputs=(
            IndicatorOutput(
                name="range_position",
                description="Zero at the window low, one at its high.",
                warmup=lambda bound: warmup.simple(bound.integer("period")),
            ),
        ),
        compute=_compute,
        formula="(P - min(P, n)) / (max(P, n) - min(P, n))",
        reference="A deployment's own convention.",
        reuses=("aqrp.features.kernels.rolling_max", "aqrp.features.kernels.rolling_min"),
    )
)
```

A deployment's own indicator is validated, warmed up, ordered, cached, composed
and swept for look-ahead exactly as a shipped one is, because there is no second
path.

**A duplicate name is refused** unless the replacement carries a *strictly
greater* version — so a change is visible in every record that carries the
version, and cannot be made by a plugin that merely re-imported.

---

## 14. Command line

```bash
aqrp indicators list                       # the live registry
aqrp indicators list --category momentum
aqrp indicators search "moving average"
aqrp indicators inspect macd               # the whole contract
aqrp indicators inspect sma -s period=50   # at a parameterisation
aqrp indicators validate macd -s fast=30   # without computing anything
aqrp indicators run prices.csv -i rsi -i atr --workers 4
aqrp indicators benchmark prices.csv --symbol EURUSD
aqrp --json indicators inspect bollinger_bands
```

`inspect` exists because the commonest question about an indicator is not how to
call it but *which* definition of it this is, and that question has a different
answer in every package.

---

## 15. What this module deliberately does not do

**No per-indicator incremental recurrence.** See §8 and
[ADR-0016](adr/0016-the-incremental-path-is-a-bounded-replay.md).

**No separate indicators for bands and signal lines.** They are outputs. See §4.

**No configuration section.** The package's boundary is pure computation over
bars: no I/O, no configuration and no clock, so every indicator is testable
against a hand-written twelve-bar fixture. Execution options — workers, cache
size, dtype — are Module 011's `features` section, because they are properties
of the pipeline that executes both.

**No pattern recognition, no candlestick patterns, no chart geometry.** Those
are classifications rather than published numeric conventions, and their
"reference implementations" disagree with each other about what a hammer is.

**No indicator persistence.** The cache is in-process and bounded in bytes. A
store is Module 033's subject.

**No trading rules.** An overbought threshold is a strategy's decision, not an
indicator's. The catalogue reports the number; Module 016 decides what to do
about it.

---

## 16. Measured performance

On an idle development workstation. These are *measurements*, not budgets — the
number that matters is the trend, and every assertion in the suite is a floor an
order of magnitude below.

| Operation | Rate |
|---|---|
| `sma` × 1M bars | ~29,500,000 bars/s |
| `sma`, period 20 / 200 | ~22,000,000 / ~20,200,000 bars/s |
| `ema` × 1M bars | ~10,800,000 bars/s |
| `atr` × 1M bars | ~8,200,000 bars/s |
| `cci` × 1M bars | ~5,000,000 bars/s |
| `rsi` × 1M bars | ~4,800,000 bars/s |
| `adx` × 1M bars | ~2,200,000 bars/s |
| Bollinger bands, 5 outputs × 1M bars | ~26,300,000 values/s |
| Three-indicator chain × 1M bars | ~13,300,000 values/s |
| Whole catalogue, 54 columns × 1M bars | ~10,500,000 values/s (5.2 s) |
| Streaming 2M bars, peak frame | ~2,600,000 bars/s, 2.5 MiB |
| Parallel, 4 workers vs 1 | 1.14× (recorded, not asserted) |
| Cache, cold vs warm | 539 ms → 0.5 ms |
| Bar-at-a-time, 20-bar buffer | ~140 µs/bar (~7,000 bars/s) |

The window-independence is the figure that matters: a 200-period average costs
about 9% more than a 20-period one rather than ten times more, because the
kernel underneath it is Module 011's cumulative-sum form.

Reproduce them with:

```bash
pytest tests/performance/test_indicator_benchmarks.py -m performance -s
```
