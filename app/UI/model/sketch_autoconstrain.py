"""Review safe angular constraints on selected straight sketch segments."""
from dataclasses import dataclass
from itertools import combinations
import math

import build123d as cad
import numpy as np

from UI.model.feature_graph import FeatureGraph
from UI.model.sketch_constraints import segment_reference


ANGLE_TOLERANCE = 3.
MAX_SUGGESTIONS = 12
MAX_PAIR_SEGMENTS = 48
COLOR = '#1a9d83'


@dataclass(frozen=True)
class AxisSuggestion:
    kind: str
    names: tuple
    error: float
    other: tuple = ()

    @property
    def groups(self):
        return (self.names, self.other) if self.other else (self.names,)

    @property
    def label(self):
        pairs = ' / '.join('–'.join(pair) for pair in self.groups)
        return f'{self.kind.title()} · {pairs} ({self.error:.2f}° off)'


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


def angular_suggestions(state, segments):
    axes = axis_suggestions(state, segments)
    # Near-axis lines already have the more direct axis suggestion. Only pair
    # oblique lines, so proposing another relation cannot replace that intent.
    limit = math.sin(math.radians(ANGLE_TOLERANCE))
    oblique = []
    for names in sorted(set(tuple(sorted(segment)) for segment in segments)):
        if len(names) != 2 or any(name not in state.points for name in names):
            continue
        vector = state.points[names[1]] - state.points[names[0]]
        length = float(np.linalg.norm(vector))
        if length > 1.e-7 and np.min(np.abs(vector)) / length > limit:
            oblique.append((names, vector / length))
        if len(oblique) >= MAX_PAIR_SEGMENTS:
            break
    pairs = []
    for (first, a), (second, b) in combinations(oblique, 2):
        sine = abs(a[0] * b[1] - a[1] * b[0])
        cosine = abs(float(np.dot(a, b)))
        kind, error = ('parallel', sine) if sine <= cosine else ('perpendicular', cosine)
        if error <= limit:
            pairs.append(AxisSuggestion(kind, first, math.degrees(math.asin(error)), second))
    return (axes + sorted(pairs, key=lambda proposal: (proposal.error, proposal.kind, proposal.groups)))[:MAX_SUGGESTIONS]


def solve_suggestions(graph, sketch_id, suggestions):
    """Accept only rank-reducing candidates, without changing unrelated geometry."""
    current = graph
    accepted = []
    original = graph.results[sketch_id].constraint_status
    displacement = {}
    for suggestion in suggestions:
        for a, b in suggestion.groups:
            budget = 2 * np.linalg.norm(original.points[b] - original.points[a]) * math.sin(math.radians(ANGLE_TOLERANCE))
            for name in (a, b):
                displacement[name] = max(displacement.get(name, 0.), budget)
    for suggestion in suggestions:
        params = next(item.parameters for item in current.features if item.id == sketch_id)
        constraints = params.setdefault('constraints', [])
        key = {frozenset(group) for group in suggestion.groups}
        if any(item['kind'] == suggestion.kind and {frozenset(group) for group in item['entities']} == key
               for item in constraints):
            continue
        constraints.append({'kind': suggestion.kind, 'entities': [list(group) for group in suggestion.groups]})
        try:
            candidate = FeatureGraph.from_data(current.to_data(), previous=current)
            candidate.edit(sketch_id, parameters=params)
        except (ValueError, RuntimeError):
            continue
        before, after = (item.results[sketch_id].constraint_status for item in (current, candidate))
        if after.degrees_of_freedom >= before.degrees_of_freedom:
            continue
        allowed = {name for item in (*accepted, suggestion) for group in item.groups for name in group}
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
        proposals = angular_suggestions(sketch.constraint_status, segments)
        self.candidate, self.suggestions = solve_suggestions(self.graph, self.sketch_id, proposals)
        if not self.suggestions:
            raise ValueError(f'No safe new angular constraints within {ANGLE_TOLERANCE:g}°.')
        self.accepted = self.suggestions
        self.preview = []

    def _draw(self):
        manager = self.manager
        if self.preview or not self.accepted:
            return
        state = self.candidate.results[self.sketch_id].constraint_status
        groups = dict.fromkeys(group for proposal in self.accepted for group in proposal.groups)
        for group in groups:
            a, b = (manager.get_global_pos_in_sketch(state.points[name]) for name in group)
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
