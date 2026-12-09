"""Non-persistent diagnostics for a cold rebuild of a parametric timeline."""

from dataclasses import dataclass
from time import perf_counter_ns


@dataclass(frozen=True)
class FeatureStepTiming:
    feature_id: str
    name: str
    kind: str
    status: str
    elapsed_ns: int

    @property
    def milliseconds(self):
        return self.elapsed_ns / 1_000_000


@dataclass(frozen=True)
class TimelineTiming:
    steps: tuple[FeatureStepTiming, ...]
    elapsed_ns: int
    failure: str = ''

    @property
    def milliseconds(self):
        return self.elapsed_ns / 1_000_000


def record_feature_timing(entries, feature, started, status):
    if entries is not None:
        entries.append(FeatureStepTiming(feature.id, feature.name, feature.kind, status,
                                         max(0, perf_counter_ns() - started)))


def profile_timeline(graph):
    """Measure model evaluation only, without replacing the displayed graph."""
    from UI.model.feature_graph import RebuildError

    # Clone feature metadata, not current shapes or cached results. The
    # measurement deliberately evaluates a cold graph on every run.
    source, parameters = graph.features, graph.parameters
    entries = []
    error = ''
    started = perf_counter_ns()
    try:
        graph._build(source, parameters, timings=entries)
    except RebuildError as exc:
        error = str(exc)
    return TimelineTiming(tuple(entries), max(0, perf_counter_ns() - started), error)
