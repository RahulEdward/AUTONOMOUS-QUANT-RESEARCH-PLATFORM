# ADR-0003 — Layered configuration with a typed, frozen model

* **Status:** Accepted
* **Date:** 2026-08-03
* **Module:** 001

## Context

Configuration reaches a research platform from at least six directions:
committed defaults, per-environment overlays, a developer's private overrides, a
`.env` file, a container orchestrator's environment variables, and flags typed
at the command line. Each has a legitimate claim to authority in some situation.

Three failures follow from getting this wrong, and all three are expensive:

* A setting is read from `os.environ` at its point of use, so no run can state
  what configuration produced it — and the result is unreproducible.
* A typo (`max_workres`) is silently ignored, so a study runs single-threaded
  for nine hours and nobody learns why.
* Configuration is mutated at runtime, so behaviour depends on execution order.

## Decision

Configuration is **a model, not a dictionary**: a typed pydantic tree, resolved
once at start-up from a fixed precedence chain, then frozen.

Precedence, lowest to highest: model defaults → `config/base.yaml` →
`config/<profile>.yaml` → `config/local.yaml` → `.env` → environment variables →
`--set` overrides. The rule behind the order: *the more specific to this exact
invocation a value is, the more authority it has.*

Three policies apply to the whole tree:

* **`extra="forbid"`** — an unknown key is a hard error, with its dotted path,
  and all errors are reported at once.
* **`frozen=True`** — configuration is immutable once loaded.
* **Fingerprinted** — a digest of the reproducibility-relevant settings, with
  paths excluded, is recorded in every experiment record. Two runs with the same
  fingerprint saw the same configuration whatever supplied it.

Nested mappings merge recursively; **lists are replaced, not concatenated**.

Profiles are a closed set of three.

## Alternatives considered

**Plain dictionaries from YAML.** Rejected. No validation, no typing, no
schema for an operator to consult, and a typo is invisible.

**`extra="allow"` for forward compatibility.** Rejected. The scenario it
protects — an old binary reading a newer config file — is far rarer than the
scenario it breaks: a misspelling that silently does nothing.

**Mutable configuration with runtime reloading.** Rejected. Hot reload is
attractive for a server and disastrous for a research run: a study whose
parameters changed halfway through produced a number that describes nothing.

**Concatenating lists on merge.** Rejected. It makes *removal* impossible — a
profile can add a log handler but never take one away — and the effective value
of a key stops being readable from any single layer.

**Dozens of path settings.** Rejected. Only `root`, `var_dir` and
`datasets_dir` are configurable; everything else is derived. One knob relocates
the output tree, and no subsystem can invent its own location.

**An open set of profiles.** Rejected. Each profile multiplies untested
configurations, and "staging" and "demo" differ from production only in values
— which layered YAML already handles.

## Consequences

**Positive.** A misconfiguration is a start-up error naming the field. The
effective configuration is a value that can be fingerprinted, stored and
compared. `aqrp config schema` documents the surface without a separate
document to maintain.

**Negative.** Adding a setting means editing the model, not just a YAML file.
That is the intended friction: an undeclared knob is a promise the platform
does not keep.

**Neutral.** Production carries extra invariants enforced by the model itself
(`_enforce_production_guarantees`), so they hold however the value arrived.

## Note

An early defect found by the test suite: path fields that no layer mentioned
kept their relative model defaults and were never resolved against the project
root, so a deployment omitting the `paths` section would write relative to the
process working directory. The loader now resolves every path field, mentioned
or not.
