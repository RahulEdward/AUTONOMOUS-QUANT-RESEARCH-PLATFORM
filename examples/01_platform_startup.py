"""Start the platform, inspect it, and shut it down cleanly.

The composition root is the only supported way to obtain a running platform.
This example shows what it gives you and what the run manifest - the block that
makes a result reproducible - actually contains.

Run it from the repository root, with or without an install::

    python examples/01_platform_startup.py
"""

from __future__ import annotations

import sys
from pathlib import Path

# Makes the example runnable from a bare checkout, before `pip install -e .`.
_SRC = Path(__file__).resolve().parent.parent / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from aqrp.bootstrap import create_application
from aqrp.core.clock import Clock
from aqrp.core.determinism import SeedScope
from aqrp.observability.metrics import MetricsRegistry
from aqrp.ports.storage import DocumentStore
from aqrp.utils.serialization import dump_json


def main() -> None:
    """Build an application, report what it contains, and stop it."""
    # `with` guarantees ordered shutdown even if the block raises: components
    # stop in reverse start order and logging is flushed.
    with create_application(profile="development") as app:
        print(f"run id   : {app.run_id}")
        print(f"profile  : {app.profile.value}")
        print(f"seed     : {app.config.research.seed}")
        print(f"workspace: {app.workspace.var}")

        # Services are resolved from the container by the contract they satisfy,
        # never by their implementation. Nothing here knows that documents are
        # stored as JSON files.
        clock = app.container.resolve(Clock)
        seeds = app.container.resolve(SeedScope)
        metrics = app.container.resolve(MetricsRegistry)
        store = app.container.resolve(DocumentStore)

        print(f"\nnow      : {clock.now().isoformat()}")
        print(f"store    : {type(store).__name__}")

        # Every component derives its own generator from the run's root seed, so
        # adding a new consumer of randomness does not shift what existing ones
        # see.
        print(f"bootstrap stream : {seeds.generator('bootstrap').random():.6f}")
        print(f"fold-3 stream    : {seeds.generator('walk_forward', 3).random():.6f}")

        metrics.counter("examples.startup").increment()

        # The manifest is what gets written next to every artefact a run
        # produces: version, configuration fingerprint, seed, plugin set.
        print("\nrun manifest:")
        print(dump_json(app.manifest()))

        # Configuration provenance answers "where did this value come from?"
        print("\nconfiguration layers, lowest precedence first:")
        for layer in app.loaded.layers:
            print(f"  {layer}")


if __name__ == "__main__":
    main()
