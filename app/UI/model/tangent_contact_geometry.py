"""Finite exact external tangency along one translational degree of freedom."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.TopAbs import TopAbs_EDGE, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.TopTools import TopTools_ListOfShape

from UI.model.conical_surface_offset import conical_sector
from UI.model.cylindrical_surface_offset import cylindrical_rectangle

CONTACT_TOLERANCE = 1.e-6
_ANGULAR_TOLERANCE = 1.e-9
_RAY_TOLERANCE = 1.e-8
MAX_CONTACT_TRAVEL = 1.e6
PLANE = 'plane'
SPHERE = 'sphere'
CYLINDER = 'cylinder'
CONE = 'cone'
ROUND_MODES = ((SPHERE, SPHERE), (SPHERE, CYLINDER), (CYLINDER, SPHERE), (CYLINDER, CYLINDER))
MODES = ((SPHERE, PLANE), (CYLINDER, PLANE), (CONE, PLANE), *ROUND_MODES)
PAIR_ERROR = 'Choose a plane with a sphere, cylinder or cone, or two compatible round faces.'
_BRANCH_ERROR = 'Choose a fixed positive or negative Slider side for round contact.'


@dataclass(frozen=True)
class TangentContact:
    delta: float
    point: cad.Vector
    normal: cad.Vector
    line: tuple[cad.Vector, cad.Vector] | None = None

    def displacement(self, axis):
        return axis * self.delta


def _check_face(face):
    if (not isinstance(face, cad.Face) or not face.is_valid
            or not math.isfinite(face.area) or face.area < 1.e-9):
        raise ValueError('Tangency requires valid exact faces.')


def face_kind(face):
    _check_face(face)
    kinds = {cad.GeomType.PLANE: PLANE, cad.GeomType.SPHERE: SPHERE, cad.GeomType.CYLINDER: CYLINDER,
             cad.GeomType.CONE: CONE}
    return kinds.get(face.geom_type)


def _sphere(face):
    adapter = BRepAdaptor_Surface(face.wrapped)
    sphere = adapter.Sphere()
    radius = sphere.Radius()
    point = cad.Vector(sphere.Location().Coord())
    if not CONTACT_TOLERANCE < radius <= MAX_CONTACT_TRAVEL or not all(map(math.isfinite, point)):
        raise ValueError('The spherical contact radius is outside the supported range.')
    return point, radius


@dataclass(frozen=True)
class CylinderData:
    origin: cad.Vector
    axis: cad.Vector
    radius: float
    rims: tuple[cad.Vector, cad.Vector]


def _cylinder(face):
    cylinder, _, full, _, _ = cylindrical_rectangle(face)
    if not full:
        raise ValueError('Cylinder contact needs an entire 360-degree cylindrical side.')
    direction = cad.Vector(cylinder.Axis().Direction().Coord())
    center = cad.Vector(cylinder.Location().Coord())
    rims = sorted((edge.arc_center for edge in face.edges() if edge.geom_type == cad.GeomType.CIRCLE),
                  key=lambda p: p.dot(direction))
    if len(rims) != 2 or (rims[1] - rims[0]).length <= CONTACT_TOLERANCE:
        raise ValueError('Cylinder contact needs two distinct native circular rims.')
    radius = cylinder.Radius()
    if not CONTACT_TOLERANCE < radius <= MAX_CONTACT_TRAVEL:
        raise ValueError('The cylindrical contact radius is outside the supported range.')
    return CylinderData(center, direction, radius, tuple(rims))


def _on(face, point):
    return face.distance_to(cad.Vertex(*tuple(point))) <= CONTACT_TOLERANCE


def _check_witness(follower, support, point, normal, movement):
    original = point - movement
    if not _on(follower, original) or not _on(support, point):
        raise ValueError('The computed contact lies outside a selected face boundary.')
    if (follower.normal_at(original).dot(normal) > -1. + _ANGULAR_TOLERANCE
            or support.normal_at(point).dot(normal) < 1. - _ANGULAR_TOLERANCE):
        raise ValueError('The contact faces must have opposite outward normals at the witness.')


def _crossing_axis(normal, axis):
    projection = normal.dot(axis)
    if abs(projection) < _RAY_TOLERANCE:
        raise ValueError('The Slider axis is parallel to the contact plane, so travel is not unique.')
    return projection


def _common(first, second):
    operation = BRepAlgoAPI_Common()
    left, right = TopTools_ListOfShape(), TopTools_ListOfShape()
    left.Append(first.wrapped)
    right.Append(second.wrapped)
    operation.SetArguments(left)
    operation.SetTools(right)
    operation.SetNonDestructive(True)
    operation.Build()
    return operation


def _plane_contact(follower, support, mode, axis):
    normal = support.normal_at().normalized()
    projection = _crossing_axis(normal, axis)
    plane_point = support.center()
    if mode == SPHERE:
        center, radius = _sphere(follower)
        delta = (radius - (center - plane_point).dot(normal)) / projection
        point = center + axis * delta - normal * radius
        if not math.isfinite(delta) or abs(delta) > MAX_CONTACT_TRAVEL:
            raise ValueError('The required tangent travel is outside the supported range.')
        _check_witness(follower, support, point, normal, axis * delta)
        return TangentContact(delta, point, normal)

    if mode == CYLINDER:
        cylinder = _cylinder(follower)
        contact_axis = cylinder.axis
        if abs(contact_axis.dot(normal)) > _ANGULAR_TOLERANCE:
            raise ValueError('The cylinder axis must be parallel to the contact plane.')
        start, stop = (rim - normal * cylinder.radius for rim in cylinder.rims)
    elif mode == CONE:
        cone, (_, _, v0, v1), radii, _, _, _ = conical_sector(follower)
        contact_axis = cad.Vector(cone.Axis().Direction().Coord())
        sine, cosine = math.sin(cone.SemiAngle()), math.cos(cone.SemiAngle())
        if (cosine < 1.e-6 or not math.isclose(contact_axis.dot(normal), sine, rel_tol=0.,
                                              abs_tol=_ANGULAR_TOLERANCE)):
            raise ValueError('The plane must be tangent to a straight generator of the cone.')
        radial = (contact_axis * sine - normal).normalized()
        center = cad.Vector(cone.Location().Coord())
        start, stop = (center + contact_axis * (v * cosine) + radial * radius
                       for v, radius in zip((v0, v1), radii, strict=True))
    else:
        raise ValueError(PAIR_ERROR)
    delta = (plane_point - start).dot(normal) / projection
    if not math.isfinite(delta) or abs(delta) > MAX_CONTACT_TRAVEL:
        raise ValueError('The required tangent travel is outside the supported range.')
    shift = axis * delta
    first, last = start + shift, stop + shift
    # Find the actual trimmed line, not merely a hit against the infinite
    # plane. A plate can remove part of the tangent generator with a hole.
    edge = cad.Edge.make_line(first, last)
    common = _common(edge, support)
    if not common.IsDone():
        raise ValueError('Could not verify overlap of the contact generator with the trimmed plane.')
    overlaps = []
    explorer = TopExp_Explorer(common.Shape(), TopAbs_EDGE)
    while explorer.More():
        defined = cad.Edge(TopoDS.Edge_s(explorer.Current()))
        if defined.length > 10. * CONTACT_TOLERANCE:
            overlaps.append(defined)
        explorer.Next()
    if not overlaps:
        raise ValueError('The derived contact generator does not overlap the selected face.')
    # Sort equal-length components by the native axial order, not OCC output order.
    contact_line = max(overlaps, key=lambda e: (round(e.length, 8), -e.center().dot(contact_axis)))
    point = contact_line.position_at(.5)
    _check_witness(follower, support, point, normal, shift)
    physical = tuple(sorted((contact_line.position_at(0.), contact_line.position_at(1.)),
                            key=lambda p: p.dot(contact_axis)))
    return TangentContact(delta, point, normal, physical)


def _support_sense(face, center, axis=None):
    """Use a regular native UV probe to distinguish outside and bore faces."""
    surface = BRepAdaptor_Surface(face.wrapped)
    u0, u1, v0, v1 = (surface.FirstUParameter(), surface.LastUParameter(),
                      surface.FirstVParameter(), surface.LastVParameter())
    probe = cad.Vector(surface.Value((u0 + u1) / 2., (v0 + v1) / 2.).Coord())
    radial = _project(probe - center, axis)
    if radial.length <= CONTACT_TOLERANCE:
        raise ValueError('The round support has no measurable radial orientation.')
    alignment = face.normal_at(probe).dot(radial.normalized())
    if not math.isclose(abs(alignment), 1., rel_tol=0., abs_tol=_ANGULAR_TOLERANCE):
        raise ValueError('The round face does not have a consistent native radial normal.')
    return 'external' if alignment > 0 else 'internal'


def tangent_fit(follower, support):
    """Determine the outward/inward supporting face before pinning the recipe."""
    mode = face_kind(follower), face_kind(support)
    if mode not in MODES:
        raise ValueError(PAIR_ERROR)
    if mode[1] == PLANE:
        return 'external'
    if mode[1] == CYLINDER:
        cylinder = _cylinder(support)
        return _support_sense(support, cylinder.origin, cylinder.axis)
    origin, _ = _sphere(support)
    fit = _support_sense(support, origin)
    if fit == 'internal' and mode[0] == CYLINDER:
        raise ValueError('An internal spherical support requires a spherical follower.')
    return fit


def _project(vector, axial):
    return vector if axial is None else vector - axial * vector.dot(axial)


@dataclass(frozen=True)
class RoundPair:
    moving: cad.Vector
    fixed: cad.Vector
    moving_radius: float
    fixed_radius: float
    cylinder_axis: cad.Vector | None
    moving_cylinder: CylinderData | None
    fixed_cylinder: CylinderData | None

    @classmethod
    def from_faces(cls, follower, support, mode):
        moving_cylinder = _cylinder(follower) if mode[0] == CYLINDER else None
        fixed_cylinder = _cylinder(support) if mode[1] == CYLINDER else None
        moving, moving_radius = ((moving_cylinder.origin, moving_cylinder.radius) if moving_cylinder
                                 else _sphere(follower))
        fixed, fixed_radius = (fixed_cylinder.origin, fixed_cylinder.radius) if fixed_cylinder else _sphere(support)
        if (moving_cylinder and fixed_cylinder and
                moving_cylinder.axis.cross(fixed_cylinder.axis).length > _ANGULAR_TOLERANCE):
            raise ValueError('Two cylinders need parallel axes for tangent Slider contact.')
        record = moving_cylinder or fixed_cylinder
        return cls(moving, fixed, moving_radius, fixed_radius, record.axis if record else None,
                   moving_cylinder, fixed_cylinder)

    def coordinates(self, axis):
        separation = _project(self.moving - self.fixed, self.cylinder_axis)
        direction = _project(axis, self.cylinder_axis)
        speed = direction.length
        if speed < _RAY_TOLERANCE:
            raise ValueError('The Slider axis is parallel to the cylinder axes, so travel is not unique.')
        unit = direction / speed
        axial = separation.dot(unit)
        radial = (separation - unit * axial).length
        return axial, radial, speed


def _cylinder_line(pair, shift, radial_direction):
    axis = pair.cylinder_axis
    moving_span = sorted((rim + shift - pair.fixed).dot(axis) for rim in pair.moving_cylinder.rims)
    fixed_span = sorted((rim - pair.fixed).dot(axis) for rim in pair.fixed_cylinder.rims)
    start, stop = max(moving_span[0], fixed_span[0]), min(moving_span[1], fixed_span[1])
    if stop - start <= 10. * CONTACT_TOLERANCE:
        raise ValueError('The tangent cylinder sides have no shared axial contact segment.')
    reference = pair.fixed + radial_direction * pair.fixed_radius
    return tuple(reference + axis * value for value in (start, stop))


def _round_pair(follower, support, axis, branch, mode, fit):
    if branch not in ('positive', 'negative'):
        raise ValueError(_BRANCH_ERROR)
    pair = RoundPair.from_faces(follower, support, mode)
    axial, radial, speed = pair.coordinates(axis)
    internal = fit == 'internal'
    target = pair.fixed_radius - pair.moving_radius if internal else pair.fixed_radius + pair.moving_radius
    if target <= 10. * CONTACT_TOLERANCE:
        raise ValueError('An internal tangent follower must have a smaller radius than the support bore.')
    if target - radial <= CONTACT_TOLERANCE:
        raise ValueError('The Slider axis misses the tangent round face or reaches only a singular contact.')
    # Product form retains accuracy for a shallow intersection.
    intercept = math.sqrt((target - radial) * (target + radial))
    delta = ((intercept if branch == 'positive' else -intercept) - axial) / speed
    if not math.isfinite(delta) or abs(delta) > MAX_CONTACT_TRAVEL:
        raise ValueError('The required tangent travel is outside the supported range.')
    shift = axis * delta
    shifted = pair.moving + shift
    relative = _project(shifted - pair.fixed, pair.cylinder_axis)
    if abs(relative.length - target) > CONTACT_TOLERANCE:
        raise ValueError('The recomputed round contact did not keep both radii.')
    direction = relative.normalized()
    normal = -direction if internal else direction
    if pair.moving_cylinder and pair.fixed_cylinder:
        line = _cylinder_line(pair, shift, direction)
        point = (line[0] + line[1]) * .5
    elif pair.fixed_cylinder:
        # Project from the moving sphere center to the support cylinder
        # axis; the point retains this axial coordinate and must hit a rim-bounded side.
        line = None
        point = shifted - normal * pair.moving_radius
    else:
        line = None
        point = pair.fixed + direction * pair.fixed_radius
    _check_witness(follower, support, point, normal, shift)
    return TangentContact(delta, point, normal, line)


def default_round_branch(follower, support, axis):
    mode = face_kind(follower), face_kind(support)
    if mode not in ROUND_MODES:
        return None
    pair = RoundPair.from_faces(follower, support, mode)
    axial, _, _ = pair.coordinates(axis)
    if abs(axial) <= CONTACT_TOLERANCE:
        return None
    return 'positive' if axial > 0 else 'negative'


def solve_contact(follower, support, axis, branch=None, *, fit=None):
    """Solve the chosen exact contact and prove it lies within finite B-rep trims."""
    mode = face_kind(follower), face_kind(support)
    if mode not in MODES:
        raise ValueError(PAIR_ERROR)
    axis = cad.Vector(axis)
    if not all(map(math.isfinite, axis)) or not math.isclose(axis.length, 1., rel_tol=0., abs_tol=1.e-8):
        raise ValueError('A tangent relationship needs an exact unit Slider axis.')
    native_fit = tangent_fit(follower, support)
    if fit is not None and fit != native_fit:
        raise ValueError('The saved contact fit no longer matches the support face orientation.')
    if mode in ROUND_MODES:
        return _round_pair(follower, support, axis, branch, mode, native_fit)
    if branch is not None:
        raise ValueError('A planar contact does not use a round contact branch.')
    return _plane_contact(follower, support, mode[0], axis)


def assert_no_pair_penetration(followers, support):
    """Only check the chosen support body, not every nearby assembly body."""
    if len(followers) > 16:
        raise ValueError('Tangency can verify at most 16 bodies on the moving occurrence.')
    for follower in followers:
        # Solid solids alone witness penetration; a legitimate common vertex,
        # line, or face has no volume. Non-destructive OCC leaves inputs alone.
        boolean = _common(follower, support)
        if not boolean.IsDone():
            raise ValueError('Could not verify the selected bodies do not penetrate at contact.')
        result = boolean.Shape()
        if result.IsNull():
            continue
        explorer = TopExp_Explorer(result, TopAbs_SOLID)
        overlap = 0.
        while explorer.More():
            overlap += abs(cad.Solid(TopoDS.Solid_s(explorer.Current())).volume)
            explorer.Next()
        if not math.isfinite(overlap) or overlap > 1.e-7:
            raise ValueError('The selected bodies would penetrate at the requested tangent position.')
