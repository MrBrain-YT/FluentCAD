"""Coaxial sleeve replacement for fully supported native cylinders."""
from dataclasses import dataclass
from math import isclose, pi, tau

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.solid_operations import _solid_result


@dataclass(frozen=True)
class _Sleeve:
    origin: cad.Vector
    axis: cad.Vector
    radius: float
    first: float
    last: float
    angular_span: float

    @property
    def length(self):
        return self.last - self.first


def _sleeve(face):
    native = BRepAdaptor_Surface(face.wrapped)
    cylinder = native.Cylinder()
    origin = cylinder.Location()
    axis = cylinder.Axis().Direction()
    return _Sleeve(cad.Vector(origin.X(), origin.Y(), origin.Z()), cad.Vector(axis.X(), axis.Y(), axis.Z()),
                   float(cylinder.Radius()), float(native.FirstVParameter()), float(native.LastVParameter()),
                   float(native.LastUParameter() - native.FirstUParameter()))


def _coaxial(a, b):
    return abs(abs(a.axis.dot(b.axis)) - 1.) <= 1e-8 and (b.origin - a.origin).cross(a.axis).length <= 1e-6


def _full(sleeve, face):
    return (sleeve.length > 1e-6 and abs(sleeve.angular_span - tau) < 1e-7
            and isclose(face.area, tau * sleeve.radius * sleeve.length, rel_tol=5e-8))


def _planar_ends(body, face, sleeve):
    edges = [edge for edge in face.edges() if edge.geom_type == cad.GeomType.CIRCLE]
    stations = (sleeve.first, sleeve.last)
    for station in stations:
        ring = next((edge for edge in edges
                     if abs((edge.arc_center - sleeve.origin).dot(sleeve.axis) - station) < 1e-6), None)
        if ring is None or not any(
                support.geom_type == cad.GeomType.PLANE and abs(support.normal_at().dot(sleeve.axis)) > 1. - 1e-8
                and any(e.is_same(ring) for e in support.edges()) for support in body.faces()):
            return False
    return True


def _replace_one(body, face, replacement, extend):
    original, new = _sleeve(face), _sleeve(replacement)
    if not _coaxial(original, new):
        raise ValueError('The replacement cylindrical face must have the same axis.')
    if not _full(original, face) or not _planar_ends(body, face, original):
        raise ValueError('Replace Face needs a complete cylindrical wall between two planar ends.')
    if abs(original.radius - new.radius) <= 1e-6:
        raise ValueError('The replacement already has the selected cylinder radius.')
    if not extend:
        coverage = sorted((new.origin + new.axis * length - original.origin).dot(original.axis)
                          for length in (new.first, new.last))
        if (not _full(new, replacement) or coverage[0] > original.first + 1e-6
                or coverage[1] < original.last - 1e-6):
            raise ValueError('The trimmed cylinder does not cover the full wall; extend it or choose a larger surface.')
    sample = face.position_at(.43, .52)
    radial = sample - original.origin
    radial -= original.axis * radial.dot(original.axis)
    sign = 1. if face.normal_at(sample).dot(radial.normalized()) > 0 else -1.
    add = (new.radius - original.radius) * sign > 0.
    radii = sorted((original.radius, new.radius))
    base = cad.Plane(origin=original.origin + original.axis * original.first, z_dir=original.axis)
    low, high = (cad.Solid.make_cylinder(radius, original.length, plane=base) for radius in radii)
    sleeve = _solid_result(high.cut(low))
    if sleeve is None or not sleeve.is_valid or len(sleeve.solids()) != 1:
        raise ValueError('Cannot build the exact coaxial replacement sleeve.')
    rebuilt = _solid_result(body.fuse(sleeve) if add else body.cut(sleeve))
    if rebuilt is None or not rebuilt.is_valid or len(rebuilt.solids()) != 1:
        raise ValueError('Cylinder replacement did not leave one valid solid.')
    expected = pi * (radii[1] ** 2 - radii[0] ** 2) * original.length
    observed = (rebuilt.volume - body.volume) * (1. if add else -1.)
    if not isclose(observed, expected, rel_tol=5e-8, abs_tol=1e-7):
        raise ValueError('Moving the cylindrical support would affect other features of the body.')
    matching = []
    for patch in rebuilt.faces():
        if patch.geom_type != cad.GeomType.CYLINDER:
            continue
        moved = _sleeve(patch)
        if _coaxial(moved, new) and isclose(moved.radius, new.radius, rel_tol=1e-8, abs_tol=1e-7):
            matching.append((patch, moved))
    if (len(matching) != 1 or not _full(matching[0][1], matching[0][0])
            or not isclose(matching[0][1].length, original.length, rel_tol=1e-8)):
        raise ValueError('The requested exact cylindrical support could not be verified.')
    return rebuilt.solids()[0]


def replace_cylindrical_faces(shape, indices, replacement, *, extend=False):
    if (shape is None or not hasattr(shape, 'solids') or not shape.is_valid or type(extend) is not bool
            or not isinstance(replacement, cad.Face) or replacement.geom_type != cad.GeomType.CYLINDER
            or not replacement.is_valid):
        raise ValueError('Choose valid solid walls and a coaxial cylindrical replacement face.')
    faces, bodies = list(shape.faces()), list(shape.solids())
    indices = tuple(indices)
    if (not 1 <= len(indices) <= 48 or any(type(i) is not int or not 0 <= i < len(faces) for i in indices)
            or len(set(indices)) != len(indices)):
        raise ValueError('Select distinct solid cylindrical faces.')
    selected = [faces[i] for i in indices]
    if any(face.geom_type != cad.GeomType.CYLINDER for face in selected):
        raise ValueError('The selected supports must all be cylindrical.')
    jobs = [[face for face in body.faces() if any(face.is_same(old) for old in selected)] for body in bodies]
    if (any(len(job) > 1 for job in jobs) or
            any(sum(old.is_same(candidate) for job in jobs for candidate in job) != 1 for old in selected)):
        raise ValueError('Select one unambiguous cylindrical wall per solid body.')
    output = [_replace_one(body, job[0], replacement, extend) if job else body
              for body, job in zip(bodies, jobs, strict=True)]
    return cad.Part(output)
