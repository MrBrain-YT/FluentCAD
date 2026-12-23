"""Associative exact Surface Extrude termination at planar construction and surface targets."""
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.TopTools import TopTools_ListOfShape

EXTRUDE_TO_OBJECT_ARCHIVE = 465
EXTRUDE_TO_ANGLED_OBJECT_ARCHIVE = 466
EXTRUDE_TO_RULED_TARGET_ARCHIVE = 467
EXTRUDE_TO_SOLID_TARGET_ARCHIVE = 468
EXTRUDE_SOLID_KINDS = ('solid_face', 'angled_solid_face', 'ruled_solid_face')
EXTRUDE_RULED_KINDS = ('ruled_plane', 'ruled_face', 'ruled_solid_face')
EXTRUDE_ANGLED_KINDS = ('angled_plane', 'angled_face', 'angled_solid_face', *EXTRUDE_RULED_KINDS)
EXTRUDE_PLANE_KINDS = ('plane', 'angled_plane', 'ruled_plane')
TARGET_KINDS = (*EXTRUDE_PLANE_KINDS, 'face', 'angled_face', 'ruled_face', *EXTRUDE_SOLID_KINDS)
_PLANE_TOLERANCE = 1.e-9
_CURVE_TOLERANCE = 1.e-7
_MAX_TARGET_EDGES = 128


def extrude_target_reference(kind, identity):
    if (kind not in TARGET_KINDS or not isinstance(identity, str) or not 1 <= len(identity) <= 128
            or not identity.isprintable() or identity != identity.strip()):
        raise ValueError('Choose a saved target plane or one finite planar surface.')
    return {'kind': kind, 'feature_id': identity}


def read_extrude_target_reference(value):
    if not isinstance(value, dict):
        raise ValueError('Choose a saved target plane or one finite planar surface.')
    kind, identity = value.get('kind'), value.get('feature_id')
    common = extrude_target_reference(kind, identity)
    if kind not in EXTRUDE_SOLID_KINDS:
        if set(value) != set(common):
            raise ValueError('Choose a saved target plane or one finite planar surface.')
        return common
    ref = value.get('face')
    if (set(value) != set(common) | {'face'} or not isinstance(ref, dict)
            or set(ref) != {'version', 'kind', 'feature_id', 'body_id', 'body_frame', 'local', 'track_survivors'}
            or ref.get('version') != 3 or ref.get('kind') != 'face' or ref.get('feature_id') != identity
            or not isinstance(ref.get('body_id'), str) or not ref['body_id']
            or ref.get('body_frame') is not True or ref.get('track_survivors') is not False
            or not isinstance(ref.get('local'), dict) or ref['local'].get('version') != 2
            or ref['local'].get('kind') != 'face' or ref['local'].get('feature_id') != identity
            or ref['local'].get('geometry') != 'PLANE'):
        raise ValueError('The solid target needs a persistent, unique body-local planar face.')
    return value


def make_extrude_solid_target(kind, graph, face_index):
    from UI.model.surface_body import planar_face_reference

    source, reference = planar_face_reference(graph, face_index)
    value = {**extrude_target_reference(kind, source), 'face': {**reference, 'track_survivors': False}}
    return read_extrude_target_reference(value)


def resolve_extrude_solid_face(reference, stock, body_names):
    from UI.model.geometry_references import resolve_reference

    read_extrude_target_reference(reference)
    if not hasattr(stock, 'solids') or not stock.solids():
        raise ValueError('The original solid target body is missing.')
    index = resolve_reference(reference['face'], stock, reference['feature_id'], body_names=body_names)
    face = stock.faces()[index]
    if face.geom_type != cad.GeomType.PLANE:
        raise ValueError('The solid target needs a persistent, unique body-local planar face.')
    return face


def _face_covers_curve(face, edge):
    # Common on independent native copies tests the actual trimmed face:
    # a line that exits a concave boundary (or crosses a hole) is split.
    copies = [BRepBuilderAPI_Copy(item.wrapped, True, False) for item in (edge, face)]
    if not all(copy.IsDone() for copy in copies):
        return False
    a, b = TopTools_ListOfShape(), TopTools_ListOfShape()
    a.Append(copies[0].Shape())
    b.Append(copies[1].Shape())
    builder = BRepAlgoAPI_Common()
    builder.SetArguments(a)
    builder.SetTools(b)
    builder.SetNonDestructive(True)
    builder.SetRunParallel(False)
    builder.Build()
    if not builder.IsDone() or builder.Shape().IsNull():
        return False
    common = tuple(cad.Compound(builder.Shape()).edges())
    if len(common) != 1 or common[0].geom_type != edge.geom_type:
        return False
    actual = common[0]
    if (BRep_Tool.Tolerance_s(actual.wrapped) > 5. * _CURVE_TOLERANCE
            or not math.isclose(edge.length, actual.length, rel_tol=1.e-10, abs_tol=_CURVE_TOLERANCE)):
        return False
    a, b = edge.start_point(), edge.end_point()
    c, d = actual.start_point(), actual.end_point()
    return min(max((a-c).length, (b-d).length), max((a-d).length, (b-c).length)) <= _CURVE_TOLERANCE


def _target_geometry(reference, target):
    from UI.model.surface_body import SurfaceBody

    kind = reference['kind']
    face = None
    if kind in EXTRUDE_PLANE_KINDS and isinstance(target, cad.Plane):
        target_origin, target_normal = target.origin, target.z_dir
    elif ((kind in ('face', 'angled_face', 'ruled_face') and isinstance(target, SurfaceBody))
          or (kind in EXTRUDE_SOLID_KINDS and isinstance(target, cad.Face))):
        face = target.face if isinstance(target, SurfaceBody) else target
        if face.geom_type != cad.GeomType.PLANE:
            raise ValueError('Choose a saved target plane or one finite planar surface.')
        if (not face.is_valid or not 1 <= len(face.edges()) <= _MAX_TARGET_EDGES
                or any(BRep_Tool.Tolerance_s(edge.wrapped) > 5. * _CURVE_TOLERANCE for edge in face.edges())):
            raise ValueError('The finite target face exceeds the native trim limits.')
        target_origin, target_normal = face.center(), face.normal_at()
    else:
        raise ValueError('Choose a saved target plane or one finite planar surface.')
    return target_origin, target_normal, face


def target_surface_span(sketch, edges, reference, target):
    target_origin, target_normal, face = _target_geometry(reference, target)
    normal = sketch.plane.z_dir
    if normal.cross(target_normal).length > _PLANE_TOLERANCE:
        raise ValueError('The Surface Extrude target must be parallel to the sketch plane.')
    distance = (target_origin - sketch.plane.origin).dot(normal)
    if not math.isfinite(distance) or not _CURVE_TOLERANCE <= abs(distance) <= 1.e8:
        raise ValueError('The target must have a finite, non-zero separation from the sketch plane.')
    if face is not None:
        location = cad.Location(normal * distance)
        if any(not _face_covers_curve(face, edge.moved(location)) for edge in edges):
            raise ValueError('The complete end curve must lie inside the trimmed target face, outside its holes.')
    return 0., distance


def angled_surface_faces(sketch, edges, reference, target):
    """Return exact ruled surfaces and each generator's end seam span.

    For a line segment, target-plane arrival is affine. Endpoint checks
    therefore certify the whole path, including positive travel with no
    zero crossing and an exactly straight end rim on the target plane.
    """
    ruled = reference['kind'] in EXTRUDE_RULED_KINDS
    if not edges or (not ruled and any(edge.geom_type != cad.GeomType.LINE for edge in edges)):
        raise ValueError('An angled Surface Extrude target requires straight sketch segments.')
    origin, perpendicular, trim = _target_geometry(reference, target)
    normal = sketch.plane.z_dir
    denominator = perpendicular.dot(normal)
    if abs(denominator) < 1.e-5:
        raise ValueError('The sketch normal does not meet the target plane at a usable angle.')

    def station(point):
        return (origin - point).dot(perpendicular) / denominator

    ends, stations = [], []
    curved = {}
    for index, edge in enumerate(edges):
        if edge.geom_type != cad.GeomType.LINE:
            from UI.model.surface_extrude_ruled_target import build_ruled_target_face
            native, terminal, seam, controls = build_ruled_target_face(edge, sketch.plane, station)
            if trim is not None and not _face_covers_curve(trim, terminal):
                raise ValueError('The complete end curve must lie inside the trimmed target face, outside its holes.')
            curved[index] = native, seam
            ends.append(None)
            stations.extend(controls)
            continue
        a, b = edge.start_point(), edge.end_point()
        d_a, d_b = station(a), station(b)
        if not all(math.isfinite(d) and _CURVE_TOLERANCE <= abs(d) <= 1.e8 for d in (d_a, d_b)):
            raise ValueError('Every generator must meet the angled target at finite, non-zero travel.')
        ends.append((a, b, a + normal * d_a, b + normal * d_b, d_a, d_b))
        stations.extend((d_a, d_b))
    if min(stations) < 0. < max(stations):
        raise ValueError('The angled target must lie on one side of the complete sketch chain.')

    faces, seams = [], []
    for index, entry in enumerate(ends):
        if entry is None:
            face, seam = curved[index]
            faces.append(face)
            seams.append(seam)
            continue
        a, b, c, d, d_a, d_b = entry
        if trim is not None and not _face_covers_curve(trim, cad.Edge.make_line(c, d)):
            raise ValueError('The complete end curve must lie inside the trimmed target face, outside its holes.')
        wire = cad.Wire.make_polygon([a, b, d, c], close=True)
        face = cad.Face(wire)
        expected = (b-a).length * (abs(d_a) + abs(d_b)) * .5
        if (face.geom_type != cad.GeomType.PLANE or not face.is_valid or len(face.edges()) != 4
                or not math.isclose(face.area, expected, rel_tol=2.e-9, abs_tol=1.e-8)
                or any(abs((point-origin).dot(perpendicular)) > max(2.e-7, 1.e-13*abs(dist))
                       for point, dist in ((c,d_a),(d,d_b)))):
            raise ValueError('Could not preserve the exact ends of the angled surface.')
        faces.append(face)
        seams.append((b, d-b))
    return tuple(faces), tuple(seams)
