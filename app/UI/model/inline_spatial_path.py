"""Stable endpoint witnesses for authored open 3D sketch paths."""
import math

import build123d as cad

INLINE_PATH_END = 'inline_spatial_path_end'
INLINE_PATH_ARCHIVE = 685
INLINE_CHAIN_END = 'inline_spatial_chain_end'
INLINE_CHAIN_ARCHIVE = 686
KINDS = {cad.GeomType.LINE: 'line', cad.GeomType.CIRCLE: 'arc', cad.GeomType.BSPLINE: 'fit_spline'}


def inline_edge(sketch, token):
    if not isinstance(token, str):
        raise ValueError('Choose an intact native 3D sketch path.')
    prefix, _, index = token.rpartition(':')
    if not prefix.startswith('inline3d:') or prefix == 'inline3d:' or index != '0':
        raise ValueError('Choose one finite edge from one intact 3D sketch curve.')
    siblings = [(name, edge) for name, edge in getattr(sketch, 'inline_spatial_edges', ())
                if name.rpartition(':')[0] == prefix]
    if len(siblings) != 1 or siblings[0][0] != token:
        raise ValueError('The authored 3D path is missing or now contains multiple edges.')
    edge = siblings[0][1]
    if (edge.is_closed or not edge.is_valid or edge.geom_type not in KINDS
            or not math.isfinite(edge.length) or edge.length <= 1.e-7):
        raise ValueError('The authored 3D path is no longer an open supported native edge.')
    return edge


def inline_path_references(sketch, feature_id, token):
    edge = inline_edge(sketch, token)
    return [{'kind': 'sketch_curve', 'feature_id': feature_id, 'curve': token},
            {'kind': INLINE_PATH_END, 'feature_id': feature_id, 'curve': token,
             'family': KINDS[edge.geom_type], 'station': 'start'}]


def resolve_inline_path(source, witness, results):
    expected = {'kind', 'feature_id', 'curve', 'family', 'station'}
    if (set(witness) != expected or witness['kind'] != INLINE_PATH_END
            or witness['curve'] != source.get('curve') or witness['feature_id'] != source.get('feature_id')
            or witness['station'] != 'start'):
        raise ValueError('The saved original 3D path endpoint is invalid.')
    sketch = results.get(source.get('feature_id'))
    if sketch is None or not isinstance(getattr(sketch, 'plane', None), cad.Plane):
        raise ValueError('The source 3D sketch is unavailable.')
    edge = inline_edge(sketch, witness['curve'])
    if KINDS[edge.geom_type] != witness['family']:
        raise ValueError('The original 3D curve family has changed.')
    return edge, edge.position_at(0.), sketch.plane.location


def ordered_inline_line(sketch, tokens):
    if (not isinstance(tokens, (list, tuple)) or not 2 <= len(tokens) <= 32
            or not all(isinstance(token, str) for token in tokens) or len(set(tokens)) != len(tokens)):
        raise ValueError('Select every distinct span of one finite 3D polyline.')
    prefix = tokens[0].rpartition(':')[0]
    if not prefix.startswith('inline3d:') or prefix == 'inline3d:':
        raise ValueError('Select only native open 3D line spans.')
    siblings = [(name, edge) for name, edge in getattr(sketch, 'inline_spatial_edges', ())
                if name.rpartition(':')[0] == prefix]
    exact = tuple(f'{prefix}:{index}' for index in range(len(siblings)))
    if tuple(name for name, _ in siblings) != exact or set(exact) != set(tokens):
        raise ValueError('The selected 3D polyline is incomplete, unavailable, or now has different spans.')
    edges = tuple(edge for _, edge in siblings)
    if any(edge.geom_type != cad.GeomType.LINE or edge.is_closed or not edge.is_valid
           or not math.isfinite(edge.length) or edge.length <= 1.e-7 for edge in edges):
        raise ValueError('Only intact straight spans of one native open 3D polyline are supported.')
    if (any((a.position_at(1.) - b.position_at(0.)).length > 1.e-7 for a, b in zip(edges, edges[1:]))
            or (edges[0].position_at(0.) - edges[-1].position_at(1.)).length <= 1.e-7):
        raise ValueError('The original 3D path is no longer one directed open line chain.')
    return exact, edges


def inline_chain_references(sketch, feature_id, tokens):
    names, _ = ordered_inline_line(sketch, tokens)
    return [*({'kind': 'sketch_curve', 'feature_id': feature_id, 'curve': name} for name in names),
            {'kind': INLINE_CHAIN_END, 'feature_id': feature_id, 'first_curve': names[0],
             'count': len(names), 'station': 'start'}]


def resolve_inline_chain(refs, results):
    end = refs[-1]
    if (set(end) != {'kind', 'feature_id', 'first_curve', 'count', 'station'}
            or end['kind'] != INLINE_CHAIN_END or type(end['count']) is not int
            or end['count'] != len(refs) - 1 or end['station'] != 'start'
            or not isinstance(end['feature_id'], str) or not end['feature_id']
            or any(set(ref) != {'kind', 'feature_id', 'curve'} or ref['kind'] != 'sketch_curve'
                   or ref['feature_id'] != end['feature_id'] for ref in refs[:-1])):
        raise ValueError('The saved original 3D polyline endpoint is invalid.')
    sketch = results.get(end['feature_id'])
    if sketch is None or not isinstance(getattr(sketch, 'plane', None), cad.Plane):
        raise ValueError('The source 3D sketch is unavailable.')
    saved = tuple(ref['curve'] for ref in refs[:-1])
    verified, edges = ordered_inline_line(sketch, saved)
    if saved != verified or verified[0] != end['first_curve']:
        raise ValueError('The saved 3D polyline span order changed.')
    return edges, sketch.plane.location
