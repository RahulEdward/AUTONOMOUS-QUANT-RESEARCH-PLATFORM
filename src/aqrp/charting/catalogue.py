"""The seven standard charts, as builders that compute nothing.

Each function here takes numbers a caller already has and returns a
:class:`~aqrp.charting.spec.ChartSpec` with the axes labelled, the series named
and the shape chosen. That is all they do.

**They are conveniences, not calculations.** ``drawdown_chart`` does not compute a
drawdown - it is handed one. ``distribution_chart`` does not bin returns - it is
handed counts and bucket edges. ``benchmark_chart`` does not decide which series
wins, and ``cost_chart`` does not total anything. Every one of those steps has a
choice inside it: a drawdown from the running peak and one from a fixed
high-water mark are different series, a histogram's bin width changes the shape
of the distribution, and totalling costs means deciding which costs count. The
choices belong to Modules 019-021, where they are recorded against a
configuration somebody wrote down. A chart that made them would be making them
invisibly, in the layer nobody audits.

So what these functions add is naming and shape, and the value of that is
consistency: every equity curve in every report has the same axis labels, the
same draw order and the same series roles, so two of them can be put side by side
and compared by eye without a reader first checking whether the axes mean the
same thing.

**A caller who wants something else builds a ``ChartSpec`` directly.** These seven
are not a closed set of permitted charts; they are the ones the platform draws
often enough to be worth agreeing on.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from aqrp.charting.enums import AxisScale, AxisSide, ChartType, SeriesRole
from aqrp.charting.frame import ChartAxis, ChartLayout
from aqrp.charting.series import ChartData, ChartSeries
from aqrp.charting.spec import ChartSpec

if TYPE_CHECKING:
    from collections.abc import Sequence

    from aqrp.charting.frame import ChartAnnotation

__all__ = [
    "benchmark_chart",
    "cost_chart",
    "distribution_chart",
    "drawdown_chart",
    "equity_curve_chart",
    "exposure_chart",
    "trade_chart",
]


def _frame(  # noqa: PLR0913 - each argument is one independent property of the chart
    *,
    title: str,
    x_label: str,
    y_label: str,
    y_unit: str,
    x_scale: AxisScale,
    y_scale: AxisScale = AxisScale.LINEAR,
    y_minimum: float | None = None,
    y_maximum: float | None = None,
    x_categories: Sequence[str] = (),
) -> tuple[ChartAxis, ChartAxis]:
    """Return the two axes a standard chart is drawn against.

    Args:
        title: Unused by the axes; accepted so every builder reads alike.
        x_label: The horizontal axis label.
        y_label: The vertical axis label.
        y_unit: What the vertical axis measures in.
        x_scale: How the horizontal axis maps values.
        y_scale: How the vertical axis maps values.
        y_minimum: A stated lower bound, where the quantity has a natural one.
        y_maximum: A stated upper bound, where the quantity has a natural one.
        x_categories: Ordered categories, for a categorical horizontal axis.

    Returns:
        The bottom axis and the left axis, in that order.
    """
    del title
    bottom = ChartAxis(
        side=AxisSide.BOTTOM,
        label=x_label,
        scale=x_scale,
        categories=tuple(x_categories),
    )
    left = ChartAxis(
        side=AxisSide.LEFT,
        label=y_label,
        scale=y_scale,
        unit=y_unit,
        minimum=y_minimum,
        maximum=y_maximum,
    )
    return bottom, left


def equity_curve_chart(  # noqa: PLR0913 - each argument is one independent property of the chart
    *,
    x: Sequence[float],
    equity: Sequence[float | None],
    title: str = "Equity curve",
    series_name: str = "Strategy",
    benchmarks: Sequence[tuple[str, Sequence[float | None]]] = (),
    unit: str = "",
    x_label: str = "Time",
    x_scale: AxisScale = AxisScale.TIME,
    annotations: Sequence[ChartAnnotation] = (),
    source_ids: Sequence[str] = (),
    layout: ChartLayout | None = None,
) -> ChartSpec:
    """Return an equity curve, optionally with benchmarks beside it.

    Args:
        x: The positions - instants as epoch seconds for a ``TIME`` axis.
        equity: The equity values, ``None`` wherever there is none.
        title: The chart title.
        series_name: What the subject series is called.
        benchmarks: Named comparison series, each the same length as ``x``.
            **Nominated by the caller**; nothing here selects a benchmark.
        unit: What equity is measured in.
        x_label: The horizontal axis label.
        x_scale: How the horizontal axis maps values.
        annotations: Marks the caller wants drawn.
        source_ids: Opaque identifiers of whatever produced the numbers.
        layout: The geometry, or ``None`` for the standard frame.

    Returns:
        The specification. The subject is drawn **first** and benchmarks after
        it, in the order given, so draw order is the caller's and not a judgement
        about which line matters.

        No bound is set on the vertical axis: equity has no natural floor once
        costs and leverage are involved, and pinning one to zero would flatten a
        curve that never approaches it.

    Example:
        >>> spec = equity_curve_chart(x=(0.0, 1.0), equity=(1.0, 1.1))
        >>> spec.chart_type
        <ChartType.LINE: 'line'>
        >>> len(spec.series)
        1
    """
    bottom, left = _frame(
        title=title, x_label=x_label, y_label="Equity", y_unit=unit, x_scale=x_scale
    )
    series = [
        ChartSeries(
            name=series_name,
            data=ChartData(x=tuple(x), y=tuple(equity)),
            role=SeriesRole.SUBJECT,
            chart_type=ChartType.LINE,
            axis_id=left.axis_id,
            unit=unit,
        )
    ]
    series.extend(
        ChartSeries(
            name=name,
            data=ChartData(x=tuple(x), y=tuple(values)),
            role=SeriesRole.BENCHMARK,
            chart_type=ChartType.LINE,
            axis_id=left.axis_id,
            unit=unit,
        )
        for name, values in benchmarks
    )
    return ChartSpec(
        title=title,
        series=tuple(series),
        axes=(bottom, left),
        annotations=tuple(annotations),
        layout=layout or ChartLayout(),
        chart_type=ChartType.LINE,
        source_ids=tuple(source_ids),
    )


def drawdown_chart(  # noqa: PLR0913 - each argument is one independent property of the chart
    *,
    x: Sequence[float],
    drawdown: Sequence[float | None],
    title: str = "Drawdown",
    series_name: str = "Drawdown",
    unit: str = "fraction",
    x_label: str = "Time",
    x_scale: AxisScale = AxisScale.TIME,
    annotations: Sequence[ChartAnnotation] = (),
    source_ids: Sequence[str] = (),
    layout: ChartLayout | None = None,
) -> ChartSpec:
    """Return a drawdown chart, filled to zero.

    Args:
        x: The positions.
        drawdown: The drawdown values **as supplied**. Whether they are negative
            fractions from a running peak, positive magnitudes, or something
            else, is the caller's convention and is not converted here.
        title: The chart title.
        series_name: What the series is called.
        unit: What the values are measured in.
        x_label: The horizontal axis label.
        x_scale: How the horizontal axis maps values.
        annotations: Marks the caller wants drawn.
        source_ids: Opaque identifiers of whatever produced the numbers.
        layout: The geometry, or ``None`` for the standard frame.

    Returns:
        The specification, as an ``AREA`` series with an explicit baseline of
        zero. **Explicit** because a drawdown filled to zero and one filled to
        the running peak are different pictures, and an assumed baseline is a
        choice nobody recorded.

        The vertical axis is **not** bounded here, for the same reason: pinning
        it would require knowing the sign convention, and this layer does not.

    Example:
        >>> spec = drawdown_chart(x=(0.0, 1.0), drawdown=(0.0, -0.05))
        >>> spec.series[0].chart_type
        <ChartType.AREA: 'area'>
        >>> spec.series[0].baseline
        0.0
    """
    bottom, left = _frame(
        title=title, x_label=x_label, y_label="Drawdown", y_unit=unit, x_scale=x_scale
    )
    series = ChartSeries(
        name=series_name,
        data=ChartData(x=tuple(x), y=tuple(drawdown)),
        role=SeriesRole.SUBJECT,
        chart_type=ChartType.AREA,
        axis_id=left.axis_id,
        unit=unit,
        baseline=0.0,
    )
    return ChartSpec(
        title=title,
        series=(series,),
        axes=(bottom, left),
        annotations=tuple(annotations),
        layout=layout or ChartLayout(),
        chart_type=ChartType.AREA,
        source_ids=tuple(source_ids),
    )


def trade_chart(  # noqa: PLR0913 - each argument is one independent property of the chart
    *,
    x: Sequence[float],
    outcome: Sequence[float | None],
    title: str = "Trades",
    series_name: str = "Trade outcome",
    unit: str = "",
    x_label: str = "Time",
    x_scale: AxisScale = AxisScale.TIME,
    labels: Sequence[str] = (),
    annotations: Sequence[ChartAnnotation] = (),
    source_ids: Sequence[str] = (),
    layout: ChartLayout | None = None,
) -> ChartSpec:
    """Return one point per trade.

    Args:
        x: When each trade happened.
        outcome: The per-trade value - realised P&L, return, holding period,
            whatever the caller is plotting. Not interpreted here.
        title: The chart title.
        series_name: What the series is called.
        unit: What the values are measured in.
        x_label: The horizontal axis label.
        x_scale: How the horizontal axis maps values.
        labels: An optional label per trade - a ticket identifier, a direction.
        annotations: Marks the caller wants drawn.
        source_ids: Opaque identifiers of whatever produced the numbers.
        layout: The geometry, or ``None`` for the standard frame.

    Returns:
        The specification, as unjoined ``SCATTER`` points. Unjoined on purpose:
        joining consecutive trades would draw a line through the space between
        them and imply a path that was never taken.

        **Winners and losers are not coloured differently and are not
        separated.** Splitting the series by sign would be the chart asserting
        which trades were good, and the sign is visible in the data anyway.

    Example:
        >>> spec = trade_chart(x=(0.0, 1.0), outcome=(12.0, -4.0))
        >>> spec.series[0].chart_type
        <ChartType.SCATTER: 'scatter'>
    """
    bottom, left = _frame(
        title=title, x_label=x_label, y_label="Outcome", y_unit=unit, x_scale=x_scale
    )
    series = ChartSeries(
        name=series_name,
        data=ChartData(x=tuple(x), y=tuple(outcome), labels=tuple(labels)),
        role=SeriesRole.SUBJECT,
        chart_type=ChartType.SCATTER,
        axis_id=left.axis_id,
        unit=unit,
    )
    return ChartSpec(
        title=title,
        series=(series,),
        axes=(bottom, left),
        annotations=tuple(annotations),
        layout=layout or ChartLayout(),
        chart_type=ChartType.SCATTER,
        source_ids=tuple(source_ids),
    )


def distribution_chart(  # noqa: PLR0913 - each argument is one independent property of the chart
    *,
    bucket_labels: Sequence[str],
    counts: Sequence[float | None],
    title: str = "Distribution",
    series_name: str = "Observations",
    x_label: str = "Bucket",
    y_label: str = "Count",
    annotations: Sequence[ChartAnnotation] = (),
    source_ids: Sequence[str] = (),
    layout: ChartLayout | None = None,
) -> ChartSpec:
    """Return a histogram over buckets the caller already chose.

    Args:
        bucket_labels: The buckets, **in the caller's order**, one per count.
        counts: How many observations fell in each bucket.
        title: The chart title.
        series_name: What the series is called.
        x_label: The horizontal axis label.
        y_label: The vertical axis label.
        annotations: Marks the caller wants drawn.
        source_ids: Opaque identifiers of whatever produced the numbers.
        layout: The geometry, or ``None`` for the standard frame.

    Returns:
        The specification, on a ``CATEGORY`` horizontal axis whose categories are
        the labels in the order given.

        **The buckets are not computed here and are not reordered.** Choosing a
        bin width changes the visible shape of a return distribution - the same
        returns can look fat-tailed or Gaussian depending on it - so the choice
        stays with whoever can record it. Sorting the buckets by count would turn
        a distribution into a ranking.

        The count axis is bounded below at zero, which is a property of counting
        rather than a presentational choice.

    Example:
        >>> spec = distribution_chart(bucket_labels=("<0", "0-1", ">1"), counts=(3, 9, 2))
        >>> spec.axes[0].categories
        ('<0', '0-1', '>1')
    """
    bottom, left = _frame(
        title=title,
        x_label=x_label,
        y_label=y_label,
        y_unit="count",
        x_scale=AxisScale.CATEGORY,
        y_minimum=0.0,
        x_categories=bucket_labels,
    )
    series = ChartSeries(
        name=series_name,
        data=ChartData(
            x=tuple(float(index) for index in range(len(bucket_labels))),
            y=tuple(counts),
            labels=tuple(bucket_labels),
        ),
        role=SeriesRole.SUBJECT,
        chart_type=ChartType.HISTOGRAM,
        axis_id=left.axis_id,
        unit="count",
    )
    return ChartSpec(
        title=title,
        series=(series,),
        axes=(bottom, left),
        annotations=tuple(annotations),
        layout=layout or ChartLayout(),
        chart_type=ChartType.HISTOGRAM,
        source_ids=tuple(source_ids),
    )


def exposure_chart(  # noqa: PLR0913 - each argument is one independent property of the chart
    *,
    x: Sequence[float],
    exposures: Sequence[tuple[str, Sequence[float | None]]],
    title: str = "Exposure",
    unit: str = "",
    x_label: str = "Time",
    x_scale: AxisScale = AxisScale.TIME,
    annotations: Sequence[ChartAnnotation] = (),
    source_ids: Sequence[str] = (),
    layout: ChartLayout | None = None,
) -> ChartSpec:
    """Return one stepped series per exposure.

    Args:
        x: The positions.
        exposures: Named exposure series, **in the caller's order**, each the
            same length as ``x``.
        title: The chart title.
        unit: What the exposures are measured in.
        x_label: The horizontal axis label.
        x_scale: How the horizontal axis maps values.
        annotations: Marks the caller wants drawn.
        source_ids: Opaque identifiers of whatever produced the numbers.
        layout: The geometry, or ``None`` for the standard frame.

    Returns:
        The specification, with each exposure drawn as a ``STEP``. Stepped
        because a position holds its size until it changes, and a straight line
        between two observations would show a gradual adjustment that did not
        happen.

        **The series are not stacked and not totalled.** Stacking implies the
        exposures sum to something meaningful, which depends on netting rules
        this layer knows nothing about.

    Example:
        >>> spec = exposure_chart(x=(0.0, 1.0), exposures=[("EURUSD", (0.5, 0.0))])
        >>> spec.series[0].chart_type
        <ChartType.STEP: 'step'>
    """
    bottom, left = _frame(
        title=title, x_label=x_label, y_label="Exposure", y_unit=unit, x_scale=x_scale
    )
    series = tuple(
        ChartSeries(
            name=name,
            data=ChartData(x=tuple(x), y=tuple(values)),
            role=SeriesRole.SUBJECT,
            chart_type=ChartType.STEP,
            axis_id=left.axis_id,
            unit=unit,
        )
        for name, values in exposures
    )
    return ChartSpec(
        title=title,
        series=series,
        axes=(bottom, left),
        annotations=tuple(annotations),
        layout=layout or ChartLayout(),
        chart_type=ChartType.STEP,
        source_ids=tuple(source_ids),
    )


def cost_chart(  # noqa: PLR0913 - each argument is one independent property of the chart
    *,
    component_labels: Sequence[str],
    amounts: Sequence[float | None],
    title: str = "Costs",
    series_name: str = "Cost",
    unit: str = "",
    x_label: str = "Component",
    annotations: Sequence[ChartAnnotation] = (),
    source_ids: Sequence[str] = (),
    layout: ChartLayout | None = None,
) -> ChartSpec:
    """Return a bar per cost component.

    Args:
        component_labels: The components, **in the caller's order** - commission,
            spread, slippage, financing, whatever was modelled.
        amounts: The amount per component, ``None`` where one was not modelled.
        title: The chart title.
        series_name: What the series is called.
        unit: What the amounts are measured in.
        x_label: The horizontal axis label.
        annotations: Marks the caller wants drawn.
        source_ids: Opaque identifiers of whatever produced the numbers.
        layout: The geometry, or ``None`` for the standard frame.

    Returns:
        The specification, as bars on a ``CATEGORY`` axis.

        **Nothing is totalled and nothing is sorted.** A total would require
        deciding which components are additive, and sorting the bars by size
        would rank the costs - both are the caller's to do, above this layer.
        A component that was not modelled stays absent rather than becoming a
        zero bar, which is the difference between "we charged nothing" and "we
        did not model it".

    Example:
        >>> spec = cost_chart(component_labels=("commission", "slippage"), amounts=(120.0, None))
        >>> spec.series[0].data.defined_count
        1
    """
    bottom, left = _frame(
        title=title,
        x_label=x_label,
        y_label="Amount",
        y_unit=unit,
        x_scale=AxisScale.CATEGORY,
        x_categories=component_labels,
    )
    series = ChartSeries(
        name=series_name,
        data=ChartData(
            x=tuple(float(index) for index in range(len(component_labels))),
            y=tuple(amounts),
            labels=tuple(component_labels),
        ),
        role=SeriesRole.SUBJECT,
        chart_type=ChartType.BAR,
        axis_id=left.axis_id,
        unit=unit,
    )
    return ChartSpec(
        title=title,
        series=(series,),
        axes=(bottom, left),
        annotations=tuple(annotations),
        layout=layout or ChartLayout(),
        chart_type=ChartType.BAR,
        source_ids=tuple(source_ids),
    )


def benchmark_chart(  # noqa: PLR0913 - each argument is one independent property of the chart
    *,
    x: Sequence[float],
    subject: tuple[str, Sequence[float | None]],
    benchmarks: Sequence[tuple[str, Sequence[float | None]]],
    title: str = "Benchmark comparison",
    unit: str = "",
    x_label: str = "Time",
    y_label: str = "Value",
    x_scale: AxisScale = AxisScale.TIME,
    annotations: Sequence[ChartAnnotation] = (),
    source_ids: Sequence[str] = (),
    layout: ChartLayout | None = None,
) -> ChartSpec:
    """Return a subject series drawn against the benchmarks a caller nominated.

    Args:
        x: The positions.
        subject: The named series the report is about.
        benchmarks: The named comparisons, **in the caller's order**.
        title: The chart title.
        unit: What the values are measured in - the *same* unit for every series,
            because they share one axis.
        x_label: The horizontal axis label.
        y_label: The vertical axis label.
        x_scale: How the horizontal axis maps values.
        annotations: Marks the caller wants drawn.
        source_ids: Opaque identifiers of whatever produced the numbers.
        layout: The geometry, or ``None`` for the standard frame.

    Returns:
        The specification, subject first and benchmarks after in the order given.
        Every series shares one axis, which is why they must share one unit.

        **This chart compares and does not conclude.** It does not compute a
        difference, an excess return, a tracking error or an information ratio;
        it does not mark which line finished higher; and it does not reorder the
        benchmarks. Every one of those is a judgement about performance, and
        Module 019 is where a comparison becomes a number somebody can be asked
        about.

    Example:
        >>> spec = benchmark_chart(
        ...     x=(0.0, 1.0),
        ...     subject=("Strategy", (1.0, 1.2)),
        ...     benchmarks=[("Buy and hold", (1.0, 1.1))],
        ... )
        >>> [s.role.value for s in spec.series]
        ['subject', 'benchmark']
    """
    bottom, left = _frame(
        title=title, x_label=x_label, y_label=y_label, y_unit=unit, x_scale=x_scale
    )
    subject_name, subject_values = subject
    series = [
        ChartSeries(
            name=subject_name,
            data=ChartData(x=tuple(x), y=tuple(subject_values)),
            role=SeriesRole.SUBJECT,
            chart_type=ChartType.LINE,
            axis_id=left.axis_id,
            unit=unit,
        )
    ]
    series.extend(
        ChartSeries(
            name=name,
            data=ChartData(x=tuple(x), y=tuple(values)),
            role=SeriesRole.BENCHMARK,
            chart_type=ChartType.LINE,
            axis_id=left.axis_id,
            unit=unit,
        )
        for name, values in benchmarks
    )
    return ChartSpec(
        title=title,
        series=tuple(series),
        axes=(bottom, left),
        annotations=tuple(annotations),
        layout=layout or ChartLayout(),
        chart_type=ChartType.LINE,
        source_ids=tuple(source_ids),
    )
