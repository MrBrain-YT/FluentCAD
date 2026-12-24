"""Read-only preparation for an atomic refresh of manufacturing results."""
from dataclasses import dataclass

from UI.model.sheet_flat_pattern import SHEET_FLAT_PATTERN_KIND, flat_pattern_parameters


@dataclass(frozen=True)
class FlatPatternDelta:
    cut: bool
    bends: bool
    manufacturing: bool

    @property
    def changed(self):
        return self.cut or self.bends or self.manufacturing


def compare_flat_pattern(cached, rebuilt):
    # Matching bounds, area and entity counts cannot attest that a hole has
    # not moved. Compare the original analytic records, not display meshes.
    cut = ('outline', 'outline_arcs', 'holes', 'rectangles', 'slots')
    bend = ('bend_guides', 'allowance', 'allowances', 'straight_legs')
    metrics = ('length', 'width', 'area')

    def differs(keys):
        return any(getattr(cached, key, None) != getattr(rebuilt, key, None) for key in keys)

    cut_changed, bend_changed = differs(cut), differs(bend)
    other = type(cached) is not type(rebuilt) or differs(metrics)
    if not (cut_changed or bend_changed or other) and cached != rebuilt:
        other = True
    return FlatPatternDelta(cut_changed, bend_changed, other)


@dataclass(frozen=True)
class FlatPatternRefreshRow:
    feature_id: str
    timeline: int
    name: str
    source_timeline: int | None
    source_name: str
    cached: object
    rebuilt: object
    delta: FlatPatternDelta | None
    error: str | None


def prepare_flat_pattern_refresh(graph, resolve):
    steps = {feature.id: (index, feature) for index, feature in enumerate(graph.features, 1)}
    results = graph.results
    rows = []
    for timeline, step in steps.values():
        if step.kind != SHEET_FLAT_PATTERN_KIND or step.suppressed:
            continue
        index, source = steps.get(step.input_id, (None, None))
        cached = results.get(step.id)
        rebuilt = delta = None
        error = None
        try:
            if cached is None or source is None or source.suppressed or source.id not in results:
                raise ValueError(graph.blocked.get(step.id, 'The source sheet is unavailable.'))
            options = flat_pattern_parameters(**step.parameters)
            rebuilt = resolve(graph, source.id).develop(options['k'])
            delta = compare_flat_pattern(cached, rebuilt)
        except (TypeError, ValueError, RuntimeError) as exc:
            error = str(exc)
        rows.append(FlatPatternRefreshRow(step.id, timeline, step.name, index, source.name if source else '',
                                          cached, rebuilt, delta, error))
    return tuple(rows)
