"""One explicitly selected native closed sketch cycle, pinned in saved order."""
import math

import build123d as cad

from UI.model.closed_fit_path import FitLoop
from UI.model.thin_tangent_chain import _construction_keys


POINT_CLOSED_MIXED = 'point_along_closed_sketch_chain'
PLANE_CLOSED_MIXED = 'plane_along_closed_sketch_chain'
CLOSED_MIXED_ARCHIVE = 553
MIXED_LOOP_KIND = 'sketch_closed_chain'
_MIXED_ERROR = 'The selected sketch curves must form one finite closed chain without branches.'
_TYPES = frozenset((cad.GeomType.LINE, cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE,
                    cad.GeomType.BEZIER, cad.GeomType.BSPLINE))


def _cycle(sketch, tokens):
    if (not 2 <= len(tokens) <= 64 or any(type(token) is not str or not token for token in tokens)
            or len(set(tokens)) != len(tokens)):
        raise ValueError(_MIXED_ERROR)
    if not isinstance(getattr(sketch, 'plane', None), cad.Plane):
        raise ValueError(_MIXED_ERROR)
    chosen = set(tokens)
    eligible = [(key, edge) for key, edge in sketch.projectable_curves if key in chosen]
    if len(eligible) != len(tokens) or set(key for key, _ in eligible) != chosen:
        return None  # Keep legacy open paths on linked or derived geometry.
    if chosen & _construction_keys(sketch):
        raise ValueError('One selected closed-chain curve is unavailable or not model geometry.')
    curves = dict(eligible)
    if any(edge.geom_type not in _TYPES or edge.is_closed for edge in curves.values()):
        return None  # The single-native-loop recipes own complete conics and splines.
    endpoints = {(key, side): edge.position_at(float(side))
                 for key, edge in curves.items() for side in (0, 1)}
    magnitude = max(abs(coord) for point in endpoints.values() for coord in point)
    if not math.isfinite(magnitude):
        raise ValueError(_MIXED_ERROR)
    tolerance = max(3.e-9, 128. * math.ulp(magnitude))
    neighbors = {}
    for pair, location in endpoints.items():
        neighbors[pair] = tuple(other for other, position in endpoints.items()
                                if other[0] != pair[0] and (position - location).length <= tolerance)
    if any(not matches for matches in neighbors.values()):
        return None  # Preserve intentionally open selections.
    if any(len(matches) != 1 for matches in neighbors.values()):
        raise ValueError(_MIXED_ERROR)
    # Canvas selection order is not a path orientation. Fix one native
    # segment and its original direction, then follow the unique neighbors.
    origin = min(tokens), 0
    current = origin
    ordered, used = [], set()
    for _ in curves:
        token, entry = current
        if token in used:
            raise ValueError(_MIXED_ERROR)
        ordered.append((token, bool(entry)))
        used.add(token)
        current, = neighbors[token, 1 - entry]
    if current != origin or len(used) != len(curves):
        raise ValueError(_MIXED_ERROR)
    return tuple(ordered), curves


def closed_mixed_reference(sketch, feature_id, tokens):
    if not (result := _cycle(sketch, tuple(tokens))):
        return None
    order, _ = result
    return {'kind': MIXED_LOOP_KIND, 'feature_id': feature_id,
            'curves': [token for token, _ in order], 'reversed': [reverse for _, reverse in order]}


def resolve_closed_mixed_path(reference, results):
    if (not isinstance(reference, dict) or set(reference) != {'kind', 'feature_id', 'curves', 'reversed'}
            or reference.get('kind') != MIXED_LOOP_KIND or not isinstance(reference.get('feature_id'), str)
            or not isinstance(tokens := reference.get('curves'), (tuple, list))
            or not isinstance(directions := reference.get('reversed'), (tuple, list))
            or len(tokens) != len(directions) or any(type(flag) is not bool for flag in directions)):
        raise ValueError(_MIXED_ERROR)
    sketch = results.get(reference['feature_id'])
    result = _cycle(sketch, tuple(tokens))
    if result is None or result[0] != tuple(zip(tokens, directions, strict=True)):
        raise ValueError('The saved closed sketch chain order or orientation changed.')
    order, curves = result
    return FitLoop(tuple(curves[token].reversed() if reverse else curves[token] for token, reverse in order),
                   sketch.plane, analytic=True)
