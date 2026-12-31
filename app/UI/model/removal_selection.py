"""Resolve the smallest healable group from the original viewport selection."""
from collections import defaultdict

from build123d import GeomType

from UI.model.delete_face_heal import MAX_HEAL_FACES
from UI.model.fillet_feature_selection import surviving_operation_faces
from UI.model.freeform_skin import SKINS
from UI.model.freeform_transition import transition_targets
from UI.model.offset_face_chain import TangentFaceGraph
from UI.model.remove_spline_blend import spline_targets
from UI.model.thread_selection import picked_threads
from UI.model.transition_groups import transition_groups


def _region(start, neighbors, limit):
    seen = {start}
    stack = [start]
    while stack:
        for other in neighbors(stack.pop()):
            if other not in seen:
                seen.add(other)
                if len(seen) > limit:
                    return set()
                stack.append(other)
    return seen


def _enclosed_regions(faces, members, adjacent):
    """Cut the face graph at closed mouths, then join the enclosed portions.

    In a counterbore the annular shoulder has its own inner loop. It is
    itself inside the upper mouth, so it connects both bore diameters.
    A plate with an array of holes stays outside every such region.
    """
    seams = {}
    for i in members:
        for wire in faces[i].inner_wires():
            for edge in wire.edges():
                seams[edge] = i
    if not seams:
        return set()
    enclosed = set()
    free = set(members)
    while free:
        group = _region(next(iter(free)), lambda i: (j for j, _, edge in adjacent[i]
                                                    if edge not in seams), len(members))
        free.difference_update(group)
        if any(seams.get(edge) == j and j not in group for i in group for j, _, edge in adjacent[i]):
            enclosed.update(group)
    return enclosed


def _relief_boundaries(faces, enclosed, adjacent):
    """Keep the original island tops and independent drilling through a relief.

    An annular floor and its inner wall are inside the same outer mouth.
    A disk at the original stock level is a support, not part of the cut.
    """
    barriers = set()
    for i in enclosed:
        cap = faces[i]
        if cap.geom_type != GeomType.PLANE or not (holes := cap.inner_wires()):
            continue
        neighbors = {e: j for j, _, e in adjacent[i]}
        outer = set(cap.outer_wire().edges())
        walls = {neighbors[e] for e in outer if e in neighbors}
        supports = {k for j in walls for k, _, _ in adjacent[j] if k not in enclosed}
        if len(supports) != 1:
            continue
        support = faces[next(iter(supports))]
        normal = cap.normal_at()
        if support.geom_type != GeomType.PLANE or normal.dot(support.normal_at()) < 1. - 1.e-8:
            continue
        offset = (support.center() - cap.center()).dot(normal)
        if abs(offset) < 1.e-7:
            continue
        for hole in holes:
            edges = set(hole.edges())
            sides = {neighbors[e] for e in edges if e in neighbors}
            ends = [(k, e) for j in sides for k, _, e in adjacent[j] if k != i and k not in sides]
            if not ends or len({k for k, _ in ends}) != 1:
                continue
            end = faces[ends[0][0]]
            if end.geom_type != GeomType.PLANE:
                continue
            if (abs((end.center() - support.center()).dot(normal)) < 1.e-7
                    and end.normal_at().dot(normal) > 1. - 1.e-8
                    and set(end.outer_wire().edges()) == {e for _, e in ends}):
                barriers.update(e for _, e in ends)
            elif len(edges) == 1 and len(sides) == 1:
                rim = next(iter(edges))
                wall = faces[next(iter(sides))]
                if rim.geom_type != GeomType.CIRCLE or wall.geom_type != GeomType.CYLINDER:
                    continue
                # The smaller coaxial bore below an annular shoulder belongs
                # to a counterbore. An offset drill or one through a boss does not.
                base = next(iter(outer))
                if (offset > 0 and len(outer) == 1 and base.geom_type == GeomType.CIRCLE
                        and (base.arc_center - rim.arc_center).length < 1.e-7):
                    continue
                barriers.add(rim)
    return barriers


def _turned_recess(faces, adjacent, seed):
    """Find a square groove cut into a shaft or bore, including either shoulder."""
    if faces[seed].geom_type == GeomType.CYLINDER:
        candidates = [seed]
    elif faces[seed].geom_type == GeomType.PLANE and len(adjacent[seed]) == 2:
        candidates = [j for j, _, _ in adjacent[seed] if faces[j].geom_type == GeomType.CYLINDER]
    else:
        return set()
    for floor in candidates:
        if len(adjacent[floor]) != 2:
            continue
        lips = []
        for i, _, rim in adjacent[floor]:
            if (faces[i].geom_type != GeomType.PLANE or len(adjacent[i]) != 2
                    or rim.geom_type != GeomType.CIRCLE or not rim.is_closed):
                break
            other = [(j, e) for j, _, e in adjacent[i] if j != floor]
            if len(other) != 1:
                break
            j, e = other[0]
            if (faces[j].geom_type != GeomType.CYLINDER or e.geom_type != GeomType.CIRCLE
                    or not e.is_closed or (e.arc_center - rim.arc_center).length > 1.e-7):
                break
            lips.append((i, j, e))
        if len(lips) == 2:
            (a, left, x), (b, right, y) = lips
            axis = y.arc_center - x.arc_center
            # Shoulders of a raised collar face outwards instead.
            if (left != right and abs(x.radius - y.radius) < 1.e-7
                    and faces[a].normal_at().dot(axis) > 1.e-7
                    and faces[b].normal_at().dot(axis) < -1.e-7):
                return {a, floor, b}
    return set()


def _open_cut(faces, adjacent, seed):
    """Follow re-entrant edges of open slots that do not have a closed rim."""
    def concave(i):
        face = faces[i]
        # The orientation of the edge in this face is significant. The
        # adjacency graph retains just one of the two opposite orientations.
        local = {edge: edge for edge in face.edges()}
        for j, _, shared in adjacent[i]:
            edge = local[shared]
            if edge.length < 1.e-7:
                continue
            point = edge.position_at(.5)
            cross = face.normal_at(point).cross(faces[j].normal_at(point))
            if cross.dot(edge.tangent_at(.5)) < -1.e-6:
                yield j

    region = _region(seed, concave, MAX_HEAL_FACES)
    if len(region) < 2:
        return set()
    # A rib or gusset interrupts the common edge of two support planes.
    # The faces of each individual web form an island after removing the
    # two supports from the adjacency graph. Keep other webs separate.
    for i in region:
        if faces[i].geom_type != GeomType.PLANE:
            continue
        contacts = defaultdict(int)
        for j, _, edge in adjacent[i]:
            if j in region and i < j and edge.geom_type == GeomType.LINE:
                contacts[j] += 1
        for j, count in contacts.items():
            if count < 2 or faces[j].geom_type != GeomType.PLANE or j not in concave(i):
                continue
            supports = {i, j}
            if seed in supports:
                return set()
            web = _region(seed, lambda f: (k for k, _, _ in adjacent[f]
                                           if k in region and k not in supports), MAX_HEAL_FACES)
            if (web and {k for f in web for k, _, _ in adjacent[f]} - web == supports
                    and all(not (set(concave(f)) & web) for f in web)):
                return web
    # A rib also has re-entrant edges at its base. In that case the support
    # plane is on the outside of the rib and must never be collected.
    if any(faces[i].inner_wires() for i in region):
        return set()
    return region


def _created_region(graph, part, seed, adjacent, faces, *, automatic):
    """Limit a history hint to a single connected instance of an operation."""
    if graph is None:
        return set()
    for step in reversed(graph.features):
        if step.kind not in ('extrude', 'revolve', 'sweep', 'loft', 'hole', 'combine', 'fillet', 'chamfer'):
            continue
        if automatic and step.kind in ('fillet', 'chamfer'):
            # Touching bevels can be authored together but are separate picks.
            continue
        shape = graph.results.get(step.id)
        if shape is None or step.suppressed or faces[seed] not in shape.faces():
            continue
        parent = graph.results.get(step.parameters.get('base_id') or step.input_id)
        if parent is None or not hasattr(parent, 'solids') or not parent.solids() or faces[seed] in parent.faces():
            continue
        try:
            formed = set(surviving_operation_faces(graph, step.id, part))
        except ValueError:
            return set()
        if seed in formed:
            return _region(seed, lambda i: (j for j, _, _ in adjacent[i] if j in formed), MAX_HEAL_FACES)
    return set()


def _spline_group(body, faces, picks):
    """Only add a corner and arms whose trims cannot survive independently."""
    if not picks:
        return ()
    selected = tuple(faces[i] for i in sorted(picks))
    targets = set()
    if len(picks) <= 4 and all(f.geom_type in (GeomType.CYLINDER, GeomType.BSPLINE) for f in selected):
        targets.update(spline_targets(body, selected))
    if not targets:
        targets.update(transition_targets(body, selected))
    if not targets:
        for group in transition_groups(body, selected):
            targets.update(group)
    if not targets or not targets.issuperset(selected):
        return ()
    return tuple(i for i, face in enumerate(faces) if face in targets)


def _freeform_opening(topology, owner, picks):
    """Recognize a complete simple pocket before attempting to extend its floor.

    Never cross a shoulder or a nested opening, and leave edge treatments
    available individually. A complete loop on an existing spline can simply
    be untrimmed. Trying to extrapolate one of its trims in isolation is slow.
    """
    faces = topology.faces
    members = topology._body_faces[owner]
    if not picks or not any(faces[i].geom_type in SKINS for i in members):
        return ()
    adjacent = topology._edges_of_body(owner)
    enclosed = _enclosed_regions(faces, members, adjacent)
    if not picks <= enclosed:
        return ()
    group = _region(min(picks), lambda i: (j for j, _, _ in adjacent[i] if j in enclosed), MAX_HEAL_FACES)
    if not picks < group or any(faces[i].inner_wires() or faces[i].geom_type in
                                (GeomType.CONE, GeomType.TORUS) for i in group):
        return ()
    rims = defaultdict(set)
    for i in group:
        for j, _, edge in adjacent[i]:
            if j not in group:
                rims[j].add(edge)
    if (not 1 <= len(rims) <= 2 or not any(faces[i].geom_type in SKINS for i in group | rims.keys())
            or any(faces[j].geom_type not in SKINS and faces[j].geom_type != GeomType.PLANE for j in rims)):
        return ()
    if all(any(set(w.edges()) == edges for w in faces[j].inner_wires()) for j, edges in rims.items()):
        return tuple(sorted(group))
    return ()


def feature_face_group(graph, part, indices, *, automatic=False):
    """Return a connected superset in global face IDs, or the original picks.

    Keep the search on the same solid and away from unrelated pattern copies.
    Returned IDs are transient. The edit stores pinned face references.
    """
    seeds = tuple(sorted(set(indices)))
    if not seeds or len(seeds) > MAX_HEAL_FACES:
        raise ValueError('Select faces of a solid first.')
    topology = TangentFaceGraph(part)
    by_body = defaultdict(set)
    for index in seeds:
        if type(index) is not int or index not in topology._owners:
            raise ValueError('Select faces of a solid first.')
        by_body[topology._owners[index]].add(index)
    proposed = set(picked_threads(part, topology.faces, seeds))
    for body, picks in by_body.items():
        picks.difference_update(proposed)
        if not picks:
            continue
        if any(f.geom_type in SKINS or f.geom_type in (GeomType.EXTRUSION, GeomType.REVOLUTION)
               for f in topology.faces):
            group = _spline_group(topology.bodies[body], topology.faces, picks)
            if group:
                proposed.update(group)
                continue
        members = topology._body_faces[body]
        adjacent = topology._edges_of_body(body)
        faces = topology.faces
        enclosed = _enclosed_regions(faces, members, adjacent)
        barriers = _relief_boundaries(faces, enclosed, adjacent)
        local = set()
        for seed in sorted(picks):
            if seed in local:
                continue
            groove = _turned_recess(faces, adjacent, seed)
            if groove:
                local.update(groove)
                continue
            if seed in enclosed:
                group = _region(seed, lambda i: (j for j, _, e in adjacent[i]
                                                if j in enclosed and e not in barriers),
                                MAX_HEAL_FACES)
                if not group:
                    return seeds
            else:
                group = _created_region(graph, part, seed, adjacent, faces, automatic=automatic)
                if len(group) < 2 and faces[seed].geom_type in (GeomType.PLANE, GeomType.CYLINDER):
                    group = _open_cut(faces, adjacent, seed)
            local.update(group or {seed})
        if len(local) >= len(members):
            return seeds
        proposed.update(local)
    return tuple(sorted(proposed)) if len(proposed) <= MAX_HEAL_FACES else seeds


def removal_choices(graph, part, indices, *, whole=False):
    """Yield candidates lazily. Exact face operations stay exact on replay.

    A physical thread is a single detail. Trying an individual thread face
    as a generic cavity could plug the bore or extrapolate a swept surface.
    """
    if whole:
        yield feature_face_group(graph, part, indices)
        return
    faces = tuple(part.faces())
    thread = picked_threads(part, faces, indices)
    first = tuple(sorted(set(indices).union(thread)))
    if len(first) > MAX_HEAL_FACES:
        return
    remaining = set(indices).difference(thread)
    if remaining and any(f.geom_type in SKINS or f.geom_type in (GeomType.EXTRUSION, GeomType.REVOLUTION)
                         for f in faces):
        topology = TangentFaceGraph(part)
        expanded = set(thread)
        for owner in {topology._owners[i] for i in remaining}:
            picks = remaining.intersection(topology._body_faces[owner])
            group = (_spline_group(topology.bodies[owner], faces, picks)
                     or _freeform_opening(topology, owner, picks))
            if not group:
                break
            expanded.update(group)
        else:
            if len(expanded) <= MAX_HEAL_FACES:
                yield tuple(sorted(expanded))
            return
    yield first
    if thread and first == thread:
        return
    related = feature_face_group(graph, part, indices, automatic=True)
    if related != first:
        yield related
