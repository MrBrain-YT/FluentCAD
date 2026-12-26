"""Directed native spatial paths authored as separate curves in one 3D sketch."""
import build123d as cad

from UI.model.inline_spatial_path import KINDS, inline_edge, ordered_inline_line

MIXED_SPATIAL_PATH_END = 'mixed_spatial_path_end'
MIXED_SPATIAL_PATH_ARCHIVE = 687
SPLINE_SPATIAL_PATH_END = 'spline_spatial_path_end'
SPLINE_SPATIAL_PATH_ARCHIVE = 688
_FIXED_FAMILIES = {'line', 'arc'}
_ROUTE_FAMILIES = {*_FIXED_FAMILIES, 'fit_spline'}
_ERROR_SELECT = 'Select every span of at least two open 3D lines, arcs or Fit Point splines.'
_ERROR_DIRECTION = 'The selected 3D curves must form one open route in their original directions.'
_ERROR_ORDER = 'The saved order, start or curve families of the 3D route have changed.'


def _route(sketch, selected):
    if (not isinstance(selected, (tuple, list)) or not 2 <= len(selected) <= 32
            or not all(isinstance(token, str) and token.startswith('inline3d:') for token in selected)
            or len(set(selected)) != len(selected)):
        raise ValueError(_ERROR_SELECT)
    records = {}
    for token in selected:
        prefix, _, index = token.rpartition(':')
        if not index or prefix == 'inline3d:':
            raise ValueError(_ERROR_SELECT)
        records.setdefault(prefix, []).append(token)
    if len(records) < 2:
        raise ValueError(_ERROR_SELECT)

    available = {token for token, _ in getattr(sketch, 'inline_spatial_edges', ())
                 if token.rpartition(':')[0] in records}
    if set(selected) != available:
        raise ValueError(_ERROR_SELECT)

    curves = {}
    for siblings in records.values():
        if len(siblings) == 1:
            token, = siblings
            curves[token] = inline_edge(sketch, token)
        else:
            tokens, edges = ordered_inline_line(sketch, siblings)
            curves.update(zip(tokens, edges))
    families = {token: KINDS[edge.geom_type] for token, edge in curves.items()}
    if not set(families.values()) <= _ROUTE_FAMILIES:
        raise ValueError(_ERROR_SELECT)

    starts = {token: edge.position_at(0.) for token, edge in curves.items()}
    finishes = {token: edge.position_at(1.) for token, edge in curves.items()}
    outgoing, incoming = {}, {}
    for token, finish in finishes.items():
        candidates = [other for other, start in starts.items()
                      if other != token and (start - finish).length <= 1.e-7]
        if len(candidates) > 1:
            raise ValueError(_ERROR_DIRECTION)
        if candidates:
            following, = candidates
            if following in incoming:
                raise ValueError(_ERROR_DIRECTION)
            outgoing[token], incoming[following] = following, token

    first = curves.keys() - incoming.keys()
    if len(first) != 1:
        raise ValueError(_ERROR_DIRECTION)
    token, = first
    route = [token]
    while token in outgoing:
        token = outgoing[token]
        if token in route:
            raise ValueError(_ERROR_DIRECTION)
        route.append(token)
    if len(route) != len(curves):
        raise ValueError(_ERROR_DIRECTION)
    if (finishes[route[-1]] - starts[route[0]]).length <= 1.e-7:
        raise ValueError(_ERROR_DIRECTION)

    ranks = {token: index for index, token in enumerate(route)}
    for siblings in records.values():
        native_order = sorted(siblings, key=lambda token: int(token.rpartition(':')[2]))
        rank = ranks[native_order[0]]
        if route[rank:rank + len(siblings)] != native_order:
            raise ValueError(_ERROR_DIRECTION)
    return tuple(route), tuple(families[token] for token in route), tuple(curves[token] for token in route)


def mixed_spatial_path_references(sketch, feature_id, selected):
    tokens, families, _ = _route(sketch, selected)
    marker = SPLINE_SPATIAL_PATH_END if 'fit_spline' in families else MIXED_SPATIAL_PATH_END
    return [*({'kind': 'sketch_curve', 'feature_id': feature_id, 'curve': token} for token in tokens),
            {'kind': marker, 'feature_id': feature_id, 'first_curve': tokens[0],
             'families': list(families), 'station': 'start'}]


def resolve_mixed_spatial_path(refs, results):
    end = refs[-1]
    marker = end.get('kind')
    if (set(end) != {'kind', 'feature_id', 'first_curve', 'families', 'station'}
            or marker not in (MIXED_SPATIAL_PATH_END, SPLINE_SPATIAL_PATH_END) or end['station'] != 'start'
            or not isinstance(end['feature_id'], str) or not end['feature_id']
            or not isinstance(end['families'], list) or len(end['families']) != len(refs) - 1
            or any(not isinstance(family, str) or family not in _ROUTE_FAMILIES for family in end['families'])
            or any(set(ref) != {'kind', 'feature_id', 'curve'} or ref['kind'] != 'sketch_curve'
                   or ref['feature_id'] != end['feature_id'] for ref in refs[:-1])):
        raise ValueError(_ERROR_ORDER)
    sketch = results.get(end['feature_id'])
    if not isinstance(getattr(sketch, 'plane', None), cad.Plane):
        raise ValueError('The source 3D sketch is unavailable.')
    saved = tuple(ref['curve'] for ref in refs[:-1])
    verified, families, edges = _route(sketch, saved)
    transported = 'fit_spline' in families
    if (saved != verified or verified[0] != end['first_curve'] or tuple(end['families']) != families
            or transported != (marker == SPLINE_SPATIAL_PATH_END)):
        raise ValueError(_ERROR_ORDER)
    if transported:
        from UI.model.transported_spatial_path import TransportedSpatialPathFrame

        return edges, TransportedSpatialPathFrame(sketch.plane)
    return edges, sketch.plane.location
