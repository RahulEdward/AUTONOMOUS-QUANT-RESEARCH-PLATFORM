# MetaTrader 5 integration

Module 030. Owns `aqrp.mt5`. Layer 7, infrastructure.

> **Module 030 connects and transports; it does not decide what to trade.**

Everything below follows from that sentence. If you read one other section, read
[§9, Known limitations](#9-known-limitations) — it is the honest list of what this
layer cannot do, what brokers do differently, and what has not been verified.

---

## 1. What this is, and what it is not

**It is** the seam between AQRP and a MetaTrader 5 terminal: connection
lifecycle, terminal identity, symbol resolution, historical bars and ticks,
account state, positions, orders, deals, and the normalisation of a broker's trade
answer into an AQRP execution receipt. Every external operation is an explicit
request and an explicit response, and every record fingerprints from its content
alone.

**It is not** a trading system. There is no signal, no rule, no sizing, no stop
calculation, no martingale, no grid, no trailing stop, no retry, no optimisation
and no search anywhere in the package. Those belong to Modules 015, 016 and
019–027, which sit above this layer and call into it — see
[ADR-0042](adr/0042-the-connector-transports-and-does-not-decide.md).

**It is not** the MQL5 Expert Advisor generator. That is Module 033, which will
*extend* this package rather than own it. Generating a strategy's code and holding
the connection that trades it are two jobs, and one module doing both is one
refactor away from doing them together.

---

## 2. The twenty guarantees, and where each lives

| # | Guarantee | Where it is enforced |
|---|---|---|
| 1 | No connection at import time | `runtime.py` — the vendor package is resolved at send time only |
| 2 | Connections are explicit and lifecycle-managed | `MT5Connection.open` / `.close`, six states |
| 3 | No hidden singleton | no module-level handle, no `get_connection`, no `atexit` |
| 4 | One connector cannot control another's terminal | `guard.check_identity_matches`, called on every response |
| 5 | Every request has explicit identity | `MT5RequestContext`, required on `MT5Request` |
| 6 | Every response preserves provenance | `DataSourceIdentity` on every batch |
| 7 | Historical retrieval is reproducible | `batch_identity`, clock-free, order-sensitive |
| 8 | Broker timestamps are never silently rewritten | `MT5TimeBase` + `time_raw` on every row |
| 9 | Missing data is explicit | `ValueStatus`, `MT5RangeCoverage`, `None` never `0` |
| 10 | Rejection is never execution | `guard.check_execution_is_not_invented` |
| 11 | Requested price ≠ executed price | `MT5TradeRequest.price` vs `TradeResult.executed_price` |
| 12 | Requested volume ≠ executed volume | `.requested_volume` vs `.executed_volume` |
| 13 | Partial fills are explicit | `MT5TradeOutcome.PARTIALLY_FILLED`, `.unfilled_volume` |
| 14 | Order/deal/position identities distinct | three record types, three ticket fields |
| 15 | Connection failure cannot become market data | `guard.check_data_is_not_fabricated` |
| 16 | Timeout is never success | `MT5TradeOutcome.UNKNOWN`, `TradeError` |
| 17 | Duplicates are detectable | `idempotency_key` inside `MT5Request.request_id` |
| 18 | Capabilities are declared, not assumed | `MT5Capabilities.require` on every adapter method |
| 19 | No strategy or research decision | `guard.verify_no_decision_surface` + architecture boundary |
| 20 | Modules 031+ are not imported | `forbid_later_modules: true` in `architecture.yaml` |

---

## 3. The layout

| File | What it holds |
|---|---|
| `errors.py` | Eleven typed failures |
| `enums.py` | Sixteen closed vocabularies |
| `serialization.py` | Field helpers, and `MT5TimeBase` — the one place time is converted |
| `identity.py` | Seven content-digest registers (`mc-`, `mq-`, `mp-`, `ms-`, `mb-`, `mn-`, `mr-`) |
| `guard.py` | The boundary, enforced at four moments |
| `capabilities.py` | `MT5Capabilities` — what this broker can actually do |
| `terminal.py` | `MT5ConnectionConfig`, `MT5TerminalIdentity`, `MT5Terminal`, `Secret` |
| `transport.py` | `MT5Request`, `MT5Response`, `MT5ErrorRecord`, the `MT5Transport` protocol |
| `connection.py` | `MT5Connection`, `MT5ConnectionStatus` |
| `symbols.py` | `SymbolInfo`, `SymbolResolver` |
| `market_data.py` | `MT5Bar`, `MT5Tick`, batches, requests, `MarketDataResponse`, `MT5DataSource` |
| `account.py` | `Balance`, `Equity`, `Margin`, `FreeMargin`, `MarginLevel`, `AccountSnapshot`, `MT5Account` |
| `positions.py` | `MT5Position`, `MT5Order`, `MT5Deal` and their three snapshots |
| `trading.py` | `MT5TradeRequest`, `MT5TradeResponse`, `TradeResult`, `TradeRejection`, `TradeError`, `ExecutionReceipt` |
| `adapter.py` | `MT5Adapter`, `classify_outcome`, `detect_bar_defects` |
| `runtime.py` | The optional `MetaTrader5` import, on demand |
| `replay.py` | `RecordedTransport` — answers from a recording, refuses what it has not got |
| `terminal_transport.py` | `MetaTrader5Transport` — the only file that touches the vendor package |

---

## 4. Time, which is the hard part

MetaTrader hands out **integers**. What an integer means — seconds or
milliseconds, and in whose clock — is a property of the terminal and the broker,
and it is not written anywhere in the data.

Most retail brokers run their server clock at **UTC+2 or UTC+3, with daylight
saving**. Reading such an integer as UTC shifts an entire history by two or three
hours and produces **not one malformed record**. Every bar looks fine. Every
session boundary is wrong. Every intraday study built on it is wrong in a way that
survives every plausibility check anybody runs.

So the conversion is a declared, recorded transformation:

```python
from aqrp.mt5 import MT5TimeBase

base = MT5TimeBase(server_utc_offset_minutes=180, server_timezone_label="EET")
base.resolve(1_754_179_200).isoformat()  # '2025-08-03T03:00:00+03:00'
base.is_declared  # True
```

Three properties follow:

* **The raw integer survives.** `MT5Bar.time_raw` is on every bar, beside
  `server_time`. A reader who disagrees with the declared offset recomputes; a
  reader handed only a `datetime` cannot.
* **The declaration is inside the fingerprint.** `DataSourceIdentity.source_id`
  hashes the `MT5TimeBase`, so two otherwise identical batches read under two
  offsets are different evidence and cannot share an identity.
* **An undeclared offset is recorded as undeclared.** Instants resolve in UTC, but
  `is_declared` is `False` and the serialised form writes `"unknown"`, never `0`.
  A zero is a claim; this is the absence of one.

`MT5TimeBase` never parses `server_timezone_label`. Broker labels — `"EET"`,
`"GMT+3"` — are not IANA identifiers, and treating them as such is how an hour goes
missing twice a year. The label is recorded verbatim and the *offset* is what acts.

**Converting to platform time is a deliberate step.** `MT5Bar.to_domain_bar()` is
where the broker's clock becomes the platform's. Nothing does it implicitly.

---

## 5. Data: requested versus returned, and defects versus repairs

**The requested range and the returned range are separate fields.**
`MarketDataResponse` carries the `HistoricalDataRequest` beside the
`MT5BarBatch`, and `MT5RangeCoverage` says how they relate:

| Coverage | Means |
|---|---|
| `COMPLETE` | The returned range covers the requested one |
| `PARTIAL` | Something came back, less than was asked for |
| `EMPTY` | The call succeeded and the broker held nothing — a holiday |
| `NOT_RETURNED` | The call **failed**. Never confused with `EMPTY` |

That last row is guarantee 15. A dropped connection and a quiet market both
produce zero bars, and the difference decides whether a short sample is a fact
about the market or an artefact of the call.

**Defects are reported; nothing is repaired.** `detect_bar_defects` reports
duplicates, out-of-order rows, missing periods, unaligned timestamps and rows
outside the requested range. It never sorts, never de-duplicates, never fills and
never resamples. Each of those is a decision, and each belongs to a caller who can
be asked why they made it. Resampling in particular is Module 009's job and is
never done implicitly here.

**A reported gap is not necessarily a fault.** Weekends, holidays and session
breaks all produce missing periods in a perfectly healthy feed. Deciding whether a
gap matters needs a trading calendar, which is Module 008's, not this layer's.

**Origin is recorded.** `MT5DataOrigin` distinguishes stored history from a live
poll from a single last tick from caller-supplied replay. Bars assembled by polling
a live terminal have a revision history that stored history does not, and a study
mixing them without saying so cannot be replicated.

---

## 6. Execution: five records that must not merge

```
MT5TradeRequest    what the caller asked for  (volume, price, SL, TP - all theirs)
        │
        ▼
MT5TradeResponse   what the terminal said     (retcode and comment, verbatim)
        │
        ├── TradeResult      something executed   → FILLED | PARTIALLY_FILLED
        ├── TradeRejection   the broker refused   → REJECTED
        └── TradeError       no answer came back  → UNKNOWN
        │
        ▼
ExecutionReceipt   holds the request, the response, and exactly one of the three
```

`ExecutionReceipt.__post_init__` refuses any combination that could not have
happened. A rejection with an executed volume, a fill with no numbers, a "partial"
that is not partial, an unknown outcome claiming to know something — each is an
`MT5TradeError` at construction, not a record somebody reads later and believes.

**The partial-fill trap.** MetaTrader returns retcode `10009` — "done" — for an
order that dealt less volume than was requested. `classify_outcome` compares the
volumes and returns `PARTIALLY_FILLED`, and the broker's `10009` stays on the
receipt so the classification can be disagreed with. A connector that took `10009`
at face value would report a 0.4-lot fill as the 1.0-lot position it is not.

**The timeout trap.** A timeout on an order send is the one failure whose honest
answer is *unknown*: the request may have reached the broker, may have executed,
and may have done so after this side stopped waiting. `MT5TradeOutcome.UNKNOWN`
carries no execution figures at all, and `TradeError.outcome_is_unknown` says so
out loud. **Code that catches a broad error and assumes the order never arrived is
code that eventually doubles a position.**

**Duplicate detection.** `MT5Request.request_id` is a content digest of the
operation, the parameters, the connection and the caller's `idempotency_key`, with
**no clock in it**. Two structurally identical submissions derive the same string,
so "have I already sent this?" is a comparison rather than a guess. Its limits are
in §9.

**Four actions, all transport.** `OPEN`, `MODIFY`, `CLOSE`, `CLOSE_ALL`. There is
no member for closing "the losing ones", because that would require this layer to
have an opinion. `MT5Adapter.close_all` takes the positions the **caller** hands
it, closes them in the order given, and stops at the first refusal — carrying on
past an unexplained refusal is how a partially flattened book gets reported as a
flat one.

---

## 7. Capabilities: brokers genuinely differ

```python
from aqrp.mt5 import MT5Capabilities, MT5Capability

caps = MT5Capabilities.of(
    MT5Capability.HISTORICAL_BARS,
    MT5Capability.SYMBOL_INFO,
    MT5Capability.ACCOUNT_INFO,
    broker_label="example-demo",
)
caps.require(MT5Capability.HISTORICAL_TICKS)  # MT5CapabilityError
```

An adapter over a feed with no tick history **raises** rather than returning an
empty array, because an empty array from a feed that never had ticks is
indistinguishable from a market that had none.

There is deliberately **no `discover()`**. Probing a broker's capabilities means
sending real calls — and, for the trading ones, real orders — which is not
something a library may do on its own initiative. Capabilities are declared by
whoever built the transport, from what they know about that terminal, and the
declaration carries a `broker_label` because a claim with no broker on it is one
nobody can check.

---

## 8. Using it

```python
from datetime import datetime, timedelta, timezone

from aqrp.domain.timeframe import Timeframe
from aqrp.mt5 import (
    HistoricalDataRequest,
    MT5Adapter,
    MT5Capabilities,
    MT5Capability,
    MT5Connection,
    MT5ConnectionConfig,
    MT5TimeBase,
    MetaTrader5Transport,
    Secret,
)

config = MT5ConnectionConfig(
    label="research",
    login=123456,
    password=Secret("..."),  # never rendered, never hashed, never stored
    server="Example-Demo",
    broker_label="example",
)
caps = MT5Capabilities.of(
    MT5Capability.HISTORICAL_BARS,
    MT5Capability.SYMBOL_INFO,
    broker_label="example",
)
eet = MT5TimeBase(server_utc_offset_minutes=180, server_timezone_label="EET")

connection = MT5Connection(
    config=config,
    transport=MetaTrader5Transport(config=config),
    capabilities=caps,
    caller="research-cli",
)
with connection.open() as live:
    adapter = MT5Adapter(
        connection=live,
        time_base=eet,
        broker_label="example",
        aliases={"EURUSD": "EURUSD.r"},  # exact, never fuzzy
    )
    tz = timezone(timedelta(minutes=180))
    response = adapter.bars(
        HistoricalDataRequest(
            symbol="EURUSD",
            timeframe=Timeframe.parse("M15"),
            start=datetime(2026, 1, 5, tzinfo=tz),
            end=datetime(2026, 1, 6, tzinfo=tz),
            time_base=eet,
        )
    )
    if response.is_ok:
        batch = response.bars
        print(batch.count, batch.coverage, batch.defects, batch.batch_id)
```

Without a terminal, swap the transport for `RecordedTransport` — a real replay
transport keyed by request identity, which returns `UNAVAILABLE` for anything the
recording does not cover rather than an empty success.

---

## 9. Known limitations

Recorded honestly. Several of these are properties of MetaTrader or of brokers and
cannot be fixed here; the rest are things this build did not do.

### 9.1 Not verified against a live broker

**Module 030 shipped as a build-only phase**, as its contract instructs. It has no
dedicated unit, integration, adversarial, performance or coverage suites. What was
run is 116 smoke assertions across ten groups, 48 doctests, `ruff`, `mypy --strict`
and the architecture contract — recorded in [BUILD_LEDGER.md](BUILD_LEDGER.md).

**`MetaTrader5Transport` has never been exercised against a running terminal in
this build.** Its dispatch table, its `None`-versus-empty handling and its
`initialize` argument assembly were verified by construction and review only. The
field names it maps (`price_open`, `volume_current`, `position_id`, `margin_free`,
…) are those the vendor package documents; a terminal build that names them
differently will surface as an `MT5ProtocolError` or an absent field rather than as
a wrong number, but it will surface at runtime and not before.

**Build verification is not equivalent to behavioural proof.**

### 9.2 Terminal and platform availability

* The `MetaTrader5` wheel is published for **Windows only** and needs a **running
  terminal**. `aqrp.mt5` imports and every record type works anywhere; only the
  real transport needs the vendor package.
* The vendor package is a **process global**. `initialize()` mutates state every
  other call in that package reads, and there is one of it per process no matter
  how many `MT5Connection` objects exist. AQRP cannot change that. What it does is
  refuse to hide it: every request carries its connection identity, every response
  is checked against it, and a response that came back through the wrong connector
  raises `MT5IdentityMismatchError` instead of quietly attributing one account's
  state to another. **Two connections to two different brokers in one process is a
  configuration this layer detects rather than one it supports.**
* Terminals are frequently configured with **algorithmic trading disabled**, in
  which case every order send fails with the same retcode regardless of what was
  sent. `MT5TerminalIdentity.trade_allowed` reports it where the terminal does.

### 9.3 Broker-specific behaviour

* **Symbol spellings differ.** `EURUSD`, `EURUSD.r`, `EURUSDm`, `EURUSD_i`,
  `EURUSD-5`. `SymbolResolver` applies **caller-declared aliases exactly** and does
  no fuzzy matching, because a resolver that guessed would eventually route an
  order to an instrument nobody named.
* **Known is not selected.** A symbol the broker offers but which is not in Market
  Watch answers data calls with nothing at all, which looks exactly like a quiet
  market. `MT5SymbolAvailability.NOT_SELECTED` is a distinct member for this.
  Selecting is `SymbolResolver.select`, which somebody calls on purpose — no fetch
  in this package selects a symbol on its own, because a terminal a human is
  watching should not gain rows because a library ran.
* **Most retail forex feeds carry no real volume.** `real_volume` is `0` for every
  bar of every symbol, forever. `MT5Bar.real_volume` is `None` rather than `0.0`
  where the feed reports none, and `MT5Bar.to_domain_bar()` **does not substitute
  tick volume** — a count of price changes is not a traded volume, and putting one
  in the other's field would be a fabrication that no downstream check could catch.
* **Many brokers carry no tick history**, or carry it only for recent months.
  Declared as a capability, refused rather than answered empty.
* **Margin arithmetic differs** between hedging and netting accounts and by
  per-symbol margin rate. `FreeMargin` is read from the terminal and never derived
  from equity minus margin, because a derived figure would be wrong precisely when
  an account was near its limit.
* **On a netting account the position ticket equals the opening order's ticket.**
  Code that treats them as one number works until it meets a hedging account. The
  three tickets are three separately named fields here and nothing derives one from
  another.
* **Retcodes vary.** `_REJECTION_KINDS` classifies eighteen of them; anything else
  is `MT5RejectionKind.OTHER` and the broker's number is kept verbatim. The
  classification never replaces the number.
* **`MarginLevel` of `0.0`** from MetaTrader means *no margin in use*, not a margin
  level of zero — which would be a margin call in progress. `MarginLevel.undefined()`
  is what a flat account gets.

### 9.4 Idempotency has real limits

`MT5Request.request_id` makes a duplicate submission **detectable** by the caller.
It cannot make MetaTrader reject one: **MetaTrader has no idempotent order-send.**
Where the terminal supports it, the key can be carried onto the order as a magic
number or comment and matched back; where it does not, the caller must reconcile
against positions and deals themselves. This layer does not paper over the gap with
a retry, because a retry is how the duplicate gets created in the first place.

### 9.5 Connection loss and time synchronisation

* A connection that drops mid-request produces `MT5ResponseStatus.TIMEOUT` or
  `UNAVAILABLE` and, for a trade, `MT5TradeOutcome.UNKNOWN`. **The order may
  exist.** Reconciling is the caller's, against `positions()` and `deals()`.
* There is **no automatic reconnection**. `CLOSED` and `FAILED` are terminal states
  and a connection is never reopened in place: reopening would let a connection
  identity outlive the session it identified, and every record written before the
  reopen would silently claim kinship with records written after.
* **The server offset is never discovered.** `MT5Operation.SERVER_TIME` reports the
  terminal's own `time_server` field where it exposes one, and does not substitute
  the local clock when it does not — a "server time" read from the local host is
  not a server time, and a caller comparing the two to establish an offset would be
  comparing a number with itself. Establishing the offset is the caller's, and
  declaring it is `MT5TimeBase`'s.
* **Broker clocks drift and change with daylight saving.** A `MT5TimeBase` declared
  once and used across a DST boundary will be wrong on one side of it. This layer
  records the declaration on every batch so the error is *findable*; it does not
  detect it.

### 9.6 Deliberately absent

No market-depth (DOM) support, no streaming or subscription model, no order-book
reconstruction, no asynchronous API, no connection pooling, no caching, and no
persistence — batches are handed to the caller and where they go next is the
caller's decision and their record.

---

## 10. See also

* [ADR-0042](adr/0042-the-connector-transports-and-does-not-decide.md) — the
  boundary, the renumbering, and why `mt5` is owned by 030 rather than by the EA
  generator.
* [ARCHITECTURE.md](ARCHITECTURE.md) — layer 7 and the boundary table.
* [BUILD_LEDGER.md](BUILD_LEDGER.md) — what was built and how it was verified.
* [EXECUTION.md](EXECUTION.md) — Module 014's cost models, which consume receipts
  rather than produce them.
