# Configuration

Configuration is resolved once at start-up from a fixed precedence chain,
validated against a typed model, and then frozen. Nothing in the platform reads
an environment variable or a YAML file directly.

---

## 1. Precedence

Later layers win, mapping by mapping.

| # | Layer | Who writes it |
|---|---|---|
| 1 | Model defaults | `aqrp/config/models.py` |
| 2 | `config/base.yaml` | The repository; true in every environment |
| 3 | `config/<profile>.yaml` | The repository; what defines the environment |
| 4 | `config/local.yaml` | A developer, privately. Git-ignored |
| 5 | `.env` | A developer, privately. Git-ignored |
| 6 | Environment variables | A container orchestrator or a shell |
| 7 | `--set key=value` | The operator, for this invocation |

One principle explains the whole order: **the more specific to this exact
invocation a value is, the more authority it has.** A flag typed by an operator
beats a file committed months ago, and both beat a default.

Inspect the chain for a deployment without starting anything:

```bash
aqrp config sources
```

### Merge semantics

Nested mappings merge recursively; everything else — including lists — is
**replaced**. Concatenating lists looks convenient until a profile needs to
*remove* a handler and discovers it cannot. Replacement means the effective
value of any key is readable from the last layer that sets it.

---

## 2. Profiles

Five, and the set is closed. Every additional profile multiplies the number of
untested configurations, so a new one is only justified when it carries a
guarantee the platform *enforces in code* — which is what distinguishes these
from the "staging" and "demo" profiles that layered YAML already handles.

| Profile | Intent | Enforced guarantee |
|---|---|---|
| `development` | A developer's machine. Verbose, single-worker, no shared resources. | — |
| `testing` | Automated tests. Hermetic: in-memory database, no file logging, no plugin discovery. | `is_deterministic` |
| `research` | Interactive research whose output is kept and acted on. | `keeps_output`, fixed seed |
| `benchmark` | Performance measurement. | `is_deterministic`: caching and parallelism refused |
| `production` | Scheduled or served deployments. Durable output, strict validation. | `is_production` |

Selected by `--profile`, then `AQRP_PROFILE`, then `development` — the default
because it is the only profile whose accidental selection cannot damage
anything.

Two predicates are what make `research` and `benchmark` more than bundles of
values, and code branches on them:

```python
Profile.BENCHMARK.is_deterministic  # True — validator refuses caching, >1 worker
Profile.RESEARCH.keeps_output  # True — artefacts are meant to survive
```

A benchmark run with caching left on measures the cache; with parallelism left
on it measures the scheduler. Those are easy mistakes to make one flag at a
time and impossible to make by selecting the profile. See
[ADR-0006](adr/0006-renumber-the-roadmap-for-domain-models-and-configuration.md).

### Production is enforced, not merely documented

`PlatformConfig` applies extra rules when the profile is `production`, and they
hold however the value arrived — YAML, environment or `--set`:

* `research.max_workers` must be explicit. Deriving it from the host's core
  count would make a result depend on which machine ran it.
* `database.echo_sql` must be off.
* `api.host` may not be `0.0.0.0` while the API is enabled.

---

## 3. Environment variables

Prefix `AQRP_`; `__` marks nesting.

```bash
AQRP_LOGGING__CONSOLE__LEVEL=DEBUG    # logging.console.level
AQRP_RESEARCH__SEED=42                # research.seed
AQRP_PLUGINS__MODULES='["acme.plug"]' # plugins.modules
```

Values are typed: `true`/`false`/`null` become literals, anything parsing as
JSON becomes the parsed value, everything else stays a string. JSON is used
rather than a comma convention because a comma convention breaks the moment a
value legitimately contains a comma.

Four variables control *how* the platform starts rather than *what* it is
configured to do, and are not mapped onto the tree:

| Variable | Effect |
|---|---|
| `AQRP_PROFILE` | Selects the profile |
| `AQRP_ROOT_DIR` | Overrides project-root detection (required inside a wheel) |
| `AQRP_CONFIG_DIR` | Overrides the configuration directory |
| `AQRP_SEED` | Pins the root seed for a process tree |

---

## 4. Runtime overrides

```bash
aqrp --set research.seed=42 --set logging.level=DEBUG config show
```

Overrides use exactly the same typing rules as environment variables, so a CLI
flag and a variable setting the same field produce the same value. Without that,
configuration would be untestable.

---

## 5. Paths

Only three locations are configured — `root`, `var_dir`, `datasets_dir` — and
everything else is derived, so an operator relocates the whole output tree by
setting one value and no subsystem can invent its own location.

```
var/                 Runtime output root. Never committed; safe to delete.
├── logs/            Log files
├── reports/         Generated reports
├── charts/          Rendered charts
├── experiments/     Experiment records, one directory per run
├── cache/           Derived data (features, indicator series)
└── database/        Embedded database files

datasets/            Market data. Outside var/ because it is expensive to
                     reacquire and must survive a clean.
```

Relative paths resolve against the **project root**, never the process working
directory — notebooks, schedulers and test runners each set that differently,
and a run must write to the same place regardless of who launched it.

```bash
aqrp paths
```

---

## 6. Secrets

Configuration never contains a secret. It contains a reference, resolved at load
time:

| Reference | Resolution |
|---|---|
| `env:AQRP_DATABASE_DSN` | The named environment variable |
| `file:/run/secrets/dsn` | The file's contents, trailing newline stripped |
| `literal:dev-password` | Inline. Rejected in production |

```yaml
database:
  backend: postgresql
  dsn: file:/run/secrets/aqrp_database_dsn
```

Resolved secrets are `pydantic.SecretStr`, whose `repr` is masked — which is
what stops a value reaching a log line through an error context or a debug dump.
Call `.get_secret_value()` only at the point of use.

`assert_no_literal_secrets` runs on the production start-up path, so leniency
that is convenient locally cannot ship.

See [`config/secrets/README.md`](../config/secrets/README.md).

---

## 7. Validation

Two model-wide policies:

**`extra="forbid"`** — an unknown key is an error. Silently ignoring one means a
misspelled `max_workres` runs a whole study single-threaded and never tells
anyone. Every error is reported at once, with its dotted path, because fixing
configuration one error per run is intolerable.

**`frozen=True`** — configuration is immutable once loaded. Mutable
configuration makes a run depend on execution order, which is the most effective
way to destroy reproducibility.

```bash
aqrp config validate
```

```bash
aqrp --json config validate
```

---

## 8. Provenance and fingerprinting

Every load records which layers existed and which contributed, plus a
**fingerprint**: a digest of the reproducibility-relevant settings. Paths are
excluded, because two machines running the same study differ in their absolute
paths but are running the same experiment.

```bash
aqrp --json config validate
# {"valid": true, "profile": "testing", "layers": [...], "fingerprint": "a606bf..."}
```

The fingerprint is written into every experiment record. Two runs with the same
fingerprint saw the same configuration, whatever supplied it.

---

## 9. Inspecting

```bash
aqrp config show                    # effective tree, secrets masked
aqrp config show logging.console    # one subtree
aqrp config sources                 # the layer chain, marked present/absent
aqrp config schema                  # every field: type, default, description
aqrp --json config show             # machine-readable
```

---

## 10. The configuration manager

`ConfigLoader` resolves configuration once. `ConfigManager` owns it *over time*.

```python
from aqrp.config import ConfigManager

manager = ConfigManager.create(profile="research")
manager.config  # resolved on first access
manager.validate()  # semantic checks; strict=True in production
manager.describe()  # provenance, cache stats, sections, cipher
```

**Caching.** Keyed on the modification time and size of every consulted file,
present *or absent* — not on a time-to-live. A time-based cache serves a stale
answer for however long its window is, and the whole point of reading
configuration is to know what is currently true.

**Reload is manual and transactional.**

```python
result = manager.reload()  # or reload(force=True) to bypass the cache
result.changed  # False when nothing actually differs
result.listener_failures  # a broken subscriber is reported, not raised
```

The new configuration is fully resolved and validated *before* it replaces the
old one, so a failed reload leaves a running process intact. There is
deliberately no file watcher: swapping configuration mid-run would change a
study's parameters halfway through, producing a number that describes nothing.

**Change subscribers** are notified only when the fingerprint actually differs:

```python
manager.subscribe("log-level", lambda previous, current: reconfigure(current))
```

---

## 11. Module and plugin configuration

`PlatformConfig` declares what the foundation owns. A module or plugin registers
its own typed section rather than editing it:

```python
from pydantic import BaseModel


class DataConfig(BaseModel):
    provider: str = "parquet"
    batch_size: int = 1000


manager.registry.register("data", DataConfig, owner="module-004")
sections = manager.validate_sections()  # eager, at start-up
sections["data"].batch_size
```

In configuration:

```yaml
modules:
  data:
    provider: parquet
    batch_size: 5000
```

Validation is **eager** so a misconfigured module fails while the platform is
starting, not two hours into the sweep that first touches it. A `modules.*`
subtree nothing has registered is **refused**: it is almost always a
misspelling, and ignoring it would leave the intended settings silently
unapplied.

---

## 12. Schema versioning

Configuration files outlive the code that reads them.

```yaml
schema_version: 1
```

A file declaring an *older* version is migrated on load through a chain of
registered migrations. One declaring a *newer* version is **refused** — a newer
file may use a key this code would silently discard, and a silently discarded
setting is the worst failure mode configuration has.

Adding a migration: increment `CONFIG_SCHEMA_VERSION`, write a function from the
raw mapping to the raw mapping, register it in `MIGRATIONS` under the version it
upgrades *from*, and add a test that loads a fixture written at the old version.
A version bump with no migration fails loudly on the first old file read.

---

## 13. Secret providers

Module 001 shipped secret *references*. Module 003 made the source pluggable, so
a deployment can keep secrets somewhere the platform has never heard of:

```python
from aqrp.config import CompositeProvider, EnvironmentProvider, FileSecretProvider

provider = CompositeProvider(
    (
        FileSecretProvider("/run/secrets"),  # tried first
        EnvironmentProvider(prefix="AQRP_"),  # fallback during migration
    )
)
provider.get("database_dsn").get_secret_value()
```

Implement `SecretProvider` to add another. Every implementation returns a
`SecretStr`, and an empty secret is an error — it comes from an unset variable,
never from a deliberate choice.

---

## 14. Encryption

The platform provides the **seam**, not the cryptography.

```yaml
database:
  dsn: enc:BASE64CIPHERTEXT
```

`aqrp.config.encryption` defines the `ConfigCipher` contract and ships
`NullCipher`, which reports `encrypts = False`. An `enc:` value is **refused**
while the null cipher is installed, so "we configured encryption" cannot come to
mean "we configured nothing".

To use it, implement `ConfigCipher` and install it before configuration loads:

```python
manager.install_cipher(MyVaultCipher(key_id="aqrp-config"))
```

Key management, rotation, algorithm choice and compliance are properties of a
deployment. Bundling a primitive would give the appearance of protection and
bind every future deployment to whatever was fashionable when the module was
written.

---

## 15. Adding a setting

1. Add the field to the appropriate section in `aqrp/config/models.py`, with a
   type, a default and a `description` — the description is what `config schema`
   prints, so write it for an operator.
2. Give it a value in `config/base.yaml` if the default is not self-evident.
3. Override it in the profile overlays that need to differ.
4. If it is dangerous in production, add a rule to
   `_enforce_production_guarantees`.
5. Add a test for the validation you added.
6. Document it here if it needs more explanation than a field description holds.

Do not add a setting that no code reads. An unused knob is a promise the
platform does not keep.
