"""Review safe horizontal/vertical constraints on selected straight sketch segments."""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np

from UI.model.feature_graph import FeatureGraph
from UI.model.sketch_constraints import segment_reference


ANGLE_TOLERANCE = 3.
MAX_SUGGESTIONS = 12
COLOR = '#1a9d83'


@dataclass(frozen=True)
class AxisSuggestion:
    kind: str
    names: tuple
    error: float

    @property
    def label(self):
        return f'{self.kind.title()} · {"–".join(self.names)} ({self.error:.2f}° off)'


def axis_suggestions(state, segments):
    """Rank the nearest sketch axes, retaining distinct mathematical relations."""
    suggestions = {}
    sine_limit = math.sin(math.radians(ANGLE_TOLERANCE))
    for segment in segments:
        names = tuple(sorted(segment))
        if len(names) != 2 or names[0] == names[1] or any(name not in state.points for name in names):
            continue
        delta = state.points[names[1]] - state.points[names[0]]
        length = float(np.linalg.norm(delta))
        if length <= 1e-7:
            continue
        axis = int(abs(delta[1]) > abs(delta[0]))
        sine = abs(delta[1 - axis]) / length
        if sine <= sine_limit:
            kind = ('horizontal', 'vertical')[axis]
            suggestions[kind, names] = AxisSuggestion(kind, names, math.degrees(math.asin(sine)))
    return sorted(suggestions.values(), key=lambda item: (item.error, item.kind, item.names))[:MAX_SUGGESTIONS]


def solve_suggestions(graph, sketch_id, suggestions):
    """Accept only rank-reducing candidates, without changing unrelated geometry."""
    current = graph
    accepted = []
    original = graph.results[sketch_id].constraint_status
    displacement = {}
    for suggestion in suggestions:
        a, b = suggestion.names
        line_budget = 2 * np.linalg.norm(original.points[b] - original.points[a]) * math.sin(math.radians(ANGLE_TOLERANCE))
        for name in suggestion.names:
            displacement[name] = max(displacement.get(name, 0.), line_budget)
    for suggestion in suggestions:
        params = next(item.parameters for item in current.features if item.id == sketch_id)
        constraints = params.setdefault('constraints', [])
        if any(item['kind'] == suggestion.kind and set(item['entities'][0]) == set(suggestion.names)
               for item in constraints):
            continue
        constraints.append({'kind': suggestion.kind, 'entities': [list(suggestion.names)]})
        try:
            candidate = FeatureGraph.from_data(current.to_data(), previous=current)
            candidate.edit(sketch_id, parameters=params)
        except (ValueError, RuntimeError):
            continue
        before, after = (item.results[sketch_id].constraint_status for item in (current, candidate))
        if after.degrees_of_freedom >= before.degrees_of_freedom:
            continue
        allowed = {name for item in (*accepted, suggestion) for name in item.names}
        if (candidate.blocked.keys() - graph.blocked.keys()
                or any(issues.keys() - graph.link_issues.get(key, {}).keys()
                       for key, issues in candidate.link_issues.items())
                or any(np.linalg.norm(after.points[name] - point) > 1e-6
                       for name, point in original.points.items() if name not in allowed)
                or any(abs(after.radii[name] - radius) > 1e-6 for name, radius in original.radii.items())):
            continue
        # A nearly aligned line can be tightened safely, but the solver
        # must not choose a distant solution on an unrelated branch.
        if any(np.linalg.norm(after.points[name] - original.points[name]) > 1e-6 + displacement[name]
               for name in allowed):
            continue
        accepted.append(suggestion)
        current = candidate
    return current, tuple(accepted)


class SketchAutoConstrainSession:
    command = 'auto_constrain'

    def __init__(self, manager):
        self.manager = manager
        self.graph, self.sketch_id = manager.history_edit_graph, manager.history_edit_id
        sketch = self.graph.results[self.sketch_id]
        segments = []
        for actor in manager._selected_sketch_segment_actors():
            index, offset, _, editable = manager.history_segment_actors[actor]
            reference = segment_reference(sketch.entities, index, offset)
            if editable and reference is not None and reference[0] == 'line':
                segments.append(reference[1])
        if not segments:
            raise ValueError('Select one or more native straight sketch segments first.')
        proposals = axis_suggestions(sketch.constraint_status, segments)
        self.candidate, self.suggestions = solve_suggestions(self.graph, self.sketch_id, proposals)
        if not self.suggestions:
            raise ValueError(f'No safe new horizontal or vertical constraints within {ANGLE_TOLERANCE:g}°.')
        self.accepted = self.suggestions
        self.preview = []

    def _draw(self):
        manager = self.manager
        if self.preview or not self.accepted:
            return
        state = self.candidate.results[self.sketch_id].constraint_status
        for proposal in self.accepted:
            a, b = (manager.get_global_pos_in_sketch(state.points[name]) for name in proposal.names)
            if np.linalg.norm(b - a) > 1e-7:
                self.preview.append(manager.draw_sketch_edge(cad.Edge.make_line(tuple(a), tuple(b)), COLOR, 5,
                                                            pickable=False))
        manager.plotter.render()

    def clear_preview(self):
        if self.preview:
            for actor in self.preview:
                self.manager.plotter.remove_actor(actor, render=False)
            self.preview.clear()
            self.manager.plotter.render()

    close = clear_preview
    hover = _draw
    refresh_preview = _draw

    def apply(self):
        return False  # An unrelated viewport click is never approval.

    def review(self, selected):
        self.clear_preview()
        self.candidate, self.accepted = solve_suggestions(self.graph, self.sketch_id, tuple(selected))
        self._draw()
        return len(self.accepted)

    def confirm(self):
        if not self.accepted:
            return False
        manager = self.manager
        if manager.history_edit_graph is not self.graph or manager.history_edit_id != self.sketch_id:
            manager.status_callback('The sketch changed. Review the suggestions again.')
            return False
        self.clear_preview()
        manager.record_sketch_constraint_change(self.candidate)
        manager.history_edit_graph = self.candidate
        manager.sketch_modifier = None
        manager.history_selection = None
        manager.render_history_sketch()
        manager.sketch_activity_callback()
        manager.status_callback(f'Applied {len(self.accepted)} reviewed sketch constraints.')
        return True
