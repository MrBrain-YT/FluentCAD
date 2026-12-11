"""Review real driving dimensions from an explicitly chosen sketch datum."""
from dataclasses import dataclass

import numpy as np

from UI.model.feature_graph import FeatureGraph
from UI.model.sketch_autoconstrain import COLOR, MAX_SUGGESTIONS, SketchAutoConstrainSession
from UI.model.sketch_dimension_session import DimensionActors
from UI.model.sketch_dimensions import dimension_annotation


AXES = ('horizontal_distance', 'vertical_distance')
TOLERANCE = 1e-6


@dataclass(frozen=True)
class DatumDimension:
    kind: str
    datum: str
    target: str
    value: float
    placement: tuple

    @property
    def entry(self):
        return {'kind': self.kind, 'entities': [self.datum, self.target],
                'value': self.value, 'placement': list(self.placement)}

    @property
    def label(self):
        axis = 'Horizontal' if self.kind == AXES[0] else 'Vertical'
        return f'{axis} · {self.datum} → {self.target}'


def datum_dimensions(state, datum, targets):
    if datum not in state.points:
        return ()
    anchor = state.points[datum]
    names = (set(targets) & state.points.keys()) - {datum}
    ranked = sorted(names, key=lambda name: (np.linalg.norm(state.points[name] - anchor), name))
    suggestions = []
    for index, name in enumerate(ranked):
        point = state.points[name]
        for axis, kind in enumerate(AXES):
            value = float(point[axis] - anchor[axis])
            if abs(value) <= TOLERANCE:
                continue
            placement = (anchor + point) / 2
            placement[1 - axis] += (1 if axis == 0 else -1) * (max(.5, abs(value) * .2) + .4 * index)
            suggestions.append(DatumDimension(kind, datum, name, value, tuple(map(float, placement))))
    return tuple(suggestions[:MAX_SUGGESTIONS])


def solve_datum_dimensions(graph, sketch_id, proposals):
    """Keep only independent dimensions that preserve the existing solved pose."""
    current = graph
    original = graph.results[sketch_id].constraint_status
    accepted = []
    for proposal in proposals:
        params = next(item.parameters for item in current.features if item.id == sketch_id)
        constraints = params.setdefault('constraints', [])
        if any(item['kind'] == proposal.kind and not item.get('driven')
               and set(item['entities']) == {proposal.datum, proposal.target} for item in constraints):
            continue
        constraints.append(proposal.entry)
        try:
            candidate = FeatureGraph.from_data(current.to_data(), previous=current)
            candidate.edit(sketch_id, parameters=params)
        except (ValueError, RuntimeError):
            continue
        before, after = (item.results[sketch_id].constraint_status for item in (current, candidate))
        if (after.degrees_of_freedom >= before.degrees_of_freedom
                or candidate.blocked.keys() - graph.blocked.keys()
                or any(issues.keys() - graph.link_issues.get(key, {}).keys()
                       for key, issues in candidate.link_issues.items())
                or any(np.linalg.norm(after.points[name] - point) > TOLERANCE for name, point in original.points.items())
                or any(abs(after.radii[name] - radius) > TOLERANCE for name, radius in original.radii.items())):
            continue
        current = candidate
        accepted.append(proposal)
    return current, tuple(accepted)


class SketchDatumConstrainSession(SketchAutoConstrainSession):
    command = 'auto_constrain_from_datum'

    def __init__(self, manager):
        self.manager = manager
        self.graph = self.candidate = manager.history_edit_graph
        self.sketch_id = manager.history_edit_id
        state = self.graph.results[self.sketch_id].constraint_status
        self.points = tuple(dict.fromkeys(name for name in manager._selected_sketch_points()
                                          if isinstance(name, str) and name in state.points))
        if len(self.points) < 2:
            raise ValueError('Select at least two named sketch points, including one to use as the datum.')
        self.datum = None
        self.accepted = self.suggestions = ()
        self.preview = []

    def choose_datum(self, datum):
        self.clear_preview()
        self.datum = datum if datum in self.points else None
        state = self.graph.results[self.sketch_id].constraint_status
        candidates = datum_dimensions(state, self.datum, self.points)
        self.candidate, self.accepted = solve_datum_dimensions(self.graph, self.sketch_id, candidates)
        self.suggestions = self.accepted
        self._draw()

    def review(self, selected):
        self.clear_preview()
        self.candidate, self.accepted = solve_datum_dimensions(self.graph, self.sketch_id, tuple(selected))
        self._draw()
        return len(self.accepted)

    def _draw(self):
        if self.preview or self.datum is None:
            return
        manager = self.manager
        state = self.candidate.results[self.sketch_id].constraint_status
        world = manager.get_global_pos_in_sketch(state.points[self.datum])
        self.preview.append(manager.plotter.add_points(world, color=COLOR, point_size=15, pickable=False,
                                                        reset_camera=False, render=False))
        for proposal in self.accepted:
            annotation = dimension_annotation(proposal.entry, state, {}, getattr(manager, 'document_units', 'mm'),
                                              precision=getattr(manager, 'dimension_precision', None))
            self.preview.extend(DimensionActors(manager, annotation, kind=proposal.kind, color=COLOR).actors)
        manager.plotter.render()

    hover = _draw
    refresh_preview = _draw
