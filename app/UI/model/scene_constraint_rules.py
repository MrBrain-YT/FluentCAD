"""Map viewport selections to the parametric sketch solver's references."""
from dataclasses import dataclass


SCENE_CONSTRAINTS = {
    'coincident': 'Coincident', 'horizontal_vertical': 'Horizontal / Vertical',
    'horizontal': 'Horizontal', 'vertical': 'Vertical',
    'parallel': 'Parallel', 'perpendicular': 'Perpendicular', 'collinear': 'Collinear',
    'equal': 'Equal', 'concentric': 'Concentric', 'midpoint': 'Midpoint', 'symmetric': 'Symmetry',
    'fixed': 'Fix / Unfix', 'tangent': 'Tangent', 'tangent_internal': 'Internal circle tangency',
    'curvature': 'Curvature', 'polygon': 'Polygon',
}

_POINT = ('point',)
_TWO_POINTS = ('point', 'point')
_POINT_LINE = ('point', 'line')
_LINE_PAIR = ('line', 'line')
_ROUND_PAIRS = (('arc', 'arc'), ('arc', 'circle'), ('circle', 'arc'), ('circle', 'circle'))
_SMOOTH_PAIRS = _ROUND_PAIRS[:-1] + (('spline', 'spline'), ('spline', 'arc'), ('arc', 'spline'),
                                   ('spline', 'circle'), ('circle', 'spline'),
                                   ('spline', 'line'), ('line', 'spline'))
SELECTIONS = {
    'fixed': (_POINT, ('line',), ('arc',), ('circle',)),
    'horizontal_vertical': (('line',), _TWO_POINTS),
    'coincident': (_TWO_POINTS, _POINT_LINE, ('line', 'point'), ('point', 'circle'), ('circle', 'point'),
                   ('point', 'arc'), ('arc', 'point'), ('point', 'spline'), ('spline', 'point'),
                   ('point', 'ellipse'), ('ellipse', 'point'),
                   ('point', 'origin'), ('origin', 'point')),
    'horizontal': (('line',), _TWO_POINTS),
    'vertical': (('line',), _TWO_POINTS),
    'parallel': (_LINE_PAIR,), 'collinear': (_LINE_PAIR,),
    'perpendicular': (_LINE_PAIR, ('line', 'circle'), ('circle', 'line'), ('line', 'arc'), ('arc', 'line')),
    'equal': (_LINE_PAIR, *_ROUND_PAIRS),
    'concentric': (*_ROUND_PAIRS, ('ellipse', 'ellipse'), ('ellipse', 'arc'), ('arc', 'ellipse'),
                  ('ellipse', 'circle'), ('circle', 'ellipse')),
    'midpoint': (_POINT_LINE, ('line', 'point')),
    'symmetric': (('point', 'point', 'line'), ('line', 'line', 'line'), ('circle', 'circle', 'line')),
    'tangent': (*_SMOOTH_PAIRS, _ROUND_PAIRS[-1], ('line', 'circle'), ('circle', 'line'),
                ('line', 'arc'), ('arc', 'line')),
    'tangent_internal': (_ROUND_PAIRS[-1],),
    'curvature': _SMOOTH_PAIRS,
    'polygon': (('line',) * 128,),
}


@dataclass(frozen=True)
class ConstraintTarget:
    kind: str
    refs: tuple
    endpoint: str | None = None
    angle: float | None = None
    curve_index: int | None = None


def constraint_from_targets(mode, targets, points, radii=None):
    if mode == 'polygon':
        from UI.model.sketch_polygon_constraint import polygon_constraint
        return polygon_constraint((target.refs for target in targets), points)
    kinds = tuple(target.kind for target in targets)
    if kinds not in SELECTIONS[mode]:
        return None
    kind = mode
    entities = [target.refs[0] if target.kind == 'point' else list(target.refs) for target in targets]
    entry = {}
    if mode == 'fixed':
        if kinds == _POINT:
            entry['value'] = points[entities[0]].tolist()
        else:
            kind = 'fixed_curve'
            entry['value'] = [points[ref].tolist() if ref in points else float((radii or {})[ref])
                              for ref in entities[0]]
    elif mode in ('horizontal_vertical', 'horizontal', 'vertical'):
        if kinds == _TWO_POINTS:
            entities = [entities]
        if mode == 'horizontal_vertical':
            a, b = entities[0]
            dx, dy = points[b] - points[a]
            kind = 'horizontal' if abs(dx) >= abs(dy) else 'vertical'
    elif mode == 'coincident' and 'origin' in kinds:
        kind = 'coincident_origin'
        entities = [target.refs[0] for target in targets if target.kind == 'point']
    elif mode == 'coincident' and any(kind in ('spline', 'ellipse') for kind in kinds):
        curve = next(target for target in targets if target.kind != 'point')
        point = next(target.refs[0] for target in targets if target.kind == 'point')
        if type(curve.curve_index) is not int:
            raise ValueError('Select a native curve for the sliding attachment.')
        kind = f'point_sliding_{curve.kind}'
        entities = [point, ['@curve', curve.curve_index]]
    elif mode == 'perpendicular' and kinds != _LINE_PAIR:
        if kinds[0] != 'line':
            entities.reverse()
        kind = 'perpendicular_round'
    elif mode == 'symmetric' and kinds != ('point', 'point', 'line'):
        kind = 'symmetric_' + kinds[0]
        if kinds[0] == 'line':
            first, second, axis = entities
            origin, other = (points[name] for name in axis)
            u = other - origin
            sq_length = float(u @ u)
            if sq_length < 1e-18:
                raise ValueError('Select a nonzero symmetry axis.')
            def match_error(a, b):
                delta = points[a] - origin
                reflected = origin + 2. * (delta @ u) / sq_length * u - delta
                error = reflected - points[b]
                return float(error @ error)
            if sum(match_error(a, b) for a, b in zip(first, second[::-1])) < sum(
                    match_error(a, b) for a, b in zip(first, second)):
                second.reverse()
    elif mode in ('coincident', 'midpoint', 'symmetric'):
        if kinds[0] != 'point':
            kinds = kinds[::-1]
            entities.reverse()
        if kinds != _TWO_POINTS:
            point_refs, curve = entities[:-1], entities[-1]
            names = curve[:1] if kinds[-1] == 'circle' else curve
            if any(point in names for point in point_refs):
                raise ValueError('Choose a point distinct from the curve handles.')
            if mode == 'coincident':
                kind = 'point_on_' + kinds[-1]
    elif mode in ('equal', 'concentric'):
        if kinds == _LINE_PAIR:
            kind = 'equal_length'
        elif mode == 'concentric' and 'ellipse' in kinds:
            kind = 'concentric_centers'
        else:
            kind = 'equal_radius' if mode == 'equal' else 'concentric'
            if kinds[1] == 'arc' and kinds[0] == 'circle':
                kinds = kinds[::-1]
                entities.reverse()
            if kinds[0] == 'arc':
                kind += '_arc_' + kinds[1]
    elif mode == 'tangent_internal':
        kind = 'tangent_circles_internal'
    elif mode in ('tangent', 'curvature'):
        # Solver references put splines first, then lines, then arcs, then circles.
        order = ('spline', 'line', 'arc', 'circle')
        ordered = sorted(targets, key=lambda target: order.index(target.kind))
        a, b = ordered
        kind = f'{mode}_{a.kind}_{b.kind}' if a.kind != 'circle' else 'tangent_circles_external'
        entities = []
        for target in ordered:
            entities.append(list(target.refs))
            if target.endpoint is not None and (target.kind != 'line' or a.kind == 'spline'):
                entities.append(target.endpoint)
        if a.kind == 'spline' and b.kind == 'line' and b.endpoint is None:
            raise ValueError('Choose the desired end of the line.')
        if a.kind == 'spline' and b.kind == 'circle':
            entry['value'] = b.angle
    return dict(entry, kind=kind, entities=entities)
