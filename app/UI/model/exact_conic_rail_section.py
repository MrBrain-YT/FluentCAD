"""Straight generators of two independently trimmed parallel conic walls."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.Geom2d import Geom2d_Circle, Geom2d_Ellipse
from OCP.Geom2dAPI import Geom2dAPI_InterCurveCurve
from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Ellipse
from OCP.TopAbs import TopAbs_IN, TopAbs_ON
from OCP.gp import gp_Ax2d, gp_Dir2d, gp_Pnt2d

from UI.model.exact_coaxial_round_section import valid_ordered_circle_roles
from UI.model.exact_cylinder_rail_section import CylinderRail, _certify_segments, _native_clip

CONIC_RAIL_SECTION = 'intersection_exact_parallel_conic_rails'
CONIC_RAIL_ARCHIVE = 591
_TOL = 2.e-6
_LIMIT = 16
_STATIONS = 100_000.
_BRANCHES = tuple(f'q{quadrant}-{side}' for quadrant in range(1, 5) for side in ('enter', 'exit'))


@dataclass(frozen=True)
class ConicWall:
    center: cad.Vector
    axis: cad.Vector
    major_direction: cad.Vector
    major: float
    minor: float

    @property
    def minor_direction(self):
        return self.axis.cross(self.major_direction)

    def coordinates(self, point):
        delta = point - self.center
        return delta.dot(self.major_direction) / self.major, delta.dot(self.minor_direction) / self.minor

    def phase(self, point):
        x, y = self.coordinates(point)
        return math.atan2(y, x) % math.tau

    def normal(self, point):
        x, y = self.coordinates(point)
        return self.major_direction * (x / self.major) + self.minor_direction * (y / self.minor)

    def station_point(self, phase, station):
        return (self.center + self.axis * station
                + self.major_direction * (self.major * math.cos(phase))
                + self.minor_direction * (self.minor * math.sin(phase)))

    def curve_in(self, frame):
        offset = self.center - frame.center
        x, y = frame.major_direction, frame.minor_direction
        ax = gp_Ax2d(gp_Pnt2d(offset.dot(x), offset.dot(y)),
                     gp_Dir2d(self.major_direction.dot(x), self.major_direction.dot(y)))
        if self.major == self.minor:
            return Geom2d_Circle(ax, self.major)
        return Geom2d_Ellipse(ax, self.major, self.minor)


def valid_conic_rail_roles(roles):
    return valid_ordered_circle_roles(roles, _BRANCHES)


def native_conic_wall(face):
    if (not isinstance(face, cad.Face) or not face.is_valid or len(face.edges()) > 96
            or face.geom_type not in (cad.GeomType.CYLINDER, cad.GeomType.EXTRUSION)):
        raise ValueError('Choose finite native conic extrusion walls.')
    native = BRepAdaptor_Surface(face.wrapped)
    if face.geom_type == cad.GeomType.CYLINDER:
        conic = native.Cylinder()
        major = minor = conic.Radius()
        axis = cad.Vector(conic.Axis().Direction().Coord())
    else:
        basis = native.BasisCurve()
        if basis.GetType() == GeomAbs_Circle:
            conic = basis.Circle()
            major = minor = conic.Radius()
        elif basis.GetType() == GeomAbs_Ellipse:
            conic = basis.Ellipse()
            major, minor = conic.MajorRadius(), conic.MinorRadius()
        else:
            raise ValueError('The swept profile is not a native circle or ellipse.')
        axis = cad.Vector(native.Direction().Coord())
    frame = conic.Position()
    normal = cad.Vector(frame.Direction().Coord())
    major_direction = cad.Vector(frame.XDirection().Coord())
    if (axis.cross(normal).length > 1e-10
            or not 16. * _TOL < minor <= major <= _STATIONS
            or not all(math.isfinite(value) for value in frame.Location().Coord())):
        raise ValueError('The conic section must be perpendicular to its extrusion and within supported bounds.')
    # The profile orientation, rather than a topology edge orientation or
    # the sign of the kernel's extrusion law, fixes the reviewed sectors.
    return ConicWall(cad.Vector(frame.Location().Coord()), normal, major_direction, major, minor)


def _transverse_generators(a, b):
    crossing = Geom2dAPI_InterCurveCurve(a.curve_in(a), b.curve_in(a), _TOL / 64.)
    count = crossing.NbPoints()
    if crossing.NbSegments() or count not in (2, 4):
        raise ValueError('The conics need two or four isolated transverse crossings.')
    result = {}
    seen = []
    for i in range(1, count + 1):
        p = crossing.Point(i)
        foot = a.center + a.major_direction * p.X() + a.minor_direction * p.Y()
        n1, n2 = a.normal(foot), b.normal(foot)
        if any(abs(x*x+y*y-1.) > 8.*_TOL/min(wall.major, wall.minor)
               for wall in (a, b) for x, y in (wall.coordinates(foot),)):
            raise ValueError('A kernel crossing did not lie on both native conics.')
        if any((foot - other).length < 8.*_TOL for other in seen):
            raise ValueError('Coalescing conic crossings cannot retain native rail identities.')
        seen.append(foot)
        orientation = a.axis.dot(n1.normalized().cross(n2.normalized()))
        if abs(orientation) < 1e-5:
            raise ValueError('Tangent conic generators do not define stable branch identities.')
        phase = a.phase(foot)
        # Diagonal sector seams keep the common axis-aligned extrema
        # reviewable. Reject actual sector ambiguity rather than renumbering.
        quarter = (phase + math.pi / 4.) / (math.pi / 2.)
        if abs(quarter - round(quarter)) < 8.*_TOL/a.minor:
            raise ValueError('A crossing lies on a conic review-sector boundary.')
        quadrant = int(quarter) % 4 + 1
        role = f'q{quadrant}-{"enter" if orientation < 0 else "exit"}'
        if role in result:
            raise ValueError('Distinct crossings share one conic review sector and direction.')
        result[role] = foot
    return tuple((role, result[role]) for role in _BRANCHES if role in result)


def _outer_stations(face, center, axis):
    box = face.bounding_box(optimal=True)
    values = [(cad.Vector(x, y, z) - center).dot(axis)
              for x in (box.min.X, box.max.X)
              for y in (box.min.Y, box.max.Y)
              for z in (box.min.Z, box.max.Z)]
    if not all(math.isfinite(value) and abs(value) <= _STATIONS for value in values):
        raise ValueError('Conic wall trim extends beyond the supported station range.')
    return min(values) - 2.*_TOL, max(values) + 2.*_TOL


def _interior(face, wall, point, tol):
    def classify(sample):
        return BRepClass_FaceClassifier(face.wrapped, sample.to_pnt(), tol).State()

    state = classify(point)
    if state == TopAbs_IN:
        return True
    if state != TopAbs_ON:
        return False
    phase, station = wall.phase(point), (point - wall.center).dot(wall.axis)
    step = max(1e-6, 12.*tol/wall.minor)
    return all(classify(wall.station_point(phase + sign*step, station)) == TopAbs_IN
               for sign in (-1, 1))


def exact_conic_rails(first, second):
    faces = first, second
    a, b = walls = tuple(native_conic_wall(face) for face in faces)
    if all(wall.major == wall.minor for wall in walls):
        raise ValueError('Use parallel cylinder rails when both walls have circular profiles.')
    if a.axis.cross(b.axis).length > 1e-10:
        raise ValueError('Exact conic rails require parallel extrusion directions.')
    offset = b.center-a.center
    if not math.isfinite(offset.length) or offset.length > _STATIONS:
        raise ValueError('The conic wall placements exceed the supported section range.')
    intervals = [_outer_stations(face, a.center, a.axis) for face in faces]
    low, high = max(i[0] for i in intervals), min(i[1] for i in intervals)
    if high-low <= _TOL:
        raise ValueError('The finite conic walls have no common axial window.')
    result = []
    for role, foot in _transverse_generators(a, b):
        line = cad.Edge.make_line(foot + a.axis*low, foot + a.axis*high)
        clipped = tuple(part for first_part in _native_clip(line, first, _TOL)
                        for part in _native_clip(first_part, second, _TOL))
        if len(clipped) > _LIMIT:
            raise ValueError('Too many disconnected straight sections in this conic generator.')
        checked = _certify_segments(clipped, foot, a.axis, low, high, faces, walls, _TOL,
                                    inside=_interior)
        result.extend(CylinderRail(role, order, edge) for order, edge in enumerate(checked, 1))
    if not 1 <= len(result) <= _LIMIT:
        raise ValueError('No supported exact conic rails remain after clipping both walls.')
    return tuple(result)
