"""Recognize exact dimension presentation changes in sketch draft history."""

from copy import deepcopy
from dataclasses import dataclass
import math

from UI.model.expressions import evaluate_expression
from UI.model.sketch_dimensions import (
    ANGULAR_DIMENSIONS, ANGULAR_LABEL_RADIUS, ANGULAR_LABEL_RAYS, DIMENSION_NAMES, RADIAL_COUNTERPART, RADIAL_REFERENCE_DISPLAY,
    ANGULAR_LABEL_ADJACENT, radial_switch_preserves_scene, toggle_radial_reference_display, validate_angular_label_placement,
)


@dataclass(frozen=True)
class RadialHistoryChange:
    index: int
    restored: dict
    passive: bool

    def reuse_solved_graph(self, graph, identity, snapshot):
        if not self.passive:
            return None
        # The driven value may have been stored before a parameter changed.
        # Restore its exact bytes; annotation still measures the current
        # sketch. Re-running the conversion would rewrite that prior value.
        saved = self.restored.get('value')
        try:
            if isinstance(saved, str):
                saved = evaluate_expression(saved, graph.values_for(identity))
            # Some legacy driven entries omit the measurement. They are
            # valid and their annotation is evaluated from geometry.
            if saved is not None and (type(saved) not in (float, int) or not math.isfinite(saved)):
                return None
        except (ValueError, RuntimeError, TypeError, OverflowError):
            return None
        return _reuse_presentation(graph, identity, self.index, self.restored, snapshot)

    def preserves_scene(self, graph, candidate, identity):
        return radial_switch_preserves_scene(graph, candidate, identity, self.index)


@dataclass(frozen=True)
class PlacementHistoryChange:
    index: int
    restored: dict

    def reuse_solved_graph(self, graph, identity, snapshot):
        return _reuse_presentation(graph, identity, self.index, self.restored, snapshot)

    def preserves_scene(self, graph, candidate, identity):
        return graph.results[identity] is candidate.results[identity]


def _reuse_presentation(graph, identity, index, restored, snapshot):
    def restore(entry):
        entry.clear()
        entry.update(deepcopy(restored))

    try:
        candidate = graph._with_dimension_presentation(identity, index, restore)
    except (ValueError, RuntimeError, TypeError):
        return None
    return candidate if candidate.to_data() == snapshot else None


def _without(mapping, *fields):
    return {k: v for k, v in mapping.items() if k not in fields}


def _single_constraint_change(previous, requested, identity):
    # Compare the complete graph snapshots, including parameter annotations,
    # material overrides, suppressed steps and unrelated constraints.
    if _without(previous, 'features') != _without(requested, 'features'):
        return None
    old, new = previous['features'], requested['features']
    if len(old) != len(new):
        return None
    changed = [(left, right) for left, right in zip(old, new) if left != right]
    if len(changed) != 1:
        return None
    ((left, right),) = changed
    if (left['id'] != identity or left['kind'] != 'planar_sketch'
            or _without(left, 'parameters') != _without(right, 'parameters')):
        return None
    a, b = left['parameters'], right['parameters']
    if _without(a, 'constraints') != _without(b, 'constraints'):
        return None
    before, after = a.get('constraints', []), b.get('constraints', [])
    if len(before) != len(after):
        return None
    changes = [(i, old, new) for i, (old, new) in enumerate(zip(before, after)) if old != new]
    if len(changes) != 1:
        return None
    return changes[0]


def _valid_placement(entry):
    if 'placement' not in entry:
        return True
    point = entry['placement']
    if not isinstance(point, (list, tuple)) or len(point) != 2:
        return False
    try:
        return all(type(coordinate) in (float, int) and math.isfinite(coordinate) for coordinate in point)
    except OverflowError:
        return False


def _placement_change(index, old, new):
    # Missing is a meaningful state: let the renderer compute the automatic
    # anchor again, rather than storing that computed point as manual data.
    try:
        validate_angular_label_placement(old)
        validate_angular_label_placement(new)
    except ValueError:
        return None
    fields = ('placement',)
    if old.get('kind') in ANGULAR_DIMENSIONS:
        fields += (ANGULAR_LABEL_RADIUS, ANGULAR_LABEL_RAYS, ANGULAR_LABEL_ADJACENT, 'centered_angle_label')
    if (old.get('kind') in DIMENSION_NAMES
            and _without(old, *fields) == _without(new, *fields)
            and _valid_placement(old) and _valid_placement(new)):
        return PlacementHistoryChange(index, new)
    return None


def radial_history_change(previous, requested, identity):
    change = _single_constraint_change(previous, requested, identity)
    return _radial_change(*change) if change is not None else None


def dimension_history_change(previous, requested, identity):
    change = _single_constraint_change(previous, requested, identity)
    if change is None:
        return None
    return _placement_change(*change) or _radial_change(*change)


def _radial_change(index, old, new):
    if old.get('parameter_name') or new.get('parameter_name'):
        try:
            swapped = dict(old)
            toggle_radial_reference_display(swapped)
        except ValueError:
            return None
        return RadialHistoryChange(index, new, True) if swapped == new else None
    counterpart = RADIAL_COUNTERPART.get(old.get('kind'))
    if (counterpart is None or RADIAL_REFERENCE_DISPLAY in old or RADIAL_REFERENCE_DISPLAY in new
            or counterpart != new.get('kind')
            or _without(old, 'kind', 'value') != _without(new, 'kind', 'value')):
        return None
    return RadialHistoryChange(index, new, old.get('driven') is True)
