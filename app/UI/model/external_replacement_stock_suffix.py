"""Bounded review of a replacement before independently witnessed Timeline steps."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy

from UI.model.legacy_conversion import encode_body
from UI.model.external_component import _placement_members, external_member_ids
from UI.model.external_replacement_face_pad import RetainedFacePad, retained_face_pad, verify_face_pad
from UI.model.external_replacement_projection import RetainedProjection, retained_projection, verify_projection
from UI.model.linked_occurrence import member_name
from UI.model.feature_graph import feature_dependencies


@dataclass(frozen=True)
class StockSuffix:
    steps: tuple
    moving_steps: tuple
    stock: tuple
    projections: tuple[RetainedProjection, ...] = ()
    face_pad: RetainedFacePad | None = None
    prefix_datums: tuple[str, ...] = ()


def _literal_world_vector(value):
    return (isinstance(value, (tuple,list)) and len(value) == 3
            and all(type(x) in (float,int) and math.isfinite(x) and abs(x) <= 1.e6 for x in value))


def _literal_world_datum(graph, step):
    return (step is not None and step.kind == 'datum_plane' and not step.suppressed
            and not graph.link_issues.get(step.id) and not feature_dependencies(step)
            and set(step.parameters) <= {'origin','normal','x_dir'}
            and all(_literal_world_vector(value) for value in step.parameters.values())
            and isinstance(graph.results.get(step.id), cad.Plane))


def _fixed_prefix_datum(graph, saved, sketch):
    # Only the actual receiver's support is relevant. Earlier derived datums
    # are not admitted, even if they happen to have an equal world frame.
    if sketch.input_id is None or not graph.feature_precedes(sketch.input_id, saved.id):
        return None
    frame = graph.feature_step(sketch.input_id)
    return frame.id if _literal_world_datum(graph, frame) else None


def independent_suffix(graph, saved, retained=()):
    """Allow bounded independent stock changes and exact retained-member sketches."""
    past = next(i for i,step in enumerate(graph.features) if step.id == saved.id)
    if saved.input_id is None:
        # Only a genuinely stock-free original occurrence may omit the input.
        # An empty slot list on a lost or unrelated solid is not evidence.
        if graph.solid_id_at(past) is not None:
            return None
        stock = ()
    else:
        stock = tuple(graph.body_names.get(saved.input_id, ()))
        if not 1 <= len(stock) <= 32 or len(set(stock)) != len(stock):
            return None
    suffix = tuple(graph.features[past+1:])
    if not 1 <= len(suffix) <= 12:
        return None
    prior_solid = saved.id
    moves = []
    datums = set()
    projections = []
    face_pad = None
    prefix_datums = set()
    for index, step in enumerate(suffix):
        if step.suppressed or step.id not in graph.results or graph.link_issues.get(step.id):
            return None
        args = step.parameters
        if step.kind == 'datum_plane':
            if not _literal_world_datum(graph, step):
                return None
            datums.add(step.id)
            continue
        if step.kind == 'planar_sketch':
            known_solids = {saved.id, *(move.id for move in moves)}
            prefix_datum = _fixed_prefix_datum(graph, saved, step)
            frames = datums if prefix_datum is None else datums | {prefix_datum}
            if prefix_datum is not None:
                prefix_datums.add(prefix_datum)
            if index == len(suffix) - 2:
                face_pad = retained_face_pad(graph, step, suffix[-1], retained, known_solids, frames, prior_solid)
                if face_pad is not None:
                    prior_solid = face_pad.pad_id
                    break
            projection = retained_projection(graph, step, retained, known_solids, frames)
            if projection is None or len(projections) >= 4:
                return None
            projections.append(projection)
            continue
        if (step.kind != 'move' or not {'translation','body_targets'} <= args.keys()
                or set(args)-{'translation','body_targets','rotation','pivot','copy'}
                or step.input_id != prior_solid or args.get('copy',False) is not False):
            return None
        rotation = args.get('rotation',(0,0,0))
        pivot = args.get('pivot',(0,0,0))
        if (not _literal_world_vector(rotation) or any(rotation) or not _literal_world_vector(pivot)):
            return None
        body_targets = args['body_targets']
        if (not _literal_world_vector(args['translation']) or not isinstance(body_targets,list)
                or not body_targets or any(not isinstance(key,str) or key not in stock for key in body_targets)
                or len(set(body_targets)) != len(body_targets) or feature_dependencies(step) != {prior_solid}):
            return None
        moves.append(step)
        prior_solid = step.id
    # A projection-only chain must end in a certified sketch. Do not
    # absorb unrelated trailing history under the projection review.
    if projections and face_pad is None and suffix[-1].id != projections[-1].sketch_id:
        return None
    if (not moves and not projections and face_pad is None) or graph.latest_solid_id != prior_solid:
        return None
    return StockSuffix(suffix, tuple(moves), stock, tuple(projections), face_pad, tuple(sorted(prefix_datums)))


def _members(graph, identity):
    solids = tuple(graph.results[identity].solids())
    names = graph.body_names[identity]
    if len(set(names)) != len(names) or len(names) != len(solids):
        return None
    return dict(zip(names,solids,strict=True))


def _exact_shape_without_display_mesh(body):
    # Rendering previews may lazily triangulate a shared stock shape. The
    # geometry witness must ignore that mutable, non-model display cache.
    copier = BRepBuilderAPI_Copy(body.wrapped, True, False)
    if not copier.IsDone() or copier.Shape().IsNull():
        raise ValueError('The retained solid could not be copied for geometry review.')
    return encode_body(cad.Solid(copier.Shape()))


def verify_suffix(graph, candidate, saved, plan, retained):
    """Verify unchanged stock and retained bodies in every rebuilt solid stage."""
    installed = candidate.feature_step(saved.id)
    current_slots = external_member_ids(installed)
    previous_slots = set(external_member_ids(saved))
    if (not retained or previous_slots.intersection(current_slots) != retained
            or candidate.latest_solid_id != graph.latest_solid_id
            or candidate.features[-len(plan.steps):] != plan.steps
            or candidate.link_issues != graph.link_issues or candidate.blocked != graph.blocked
            or candidate.reviewed_touched != graph.reviewed_touched
            or candidate.model_dimension_values != graph.model_dimension_values
            or candidate.measurements != graph.measurements):
        return False
    for key in plan.prefix_datums:
        original = graph.feature_step(key)
        if (not _literal_world_datum(graph, original)
                or candidate.feature_step(key) != original
                or not candidate.feature_precedes(key, saved.id)
                or candidate.results.get(key) is not graph.results[key]):
            return False
    if any(saved.parameters[key] != installed.parameters[key] for key in ('offset','angles','definition','occurrence')):
        return False

    def authored_bytes(step):
        return {member_name(step.id, placement): member['brep'] for placement, member in _placement_members(step)}

    old_authored, new_authored = authored_bytes(saved), authored_bytes(installed)
    if any(old_authored[name] != new_authored.get(name) for name in retained):
        return False
    old_anchor, new_anchor = _members(graph,saved.id), _members(candidate,saved.id)
    if old_anchor is None or new_anchor is None:
        return False
    equal_by_location = {}
    for step in (saved,*plan.moving_steps):
        before, after = _members(graph,step.id), _members(candidate,step.id)
        if before is None or after is None or set(after) != set(plan.stock).union(current_slots):
            return False
        for member in retained:
            if (member not in before or member not in after
                    or not before[member].is_same(old_anchor[member])
                    or not after[member].is_same(new_anchor[member])):
                return False
        for member in plan.stock:
            if member not in before or member not in after:
                return False
            a,b = before[member],after[member]
            previous, following = a.wrapped, b.wrapped
            witness = id(previous), id(following)
            if witness not in equal_by_location:
                unchanged = a.is_same(b) or _exact_shape_without_display_mesh(a) == _exact_shape_without_display_mesh(b)
                # Retain handles while their identities are cached.
                equal_by_location[witness] = (unchanged, previous, following)
            if not equal_by_location[witness][0]:
                return False
    for step in plan.steps:
        if step.kind == 'datum_plane':
            a,b = graph.results[step.id],candidate.results[step.id]
            if not isinstance(b,cad.Plane) or a.location != b.location:
                return False
    if not all(verify_projection(graph, candidate, proof) for proof in plan.projections):
        return False
    return plan.face_pad is None or verify_face_pad(graph, candidate, plan.face_pad, _exact_shape_without_display_mesh)
