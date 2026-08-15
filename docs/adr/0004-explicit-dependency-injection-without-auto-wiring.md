# ADR-0004 — Explicit dependency injection without auto-wiring

* **Status:** Accepted
* **Date:** 2026-08-03
* **Module:** 001

## Context

Something must choose the concrete implementations a running platform uses: which
`BarRepository`, which `DocumentStore`, which clock. The alternative to injecting
them is constructing them at module level, and module-level construction is what
makes a codebase untestable — a strategy that imports a concrete database client
cannot be exercised without a database.

Having accepted that a container is needed, the real question is how much magic
it should have. Mature Python DI frameworks inspect type hints and wire the graph
automatically.

## Decision

Use a **small, explicit container** that does exactly three things: hold bindings
from a key to an instance or factory, resolve them with a declared lifetime, and
refuse to resolve a cycle while naming the path it found.

* **No signature inspection. No auto-wiring.** A factory receives the resolving
  container and pulls what it needs.
* **Registration lives in one file**, `bootstrap/wiring.py`, so the entire
  dependency graph of a deployment is readable in one place.
* **Three lifetimes**: `SINGLETON` (one per container tree), `SCOPED` (one per
  run or request), `TRANSIENT` (fresh each time).
* **The container is sealed** after plugins have registered, so the binding set
  becomes a property of the deployment rather than of import order.
* **Duplicate registration is an error**; replacement requires the separately
  named `override`, so substitution is always deliberate.

## Alternatives considered

**An auto-wiring framework (`dependency-injector`, `injector`, `wired`).**
Rejected on three grounds. It moves wiring errors from start-up to first use,
which in a research run means hours in. It makes the dependency graph
undiscoverable without running the program. And with `Protocol`-based ports there
is often no unambiguous concrete type to infer — the ambiguity the framework
would have to resolve is precisely the decision that belongs in review.

**Service-locator: a global `get_service(...)`.** Rejected. Dependencies become
invisible in signatures, and every test must manipulate global state.

**Constructor injection with no container.** Rejected, though attractive. Passing
everything explicitly through ten levels of construction produces long
signatures and a composition root that is unreadable for a different reason. The
container is a controlled concentration of that wiring.

**No sealing.** Rejected. Without it, a plugin registering a service after
start-up produces behaviour that depends on import order — a heisenbug rather
than an error.

## Consequences

**Positive.** The dependency graph is one readable file. An unresolvable
dependency fails at start-up, not at hour three. Tests build a container with
three bindings and no framework. Ports can be bound to different adapters per
profile without touching a single caller.

**Negative.** Adding a service means editing `wiring.py`. That is the price of
the graph being reviewable, and it is the right price.

**Neutral.** String keys exist for the case where several instances of one type
coexist (two data feeds, three log sinks). They lose type safety, so they are
used only where types genuinely cannot discriminate.
