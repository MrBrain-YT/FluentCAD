"""Non-persistent diagnostics for a cold rebuild of a parametric timeline."""

import csv
from dataclasses import dataclass
import io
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


def filter_steps(steps, kind='', status=''):
    """Keep timeline order; an empty criterion matches every step."""
    return tuple(step for step in steps
                 if (not kind or step.kind == kind) and (not status or step.status == status))


def slowest_steps(steps, limit=3):
    """The most expensive measured operations, slowest first; ties keep timeline order."""
    measured = [step for step in steps if step.elapsed_ns > 0]
    return tuple(sorted(measured, key=lambda step: step.elapsed_ns, reverse=True)[:max(0, limit)])


def _csv_text(value):
    # Quoting alone does not prevent spreadsheet formula interpretation.
    text = str(value)
    return "'" + text if text.lstrip().startswith(('=', '+', '-', '@')) else text


def timing_report_csv(report, steps=None):
    """Comma-separated report with the copy-report columns, in timeline order."""
    document = io.StringIO(newline='')
    writer = csv.writer(document, lineterminator='\n')
    writer.writerow(['Timeline Compute Time', f'Cold rebuild: {report.milliseconds:.3f} ms'])
    writer.writerow(['Step', 'Feature', 'Type', 'State', 'ms'])
    selected = set(steps) if steps is not None else None
    for index, item in enumerate(report.steps, 1):
        if selected is not None and item not in selected:
            continue
        writer.writerow([index, _csv_text(item.name), item.kind, item.status, f'{item.milliseconds:.3f}'])
    if report.failure:
        writer.writerow([_csv_text(report.failure)])
    return document.getvalue()
