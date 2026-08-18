"""Small array helpers several rule families share.

Nothing here is a rule and nothing here makes a judgement. These are the two or
three NumPy idioms that would otherwise be written out four times, and writing
them four times is how two of the copies end up subtly different.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

import numpy as np

if TYPE_CHECKING:
    from numpy.typing import NDArray

__all__ = ["MIN_ROWS_FOR_INTERVAL", "MIN_ROWS_FOR_STEP", "longest_run"]

#: Fewest rows a rule needs before it can look at a step between two of them.
#: Below two there is no pair, and every difference-based rule stands down
#: rather than reporting an empty answer as a clean one.
MIN_ROWS_FOR_STEP: Final[int] = 2

#: Fewest rows a rule needs before a *median* spacing means anything. Two rows
#: have one spacing, and a median of one observation is that observation.
MIN_ROWS_FOR_INTERVAL: Final[int] = 3


def longest_run(mask: NDArray[np.bool_]) -> tuple[int, int]:
    """Return the length of the longest ``True`` run and where it starts.

    Args:
        mask: The boolean array to scan.

    Returns:
        The run length and its first index, or ``(0, 0)`` when nothing is
        ``True``. Computed from the run boundaries rather than by iterating, so
        a hundred million bars cost one pass rather than a hundred million
        comparisons in Python.

    Example:
        >>> import numpy as np
        >>> longest_run(np.array([False, True, True, False, True]))
        (2, 1)
    """
    if not mask.any():
        return (0, 0)
    padded = np.concatenate(([False], mask, [False]))
    edges = np.flatnonzero(padded[1:] != padded[:-1])
    starts, stops = edges[0::2], edges[1::2]
    lengths = stops - starts
    best = int(np.argmax(lengths))
    return (int(lengths[best]), int(starts[best]))
