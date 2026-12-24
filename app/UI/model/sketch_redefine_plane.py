"""Move a native sketch to an earlier datum while preserving local coordinates."""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np

from UI.model.feature_graph import FeatureGraph, feature_dependencies, sketch_profile_index

_TOLERANCE = 2.e-7
_AXES = ('x_dir', 'y_dir', 'z_dir')
_NATIVE_TYPES = {'line', 'arc', 'circle', 'ellipse', 'spline', 'fit_spline', 'nurbs', 'periodic_nurbs'}


@dataclass(frozen=True)
class PlaneChoice:
    identifier: str
    name: str
    position: int
    shift: tuple
    rotation: float = 0.


@dataclass(frozen=True)
class SketchRedefinition:
    graph: FeatureGraph
    shift: tuple
    extrusions: tuple
    rotation: float = 0.
    tilt: float = 0.
    fixed_curves: tuple = ()
    reprojected_links: tuple = ()
    resized_extrusions: tuple = ()
    retained_moves: tuple = ()
    moved_inline_curves: tuple = ()
    sweeps: tuple = ()
    revolutions: tuple = ()
    pipes: tuple = ()
    rigid_consumer_ids: tuple = ()


class SketchFrameChange:
    def __init__(self, source, target):
        self.source = source
        self.target = target
        self.shift = target.origin - source.origin
        self.parallel = all((getattr(source, axis) - getattr(target, axis)).length <= 1.e-9 for axis in _AXES)
        self.location = target.location * source.location.inverse() if not self.parallel else None
        trace = sum(getattr(source, axis).dot(getattr(target, axis)) for axis in _AXES)
        self.rotation = 0. if self.parallel else math.degrees(math.acos(max(-1., min(1., (trace - 1.) / 2.))))
        self.tilt = 0. if self.parallel else math.degrees(math.acos(
            max(-1., min(1., source.z_dir.dot(target.z_dir)))))

    def point(self, world):
        return world + self.shift if self.parallel else self.target.from_local_coords(self.source.to_local_coords(world))

    def shape(self, shape):
        return shape.translate(self.shift) if self.parallel else shape.moved(self.location)


def _fixed_spatial_curves(params, sketch):
    """Only exact, detached curves wholly excluded from the planar profiles."""
    names = {name for name, _ in sketch.spatial_edges}
    expected = set()
    for item in params.get('detached_links', ()):
        saved = item['geometry']
        if saved.get('space', 'sketch') == 'sketch':
            continue
        for name, _ in saved['edges']:
            if name in expected:
                raise ValueError('A detached spatial curve does not have a unique identity.')
            expected.add(name)
        if saved['points'] or not saved['edges']:
            raise ValueError('Redefine does not move spatial, included, or intersection reference points.')
    supported = {cad.GeomType.LINE, cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE,
                 cad.GeomType.BEZIER, cad.GeomType.BSPLINE}
    curves = {name: edge for name, edge in sketch.detached_edges if name in expected}
    if (names != expected or not expected <= sketch.off_plane_edge_names or curves.keys() != expected
            or any(curve.geom_type not in supported for curve in curves.values())):
        raise ValueError('Redefine does not move spatial, included, or intersection geometry with live links or planar profiles.')
    return curves


def _review_inline_spatial_curves(params, sketch):
    """Only 3D curves owned by this sketch, with no external pick or shape cache."""
    from UI.model.inline_spatial_geometry import CURVE_MINIMUM, SPATIAL_COORDINATE_LINKS

    records = params.get('inline_spatial_curves',())
    names = set()
    for record in records:
        if (not isinstance(record,dict) or set(record)-{'id','kind','points',SPATIAL_COORDINATE_LINKS}
                or not isinstance(identity := record.get('id'),str) or not identity
                or record.get('kind') not in CURVE_MINIMUM or not isinstance(points := record.get('points'),list)
                or any(not isinstance(point,list) or len(point) != 3 for point in points)):
            raise ValueError('Redefine needs 3D curves authored in this sketch without external picks.')
        count = len(points)-1 if record['kind'] == 'line' else 1
        keys = {f'inline3d:{identity}:{index}' for index in range(count)}
        if keys & names:
            raise ValueError('The 3D sketch curves do not have distinct native identities.')
        names.update(keys)
    if (len(sketch.inline_spatial_edges) != len(names)
            or {key for key,_ in sketch.inline_spatial_edges} != names):
        raise ValueError('Cannot trace every embedded 3D edge to its original sketch coordinates.')
    return tuple(record['id'] for record in records)


def _named_sketch(graph, sketch_id):
    steps = graph.features
    index = next((i for i, step in enumerate(steps) if step.id == sketch_id), None)
    if index is None or steps[index].kind != 'planar_sketch' or sketch_id not in graph.results:
        raise ValueError('Choose an active native planar sketch.')
    step = steps[index]
    params = step.parameters
    result = graph.results[sketch_id]
    linked = params.get('links', ())
    detached = params.get('detached_links', ())
    if any(link.get('operation') != 'project' for link in linked):
        raise ValueError('Redefine does not move spatial, included, or intersection sketch geometry.')
    _fixed_spatial_curves(params, result)
    spatial = _review_inline_spatial_curves(params,result)
    if linked and graph.link_issues.get(sketch_id):
        raise ValueError('Resolve the lost projections before redefining the sketch plane.')

    def named(entity):
        refs = [entity.get('center')] if entity['type'] in ('circle', 'ellipse') else entity.get('points', [])
        return entity['type'] in _NATIVE_TYPES and bool(refs) and all(isinstance(ref, str) for ref in refs)

    if (any(not named(entity) for entity in params.get('entities', ()))
            or not (params.get('points') or linked or detached or spatial)):
        raise ValueError('Choose a sketch with named native geometry or exact planar projections.')
    plane = graph.results.get(step.input_id)
    if not isinstance(plane, cad.Plane):
        raise ValueError('The existing sketch plane is not available.')
    return steps, index, step, plane


def compatible_redefine_planes(graph, sketch_id, *, allow_reorient=False):
    steps, position, sketch, old = _named_sketch(graph, sketch_id)
    choices = []
    for i, step in enumerate(steps[:position]):
        if step.kind != 'datum_plane' or step.id == sketch.input_id:
            continue
        new = graph.results.get(step.id)
        if not isinstance(new, cad.Plane):
            continue
        transform = SketchFrameChange(old, new)
        if transform.parallel:
            if abs(transform.shift.dot(old.z_dir)) <= _TOLERANCE:
                continue
        elif not allow_reorient:
            continue
        choices.append(PlaneChoice(step.id, step.name, i + 1, tuple(transform.shift), transform.rotation))
    return tuple(choices)


def _uses_only_owned_inline_path(params,graph,sketch_id):
    path = params.get('path')
    edges = {name for name,_ in graph.results[sketch_id].inline_spatial_edges}
    return (isinstance(path,list) and bool(path)
            and all(isinstance(ref,list) and len(ref) == 2 and ref[0] == sketch_id
                    and isinstance(ref[1],str) and ref[1] in edges for ref in path))


def _isolated_inline_sweep(steps,graph,sketch_id,step):
    params = step.parameters
    allowed = {'path','operation','orientation','fraction','profile','profile_index',
               'profile_key','profile_count','profile_witness','twist','sweep_taper'}
    if (step.input_id != sketch_id or step.id not in graph.results
            or params.keys()-allowed or params.get('operation','new_body') != 'new_body'
            or params.get('orientation','follow') != 'follow'
            or params.get('twist',0) != 0 or params.get('sweep_taper',0) != 0
            or not _uses_only_owned_inline_path(params,graph,sketch_id)
            or feature_dependencies(step) != {sketch_id}
            or any(step.id in feature_dependencies(other) for other in steps)):
        raise ValueError(f'“{step.name}” needs an isolated Sweep using only this sketch’s own profile and embedded 3D path.')
    return step


def _isolated_inline_pipe(steps,graph,sketch_id,step):
    from UI.model.sketch_pipe import EMBEDDED_PIPE_PATH

    params = step.parameters
    allowed = {'path','operation','section','size','percent','reverse','thickness',EMBEDDED_PIPE_PATH}
    if (step.input_id != sketch_id or step.id not in graph.results
            or params.keys()-allowed or params.get('operation','new_body') != 'new_body'
            or params.get('section','circular') != 'circular'
            or not _uses_only_owned_inline_path(params,graph,sketch_id)
            or feature_dependencies(step) != {sketch_id}
            or any(step.id in feature_dependencies(other) for other in steps)):
        raise ValueError(f'“{step.name}” needs an isolated circular Pipe using only this sketch’s embedded 3D path.')
    return step


def _isolated_sketch_revolve(steps,graph,sketch_id,step):
    args = step.parameters
    allowed = {'angle','second_angle','reverse','full_revolution','operation','sketch_axis','axis_selection',
               'profile','profile_index','profile_key','profile_count','profile_witness'}
    axis = args.get('axis_selection')
    local = (
        axis is None and args.get('sketch_axis') in ('horizontal','vertical')
        or args.get('sketch_axis') is None and isinstance(axis,dict) and (
            axis.get('kind') == 'sketch_line' or
            axis.get('kind') == 'sketch_curve' and axis.get('feature_id') == sketch_id))
    if (not local or step.input_id != sketch_id or step.id not in graph.results
            or args.keys()-allowed or args.get('operation','new_body') != 'new_body'
            or feature_dependencies(step) != {sketch_id}
            or any(step.id in feature_dependencies(other) for other in steps)):
        raise ValueError(f'“{step.name}” needs an isolated Revolve using only an axis and profile owned by this sketch.')
    return step


def _review_revolved_axis(graph,candidate,step,transform):
    from UI.model.operation_geometry import revolution_axis

    selection = step.parameters.get('axis_selection')
    if selection is None:
        return  # horizontal/vertical intrinsic to both sketch planes
    old_start,old_axis = revolution_axis(selection,graph.results[step.input_id],results=graph.results)
    new_start,new_axis = revolution_axis(selection,candidate.results[step.input_id],results=candidate.results)
    moved_start = transform.point(cad.Vector(old_start))
    moved_axis = transform.point(cad.Vector(old_start)+cad.Vector(old_axis))-moved_start
    if ((moved_start-cad.Vector(new_start)).length > _TOLERANCE
            or (moved_axis.normalized()-cad.Vector(new_axis).normalized()).length > 1.e-8):
        raise ValueError('The Revolve axis did not keep the same directed local geometry.')


def _isolated_extrusions(steps, graph, sketch_id, *, allow_moves=False):
    from UI.model.sketch_reprojected_moves import placement_chain

    affected,sweeps,revolutions,pipes = [],[],[],[]
    for step in steps:
        if sketch_id not in feature_dependencies(step):
            continue
        if step.kind == 'sweep':
            sweeps.append(_isolated_inline_sweep(steps,graph,sketch_id,step))
            continue
        if step.kind == 'revolve':
            revolutions.append(_isolated_sketch_revolve(steps,graph,sketch_id,step))
            continue
        if step.kind == 'pipe':
            pipes.append(_isolated_inline_pipe(steps,graph,sketch_id,step))
            continue
        p = step.parameters
        incompatible = ('base_id', 'target', 'start', 'second_target', 'affected', 'curves', 'profile_faces', 'thickness')
        if (step.kind != 'extrude' or step.input_id != sketch_id or step.id not in graph.results
                or p.get('operation', 'new_body') != 'new_body' or p.get('extent', 'distance') != 'distance'
                or p.get('second_extent') not in (None, 'distance') or any(p.get(key) is not None for key in incompatible)
                or feature_dependencies(step) != {sketch_id}):
            raise ValueError(f'“{step.name}” is not an isolated closed-profile, fixed-distance New Body extrusion.')
        chain = placement_chain(steps, graph, step, enabled=allow_moves)
        affected.append((step, chain))
    return tuple(affected),tuple(sweeps),tuple(revolutions),tuple(pipes)


def can_review_redefine_placements(graph, sketch_id):
    """Offer the optional review only for a supported downstream chain."""
    try:
        extrusions,_,_,_ = _isolated_extrusions(graph.features,graph,sketch_id,allow_moves=True)
        return any(chain for _,chain in extrusions)
    except (ValueError, RuntimeError):
        return False


def _overlap(shape, other, measure):
    overlap = shape.intersect(other)
    if isinstance(overlap, list):
        parts = overlap
    elif overlap:
        parts = overlap.faces() if measure == 'area' else overlap.solids()
    else:
        parts = ()
    kind = cad.Face if measure == 'area' else cad.Solid
    return sum(getattr(part, measure) for part in parts if isinstance(part, kind))


def _same_moved_geometry(before, after, transform, measure):
    expected = getattr(before, measure)
    tolerance = max(1.e-8, expected * 1.e-8)
    return (abs(expected - getattr(after, measure)) <= tolerance
            and (transform.point(before.center()) - after.center()).length <= _TOLERANCE
            and abs(expected - _overlap(transform.shape(before), after, measure)) <= tolerance)


def _same_curves(old, new, transform):
    if len(old) != len(new):
        return False
    for (name, first), (other, second) in zip(old, new):
        if (name != other or first.geom_type != second.geom_type
                or abs(first.length - second.length) > _TOLERANCE
                or first.is_closed != second.is_closed):
            return False
        moved = transform.shape(first)
        if first.is_closed and first.geom_type == cad.GeomType.CIRCLE:
            # OCCT's arbitrary parameter seam can change when a full circle
            # is rebuilt in a new world frame. A closed circle has no endpoint
            # to preserve; compare its analytic center, radius, and normal.
            from UI.model.curve_spans import native_curve
            original, _, _ = native_curve(moved)
            changed, _, _ = native_curve(second)
            if ((moved.arc_center - second.arc_center).length > _TOLERANCE
                    or abs(moved.radius - second.radius) > _TOLERANCE
                    or abs(original.Axis().Direction().Dot(changed.Axis().Direction())) < 1. - 1.e-10):
                return False
            continue
        # Match the parameter direction as well as the location, because
        # downstream references can use a particular end of a shared edge.
        for t in (0., .13, .25, .5, .61, .75, .91, 1.):
            if (moved.position_at(t) - second.position_at(t)).length > _TOLERANCE:
                return False
        if first.geom_type in (cad.GeomType.BEZIER, cad.GeomType.BSPLINE, cad.GeomType.OFFSET):
            from UI.model.sketch_curve_identity import same_native_planar_curve
            if not same_native_planar_curve(moved, second, transform.target):
                return False
    return True


def _match_profiles(before, after):
    old_keys, new_keys = before.profile_keys, after.profile_keys
    if old_keys == new_keys:
        return zip(before.profiles, after.profiles)
    if (None in old_keys or len(set(old_keys)) != len(old_keys)
            or len(set(new_keys)) != len(new_keys) or set(old_keys) != set(new_keys)):
        return None
    profiles = dict(zip(new_keys, after.profiles))
    return ((face, profiles[key]) for key, face in zip(old_keys, before.profiles))


def _same_local_sketch(old, new, transform, fixed, *, reprojecting=False):
    from UI.model.sketch_curve_identity import same_native_planar_curve

    stationary = {name: edge for name, edge in new.spatial_edges}
    if stationary.keys() != fixed.keys() or any(
            not same_native_planar_curve(edge, stationary[name], cad.Plane.XY) for name, edge in fixed.items()):
        return False
    a, b = old.constraint_status, new.constraint_status
    profiles = _match_profiles(old, new)
    if ((a is None) != (b is None) or len(old.profiles) != len(new.profiles) or profiles is None):
        return False
    if a is not None:
        if (a.points.keys() != b.points.keys() or a.radii != b.radii
                or a.degrees_of_freedom != b.degrees_of_freedom or a.status != b.status
                or a.movable_points != b.movable_points or a.movable_radii != b.movable_radii
                or any(not np.allclose(point, b.points[name], rtol=0., atol=1.e-9) for name, point in a.points.items())):
            return False
    for group in ('projectable_curves', 'linked_edges', 'detached_edges', 'offset_edges', 'corner_edges',
                  'mirror_edges', 'pattern_edges', 'inline_spatial_edges'):
        if reprojecting and group == 'linked_edges':
            continue
        original, moved = (tuple((name, edge) for name, edge in getattr(sketch, group)
                                 if group != 'detached_edges' or name not in fixed) for sketch in (old, new))
        if not _same_curves(original, moved, transform):
            return False
    for group in ('linked_points', 'detached_points'):
        if reprojecting and group == 'linked_points':
            continue
        before, after = getattr(old, group), getattr(new, group)
        if len(before) != len(after) or any((transform.point(point) - moved).length > _TOLERANCE
                                            for point, moved in zip(before, after)):
            return False
    before, after = old.inline_spatial_points, new.inline_spatial_points
    if len(before) != len(after) or any((transform.point(cad.Vector(a))-cad.Vector(b)).length > _TOLERANCE
                                       for a,b in zip(before,after,strict=True)):
        return False
    for group in ('mirror_points', 'pattern_points'):
        before, after = getattr(old, group), getattr(new, group)
        if len(before) != len(after) or any(name != other or (transform.point(point) - moved).length > _TOLERANCE
                                            for (name, point), (other, moved) in zip(before, after)):
            return False
    for attribute in ('mirror_construction_edges', 'pattern_construction_edges', 'suppressed_pattern_instances',
                      'off_plane_edge_names', 'live_blend_projections'):
        if getattr(old, attribute) != getattr(new, attribute):
            return False
    return reprojecting or all(_same_moved_geometry(face, moved, transform, 'area') for face, moved in profiles)


def redefine_sketch_plane(graph, sketch_id, plane_id, *, allow_reorient=False, allow_reproject=False,
                          allow_placements=False):
    from UI.model.sketch_plane_reprojection import review_live_reprojection, review_resized_extrusion
    from UI.model.sketch_reprojected_moves import review_placement
    steps, _, sketch, source = _named_sketch(graph, sketch_id)
    choices = compatible_redefine_planes(graph, sketch_id, allow_reorient=allow_reorient)
    choice = next((item for item in choices if item.identifier == plane_id), None)
    if choice is None:
        if allow_reorient:
            raise ValueError('Choose an earlier datum with a different origin or orientation.')
        raise ValueError('Choose an earlier, different parallel datum plane with the same local axes.')
    original = graph.results[sketch_id]
    fixed = _fixed_spatial_curves(sketch.parameters, original)
    spatial = _review_inline_spatial_curves(sketch.parameters,original)
    target = graph.results[plane_id]
    for edge in fixed.values():
        bounds = target.to_local_coords(edge).bounding_box()
        if max(abs(bounds.min.Z), abs(bounds.max.Z)) <= 1.e-6:
            raise ValueError('The new plane would turn a fixed 3D curve into a planar profile boundary.')
    extrusions,sweeps,revolutions,pipes = _isolated_extrusions(steps, graph, sketch_id,
                                    allow_moves=allow_placements or allow_reproject and bool(sketch.parameters.get('links')))
    candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
    candidate.edit(sketch_id, input_id=plane_id)
    if (graph.latest_solid_id != candidate.latest_solid_id or candidate.blocked.keys() - graph.blocked.keys()
            or candidate.link_issues != graph.link_issues):
        raise ValueError('Changing the sketch plane would break another model dependency.')
    changed = candidate.results[sketch_id]
    transform = SketchFrameChange(source, changed.plane)
    review = None
    strict = _same_local_sketch(original, changed, transform, fixed)
    if not strict and allow_reproject and (original.linked_edges or original.linked_points):
        if not _same_local_sketch(original, changed, transform, fixed, reprojecting=True):
            raise ValueError('Reprojecting would change native sketch geometry, constraints, or profile identities.')
        review = review_live_reprojection(original, changed, sketch, candidate.feature_step(sketch_id),
                                          transform, _same_curves, _same_moved_geometry)
    if (not strict and review is None) or graph.measurements.get(sketch_id) != candidate.measurements.get(sketch_id):
        if original.linked_edges or original.linked_points:
            raise ValueError('The selected plane changes the local projected geometry. Keep this plane or break the link first.')
        raise ValueError('Cannot preserve local coordinates, constraints, or exact profile identities on this plane.')
    for step in (*sweeps,*revolutions,*pipes):
        if step.kind == 'revolve':
            _review_revolved_axis(graph,candidate,step,transform)
        if step.kind != 'pipe':
            old_index = sketch_profile_index(original,step.parameters)
            new_index = sketch_profile_index(changed,step.parameters)
            key = original.profile_keys[old_index]
            if (key is None or key != changed.profile_keys[new_index]
                    or step.parameters.get('profile_key',key) != key):
                raise ValueError(f'Cannot preserve the selected profile identity for “{step.name}”.')
        old_solids = graph.results[step.id].solids()
        new_solids = candidate.results[step.id].solids()
        if (len(old_solids) != 1 or len(new_solids) != 1
                or graph.body_names[step.id] != candidate.body_names[step.id]
                or not _same_moved_geometry(old_solids[0],new_solids[0],transform,'volume')):
            label = {'sweep':'Sweep','revolve':'Revolve','pipe':'Pipe'}[step.kind]
            raise ValueError(f'“{step.name}” did not rebuild as the same exact {label} body on the new plane.')
    resized, moves = [], []
    for step, chain in extrusions:
        pairs = []
        selectors = step.parameters.get('profiles', [step.parameters])
        for selector in selectors:
            a = sketch_profile_index(original, selector)
            b = sketch_profile_index(changed, selector)
            key = original.profile_keys[a]
            pairs.append((key, original.profiles[a], changed.profiles[b]))
            if key is None or key != changed.profile_keys[b] or (selector.get('profile_key') not in (None, key)):
                raise ValueError(f'Cannot preserve the selected profile identity for “{step.name}”.')
        old, new = graph.results[step.id].solids(), candidate.results[step.id].solids()
        if review is not None and any(key in review.profile_keys for key, _, _ in pairs):
            if graph.body_names[step.id] != candidate.body_names[step.id]:
                raise ValueError(f'Cannot preserve the extruded body identity for “{step.name}”.')
            resized.append(review_resized_extrusion(step, old, new, pairs, source, changed.plane, _overlap,
                                                     variables=graph.values_for(step.id, typed=True)))
            moves.extend(review_placement(graph, candidate, item, _overlap) for item in chain)
            continue
        if chain and not allow_placements:
            raise ValueError('The downstream placement can only be reviewed with a genuinely resized linked extrusion.')
        if (not old or len(old) != len(new) or graph.body_names[step.id] != candidate.body_names[step.id]
                or any(not _same_moved_geometry(a, b, transform, 'volume') for a, b in zip(old, new))):
            raise ValueError(f'“{step.name}” did not rebuild as the same exact body on the new plane.')
        # Prove the extrusion is the same solid in the new sketch frame
        # first. Then prove the unchanged world-space placement recipe on
        # both complete solids; the final center alone is not evidence.
        moves.extend(review_placement(graph, candidate, item, _overlap) for item in chain)
    return SketchRedefinition(candidate, choice.shift, tuple(step.name for step, _ in extrusions),
                              transform.rotation, transform.tilt, tuple(fixed),
                              () if review is None else review.link_ids, tuple(resized), tuple(moves),spatial,
                              tuple(step.name for step in sweeps),tuple(step.name for step in revolutions),
                              tuple(step.name for step in pipes),tuple(step.id for step in (*sweeps,*revolutions,*pipes)))
