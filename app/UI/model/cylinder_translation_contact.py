"""Continuous contact for parallel full cylinders and matching rectangular boxes."""

from dataclasses import dataclass
from fractions import Fraction
from math import isclose, isfinite, pi

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.box_translation_contact import _contact_for_slabs
from UI.model.oriented_box_contact import OrientedBox
from UI.model.sphere_translation_contact import _entry

INCOMPATIBLE_AXES = 'Cylinder contact requires parallel cylinders or a cylinder axis parallel to a box edge.'
UNSUPPORTED_CYLINDER = 'Contact needs a complete, straight circular cylinder with two solid end caps.'


@dataclass(frozen=True)
class ContactCylinder:
    center: tuple[float, float, float]
    axis: tuple[float, float, float]
    radius: float
    half_height: float


def certified_cylinder(body):
    """Use OCCT faces, cap topology, and mass, never a tessellated envelope."""
    if not isinstance(body, cad.Solid):
        return None
    faces = tuple(body.faces())
    sides = tuple(face for face in faces if face.geom_type == cad.GeomType.CYLINDER)
    if len(sides) != 1 or len(faces) != 3 or not body.is_valid:
        return None
    side, = sides
    caps = tuple(face for face in faces if face.geom_type == cad.GeomType.PLANE)
    if len(caps) != 2 or side.inner_wires():
        return None
    surface = BRepAdaptor_Surface(side.wrapped, True)
    low, high = surface.FirstVParameter(), surface.LastVParameter()
    length = high - low
    cylinder = surface.Cylinder()
    radius = cylinder.Radius()
    if (not 1.e-6 < radius <= 1.e6 or not 1.e-6 < length <= 1.e6
            or not isclose(surface.LastUParameter() - surface.FirstUParameter(), 2. * pi, abs_tol=1.e-9)
            or not isclose(side.area, 2. * pi * radius * length, rel_tol=1.e-9)
            or not isclose(body.volume, pi * radius * radius * length, rel_tol=1.e-9)):
        return None
    axis = cad.Vector(cylinder.Axis().Direction().Coord())
    origin = cad.Vector(cylinder.Location().Coord())
    center = origin + axis * (low + length / 2.)
    if not all(isfinite(value) for value in center):
        return None
    side_rims = tuple(edge for edge in side.edges() if edge.geom_type == cad.GeomType.CIRCLE)
    if len(side_rims) != 2 or len(side.edges()) != 3:
        return None
    ends = set()
    for cap in caps:
        rims = tuple(cap.edges())
        if (len(rims) != 1 or cap.inner_wires()
                or not isclose(cap.area, pi * radius * radius, rel_tol=1.e-9)):
            return None
        rim, = rims
        if (rim.geom_type != cad.GeomType.CIRCLE or not rim.is_closed
                or not isclose(rim.length, 2. * pi * radius, rel_tol=1.e-9)
                or sum(other.is_same(rim) for other in side_rims) != 1 or
                abs(abs(cap.normal_at().dot(axis)) - 1.) > 1.e-10):
            return None
        matches = [index for index, end in enumerate((low, high))
                   if (rim.arc_center - (origin + axis * end)).length <= 1.e-7]
        if len(matches) != 1 or matches[0] in ends:
            return None
        ends.add(matches[0])
    return ContactCylinder(tuple(center), tuple(axis), radius, length / 2.)


def _dot(left, right):
    return sum(a * b for a, b in zip(left, right, strict=True))


def _axial_interval(delta, velocity, axis, half_height):
    origin, shift = _dot(delta, axis), _dot(velocity, axis)
    return _contact_for_slabs(((-half_height - origin, half_height - origin, shift),)).overlap


def _parallel(first, second, scale):
    # Check angular error directly rather than using 1-dot, which can round
    # to zero for a noticeably tilted axis. Bound any boundary discrepancy
    # well below the clearance used by the shared contact solver.
    a, b = cad.Vector(first), cad.Vector(second)
    return a.cross(b).length <= min(1.e-12, 1.e-8 / max(1., scale))


def cylinder_contact_entry(first, second, displacement):
    """Strict overlap is the intersection of an open axial slab and a disk sweep."""
    forward = tuple(map(Fraction, displacement))
    if isinstance(first, ContactCylinder) and isinstance(second, ContactCylinder):
        if not _parallel(first.axis, second.axis, max(first.half_height, second.half_height,
                                                       first.radius, second.radius)):
            raise ValueError(INCOMPATIBLE_AXES)
        axis = tuple(map(Fraction, first.axis))
        delta = tuple(Fraction(a) - Fraction(b) for a, b in zip(first.center, second.center, strict=True))
        axial = _axial_interval(delta, forward, axis, Fraction(first.half_height) + Fraction(second.half_height))
        if axial is None:
            return None, False
        norm = _dot(axis, axis)

        def planar(vector):
            along = _dot(vector, axis) / norm
            return tuple(value - along * z for value, z in zip(vector, axis, strict=True))

        return _entry(planar(delta), planar(forward), (0, 0, 0),
                      Fraction(first.radius) + Fraction(second.radius), domain=axial)
    if isinstance(first, ContactCylinder) and isinstance(second, OrientedBox):
        cylinder, box = first, second
    elif isinstance(first, OrientedBox) and isinstance(second, ContactCylinder):
        cylinder, box = second, first
        forward = tuple(-value for value in forward)
    else:
        raise ValueError(UNSUPPORTED_CYLINDER)
    axes = tuple(tuple(map(Fraction, axis)) for axis in box.axes)
    scale = max(cylinder.half_height, cylinder.radius, *box.half_lengths)
    aligned = [index for index, axis in enumerate(box.axes) if _parallel(cylinder.axis, axis, scale)]
    if len(aligned) != 1:
        raise ValueError(INCOMPATIBLE_AXES)
    axial_index, = aligned
    delta = tuple(Fraction(a) - Fraction(b) for a, b in zip(cylinder.center, box.center, strict=True))
    axial = _axial_interval(delta, forward, axes[axial_index],
                           Fraction(cylinder.half_height) + Fraction(box.half_lengths[axial_index]))
    if axial is None:
        return None, False
    radial = tuple(index for index in range(3) if index != axial_index)
    return _entry(tuple(_dot(delta, axes[i]) for i in radial),
                  tuple(_dot(forward, axes[i]) for i in radial),
                  tuple(box.half_lengths[i] for i in radial), cylinder.radius, domain=axial)
