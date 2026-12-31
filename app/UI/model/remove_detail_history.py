"""Remove one identifiable spline detail and replay its dependents on isolated stock."""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from dataclasses import replace
from math import isclose
from typing import TYPE_CHECKING

from build123d import Face, GeomType as G
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.Standard import Standard_Failure
from OCP.TopoDS import TopoDS

from UI.model.advanced_seam_domains import _native_same_spline
from UI.model.expressions import evaluate_expression
from UI.model.fillet_feature_selection import surviving_operation_faces
from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.heal_face_partitions import _area_covered
from UI.model.heal_worker import encode
from UI.model.replace_spline_cap import SPLINE_CAP_REPLACEMENT
from UI.model.solid_topology import has_closed_edges
from UI.model.split_face_review import same_patch_locus, same_seam_locus

if TYPE_CHECKING:
    from UI.model.feature_graph import FeatureGraph


_FAILURES = (ValueError, KeyError, IndexError, TypeError, RuntimeError, Standard_Failure)
_SPLINES = (G.BSPLINE, G.BEZIER)
_PROFILE_DETAILS = ('loft', 'sweep', 'extrude', 'revolve')


def _stock_id(step):
    # A sketch may drive the tool. Suppression must restore the stock instead.
    return step.parameters.get('base_id', step.input_id)


def _moved_faces(patches, shape):
    """Rigid Move retains native TShapes. Repeated instances are ambiguous."""
    faces = shape.faces()
    result = set()
    for patch in patches:
        match, = (f for f in faces if f.wrapped.IsPartner(patch.wrapped))
        result.add(match)
    if len(result) != len(patches):
        raise ValueError('Ambiguous moved faces.')
    return result


def _ancestor(face, parents):
    """Find the unique earlier patch covering the complete trimmed pick."""
    if not parents:
        return None
    if face in parents:
        return face
    kind = face.geom_type
    support = BRep_Tool.Surface_s(face.wrapped)
    matches = []
    for parent in parents:
        if parent.geom_type != kind:
            continue
        if kind in _SPLINES:
            # A split normally retains the Geom_Surface but replaces the
            # TopoDS_Face. A copied solid can also replace the support handle.
            if (face.wrapped.Orientation() != parent.wrapped.Orientation()
                    or support != BRep_Tool.Surface_s(parent.wrapped)
                    and not _native_same_spline(face, parent, 1.e-7)):
                continue
        elif kind == G.PLANE:
            normal = face.normal_at()
            if (normal.dot(parent.normal_at()) < 1. - 1.e-9
                    or abs((face.center() - parent.center()).dot(normal)) > 1.e-7):
                continue
        elif kind == G.CYLINDER:
            axis, other = face.axis_of_rotation, parent.axis_of_rotation
            if (abs(face.radius - parent.radius) > 1.e-7 or axis.direction.cross(other.direction).length > 1.e-9
                    or (axis.position - other.position).cross(axis.direction).length > 1.e-7):
                continue
        if _area_covered(face, parent, 1.e-7, advanced=True):
            matches.append(parent)
    if len(matches) > 1:
        raise ValueError('Ambiguous patch ancestry.')
    return matches[0] if matches else None


def _generator(graph, features, picks):
    """Walk the evaluated stock chain. Never jump across a missing generation."""
    current = graph.latest_solid_id
    for position in range(len(features) - 1, -1, -1):
        step = features[position]
        if not graph.body_names.get(step.id):
            continue
        parent = _stock_id(step)
        if step.id != current or not graph.body_names.get(parent):
            return None
        if step.kind == 'move' and not step.parameters.get('copy'):
            picks, current = _moved_faces(picks, graph.results[parent]), parent
            continue
        previous = set(graph.results[parent].faces())
        if step.kind == 'thread' and picks.isdisjoint(previous) and any(f.geom_type != G.BSPLINE for f in picks):
            # The crest itself is on the old cylindrical stock. Require
            # its full helical neighbors at this point in the history.
            from UI.model.remove_modeled_thread import thread_targets

            shape = graph.results[step.id]
            faces = list(shape.faces())
            ids = thread_targets(graph, shape, tuple(faces.index(f) for f in picks))
            if ids:
                picks = {faces[i] for i in ids if faces[i].geom_type == G.BSPLINE}
        inherited = picks & previous
        mapped = {_ancestor(f, previous) for f in picks - inherited}
        # A coincident import may cover an existing patch exactly. If that
        # earlier patch still exists, this pick cannot be its trimmed child.
        if mapped and not mapped.isdisjoint(graph.results[current].faces()):
            return None
        mapped.update(inherited)
        if None in mapped:
            if len(mapped) != 1 or any(f.geom_type == G.PLANE for f in picks):
                return None
            if step.kind in ('fillet', 'thread'):
                return position, step, picks
            if (all(f.geom_type in _SPLINES for f in picks) and (
                    step.kind == 'replace_face' and step.parameters.get(SPLINE_CAP_REPLACEMENT)
                    or step.kind in _PROFILE_DETAILS and step.parameters.get('operation') in ('join', 'cut'))):
                return position, step, picks
            return None
        picks, current = mapped, parent
    return None


def _components(items, boundary):
    """Partition by shared native edges (or shared vertices for input edges)."""
    neighbors = defaultdict(set)
    remaining = set(items)
    for item in remaining:
        for key in boundary(item):
            neighbors[key].add(item)
    while remaining:
        stack = [remaining.pop()]
        group = set(stack)
        while stack:
            for key in boundary(stack.pop()):
                found = neighbors.pop(key, set()) & remaining
                remaining.difference_update(found)
                group.update(found)
                stack.extend(found)
        yield group


def _generated(graph, step):
    result = graph.results[step.id]
    faces = result.faces()
    if step.kind in ('fillet', *_PROFILE_DETAILS):
        return {faces[i] for i in surviving_operation_faces(graph, step.id, result)}
    kinds = (G.BSPLINE,) if step.kind == 'thread' else _SPLINES
    old = {f for f in graph.results[step.input_id].faces() if f.geom_type in kinds}
    return {f for f in faces if f.geom_type in kinds and _ancestor(f, old) is None}


def _fillet_edits(graph, step, region, count):
    args = step.parameters
    if 'curvature_fillet' in args or 'asymmetric_fillet' in args:
        if count == 1:
            yield replace(step, suppressed=True)
        return
    if 'edge_groups' not in args and 'edges' not in args:
        return
    groups = args.get('edge_groups', [args])
    source = graph.results[step.input_id]
    edges = source.edges()
    selected = {}
    for i, group in enumerate(groups):
        for j, ref in enumerate(group['edges']):
            index = resolve_reference(ref, source, step.input_id, body_names=graph.body_names[step.input_id])
            if edges[index] in selected:
                return
            selected[edges[index]] = (i, j)
    # One corner can use three different radius sets, and a single set can
    # contain multiple unrelated edges. Neither a set nor a radius is a pick.
    runs = list(_components(selected, lambda edge: edge.vertices()))
    if len(runs) != count:
        return
    owners = defaultdict(set)
    for i, face in graph.fillet_patch_groups.get(step.id, ()):
        if face in region:
            owners[face].add(i)
    if any(len(ids) != 1 for ids in owners.values()):
        return
    required = set().union(*owners.values())
    for run in runs:
        remove = {selected[edge] for edge in run}
        if not required <= {i for i, _ in remove}:
            continue
        kept = []
        for i, group in enumerate(groups):
            refs = [ref for j, ref in enumerate(group['edges']) if (i, j) not in remove]
            if refs:
                kept.append(dict(group, edges=refs))
        if not kept:
            yield replace(step, suppressed=True)
        elif 'edge_groups' in args:
            yield replace(step, parameters=dict(args, edge_groups=kept))
        else:
            yield replace(step, parameters=kept[0])


def _thread_edits(graph, step, region, count):
    from UI.model.operation_geometry import resolve_operation_geometry
    from UI.model.transforms import body_index_for_face

    args = step.parameters
    rows = args['faces']
    if len(rows) != count or not args.get('modeled', True):
        return
    if len(rows) == 1:
        yield replace(step, suppressed=True)
        return
    source = graph.results[step.input_id]
    owner, = (i for i, body in enumerate(graph.results[step.id].solids()) if region <= set(body.faces()))
    rails = {edge for f in region for edge in f.edges()}
    crests = [f.axis_of_rotation for f in graph.results[step.id].faces().filter_by(G.CYLINDER)
              if not rails.isdisjoint(f.edges())]
    for i, row in enumerate(rows):
        index, wall = resolve_operation_geometry(row, source, step.input_id, graph.body_names[step.input_id])
        axis = wall.axis_of_rotation
        if body_index_for_face(source, index) != owner or any(
                axis.direction.cross(c.direction).length > 1.e-8
                or (axis.position - c.position).cross(axis.direction).length > 1.e-6 for c in crests):
            continue
        yield replace(step, parameters=dict(args, faces=rows[:i] + rows[i+1:]))


def _witness(face):
    # Computing bounds and intersections can invalidate OCCT's Checked
    # flag on a displayed or undone face, even with non-destructive BOPs.
    # Only the fallback geometric comparison needs a private witness.
    return Face(TopoDS.Face_s(BRepBuilderAPI_Copy(face.wrapped, True, False).Shape()))


def _preserved(before, after):
    """Require one-to-one native patch matches, including equal-radius siblings."""
    original, remaining = set(before), set(after)
    if original <= remaining:
        return True
    missing = original - remaining
    remaining.difference_update(original)
    by_shape = defaultdict(set)
    for face in remaining:
        by_shape[encode(face.wrapped)].add(face)
    for face in missing:
        matches = by_shape[encode(face.wrapped)] & remaining
        if not matches:
            witness = _witness(face)
            matches = {f for f in remaining if f.geom_type == face.geom_type and same_patch_locus(witness, f)}
        if len(matches) != 1:
            return False
        remaining.difference_update(matches)
    return True


def _same_entity(kind, old, new):
    if old.is_same(new):
        return True
    if kind == 'face':
        if old.geom_type == new.geom_type == G.PLANE and old.normal_at().dot(new.normal_at()) < 1. - 1.e-9:
            return False
        return same_patch_locus(_witness(old), new)
    if kind == 'edge':
        return same_seam_locus([old], [new])
    return (old.center() - new.center()).length <= 1.e-7


def _drill_position(graph, item, face):
    from UI.model.surface_operations import hole_face_frame

    center, _, u, v = hole_face_frame(face)
    for axis, key in ((u, 'offset_u'), (v, 'offset_v')):
        value = item.parameters.get(key, 0.)
        if isinstance(value, str):
            value = evaluate_expression(value, graph.values_for(item.id))
        center = center + axis * value
    return center


def _rebind(item, graph, prefix, changed, source_id, step):
    """Recreate affected references only after their own inputs have replayed."""
    from UI.model.feature_graph import geometry_references
    from UI.model.surface_operations import hole_face_offsets
    from UI.model.timeline_fillet import _entity, _ENTITIES

    args = item.parameters
    for ref in geometry_references(args):
        key, kind = ref['feature_id'], ref['kind']
        if key not in changed:
            continue
        old = _entity(graph, ref)
        target = source_id if key == step.id else key
        shape, names = prefix.results[target], prefix.body_names[target]
        entities = getattr(shape, _ENTITIES[kind])()
        scope = None
        if 'body_id' in ref:
            owner, = (i for i, name in enumerate(names) if name == ref['body_id'])
            scope = set(getattr(shape.solids()[owner], _ENTITIES[kind])())
        choices = [(i, f) for i, f in enumerate(entities) if scope is None or f in scope]
        matches = [i for i, f in choices if _same_entity(kind, old, f)]
        if not matches and item.kind == 'hole' and ref is args.get('face') and not (
                args.get('centers') or args.get('position_references')):
            # A clipped end cap has a different center. Keep the actual drill
            # location even when one or more solid operations intervene.
            point = _drill_position(graph, item, old)
            index, = (i for i, f in choices if f.geom_type == G.PLANE
                      and f.normal_at().dot(old.normal_at()) > 1. - 1.e-9 and f.is_inside(tuple(point)))
            for name, value in zip(('offset_u', 'offset_v'), hole_face_offsets(entities[index], point)):
                previous = args.get(name, 0.)
                if isinstance(previous, str):
                    delta = value - evaluate_expression(previous, graph.values_for(item.id))
                    if abs(delta) > 1.e-10:
                        args[name] = f'({previous}) + ({delta!r})'
                else:
                    args[name] = value
        else:
            index, = matches
        updated = make_reference(target, shape, kind, index, names if scope is not None else None,
                                 body_frame=ref.get('body_frame', False))
        if 'body_id' in ref and updated.get('body_id') != ref['body_id']:
            raise ValueError('The referenced body changed.')
        for flag in ('track_survivors', 'exact_center'):
            if flag in ref:
                updated[flag] = ref[flag]
        ref.clear()
        ref.update(updated)


def _replay(graph, step, edit, suffix, retained):
    from UI.model.feature_graph import FeatureGraph, feature_dependencies, geometry_references
    from UI.model.history_replay import _redirect

    prefix = graph.before(step.id)
    if not edit.suppressed or suffix:
        # A Boolean may attach p-curves even to shared stock edges. Never
        # feed the open graph's native handles into a speculative rebuild.
        prefix = FeatureGraph.from_data(prefix.to_data())
    prefix = prefix.inserting(len(prefix.features), [edit])
    source_id = _stock_id(step) if edit.suppressed else step.id
    if not edit.suppressed:
        generated = _generated(prefix, edit)
        if len(generated) != len(retained) or not _preserved(retained, generated):
            return None
    elif retained:
        return None
    changed = {step.id}
    pending = []
    pending_ids = set()
    for item in deepcopy(suffix):
        # Flush a batch only when a reference needs its rebuilt geometry.
        if pending_ids and any(ref['feature_id'] in pending_ids for ref in geometry_references(item.parameters)):
            prefix = prefix.inserting(len(prefix.features), pending)
            pending.clear()
            pending_ids.clear()
        _rebind(item, graph, prefix, changed, source_id, step)
        if edit.suppressed and step.id in feature_dependencies(item):
            item = _redirect(item, step.id, source_id)
            if step.id in feature_dependencies(item):
                return None
        pending.append(item)
        if graph.body_names.get(item.id):
            changed.add(item.id)
            pending_ids.add(item.id)
    return prefix.inserting(len(prefix.features), pending) if pending else prefix


def _volume(body):
    # Default quadrature on a clipped helix can change with the addition
    # of a distant pilot, even when its flanks survive by native identity.
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    props = GProp_GProps()
    if BRepGProp.VolumeProperties_s(body.wrapped, props, 1.e-8) > 1.e-6:
        raise ValueError('Uncertain solid volume.')
    return props.Mass()


def _names_preserved(old, new):
    # Older multi-body fillets may have anonymous slots. A partial edit
    # can recover the original names. Verify each slot geometrically below.
    return len(old) == len(new) and all(a is None or a == b for a, b in zip(old, new))


def _references_preserved(graph, candidate, step, suffix):
    """Rebuild can resolve a removed vertex to a nearby one within tolerance."""
    from UI.model.feature_graph import geometry_references
    from UI.model.timeline_fillet import _entity

    updated = candidate.features[-len(suffix):]
    changed = {step.id}
    for old, new in zip(suffix, updated, strict=True):
        if old.id not in graph.results:
            continue
        if graph.reviewed_touched.get(old.id) != candidate.reviewed_touched.get(old.id):
            return False
        if old.kind == 'datum_point':
            if (graph.results[old.id] - candidate.results[new.id]).length > 1.e-7:
                return False
        elif old.kind in ('datum_axis', 'datum_plane'):
            frame = ('position', 'direction') if old.kind == 'datum_axis' else ('origin', 'x_dir', 'z_dir')
            if any((getattr(graph.results[old.id], k) - getattr(candidate.results[new.id], k)).length > 1.e-7
                   for k in frame):
                return False
        refs = geometry_references(old.parameters)
        replacements = geometry_references(new.parameters)
        for ref, replacement in zip(refs, replacements, strict=True):
            if ref['feature_id'] == replacement['feature_id'] and ref['feature_id'] not in changed:
                continue
            before, after = _entity(graph, ref), _entity(candidate, replacement)
            if old.kind == 'hole' and ref is old.parameters.get('face') and not (
                    old.parameters.get('centers') or old.parameters.get('position_references')):
                delta = _drill_position(graph, old, before) - _drill_position(candidate, new, after)
                if max(abs(delta)) > 1.e-7 or before.normal_at().dot(after.normal_at()) < 1. - 1.e-9:
                    return False
            elif not _same_entity(ref['kind'], before, after):
                return False
        changed.add(old.id)
    return True


def _descendants(region, shape):
    """Track all fragments across a split, including those on the other side."""
    faces = set(shape.faces())
    if region <= faces:
        return region
    missing = region - faces
    kinds = {f.geom_type for f in missing}
    supports = {BRep_Tool.Surface_s(f.wrapped) for f in missing}
    result = region & faces
    for face in faces - region:
        if face.geom_type not in kinds:
            continue
        # A shared native carrier suffices for collecting sibling fragments.
        # The selected piece has already passed the stricter area test.
        if BRep_Tool.Surface_s(face.wrapped) in supports or _ancestor(face, missing) is not None:
            result.add(face)
    return result


def _verified(graph, candidate, step, edit, suffix, region, selected):
    source_id = _stock_id(step) if edit.suppressed else step.id
    expected = source_id if graph.latest_solid_id == step.id else graph.latest_solid_id
    blocked = dict(graph.blocked)
    if edit.suppressed:
        blocked[step.id] = 'Suppressed'
    if (candidate.latest_solid_id != expected or candidate.blocked != blocked
            or candidate.replay_errors != graph.replay_errors or candidate.link_issues != graph.link_issues
            or candidate.results.keys() != graph.results.keys() - ({step.id} if edit.suppressed else set())):
        return False
    delta = None
    for item in (step, *suffix):
        key = source_id if item.id == step.id else item.id
        names = graph.body_names.get(item.id, ())
        if not _names_preserved(names, candidate.body_names.get(key, ())):
            return False
        if not names:
            continue
        before, after = graph.results[item.id], candidate.results[key]
        if len(before.solids()) != len(names) or len(after.solids()) != len(names):
            return False
        moving = item.kind == 'move' and not item.parameters.get('copy')
        fragments = _moved_faces(region, before) if moving else _descendants(region, before)
        if not fragments:
            return False
        trimmed = not moving and fragments != region
        region = fragments
        change = 0.
        for i, (old, new) in enumerate(zip(before.solids(), after.solids(), strict=True)):
            local = region.intersection(old.faces())
            if not local:
                if not old.is_same(new) and (len(old.faces()) != len(new.faces())
                                             or not _preserved(old.faces(), new.faces())):
                    return False
                continue
            if not new.is_valid or not has_closed_edges(new):
                return False
            if moving:
                parent = source_id if item.input_id == step.id else item.input_id
                original = graph.results[item.input_id].solids()[i]
                rebuilt = candidate.results[parent].solids()[i]
                if old.location * original.location.inverse() != new.location * rebuilt.location.inverse():
                    return False
            difference = _volume(new) - _volume(old) if suffix else new.volume - old.volume
            if delta is not None and difference * delta <= 0.:
                return False
            change += difference
            # A successful rebuild can still silently move a later hole or
            # round. Only the picked region and its immediate trims may change.
            edges = {edge for f in local for edge in f.edges()}
            untouched = [f for f in old.faces() if f not in local and edges.isdisjoint(f.edges())]
            if not _preserved(untouched, new.faces()):
                return False
        if abs(change) < 1.e-9 or step.kind == 'thread' and change <= 0.:
            return False
        # A later cutter can consume part of the detail. A partition can
        # only redistribute it. With intact faces keep the strict delta test.
        partition = item.kind in ('split_body', 'split_face')
        # Each half has independently approximated section curves on a
        # freeform surface. Their integrals need not sum to the last micron.
        tolerance = 1.e-5 if trimmed and partition else 1.e-6
        if delta is not None and not isclose(delta, change, rel_tol=tolerance, abs_tol=1.e-7):
            if not trimmed or partition or abs(change) > abs(delta):
                return False
        delta = change
    if not all(face in region for face in selected if face.geom_type in _SPLINES):
        return False
    return delta is not None and (not suffix or _references_preserved(graph, candidate, step, suffix))


def prepare_detail_removal(graph, part, indices) -> FeatureGraph | None:
    """Return a verified replacement graph for a single connected detail."""
    if graph is None or part is None or graph.latest_solid is not part:
        return None
    try:
        faces = part.faces()
        ids = tuple(indices)
        if (not ids or any(type(i) is not int or not 0 <= i < len(faces) for i in ids)
                or len(set(ids)) != len(ids)):
            return None
        selected = {faces[i] for i in ids}
        features = graph.features
        if not any(f.kind in ('thread', 'fillet', 'replace_face', *_PROFILE_DETAILS) and f.id in graph.results
                   for f in features):
            return None
        owner = _generator(graph, features, selected)
        if owner is None:
            return None
        position, step, picks = owner
        stock = _stock_id(step)
        if (graph.solid_id_before(step.id) != stock
                or not _names_preserved(graph.body_names[step.id], graph.body_names[stock])):
            return None
        generated = _generated(graph, step)
        regions = list(_components(generated, lambda face: face.edges()))
        region, = (r for r in regions if picks <= r)
        if not any(f.geom_type in _SPLINES for f in region):
            return None
        suffix = features[position+1:]
        if step.kind == 'fillet':
            edits = _fillet_edits(graph, step, region, len(regions))
        elif step.kind == 'thread':
            edits = _thread_edits(graph, step, region, len(regions))
        elif len(regions) == 1:
            edits = [replace(step, suppressed=True)]
        else:
            return None
        result = None
        for edit in edits:
            try:
                candidate = _replay(graph, step, edit, suffix, generated - region)
                if candidate is not None and _verified(graph, candidate, step, edit, suffix, region, selected):
                    if result is not None:
                        return None
                    result = candidate
            except _FAILURES:
                continue
        return result
    except _FAILURES:
        return None
