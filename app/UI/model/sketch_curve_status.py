"""Local curve constraint states for the sketch viewport.

An underconstrained sketch can contain a mix of free and fully constrained
curves. Use the curve's local solver variables rather than the sketch's
global rank. Unknown curve forms must not be presented as constrained.
"""

from UI.model.parametric_sketch import ELLIPSE_AXES, ellipse_radius_name, has_named_ellipse_axes


class SketchCurveStatus:
    def __init__(self, state, constraints):
        self.valid = state is not None and state.status != 'conflict'
        self.known = (state.points.keys() | state.radii.keys()) if self.valid else frozenset()
        self.mobile = (state.movable_points | state.movable_radii) if self.valid else frozenset()
        self.fixed = set()
        self.driving_axes = set()
        for item in constraints:
            operands = item.get('entities', ())
            if item.get('driven') or len(operands) != 1:
                continue
            refs = operands[0]
            if not isinstance(refs, (tuple, list)) or not all(isinstance(name, str) for name in refs):
                continue
            if item['kind'] == 'fixed_curve':
                self.fixed.add(frozenset(refs))
            elif item['kind'] == 'ellipse_axis_radius' and len(refs) == 2:
                self.driving_axes.add(tuple(refs))

    def classify(self, entity, index, reference):
        """Return fixed, constrained, mobile, or unknown for a rendered edge."""
        if not self.valid or reference is None:
            return 'unknown'
        kind, refs = reference
        if not refs or not self.known.issuperset(refs):
            return 'unknown'
        if kind == 'ellipse':
            if not has_named_ellipse_axes(entity):
                return 'unknown'
            center, = refs
            # A passive authored semi-axis isn't part of the linear system and
            # has no solver DOF. Don't interpret that as a driving dimension.
            axes = tuple(ellipse_radius_name(index, axis) for axis in ELLIPSE_AXES)
            if not self.known.issuperset(axes):
                return 'unknown'
            if self.mobile.intersection((center, *axes)):
                return 'mobile'
            if not all((center, axis) in self.driving_axes for axis in axes):
                return 'unknown'
            return 'constrained'
        if kind not in ('arc', 'circle', 'line'):
            return 'unknown'
        if self.mobile.intersection(refs):
            return 'mobile'
        return 'fixed' if frozenset(refs) in self.fixed else 'constrained'
