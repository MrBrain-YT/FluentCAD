"""Conservative, order-independent identity for native sketch sections.

A result consists of directed, non-branching chains. A closed native edge is
kept intact. Separate chains and seams in closed chains must be distinguishable
in the source sketch frame; no topology-explorer indices are persisted.
"""

from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BOPAlgo import BOPAlgo_ArgumentAnalyzer
from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy, BRepBuilderAPI_FindPlane, BRepBuilderAPI_MakeFace
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.Standard import Standard_Failure
from OCP.TopAbs import TopAbs_IN
from OCP.TopoDS import TopoDS


MAX_SECTION_EDGES = 16
END_TOLERANCE = 2.e-6
ORDER_TOLERANCE = 8.e-6
NESTED_CONIC_SECTION_ARCHIVE = 413
NESTED_NATIVE_SECTION_ARCHIVE = 423
_NESTING = 'nesting_depth'
_NATIVE_NESTING = 'native_planar_loop'
_CONICS = (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE)


@dataclass(frozen=True)
class SectionGroup:
    edges: tuple
    # Branches persist their ordered OPEN/CLOSED and native edge types.
    topology: tuple
    nested: bool = False
    native_planar: bool = False


def _spans(edges, plane):
    box = plane.to_local_coords(cad.Compound(list(edges))).bounding_box(optimal=True)
    return tuple(zip(tuple(box.min), tuple(box.max)))


def _bounds_order(items, box, message):
    if len(items) <= 1:
        return tuple(items)
    boxes = [(item, box(item)) for item in items]
    # Prefer true separation in source-local depth to distinguish near/far
    # solutions, then source sketch X and Y. Touching extent boundaries are
    # allowed, but coincident and overlapping spans may not break ties.
    for axis in (2, 0, 1):
        ordered = sorted(boxes, key=lambda row: sum(row[1][axis]))
        if all(a[1][axis][1] <= b[1][axis][0] + END_TOLERANCE
               and sum(b[1][axis]) - sum(a[1][axis]) > 2 * ORDER_TOLERANCE
               for a, b in zip(ordered, ordered[1:])):
            return tuple(item for item, _ in ordered)
    # Some arrangements have no single separating axis. Recurse only across
    # a real empty gap so the subdivision cannot depend on the input order.
    for axis in (2, 0, 1):
        ordered = sorted(boxes, key=lambda row: row[1][axis][0])
        high = ordered[0][1][axis][1]
        for i, (_, bounds) in enumerate(ordered[1:], 1):
            lo, hi = bounds[axis]
            if lo > high + ORDER_TOLERANCE:
                return (*_bounds_order([v for v, _ in ordered[:i]], box, message),
                        *_bounds_order([v for v, _ in ordered[i:]], box, message))
            high = max(high, hi)
    raise ValueError(message)


def _track_nodes(pieces):
    """Connect only genuinely shared endpoints; refuse fuzzy transitive joins."""
    nodes, directed = [], []
    for edge in pieces:
        if edge.is_closed:
            directed.append(None)
            continue
        endpoints = []
        for point in (edge.position_at(0.), edge.position_at(1.)):
            matches = [i for i, points in enumerate(nodes)
                       if any((point - candidate).length <= END_TOLERANCE for candidate in points)]
            if len(matches) > 1:
                raise ValueError('Intersection endpoints are ambiguous within the geometry tolerance.')
            if matches:
                node = matches[0]
                if not all((point - candidate).length <= END_TOLERANCE for candidate in nodes[node]):
                    raise ValueError('Intersection endpoints are ambiguous within the geometry tolerance.')
                nodes[node].append(point)
            else:
                node = len(nodes)
                nodes.append([point])
            endpoints.append(node)
        if endpoints[0] == endpoints[1]:
            raise ValueError('An intersection edge has indistinguishable start and end points.')
        directed.append(tuple(endpoints))
    return nodes, directed


def _check_interior_contacts(pieces, plane, directed, nodes):
    bounds = [_spans((edge,), plane) for edge in pieces]
    for i, first in enumerate(pieces):
        for j in range(i + 1, len(pieces)):
            if any(hi < lo_b - END_TOLERANCE or hi_b < lo - END_TOLERANCE
                   for (lo, hi), (lo_b, hi_b) in zip(bounds[i], bounds[j])):
                continue
            shared = set(directed[i] or ()) & set(directed[j] or ())
            section = BRepAlgoAPI_Section(first.wrapped, pieces[j].wrapped, False)
            section.Build()
            if not section.IsDone() or section.Shape().IsNull():
                raise ValueError('Could not verify that separate section edges do not cross.')
            hits = cad.Compound(section.Shape())
            if hits.edges() or any(
                    not any((vertex.center() - p).length <= END_TOLERANCE
                            for node in shared for p in nodes[node]) for vertex in hits.vertices()):
                raise ValueError('Intersection section edges overlap or cross away from a shared endpoint.')



@dataclass(frozen=True, slots=True)
class _ClosedConic:
    edge: cad.Edge
    center: cad.Vector
    normal: cad.Vector
    x_axis: cad.Vector
    y_axis: cad.Vector
    major: float
    minor: float

    @property
    def area_factor(self):
        return self.major * self.minor

    def contains_center(self, other):
        offset = other.center - self.center
        x = offset.dot(self.x_axis) / self.major
        y = offset.dot(self.y_axis) / self.minor
        return x * x + y * y < 1.


def _closed_conic(edge):
    if edge.geom_type not in _CONICS or not edge.is_closed or not edge.is_valid:
        return None
    adaptor = BRepAdaptor_Curve(edge.wrapped)
    if edge.geom_type == cad.GeomType.CIRCLE:
        native = adaptor.Circle()
        major = minor = native.Radius()
    else:
        native = adaptor.Ellipse()
        major, minor = native.MajorRadius(), native.MinorRadius()
    center = cad.Vector(native.Location().Coord())
    if (not all(math.isfinite(radius) and radius > ORDER_TOLERANCE for radius in (major, minor))
            or not math.isfinite(major * minor) or not all(math.isfinite(value) for value in center)):
        return None
    frame = native.Position()
    return _ClosedConic(edge, center, cad.Vector(frame.Direction().Coord()),
                        cad.Vector(frame.XDirection().Coord()), cad.Vector(frame.YDirection().Coord()), major, minor)


def _nested_conic_chains(chains):
    """Certify one strict containment stack of complete coplanar circles/ellipses."""
    if len(chains) < 2:
        return None
    ranked = []
    for closed, edges in chains:
        if not closed or len(edges) != 1 or (conic := _closed_conic(edges[0])) is None:
            return None
        ranked.append(conic)
    # Compare every conic plane to the same witness rather than accepting
    # chains of pairwise-near planes.
    origin, axis = ranked[0].center, ranked[0].normal
    if any(abs((item.center - origin).dot(axis)) > END_TOLERANCE
           or item.normal.cross(axis).length > 1.e-9 for item in ranked):
        return None
    ranked.sort(key=lambda item: item.area_factor, reverse=True)
    for outer, inner in zip(ranked, ranked[1:]):
        if inner.area_factor >= outer.area_factor or not outer.contains_center(inner):
            return None
        gap = outer.edge.distance_to(inner.edge)
        if not math.isfinite(gap) or gap <= ORDER_TOLERANCE:
            return None
        # The boundaries are disjoint, the inner center lies inside both conics,
        # and its area is smaller. Therefore the full inner disc is strictly
        # contained, without a sampled perimeter or bounding-box tie.
    return tuple((True, (item.edge,)) for item in ranked)


def _nested_native_chains(chains):
    """Certify strictly nested, simple native planar wires.

    Kernel plane, wire validity and non-contact are checked on native
    curves. With disjoint boundaries, one strictly interior point of a
    connected inner wire certifies its containment in the outer disc.
    """
    if (len(chains) < 2 or any(not closed for closed, _ in chains)
            or all(len(edges) == 1 and _closed_conic(edges[0]) is not None for _, edges in chains)):
        return None
    try:
        # The kernel plane finder considers the complete native curves;
        # it is not a three-point plane fit to the picked preview.
        shape = cad.Compound([edge for _, edges in chains for edge in edges])
        finder = BRepBuilderAPI_FindPlane(shape.wrapped, END_TOLERANCE)
        if not finder.Found():
            return None
        support = finder.Plane().Pln()
        ranked = []
        for chain in chains:
            raw = cad.Wire(chain[1], sequenced=True)
            builder = BRepBuilderAPI_Copy(raw.wrapped, True, False)
            if not builder.IsDone() or builder.Shape().IsNull():
                return None
            wire = cad.Wire(TopoDS.Wire_s(builder.Shape()))
            if not wire.is_closed or not wire.is_valid or len(wire.edges()) != len(chain[1]):
                return None
            check = BOPAlgo_ArgumentAnalyzer()
            check.SetShape1(wire.wrapped)
            check.SelfInterMode = True
            check.StopOnFirstFaulty = True
            check.SetRunParallel(False)
            check.Perform()
            if check.HasFaulty():
                return None
            maker = BRepBuilderAPI_MakeFace(support, wire.wrapped, True)
            if not maker.IsDone():
                return None
            face = cad.Face(maker.Face())
            area = face.area
            if (not face.is_valid or face.inner_wires() or not math.isfinite(area)
                    or area <= ORDER_TOLERANCE ** 2):
                return None
            ranked.append((area, wire, face, chain))
        ranked.sort(key=lambda result: result[0], reverse=True)
        for outer, inner in zip(ranked, ranked[1:]):
            outer_area, outer_wire, outer_face, _ = outer
            inner_area, inner_wire, _, (_, edges) = inner
            if outer_area - inner_area <= ORDER_TOLERANCE ** 2:
                return None
            gap = outer_wire.distance_to(inner_wire)
            if not math.isfinite(gap) or gap <= ORDER_TOLERANCE:
                return None
            point = edges[0].position_at(.37).to_pnt()
            if BRepClass_FaceClassifier(outer_face.wrapped, point, END_TOLERANCE).State() != TopAbs_IN:
                return None
        return tuple(chain for _, _, _, chain in ranked)
    except (Standard_Failure, ValueError, RuntimeError):
        return None


def _native_closed_seam(chain, plane):
    closed, edges = chain
    if len(edges) == 1:
        return chain
    origins = tuple(tuple(plane.to_local_coords(edge.position_at(0.))) for edge in edges)
    # Choose a source-local lexicographic minimum, allowing geometric
    # ties (such as the two corners of a vertical side), never OCC order.
    candidates = tuple(range(len(edges)))
    for axis in (0, 1, 2):
        low = min(origins[k][axis] for k in candidates)
        gaps = {k: origins[k][axis] - low for k in candidates}
        if any(END_TOLERANCE < gap <= ORDER_TOLERANCE for gap in gaps.values()):
            raise ValueError('Closed native section seams cannot be distinguished on the source plane.')
        candidates = tuple(k for k in candidates if gaps[k] <= END_TOLERANCE)
        if len(candidates) == 1:
            a, = candidates
            return closed, (*edges[a:], *edges[:a])
    raise ValueError('Closed native section seams cannot be distinguished on the source plane.')


def _ordered_chains(pieces, plane, *, allow_nested_loops, canonical_plane_order=True):
    nodes, directed = _track_nodes(pieces)
    incoming, outgoing = {}, {}
    for i, pair in enumerate(directed):
        if pair is None:
            continue
        start, end = pair
        if start in outgoing or end in incoming:
            raise ValueError('Branching or oppositely directed intersection edges cannot be linked together.')
        outgoing[start], incoming[end] = i, i
    # A closed edge must not meet another returned path at its endpoint, even
    # when the section engine represents their contact as different vertices.
    closed_pieces = [edge for edge, pair in zip(pieces, directed) if pair is None]
    if any(cad.Vertex(*tuple(point)).distance_to(edge) <= END_TOLERANCE
           for edge in closed_pieces for points in nodes for point in points):
        raise ValueError('A closed intersection edge touches another returned section.')

    visited = set()
    chains = [(True, (edge,)) for edge in closed_pieces]

    def follow(seed):
        found = []
        i = seed
        while i is not None and i not in visited:
            visited.add(i)
            found.append(i)
            i = outgoing.get(directed[i][1])
        if i is not None and i != seed:
            raise ValueError('Intersection chains do not have unique directed endpoints.')
        return i == seed, tuple(found)

    _check_interior_contacts(pieces, plane, directed, nodes)
    for node in outgoing.keys() - incoming.keys():
        closed, indices = follow(outgoing[node])
        chains.append((closed, tuple(pieces[i] for i in indices)))
    pending_cycles = []
    for i, pair in enumerate(directed):
        if pair is None or i in visited:
            continue
        closed, indices = follow(i)
        if not closed:
            raise ValueError('The intersection seam does not complete a directed loop.')
        pending_cycles.append(indices)
    if allow_nested_loops:
        raw = (*chains, *((True, tuple(pieces[k] for k in indices)) for indices in pending_cycles))
        if (nested := _nested_conic_chains(raw)) is not None:
            return nested, True, False
        if (nested := _nested_native_chains(raw)) is not None:
            return tuple(_native_closed_seam(chain, plane) for chain in nested), True, True
    for indices in pending_cycles:
        # Keep the original grouping rule for non-nested legacy sections.
        ordered = _bounds_order(indices, lambda k: _spans((pieces[k],), plane),
                                'Closed intersection seams cannot be distinguished on the source plane.')
        start = indices.index(ordered[0])
        chains.append((True, tuple(pieces[k] for k in (*indices[start:], *indices[:start]))))
    if not canonical_plane_order:
        return tuple(chains), False, False
    return _bounds_order(chains, lambda item: _spans(item[1], plane),
                         'Separate intersection curves cannot be distinguished on the source plane.'), False, False


def group_section_pieces(pieces, plane, *, allow_nested_loops=False):
    """Return canonical native curve names and a replay topology certificate."""
    pieces = tuple(pieces)
    if not 1 <= len(pieces) <= MAX_SECTION_EDGES:
        raise ValueError('The intersection needs between 1 and 16 native edges.')
    chains, nested, native_planar = _ordered_chains(pieces, plane, allow_nested_loops=allow_nested_loops)
    geometry = tuple((f'section:{branch}:{piece}', edge)
                     for branch, (_, edges) in enumerate(chains, 1)
                     for piece, edge in enumerate(edges, 1))
    topology = tuple((closed, tuple(edge.geom_type.name for edge in edges)) for closed, edges in chains)
    return SectionGroup(geometry, topology, nested, native_planar)


def section_topology_record(topology, *, nested=False, native_planar=False):
    rows = []
    for index, (closed, types) in enumerate(topology):
        row = {'closed': closed, 'types': list(types)}
        if nested:
            row[_NESTING] = index
        if native_planar:
            row[_NATIVE_NESTING] = True
        rows.append(row)
    return rows


def has_nested_section_topology(value):
    return isinstance(value, list) and any(isinstance(chain, dict) and _NESTING in chain for chain in value)


def has_native_planar_topology(value):
    return isinstance(value, list) and any(isinstance(chain, dict) and _NATIVE_NESTING in chain for chain in value)


def validate_section_topology(value, *, open_conics=False):
    kinds = ({'PARABOLA', 'HYPERBOLA'} if open_conics else {'LINE', 'CIRCLE', 'ELLIPSE', 'BEZIER', 'BSPLINE'})
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_SECTION_EDGES:
        raise ValueError('Invalid linked intersection topology.')
    nested = has_nested_section_topology(value)
    native_planar = has_native_planar_topology(value)
    keys = {'closed', 'types', _NESTING} if nested else {'closed', 'types'}
    if native_planar:
        keys.add(_NATIVE_NESTING)
        if not nested:
            raise ValueError('Native planar loop order requires a nesting depth.')
    if nested and len(value) < 2:
        raise ValueError('A nested section requires at least two closed curves.')
    count = 0
    for index, chain in enumerate(value):
        if (not isinstance(chain, dict) or set(chain) != keys
                or type(chain['closed']) is not bool or not isinstance(chain['types'], list)
                or not 1 <= len(chain['types']) <= MAX_SECTION_EDGES
                or any(not isinstance(kind, str) or kind not in kinds for kind in chain['types'])):
            raise ValueError('Invalid linked intersection topology.')
        if nested and (not chain['closed'] or (not native_planar and chain['types'] not in (['CIRCLE'], ['ELLIPSE']))
                       or type(chain[_NESTING]) is not int or chain[_NESTING] != index):
            raise ValueError('Invalid native conic nesting order.')
        if native_planar and chain[_NATIVE_NESTING] is not True:
            raise ValueError('Invalid native planar nesting order.')
        count += len(chain['types'])
    if count > MAX_SECTION_EDGES:
        raise ValueError('Invalid linked intersection topology.')


def verify_cached_section(link, geometry):
    """The last known section must keep the original ordered native edge names."""
    expected = tuple((f"{link['id']}:section:{branch}:{piece}", kind)
                     for branch, chain in enumerate(link['section_topology'], 1)
                     for piece, kind in enumerate(chain['types'], 1))
    found = tuple((name, edge.geom_type.name) for name, edge in geometry.edges)
    if found != expected:
        raise ValueError('The saved intersection does not match its linked curve identities.')
    cursor = 0
    original = []
    for chain in link['section_topology']:
        count = len(chain['types'])
        edges = [edge for _, edge in geometry.edges[cursor:cursor + count]]
        for left, right in zip(edges, edges[1:]):
            if (left.position_at(1.) - right.position_at(0.)).length > END_TOLERANCE:
                raise ValueError('The saved intersection contains a disconnected seam.')
        closed = bool((edges[-1].position_at(1.) - edges[0].position_at(0.)).length <= END_TOLERANCE)
        if closed != chain['closed']:
            raise ValueError('The saved intersection does not match its linked curve identities.')
        original.append((closed, tuple(edges)))
        cursor += count
    if has_nested_section_topology(link['section_topology']):
        certify = _nested_native_chains if has_native_planar_topology(link['section_topology']) else _nested_conic_chains
        ranked = certify(original)
        if ranked is None or any(len(a[1]) != len(b[1]) or any(expected is not found
                                for expected, found in zip(a[1], b[1], strict=True))
                                for a, b in zip(original, ranked, strict=True)):
            raise ValueError('The saved nested intersection no longer matches its outer-to-inner curve identities.')


def has_group_section_name(name):
    """Match only the reserved native group namespace, never legacy :section."""
    if not isinstance(name, str):
        return False
    parts = name.rsplit(':', 3)
    return (len(parts) == 4 and bool(parts[0]) and parts[1] == 'section'
            and all(part in _SECTION_INDICES for part in parts[2:]))


_SECTION_INDICES = frozenset(str(i) for i in range(1, MAX_SECTION_EDGES + 1))


def uses_unresolved_section(args, parents):
    """Look for exact edge tokens, not text substrings, in an operation recipe."""
    unavailable = set().union(*(set(getattr(parent, 'unresolved_section_curves', ())) |
                                set(getattr(parent, 'unresolved_planar_spline_boundaries', ()))
                                for parent in parents))
    if not unavailable:
        return False
    unavailable.update('derived:' + name for name in tuple(unavailable))
    stack = [args]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            if item in unavailable:
                return True
        elif isinstance(item, dict):
            stack.extend(value for key, value in item.items() if key != 'fallback')
        elif isinstance(item, (list, tuple)):
            stack.extend(item)
    return False
