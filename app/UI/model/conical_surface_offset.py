"""Analytic cone offsets for native straight-generator and circular rim trims."""
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Cone, gp_Vec

from UI.model.cylindrical_surface_offset import _exact_edge_set, _FRACTIONS, _TOLERANCE
from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.surface_body import CONE_OFFSET_KIND, SurfaceBody, _MAX_OFFSET_MM


def conical_sector(face):
    """Prove two circular rims and either a full seam or two generators."""
    if (not isinstance(face, cad.Face) or not face.is_valid or face.geom_type != cad.GeomType.CONE
            or face.inner_wires() or not math.isfinite(face.area) or face.area <= 1.e-9):
        raise ValueError('Choose one conical side without holes or caps.')
    adaptor = BRepAdaptor_Surface(face.wrapped, True)
    cone = adaptor.Cone()
    u0, u1 = adaptor.FirstUParameter(), adaptor.LastUParameter()
    v0, v1 = adaptor.FirstVParameter(), adaptor.LastVParameter()
    radii = tuple(cone.RefRadius() + v * math.sin(cone.SemiAngle()) for v in (v0, v1))
    if (not all(math.isfinite(v) for v in (u0, u1, v0, v1, *radii)) or min(radii) <= _TOLERANCE
            or not 1.e-5 <= u1 - u0 <= math.tau + 1.e-9 or v1 - v0 <= _TOLERANCE):
        raise ValueError('Conical Offset needs finite trims away from the apex.')
    full = math.isclose(u1 - u0, math.tau, rel_tol=0., abs_tol=1.e-9)

    def point(u, v):
        return cad.Vector(adaptor.Value(u, v).Coord())

    samples = [(cad.GeomType.CIRCLE, tuple(point(u0 + f * (u1 - u0), v) for f in _FRACTIONS))
               for v in (v0, v1)]
    samples += [(cad.GeomType.LINE, tuple(point(u, v0 + f * (v1 - v0)) for f in _FRACTIONS))
                for u in ((u0,) if full else (u0, u1))]
    expected = (u1 - u0) * (v1 - v0) * sum(radii) / 2.
    if not _exact_edge_set(face, samples, full) or not math.isclose(face.area, expected, rel_tol=1.e-9, abs_tol=1.e-9):
        raise ValueError('Choose complete circular trims and straight generators without extra cuts.')
    probes = tuple(point(u0 + f * (u1 - u0), v0 + .41 * (v1 - v0)) for f in (.19, .51, .79))
    return cone, (u0, u1, v0, v1), radii, samples, full, probes


def conical_offset(face, distance):
    cone, (u0, u1, v0, v1), radii, samples, full, probes = conical_sector(face)
    if type(distance) not in (int, float) or not -_MAX_OFFSET_MM <= distance <= _MAX_OFFSET_MM:
        raise ValueError('The conical offset must be finite and in range.')
    origin = cad.Vector(cone.Location().Coord())
    axis = cad.Vector(cone.Axis().Direction().Coord())
    sine, cosine = math.sin(cone.SemiAngle()), math.cos(cone.SemiAngle())

    def outward(point):
        ray = point - origin
        radial = (ray - axis * ray.dot(axis)).normalized()
        return radial * cosine - axis * sine

    sign = 1 if face.normal_at(probes[1]).dot(outward(probes[1])) > 0. else -1
    signed = sign * distance
    change = signed * cosine
    if min(radii) + change <= _TOLERANCE:
        raise ValueError('This offset would collapse a rim at the apex.')
    reference = cone.RefRadius() + change
    shift = v0 if reference < 0. else 0.
    position = cone.Position()
    position.Translate(gp_Vec(*tuple(axis * (-signed * sine + shift * cosine))))
    support = gp_Cone(position, cone.SemiAngle(), reference + shift * sine)
    builder = BRepBuilderAPI_MakeFace(support, u0, u1, v0 - shift, v1 - shift)
    if not builder.IsDone():
        raise ValueError('Could not offset the exact conical surface.')
    output = cad.Face(builder.Face())
    shifted = [(kind, tuple(point + outward(point) * signed for point in points)) for kind, points in samples]
    expected = (u1 - u0) * (v1 - v0) * (sum(radii) + 2. * change) / 2.
    if (not output.is_valid or output.geom_type != cad.GeomType.CONE or not _exact_edge_set(output, shifted, full)
            or not math.isclose(output.area, expected, rel_tol=1.e-9, abs_tol=1.e-9)):
        raise ValueError('The conical offset changed the intended exact trims.')
    probe = probes[1] + outward(probes[1]) * signed
    if output.normal_at(probe).dot(outward(probe)) * sign < 0.:
        output = cad.Face(TopoDS.Face_s(output.wrapped.Reversed()))
    if any(output.distance_to(cad.Vertex(*(point + outward(point) * signed))) > _TOLERANCE
           or output.normal_at(point + outward(point) * signed).dot(face.normal_at(point)) < 1. - 1.e-8
           for point in probes):
        raise ValueError('The conical offset did not preserve the requested normal direction.')
    return output


def conical_solid_reference(graph, face_index):
    solid, identity = graph.latest_solid, graph.latest_solid_id
    if solid is None or type(face_index) is not int or not 0 <= face_index < len(faces := solid.faces()):
        raise ValueError('Select one conical side of the solid.')
    conical_sector(faces[face_index])
    ref = make_reference(identity, solid, 'face', face_index, graph.body_names.get(identity), body_frame=True)
    if ref.get('version') != 3 or ref.get('body_frame') is not True:
        raise ValueError('The conical face has no unambiguous body-local identity.')
    return identity, ref


def rebuild_conical_offset(source, source_id, settings, names, number):
    if isinstance(source, SurfaceBody) and set(settings) == {'distance'}:
        face = source.face
    elif hasattr(source, 'solids') and source.solids() and set(settings) == {'face', 'distance'}:
        ref = settings['face']
        if (not isinstance(ref, dict) or ref.get('kind') != 'face' or ref.get('version') != 3
                or ref.get('body_frame') is not True):
            raise ValueError('Conical Offset needs a persistent body-local face selection.')
        face = source.faces()[resolve_reference(ref, source, source_id, body_names=names)]
    else:
        raise ValueError('Conical Offset needs one exact conical surface or solid side.')
    return SurfaceBody(conical_offset(face, number(settings['distance'])), CONE_OFFSET_KIND)
