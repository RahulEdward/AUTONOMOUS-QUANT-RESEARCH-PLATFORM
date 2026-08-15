# Diagram — runtime flows

How the platform starts, how a log record reaches its sink, and how
configuration is resolved.

## Start-up

`create_application` runs these steps in this order, every time. The order is
load-bearing: each step's failure must be reportable using only what the
previous steps established.

```mermaid
sequenceDiagram
    autonumber
    participant C as CLI / SDK
    participant B as bootstrap
    participant Cfg as config
    participant W as Workspace
    participant O as observability
    participant DI as Container
    participant P as plugins

    C->>B: create_application(profile, overrides)

    B->>Cfg: load_config()
    Note over Cfg: 7 layers merged,<br/>validated, frozen
    Cfg-->>B: config + provenance + fingerprint

    B->>W: prepare()
    Note over W: directories created,<br/>writability probed
    W-->>B: paths

    B->>O: configure_logging(config.logging, log_dir)
    Note over O: every later failure is<br/>reported through these sinks
    O-->>B: LoggingRuntime

    B->>B: set_context(run_id, profile, instance)
    B->>DI: build_container(loaded, workspace)
    DI-->>B: container

    B->>P: load_all(container, config)
    Note over P: discover · order · version-check · setup
    P-->>B: plugin metadata

    B->>DI: seal()
    B-->>C: Application
```

Why each step precedes the next:

| Step | Must come before | Because |
|---|---|---|
| configuration | everything | Nothing else can be decided, and it must fail before anything is created |
| workspace | logging | Log files need a directory that is provably writable |
| logging | container, plugins | Every subsequent failure should reach the configured sinks |
| container | plugins | Plugins register *into* the graph |
| seal | returning | The binding set becomes a deployment property, not an import-order artefact |

## Configuration resolution

```mermaid
flowchart TD
    D["model defaults<br/><i>aqrp/config/models.py</i>"] --> M1{{merge}}
    B["config/base.yaml"] --> M1
    M1 --> M2{{merge}}
    P["config/&lt;profile&gt;.yaml"] --> M2
    M2 --> M3{{merge}}
    L["config/local.yaml<br/><i>git-ignored</i>"] --> M3
    M3 --> M4{{merge}}
    E[".env<br/><i>git-ignored</i>"] --> M4
    M4 --> M5{{merge}}
    V["environment<br/><i>AQRP_*</i>"] --> M5
    M5 --> M6{{merge}}
    S["--set overrides"] --> M6
    M6 --> R["resolve paths<br/>against project root"]
    R --> VAL{"validate<br/><i>extra=forbid</i>"}
    VAL -->|invalid| ERR["ConfigurationError<br/>every offending field at once"]
    VAL -->|valid| F["frozen PlatformConfig<br/>+ provenance + fingerprint"]

    style ERR fill:#da3633,color:#fff
    style F fill:#238636,color:#fff
```

Later layers win, mapping by mapping. Nested mappings merge recursively;
everything else — including lists — is replaced, so the effective value of a key
is always readable from the last layer that sets it.

## A log record's path

```mermaid
flowchart LR
    CALL["logger.info(msg, extra=…)"] --> LOGGER["aqrp.&lt;channel&gt;.&lt;module&gt;"]
    LOGGER --> CTX["ContextFilter<br/><i>injects run_id, experiment_id…</i>"]

    CTX --> CH{channel?}

    CH -->|research| RF["research.jsonl"]
    CH -->|experiment| EF["experiments.jsonl"]
    CH -->|performance| PF["performance.jsonl"]
    CH -->|other| AF["aqrp.jsonl"]

    CTX --> LVL{"level ≥ ERROR?"}
    LVL -->|yes| EFILE["errors.jsonl"]

    CTX --> CON{"console enabled<br/>and not performance?"}
    CON -->|yes| TERM["terminal"]

    style EFILE fill:#da3633,color:#fff
```

Routing uses filters on the sinks rather than `propagate = False` on the
loggers: turning off propagation would also stop records reaching the error
sink, which must see everything.

## Dependency resolution

```mermaid
flowchart TD
    REQ["container.resolve(Key)"] --> OWN{"bound here<br/>or in an ancestor?"}
    OWN -->|no| ERRU["DependencyResolutionError<br/><i>lists available keys</i>"]
    OWN -->|yes| LIFE{lifetime}

    LIFE -->|singleton| SC{"cached on<br/>the owner?"}
    LIFE -->|scoped| SS{"cached in<br/>this scope?"}
    LIFE -->|transient| BUILD

    SC -->|yes| HIT["return cached"]
    SC -->|no| BUILD
    SS -->|yes| HIT
    SS -->|no| BUILD

    BUILD["invoke factory"] --> CYC{"key already on the<br/>resolution stack?"}
    CYC -->|yes| ERRC["DependencyResolutionError<br/><i>names the cycle path</i>"]
    CYC -->|no| RUN["factory(container)"]
    RUN --> CACHE["cache per lifetime"]
    CACHE --> RET["return instance"]

    style ERRU fill:#da3633,color:#fff
    style ERRC fill:#da3633,color:#fff
```

The resolution stack is thread-local, so concurrent resolutions cannot see each
other's in-flight keys and report a false cycle.
