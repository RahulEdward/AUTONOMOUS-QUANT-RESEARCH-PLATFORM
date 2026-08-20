"""The ``aqrp`` command-line interface.

The CLI is the platform's primary operator interface, and it is deliberately
thin: it parses arguments, calls the composition root, and renders the result.
No command computes anything a library function could not.

Two properties matter more than features here.

**Every command can produce machine-readable output.** ``--json`` on any
command emits a JSON document instead of a table. A research platform is driven
by schedulers and scripts at least as often as by people, and a CLI that can
only be read by humans forces those callers to parse tables.

**Failures are reported, not raised.** A :class:`~aqrp.core.errors.PlatformError`
is rendered as a message with its structured context and a non-zero exit code.
A traceback is shown only for an unexpected error, because a traceback for a
missing configuration file tells an operator nothing they can act on.

Exit codes:

=====  =======================================================================
``0``  Success.
``1``  The command ran and reported a failure (invalid config, check failed).
``2``  The command could not run (missing contract, unusable environment).
``3``  Unexpected internal error; a traceback is shown.
=====  =======================================================================
"""

from __future__ import annotations

import sys
from pathlib import Path  # noqa: TC003 - Typer resolves option annotations at runtime
from typing import Annotated, Any

import typer

from aqrp.__about__ import __version__
from aqrp.core.errors import PlatformError
from aqrp.interfaces.cli.commands import (
    architecture as architecture_commands,
    configuration as configuration_commands,
    data as data_commands,
    database as database_commands,
    datasets as dataset_commands,
    experiments as experiment_commands,
    features as feature_commands,
    indicators as indicator_commands,
    instruments as instrument_commands,
    optimization as optimization_commands,
    plugins as plugin_commands,
    research as research_commands,
    robustness as robustness_commands,
    sessions as session_commands,
    statistics as statistics_commands,
    system as system_commands,
    validation as validation_commands,
)
from aqrp.interfaces.cli.context import CliContext
from aqrp.utils.collections import set_path

__all__ = ["app", "build_app", "run"]

#: Exit code used when the platform itself fails unexpectedly.
EXIT_INTERNAL_ERROR = 3


def build_app() -> typer.Typer:
    """Construct the Typer application.

    Built by a function rather than at import time so that tests can create an
    isolated instance, and so importing this module has no side effects.

    Returns:
        The configured application.
    """
    application = typer.Typer(
        name="aqrp",
        help=(
            "Autonomous Quantitative Research Platform.\n\n"
            "Foundation commands for inspecting configuration, diagnosing a "
            "deployment and enforcing the architecture contract."
        ),
        no_args_is_help=True,
        add_completion=True,
        pretty_exceptions_enable=False,
    )
    application.callback()(_main_callback)
    system_commands.register(application)
    application.add_typer(configuration_commands.build_app(), name="config")
    application.add_typer(plugin_commands.build_app(), name="plugins")
    application.add_typer(architecture_commands.build_app(), name="architecture")
    application.add_typer(database_commands.build_app(), name="db")
    application.add_typer(data_commands.build_app(), name="data")
    application.add_typer(session_commands.build_app(), name="sessions")
    application.add_typer(instrument_commands.build_app(), name="instruments")
    application.add_typer(feature_commands.build_app(), name="features")
    application.add_typer(indicator_commands.build_app(), name="indicators")
    application.add_typer(dataset_commands.build_app(), name="dataset")
    application.add_typer(validation_commands.build_app(), name="validate")
    application.add_typer(statistics_commands.build_app(), name="statistics")
    application.add_typer(robustness_commands.build_app(), name="robustness")
    application.add_typer(optimization_commands.build_app(), name="optimize")
    application.add_typer(research_commands.build_app(), name="research")
    experiment_commands.register(application)
    return application


def _main_callback(
    ctx: typer.Context,
    profile: Annotated[
        str | None,
        typer.Option("--profile", "-p", help="Configuration profile to run as."),
    ] = None,
    set_values: Annotated[
        list[str] | None,
        typer.Option(
            "--set",
            "-s",
            help="Override a setting: --set logging.level=DEBUG. Repeatable.",
            metavar="KEY=VALUE",
        ),
    ] = None,
    root: Annotated[
        Path | None,
        typer.Option("--root", help="Project root; defaults to auto-detection."),
    ] = None,
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Emit machine-readable JSON instead of tables."),
    ] = False,
    no_colour: Annotated[
        bool,
        typer.Option("--no-colour", "--no-color", help="Disable ANSI colour."),
    ] = False,
) -> None:
    """Autonomous Quantitative Research Platform."""
    ctx.obj = CliContext(
        profile=profile,
        overrides=_parse_overrides(set_values or []),
        root=root,
        as_json=as_json,
        colour=not no_colour,
    )


def _parse_overrides(values: list[str]) -> dict[str, Any]:
    """Parse repeated ``--set key=value`` options.

    Args:
        values: The raw option strings.

    Returns:
        A nested mapping. Values are parsed with the same rules as environment
        variables, so ``--set api.port=8080`` yields an integer and
        ``--set plugins.modules='["a"]'`` yields a list - a CLI override and an
        environment variable that set the same field must produce the same
        value, or configuration becomes untestable.

    Raises:
        typer.BadParameter: If an option is not ``key=value``.
    """
    from aqrp.config.sources import parse_scalar  # noqa: PLC0415 - keeps `--help` fast

    overrides: dict[str, Any] = {}
    for item in values:
        key, separator, value = item.partition("=")
        if not separator or not key.strip():
            message = f"expected KEY=VALUE, got {item!r}"
            raise typer.BadParameter(message)
        set_path(overrides, key.strip(), parse_scalar(value))
    return overrides


#: The application used by the ``aqrp`` console script.
app = build_app()


def run() -> None:
    """Entry point for the ``aqrp`` console script.

    Translates platform errors into operator-readable output and a meaningful
    exit code, so that a script driving the CLI can branch on the outcome
    instead of scraping stderr.
    """
    try:
        app()
    except PlatformError as exc:
        print(f"error: {exc}", file=sys.stderr)  # noqa: T201 - CLI failure output
        sys.exit(1)
    except Exception as exc:  # noqa: BLE001 - top-level boundary
        print(  # noqa: T201 - CLI failure output
            f"internal error: {type(exc).__name__}: {exc}\n"
            f"aqrp {__version__}; please report this with the command you ran.",
            file=sys.stderr,
        )
        sys.exit(EXIT_INTERNAL_ERROR)


if __name__ == "__main__":  # pragma: no cover - exercised through the console script
    run()
