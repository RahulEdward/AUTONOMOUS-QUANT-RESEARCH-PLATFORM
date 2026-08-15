# Diagram — module dependency graph

The delivery order of the thirty-three roadmap modules. Generated from the same
source the checker reads: `aqrp architecture modules`.

## Full graph

```mermaid
graph TD
    M1["001 · Foundation<br/><b>COMPLETE</b>"]
    M2["002 · Domain models<br/><b>COMPLETE</b>"]
    M3["003 · Configuration<br/><b>COMPLETE</b>"]
    M4["004 · Logging<br/><b>COMPLETE</b>"]
    M5["005 · Database<br/><b>COMPLETE</b>"]
    M6["006 · Data loader<br/><b>COMPLETE</b>"]
    M7["007 · Data quality<br/><b>COMPLETE</b>"]
    M8["008 · Sessions<br/><b>COMPLETE</b>"]
    M9["009 · Resampling<br/><b>COMPLETE</b>"]
    M10["010 · Rolls & corporate actions<br/><b>COMPLETE</b>"]
    M11["011 · Features<br/><b>COMPLETE</b>"]

    M12["012 · Indicators"]
    M13["013 · Engine"]
    M14["014 · Execution"]
    M15["015 · Portfolio"]
    M16["016 · Strategies"]
    M17["017 · Statistics"]
    M18["018 · Validation"]
    M19["019 · Optimisation"]
    M20["020 · ML"]
    M21["021 · Experiments"]
    M22["022 · Research"]
    M23["023 · Knowledge"]
    M24["024 · Memory"]
    M25["025 · Agents"]
    M26["026 · Reporting"]
    M27["027 · API"]
    M28["028 · Monitoring"]
    M29["029 · Benchmarking"]
    M30["030 · MT5 export"]
    M31["031 · SDK"]
    M32["032 · Deployment"]
    M33["033 · Time-series store"]

    M1 --> M2 & M3 & M4 & M5 & M28
    M2 --> M3 & M5 & M6 & M7 & M8 & M10 & M11 & M21 & M33
    M3 --> M4 & M5 & M6 & M7 & M8 & M9 & M10 & M11 & M21
    M4 --> M5 & M6 & M7 & M8 & M9 & M10 & M11 & M28
    M5 --> M6 & M21 & M33
    M6 --> M8 & M9 & M10 & M11 & M12 & M13 & M33
    M8 --> M9 & M10 & M11 & M12 & M13
    M9 --> M11 & M12 & M13
    M11 --> M12 & M16 & M20
    M12 --> M16
    M13 --> M14 & M15 & M16 & M29
    M14 --> M15 & M16
    M15 --> M16 & M17
    M16 --> M18 & M19 & M30
    M17 --> M18 & M19 & M21 & M26 & M29
    M18 --> M19 & M20 & M22 & M30
    M19 --> M22
    M20 --> M22
    M21 --> M22 & M23 & M26
    M22 --> M23 & M25 & M27 & M31
    M23 --> M24 & M25
    M24 --> M25
    M26 --> M27 & M31
    M27 --> M28 & M32
    M28 --> M32

    style M1 fill:#238636,color:#fff
    style M2 fill:#238636,color:#fff
    style M3 fill:#238636,color:#fff
    style M4 fill:#238636,color:#fff
    style M5 fill:#238636,color:#fff
    style M6 fill:#238636,color:#fff
    style M7 fill:#238636,color:#fff
    style M8 fill:#238636,color:#fff
    style M9 fill:#238636,color:#fff
    style M10 fill:#238636,color:#fff
    style M11 fill:#238636,color:#fff
    style M12 fill:#238636,color:#fff
    style M13 fill:#238636,color:#fff
    style M14 fill:#238636,color:#fff
    style M15 fill:#238636,color:#fff
```

## Critical path

The longest chain determines when the platform can first answer a research
question end to end:

```mermaid
graph LR
    A["001<br/>Foundation"] --> B["006<br/>Data loader"] --> C["008<br/>Sessions"]
    C --> D["009<br/>Resampling"] --> E["013<br/>Engine"] --> F["014<br/>Execution"]
    F --> G["015<br/>Portfolio"] --> H["016<br/>Strategies"] --> I["018<br/>Validation"]
    I --> J["019<br/>Optimisation"] --> K["022<br/>Research"] --> L["025<br/>Agents"]

    style A fill:#238636,color:#fff
    style B fill:#238636,color:#fff
    style C fill:#238636,color:#fff
    style D fill:#238636,color:#fff
    style E fill:#238636,color:#fff
    style F fill:#238636,color:#fff
    style G fill:#238636,color:#fff
```

Twelve modules, of which five are XL. Seven of them are done. Modules off this
path — rolls and corporate actions, features, indicators, statistics, ML,
reporting, monitoring, benchmarking, MT5 export, SDK, the time-series store —
can be built in parallel once their own dependencies are met; six of those are
now done as well.

## Phases

```mermaid
timeline
    title Delivery phases
    Phase I · Foundation    : 001 Foundation : 002 Domain models
                            : 003 Configuration : 004 Logging : 005 Database
    Phase II · Data         : 006 Market data loader : 007 Data quality
                            : 008 Market sessions : 009 Resampling
                            : 010 Rolls & corporate actions
    Phase III · Computation : 011 Features : 012 Indicators : 013 Engine
                            : 014 Execution : 015 Portfolio : 016 Strategies
    Phase IV · Evaluation   : 017 Statistics : 018 Validation
                            : 019 Optimisation : 020 Machine learning
    Phase V · Automation    : 021 Experiments : 022 Research orchestration
                            : 023 Knowledge : 024 Memory : 025 Agents
    Phase VI · Delivery     : 026 Reporting : 027 API : 028 Monitoring
                            : 029 Benchmarking : 030 MT5 export
                            : 031 SDK : 032 Deployment
    Phase VII · Deferred    : 033 Columnar time-series store
```

## Why this order

**Data before engine.** An engine tested on synthetic bars passes, then meets a
real series with gaps, duplicates and stale quotes.

**Sessions before computation.** The indicator engine, the feature framework and
the backtest engine all ask the same question first: what part of the trading day
is this bar in? A session-conditional indicator built before the session engine
would encode one study's convention in its own code.

**Validation before optimisation.** An optimiser without a validation gate is a
machine for producing overfit strategies quickly.

**Experiment tracking early.** Module 021 depends only on 002, 003, 005 and 017,
and is placed before the large research modules deliberately: results produced
before tracking exists cannot be trusted afterwards.

**Agents last.** Autonomy multiplies whatever it is given. An agent on an
unvalidated pipeline produces wrong answers faster than a human can.

See [`ROADMAP.md`](../ROADMAP.md) for each module's deliverables and completion
criteria, and
[ADR-0012](../adr/0012-renumber-the-roadmap-for-the-session-and-resampling-engines.md)
for why the numbering has moved.
