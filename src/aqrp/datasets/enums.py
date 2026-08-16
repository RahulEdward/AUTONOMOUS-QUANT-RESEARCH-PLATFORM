"""The closed vocabularies a dataset is described with.

Every enumeration here exists because the alternative is a boolean flag or a
free string, and both of those make a research configuration that cannot be read
six months later. A dataset built with ``fill=True`` says nothing about *what*
was filled or *why it was allowed*; a dataset built with
:attr:`MissingPolicy.FORWARD_FILL` on a named, explicitly permitted column says
exactly that, and the manifest records it.

Two of these carry behaviour, and it is the behaviour that makes them worth
being types rather than strings.

:attr:`ColumnRole.is_forward_looking` is the one place the platform decides
whether a column may be shown to a model at decision time. It is derived from
the role rather than passed as a flag, for the same reason
:class:`~aqrp.features.spec.FeatureKind` derives ``leaks`` from the family: a
flag can be forgotten, and a label that was registered as an ordinary feature is
a model that predicts its own target.

:attr:`MissingPolicy.invents_data` states whether a policy can put a number in a
cell the market never produced. Only one of the four can, and a dataset using it
says so in every rendering of its manifest.
"""

from __future__ import annotations

import enum

__all__ = [
    "AlignmentPolicy",
    "ColumnRole",
    "MissingPolicy",
    "SplitRole",
    "WarmupPolicy",
]


class ColumnRole(enum.StrEnum):
    """What a dataset column is, and therefore what may be done with it.

    The distinction that matters is the one between :attr:`LABEL` and everything
    else: a label is known only *after* the instant its row describes, and a
    dataset that cannot separate the two produces a model whose accuracy is a
    measurement of its own target.
    """

    BAR = "bar"
    """One of the six OHLCV columns, as the source supplied them (after any
    declared adjustment)."""

    AUXILIARY = "auxiliary"
    """A vendor column travelling with the bars - spread, tick volume, open
    interest, a settlement price."""

    FEATURE = "feature"
    """A Module 011 feature: a function of bars at or before the row's instant."""

    INDICATOR = "indicator"
    """A Module 012 convention. Computed through the feature registry, but
    recorded separately because its identity includes a published version and a
    change to that version changes what the column means."""

    LABEL = "label"
    """A column that reads bars *after* the one it describes. The only
    forward-looking role, isolated so that it is also the only place look-ahead
    can occur."""

    PROVENANCE = "provenance"
    """A column describing the row rather than the market: which instrument,
    which contract, which session, whether the bar was present in the source."""

    @property
    def is_forward_looking(self) -> bool:
        """Return whether the role reads bars after the one it describes."""
        return self is ColumnRole.LABEL

    @property
    def is_known_at_decision_time(self) -> bool:
        """Return whether a rule may read the column at the row's own instant."""
        return not self.is_forward_looking


class MissingPolicy(enum.StrEnum):
    """What a dataset does with a value the source did not supply.

    Four policies, and the ordering is deliberate: each is more permissive than
    the one before it, and the last is the only one that can put a number where
    the market produced none.

    There is no default. A study that has not decided what to do about missing
    data has not decided what its dataset is, and inferring "probably
    forward-fill" on its behalf is how a gap becomes a price.
    """

    REJECT = "reject"
    """Refuse to build the dataset at all. The right policy for a study whose
    conclusion would be wrong rather than weaker in the presence of a gap."""

    PRESERVE = "preserve"
    """Keep the missing value as ``nan`` and record where it was. The honest
    default for research: absent data is not wrong data."""

    DROP_ROWS = "drop_rows"
    """Remove every row with a missing value in a required column. Recorded as a
    row count so a dataset that lost a third of its sample says so."""

    FORWARD_FILL = "forward_fill"
    """Carry the previous value forward - permitted only for columns the
    specification names explicitly, and never for a price. A forward-filled
    close is a trade that did not happen at a price nobody quoted."""

    @property
    def invents_data(self) -> bool:
        """Return whether the policy can produce a value the source did not.

        Returns:
            ``True`` only for :attr:`FORWARD_FILL`. Named the same way Module
            007's cleaning audit names it, because it is the same question and a
            reader who has learned the answer once should not have to learn a
            second vocabulary.
        """
        return self is MissingPolicy.FORWARD_FILL

    @property
    def changes_row_count(self) -> bool:
        """Return whether applying the policy can remove rows."""
        return self is MissingPolicy.DROP_ROWS


class AlignmentPolicy(enum.StrEnum):
    """How several instruments are put onto one timeline.

    Two instruments rarely share a trading calendar, so a multi-instrument
    dataset has to choose which instants are rows. The choice materially changes
    what a study measures, which is why it is declared rather than inferred.
    """

    UNION = "union"
    """Every instant any instrument traded. Maximises the sample and produces
    rows where some instruments have no bar; those cells follow the missing-data
    policy."""

    INTERSECTION = "intersection"
    """Only instants every instrument traded. Produces a rectangular panel with
    no missing bars, at the cost of discarding the days a venue was open and
    another was not."""

    REFERENCE = "reference"
    """The instants of one named instrument. The policy a study wants when one
    series is the subject and the others are context - the sample is then the
    subject's own history rather than an artefact of the context's calendar."""


class WarmupPolicy(enum.StrEnum):
    """What happens to the rows before every declared column is valid.

    Whatever the policy, the *numbers* are recorded: a dataset states where its
    raw data began, where its dependencies became computable and where every
    requested column became valid. The policy decides only which of those rows
    survive into the frame.
    """

    TRIM = "trim"
    """Remove them. The frame then begins at the effective research start, and
    every row in it is a row a model may be fitted on."""

    MARK = "mark"
    """Keep them, holding ``nan`` where a column is not yet valid, and record the
    boundary. What a study wants when it needs the raw bars for context - a
    chart, a return computed across the boundary - while still knowing which
    rows are not modellable."""

    KEEP = "keep"
    """Keep them and record the boundary, without asserting anything further.
    Distinct from :attr:`MARK` in intent rather than in output: a caller
    choosing this has stated that the warm-up is its own problem."""

    @property
    def removes_rows(self) -> bool:
        """Return whether the policy drops the warm-up rows from the frame."""
        return self is WarmupPolicy.TRIM


class SplitRole(enum.StrEnum):
    """What a chronological segment of a dataset is for.

    Three roles, in time order, and the order is enforced rather than
    conventional: a validation segment that preceded its training segment would
    be a study fitting on the future and measuring on the past, which produces a
    number that looks like an out-of-sample result.
    """

    TRAIN = "train"
    """Fitted on."""

    VALIDATION = "validation"
    """Selected on. Every choice a study makes - a parameter, a feature set, a
    model family - is made against this segment, and it is therefore contaminated
    by the number of choices made."""

    TEST = "test"
    """Reported on, once. A test segment consulted twice is a validation
    segment."""

    @property
    def order(self) -> int:
        """Return the segment's position in the chronological ordering."""
        return {SplitRole.TRAIN: 0, SplitRole.VALIDATION: 1, SplitRole.TEST: 2}[self]

    @property
    def is_selection_surface(self) -> bool:
        """Return whether choosing against the segment is legitimate.

        Returns:
            ``True`` for :attr:`TRAIN` and :attr:`VALIDATION`. Read by a future
            module deciding whether a search may see a segment; recorded here so
            that the rule is a property of the vocabulary rather than a
            convention each caller re-implements.
        """
        return self is not SplitRole.TEST
