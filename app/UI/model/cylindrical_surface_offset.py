"""Native normal offset of one analytic cylindrical face with verified simple trims."""

import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeOffsetShape
from OCP.TopAbs import TopAbs_FACE, TopAbs_SHELL
from OCP.TopoDS import TopoDS

from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.surface_body import CYLINDER_OFFSET_KIND, SurfaceBody, _MAX_OFFSET_MM

_TOLERANCE = 1.e-7
_FRACTIONS = (0., .25, .5, .75, 1.)


def _same_points(a, b):
    return any(all((p - q).length <= _TOLERANCE for p, q in zip(a, order)) for order in (b, b[::-1]))


def _exact_edge_set(face, samples, full):
    outer = list(face.outer_wire().edges())
    edges = list(face.edges())
    if (len(edges) != len(samples) or len(outer) != 4 or not face.outer_wire().is_closed or face.inner_wires()
            or not all(any(candidate.is_same(edge) for candidate in outer) for edge in edges)):
        return False
    pairs = [{i for i, edge in enumerate(edges) if edge.geom_type == kind
              and (kind != cad.GeomType.CIRCLE or edge.is_closed == full)
              and _same_points(points, tuple(edge.position_at(t) for t in _FRACTIONS))}
             for kind, points in samples]
    if any(len(group) != 1 for group in pairs) or len(set.union(*pairs)) != len(samples):
        return False
    if full:
        line = next(edge for edge in edges if edge.geom_type == cad.GeomType.LINE)
        return BRep_Tool.IsClosed_s(line.wrapped, face.wrapped)
    return True


def cylindrical_rectangle(face):
    """Identify a full cylindrical band or an angular/axial rectangular sector."""
    if (not isinstance(face, cad.Face) or not face.is_valid or face.geom_type != cad.GeomType.CYLINDER
            or face.inner_wires() or not math.isfinite(face.area) or face.area <= 1.e-9):
        raise ValueError('Choose one cylindrical side without holes or caps.')
    surface = BRepAdaptor_Surface(face.wrapped, True)
    cylinder = surface.Cylinder()
    u0, u1 = surface.FirstUParameter(), surface.LastUParameter()
    v0, v1 = surface.FirstVParameter(), surface.LastVParameter()
    radius = cylinder.Radius()
    if (not all(math.isfinite(x) for x in (u0, u1, v0, v1, radius)) or radius <= _TOLERANCE
            or not 1.e-5 <= u1 - u0 <= math.tau + 1.e-9 or v1 - v0 <= _TOLERANCE):
        raise ValueError('Cylindrical Offset requires finite nondegenerate angular and axial trims.')
    full = math.isclose(u1 - u0, math.tau, rel_tol=0., abs_tol=1.e-9)
    def point(u, v):
        return cad.Vector(surface.Value(u, v).Coord())

    samples = [(cad.GeomType.CIRCLE, tuple(point(u0 + t * (u1 - u0), v) for t in _FRACTIONS))
               for v in (v0, v1)]
    samples.extend((cad.GeomType.LINE, tuple(point(u, v0 + t * (v1 - v0)) for t in _FRACTIONS))
                   for u in ((u0,) if full else (u0, u1)))
    if (not math.isclose(face.area, radius * (u1 - u0) * (v1 - v0), rel_tol=1.e-9, abs_tol=1.e-9)
            or not _exact_edge_set(face, samples, full)):
        raise ValueError('Cylindrical Offset supports only two circular rim trims and straight axial boundaries.')
    probes = tuple(point(u0 + t * (u1 - u0), v0 + .41 * (v1 - v0)) for t in (.19, .51, .79))
    return cylinder, samples, full, radius * (u1 - u0) * (v1 - v0), probes


def cylindrical_offset(face, distance):
    cylinder, trims, full, original_area, probes = cylindrical_rectangle(face)
    if type(distance) not in (int, float) or not math.isfinite(distance) or abs(distance) > _MAX_OFFSET_MM:
        raise ValueError('Cylindrical Offset needs a finite signed distance.')
    axis = cad.Vector(cylinder.Axis().Direction().Coord())
    origin = cad.Vector(cylinder.Location().Coord())
    def radial(point):
        return (point - origin - axis * (point - origin).dot(axis)).normalized()

    normal = face.normal_at(probes[1])
    sign = 1 if normal.dot(radial(probes[1])) > 0. else -1
    radius = cylinder.Radius() + sign * distance
    if radius <= _TOLERANCE:
        raise ValueError('The signed offset would collapse the cylindrical radius.')
    copied = BRepBuilderAPI_Copy(face.wrapped, True, False)
    if not copied.IsDone():
        raise ValueError('Could not copy the original cylinder without changing it.')
    result = copied.Shape()
    if distance:
        offset = BRepOffsetAPI_MakeOffsetShape()
        # The simple OCC variant converts the 3-D trim curves to approximated
        # B-splines. Join preserves analytic edge curves on this proven single face.
        offset.PerformByJoin(result, distance, _TOLERANCE)
        if not offset.IsDone():
            raise ValueError('OCC could not offset the exact cylindrical trim.')
        result = offset.Shape()
    if result.IsNull():
        raise ValueError('The cylindrical offset produced no face.')
    if result.ShapeType() == TopAbs_FACE:
        output = cad.Face(TopoDS.Face_s(result))
    elif result.ShapeType() == TopAbs_SHELL and len(faces := cad.Shell(TopoDS.Shell_s(result)).faces()) == 1:
        output = faces[0]
    else:
        raise ValueError('The cylindrical offset did not return a single face.')
    if output.geom_type != cad.GeomType.CYLINDER or not output.is_valid:
        raise ValueError('The offset did not preserve an exact valid cylindrical surface.')
    support = BRepAdaptor_Surface(output.wrapped, True).Cylinder()
    new_axis = cad.Vector(support.Axis().Direction().Coord())
    new_origin = cad.Vector(support.Location().Coord())
    if (axis.cross(new_axis).length > 1.e-10 or (new_origin - origin).cross(axis).length > _TOLERANCE
            or not math.isclose(support.Radius(), radius, rel_tol=1.e-10, abs_tol=1.e-8)):
        raise ValueError('OCC changed the cylindrical axis or did not reach the requested signed radius.')
    transformed = [(kind, tuple(point + radial(point) * (sign * distance) for point in samples))
                   for kind, samples in trims]
    if (not _exact_edge_set(output, transformed, full)
            or not math.isclose(output.area, original_area * radius / cylinder.Radius(),
                                rel_tol=1.e-9, abs_tol=1.e-9)):
        raise ValueError('The offset did not preserve the exact angular and axial trim boundaries.')
    for point in probes:
        moved = point + radial(point) * (sign * distance)
        if (output.distance_to(cad.Vertex(*moved)) > _TOLERANCE
                or output.normal_at(moved).dot(face.normal_at(point)) < 1. - 1.e-9):
            raise ValueError('OCC did not preserve the trimmed side or original normal direction.')
    return SurfaceBody(output, CYLINDER_OFFSET_KIND)


def cylindrical_solid_reference(graph, face_index):
    solid, identity = graph.latest_solid, graph.latest_solid_id
    if solid is None or type(face_index) is not int or not 0 <= face_index < len(faces := solid.faces()):
        raise ValueError('Select one cylindrical side of the solid.')
    cylindrical_rectangle(faces[face_index])
    ref = make_reference(identity, solid, 'face', face_index, graph.body_names.get(identity), body_frame=True)
    if ref.get('version') != 3 or ref.get('body_frame') is not True:
        raise ValueError('The cylindrical face has no unambiguous body-local identity.')
    return identity, ref


def rebuild_cylindrical_offset(source, source_id, settings, names, number):
    if isinstance(source, SurfaceBody) and set(settings) == {'distance'}:
        face = source.face
    elif hasattr(source, 'solids') and source.solids() and set(settings) == {'face', 'distance'}:
        ref = settings['face']
        if (not isinstance(ref, dict) or ref.get('kind') != 'face' or ref.get('version') != 3
                or ref.get('body_frame') is not True):
            raise ValueError('Cylindrical Offset requires a persistent body-local cylindrical face selection.')
        face = source.faces()[resolve_reference(ref, source, source_id, body_names=names)]
    else:
        raise ValueError('Cylindrical Offset requires one exact cylindrical surface or selected solid side.')
    return cylindrical_offset(face, number(settings['distance']))
