"""What a dataset *is*, and which build of it this is.

Two questions, and the platform's reproducibility claim needs both answered
separately.

**Which dataset is this?** :attr:`DatasetIdentity.dataset_id` answers it, and is
derived from the configuration alone: the specification, the schema it produced,
and the source's identity. Two builds from one specification against one source
share an identifier however far apart they ran, and a build from a different
feature set does not - which is what makes an identifier usable as a cache key
and as a foreign key in a record.

**Which build of it is this?** :attr:`DatasetIdentity.dataset_version` answers
it, and incorporates the *content* - a digest over the aligned bytes - together
with the engine's own version. A vendor who restates six months of history
leaves the specification, the schema, the symbols and the coverage untouched;
the identifier is unchanged and the version is not, and that difference is the
only place the restatement is visible.

**Nothing here reads a clock.** A creation time is recorded on the manifest,
where it belongs, and is deliberately absent from both the identifier and the
version. An identity derived from a timestamp would make every rebuild a
different dataset, which is the opposite of what an identity is for.

**Nothing here depends on iteration order, a local path or a random state.**
Every input is either a fingerprint computed by the layer that owns it, or a
sorted rendering produced by :func:`aqrp.utils.hashing.hash_value`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aqrp.core.identifiers import content_id
from aqrp.utils.hashing import hash_value

if TYPE_CHECKING:
    from aqrp.datasets.columns import DatasetSchema
    from aqrp.datasets.spec import DatasetSpec

__all__ = [
    "DATASET_ENGINE_VERSION",
    "DatasetIdentity",
    "derive_identity",
]

#: The dataset engine's own version, part of every dataset's version string.
#: Bumped when a change to this package could alter what a build produces: a
#: change to the alignment rules, to the warm-up accounting, or to how a
#: missing-data policy is applied. A dataset built under a different engine
#: version is not byte-comparable with one built under this, and the version is
#: what says so before anyone compares two numbers.
DATASET_ENGINE_VERSION = "1.0.0"

#: How many characters of the content digest go into the version string. Long
#: enough that a collision is not a practical concern for any deployment's
#: dataset count, short enough to read on one line.
_VERSION_DIGEST_CHARS = 12


@dataclass(frozen=True, slots=True, kw_only=True)
class DatasetIdentity:
    """The identifiers and digests that pin a dataset down.

    Attributes:
        dataset_id: Configuration-derived identifier, prefixed ``ds-``.
        dataset_version: Engine version and content digest, as
            ``<engine>+<digest>``.
        spec_fingerprint: Digest of the specification.
        schema_fingerprint: Digest of the schema the specification produced.
        source_fingerprint: Digest of the source's identity.
        content_fingerprint: Digest of the aligned bytes.
        engine_version: The dataset engine's version.

    Example:
        >>> identity = DatasetIdentity(
        ...     dataset_id="ds-abc",
        ...     dataset_version="1.0.0+0123456789ab",
        ...     spec_fingerprint="s",
        ...     schema_fingerprint="c",
        ...     source_fingerprint="o",
        ...     content_fingerprint="0123456789abcdef",
        ... )
        >>> identity.is_same_dataset(identity)
        True
        >>> str(identity)
        'ds-abc @ 1.0.0+0123456789ab'
    """

    dataset_id: str
    dataset_version: str
    spec_fingerprint: str
    schema_fingerprint: str
    source_fingerprint: str
    content_fingerprint: str
    engine_version: str = DATASET_ENGINE_VERSION

    def is_same_dataset(self, other: DatasetIdentity) -> bool:
        """Return whether two identities describe one dataset.

        Args:
            other: The identity to compare against.

        Returns:
            ``True`` when the configuration-derived identifiers match, whatever
            the contents are. The question a cache lookup and a record's foreign
            key both ask.
        """
        return self.dataset_id == other.dataset_id

    def is_same_build(self, other: DatasetIdentity) -> bool:
        """Return whether two identities describe one *build*.

        Args:
            other: The identity to compare against.

        Returns:
            ``True`` only when the identifier and the version both match. The
            question a reproducibility check asks, and the one a study must ask
            before comparing two results: a restated source produces the same
            dataset and a different build, and the two are not comparable.
        """
        return self.is_same_dataset(other) and self.dataset_version == other.dataset_version

    def differences(self, other: DatasetIdentity) -> tuple[str, ...]:
        """Return the fields in which two identities disagree.

        Args:
            other: The identity to compare against.

        Returns:
            The differing field names, sorted. The first thing to look at when
            two builds that should have matched did not, and it answers directly
            rather than leaving a reader to diff two digests by eye.
        """
        mine = self.describe()
        theirs = other.describe()
        return tuple(sorted(key for key in mine if mine[key] != theirs.get(key)))

    def describe(self) -> dict[str, Any]:
        """Return the identity as a JSON-ready mapping.

        Returns:
            Every field.
        """
        return {
            "dataset_id": self.dataset_id,
            "dataset_version": self.dataset_version,
            "engine_version": self.engine_version,
            "spec_fingerprint": self.spec_fingerprint,
            "schema_fingerprint": self.schema_fingerprint,
            "source_fingerprint": self.source_fingerprint,
            "content_fingerprint": self.content_fingerprint,
        }

    def __str__(self) -> str:
        """Return a compact human rendering."""
        return f"{self.dataset_id} @ {self.dataset_version}"


def derive_identity(
    spec: DatasetSpec,
    schema: DatasetSchema,
    content_fingerprint: str,
    *,
    engine_version: str = DATASET_ENGINE_VERSION,
) -> DatasetIdentity:
    """Derive a dataset's identity from its configuration and its contents.

    Args:
        spec: The specification.
        schema: The schema the specification produced.
        content_fingerprint: A digest over the aligned data's bytes.
        engine_version: The dataset engine's version, overridable so that a test
            can prove the version reaches the identity.

    Returns:
        The identity.

    The identifier covers the specification, the schema and the source's
    identity - everything a rebuild would need and nothing a rebuild would
    change. The version covers the engine and the contents. Splitting them is
    what lets a study say "the same dataset, rebuilt after the vendor restated
    March" and have both halves of that sentence be machine-checkable.

    Example:
        >>> from datetime import UTC, datetime
        >>> from aqrp.datasets.columns import ColumnRole, ColumnSpec, DatasetSchema
        >>> from aqrp.datasets.enums import MissingPolicy
        >>> from aqrp.datasets.source import SourceIdentity
        >>> from aqrp.datasets.spec import DatasetSpec, MissingDataSpec
        >>> spec = DatasetSpec(
        ...     name="demo",
        ...     universe=("EURUSD",),
        ...     timeframe="1d",
        ...     start=datetime(2020, 1, 1, tzinfo=UTC),
        ...     end=datetime(2021, 1, 1, tzinfo=UTC),
        ...     source=SourceIdentity(name="fixture"),
        ...     missing=MissingDataSpec(policy=MissingPolicy.PRESERVE),
        ... )
        >>> schema = DatasetSchema.of(ColumnSpec(name="close", role=ColumnRole.BAR))
        >>> first = derive_identity(spec, schema, "aaaa")
        >>> second = derive_identity(spec, schema, "bbbb")
        >>> first.is_same_dataset(second)
        True
        >>> first.is_same_build(second)
        False
    """
    spec_fingerprint = spec.fingerprint()
    schema_fingerprint = schema.fingerprint()
    source_fingerprint = spec.source.fingerprint()
    dataset_id = content_id(
        {
            "spec": spec_fingerprint,
            "schema": schema_fingerprint,
            "source": source_fingerprint,
        },
        prefix="ds",
    )
    digest = hash_value(
        {
            "engine": engine_version,
            "content": content_fingerprint,
            "schema": schema_fingerprint,
        }
    )
    return DatasetIdentity(
        dataset_id=dataset_id,
        dataset_version=f"{engine_version}+{digest[:_VERSION_DIGEST_CHARS]}",
        spec_fingerprint=spec_fingerprint,
        schema_fingerprint=schema_fingerprint,
        source_fingerprint=source_fingerprint,
        content_fingerprint=content_fingerprint,
        engine_version=engine_version,
    )
