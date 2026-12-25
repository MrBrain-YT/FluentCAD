"""Planes tangent to a finite native cylinder or cone, with optional point incidence."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.gp import gp_Pnt, gp_Vec

from UI.model.geometry_references import resolve_reference


TANGENT_CAD_FACE = 'native_tangent_plane'
TANGENT_FACE_TYPES = frozenset((cad.GeomType.CYLINDER, cad.GeomType.CONE))


@dataclass(frozen=True)
class SurfaceFrame:
    surface: object
    center: cad.Vector
    x_axis: cad.Vector
    y_axis: cad.Vector
    z_axis: cad.Vector
    bounds: tuple
    radius: float
    semi_angle: float

    @classmethod
    def from_face(cls, face):
        if not isinstance(face, cad.Face) or face.geom_type not in TANGENT_FACE_TYPES:
            raise ValueError('Select one cylindrical or conical face for Tangent Plane.')
        surface = BRepAdaptor_Surface(face.wrapped, True)
        cone = face.geom_type == cad.GeomType.CONE
        standard = surface.Cone() if cone else surface.Cylinder()
        axes = standard.Position()
        bounds = (surface.FirstUParameter(), surface.LastUParameter(),
                  surface.FirstVParameter(), surface.LastVParameter())
        if not all(math.isfinite(value) for value in bounds) or min(bounds[1] - bounds[0], bounds[3] - bounds[2]) < 1e-8:
            raise ValueError('This cylindrical or conical face has no finite trim.')
        return cls(surface, cad.Vector(axes.Location().Coord()), cad.Vector(axes.XDirection().Coord()),
                   cad.Vector(axes.YDirection().Coord()), cad.Vector(axes.Direction().Coord()), bounds,
                   standard.RefRadius() if cone else standard.Radius(), standard.SemiAngle() if cone else 0.)

    def at_angle(self, face, angle, offset):
        if not math.isfinite(angle) or not -360. <= angle <= 360.:
            raise ValueError('The tangent plane angle must be between −360° and 360°.')
        u0, u1, v0, v1 = self.bounds
        u_center = (u0 + u1) / 2.
        phase = u_center + math.radians(angle)
        phase -= round((phase - u_center) / math.tau) * math.tau
        return self.at_uv(face, phase, (v0 + v1) / 2., offset)

    def at_uv(self, face, phase, height, offset):
        u0, u1, _, _ = self.bounds
        if not u0 - 1e-8 <= phase <= u1 + 1e-8:
            raise ValueError('This angle puts tangency outside the selected face.')
        if not math.isfinite(offset) or abs(offset) > 1e6:
            raise ValueError('Enter a finite tangent-plane offset.')
        point, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
        self.surface.D1(phase, height, point, du, dv)
        hit, tangent_u, tangent_v = (cad.Vector(item.Coord()) for item in (point, du, dv))
        normal = tangent_u.cross(tangent_v)
        if normal.length <= 1e-9 or tangent_v.length <= 1e-9:
            raise ValueError('The tangent is undefined at this cone tip.')
        normal = normal.normalized()
        radial = self.x_axis * math.cos(phase) + self.y_axis * math.sin(phase)
        if radial.dot(normal) < 0:
            normal = -normal
        if face.distance_to(cad.Vertex(*hit)) > max(1e-7, 1e-9 * max(hit.length, self.radius)):
            raise ValueError('This angle puts tangency outside the selected trimmed face.')
        return cad.Plane(origin=hit + normal * offset, x_dir=tangent_v, z_dir=normal)

    def through(self, face, point, branch):
        if branch not in ('positive', 'negative'):
            raise ValueError('Choose a tangent branch.')
        from_center = point - self.center
        px, py = from_center.dot(self.x_axis), from_center.dot(self.y_axis)
        radial_length = math.hypot(px, py)
        radius_at_point = self.radius + math.tan(self.semi_angle) * from_center.dot(self.z_axis)
        tolerance = max(1e-8, max(radial_length, abs(radius_at_point)) * 1e-9)
        if radial_length <= tolerance or radial_length + tolerance < abs(radius_at_point):
            raise ValueError('This point does not define a tangent plane to the selected face.')
        alpha = math.acos(min(1., max(-1., radius_at_point / radial_length)))
        phase = math.atan2(py, px) + (alpha if branch == 'positive' else -alpha)
        u0, u1, v0, v1 = self.bounds
        center = (u0 + u1) / 2.
        phase -= round((phase - center) / math.tau) * math.tau
        plane = self.at_uv(face, phase, (v0 + v1) / 2., 0.)
        if abs((point - plane.origin).dot(plane.z_dir)) > 1e-7 * max(1., from_center.length):
            raise ValueError('The candidate plane does not pass through the selected point.')
        return plane


def build_native_tangent_plane(kind, args, results, names, number):
    from UI.model.construction_geometry import OFFSET_OBJECT_KINDS, point_from_selection

    from UI.model.surface_construction_axis import SURFACE_CURVED_FACE, SURFACE_TANGENT_PLANE, resolve_curved_surface

    refs = args.get('references')
    mode = args.get('extent')
    independent = args.get('method') == SURFACE_TANGENT_PLANE
    if (kind != 'datum_plane' or mode not in ('angle', 'point') or not isinstance(refs, (list, tuple))
            or len(refs) != (1 if mode == 'angle' else 2) or not refs
            or any(not isinstance(ref, dict) for ref in refs)
            or refs[0].get('kind') != (SURFACE_CURVED_FACE if independent else 'face')):
        raise ValueError('Choose one cylindrical or conical support face and a valid extent.')
    if independent:
        face = resolve_curved_surface(refs[0], results, TANGENT_FACE_TYPES)
    else:
        ref = refs[0].get('reference')
        if not isinstance(ref, dict) or ref.get('kind') != 'face':
            raise ValueError('The tangent plane requires a persistent face reference.')
        source = ref.get('feature_id')
        shape = results.get(source)
        if shape is None or not hasattr(shape, 'faces'):
            raise ValueError('The selected tangent face is unavailable.')
        index = resolve_reference(ref, shape, source, body_names=names.get(source))
        face = shape.faces()[index]
    geometry = SurfaceFrame.from_face(face)
    if mode == 'angle':
        if set(args) - {'method', 'references', 'extent', 'angle', 'offset'}:
            raise ValueError('Invalid tangent-angle options.')
        return geometry.at_angle(face, number(args.get('angle', 0.)), number(args.get('offset', 0.)))
    if set(args) - {'method', 'references', 'extent', 'branch'} or refs[1].get('kind') not in OFFSET_OBJECT_KINDS:
        raise ValueError('Select an associative point for the tangent plane.')
    return geometry.through(face, point_from_selection(refs[1], results, names), args.get('branch', 'positive'))
