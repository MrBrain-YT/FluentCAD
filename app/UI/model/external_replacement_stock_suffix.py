"""Bounded review of a replacement before independently witnessed Timeline steps."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy

from UI.model.legacy_conversion import encode_body
from UI.model.construction_display import DISPLAY_EXTENT
from UI.model.construction_geometry import ANGLE_PLANE, OFFSET_TO_OBJECT, point_from_selection
from UI.model.external_component import _placement_members, external_member_ids
from UI.model.external_replacement_face_pad import RetainedFacePad, retained_face_pad, verify_face_pad
from UI.model.external_replacement_path_frame import retained_native_path_frame
from UI.model.external_replacement_projection import RetainedProjection, retained_projection, verify_projection
from UI.model.linked_occurrence import member_name
from UI.model.feature_graph import feature_dependencies
from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.transforms import move_copy


@dataclass(frozen=True)
class RetainedDatumPoint:
    step_id: str
    source_id: str
    member_id: str
    xyz: tuple[float, float, float]


@dataclass(frozen=True)
class RetainedDatumAxis:
    step_id: str
    source_id: str
    member_id: str
    start: tuple[float, float, float]
    end: tuple[float, float, float]
    direction: tuple[float, float, float]


@dataclass(frozen=True)
class RetainedCylinderAxis:
    step_id: str
    source_id: str
    member_id: str
    origin: tuple[float, float, float]
    direction: tuple[float, float, float]
    radius: float
    bounds: tuple[float, float, float, float]


@dataclass(frozen=True)
class RetainedAnglePlane:
    step_id: str
    axis_id: str
    origin: tuple[float, float, float]
    x_dir: tuple[float, float, float]
    normal: tuple[float, float, float]


@dataclass(frozen=True)
class RetainedOffsetPlane:
    step_id: str
    source_id: str
    member_id: str
    face_center: tuple[float, float, float]
    face_normal: tuple[float, float, float]
    offset: float
    target_id: str | None
    target: tuple[float, float, float] | None
    origin: tuple[float, float, float]
    x_dir: tuple[float, float, float]


@dataclass(frozen=True)
class RetainedPlanarFace:
    source_id: str
    member_id: str
    center: tuple[float, float, float]
    normal: tuple[float, float, float]
    x_dir: tuple[float, float, float]


@dataclass(frozen=True)
class RetainedMidplane:
    step_id: str
    first: RetainedPlanarFace
    second: RetainedPlanarFace
    signed_distance: float
    origin: tuple[float, float, float]
    x_dir: tuple[float, float, float]
    normal: tuple[float, float, float]


@dataclass(frozen=True)
class RetainedPlaneVertex:
    source_id: str
    member_id: str
    xyz: tuple[float, float, float]


@dataclass(frozen=True)
class RetainedThreePointPlane:
    step_id: str
    vertices: tuple[RetainedPlaneVertex, RetainedPlaneVertex, RetainedPlaneVertex]
    offset: float
    origin: tuple[float, float, float]
    x_dir: tuple[float, float, float]
    normal: tuple[float, float, float]


@dataclass(frozen=True)
class RetainedEdgeAnglePlane:
    step_id: str
    source_id: str
    member_id: str
    start: tuple[float, float, float]
    end: tuple[float, float, float]
    guide: RetainedPlanarFace | None
    angle: float
    offset: float
    origin: tuple[float, float, float]
    x_dir: tuple[float, float, float]
    normal: tuple[float, float, float]


@dataclass(frozen=True)
class RetainedPathPlane:
    step_id: str
    source_id: str
    member_id: str
    start: tuple[float, float, float]
    curve: str
    mode: str
    amount: float
    length: float
    origin: tuple[float, float, float]
    x_dir: tuple[float, float, float]
    normal: tuple[float, float, float]


@dataclass(frozen=True)
class StockSuffix:
    steps: tuple
    moving_steps: tuple
    stock: tuple
    projections: tuple[RetainedProjection, ...] = ()
    face_pads: tuple[RetainedFacePad, ...] = ()
    prefix_datums: tuple[str, ...] = ()
    retained_points: tuple[RetainedDatumPoint, ...] = ()
    retained_axes: tuple[RetainedDatumAxis | RetainedCylinderAxis, ...] = ()
    angle_planes: tuple[RetainedAnglePlane, ...] = ()
    offset_planes: tuple[RetainedOffsetPlane, ...] = ()
    midplanes: tuple[RetainedMidplane, ...] = ()
    three_point_planes: tuple[RetainedThreePointPlane, ...] = ()
    edge_angle_planes: tuple[RetainedEdgeAnglePlane, ...] = ()
    path_planes: tuple[RetainedPathPlane, ...] = ()

    @property
    def face_pad(self):
        return self.face_pads[-1] if self.face_pads else None


def _literal_world_vector(value):
    return (isinstance(value, (tuple,list)) and len(value) == 3
            and all(type(x) in (float,int) and math.isfinite(x) and abs(x) <= 1.e6 for x in value))


def _literal_independent_move(step, prior, movable):
    args = step.parameters
    if (step.kind != 'move' or not {'translation','body_targets'} <= args.keys()
            or set(args)-{'translation','body_targets','rotation','pivot','copy'}
            or step.input_id != prior or args.get('copy',False) is not False
            or feature_dependencies(step) != {prior}):
        return None
    rotation = args.get('rotation',(0,0,0))
    pivot = args.get('pivot',(0,0,0))
    translation = args['translation']
    if (not all(_literal_world_vector(vector) for vector in (translation, rotation, pivot))
            or any(abs(angle) > 360. for angle in rotation)
            or (any(rotation) and 'pivot' not in args)):
        return None
    targets = args['body_targets']
    if (not isinstance(targets,list) or not targets
            or any(not isinstance(key,str) or key not in movable for key in targets)
            or len(set(targets)) != len(targets)):
        return None
    return frozenset(targets), (translation, rotation, pivot)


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


def _single_construction_reference(graph, step, kind, method):
    args = step.parameters
    if (step.kind != kind or step.suppressed or graph.link_issues.get(step.id)
            or step.input_id is not None or set(args) != {'method', 'references'}
            or args['method'] != method):
        return None
    refs = args['references']
    if not isinstance(refs, list) or len(refs) != 1 or not isinstance(refs[0], dict):
        return None
    return refs[0]


def _retained_datum_entity(graph, step, ref, kind, retained, solid_stages):
    if not isinstance(ref, dict):
        return None
    source = ref.get('feature_id')
    if (not isinstance(source, str) or not graph.feature_precedes(source, step.id)
            or feature_dependencies(step) != {source}):
        return None
    return _exact_retained_entity(graph, ref, kind, retained, solid_stages)


def _exact_retained_entity(graph, ref, kind, retained, solid_stages):
    source, member = ref.get('feature_id'), ref.get('body_id')
    if (not isinstance(source, str) or source not in solid_stages
            or not isinstance(member, str) or member not in retained or ref.get('kind') != kind
            or ref.get('version') != 3 or ref.get('body_frame') is not True):
        return None
    shape, names = graph.results.get(source), graph.body_names.get(source, ())
    if shape is None or names.count(member) != 1:
        return None
    try:
        # No tolerant survivor match is permitted during replacement.
        index = resolve_reference({**ref, 'track_survivors': False}, shape, source,
                                  tolerance=1.e-7, body_names=names)
        if make_reference(source, shape, kind, index, names, body_frame=True) != ref:
            return None
        entity = {'vertex': shape.vertices, 'edge': shape.edges, 'face': shape.faces}[kind]()[index]
    except (ValueError, RuntimeError, IndexError, TypeError):
        return None
    return source, member, entity


def _retained_datum_point(graph, step, retained, solid_stages):
    ref = _single_construction_reference(graph, step, 'datum_point', 'point')
    witness = _retained_datum_entity(graph, step, ref, 'vertex', retained, solid_stages)
    if witness is None:
        return None
    source, member, vertex = witness
    center = vertex.center()
    result = graph.results.get(step.id)
    if not isinstance(result, cad.Vector) or tuple(center) != tuple(result):
        return None
    return RetainedDatumPoint(step.id, source, member, tuple(center))


def _matching_axis(result, expected):
    return (isinstance(result, cad.Axis)
            and tuple(result.position) == tuple(expected.position)
            and tuple(result.direction) == tuple(expected.direction))


def _retained_cylinder_axis(step, source, member, face, result):
    if face.geom_type != cad.GeomType.CYLINDER:
        return None
    surface = BRepAdaptor_Surface(face.wrapped, True)
    cylinder = surface.Cylinder()
    native_axis = cylinder.Axis()
    origin = native_axis.Location().Coord()
    direction = native_axis.Direction().Coord()
    radius = cylinder.Radius()
    bounds = (surface.FirstUParameter(), surface.LastUParameter(),
              surface.FirstVParameter(), surface.LastVParameter())
    if (not all(math.isfinite(value) for value in (*origin, *direction, radius, *bounds))
            or radius <= 1.e-8 or bounds[1] - bounds[0] <= 1.e-10 or bounds[3] - bounds[2] <= 1.e-8):
        return None
    axis = cad.Axis(origin, direction)
    if not _matching_axis(result, axis):
        return None
    return RetainedCylinderAxis(step.id, source, member, tuple(axis.position),
                                tuple(axis.direction), radius, bounds)


def _retained_datum_axis(graph, step, retained, solid_stages):
    ref = _single_construction_reference(graph, step, 'datum_axis', 'axis_from_geometry')
    # No explicit forward override or independent surface-axis recipe.
    if ref is None or set(ref) != {'kind', 'reference'} or ref['kind'] not in ('edge', 'face'):
        return None
    witness = _retained_datum_entity(graph, step, ref['reference'], ref['kind'], retained, solid_stages)
    if witness is None:
        return None
    source, member, entity = witness
    result = graph.results.get(step.id)
    if ref['kind'] == 'face':
        return _retained_cylinder_axis(step, source, member, entity, result)
    if entity.geom_type != cad.GeomType.LINE:
        return None
    start, end = entity.position_at(0), entity.position_at(1)
    if (end - start).length <= 1.e-8:
        return None
    expected = cad.Axis(start, end - start)
    if not _matching_axis(result, expected):
        return None
    return RetainedDatumAxis(step.id, source, member, tuple(start), tuple(end), tuple(expected.direction))


def _verify_retained_datum(graph, candidate, proof, certify):
    member = {proof.member_id}
    source = {proof.source_id}
    for model in (graph, candidate):
        step = model.feature_step(proof.step_id)
        if step is None or certify(model, step, member, source) != proof:
            return False
    old, new = (_members(model, proof.source_id) for model in (graph, candidate))
    if old is None or new is None or not member <= old.keys() or not member <= new.keys():
        return False
    before, after = old[proof.member_id], new[proof.member_id]
    # verify_suffix already proved exact authored BREP bytes and unchanged
    # member handles within each rebuilt solid chain. Re-serializing live
    # handles here would observe caches populated by the viewport.
    return before.location == after.location


def _retained_angle_plane(graph, step, axis_ids):
    args = step.parameters
    if (step.kind != 'datum_plane' or step.suppressed or graph.link_issues.get(step.id)
            or step.input_id is not None or args.get('method') != ANGLE_PLANE
            or set(args) - {'method', 'references', 'angle', 'offset', DISPLAY_EXTENT}
            or args.get(DISPLAY_EXTENT, 'default') not in ('default', 'extended')):
        return None
    refs = args.get('references')
    if not isinstance(refs, list) or len(refs) != 1 or not isinstance(refs[0], dict):
        return None
    ref = refs[0]
    axis_id = ref.get('feature_id')
    if (set(ref) != {'kind', 'feature_id'} or ref['kind'] != 'datum_axis'
            or not isinstance(axis_id, str) or axis_id not in axis_ids
            or not graph.feature_precedes(axis_id, step.id) or feature_dependencies(step) != {axis_id}):
        return None
    angle, offset = args.get('angle', 0.), args.get('offset', 0.)
    if (type(angle) not in (int, float) or not -360. <= angle <= 360.
            or type(offset) not in (int, float) or not -1.e6 <= offset <= 1.e6):
        return None
    axis, plane = graph.results.get(axis_id), graph.results.get(step.id)
    if not isinstance(axis, cad.Axis) or not isinstance(plane, cad.Plane):
        return None
    ray = axis.direction
    guide = cad.Vector(0, 0, 1) if abs(ray.Z) < .99 else cad.Vector(1, 0, 0)
    perpendicular = (guide - ray * ray.dot(guide)).normalized()
    theta = math.radians(angle)
    normal = perpendicular * math.cos(theta) + ray.cross(perpendicular) * math.sin(theta)
    origin = axis.position + normal * offset
    # Compare independently evaluated frame vectors, not only a similar
    # plane equation. Reversing the axis would change the sketch frame.
    if any((actual - expected).length > 1.e-8 for actual, expected in
           ((plane.origin, origin), (plane.x_dir, ray), (plane.z_dir, normal))):
        return None
    return RetainedAnglePlane(step.id, axis_id, tuple(plane.origin), tuple(plane.x_dir), tuple(plane.z_dir))


def _retained_planar_face(graph, step, ref, retained, solid_stages):
    if (not isinstance(ref, dict) or set(ref) != {'kind', 'reference'} or ref['kind'] != 'face'
            or not isinstance(reference := ref['reference'], dict)):
        return None
    geometry = _exact_retained_entity(graph, reference, 'face', retained, solid_stages)
    if geometry is None:
        return None
    source, member, face = geometry
    if (not graph.feature_precedes(source, step.id) or face.geom_type != cad.GeomType.PLANE
            or not face.is_valid or not math.isfinite(face.area) or face.area <= 1.e-10):
        return None
    center, normal = face.center(), face.normal_at()
    if not all(math.isfinite(value) for value in (*center, *normal)):
        return None
    base = cad.Plane(origin=center, z_dir=normal)
    return RetainedPlanarFace(source, member, tuple(center), tuple(normal), tuple(base.x_dir))


def _edge_angle_guide(graph, step, ref, retained, solid_stages, hinge, member, start, end):
    face = _retained_planar_face(graph, step, ref, {member} & retained, solid_stages)
    if face is None:
        return None
    geometry = _exact_retained_entity(graph, ref['reference'], 'face', {member}, solid_stages)
    if geometry is None:
        return None
    support = geometry[2]
    # The infinite support is not sufficient. The hinge must actually
    # belong to this trimmed face on the same held member.
    if sum(hinge.is_same(edge) for edge in support.edges()) != 1:
        return None
    origin, normal = cad.Vector(face.center), cad.Vector(face.normal)
    if any(abs((point-origin).dot(normal)) > 1.e-8 for point in (start, end)):
        return None
    return face


def _retained_edge_angle_plane(graph, step, retained, solid_stages):
    if (step is None or step.kind != 'datum_plane' or step.suppressed
            or graph.link_issues.get(step.id) or step.input_id is not None):
        return None
    args = step.parameters
    if (args.get('method') != ANGLE_PLANE
            or set(args)-{'method', 'references', 'angle', 'offset'}):
        return None
    refs, angle, offset = args.get('references'), args.get('angle', 0.), args.get('offset', 0.)
    if (not isinstance(refs, list) or not 1 <= len(refs) <= 2
            or type(angle) not in (int, float) or not -360. <= angle <= 360.
            or type(offset) not in (int, float) or not -1.e6 <= offset <= 1.e6):
        return None
    ref = refs[0]
    if (not isinstance(ref, dict) or set(ref)-{'kind', 'reference', 'forward'}
            or ref.get('kind') != 'edge' or not isinstance(reference := ref.get('reference'), dict)):
        return None
    entity = _exact_retained_entity(graph, reference, 'edge', retained, solid_stages)
    if entity is None:
        return None
    source, member, hinge = entity
    if not graph.feature_precedes(source, step.id) or hinge.geom_type != cad.GeomType.LINE or not hinge.is_valid:
        return None
    start, end = hinge.position_at(0.), hinge.position_at(1.)
    if not all(_literal_world_vector(tuple(point)) for point in (start, end)) or (end-start).length <= 1.e-8:
        return None
    ray = (end-start).normalized()
    if 'forward' in ref:
        forward = ref['forward']
        if not _literal_world_vector(forward):
            return None
        directed = cad.Vector(forward)
        if directed.length <= 1.e-8 or ray.cross(directed.normalized()).length > 1.e-8:
            return None
        if ray.dot(directed) < 0.:
            ray = -ray
    guide = None
    dependencies = {source}
    if len(refs) == 2:
        guide = _edge_angle_guide(graph, step, refs[1], retained, solid_stages, hinge, member, start, end)
        if guide is None:
            return None
        dependencies.add(guide.source_id)
        perpendicular = cad.Vector(guide.normal)
        if abs(perpendicular.dot(ray)) > 1.e-8:
            return None
    else:
        datum = cad.Vector(0, 0, 1) if abs(ray.Z) < .99 else cad.Vector(1, 0, 0)
        perpendicular = (datum-ray*ray.dot(datum)).normalized()
    if feature_dependencies(step) != dependencies:
        return None
    theta = math.radians(angle)
    normal = perpendicular*math.cos(theta) + ray.cross(perpendicular)*math.sin(theta)
    origin = start + normal*offset
    result = graph.results.get(step.id)
    if (not isinstance(result, cad.Plane)
            or any((actual-expected).length > 1.e-8 for actual, expected in
                   ((result.origin, origin), (result.x_dir, ray), (result.z_dir, normal)))):
        return None
    return RetainedEdgeAnglePlane(step.id, source, member, tuple(start), tuple(end), guide, float(angle),
                                  float(offset), tuple(result.origin), tuple(result.x_dir), tuple(result.z_dir))


def _retained_midplane(graph, step, retained, solid_stages):
    if (step is None or step.kind != 'datum_plane' or step.suppressed or graph.link_issues.get(step.id)
            or step.input_id is not None or set(step.parameters) != {'method', 'references'}
            or step.parameters['method'] != 'midplane'):
        return None
    refs = step.parameters['references']
    if not isinstance(refs, list) or len(refs) != 2:
        return None
    first, second = (_retained_planar_face(graph, step, ref, retained, solid_stages) for ref in refs)
    if first is None or second is None or feature_dependencies(step) != {first.source_id, second.source_id}:
        return None
    p, q = (cad.Vector(face.center) for face in (first,second))
    n, m = (cad.Vector(face.normal) for face in (first,second))
    # Legacy Midplane's dot tolerance admits very small angles. That
    # mathematical bisector is not this exact parallel-face witness.
    if n.cross(m).length > 1.e-8:
        return None
    signed_distance = (q-p).dot(n)
    if not 1.e-8 < abs(signed_distance) <= 1.e6:
        return None
    origin = p+n*(signed_distance/2.)
    result = graph.results.get(step.id)
    if (not isinstance(result,cad.Plane)
            or any((actual-expected).length > 1.e-8 for actual, expected in
                   ((result.origin, origin), (result.x_dir,cad.Vector(first.x_dir)), (result.z_dir,n)))):
        return None
    return RetainedMidplane(step.id, first, second, signed_distance, tuple(result.origin),
                            tuple(result.x_dir), tuple(result.z_dir))


def _retained_three_point_plane(graph, step, retained, solid_stages):
    if (step is None or step.kind != 'datum_plane' or step.suppressed
            or graph.link_issues.get(step.id) or step.input_id is not None):
        return None
    args = step.parameters
    if not {'method', 'references'} <= args.keys() or set(args)-{'method', 'references', 'offset'}:
        return None
    refs, offset = args['references'], args.get('offset', 0.)
    if (args['method'] != 'three_points' or not isinstance(refs, list) or len(refs) != 3
            or type(offset) not in (float, int) or not -1.e6 <= offset <= 1.e6):
        return None
    vertices = []
    for ref in refs:
        if not isinstance(ref, dict):
            return None
        geometry = _exact_retained_entity(graph, ref, 'vertex', retained, solid_stages)
        if geometry is None:
            return None
        source, member, vertex = geometry
        if not graph.feature_precedes(source, step.id):
            return None
        xyz = tuple(vertex.center())
        if not _literal_world_vector(xyz):
            return None
        try:
            picked = point_from_selection(ref, graph.results, graph.body_names)
        except (ValueError, RuntimeError, TypeError, IndexError, KeyError):
            return None
        if tuple(picked) != xyz:
            return None
        vertices.append(RetainedPlaneVertex(source, member, xyz))
    if feature_dependencies(step) != {vertex.source_id for vertex in vertices}:
        return None
    a, b, c = (cad.Vector(vertex.xyz) for vertex in vertices)
    u, v, w = b-a, c-a, c-b
    lengths = u.length, v.length, w.length
    cross = u.cross(v)
    # Reject triangles whose shortest altitude would make an exact oriented
    # frame unreliable, even when the ordinary construction accepts them.
    scale = max(lengths)
    if min(lengths) <= 1.e-8 or cross.length <= max(1.e-8, scale*scale*1.e-8):
        return None
    x_axis, normal = u.normalized(), cross.normalized()
    origin = a + normal * offset
    result = graph.results.get(step.id)
    if (not isinstance(result, cad.Plane)
            or any((actual-expected).length > 1.e-8 for actual, expected in
                   ((result.origin, origin), (result.x_dir, x_axis), (result.z_dir, normal)))):
        return None
    return RetainedThreePointPlane(step.id, tuple(vertices), float(offset), tuple(result.origin),
                                   tuple(result.x_dir), tuple(result.z_dir))


def _retained_path_plane(graph, step, retained, solid_stages):
    if (step is None or step.kind != 'datum_plane' or step.suppressed
            or graph.link_issues.get(step.id) or step.input_id is not None):
        return None
    args = step.parameters
    mode = set(args) & {'distance','relative'}
    if (args.get('method') != 'plane_along_path' or len(mode) != 1
            or set(args)-{'method','references','path_v2',*mode}
            or ('path_v2' in args and args['path_v2'] is not True)):
        return None
    (mode,) = mode
    refs = args.get('references')
    if not isinstance(refs,list) or len(refs) != 2 or not all(isinstance(r,dict) for r in refs):
        return None
    rail = _exact_retained_entity(graph,refs[0],'edge',retained,solid_stages)
    start = _exact_retained_entity(graph,refs[1],'vertex',retained,solid_stages)
    if rail is None or start is None or rail[:2] != start[:2]:
        return None
    source,member,edge = rail
    if not graph.feature_precedes(source,step.id) or feature_dependencies(step) != {source}:
        return None
    body = _members(graph,source)
    if body is None or member not in body:
        return None
    try:
        witness = retained_native_path_frame(edge,start[2],body[member].location,mode,args[mode])
    except (ValueError,TypeError,RuntimeError,OverflowError):
        return None
    result = graph.results.get(step.id)
    if witness is None or not isinstance(result,cad.Plane):
        return None
    origin,x,normal,length = witness
    if any((actual-expected).length > 1.e-8 for actual, expected in
           ((result.origin,origin),(result.x_dir,x),(result.z_dir,normal))):
        return None
    return RetainedPathPlane(step.id,source,member,tuple(start[2].center()),edge.geom_type.name,
                             mode,float(args[mode]),length,tuple(result.origin),tuple(result.x_dir),tuple(result.z_dir))


def _retained_offset_plane(graph, step, retained, solid_stages, points):
    if step is None or step.kind != 'datum_plane' or step.suppressed or graph.link_issues.get(step.id):
        return None
    args = step.parameters
    if (step.input_id is not None or args.get('method') not in ('offset', OFFSET_TO_OBJECT)
            or set(args) - {'method', 'references', 'offset'}):
        return None
    to_object = args['method'] == OFFSET_TO_OBJECT
    refs = args.get('references')
    if (not isinstance(refs, list) or len(refs) != 1 + to_object
            or not all(isinstance(ref, dict) for ref in refs)):
        return None
    support = _retained_planar_face(graph, step, refs[0], retained, solid_stages)
    if support is None:
        return None
    source_id = support.source_id
    offset = args.get('offset', 0.)
    if type(offset) not in (int, float) or not -1.e6 <= offset <= 1.e6:
        return None
    target_id, location = None, None
    if to_object:
        target_id = refs[1].get('feature_id')
        if (set(refs[1]) != {'kind', 'feature_id'} or refs[1]['kind'] != 'datum_point'
                or not isinstance(target_id, str) or target_id not in points
                or not graph.feature_precedes(target_id, step.id)):
            return None
        target = graph.results.get(target_id)
        if not isinstance(target, cad.Vector) or tuple(target) != points[target_id].xyz:
            return None
        location = tuple(target)
    dependencies = {source_id} if location is None else {source_id, target_id}
    if feature_dependencies(step) != dependencies:
        return None
    center, normal = cad.Vector(support.center), cad.Vector(support.normal)
    signed_station = offset if location is None else (cad.Vector(location)-center).dot(normal)+offset
    origin = center + normal * signed_station
    result = graph.results.get(step.id)
    if (not isinstance(result, cad.Plane)
            or any((actual - expected).length > 1.e-8 for actual, expected in
                   ((result.origin, origin), (result.x_dir, cad.Vector(support.x_dir)), (result.z_dir, normal)))):
        return None
    return RetainedOffsetPlane(step.id, source_id, support.member_id, support.center, support.normal, offset,
                               target_id, location, tuple(result.origin), tuple(result.x_dir))


def independent_suffix(graph, saved, retained=()):
    """Allow bounded independent body moves and exact retained-member sketches."""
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
    movable = set(stock)
    suffix = tuple(graph.features[past+1:])
    if not 1 <= len(suffix) <= 12:
        return None
    prior_solid = saved.id
    moves = []
    datums = set()
    projections = []
    face_pads = []
    solid_stages = {saved.id}
    prefix_datums = set()
    retained_points = []
    retained_axes = []
    angle_planes, offset_planes, midplanes, three_point_planes, edge_angle_planes, path_planes = [], [], [], [], [], []
    for index, step in enumerate(suffix):
        if face_pads and step.id == face_pads[-1].pad_id:
            # The immediately preceding sketch certified this exact pad.
            continue
        if step.suppressed or step.id not in graph.results or graph.link_issues.get(step.id):
            return None
        args = step.parameters
        if step.kind == 'datum_plane':
            if _literal_world_datum(graph, step):
                datums.add(step.id)
            elif angle_planes or offset_planes or midplanes or three_point_planes or edge_angle_planes or path_planes:
                return None
            elif args.get('method') == ANGLE_PLANE:
                plane = _retained_angle_plane(graph, step, {proof.step_id for proof in retained_axes})
                if plane is not None:
                    angle_planes.append(plane)
                else:
                    plane = _retained_edge_angle_plane(graph, step, retained, solid_stages)
                    if plane is None:
                        return None
                    edge_angle_planes.append(plane)
            elif args.get('method') == 'midplane':
                plane = _retained_midplane(graph, step, retained, solid_stages)
                if plane is None:
                    return None
                midplanes.append(plane)
            elif args.get('method') == 'three_points':
                plane = _retained_three_point_plane(graph, step, retained, solid_stages)
                if plane is None:
                    return None
                three_point_planes.append(plane)
            elif args.get('method') == 'plane_along_path':
                plane = _retained_path_plane(graph, step, retained, solid_stages)
                if plane is None:
                    return None
                path_planes.append(plane)
            else:
                points = {proof.step_id: proof for proof in retained_points}
                plane = _retained_offset_plane(graph, step, retained, solid_stages, points)
                if plane is None:
                    return None
                offset_planes.append(plane)
            continue
        if step.kind == 'datum_point':
            point = _retained_datum_point(graph, step, retained, solid_stages)
            if point is None or retained_points:
                return None
            retained_points.append(point)
            continue
        if step.kind == 'datum_axis':
            axis = _retained_datum_axis(graph, step, retained, solid_stages)
            if axis is None or retained_axes:
                return None
            retained_axes.append(axis)
            continue
        if step.kind == 'planar_sketch':
            prefix_datum = _fixed_prefix_datum(graph, saved, step)
            # An angle plane has its own live-axis proof and is replayed
            # independently before accepting the linked profile and pad.
            frames = datums | {plane.step_id for plane in (*angle_planes, *offset_planes, *midplanes, *three_point_planes, *edge_angle_planes, *path_planes)}
            if prefix_datum is not None:
                frames.add(prefix_datum)
                prefix_datums.add(prefix_datum)
            next_step = suffix[index+1] if index+1 < len(suffix) else None
            if (next_step is not None and next_step.kind == 'extrude'
                    and next_step.input_id == step.id):
                if len(face_pads) >= 2:
                    return None
                pad = retained_face_pad(graph, step, next_step, retained, solid_stages, frames, prior_solid)
                if pad is None or any(existing.body_id == pad.body_id for existing in face_pads):
                    return None
                face_pads.append(pad)
                prior_solid = pad.pad_id
                solid_stages.add(prior_solid)
                movable.add(pad.body_id)
                continue
            projection = retained_projection(graph, step, retained, solid_stages, frames)
            if projection is None or len(projections) >= 4:
                return None
            projections.append(projection)
            continue
        if _literal_independent_move(step, prior_solid, movable) is None:
            return None
        moves.append(step)
        prior_solid = step.id
        solid_stages.add(prior_solid)
    # A sketch/pad chain must end in a proved consumer, not unrelated
    # trailing construction or a model step with unchecked dependencies.
    carriers = {proof.frame_id for proof in projections} | {proof.carrier for proof in face_pads}
    if any(proof.step_id not in carriers for proof in (*offset_planes, *midplanes, *three_point_planes, *edge_angle_planes, *path_planes)):
        return None
    reviewed_datums = {datum.step_id for datum in (*retained_points, *retained_axes, *angle_planes, *offset_planes, *midplanes, *three_point_planes, *edge_angle_planes, *path_planes)}
    end = next((step.id for step in reversed(suffix) if step.id not in reviewed_datums), None)
    if face_pads and end != face_pads[-1].pad_id:
        return None
    if not face_pads and projections and end != projections[-1].sketch_id:
        return None
    if not (moves or projections or face_pads or retained_points or retained_axes) or graph.latest_solid_id != prior_solid:
        return None
    return StockSuffix(suffix, tuple(moves), stock, tuple(projections), tuple(face_pads),
                       tuple(sorted(prefix_datums)), tuple(retained_points), tuple(retained_axes),
                       tuple(angle_planes), tuple(offset_planes), tuple(midplanes), tuple(three_point_planes),
                       tuple(edge_angle_planes), tuple(path_planes))


def _members(graph, identity):
    solids = tuple(graph.results[identity].solids())
    names = graph.body_names[identity]
    if len(set(names)) != len(names) or len(names) != len(solids):
        return None
    return dict(zip(names,solids,strict=True))


def _same_retained_location(graph, candidate, source, member):
    old, new = (_members(model, source) for model in (graph, candidate))
    return (old is not None and new is not None and member in old and member in new
            and old[member].location == new[member].location)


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
    if not all(_verify_retained_datum(graph, candidate, proof, _retained_datum_axis)
               for proof in plan.retained_axes):
        return False
    if not all(_retained_angle_plane(model, model.feature_step(proof.step_id), {proof.axis_id}) == proof
               for proof in plan.angle_planes for model in (graph, candidate)):
        return False
    if not _verify_solid_stages(graph, candidate, saved.id, plan, previous_slots, current_slots):
        return False
    points = {proof.step_id: proof for proof in plan.retained_points}
    for proof in plan.offset_planes:
        models = graph, candidate
        if not all(_retained_offset_plane(model, model.feature_step(proof.step_id),
                                          {proof.member_id}, {proof.source_id}, points) == proof for model in models):
            return False
        if not _same_retained_location(graph,candidate,proof.source_id,proof.member_id):
            return False
    for proof in plan.midplanes:
        models = graph, candidate
        faces = proof.first, proof.second
        stages = {face.source_id for face in faces}
        members = {face.member_id for face in faces}
        if (not members <= retained or not all(
                _retained_midplane(model, model.feature_step(proof.step_id), members, stages) == proof
                for model in models)
                or not all(_same_retained_location(graph,candidate,face.source_id,face.member_id) for face in faces)):
            return False
    for proof in plan.three_point_planes:
        stages = {vertex.source_id for vertex in proof.vertices}
        members = {vertex.member_id for vertex in proof.vertices}
        if (not members <= retained or not all(
                _retained_three_point_plane(model, model.feature_step(proof.step_id), members, stages) == proof
                for model in (graph, candidate))
                or not all(_same_retained_location(graph, candidate, vertex.source_id, vertex.member_id)
                           for vertex in proof.vertices)):
            return False
    for proof in plan.edge_angle_planes:
        stages = {proof.source_id}
        if proof.guide is not None:
            stages.add(proof.guide.source_id)
        if (proof.member_id not in retained or not all(
                _retained_edge_angle_plane(model, model.feature_step(proof.step_id), {proof.member_id}, stages) == proof
                for model in (graph, candidate))
                or not all(_same_retained_location(graph, candidate, source, proof.member_id) for source in stages)):
            return False
    for proof in plan.path_planes:
        if (proof.member_id not in retained or not all(
                _retained_path_plane(model,model.feature_step(proof.step_id),{proof.member_id},{proof.source_id}) == proof
                for model in (graph,candidate))
                or not _same_retained_location(graph,candidate,proof.source_id,proof.member_id)):
            return False
    for step in plan.steps:
        if step.kind == 'datum_plane':
            a,b = graph.results[step.id],candidate.results[step.id]
            if not isinstance(b,cad.Plane) or a.location != b.location:
                return False
    if not all(verify_projection(graph, candidate, proof) for proof in plan.projections):
        return False
    return all(_verify_retained_datum(graph, candidate, proof, _retained_datum_point)
               for proof in plan.retained_points)


def _verify_solid_stages(graph, candidate, initial, plan, old_slots, new_slots):
    # Rebuild the membership witness in Timeline order. A move after a
    # pad must not be checked against the earlier, pre-pad body set.
    movable = set(plan.stock)
    names = [movable | set(old_slots), movable | set(new_slots)]
    models = graph, candidate
    previous = tuple(_members(model, initial) for model in models)
    if any(bodies is None or set(bodies) != expect for bodies, expect in zip(previous, names, strict=True)):
        return False
    equal_by_location = {}

    def exact_independent_bodies(before, after):
        for member in movable:
            a, b = before[member], after[member]
            left, right = a.wrapped, b.wrapped
            witness = id(left), id(right)
            if witness not in equal_by_location:
                unchanged = a.is_same(b) or _exact_shape_without_display_mesh(a) == _exact_shape_without_display_mesh(b)
                # Retain OCC handles for as long as their identities are cached.
                equal_by_location[witness] = (unchanged, left, right)
            if not equal_by_location[witness][0]:
                return False
        return True

    if not exact_independent_bodies(*previous):
        return False
    pads = {proof.pad_id: proof for proof in plan.face_pads}
    moves = {step.id for step in plan.moving_steps}
    prior_id = initial
    for step in plan.steps:
        pose = None
        if step.id in pads:
            proof = pads.pop(step.id)
            if (proof.base_id != prior_id or any(proof.body_id in members for members in names)
                    or not verify_face_pad(graph, candidate, proof, _exact_shape_without_display_mesh)):
                return False
            for members in names:
                members.add(proof.body_id)
            # The body is a move target only after this stage is proved.
            movable.add(proof.body_id)
            moving = set()
        elif step.id in moves:
            moves.remove(step.id)
            motion = _literal_independent_move(step, prior_id, movable)
            if motion is None:
                return False
            moving, pose = motion
        else:
            continue
        following = tuple(_members(model, step.id) for model in models)
        for before, after, expect in zip(previous, following, names, strict=True):
            if (after is None or set(after) != expect
                    or any(not before[member].is_same(after[member]) for member in before.keys() - moving)):
                return False
            if pose is not None and any(pose[1]):
                # Reconstruct the authored world-pivot transform on an
                # independent copy. Equal volume or matching IDs alone
                # cannot certify the orientation of a moved solid.
                for member in moving:
                    expected = move_copy(before[member], *pose)
                    if _exact_shape_without_display_mesh(expected) != _exact_shape_without_display_mesh(after[member]):
                        return False
        if not exact_independent_bodies(*following):
            return False
        previous = following
        prior_id = step.id
    return not pads and not moves and prior_id == graph.latest_solid_id
