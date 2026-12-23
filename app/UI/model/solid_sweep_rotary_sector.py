"""Exact Solid Sweep of a native annular sector about a circular path axis."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.Standard import Standard_Failure

from UI.model.solid_sweep_extents import _bounds
from UI.model.solid_sweep_translation import _closed_manifold, _contains, _same_volume_set, independent_tool


ROTARY_SECTOR = 'rotary_sector'
ROTARY_SECTOR_ARCHIVE = 515
_ANGLE_TOL = 1.e-9
_TOOL_ERROR = 'Rotary Solid Sweep needs one native coaxial sector with two radial end faces.'
_PATH_ERROR = 'Rotary Solid Sweep needs one finite circular arc starting on a radial end face.'
_OUTPUT_ERROR = 'Could not verify the native rotary Solid Sweep envelope.'
_MERIDIAN_TYPES = {cad.GeomType.LINE, cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE}


@dataclass(frozen=True)
class CircularMotion:
    center: cad.Vector
    axis: cad.Vector
    start: cad.Vector
    radians: float
    tolerance: float

    @classmethod
    def from_edge(cls, edge, start, fraction):
        if (not isinstance(edge, cad.Edge) or edge.geom_type != cad.GeomType.CIRCLE or edge.is_closed
                or type(fraction) not in (int, float) or not math.isfinite(fraction) or not 0. < fraction <= 1.):
            raise ValueError(_PATH_ERROR)
        curve = BRepAdaptor_Curve(edge.wrapped)
        circle = curve.Circle()
        radius = circle.Radius()
        start = cad.Vector(start)
        if not math.isfinite(radius) or not 1.e-6 < radius <= 1.e6:
            raise ValueError(_PATH_ERROR)
        native = curve.LastParameter() - curve.FirstParameter()
        span = native * fraction
        tol = max(1.e-7, 1.e-9 * radius)
        stations = [index for index in (0., 1.) if (edge.position_at(index) - start).length <= tol]
        if (len(stations) != 1 or not _ANGLE_TOL < span <= native < math.tau - _ANGLE_TOL
                or not math.isclose(edge.length, radius * native, rel_tol=1.e-9, abs_tol=tol)):
            raise ValueError(_PATH_ERROR)
        station, = stations
        center = cad.Vector(circle.Location().Coord())
        radial = (start - center).normalized()
        forward = edge.tangent_at(station).normalized() * (1 if station == 0. else -1)
        axis = radial.cross(forward).normalized()
        native_axis = cad.Vector(circle.Axis().Direction().Coord())
        actual_end = edge.position_at(1. - station)
        expected_end = center + (start - center).rotate(cad.Axis((0, 0, 0), axis), math.degrees(native))
        if (axis.cross(native_axis).length > _ANGLE_TOL or abs(radial.dot(forward)) > _ANGLE_TOL
                or (expected_end - actual_end).length > 8. * tol):
            raise ValueError(_PATH_ERROR)
        return cls(center, axis, start, span, tol)

    @property
    def rotation_axis(self):
        return cad.Axis(self.center, self.axis)


@dataclass(frozen=True)
class RadialCap:
    face: cad.Face
    ray: cad.Vector
    normal: cad.Vector


def _radial_cap(face, motion):
    if face.geom_type != cad.GeomType.PLANE:
        return None
    normal = face.normal_at().normalized()
    center = face.center(cad.CenterOf.MASS)
    delta = center - motion.center
    if abs(normal.dot(motion.axis)) > _ANGLE_TOL or abs(normal.dot(delta)) > motion.tolerance:
        return None
    radial = delta - motion.axis * delta.dot(motion.axis)
    if radial.length <= motion.tolerance:
        raise ValueError(_TOOL_ERROR)
    ray = radial.normalized()
    if abs(normal.dot(motion.axis.cross(ray))) < 1. - _ANGLE_TOL:
        raise ValueError(_TOOL_ERROR)
    local = cad.Plane(motion.center, x_dir=ray, z_dir=motion.axis.cross(ray)).to_local_coords(face)
    x0, _, z0, _, _, z1 = _bounds(local)
    # Radial distance is a linear coordinate over this actual radial face.
    # An optimal native bound proves the complete meridian stays off-axis,
    # including interiors of curved rim segments, not only its vertices.
    if x0 <= motion.tolerance or max(abs(z0), abs(z1)) > 2. * motion.tolerance:
        raise ValueError(_TOOL_ERROR)
    return RadialCap(face, ray, normal)


def _oriented_caps(shape, motion):
    caps = [cap for face in shape.faces() if (cap := _radial_cap(face, motion)) is not None]
    entry = [cap for cap in caps if cap.normal.dot(motion.axis.cross(cap.ray)) < 0.]
    exit_ = [cap for cap in caps if cap.normal.dot(motion.axis.cross(cap.ray)) > 0.]
    if len(entry) != 1 or len(exit_) != 1:
        raise ValueError(_TOOL_ERROR)
    return entry[0], exit_[0]


def _rotate_section(face, span, motion):
    try:
        body = cad.Solid.revolve(face, math.degrees(span), motion.rotation_axis)
        _closed_manifold(body, _OUTPUT_ERROR)
        return body
    except (RuntimeError, Standard_Failure) as exc:
        raise ValueError(_OUTPUT_ERROR) from exc


def _surface_measure(face):
    props = GProp_GProps()
    residual = BRepGProp.SurfaceProperties_s(face.wrapped, props, 1.e-10)
    if not math.isfinite(residual) or residual < 0. or residual > 1.e-6:
        raise ValueError(_TOOL_ERROR)
    return props.Mass(), cad.Vector(props.CentreOfMass().Coord())


def _rotational_first_moment(entry, motion):
    area, center = _surface_measure(entry.face)
    radial = (center - motion.center).dot(entry.ray)
    product = area * radial
    if not math.isfinite(product) or product <= 1.e-9 or radial <= motion.tolerance:
        raise ValueError(_TOOL_ERROR)
    return product


def _native_volume(body):
    props = GProp_GProps()
    error = BRepGProp.VolumePropertiesGK_s(body.wrapped, props, 1.e-10, True, True)
    if not math.isfinite(error) or error < 0. or error > 1.e-6 or not math.isfinite(props.Mass()):
        raise ValueError(_OUTPUT_ERROR)
    return props.Mass()


def _verify_volume(body, target, label):
    if not math.isclose(_native_volume(body), target, rel_tol=2.e-8, abs_tol=1.e-8):
        raise ValueError(label)


def rotary_sector_envelope(source, edge, start, fraction):
    """Sweep by rigid rotation, preserving radial profile and bore topology."""
    motion = CircularMotion.from_edge(edge, start, fraction)
    body = independent_tool(source)
    _closed_manifold(body, _TOOL_ERROR)
    entry, exit_ = _oriented_caps(body, motion)
    for cap in (entry, exit_):
        if (not 3 <= len(cap.face.edges()) <= 48 or len(cap.face.inner_wires()) > 4
                or any(edge.geom_type not in _MERIDIAN_TYPES for edge in cap.face.edges())):
            raise ValueError(_TOOL_ERROR)
    if min(cap.face.distance_to(cad.Vertex(*motion.start)) for cap in (entry, exit_)) > motion.tolerance:
        raise ValueError(_PATH_ERROR)
    occupied = math.atan2(motion.axis.dot(entry.ray.cross(exit_.ray)), entry.ray.dot(exit_.ray)) % math.tau
    if not _ANGLE_TOL < occupied < math.tau - _ANGLE_TOL:
        raise ValueError(_TOOL_ERROR)
    moment = _rotational_first_moment(entry, motion)
    _verify_volume(body, moment * occupied, _TOOL_ERROR)
    # Equal volumes alone do not prove constant angular cross section.
    # Require exact native set equivalence to the originally occupied span.
    restored = _rotate_section(entry.face, occupied, motion)
    _same_volume_set(body, restored, _TOOL_ERROR)
    # In cylindrical coordinates the stationary tool is P × [0, occupied].
    # Each pose shifts only the second factor, so the complete continuum
    # is P × [0, occupied + travel], saturating after a full turn.
    swept = min(math.tau, occupied + motion.radians)
    if math.tau - swept <= _ANGLE_TOL:
        swept = math.tau
    output = _rotate_section(entry.face, swept, motion)
    _verify_volume(output, moment * swept, _OUTPUT_ERROR)
    if swept < math.tau:
        first, last = _oriented_caps(output, motion)
        target_ray = entry.ray.rotate(cad.Axis((0, 0, 0), motion.axis), math.degrees(swept))
        if (first.ray - entry.ray).length > _ANGLE_TOL or (last.ray - target_ray).length > _ANGLE_TOL:
            raise ValueError(_OUTPUT_ERROR)
        if any(len(cap.face.inner_wires()) != len(entry.face.inner_wires()) for cap in (first, last)):
            raise ValueError(_OUTPUT_ERROR)
    elif any(_radial_cap(face, motion) is not None for face in output.faces()):
        raise ValueError(_OUTPUT_ERROR)
    _contains(output, body, _OUTPUT_ERROR)
    _contains(output, body.rotate(motion.rotation_axis, math.degrees(motion.radians)), _OUTPUT_ERROR)
    return output
