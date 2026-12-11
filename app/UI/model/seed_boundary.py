"""Exact bounded face regions on one solid's BRep, independent of tessellation."""
from collections import defaultdict, deque


def flood_faces(seed, face_edges, boundary_edges):
    """Return the seed side of an exact complete, non-leaking cut in one shell."""
    if seed not in face_edges or not boundary_edges:
        raise ValueError('Select one solid face and Ctrl-click its boundary edges.')
    incidence = defaultdict(list)
    for face, edges in face_edges.items():
        for edge in edges:
            incidence[edge].append(face)
    if any(edge not in incidence or len(incidence[edge]) != 2 for edge in boundary_edges):
        raise ValueError('Each boundary edge must join two faces of the seed body.')
    if any(len(faces) > 2 for faces in incidence.values()):
        raise ValueError('The seed body has non-manifold face adjacency.')

    reached, queue = {seed}, deque([seed])
    while queue:
        face = queue.popleft()
        for edge in face_edges[face] - boundary_edges:
            for adjacent in incidence[edge]:
                if adjacent not in reached:
                    reached.add(adjacent)
                    queue.append(adjacent)
    # Every explicitly picked edge must separate the seed region from its
    # complement. Leaks reconnect both sides; unrelated loops/edges touch
    # neither side. Both are unsafe to silently accept.
    if any(sum(face in reached for face in incidence[edge]) != 1 for edge in boundary_edges):
        raise ValueError('The boundary is open, leaks, or includes edges outside the seed region.')
    return reached


def solid_region(manager, seed, boundary_edges, visible_faces):
    topology = manager._cached_solid_topology()
    if topology is None or not 0 <= seed < len(topology[1]) or int(topology[1][seed]) < 0:
        raise ValueError('The seed must belong to exactly one solid body.')
    owner = int(topology[1][seed])
    if seed not in visible_faces:
        raise ValueError('The seed face and its enclosed region must be visible.')
    manager._cache_body_topology()
    # Build incidence from canonical native edge identity. Do not use
    # coordinate proximity, triangle edges or an all-body adjacency search.
    face_edges = {}
    for face_id in topology[2][owner]:
        exact = manager._body_faces[face_id].edges()
        if any(edge not in manager._edge_ids for edge in exact):
            raise ValueError('Some edges of the seed body have no unique selection identity.')
        face_edges[face_id] = {manager._edge_ids[edge] for edge in exact}
    faces = flood_faces(seed, face_edges, set(boundary_edges))
    if any(int(topology[1][face]) != owner for face in faces):
        raise ValueError('The enclosed region contains faces shared by more than one body.')
    if not faces <= visible_faces:
        raise ValueError('The seed face and its enclosed region must be visible.')
    return faces
