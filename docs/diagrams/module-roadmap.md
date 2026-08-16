# Diagram — module dependency graph

The delivery order of the thirty-four roadmap modules. Generated from the same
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
    M12["012 · Indicators<br/><b>COMPLETE</b>"]
    M13["013 · Engine<br/><b>COMPLETE</b>"]
    M14["014 · Execution<br/><b>COMPLETE</b>"]
    M15["015 · Portfolio<br/><b>COMPLETE</b>"]
    M16["016 · Strategies<br/><b>COMPLETE</b>"]
    M17["017 · Datasets<br/><b>COMPLETE</b>"]

    M18["018 · Statistics"]
    M19["019 · Validation"]
    M20["020 · Optimisation"]
    M21["021 · ML"]
    M22["022 · Experiments"]
    M23["023 · Research"]
    M24["024 · Knowledge"]
    M25["025 · Memory"]
    M26["026 · Agents"]
    M27["027 · Reporting"]
    M28["028 · API"]
    M29["029 · Monitoring"]
    M30["030 · Benchmarking"]
    M31["031 · MT5 export"]
    M32["032 · SDK"]
    M33["033 · Deployment"]
    M34["034 · Time-series store"]

    M1 --> M2 & M3 & M4 & M5 & M29
    M2 --> M3 & M5 & M6 & M7 & M8 & M10 & M11 & M22 & M34
    M3 --> M4 & M5 & M6 & M7 & M8 & M9 & M10 & M11 & M22
    M4 --> M5 & M6 & M7 & M8 & M9 & M10 & M11 & M29
    M5 --> M6 & M22 & M34
    M6 --> M8 & M9 & M10 & M11 & M12 & M13 & M17 & M34
    M8 --> M9 & M10 & M11 & M12 & M13 & M17
    M9 --> M11 & M12 & M13 & M17
    M11 --> M12 & M16 & M17 & M21
    M12 --> M16 & M17
    M13 --> M14 & M15 & M16 & M30
    M14 --> M15 & M16
    M10 --> M17
    M15 --> M16 & M18
    M16 --> M19 & M20 & M31
    M18 --> M19 & M20 & M22 & M27 & M30
    M19 --> M20 & M21 & M23 & M31
    M20 --> M23
    M21 --> M23
    M22 --> M23 & M24 & M27
    M23 --> M24 & M26 & M28 & M32
    M24 --> M25 & M26
    M25 --> M26
    M27 --> M28 & M32
    M28 --> M29 & M33
    M29 --> M33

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
    style M16 fill:#238636,color:#fff
    style M17 fill:#238636,color:#fff
```

## Critical path

The longest chain determines when the platform can first answer a research
question end to end:

```mermaid
graph LR
    A["001<br/>Foundation"] --> B["006<br/>Data loader"] --> C["008<br/>Sessions"]
    C --> D["009<br/>Resampling"] --> E["013<br/>Engine"] --> F["014<br/>Execution"]
    F --> G["015<br/>Portfolio"] --> H["016<br/>Strategies"] --> I["017<br/>Datasets"]
    I --> J["019<br/>Validation"] --> K["020<br/>Optimisation"]
    K --> L["023<br/>Research"] --> M["026<br/>Agents"]

    style A fill:#238636,color:#fff
    style B fill:#238636,color:#fff
    style C fill:#238636,color:#fff
    style D fill:#238636,color:#fff
    style E fill:#238636,color:#fff
    style F fill:#238636,color:#fff
    style G fill:#238636,color:#fff
    style H fill:#238636,color:#fff
    style I fill:#238636,color:#fff
```

Thirteen modules, of which five are XL. Nine of them are done. Modules off this
path — features, indicators, statistics, ML, reporting, monitoring,
benchmarking, MT5 export, SDK, the time-series store — can be built in parallel
once their own dependencies are met; three of those are now done as well.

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
    Phase IV · Evaluation   : 017 Research datasets : 018 Statistics
                            : 019 Validation : 020 Optimisation
                            : 021 Machine learning
    Phase V · Automation    : 022 Experiments : 023 Research orchestration
                            : 024 Knowledge : 025 Memory : 026 Agents
    Phase VI · Delivery     : 027 Reporting : 028 API : 029 Monitoring
                            : 030 Benchmarking : 031 MT5 export
                            : 032 SDK : 033 Deployment
    Phase VII · Deferred    : 034 Columnar time-series store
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
and
[ADR-0024](../adr/0024-the-research-dataset-engine-is-module-017.md)
for why the numbering has moved.
