"""Transverse swept circular/elliptical prisms with convex curved holes."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps

from UI.model.solid_sweep_translation import (
    _closed_manifold, _native_boolean, _require_travel, _contains, certify_axial_prism, independent_tool,
)

_ROUND_ERROR = 'Transverse Round Solid Sweep needs a constant-section prism bounded by complete circles or ellipses.'
_RESULT_ERROR = 'Could not verify the transverse circular or elliptical prism envelope.'
_TOL = 1.e-7


@dataclass(frozen=True)
class EllipticRegion:
    face: cad.Face
    center: cad.Vector
    x_axis: cad.Vector
    y_axis: cad.Vector
    major: float
    minor: float

    @classmethod
    def from_wire(cls, wire):
        if not wire.is_closed or len(wire.edges()) != 1:
            raise ValueError(_ROUND_ERROR)
        edge = wire.edges()[0]
        if not edge.is_closed or edge.geom_type not in (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE):
            raise ValueError(_ROUND_ERROR)
        curve = BRepAdaptor_Curve(edge.wrapped)
        if not math.isclose(curve.LastParameter()-curve.FirstParameter(), math.tau, rel_tol=0., abs_tol=1.e-8):
            raise ValueError(_ROUND_ERROR)
        if edge.geom_type == cad.GeomType.CIRCLE:
            native = curve.Circle()
            major = minor = native.Radius()
        else:
            native = curve.Ellipse()
            major, minor = native.MajorRadius(), native.MinorRadius()
        if not 1.e-6 < minor <= major < 1.e6:
            raise ValueError(_ROUND_ERROR)
        center = cad.Vector(native.Location().Coord())
        x, y = cad.Vector(native.XAxis().Direction().Coord()), cad.Vector(native.YAxis().Direction().Coord())
        face = cad.Face(wire)
        expected = math.pi*major*minor
        if not face.is_valid or not math.isclose(_area(face), expected, rel_tol=1.e-9, abs_tol=1.e-9):
            raise ValueError(_ROUND_ERROR)
        return cls(face, center, x, y, major, minor)

    @property
    def area(self):
        return math.pi*self.major*self.minor

    def extremes(self, axis):
        """Analytic support points of the filled ellipse along an axis."""
        a = self.major*self.x_axis.dot(axis)
        b = self.minor*self.y_axis.dot(axis)
        radius = math.hypot(a,b)
        if radius <= _TOL:
            raise ValueError(_ROUND_ERROR)
        offset = self.x_axis*(self.major*a/radius)+self.y_axis*(self.minor*b/radius)
        return self.center-offset, self.center+offset, 2.*radius

    def expanded_face(self, travel, across):
        # Split the ellipse at its two exact transverse extremal points.
        # The half facing travel moves to the end of the segment while
        # the opposite half remains at the start; two straight generators
        # join their corresponding tangent stations.
        angle = math.degrees(math.atan2(self.minor*self.y_axis.dot(across),
                                       self.major*self.x_axis.dot(across))) % 360.
        plane = cad.Plane(self.center, x_dir=self.x_axis, z_dir=self.x_axis.cross(self.y_axis))
        def arc(start):
            if self.major == self.minor:
                return cad.Edge.make_circle(self.major, plane, start_angle=start, end_angle=start+180.)
            return cad.Edge.make_ellipse(self.major, self.minor, plane, start_angle=start, end_angle=start+180.)
        first, second = arc(angle), arc(angle+180.)
        forward = travel.normalized()
        if (first.position_at(.5)-self.center).dot(forward) > 0.:
            first = first.translate(travel)
        else:
            second = second.translate(travel)
        a = cad.Edge.make_line(first.position_at(1.), second.position_at(0.))
        b = cad.Edge.make_line(second.position_at(1.), first.position_at(0.))
        face = cad.Face(cad.Wire([first, a, second, b]))
        if not face.is_valid or len(face.edges()) != 4:
            raise ValueError(_RESULT_ERROR)
        return face

    def remaining_hole_area(self, travel):
        # Intersection of every translated ellipse equals intersection of
        # its endpoints, by convexity. Map to the unit circle to compute
        # the exact two-disk lens area, then multiply by the affine Jacobian.
        distance = math.hypot(travel.dot(self.x_axis)/self.major, travel.dot(self.y_axis)/self.minor)
        if distance >= 2.:
            return 0.
        half = distance*.5
        return 2.*self.major*self.minor*(math.acos(half)-half*math.sqrt(max(0.,1.-half*half)))


def _area(shape):
    total = 0.
    for face in shape.faces():
        props = GProp_GProps()
        error = BRepGProp.SurfaceProperties_s(face.wrapped, props, 1.e-10)
        value = props.Mass()
        if not math.isfinite(value) or value <= 0. or not math.isfinite(error) or error > 1.e-6:
            raise ValueError(_RESULT_ERROR)
        total += value
    return total


def _volume(solid):
    props = GProp_GProps()
    error = BRepGProp.VolumePropertiesGK_s(solid.wrapped, props, 1.e-9, True, True)
    if not math.isfinite(error) or error < 0. or error > 1.e-6 or props.Mass() <= 0.:
        raise ValueError(_RESULT_ERROR)
    return props.Mass()


def _single_face(shape, expected):
    clean = shape.clean()
    faces = tuple(clean.faces())
    if (len(faces) != 1 or not faces[0].is_valid or faces[0].geom_type != cad.GeomType.PLANE
            or not math.isclose(_area(faces[0]), expected, rel_tol=1.e-8, abs_tol=1.e-8)
            or not BRepCheck_Analyzer(faces[0].wrapped, True, False, True).IsValid()):
        raise ValueError(_RESULT_ERROR)
    return faces[0]


def _proof(body, travel):
    _require_travel(travel)
    direction = travel.normalized()
    verified = []
    for face in body.faces():
        if face.geom_type != cad.GeomType.PLANE:
            continue
        if abs(face.normal_at().dot(direction)) > 1.e-10:
            continue
        try:
            if len(face.inner_wires()) > 4:
                continue
            outer = EllipticRegion.from_wire(face.outer_wire())
            holes = tuple(EllipticRegion.from_wire(wire) for wire in face.inner_wires())
            if not math.isclose(face.area, outer.area-sum(hole.area for hole in holes), rel_tol=1.e-8, abs_tol=1.e-8):
                continue
            # Prove each hole is strictly within the convex outer region.
            # BRep's valid face provides disjoint topological boundaries;
            # distance and common native area exclude contact and exterior holes.
            for hole in holes:
                if (face.outer_wire().distance_to(hole.face.outer_wire()) <= _TOL
                        or not math.isclose(_area(_native_boolean(outer.face, (hole.face,), BRepAlgoAPI_Common)),
                                            hole.area, rel_tol=1.e-8, abs_tol=1.e-8)):
                    raise ValueError(_ROUND_ERROR)
            axis = -face.normal_at().normalized()
            prism = certify_axial_prism(body, axis)
            if not prism.cap.is_same(face):
                continue
            if any(abs(axis.dot(region.x_axis)) > 1.e-9 or abs(axis.dot(region.y_axis)) > 1.e-9
                   for region in (outer,*holes)):
                continue
            if not any(abs(prism.direction.dot(previous[0].direction)) >= 1.-1.e-9 for previous in verified):
                verified.append((prism, outer, holes))
        except (ValueError, RuntimeError):
            continue
    if len(verified) != 1:
        raise ValueError(_ROUND_ERROR)
    return verified[0]


def transverse_round_translation(body, travel):
    body = independent_tool(body)
    prism, outer, holes = _proof(body, travel)
    across = prism.direction.cross(travel.normalized()).normalized()
    first, last, width = outer.extremes(across)
    expected_outer = outer.area+width*travel.length
    # The two half-conics and tangent generators are the exact boundary
    # of the Minkowski sum, without coplanar Boolean subdivision artifacts.
    expanded = outer.expanded_face(travel, across)
    if not math.isclose(_area(expanded),expected_outer,rel_tol=1.e-9,abs_tol=1.e-9):
        raise ValueError(_RESULT_ERROR)
    remaining = []
    expected = expected_outer
    for hole in holes:
        lens_area = hole.remaining_hole_area(travel)
        # When the translation leaves the outer section, crossing its
        # boundary necessarily crosses material. Otherwise a point is
        # absent from the whole swept material iff it lies in one convex
        # hole throughout the translation. A path cannot switch between
        # disjoint holes without crossing material. Hence subtract exactly
        # their endpoint intersections (possibly empty).
        lens = _native_boolean(hole.face, (hole.face.translate(travel),), BRepAlgoAPI_Common)
        if lens_area <= 1.e-9:
            if _area(lens) > 1.e-8:
                raise ValueError(_RESULT_ERROR)
            continue
        remaining.append(_single_face(lens, lens_area))
        expected -= lens_area
    final_face = (_single_face(_native_boolean(expanded, tuple(remaining), BRepAlgoAPI_Cut), expected)
                  if remaining else expanded)
    if len(final_face.inner_wires()) != len(remaining):
        raise ValueError(_RESULT_ERROR)
    output = cad.Solid.extrude(final_face, prism.direction*prism.height)
    _closed_manifold(output, _RESULT_ERROR)
    if not math.isclose(_volume(output), expected*prism.height, rel_tol=1.e-8, abs_tol=1.e-8):
        raise ValueError(_RESULT_ERROR)
    _contains(output, body, _RESULT_ERROR)
    _contains(output, body.translate(travel), _RESULT_ERROR)
    return output
