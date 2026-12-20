"""Conservative, order-independent identity for native sketch sections.

A result consists of directed, non-branching chains. A closed native edge is
kept intact. Separate chains and seams in closed chains must be distinguishable
in the source sketch frame; no topology-explorer indices are persisted.
"""

from dataclasses import dataclass

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Section


MAX_SECTION_EDGES = 16
END_TOLERANCE = 2.e-6
ORDER_TOLERANCE = 8.e-6


@dataclass(frozen=True)
class SectionGroup:
    edges: tuple
    # Branches persist their ordered OPEN/CLOSED and native edge types.
    topology: tuple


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



def _ordered_chains(pieces, plane):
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
    for i, pair in enumerate(directed):
        if pair is None or i in visited:
            continue
        closed, indices = follow(i)
        if not closed:
            raise ValueError('The intersection seam does not complete a directed loop.')
        # Choose a uniquely ordered seam in the local source frame without
        # changing the native edges or their parameters.
        ordered = _bounds_order(indices, lambda k: _spans((pieces[k],), plane),
                                'Closed intersection seams cannot be distinguished on the source plane.')
        start = indices.index(ordered[0])
        chains.append((True, tuple(pieces[k] for k in (*indices[start:], *indices[:start]))))
    return _bounds_order(chains, lambda item: _spans(item[1], plane),
                         'Separate intersection curves cannot be distinguished on the source plane.')


def group_section_pieces(pieces, plane):
    """Return canonical native curve names and a replay topology certificate."""
    pieces = tuple(pieces)
    if not 1 <= len(pieces) <= MAX_SECTION_EDGES:
        raise ValueError('The intersection needs between 1 and 16 native edges.')
    chains = _ordered_chains(pieces, plane)
    geometry = tuple((f'section:{branch}:{piece}', edge)
                     for branch, (_, edges) in enumerate(chains, 1)
                     for piece, edge in enumerate(edges, 1))
    topology = tuple((closed, tuple(edge.geom_type.name for edge in edges)) for closed, edges in chains)
    return SectionGroup(geometry, topology)


def section_topology_record(topology):
    return [{'closed': closed, 'types': list(types)} for closed, types in topology]


def validate_section_topology(value):
    kinds = {'LINE', 'CIRCLE', 'ELLIPSE', 'BEZIER', 'BSPLINE'}
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_SECTION_EDGES:
        raise ValueError('Invalid linked intersection topology.')
    count = 0
    for chain in value:
        if (not isinstance(chain, dict) or set(chain) != {'closed', 'types'}
                or type(chain['closed']) is not bool or not isinstance(chain['types'], list)
                or not 1 <= len(chain['types']) <= MAX_SECTION_EDGES
                or any(not isinstance(kind, str) or kind not in kinds for kind in chain['types'])):
            raise ValueError('Invalid linked intersection topology.')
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
    for chain in link['section_topology']:
        count = len(chain['types'])
        edges = [edge for _, edge in geometry.edges[cursor:cursor + count]]
        for left, right in zip(edges, edges[1:]):
            if (left.position_at(1.) - right.position_at(0.)).length > END_TOLERANCE:
                raise ValueError('The saved intersection contains a disconnected seam.')
        closed = bool((edges[-1].position_at(1.) - edges[0].position_at(0.)).length <= END_TOLERANCE)
        if closed != chain['closed']:
            raise ValueError('The saved intersection does not match its linked curve identities.')
        cursor += count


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
    unavailable = set().union(*(getattr(parent, 'unresolved_section_curves', ()) for parent in parents))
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
