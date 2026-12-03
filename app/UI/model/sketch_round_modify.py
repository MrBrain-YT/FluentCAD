"""Transfer dimensions and contacts from a circle or arc to its surviving pieces."""
import build123d as cad

from UI.model.constraints import arc_center_radius
from UI.model.parametric_sketch import circle_radius_name
from UI.model.sketch_dimensions import DIMENSION_NAMES, SCALE


ROUND_RELATIONS = {
    'concentric', 'concentric_arc_circle', 'concentric_arc_arc',
    'equal_radius', 'equal_radius_arc_circle', 'equal_radius_arc_arc', 'arc_center_point',
}
POINT_CONTACTS = {'tangent_arc_ellipse', 'curvature_arc_ellipse', 'tangent_arc_slot', 'curvature_arc_slot'}


class RoundCurveEdit:
    def __init__(self, sketch, index, edge, pieces, tolerance):
        self.sketch = sketch
        self.state = sketch.constraint_status
        self.entity = sketch.entities[index]
        self.center = self.entity.get('center') if self.entity['type'] == 'circle' else None
        self.reference = ([self.center, circle_radius_name(index)] if self.center is not None
                          else self.entity['points'])
        self.pieces = pieces
        self.edge = edge
        self.tolerance = tolerance

    def matches(self, ref):
        return (ref == self.reference or self.center is None
                and ref == [self.reference[1], self.reference[0], self.reference[2]])

    def radius_expression(self):
        value = self.entity.get('radius')
        if self.center is not None and isinstance(value, str):
            return {'kind': 'radius', 'entities': [self.reference], 'value': value}
        return None

    def radial_description(self, constraint):
        kind, value = constraint['kind'], constraint['value']
        measured = f'{self.edge.radius * SCALE[kind]:.7g} mm'
        if isinstance(value, str):
            measured += f' ({value})'
        return f'{DIMENSION_NAMES[kind]} {measured} · ' + '–'.join(self.reference[:1] if self.center else self.reference)

    def _world(self, point):
        return self.sketch.plane.from_local_coords((*point, 0.))

    def _point(self, name):
        return self._world(self.state.points[name])

    def _support(self, ref):
        if len(ref) == 2:
            return self._point(ref[0]), self.state.radii[ref[1]]
        center, radius = arc_center_radius(*(self.state.points[name] for name in ref))
        return self._world(center), radius

    def _contact(self, kind, refs):
        if kind in ('point_on_arc', 'point_on_circle'):
            return self._point(refs[0])
        if kind in ('tangent_line_arc', 'tangent_line_circle'):
            if len(refs) == 3:
                return self._point(refs[2])
            a, b = map(self._point, refs[0])
            direction = (b - a).normalized()
            center, _ = self._support(refs[1])
            return a + direction * (center - a).dot(direction)
        if kind.startswith('tangent_circles_'):
            a, ra = self._support(refs[0])
            b, rb = self._support(refs[1])
            if (b - a).length <= self.tolerance:
                raise ValueError('The tangent contact between these circular curves is ambiguous.')
            sign = 1 if kind.endswith('external') or ra >= rb else -1
            return a + (b - a).normalized() * (sign * ra)
        return self._point(refs[1])

    def _replace(self, refs, piece):
        return [piece if ref == self.reference else [piece[1], piece[0], piece[2]] if self.matches(ref) else ref
                for ref in refs]

    def _surviving_piece(self, contact):
        return next((points for edge, points in self.pieces if edge.distance_to(contact) <= self.tolerance), None)

    def retained_contact_points(self, constraints):
        return {refs[1] for constraint in constraints if constraint['kind'] in POINT_CONTACTS
                and (refs := constraint['entities']) and self.matches(refs[0])
                and self._surviving_piece(self._point(refs[1])) is not None}

    def rewrite(self, constraint):
        """Return the constraint on a surviving piece, or None for a removed contact."""
        kind, refs = constraint['kind'], constraint['entities']
        if not self.pieces:
            return None
        if kind == 'arc_sweep':
            if not constraint.get('driven'):
                angle = constraint['value']
                raise ValueError(f'Edit the blocking arc sweep {angle}° before applying.')
            return {**constraint, 'entities': self._replace(refs, self.pieces[0][1])}
        if kind in SCALE or kind in ROUND_RELATIONS:
            piece = self.pieces[0][1]
            kind = f'arc_{kind}' if kind in ('radius', 'diameter') else kind
            return {**constraint, 'kind': kind, 'entities': self._replace(refs, piece)}
        if kind not in ('point_on_circle', 'point_on_arc') and not kind.startswith(('tangent_', 'curvature_')):
            raise ValueError(f'The circular source is used by {kind.replace("_", " ")}. Edit that constraint first.')

        contact = self._contact(kind, refs)
        piece = self._surviving_piece(contact)
        if piece is None:
            return None
        mapped = self._replace(refs, piece)
        if kind == 'point_on_circle':
            kind = 'point_on_arc'
        elif kind in ('tangent_line_circle', 'tangent_line_arc'):
            kind = 'tangent_line_arc'
            if len(mapped) == 3 and mapped[2] not in (*mapped[0], *mapped[1][:2]):
                mapped.pop()
        elif kind in ('tangent_arc_arc', 'curvature_arc_arc'):
            side = 0 if self.matches(refs[0]) else 2
            if refs[side + 1] not in mapped[side][:2]:
                other = 2 - side
                kind = kind.replace('_arc_arc', '_arc_circle')
                mapped = [mapped[other], refs[other + 1], piece]
        elif kind in ('tangent_arc_circle', 'curvature_arc_circle') and self.matches(refs[0]):
            if refs[1] not in piece[:2]:
                if kind.startswith('curvature_'):
                    raise ValueError('This curvature constraint requires a surviving arc endpoint.')
                other_center, _ = self._support(refs[2])
                external = (contact - self.edge.arc_center).dot(contact - other_center) < 0
                kind = 'tangent_circles_external' if external else 'tangent_circles_internal'
                mapped = [piece, refs[2]]
        elif kind in ('tangent_spline_arc', 'curvature_spline_arc') and refs[3] not in piece[:2]:
            kind = kind.replace('_spline_arc', '_spline_circle')
            return {**constraint, 'kind': kind, 'entities': mapped[:3], 'value': None}
        return {**constraint, 'kind': kind, 'entities': mapped}
