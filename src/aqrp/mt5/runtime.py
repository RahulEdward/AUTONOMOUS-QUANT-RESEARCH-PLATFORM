"""The optional ``MetaTrader5`` package, loaded on demand and never at import.

Guarantee 1: *no MT5 connection is created at module import time.* And the
requirement that sits beside it: *keep the MT5 package optional, so the core AQRP
package can still import and operate without an installed MT5 terminal.*

Both are one design decision, made here. ``import aqrp.mt5`` on a Linux CI
runner, on a developer's Mac, in a container with no Wine and no terminal, must
succeed and must do nothing. So:

* There is no module-level ``import MetaTrader5`` anywhere in this package.
* :func:`load_metatrader5` resolves it through :mod:`importlib` at the moment a
  transport is asked to send something, and raises
  :class:`~aqrp.mt5.errors.MT5PackageUnavailableError` when it is absent.
* :func:`metatrader5_available` answers the question without raising, for a
  caller deciding which transport to build.

**The package is a process-global, and this module says so out loud.**
``MetaTrader5.initialize()`` mutates process state that every other call in that
package reads. There is exactly one of it per process, no matter how many
:class:`~aqrp.mt5.connection.MT5Connection` objects exist. AQRP cannot change
that; what it can do is refuse to pretend otherwise - which is why every request
carries its connection's identity and every response is checked against it
(:func:`~aqrp.mt5.guard.check_identity_matches`). Two connections against two
brokers in one process is a configuration this package will *detect and refuse*
rather than silently mis-serve.

**Windows only, in practice.** The ``MetaTrader5`` wheel is published for Windows
and needs a running terminal. That is a fact about the vendor, recorded in
``docs/MT5.md`` under known limitations rather than worked around here.
"""

from __future__ import annotations

import importlib
import importlib.util
from typing import Any, Final

from aqrp.mt5.errors import MT5PackageUnavailableError

__all__ = ["MT5_PACKAGE_NAME", "load_metatrader5", "metatrader5_available"]

#: The distribution's import name. A constant so the one place it is spelled is
#: greppable, and so a caller can name it in an error message without hard-coding
#: it a second time.
MT5_PACKAGE_NAME: Final[str] = "MetaTrader5"


def metatrader5_available() -> bool:
    """Return whether the ``MetaTrader5`` package can be imported here.

    Asks :mod:`importlib.util` for a module spec rather than importing, so that
    calling this has no side effect on process state - which matters, because
    importing that package is the first half of the global it owns.

    Returns:
        ``True`` when the package is installed. ``False`` says nothing about
        whether a terminal is *running*; only a real call can establish that, and
        this function deliberately does not make one.

    Example:
        >>> isinstance(metatrader5_available(), bool)
        True
    """
    try:
        return importlib.util.find_spec(MT5_PACKAGE_NAME) is not None
    except (ImportError, ValueError):
        # A namespace package or a broken installation can raise here. Either way
        # the honest answer is that this build cannot rely on it.
        return False


def load_metatrader5() -> Any:
    """Import and return the ``MetaTrader5`` module.

    The single place in AQRP that imports it. Called at send time by
    :class:`~aqrp.mt5.terminal_transport.MetaTrader5Transport`, never at module
    import and never from a constructor - so building a transport on a machine
    with no terminal is legal, and only using it is not.

    Returns:
        The module. Typed :obj:`~typing.Any` because the package ships no stubs;
        the untyped surface is confined to this function and its one caller,
        which is the same containment the platform already applies to
        ``pyarrow``.

    Raises:
        MT5PackageUnavailableError: If the package is not installed. Its own
            error type so a caller can tell "this machine has no MetaTrader" from
            "the broker refused the login" - two situations that look identical
            through a generic exception and have nothing in common.

    Example:
        >>> load_metatrader5.__name__
        'load_metatrader5'
    """
    try:
        return importlib.import_module(MT5_PACKAGE_NAME)
    except ImportError as exc:
        message = "the MetaTrader5 package is not installed on this machine"
        raise MT5PackageUnavailableError(
            message,
            context={
                "package": MT5_PACKAGE_NAME,
                "install": "pip install 'aqrp[mt5]' on Windows, with a MetaTrader 5 terminal",
                "note": (
                    "aqrp.mt5 imports without it; only a transport that drives a real "
                    "terminal needs it"
                ),
            },
        ) from exc
