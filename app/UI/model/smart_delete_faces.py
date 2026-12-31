"""Prepare a single, selection-only Delete Face edit without changing the document."""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from math import isclose

from build123d import GeomType
from OCP.BRep import BRep_Tool

from UI.model.advanced_seam_domains import ADVANCED_SEAM_TYPES, HEAL_ADVANCED_PARTITIONS
from UI.model.delete_face_heal import DELETE_FACE_HEAL_KIND, delete_face_heal
from UI.model.face_edit_feature import face_target_scope, resolve_face_targets
from UI.model.feature_graph import Feature
from UI.model.fillet_feature_selection import surviving_operation_faces
from UI.model.fillet_junction import plan_rim_repair, rim_fillers
from UI.model.freeform_skin import SKINS, verify_skin
from UI.model.freeform_transition import verify_transition
from UI.model.geometry_references import GeometryReferenceBatch, GeometryReferenceUnavailable, make_reference
from UI.model.heal_face_partitions import HEAL_PARTITIONS, _area_covered, _same_domain, heal_face_partitions
from UI.model.heal_worker import encode
from UI.model.offset_face_chain import TangentFaceGraph
from UI.model.partial_edge_round import verify_partial_round
from UI.model.remove_edge_treatment import prepare_treatment_removal, verify_treatment
from UI.model.remove_modeled_thread import verify_thread_removal
from UI.model.remove_passage import verify_passage
from UI.model.remove_relief import verify_relief
from UI.model.remove_spline_blend import verify_spline_removal
from UI.model.repair_review import matches_repair, repair_review
from UI.model.split_face_review import same_patch_locus
from UI.model.thread_selection import restore_threads


class UnsupportedSelection(ValueError):
    """The selection is invalid or would remove a stock support."""


def _check_targets(graph, part, indices):
    """Check the boundary, independently of how the selected faces were built."""
    topology = TangentFaceGraph(part)
    picked = set(indices)
    if (not picked or len(indices) != len(picked) or any(type(i) is not int for i in picked)
            or not picked <= topology._owners.keys()):
        raise UnsupportedSelection()
    for owner in {topology._owners[i] for i in picked}:
        adjacent = topology._edges_of_body(owner)
        chosen = picked.intersection(topology._body_faces[owner])
        boundary = {j for i in chosen for j, _, _ in adjacent[i]} - chosen
        if not boundary:
            raise UnsupportedSelection()
        # A ring of selected faces can separate legitimate supports (e.g.
        # the end cap and wall of a turned part). Check their actual survival
        # on the healed solid instead of requiring a connected remainder.
        _protect_stock(graph, topology, adjacent, chosen)
    return topology


def _partition_pair(topology, index):
    """Absorb a split patch into its only continuation, preserving all other seams."""
    face = topology.faces[index]
    neighbors = set()
    for j, _, edge in topology._edges_of_body(topology._owners[index])[index]:
        other = topology.faces[j]
        if (face.geom_type == other.geom_type and edge.length > 1.e-7
                and _same_domain(face, other, edge, 1.e-7, advanced=True)):
            neighbors.add(j)
    if len(neighbors) == 1:
        # A rolling lip also has neighboring toroidal sectors on one
        # carrier. Those are individually removable cuts, not split stock.
        if face.geom_type == GeomType.TORUS and plan_rim_repair(
                topology.bodies[topology._owners[index]], (face,)) is not None:
            return None
        return tuple(sorted({index, *neighbors}))
    return None


def _protect_stock(graph, topology, adjacent, chosen):
    # A thin planar land left between chamfers can look like a third bevel.
    # Only consult feature ancestry for this ambiguity. A model imported or
    # built without an explicit chamfer/fillet step is equally editable.
    faces = topology.faces
    ambiguous = {}
    for i in chosen:
        if faces[i].geom_type != GeomType.PLANE:
            continue
        inclined = {j for j, _, edge in adjacent[i]
                    if edge.geom_type == GeomType.LINE and faces[j].geom_type == GeomType.PLANE
                    and 1.e-6 < abs(faces[i].normal_at().dot(faces[j].normal_at())) < 1. - 1.e-6}
        if len(inclined) >= 2:
            ambiguous[i] = inclined
    if not ambiguous:
        return
    # A repeated chamfer on a prism leaves alternating bevels and lands.
    # Use their shared edges and relative orientations, never world axes.
    for i, neighbors in ambiguous.items():
        face = faces[i]
        if len(neighbors) != 2 or neighbors <= chosen:
            continue
        a, b = (faces[j] for j in neighbors)
        if (min(a.area, b.area) <= face.area or not isclose(a.area, b.area, rel_tol=1.e-6)
                or (a.normal_at() + b.normal_at()).cross(face.normal_at()).length > 1.e-7):
            continue
        for j in neighbors:
            rail = next(edge for k, _, edge in adjacent[j] if k == i)
            for k, _, edge in adjacent[j]:
                other = faces[k]
                if (k != i and edge.geom_type == GeomType.LINE and other.geom_type == GeomType.PLANE
                        and edge.tangent_at(.5).cross(rail.tangent_at(.5)).length < 1.e-7
                        and abs(other.normal_at().dot(face.normal_at())) < 1.e-7
                        and face.area * (1. + 1.e-6) < other.area < a.area):
                    raise UnsupportedSelection()
    if graph is None:
        return
    for step in reversed(graph.features):
        if step.kind != 'chamfer' or step.id not in graph.results:
            continue
        result = graph.results[step.id]
        try:
            created = surviving_operation_faces(graph, step.id, result)
        except ValueError:
            continue
        previous = result.faces()
        bevels = {previous[i] for i in created}
        for i, neighbors in ambiguous.items():
            if faces[i] not in bevels and sum(faces[j] in bevels for j in neighbors) >= 2:
                raise UnsupportedSelection()


def _preserved(old, new, adjacent, *, boundary, allow_seam=False):
    if old.is_same(new):
        return True
    if not adjacent:
        # A periodic bore seam may split an edge on a distant planar support.
        # In this case prove equality of the complete surfaces in both directions.
        if (allow_seam and old.geom_type == new.geom_type == GeomType.PLANE
                and len(old.edges()) != len(new.edges())):
            return (old.normal_at().dot(new.normal_at()) > 1. - 1.e-9
                    and _area_covered(old, new, 1.e-7, advanced=True)
                    and _area_covered(new, old, 1.e-7, advanced=True))
        return same_patch_locus(old, new)
    # Healing may extend or trim a neighboring support. Require the entire
    # smaller patch to coincide with the other on the actual native surface.
    if old.geom_type != new.geom_type:
        return False
    if (old.geom_type in SKINS and old.outer_wire().is_same(new.outer_wire())
            and old.wrapped.Orientation() == new.wrapped.Orientation()
            and BRep_Tool.Surface_s(old.wrapped) == BRep_Tool.Surface_s(new.wrapped)):
        # Untrimming an opening reuses the underlying carrier and every
        # untouched boundary. Avoid intersecting two coincident splines.
        return {w for w in old.inner_wires() if not boundary.issuperset(w.edges())} == set(new.inner_wires())
    if old.geom_type == GeomType.PLANE:
        if old.normal_at().dot(new.normal_at()) < 1. - 1.e-9:
            return False
        if old.outer_wire().is_same(new.outer_wire()):
            # Directly restored planar stock: the original outer contour and
            # every unrelated hole must survive with the same native edges.
            loops = {w for w in old.inner_wires() if not boundary.issuperset(w.edges())}
            return loops == set(new.inner_wires())
    smaller, larger = (old, new) if old.area <= new.area else (new, old)
    return _area_covered(smaller, larger, 1.e-7, advanced=True)


def _native_key(face):
    # The worker round-trip changes every OCCT handle. Compare the complete
    # oriented B-rep, excluding transient display triangulations. Unequal
    # encodings still go through the geometric checks below.
    return encode(face.wrapped)


def _verify_survivors(kept, removed, result, allow_seam):
    if not kept or len(result) > len(kept):
        raise ValueError('Unexpected face count after healing.')
    unmatched = result - kept
    by_shape = defaultdict(list)
    for face in unmatched:
        by_shape[_native_key(face)].append(face)
    changed = []
    for old in kept - result:
        exact = by_shape.get(_native_key(old))
        if exact:
            unmatched.remove(exact.pop())
        else:
            changed.append(old)
    if not changed and not unmatched:
        return
    boundary = {edge for face in removed for edge in face.edges()}
    # Keep geometric fallbacks local even if native serialization normalizes
    # tiny coefficients on every face of a large imported part.
    by_kind = defaultdict(list)
    for face in unmatched:
        by_kind[face.geom_type].append(face)
    ranges = {}
    for kind, group in by_kind.items():
        if len(group) < 8:
            continue
        corners = [(tuple(f.bounding_box().min), f) for f in group]
        axis = max(range(3), key=lambda a: max(c[a] for c, _ in corners) - min(c[a] for c, _ in corners))
        corners.sort(key=lambda pair: pair[0][axis])
        ranges[kind] = axis, [c[axis] for c, _ in corners], [f for _, f in corners]
    # A slot can split one support into two coplanar faces. Healing that slot
    # can join them. Require full coverage of each original patch in a merge.
    merged = set()
    for old in changed:
        adjacent = not boundary.isdisjoint(old.edges())
        candidates = by_kind[old.geom_type]
        if not adjacent and old.geom_type in ranges:
            axis, starts, group = ranges[old.geom_type]
            box = old.bounding_box()
            x = tuple(box.min)[axis]
            tol = max(2.e-6, 1.e-9 * box.size.length)
            candidates = group[bisect_left(starts, x - tol):bisect_right(starts, x + tol)]
        match = next((f for f in candidates if f in unmatched and
                      _preserved(old, f, adjacent, boundary=boundary, allow_seam=allow_seam)), None)
        if match is not None:
            unmatched.remove(match)
            if adjacent and old.area < match.area:
                merged.add(match)
        elif not (adjacent and any(old.area < f.area and _preserved(old, f, True, boundary=boundary)
                                   for f in merged)):
            raise ValueError('Could not verify an unselected face.')
    if unmatched:
        raise ValueError('Unexpected new surface after healing.')


def _check_result(part, healed, indices):
    faces = tuple(part.faces())
    selected = {faces[i] for i in indices}
    for before, after in zip(part.solids(), healed.solids(), strict=True):
        original = set(before.faces())
        removed = original & selected
        if not removed:
            if not before.is_same(after):
                raise ValueError('Unselected body changed.')
            continue
        if matches_repair(before, removed, after):
            continue
        result = set(after.faces())
        if len(result) > len(original) and verify_partial_round(before, tuple(removed), after):
            continue
        plan = plan_rim_repair(before, removed)
        if plan and plan.fill_sectors:
            # Only the exact sector's two extensions and radial ends are new.
            for patch in rim_fillers(plan.targets)[0]:
                match = next((f for f in result if same_patch_locus(patch, f)), None)
                if match is None:
                    raise ValueError('Missing rim extension.')
                result.remove(match)
        elif plan:
            removed = set(plan.targets)
            for joint in plan.restored:
                original.difference_update(joint.rim)
                result.remove(joint.restored_rim(result))
        try:
            _verify_survivors(original - removed, removed, result, plan is not None)
        except ValueError:
            # A local repair can add a face (restored full-round support),
            # continue a drilled wall, or join two patches across a seam.
            # Require a proof for that exact set of native faces.
            picked = tuple(removed)
            if plan is None and any(f.geom_type == GeomType.BSPLINE for f in picked):
                stage = restore_threads(before, picked, mixed_only=True)
                if stage is not None:
                    smooth, rest, _ = stage
                    _check_result(smooth, after, rest)
                    continue
            if plan is not None or not any(check(before, picked, after) for check in (
                    verify_spline_removal, verify_transition, verify_skin, verify_treatment,
                    verify_relief, verify_thread_removal, verify_passage)):
                raise


def _healed_graph(graph, part, indices, **options):
    source_id = graph.latest_solid_id
    names = graph.body_names[source_id]
    lookup = GeometryReferenceBatch(part)
    refs = []
    for index in indices:
        try:
            ref = make_reference(source_id, part, 'face', index, names, body_frame=True, _lookup=lookup)
        except GeometryReferenceUnavailable:
            # The default 5% search radius can cover several identical holes
            # of an array. Require the exact chosen centre on subsequent replay.
            ref = make_reference(source_id, part, 'face', index, names, body_frame=True,
                                 tolerance=1.e-7, _lookup=lookup)
            ref['exact_center'] = True
        ref['track_survivors'] = False
        refs.append(ref)
    with face_target_scope(lookup):
        if resolve_face_targets(refs, part, source_id, names, pinned=True) != list(indices):
            raise ValueError('The selected faces could not be pinned.')
        step = Feature.create('Delete Face', DELETE_FACE_HEAL_KIND, {'target_faces': refs, **options}, source_id)
        candidate = graph.inserting(len(graph.features), [step])
    if (candidate.latest_solid_id != step.id or candidate.results.get(source_id) is not part
            or candidate.body_names[step.id] != names or candidate.blocked.keys() - graph.blocked.keys()):
        raise ValueError('Could not verify the face edit in the current history.')
    return candidate


def prepare_face_delete(graph, part, indices):
    """Return a checked candidate graph, or a healed solid for a legacy snapshot."""
    topology = _check_targets(graph, part, indices)
    if len(indices) == 1 and (pair := _partition_pair(topology, indices[0])):
        # A subdivision is not a cut. Use the existing volume-preserving
        # replay mode, never extrapolate the neighboring material here.
        advanced = topology.faces[indices[0]].geom_type in ADVANCED_SEAM_TYPES
        if graph is None:
            return heal_face_partitions(part, pair, advanced=advanced)
        options = {HEAL_PARTITIONS: True}
        if advanced:
            options[HEAL_ADVANCED_PARTITIONS] = True
        return _healed_graph(graph, part, pair, **options)
    restored = prepare_treatment_removal(graph, part, indices)
    if restored is not None:
        return restored
    with repair_review():
        if graph is None:
            candidate = delete_face_heal(part, indices)
            _check_result(part, candidate, indices)
        else:
            candidate = _healed_graph(graph, part, indices)
            _check_result(part, candidate.latest_solid, indices)
    return candidate
