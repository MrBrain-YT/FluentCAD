"""Normal walls of full bicubic Form charts with native polygonal through holes."""

from dataclasses import dataclass
from itertools import islice, pairwise
from math import fsum, isfinite, sqrt

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.Geom import Geom_OffsetSurface
from OCP.Standard import Standard_Failure
from OCP.TopAbs import TopAbs_FORWARD, TopAbs_IN, TopAbs_OUT, TopAbs_REVERSED
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Dir, gp_Pln, gp_Pnt, gp_Pnt2d, gp_Vec

from UI.model.form_t_trim import _edge, _inspect, _OUTSIDE, _pairs, _wire_points, validate_holes
from UI.model.freeform_surface_offset import (
    MAX_BREP_ERROR, OffsetCertificate, _verified_boundaries, _verify_normal_offset, certified_offset_source,
)
from UI.model.freeform_surface_thicken import _classifier_margin, _patch_state, _span_partition, _VOLUME_ERROR
from UI.model.polygonal_spline_thicken import _verify_strips
from UI.model.restore_spline_domain import _outer_only

_UV_TOL = 2.e-9
_DOMAIN_ERROR = 'Choose a complete bicubic Form chart with separate, closed, straight UV hole boundaries.'
_WALL_ERROR = 'The Form wall did not preserve the original through holes and normal thickness.'


def _trapezoids(ring, u_knots=(), v_knots=()):
    """Split a simple polygon at vertices, knot lines and edge/knot crossings.

    Across each open V interval, ordered intersections with the boundary
    pair up into disjoint U intervals whose endpoints are affine in V.
    """
    levels = {v for _, v in ring} | set(v_knots)
    slopes = []
    for (a, b), (c, d) in _pairs(ring):
        if d == b:
            continue
        slopes.append((a, b, d, (c-a)/(d-b)))
        for u in u_knots:
            if min(a, c) < u < max(a, c):
                levels.add(b+(u-a)*(d-b)/(c-a))
    for lo, hi in pairwise(sorted(levels)):
        if hi-lo <= 1.e-14:
            continue
        mid = .5*(lo+hi)
        cuts = sorted((a+(mid-b)*slope, slope) for a, b, d, slope in slopes if min(b, d) < mid < max(b, d))
        if len(cuts) % 2:
            raise ValueError(_VOLUME_ERROR)
        for left, right in zip(cuts[::2], cuts[1::2], strict=True):
            interior = [(u, 0.) for u in u_knots if left[0] < u < right[0]]
            for start, stop in pairwise([left, *interior, right]):
                yield mid, .5*(hi-lo), start, stop


def _normal_volume(face, cells, low, high, order):
    """Integrate det(I - d W) dA through thickness from the fundamental forms.

    W is the shape operator for the oriented source. Its trace and determinant
    give the linear and quadratic terms of the normal-tube Jacobian.
    """
    surface = BRepAdaptor_Surface(face.wrapped, True)
    sign = -1. if face.wrapped.Orientation() == TopAbs_REVERSED else 1.
    nodes, weights = np.polynomial.legendre.leggauss(order)
    rule = tuple(zip(nodes.tolist(), weights.tolist()))
    first, second = .5*(high**2-low**2), (high**3-low**3)/3.
    p, du, dv, duu, dvv, duv = gp_Pnt(), gp_Vec(), gp_Vec(), gp_Vec(), gp_Vec(), gp_Vec()

    def integral(mid, scale, left, right):
        total = 0.
        for y, wy in rule:
            delta = scale*y
            start, end = left[0]+delta*left[1], right[0]+delta*right[1]
            half = .5*(end-start)
            if half <= 0.:
                raise ValueError(_VOLUME_ERROR)
            for x, wx in rule:
                surface.D2(start+(1.+x)*half, mid+delta, p, du, dv, duu, dvv, duv)
                normal = du.Crossed(dv)
                area = normal.Magnitude()
                if not area > 1.e-12:
                    raise ValueError(_VOLUME_ERROR)
                normal.Multiply(sign/area)
                e, f, g = normal.Dot(duu), normal.Dot(duv), normal.Dot(dvv)
                linear = 2.*du.Dot(dv)*f - du.SquareMagnitude()*g - dv.SquareMagnitude()*e
                value = area*(high-low) + (first*linear + second*(e*g-f*f))/area
                if not isfinite(value) or value <= 0.:
                    raise ValueError(_VOLUME_ERROR)
                total += wx*wy*half*scale*value
        return total

    volume = fsum(weight*integral(*cell) for weight, cell in cells)
    if not isfinite(volume) or volume <= 1.e-9:
        raise ValueError(_VOLUME_ERROR)
    return volume


@dataclass(frozen=True)
class TrimmedFormWall:
    regular: OffsetCertificate
    holes: list
    knots: tuple

    def integration_plane(self):
        """Avoid near-zero projected side areas in the planar Gauss-Kronrod integral."""
        support = self.regular.support
        u, v = np.asarray(self.regular.axis_u), np.asarray(self.regular.axis_v)
        normal = np.cross(u, v)
        geometry = support.geometry
        origin = np.asarray(geometry.Pole(1, 1).Coord())
        if any(abs(normal @ (geometry.Pole(i, j).Coord()-origin)) > 1.e-10
               for i in range(1, geometry.NbUPoles()+1) for j in range(1, geometry.NbVPoles()+1)):
            return None
        # A direction oblique to both grid axes keeps the relative error
        # estimate well conditioned for tilted rectangular openings.
        direction = gp_Dir(*(normal + .5*u + sqrt(.5)*v))
        plane = gp_Pln(geometry.Value(.5, .5), direction)
        return plane.Transformed(support.location.Transformation())

    def _check_cap(self, face, distance):
        support = self.regular.support
        expected = cad.GeomType.OFFSET if distance else cad.GeomType.BSPLINE
        if (face.geom_type != expected or len(face.inner_wires()) != len(self.holes)
                or not BRepCheck_Analyzer(face.wrapped, True, False, True).IsValid()
                or any(not 0. <= BRep_Tool.Tolerance_s(item.wrapped) <= MAX_BREP_ERROR
                       for item in (face, *face.edges(), *face.vertices()))):
            raise ValueError(_WALL_ERROR)
        _verified_boundaries(_outer_only(face), support)
        _verify_normal_offset(support.face, face, distance, support)
        forward = cad.Face(TopoDS.Face_s(face.wrapped.Oriented(TopAbs_FORWARD)))
        rings = [_wire_points(wire, forward.wrapped) for wire in forward.inner_wires()]
        if validate_holes(rings) != self.holes:
            raise ValueError(_WALL_ERROR)

    def cap(self, distance):
        """Rebuild the original p-curves on an independent, verified offset support."""
        self.regular.check_distance(distance)
        support = self.regular.support
        orientation = support.face.wrapped.Orientation()
        geometry = support.geometry.Copy()
        if distance:
            geometry = Geom_OffsetSurface(geometry, -distance if orientation == TopAbs_REVERSED else distance)

        # Build the outer edges from p-curves as well. OCC's default offset
        # iso-curves can miss tolerance across several deformed knot spans.
        def wire(ring):
            return cad.Wire([_edge(geometry, a, b) for a, b in _pairs(ring)], sequenced=True).wrapped

        maker = BRepBuilderAPI_MakeFace(geometry, wire(_OUTSIDE), True)
        if not maker.IsDone():
            raise ValueError(_WALL_ERROR)
        for ring in self.holes:
            maker.Add(wire(ring))
        if not maker.IsDone():
            raise ValueError(_WALL_ERROR)
        native = maker.Face()
        native.Location(support.location)
        native.Orientation(orientation)
        result = cad.Face(native)
        self._check_cap(result, distance)
        return result

    def _check_material(self, solid, face, low, high):
        margin = _classifier_margin(self.regular, low, high)
        adaptor = BRepAdaptor_Surface(face.wrapped, True)
        sign = -1. if face.wrapped.Orientation() == TopAbs_REVERSED else 1.
        classifier = BRepClass3d_SolidClassifier(solid.wrapped)

        def check(uv, material):
            expected = TopAbs_IN if material else TopAbs_OUT
            if BRepClass_FaceClassifier(face.wrapped, gp_Pnt2d(*uv), _UV_TOL).State() != expected:
                raise ValueError(_WALL_ERROR)
            p, normal = _patch_state(adaptor, *uv, sign)
            for d, state in ((low-margin, TopAbs_OUT), (low+.1*(high-low), expected),
                             (.5*(low+high), expected), (high-.1*(high-low), expected),
                             (high+margin, TopAbs_OUT)):
                classifier.Perform(gp_Pnt(*(p+d*normal)), MAX_BREP_ERROR)
                if classifier.State() != state:
                    raise ValueError(_WALL_ERROR)

        # A concave polygon's centroid may lie in retained material. Take
        # an interior point of its largest trapezoid instead.
        for ring in self.holes:
            v, _, left, right = max(_trapezoids(ring), key=lambda cell: cell[1]*(cell[3][0]-cell[2][0]))
            check((.5*(left[0]+right[0]), v), False)
        points = np.asarray([uv for ring in self.holes for uv in ring])
        u0, v0 = .5*points.min(axis=0)
        u1, v1 = .5*(1.+points.max(axis=0))
        for uv in ((u0, .5), (u1, .5), (.5, v0), (.5, v1)):
            check(uv, True)

    def verify(self, solid, face, low, high):
        caps = {}
        for candidate in solid.faces():
            if not candidate.inner_wires():
                continue
            target = high if candidate.wrapped.Orientation() == face.wrapped.Orientation() else low
            if target in caps:
                raise ValueError(_WALL_ERROR)
            self._check_cap(candidate, target)
            caps[target] = candidate
        if len(caps) != 2:
            raise ValueError(_WALL_ERROR)
        _verify_strips(face, solid, low, high, (caps[low], caps[high]))
        self._check_material(solid, face, low, high)
        # A long sawtooth can intersect each knot repeatedly. Bound the total
        # integration work before allocating the entire partition.
        parts = ((1. if index == 0 else -1., cell)
                 for index, ring in enumerate([_OUTSIDE, *self.holes])
                 for cell in _trapezoids(ring, *self.knots))
        cells = tuple(islice(parts, 16385))
        if len(cells) > 16384:
            raise ValueError('Simplify the cutout contours before thickening this dense mesh.')
        return tuple(_normal_volume(face, cells, low, high, order) for order in (8, 12))


def certified_trimmed_wall(face):
    """Certify the entire support before restricting its normal tube to the retained region."""
    try:
        geometry, _, holes = _inspect(face)
        if not holes or geometry.UDegree() != 3 or geometry.VDegree() != 3:
            raise ValueError(_DOMAIN_ERROR)
        outer = _outer_only(face)
        regular = certified_offset_source(outer)
        _verified_boundaries(outer, regular.support)
        knots = tuple(tuple(a for a, _ in _span_partition(regular.support, axis)[1:]) for axis in 'UV')
        return TrimmedFormWall(regular, holes, knots)
    except (Standard_Failure, RuntimeError) as error:
        raise ValueError(_DOMAIN_ERROR) from error
