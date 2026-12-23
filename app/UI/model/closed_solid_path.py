"""One reviewed closed chain of original topological edges of a named solid."""
import math

import build123d as cad

from UI.model.closed_fit_path import FitLoop, NativeFitSegment
from UI.model.geometry_references import make_reference, resolve_reference


POINT_CLOSED_SOLID = 'point_along_closed_solid_chain'
PLANE_CLOSED_SOLID = 'plane_along_closed_solid_chain'
CLOSED_SOLID_CHAIN_ARCHIVE = 554
SOLID_LOOP_KIND = 'solid_closed_chain'
_CHAIN_ERROR = 'Select one closed edge chain from a single named solid without branches.'
_REPLAY_ERROR = 'The saved solid loop edges changed identity, order, or orientation.'
_TYPES = frozenset((cad.GeomType.LINE, cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE,
                    cad.GeomType.BEZIER, cad.GeomType.BSPLINE))


def _edge_ends(edge):
    if (edge.is_closed or edge.geom_type not in _TYPES or not edge.is_valid
            or not math.isfinite(edge.length) or edge.length <= 1.e-7):
        raise ValueError(_CHAIN_ERROR)
    vertices = edge.vertices()
    if len(vertices) != 2:
        raise ValueError(_CHAIN_ERROR)
    first, last = (edge.position_at(value) for value in (0., 1.))
    tolerance = max(1.e-8, 128. * math.ulp(max(abs(x) for p in (first, last) for x in p)))
    oriented = []
    for endpoint in (first, last):
        matches = [vertex for vertex in vertices if (vertex.center() - endpoint).length <= tolerance]
        if len(matches) != 1:
            raise ValueError(_CHAIN_ERROR)
        oriented.append(matches[0])
    if oriented[0].is_same(oriented[1]):
        raise ValueError(_CHAIN_ERROR)
    return tuple(oriented)


def _closed_topology(edges):
    """Match shared BRep vertices, not coincident coordinates across bodies."""
    ends = {(key, side): vertex for key, edge in edges.items()
            for side, vertex in enumerate(_edge_ends(edge))}
    connections = {pair: tuple(other for other, candidate in ends.items()
                               if other[0] != pair[0] and vertex.is_same(candidate))
                   for pair, vertex in ends.items()}
    if any(not neighbors for neighbors in connections.values()):
        return None  # The legacy open command still owns an open selection.
    if any(len(neighbors) != 1 for neighbors in connections.values()):
        raise ValueError(_CHAIN_ERROR)
    return connections


def _find_order(edges, adjacency):
    initial = min(edges), 0
    current = initial
    order, visited = [], set()
    for _ in edges:
        index, side = current
        if index in visited:
            raise ValueError(_CHAIN_ERROR)
        order.append((index, bool(side)))
        visited.add(index)
        current, = adjacency[index, 1 - side]
    if current != initial:
        raise ValueError(_CHAIN_ERROR)
    return tuple(order)


def _owner_index(shape, names, body_id, edges):
    solids = shape.solids()
    if (len(solids) != len(names) or not isinstance(body_id, str)
            or not body_id or names.count(body_id) != 1):
        raise ValueError(_CHAIN_ERROR)
    index = names.index(body_id)
    body_edges = solids[index].edges()
    if any(sum(edge.is_same(candidate) for candidate in body_edges) != 1 for edge in edges):
        raise ValueError(_CHAIN_ERROR)
    return index


def closed_solid_chain_reference(shape, feature_id, names, selected):
    indices = tuple(selected)
    all_edges = list(shape.edges())
    if (not 2 <= len(indices) <= 64
            or any(type(index) is not int or not 0 <= index < len(all_edges) for index in indices)
            or len(set(indices)) != len(indices)):
        raise ValueError(_CHAIN_ERROR)
    edges = {index: all_edges[index] for index in indices}
    if any(edge.is_closed for edge in edges.values()):
        return None
    adjacency = _closed_topology(edges)
    if adjacency is None:
        return None
    order = _find_order(edges, adjacency)
    names = tuple(names or ())
    refs = [make_reference(feature_id, shape, 'edge', index, names, body_frame=True) for index, _ in order]
    body_id = refs[0].get('body_id')
    if any(ref.get('version') != 3 or ref.get('body_frame') is not True
           or ref.get('body_id') != body_id for ref in refs):
        raise ValueError(_CHAIN_ERROR)
    _owner_index(shape, names, body_id, edges.values())
    return {'kind': SOLID_LOOP_KIND, 'feature_id': feature_id, 'body_id': body_id,
            'edges': refs, 'reversed': [direction for _, direction in order]}


def _exact_plane(edges, body):
    # All control points and the untrimmed analytic support bases are
    # tested. Three sampled vertices alone could hide a warped spline.
    segments = tuple(NativeFitSegment.from_edge(edge, analytic=True) for edge in edges)
    origin = edges[0].position_at(0.)
    offsets = tuple(pole - origin for segment in segments for pole in segment.supporting_points())
    longest = max(offsets, key=lambda offset: offset.length)
    if longest.length <= 1.e-7:
        raise ValueError('A closed solid path plane needs a nondegenerate planar loop.')
    axis = longest.normalized()
    cross = max((axis.cross(offset) for offset in offsets), key=lambda offset: offset.length)
    if cross.length <= 1.e-7:
        raise ValueError('A closed solid path plane needs a nondegenerate planar loop.')
    normal = cross.normalized()
    tolerance = max(2. * segment.tolerance for segment in segments)
    if any(abs(normal.dot(offset)) > tolerance for offset in offsets):
        raise ValueError('A closed solid path plane requires native edges lying in one plane.')
    # The sign of the display frame follows the body, even if a rigid pose
    # changes which world axis is closest to the plane support.
    body_origin = cad.Vertex(0., 0., 0.).moved(body.location).center()
    axes = tuple(cad.Vertex(*basis).moved(body.location).center() - body_origin
                 for basis in ((1., 0., 0.), (0., 1., 0.), (0., 0., 1.)))
    facing = max(axes, key=lambda basis: round(abs(normal.dot(basis)), 10))
    if normal.dot(facing) < 0.:
        normal = -normal
    return cad.Plane(origin=origin, x_dir=axis, z_dir=normal)


def resolve_closed_solid_path(reference, results, names, *, plane=False):
    if (not isinstance(reference, dict)
            or set(reference) != {'kind', 'feature_id', 'body_id', 'edges', 'reversed'}
            or reference.get('kind') != SOLID_LOOP_KIND or not isinstance(identity := reference.get('feature_id'), str)
            or not isinstance(body_id := reference.get('body_id'), str)
            or not isinstance(refs := reference.get('edges'), (tuple, list))
            or not isinstance(flags := reference.get('reversed'), (tuple, list))
            or not 2 <= len(refs) == len(flags) <= 64 or flags[0] is not False
            or any(type(flag) is not bool for flag in flags)
            or any(not isinstance(ref, dict) or ref.get('kind') != 'edge' or ref.get('feature_id') != identity
                   or ref.get('version') != 3 or ref.get('body_frame') is not True
                   or ref.get('body_id') != body_id for ref in refs)):
        raise ValueError(_REPLAY_ERROR)
    shape = results.get(identity)
    body_names = tuple(names.get(identity) or ())
    if shape is None or body_names.count(body_id) != 1:
        raise ValueError(_REPLAY_ERROR)
    all_edges = list(shape.edges())
    indices = tuple(resolve_reference(ref, shape, identity, tolerance=1.e-6, body_names=body_names)
                    for ref in refs)
    if len(set(indices)) != len(indices):
        raise ValueError(_REPLAY_ERROR)
    pinned = {index: all_edges[index] for index in indices}
    index = _owner_index(shape, body_names, body_id, pinned.values())
    adjacency = _closed_topology(pinned)
    if adjacency is None:
        raise ValueError(_REPLAY_ERROR)
    order = tuple(zip(indices, flags, strict=True))
    for (current, reversed_edge), (following, entry) in zip(order, (*order[1:], order[0]), strict=True):
        if adjacency[current, 1 - int(reversed_edge)] != ((following, int(entry)),):
            raise ValueError(_REPLAY_ERROR)
    edges = tuple(pinned[current].reversed() if reverse else pinned[current] for current, reverse in order)
    frame = _exact_plane(edges, shape.solids()[index]) if plane else cad.Plane.XY
    return FitLoop(edges, frame, analytic=True)
