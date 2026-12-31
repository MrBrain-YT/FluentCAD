"""Read-only cross-section measurements from native solid/plane intersections."""

from dataclasses import dataclass
from math import fsum, hypot, isfinite
from typing import Iterable

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Fuse
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.Bnd import Bnd_Box
from OCP.Standard import Standard_Failure
from OCP.TopTools import TopTools_ListOfShape


MAX_SECTION_BODIES = 32
MAX_SECTION_FACES = 256
_FACE_LIMIT = 1024
_TOL = 1.e-7


@dataclass(frozen=True)
class SectionMeasure:
    area_mm2: float
    perimeter_mm: float
    center_mm: tuple[float, float, float] | None
    islands: int
    holes: int


ZERO = SectionMeasure(0., 0., None, 0, 0)


@dataclass(frozen=True)
class SectionNativeBody:
    identity: int
    label: str
    faces: tuple[cad.Face, ...]


@dataclass(frozen=True)
class SectionNativeContours:
    """The very same closed faces used for measurements, not display caps."""
    cut: object
    bodies: tuple[SectionNativeBody, ...]
    union: tuple[cad.Face, ...] | None

    @property
    def has_contours(self):
        return any(group.faces for group in self.bodies)



@dataclass(frozen=True)
class SectionMeasuredBody:
    identity: int
    label: str
    measurements: SectionMeasure


@dataclass(frozen=True)
class SectionMeasurements:
    rows: tuple[SectionMeasuredBody, ...]
    union: SectionMeasure | None
    contours: SectionNativeContours | None = None


def _bounds(body):
    bounds = Bnd_Box()
    BRepBndLib.AddOptimal_s(body.wrapped, bounds, False, False)
    if bounds.IsVoid() or bounds.IsOpen():
        raise ValueError('The selected solid does not have finite section bounds.')
    limits = bounds.Get()
    if any(not isfinite(value) or abs(value) > 1.e9 for value in limits):
        raise ValueError('The selected solid exceeds section measurement bounds.')
    return limits


def _probe(bounds, cut):
    normal_depths, planar = [], []
    origin = cad.Vector(*cut.origin)
    normal, ux, uy = (cad.Vector(*value) for value in (cut.normal, cut.x_axis, cut.y_axis))
    for x in bounds[::3]:
        # Bnd_Box.Get order is x0,y0,z0,x1,y1,z1.
        for y in bounds[1::3]:
            for z in bounds[2::3]:
                offset = cad.Vector(x, y, z) - origin
                planar.append((offset.dot(ux), offset.dot(uy)))
                normal_depths.append(offset.dot(normal))
    if min(normal_depths) > _TOL or max(normal_depths) < -_TOL:
        return None
    us, vs = zip(*planar, strict=True)
    lo_u, hi_u, lo_v, hi_v = min(us), max(us), min(vs), max(vs)
    margin = max(10 * _TOL, .01 * max(hi_u - lo_u, hi_v - lo_v))
    midpoint = origin + .5 * (lo_u + hi_u) * ux + .5 * (lo_v + hi_v) * uy
    plane = cad.Plane(midpoint, x_dir=ux, z_dir=normal)
    return cad.Face.make_rect(hi_u - lo_u + 2. * margin, hi_v - lo_v + 2. * margin, plane)


def _checked_faces(shape, cut):
    if shape.IsNull():
        raise ValueError('The section kernel returned no result.')
    raw = cad.Compound(shape)
    faces = tuple(raw.faces())
    if len(faces) > MAX_SECTION_FACES or raw.solids():
        raise ValueError('The section has too many faces or incompatible topology.')
    normal = cad.Vector(*cut.normal)
    origin = cad.Vector(*cut.origin)
    for face in faces:
        if (face.geom_type != cad.GeomType.PLANE or not face.is_valid
                or abs(face.normal_at().dot(normal)) < 1. - 1.e-9
                or abs((face.center() - origin).dot(normal)) > _TOL):
            raise ValueError('Could not verify an exact contour on the selected plane.')
        if any(not wire.is_closed for wire in face.wires()):
            raise ValueError('The section did not produce only closed contours.')
    return faces


def section_faces(body, cut):
    """Intersect a copy of a native solid, retaining disconnected faces and inner wires."""
    if not isinstance(body, cad.Solid) or not body.is_valid or len(body.faces()) > _FACE_LIMIT:
        raise ValueError('Choose valid solid bodies with at most 1,024 faces each.')
    probe = _probe(_bounds(body), cut)
    if probe is None:
        return ()
    clone = BRepBuilderAPI_Copy(body.wrapped, True, False)
    if not clone.IsDone():
        raise ValueError('Could not isolate solid topology for read-only measurement.')
    operation = BRepAlgoAPI_Common()
    operands, tools = TopTools_ListOfShape(), TopTools_ListOfShape()
    operands.Append(clone.Shape())
    tools.Append(probe.wrapped)
    operation.SetArguments(operands)
    operation.SetTools(tools)
    operation.SetNonDestructive(True)
    operation.Build()
    if not operation.IsDone():
        raise ValueError('Could not intersect the solid with the exact section plane.')
    return _checked_faces(operation.Shape(), cut)


def _metrics(faces):
    if not faces:
        return ZERO
    areas = [float(face.area) for face in faces]
    total = fsum(areas)
    if not isfinite(total) or total <= _TOL**2 or any(not isfinite(area) or area <= 0. for area in areas):
        raise ValueError('The section did not enclose a measurable area.')
    centers = [tuple(face.center(cad.CenterOf.MASS)) for face in faces]
    centroid = tuple(fsum(center[dim] * area / total for center, area in zip(centers, areas, strict=True))
                     for dim in range(3))
    perimeter = fsum(float(wire.length) for face in faces for wire in face.wires())
    if not isfinite(perimeter) or perimeter <= 0. or not all(map(isfinite, centroid)):
        raise ValueError('The section could not be measured in model units.')
    return SectionMeasure(total, perimeter, centroid, len(faces), sum(len(face.inner_wires()) for face in faces))


def _union(faces, cut):
    if len(faces) <= 1:
        return faces
    first, rest = TopTools_ListOfShape(), TopTools_ListOfShape()
    first.Append(faces[0].wrapped)
    for face in faces[1:]:
        rest.Append(face.wrapped)
    operation = BRepAlgoAPI_Fuse()
    operation.SetArguments(first)
    operation.SetTools(rest)
    operation.SetNonDestructive(True)
    operation.Build()
    if not operation.IsDone():
        raise ValueError('Could not combine the closed section contours without overlap.')
    operation.SimplifyResult(True, True)
    united = _checked_faces(operation.Shape(), cut)
    if not united:
        raise ValueError('The combined section contours were lost.')
    return united


def measure_sections(entries: Iterable, cut, *, unite=False, include_contours=False):
    """Measure each supplied solid once; optional union counts overlap once.

    Point/line tangencies do not contribute material area. A coincident outer
    face does contribute because this measures a planar footprint.
    """
    data = tuple(entries)
    if type(unite) is not bool or type(include_contours) is not bool:
        raise ValueError('Invalid section combination mode.')
    if not 1 <= len(data) <= MAX_SECTION_BODIES:
        raise ValueError('Section measurement supports 1–32 visible solid bodies.')
    if len({index for index, _, _ in data}) != len(data):
        raise ValueError('Each visible solid can be measured only once.')
    if min(hypot(*axis) for axis in (cut.normal, cut.x_axis, cut.y_axis)) < 1. - _TOL:
        raise ValueError('Choose a valid section plane.')
    measurements, all_faces, groups = [], [], []
    try:
        for index, label, body in data:
            native = section_faces(body, cut)
            all_faces.extend(native)
            if len(all_faces) > MAX_SECTION_FACES:
                raise ValueError('The visible solids produce too many closed section contours.')
            measurements.append(SectionMeasuredBody(index, label, _metrics(native)))
            if include_contours:
                groups.append(SectionNativeBody(index, label, native))
        merged = _union(all_faces, cut) if unite else None
        combined = _metrics(merged) if merged is not None else None
        contours = SectionNativeContours(cut, tuple(groups), merged) if include_contours else None
        return SectionMeasurements(tuple(measurements), combined, contours)
    except Standard_Failure as error:
        raise ValueError('The native section could not be measured reliably.') from error
