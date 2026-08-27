# ADR-0042 — The connector transports, and does not decide

* **Status.** Accepted
* **Date.** 2026-08-26
* **Supersedes.** Nothing.
* **Amends.** The planned roadmap tail, for the fourth time. **Module 030 — MT5
  Integration & Market Connectivity** is inserted; REST API & Dashboard Backend
  moves from 030 to 031; Telemetry Export & Alerting from 031 to 032; MetaTrader 5
  Expert Advisor Export from 032 to 033; Public SDK from 033 to 034; Deployment
  from 034 to 035; the Columnar Time-Series Store from 035 to 036. The `mt5`
  package moves from the EA-export module onto this one, and EA export owns no
  package. No completed module moved, and nothing planned was dropped.

## Context

A Module 030 contract was supplied on 2026-08-26, headed "MT5 Integration &
Market Connectivity". In this platform Module 030 was *REST API & Dashboard
Backend*, and the only MetaTrader entry on the roadmap was Module 032, *MetaTrader
5 Expert Advisor Export* — a different job entirely.

This is the fourth mismatch between a supplied contract and the platform's
numbering. Two of the previous three
([ADR-0037](0037-the-memory-engine-vocabulary-is-extended-not-replaced.md),
[ADR-0039](0039-the-knowledge-base-gains-a-claim-model.md)) described work already
**complete** under another number and were resolved by extending in place. The
third ([ADR-0041](0041-measurement-observes-and-does-not-steer.md)) described
**planned** work and renumbered the tail. This one is the third kind again, and it
takes the same resolution for the same reason.

### The contract test decides the ordinal

`tests/architecture/test_contract.py` asserts that completed modules form a
contiguous prefix from 1:

```python
complete = sorted(m.number for m in contract.modules if m.status == "complete")
assert complete == list(range(1, len(complete) + 1))
```

Modules 001–029 are complete. Shipping MT5 connectivity as anything other than 030
would leave a gap or overwrite a number — so the work either **is** Module 030 or
it does not ship. The contract asked for it as Module 030; it is Module 030.

Renumbering the planned tail is established practice:
[ADR-0026](0026-data-validation-is-module-018.md) renumbered 019–035 when data
validation was inserted at 018, and ADR-0041 did it again last month. Every module
that moves here is `planned`, has no code, and is cited by number nowhere outside
the roadmap and this document.

### The harder question: who owns `mt5`

The package name was already reserved, by the planned EA-export module. Two
modules cannot own one package, so one of three things had to happen.

**Give connectivity a second package** — `broker`, or `mt5connect`. Rejected: two
packages both about MetaTrader, with the boundary between them invisible from
their names, and every future reader having to learn which one holds the thing
they want.

**Fold EA export into Module 030.** Rejected, and this is the important rejection.
They are not the same job and they do not have the same risk. Connectivity carries
an instruction to a terminal and records what came back; EA export *emits MQL5
source* and must prove the generated expert reproduces the platform's own backtest
within a stated tolerance. The second is a translation problem with a verification
obligation, and it is Module 033's whole reason for existing
(see [ROADMAP.md](../ROADMAP.md)). A module that both generated a strategy's code
and held the live connection to trade it is one refactor away from generating and
then sending, which is precisely the boundary this ADR exists to draw.

**Module 030 owns `mt5`; Module 033 extends it.** Chosen. It matches the shape the
roadmap already uses for a module that adds to an existing package — Module 031
(REST API) extends `interfaces` and owns nothing — and it puts ownership with the
module that builds the connection lifecycle, the transport seam and the record
types the generator will later want to reuse for its parity report.

## Decision

**Module 030 is the MT5 connectivity and data-integration layer, and nothing
else.** It owns `aqrp.mt5`, sits in the infrastructure layer, and is governed by
the `mt5-connects-and-does-not-decide` boundary in `architecture.yaml`.

The sentence the module is built around:

> **Module 030 connects and transports; it does not decide what to trade.**

### What that forbids, and why each

The architecture checker can enforce imports. It cannot enforce the six
prohibitions that actually matter here, so they are named in the boundary's
`reason`, guarded at runtime by `aqrp.mt5.guard`, and recorded here.

**Deciding what to trade.** No signal, no rule, no universe, no selection.
`MT5Adapter.submit` sends the `MT5TradeRequest` it was handed. A connector that
could decide would be a strategy with terminal access and no record of its
reasoning — the one component in the platform whose choices leave no trace in any
artefact, because there is no artefact.

**Sizing.** Volume arrives from the caller. Nothing in the package reads free
margin, equity or exposure to produce one. A connector that computed a volume
would be a risk model, and the risk model is Module 015, where the limit it
applied can be asked for.

**Inventing a stop or a target.** Server-side SL and TP are transported exactly as
supplied — never derived, never defaulted, and *never clamped to a broker's stops
level*. The last is worth stating because it is the tempting one: a stop rejected
for being too close to the market is annoying, and adjusting it is one line. But
deriving or moving a stop is the single decision that most changes a strategy's
return distribution, and made here it would be made in the layer nobody audits.
`SymbolInfo.stops_level` is recorded so a caller can do the clamping and own it.

**Loops.** No martingale, no grid, no trailing stop, no averaging-in. Each is
named explicitly in `guard.FORBIDDEN_NAME_FRAGMENTS` because each is a loop that
lives *naturally* at a connector: "the last one lost, send double" needs nothing
but a terminal and a memory of the previous fill. Naming them means adding one
fails a check rather than merely disappointing a reviewer.

**Retrying.** There is no retry, no backoff and no sleep anywhere in the package.
A re-sent order is a second order until the broker says otherwise. `MT5Request`
carries an `idempotency_key` so a caller can *detect* a duplicate — two
structurally identical requests derive the same `mq-` identity, with no clock in
it — and deciding to re-send remains the caller's, with their reason on their
record.

**Fabricating.** A failed call never produces rows. A timeout never produces an
outcome. A rejection never produces an execution. A gap is never filled. A broker
timestamp is never rewritten without the transformation being on the record.

### Three design decisions worth recording

**A broker timestamp is a raw integer plus a declared conversion.** MetaTrader
hands out integers whose meaning — seconds or milliseconds, in whose clock — is a
property of the terminal, not of the data. Many brokers run their server clock at
UTC+2 or UTC+3 with daylight saving and say so nowhere in the feed. Reading such an
integer as UTC shifts an entire history by hours and produces not one malformed
record. So every bar and tick keeps `time_raw` beside `server_time`, and the
`MT5TimeBase` that converted them sits in the batch's provenance *and inside its
fingerprint* — two otherwise identical batches read under two declared offsets are
different evidence and must not share an identity. An undeclared offset resolves in
UTC but serialises as `"unknown"`, never as `0`, so a later reader can tell a
stated fact from an inherited assumption.

**A broker failure is a value; an exception is for this side failing.**
`MT5Error` is the exception hierarchy; `MT5ErrorRecord` is the record of what the
terminal said. A retcode and a rejection reason are information the platform must
keep and fingerprint, and a traceback unwinds past the place that record would have
been written. Transports therefore return non-`OK` responses rather than raising,
and the exceptions that remain are about the machine (`MT5PackageUnavailableError`)
or about a record that contradicts itself (`MT5TradeError`).

**Three tickets stay three fields.** On a netting account MetaTrader's position
ticket equals the ticket of the order that opened it. Code that treats them as one
number works perfectly until it meets a hedging account, where they are unrelated
and every position it reports is attributed to the wrong order. `MT5Position`,
`MT5Order` and `MT5Deal` each carry their own ticket and cross-reference the others
by separately named fields; nothing in the package derives one from another.

### The `MT5` prefix on `MT5Bar` and `MT5Tick`

The supplied contract names these `Bar` and `Tick`. `aqrp.domain.Bar` and
`aqrp.domain.Tick` already exist and are the platform's own, so the connector's are
prefixed. This is not cosmetic. A domain `Bar` is a *validated* OHLC interval in
UTC with no broker in it; an `MT5Bar` is what a particular terminal delivered,
including the parts that are not valid — a record whose close sits outside its
range is evidence the platform must be able to store and report. `MT5Bar.to_domain_bar`
is the deliberate step between them, and it is the caller's, because it is the
moment the broker's clock becomes the platform's. Every other name in the contract
is used verbatim.

## Consequences

**Module 030 is complete** and Modules 031–036 are planned. `mt5` is owned by 030;
Module 033 will extend it.

**The core platform still installs and runs with no MetaTrader.** `import aqrp.mt5`
imports nothing from the vendor; `aqrp.mt5.runtime.load_metatrader5` resolves it at
send time. Verified: a clean subprocess importing `aqrp.mt5` leaves `MetaTrader5`
out of `sys.modules`.

**Module 033's job got smaller and clearer.** It emits MQL5 and proves parity. The
connection, the symbol resolution, the account and position records and the
execution receipts already exist, and its parity report can be stated in terms of
them.

**This module shipped build-only**, as its contract instructs: no dedicated unit,
integration, adversarial, performance or coverage suites. What was run instead —
116 smoke assertions across ten groups, plus doctests, `ruff`, `mypy --strict` and
the architecture contract — is recorded in [BUILD_LEDGER.md](../BUILD_LEDGER.md).
**Build verification is not equivalent to behavioural proof**, and
`MetaTrader5Transport` in particular has not been exercised against a running
terminal. [MT5.md](../MT5.md) §9 lists that and every other known limitation.
