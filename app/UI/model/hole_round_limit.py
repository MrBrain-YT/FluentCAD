"""Bounded exact Hole ending on the near surface of a round model body."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.cylinder_translation_contact import certified_cylinder
from UI.model.operation_geometry import extrusion_target
from UI.model.solid_sweep_linear import full_sphere_tool


ROUND_HOLE_LIMIT = 'round_hole_limit'
ROUND_HOLE_LIMIT_ARCHIVE = 270


def is_round_limit_face(face):
    return face.geom_type in (cad.GeomType.SPHERE, cad.GeomType.CYLINDER, cad.GeomType.CONE, cad.GeomType.TORUS)


def _reference_geometry(ref):
    if isinstance(ref, dict) and ref.get('version') == 3:
        ref = ref.get('local')
    return ref.get('geometry') if isinstance(ref, dict) else None


def is_round_limit_selection(target, shape=None):
    if not isinstance(target, dict) or target.get('kind') != 'face':
        return False
    if 'reference' in target:
        return _reference_geometry(target['reference']) in ('SPHERE', 'CYLINDER', 'CONE', 'TORUS')
    index = target.get('index')
    if shape is None or type(index) is not int:
        return False
    faces = shape.faces()
    return 0 <= index < len(faces) and is_round_limit_face(faces[index])


def uses_round_hole_limit(parameters):
    target = parameters.get('depth_target')
    if ROUND_HOLE_LIMIT not in parameters:
        if isinstance(target, dict) and _reference_geometry(target.get('reference')) in ('SPHERE', 'CYLINDER', 'CONE', 'TORUS'):
            raise ValueError('A round Hole depth limit needs an exact round end setting.')
        return False
    if (parameters[ROUND_HOLE_LIMIT] is not True or not isinstance(target, dict)
            or target.get('kind') != 'face'
            or _reference_geometry(target.get('reference')) not in ('SPHERE', 'CYLINDER', 'CONE', 'TORUS')):
        raise ValueError('Invalid round Hole depth limit.')
    return True


@dataclass(frozen=True)
class RoundHoleEnd:
    body: cad.Solid
    face: cad.Face
    center: cad.Vector
    radius: float
    axis: cad.Vector | None = None
    half_height: float = 0.
    slope: float = 0.
    major_radius: float = 0.


def _certified_frustum(body, face):
    """Certify a full capped native frustum, not a conical patch or tube."""
    if not body.is_valid or len(body.faces()) != 3 or face.inner_wires():
        return None
    surface = BRepAdaptor_Surface(face.wrapped, True)
    if not math.isclose(surface.LastUParameter() - surface.FirstUParameter(), math.tau, abs_tol=1.e-9):
        return None
    cone = surface.Cone()
    axis = cad.Vector(cone.Axis().Direction().Coord())
    rims = [edge for edge in face.edges() if edge.geom_type == cad.GeomType.CIRCLE and edge.is_closed]
    if len(rims) != 2 or len(face.edges()) != 3:
        return None
    rims.sort(key=lambda edge: edge.arc_center.dot(axis))
    first, last = rims
    start, finish = first.arc_center, last.arc_center
    height = (finish - start).dot(axis)
    a, b = first.radius, last.radius
    if (not all(1.e-5 < value <= 1.e6 for value in (height, a, b))
            or (finish - start).cross(axis).length > 1.e-7 or abs(b - a) <= 1.e-6):
        return None
    slope = (b - a) / height
    if not math.isclose(slope, math.tan(cone.SemiAngle()), rel_tol=1.e-9, abs_tol=1.e-10):
        return None
    cap_faces = [cap for cap in body.faces() if cap.geom_type == cad.GeomType.PLANE]
    if len(cap_faces) != 2:
        return None
    used = set()
    for cap in cap_faces:
        edges = cap.edges()
        if len(edges) != 1 or cap.inner_wires() or abs(abs(cap.normal_at().dot(axis)) - 1.) > 1.e-10:
            return None
        matched = [i for i, rim in enumerate(rims) if edges[0].is_same(rim)]
        if (len(matched) != 1 or matched[0] in used
                or not math.isclose(cap.area, math.pi * edges[0].radius ** 2, rel_tol=1.e-9)):
            return None
        used.add(matched[0])
    area = math.pi * (a + b) * math.hypot(height, b - a)
    volume = math.pi * height / 3. * (a*a + a*b + b*b)
    if (not math.isclose(face.area, area, rel_tol=1.e-9)
            or not math.isclose(body.volume, volume, rel_tol=1.e-9)):
        return None
    return RoundHoleEnd(body, face, (start + finish) * .5, (a + b) * .5, axis, height * .5, slope)


def _certified_torus(body, face):
    if not body.is_valid or len(body.faces()) != 1 or face.inner_wires():
        return None
    adaptor = BRepAdaptor_Surface(face.wrapped, True)
    if any(not math.isclose(span, math.tau, abs_tol=1.e-9) for span in (
            adaptor.LastUParameter() - adaptor.FirstUParameter(),
            adaptor.LastVParameter() - adaptor.FirstVParameter())):
        return None
    surface = adaptor.Torus()
    major, minor = surface.MajorRadius(), surface.MinorRadius()
    center = cad.Vector(surface.Location().Coord())
    if (not 1.e-5 < minor < major - 1.e-5 <= 1.e6
            or not all(math.isfinite(value) for value in center)
            or not math.isclose(face.area, 4. * math.pi ** 2 * major * minor, rel_tol=1.e-9)
            or not math.isclose(body.volume, 2. * math.pi ** 2 * major * minor ** 2, rel_tol=1.e-9)):
        return None
    axis = cad.Vector(surface.Axis().Direction().Coord())
    return RoundHoleEnd(body, face, center, minor, axis, major_radius=major)


def resolve_hole_limit(selection, shape, feature_id=None, body_names=None, results=None, *, exact_round=False):
    target = extrusion_target(selection, shape, feature_id, body_names, results)
    if not exact_round:
        return target
    if not isinstance(target, tuple) or len(target) != 2:
        raise ValueError('Select the round end face again.')
    body, face = target
    if face.geom_type == cad.GeomType.SPHERE and (sphere := full_sphere_tool(body)):
        center, radius = sphere
        return RoundHoleEnd(body, face, center, radius)
    if face.geom_type == cad.GeomType.CYLINDER and (cylinder := certified_cylinder(body)):
        return RoundHoleEnd(body, face, cad.Vector(cylinder.center), cylinder.radius,
                            cad.Vector(cylinder.axis), cylinder.half_height)
    if face.geom_type == cad.GeomType.CONE and (frustum := _certified_frustum(body, face)):
        return frustum
    if face.geom_type == cad.GeomType.TORUS and (torus := _certified_torus(body, face)):
        return torus
    raise ValueError('Choose a complete sphere, cylinder side, capped truncated cone side or ring torus.')


def _same_end_surface(face, target, tol):
    if face.geom_type != target.face.geom_type:
        return False
    support = BRepAdaptor_Surface(face.wrapped, True)
    if target.axis is None:
        sphere = support.Sphere()
        return (abs(sphere.Radius() - target.radius) <= tol
                and (cad.Vector(sphere.Location().Coord()) - target.center).length <= tol)
    if target.major_radius:
        torus = support.Torus()
        return (abs(torus.MajorRadius() - target.major_radius) <= tol
                and abs(torus.MinorRadius() - target.radius) <= tol
                and (cad.Vector(torus.Location().Coord()) - target.center).length <= tol
                and cad.Vector(torus.Axis().Direction().Coord()).cross(target.axis).length <= 1.e-10)
    if target.slope:
        cone = support.Cone()
        original = BRepAdaptor_Surface(target.face.wrapped, True).Cone()
        axis = cad.Vector(cone.Axis().Direction().Coord())
        align = axis.dot(target.axis)
        return (abs(abs(align) - 1.) <= 1.e-10
                and abs(math.tan(cone.SemiAngle()) * align - target.slope) <= 1.e-9
                and (cad.Vector(cone.Apex().Coord()) - cad.Vector(original.Apex().Coord())).length <= tol)
    cylinder = support.Cylinder()
    axis = cad.Vector(cylinder.Axis().Direction().Coord())
    point = cad.Vector(cylinder.Location().Coord())
    return (abs(cylinder.Radius() - target.radius) <= tol and axis.cross(target.axis).length <= 1.e-10
            and (point - target.center).cross(target.axis).length <= tol)


def validate_round_head_clearance(drilling_plane, head_radius, head_depth, target):
    # Keep the complete head clear of the round stop.
    direction = drilling_plane.z_dir
    delta = target.center - drilling_plane.origin
    center_depth = delta.dot(direction)
    if target.major_radius:
        radial = (delta - center_depth * direction).length
        nearest = max(0., abs(radial - target.major_radius) - head_radius)
        if nearest > target.radius:
            return
        reach = math.sqrt(max(0., (target.radius - nearest) * (target.radius + nearest)))
    elif target.axis is None:
        lateral = (delta - center_depth * direction).length
        nearest = max(0., lateral - head_radius)
        if nearest > target.radius:
            return
        reach = math.sqrt(max(0., (target.radius - nearest) * (target.radius + nearest)))
    else:
        # Upper bound on the near-side reach across the head.
        station = -delta.dot(target.axis)
        first = max(-target.half_height, station - head_radius)
        last = min(target.half_height, station + head_radius)
        if first > last:
            return
        reach = target.radius + max(first * target.slope, last * target.slope)
    if center_depth - reach <= head_depth + max(2.e-6, target.radius * 1.e-8):
        raise ValueError('The round limit must lie beyond the full counterbore or countersink.')


def cut_to_round_end(profile, drilling_plane, bore_radius, target):
    """Clip the circular drill tool at the first hit, using the actual BREP.

    Prove that the whole drill opening reaches the near side by bounding
    the disk's orthogonal projection. End the temporary cylinder at the
    round body's median slice; this lies inside the entire projection,
    so the exact difference cannot retain a far-side fragment.
    """
    from UI.model.solid_operations import _intersection_area

    normal = drilling_plane.z_dir
    delta = target.center - drilling_plane.origin
    depth = delta.dot(normal)
    radius_bound = target.radius + target.half_height * abs(target.slope)
    tol = max(2.e-6, radius_bound * 1.e-8)
    if not math.isfinite(depth) or depth <= radius_bound + tol:
        raise ValueError('The round limit must be ahead of the entire hole opening.')
    available = target.radius
    if target.major_radius:
        if normal.cross(target.axis).length > min(1.e-12, tol / (16. * max(depth, target.major_radius))):
            raise ValueError('The hole must be parallel to the ring torus axis.')
        radial = abs((delta - normal * depth).length - target.major_radius)
    elif target.axis is None:
        radial = (delta - normal * depth).length
    else:
        axis = target.axis
        if abs(axis.dot(normal)) > min(1.e-12, tol / (16. * max(depth, target.half_height))):
            raise ValueError('The hole must be perpendicular to the axis of the round end body.')
        station = -axis.dot(delta)
        if abs(station) + bore_radius >= target.half_height - tol:
            raise ValueError('The hole opening crosses an end of the round target body.')
        radial = abs(delta.dot(normal.cross(axis)))
        # Bound the whole disk using its worst axial and transverse excursions.
        available += target.slope * station - abs(target.slope) * bore_radius
    if radial + bore_radius >= available - tol:
        raise ValueError('The round face must cover the entire hole opening.')

    prism = cad.Solid.make_cylinder(bore_radius, depth, drilling_plane)
    # Both certified shapes are invariant under this change of seam.
    # Keep the periodic seam on the far side so a bore crossing the
    # original seam or touching a sphere pole does not split the cap.
    if target.major_radius:
        # Use the far azimuth for the periodic seam. The hole footprint
        # lies entirely in one of the annulus's regular sides.
        frame = cad.Plane(target.center, x_dir=(delta - normal * depth), z_dir=normal)
        support = cad.Solid.make_torus(target.major_radius, target.radius, frame)
    elif target.axis is None:
        frame = cad.Plane(target.center, x_dir=normal, z_dir=drilling_plane.x_dir)
        support = cad.Solid.make_sphere(target.radius, frame)
    else:
        frame = cad.Plane(target.center - target.axis * target.half_height, x_dir=normal, z_dir=target.axis)
        if target.slope:
            dr = target.slope * target.half_height
            support = cad.Solid.make_cone(target.radius - dr, target.radius + dr, 2. * target.half_height, frame)
        else:
            support = cad.Solid.make_cylinder(target.radius, 2. * target.half_height, frame)
    clipped = prism.cut(support)
    solids = tuple(clipped.solids()) if isinstance(clipped, cad.Shape) else ()
    if len(solids) != 1 or not solids[0].is_valid:
        raise ValueError('The round end did not produce one continuous hole.')
    tool = solids[0]
    if (abs(_intersection_area(profile, tool) - profile.area) > max(1.e-7, profile.area * 1.e-7)
            or not tol * profile.area < tool.volume < prism.volume - tol * profile.area):
        raise ValueError('The round end did not cover the complete hole opening.')
    opening_faces, end_faces = [], []
    for face in tool.faces():
        if face.geom_type == cad.GeomType.PLANE:
            opening_faces.append(face)
        elif _same_end_surface(face, target, tol):
            end_faces.append(face)
    if (len(opening_faces) != 1 or abs(opening_faces[0].area - profile.area) > max(1.e-7, profile.area * 1.e-7)
            or len(end_faces) != 1):
        raise ValueError('The round end could not be matched to the selected curved face.')
    return tool
