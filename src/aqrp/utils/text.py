"""String normalisation and rendering helpers.

Names cross between naming conventions constantly in this platform: a YAML key
is ``walk_forward``, the class implementing it is ``WalkForward``, the CLI flag
is ``--walk-forward`` and the report heading is "Walk Forward". Doing those
conversions ad hoc produces subtle mismatches - ``RSI14`` becoming ``r_s_i14``
in one place and ``rsi_14`` in another - so all of them live here with one
agreed set of rules.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Final

__all__ = [
    "indent_block",
    "slugify",
    "to_kebab_case",
    "to_pascal_case",
    "to_snake_case",
    "to_title",
    "truncate",
]

#: Splits an acronym followed by a word: ``HTTPServer`` -> ``HTTP`` + ``Server``.
_ACRONYM_BOUNDARY: Final[re.Pattern[str]] = re.compile(r"([A-Z]+)([A-Z][a-z])")
#: Splits a lowercase/digit followed by an uppercase: ``fooBar`` -> ``foo`` + ``Bar``.
_WORD_BOUNDARY: Final[re.Pattern[str]] = re.compile(r"([a-z\d])([A-Z])")
#: Any run of characters that cannot appear inside a normalised token.
_SEPARATORS: Final[re.Pattern[str]] = re.compile(r"[^0-9a-zA-Z]+")


def to_snake_case(value: str) -> str:
    """Convert a name to ``snake_case``.

    Acronyms are kept together: ``HTTPServer`` becomes ``http_server`` rather
    than ``h_t_t_p_server``.

    Args:
        value: The name to convert.

    Returns:
        The snake-case form.

    Example:
        >>> to_snake_case("WalkForwardValidator")
        'walk_forward_validator'
        >>> to_snake_case("RSI14")
        'rsi14'
    """
    spaced = _ACRONYM_BOUNDARY.sub(r"\1_\2", value)
    spaced = _WORD_BOUNDARY.sub(r"\1_\2", spaced)
    return _SEPARATORS.sub("_", spaced).strip("_").lower()


def to_kebab_case(value: str) -> str:
    """Convert a name to ``kebab-case``, the form used for CLI flags.

    Args:
        value: The name to convert.

    Returns:
        The kebab-case form.

    Example:
        >>> to_kebab_case("WalkForwardValidator")
        'walk-forward-validator'
    """
    return to_snake_case(value).replace("_", "-")


def to_pascal_case(value: str) -> str:
    """Convert a name to ``PascalCase``, the form used for class names.

    Args:
        value: The name to convert.

    Returns:
        The Pascal-case form.

    Example:
        >>> to_pascal_case("walk_forward_validator")
        'WalkForwardValidator'
    """
    return "".join(part[:1].upper() + part[1:] for part in to_snake_case(value).split("_") if part)


def to_title(value: str) -> str:
    """Convert a name to a human-readable heading.

    Args:
        value: The name to convert.

    Returns:
        Space-separated words with each initial capitalised.

    Example:
        >>> to_title("walk_forward_validator")
        'Walk Forward Validator'
    """
    return " ".join(part[:1].upper() + part[1:] for part in to_snake_case(value).split("_") if part)


def slugify(value: str, *, max_length: int = 64) -> str:
    """Reduce arbitrary text to a filesystem- and URL-safe slug.

    Accented characters are decomposed and stripped rather than dropped
    wholesale, so ``"Análisis"`` yields ``analisis`` instead of ``anlisis``.

    Args:
        value: The text to reduce.
        max_length: Maximum slug length; the result is truncated at a
            separator boundary so a slug never ends mid-word.

    Returns:
        A lowercase slug of ``[a-z0-9-]``, possibly empty when the input
        contains nothing convertible.

    Example:
        >>> slugify("Momentum / Mean-Reversion  Study #3")
        'momentum-mean-reversion-study-3'
    """
    decomposed = unicodedata.normalize("NFKD", value)
    ascii_only = decomposed.encode("ascii", "ignore").decode("ascii")
    slug = _SEPARATORS.sub("-", ascii_only).strip("-").lower()
    if len(slug) <= max_length:
        return slug
    clipped = slug[:max_length]
    boundary = clipped.rfind("-")
    return clipped[:boundary] if boundary > 0 else clipped


def truncate(value: str, limit: int, *, suffix: str = "...") -> str:
    """Shorten text to a maximum rendered length.

    Args:
        value: The text to shorten.
        limit: Maximum length of the result, including ``suffix``.
        suffix: Marker appended when truncation occurred.

    Returns:
        The original text when short enough, otherwise a truncated version
        whose total length is exactly ``limit``.

    Example:
        >>> truncate("annualised sharpe ratio", 12)
        'annualise...'
    """
    if len(value) <= limit:
        return value
    if limit <= len(suffix):
        return value[:limit]
    return value[: limit - len(suffix)] + suffix


def indent_block(text: str, spaces: int = 4, *, skip_first: bool = False) -> str:
    """Indent every line of a block of text.

    Used when embedding multi-line detail - a validation report, a rendered
    table - inside a larger message without losing its own alignment.

    Args:
        text: The block to indent.
        spaces: Number of spaces to prepend.
        skip_first: Leave the first line unindented, for the common case where
            it follows a label already positioned on the line.

    Returns:
        The indented block. Blank lines are left empty rather than filled with
        trailing whitespace.
    """
    prefix = " " * spaces
    lines = text.splitlines()
    return "\n".join(
        line if (not line or (skip_first and index == 0)) else prefix + line
        for index, line in enumerate(lines)
    )
