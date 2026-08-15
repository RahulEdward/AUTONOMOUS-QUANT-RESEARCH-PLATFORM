# Diagram — layer dependencies

Committed as text so it diffs in review; a binary image would not. Generated
from the same source of truth the checker reads: `aqrp architecture layers`.

## The stack

Dependencies point strictly downward. A layer may import only from the layers it
names in `may_import`, and the contract loader rejects a table where that list
points upward.

```mermaid
graph TD
    subgraph delivery[" "]
        L10["<b>10 · interfaces</b><br/>interfaces · sdk"]
    end
    subgraph wiring[" "]
        L9["<b>9 · composition</b><br/>bootstrap"]
    end
    subgraph extension[" "]
        L8["<b>8 · extensibility</b><br/>plugins · extensions"]
    end
    subgraph adapters[" "]
        L7["<b>7 · infrastructure</b><br/>infrastructure · data · database<br/>monitoring · mt5"]
    end
    subgraph usecases[" "]
        L6["<b>6 · application</b><br/>engine · execution · portfolio · strategies<br/>indicators · features · optimization · validation<br/>statistics · ml · research · agents · knowledge<br/>memory · experiments · benchmarking · reporting · charting"]
    end
    subgraph boundary[" "]
        L5["<b>5 · ports</b><br/>protocols"]
    end
    subgraph services[" "]
        L4["<b>4 · observability</b><br/>observability"]
        L3["<b>3 · configuration</b><br/>config"]
    end
    subgraph model[" "]
        L2["<b>2 · domain</b><br/>domain"]
    end
    subgraph helpers[" "]
        L1["<b>1 · utility</b><br/>utils · architecture"]
    end
    subgraph kernel[" "]
        L0["<b>0 · kernel</b><br/>core"]
    end

    L10 --> L9
    L9 --> L8
    L9 --> L7
    L9 --> L6
    L8 --> L6
    L7 --> L5
    L7 --> L4
    L6 --> L5
    L6 --> L4
    L5 --> L2
    L4 --> L3
    L3 --> L1
    L2 --> L1
    L1 --> L0
```

## The inversion point

Layer 5 is why the rest holds together. The application layer depends on
protocols; infrastructure implements them. Both arrows point *inward*, at
`ports`, so research code never learns that a filesystem exists and the
filesystem adapter never learns that an optimiser does.

```mermaid
graph LR
    APP["<b>application</b><br/>research · strategies · engine"]
    PORT["<b>ports</b><br/>BarRepository<br/>DocumentStore<br/>ExperimentStore"]
    INFRA["<b>infrastructure</b><br/>JsonDocumentStore<br/>FileBlobStore<br/>vendor adapters"]

    APP -->|depends on| PORT
    INFRA -->|implements| PORT

    style PORT fill:#1f6feb,color:#fff
```

Ports are `typing.Protocol` classes, so an adapter satisfies the contract
structurally — without importing `aqrp.ports` and without inheriting from
platform code. The dependency arrow points the way the diagram says it does.

## What each layer forbids

| Layer | Cannot import | Why that matters |
|---|---|---|
| kernel | anything from `aqrp` | Otherwise every module inherits the dependency and unit tests stop being unit tests |
| utility | domain, configuration, anything above | Keeps helpers liftable into a standalone library |
| domain | configuration, observability, ports, infrastructure | The market model must not know how it is stored or logged |
| configuration | observability, domain | Logging is configured *from* configuration; the reverse would deadlock start-up |
| observability | domain, ports, application | Instrumentation must be available before any domain code runs |
| ports | configuration, observability, infrastructure | A contract that depended on an implementation would not be a contract |
| application | infrastructure, extensibility, composition | Use cases reach the world only through ports |
| infrastructure | application | Dependencies point inward; an adapter never knows its caller |
| extensibility | composition, interfaces | A plugin gets the public surface, not privileged access |
| composition | interfaces | The root wires; it is not a delivery mechanism |

## Verifying

```bash
aqrp architecture layers
```

```bash
python scripts/check_architecture.py
```

```bash
python -m pytest -m architecture
```
