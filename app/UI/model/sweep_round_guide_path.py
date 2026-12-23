"""Whole-interval non-isoparametric guide proof for native round faces."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.Geom import Geom_TrimmedCurve
from OCP.Geom2dAdaptor import Geom2dAdaptor_Curve
from OCP.GeomAbs import GeomAbs_Line
from OCP.GeomConvert import GeomConvert, GeomConvert_BSplineCurveToBezierCurve
from OCP.Standard import Standard_Failure

from UI.model.curve_spans import native_curve
from UI.model.spline_isocurve_trim import _trim_curves
from UI.model.variable_ring_loft import bernstein_product


ROUND_GUIDE_PATH = 'sweep_round_guide_path'
ROUND_GUIDE_PATH_ARCHIVE = 517
ROUND_GUIDE_KINDS = (cad.GeomType.CYLINDER, cad.GeomType.CONE, cad.GeomType.SPHERE, cad.GeomType.TORUS)
_WORLD = 2.e-7
_ANGULAR = 1.e-9
_TRIM_SLACK = _WORLD * .25
_MAX_SPANS = 96
_TRIM_ERROR = 'Round Guide Path needs a complete rectangular native round trim without holes.'
_CURVE_ERROR = 'The complete path must lie on the exact round guide surface.'
_EXTENT_ERROR = 'The path leaves the finite axial or angular trim of the round guide.'
_ROUND_PERIOD_ERROR = 'Choose a regular spherical band or ring torus away from singularities.'


def round_guide_path_used(args):
    if ROUND_GUIDE_PATH not in args:
        return False
    from UI.model.sweep_guide_certificate import CERTIFIED_GUIDE_SURFACE, exact_guide_ref
    from UI.model.sweep_interior_guide import INTERIOR_GUIDE
    from UI.model.sweep_surface_isopath import ISO_GUIDE_PATH

    if (args[ROUND_GUIDE_PATH] is not True or args.get(CERTIFIED_GUIDE_SURFACE) is not True
            or INTERIOR_GUIDE in args or ISO_GUIDE_PATH in args):
        raise ValueError('Choose Round Guide Path separately from isoparametric guide modes.')
    exact_guide_ref(args.get('guide_surface'))
    return True


def round_guide_path_archive_used(manifest):
    from UI.model.snapshot import _feature_records

    return any([round_guide_path_used(args) for args in _feature_records(manifest, 'sweep')])


def _line_ranges(face, bounds, tolerances):
    """Certify each actual oriented pcurve is a complete rectangular side piece."""
    trims = _trim_curves(face, analytic=True, periodic=True)
    if len(trims) > 24:
        raise ValueError(_TRIM_ERROR)
    buckets = {(axis, side): [] for axis in (0, 1) for side in (0, 1)}
    for trim in trims:
        adaptor = Geom2dAdaptor_Curve(trim)
        if adaptor.GetType() != GeomAbs_Line:
            raise ValueError(_TRIM_ERROR)
        a = trim.Value(trim.FirstParameter()).Coord()
        b = trim.Value(trim.LastParameter()).Coord()
        options = []
        for axis in (0, 1):
            varying = 1 - axis
            zero = tolerances[axis]
            linear = tolerances[varying]
            if abs(a[axis] - b[axis]) > zero or abs(a[varying] - b[varying]) <= linear:
                continue
            low, high = sorted((a[varying], b[varying]))
            if (low < bounds[varying][0] - linear or high > bounds[varying][1] + linear
                    or not math.isfinite(low + high)):
                raise ValueError(_TRIM_ERROR)
            for i, stop in enumerate(bounds[axis]):
                if max(abs(a[axis] - stop), abs(b[axis] - stop)) <= zero:
                    options.append((axis, i, low, high))
        if len(options) != 1:
            raise ValueError(_TRIM_ERROR)
        axis, side, low, high = options[0]
        buckets[axis, side].append((low, high))
    for (axis, _), runs in buckets.items():
        tolerance = tolerances[1 - axis]
        cursor, end = bounds[1 - axis]
        for low, high in sorted(runs):
            if abs(low - cursor) > tolerance:
                raise ValueError(_TRIM_ERROR)
            cursor = high
        if abs(cursor - end) > tolerance:
            raise ValueError(_TRIM_ERROR)


@dataclass(frozen=True)
class RoundBand:
    origin: cad.Vector
    x_axis: cad.Vector
    y_axis: cad.Vector
    z_axis: cad.Vector
    radial_offset: float
    radial_slope: float
    u: tuple
    z: tuple
    kind: cad.GeomType
    minor_radius: float | None = None

    @classmethod
    def from_face(cls, face):
        if (not isinstance(face, cad.Face) or face.geom_type not in ROUND_GUIDE_KINDS
                or not face.is_valid or face.inner_wires()):
            raise ValueError(_TRIM_ERROR)
        adapt = BRepAdaptor_Surface(face.wrapped, True)
        u = adapt.FirstUParameter(), adapt.LastUParameter()
        v = adapt.FirstVParameter(), adapt.LastVParameter()
        if (not all(math.isfinite(x) for x in (*u, *v)) or not _ANGULAR < u[1] - u[0] <= math.tau + _ANGULAR
                or not _WORLD < v[1] - v[0] <= 1.e6):
            raise ValueError(_TRIM_ERROR)
        kind = face.geom_type
        minor = None
        if kind == cad.GeomType.SPHERE:
            solid = adapt.Sphere()
            radius, slope = solid.Radius(), 0.
            if (not 16.*_WORLD < radius <= 1.e6 or not -math.pi*.5 < v[0] < v[1] < math.pi*.5
                    or min(radius*math.cos(end) for end in v) <= 16.*_WORLD):
                raise ValueError(_ROUND_PERIOD_ERROR)
            z = tuple(radius * math.sin(p) for p in v)
            area = radius * (u[1] - u[0]) * (z[1] - z[0])
            v_tolerance = _ANGULAR * 8.
        elif kind == cad.GeomType.TORUS:
            solid = adapt.Torus()
            radius, minor, slope, z = solid.MajorRadius(), solid.MinorRadius(), 0., v
            if (not 16.*_WORLD < minor < radius - 16.*_WORLD <= 1.e6
                    or v[1] - v[0] > math.tau + _ANGULAR):
                raise ValueError(_ROUND_PERIOD_ERROR)
            area = minor * (u[1] - u[0]) * (radius * (v[1] - v[0]) +
                                                    minor * (math.sin(v[1]) - math.sin(v[0])))
            v_tolerance = _ANGULAR * 8.
        else:
            if kind == cad.GeomType.CYLINDER:
                solid = adapt.Cylinder()
                radius, slope, z = solid.Radius(), 0., v
            else:
                solid = adapt.Cone()
                semi = solid.SemiAngle()
                radius, slope = solid.RefRadius(), math.tan(semi)
                if not math.isfinite(slope) or math.cos(semi) < 1.e-3:
                    raise ValueError(_TRIM_ERROR)
                z = tuple(p * math.cos(semi) for p in v)
            ends = tuple(radius + slope * p for p in z)
            if not 16. * _WORLD < min(ends) - abs(slope)*_TRIM_SLACK <= max(ends) <= 1.e6:
                raise ValueError(_TRIM_ERROR)
            area = (u[1] - u[0]) * (v[1] - v[0]) * math.fsum(ends) * .5
            v_tolerance = _WORLD
        _line_ranges(face, (u, v), (_ANGULAR * 8., v_tolerance))
        if not math.isclose(face.area, area, rel_tol=2.e-8, abs_tol=_WORLD**2):
            raise ValueError(_TRIM_ERROR)
        ax = solid.Position()
        return cls(cad.Vector(ax.Location().Coord()), cad.Vector(ax.XDirection().Coord()),
                   cad.Vector(ax.YDirection().Coord()), cad.Vector(ax.Direction().Coord()),
                   radius, slope, u, z, kind, minor)

    def coordinates(self, point):
        relative = cad.Vector(point) - self.origin
        return tuple(relative.dot(axis) for axis in (self.x_axis, self.y_axis, self.z_axis))

    @property
    def minimum_radius(self):
        return min(self.radial_offset + self.radial_slope * p for p in self.z) - abs(self.radial_slope)*_TRIM_SLACK


def _bezier_spans(edge):
    if (not isinstance(edge, cad.Edge) or not edge.is_valid or edge.length <= _WORLD
            or edge.is_closed or edge.geom_type not in (cad.GeomType.LINE, cad.GeomType.CIRCLE,
                cad.GeomType.ELLIPSE, cad.GeomType.BEZIER, cad.GeomType.BSPLINE)):
        raise ValueError(_CURVE_ERROR)
    curve, first, last = native_curve(edge)
    if curve is None or not all(math.isfinite(t) for t in (first, last)) or last - first <= 1.e-12:
        raise ValueError(_CURVE_ERROR)
    trimmed = Geom_TrimmedCurve(curve, first, last)
    spline = GeomConvert.CurveToBSplineCurve_s(trimmed)
    if not 1 <= spline.Degree() <= 12 or not 2 <= spline.NbPoles() <= 192:
        raise ValueError(_CURVE_ERROR)
    converter = GeomConvert_BSplineCurveToBezierCurve(spline)
    if not 1 <= converter.NbArcs() <= _MAX_SPANS:
        raise ValueError(_CURVE_ERROR)
    return tuple(converter.Arc(i) for i in range(1, converter.NbArcs() + 1))


def _homogeneous(span, band):
    count = span.NbPoles()
    weights = tuple(span.Weight(i) for i in range(1, count + 1))
    if any(not math.isfinite(w) or w <= 0. for w in weights):
        raise ValueError(_CURVE_ERROR)
    top = max(weights)
    weights = tuple(w / top for w in weights)
    if min(weights) < 1.e-6:
        raise ValueError(_CURVE_ERROR)
    cols = tuple(tuple(w*p for p in band.coordinates(span.Pole(i).Coord()))
                 for i, w in enumerate(weights, 1))
    if any(not math.isfinite(p) or abs(p) > 2.e6 for row in cols for p in row):
        raise ValueError(_CURVE_ERROR)
    x, y, z = zip(*cols, strict=True)
    return x, y, z, weights


def _halves(values):
    rows = [values]
    while len(rows[-1]) > 1:
        row = rows[-1]
        rows.append(tuple((a + b) * .5 for a, b in zip(row, row[1:])))
    return tuple(row[0] for row in rows), tuple(row[-1] for row in reversed(rows))


def _certify_signs(columns, *, disjunction=False):
    """Accept by positive Bernstein coefficients only, never by point sampling."""
    queue = [(columns, 0)]
    visited = 0
    while queue:
        rows, depth = queue.pop()
        visited += 1
        positives = [min(row) >= 0. for row in rows]
        if (any(positives) if disjunction else all(positives)):
            continue
        if depth >= 18 or visited >= 4096:
            raise ValueError(_EXTENT_ERROR)
        neg = [max(row) < 0. for row in rows]
        if (all(neg) if disjunction else any(neg)):
            raise ValueError(_EXTENT_ERROR)
        halves = tuple(_halves(row) for row in rows)
        queue.extend((tuple(entry[side] for entry in halves), depth + 1) for side in (0, 1))


def _linear_trim(values, weights, bounds):
    low, high = bounds
    _certify_signs((tuple(p - (low - _TRIM_SLACK)*q for p,q in zip(values,weights,strict=True)),
                    tuple((high + _TRIM_SLACK)*q - p for p,q in zip(values,weights,strict=True))))


def _angular_trim(x, y, w, bounds):
    u0, u1 = bounds
    width = u1 - u0
    if width < math.tau - _ANGULAR:
        # A minor wedge is the intersection of its two oriented halfplanes;
        # a major wedge is their union, certified on exact subdivisions.
        halfplanes = (
            tuple(math.cos(u0)*b - math.sin(u0)*a + _TRIM_SLACK*q for a,b,q in zip(x,y,w,strict=True)),
            tuple(math.sin(u1)*a - math.cos(u1)*b + _TRIM_SLACK*q for a,b,q in zip(x,y,w,strict=True)),
        )
        _certify_signs(halfplanes, disjunction=width > math.pi)


def _coefficients_near_zero(left, right, weights, tolerance):
    if any(not math.isfinite(a) or not math.isfinite(b) or abs(a-b) > tolerance*q
           for a,b,q in zip(left,right,weights,strict=True)):
        raise ValueError(_CURVE_ERROR)


def _certify_torus_minor(xy_sq, x_y_z_sq, z, w, w_sq, band):
    major, minor = band.radial_offset, band.minor_radius
    gap_product = (major - minor) * (major + minor)
    # P = (s + R² - r²)² - 4R² rho², where s = rho² + z².
    # The second real factor (rho + R)² + z² - r² is at least R² - r².
    bracket = tuple(s + gap_product*q for s,q in zip(x_y_z_sq,w_sq,strict=True))
    lhs = bernstein_product(bracket,bracket)
    rhs = tuple(4.*major**2 * p for p in bernstein_product(xy_sq,w_sq))
    quartic_weights = bernstein_product(w_sq,w_sq)
    # Also bound the error in using (s-R²-r²)/(2R) as rho-R.
    # Their difference equals P / [2R(s+R²-r²+2Rrho)].
    tolerance = min(_WORLD*minor*gap_product*.5, _TRIM_SLACK*major*gap_product*.5)
    _coefficients_near_zero(lhs, rhs, quartic_weights, tolerance)
    radial_minor = tuple((s - (major**2 + minor**2)*q)/(2.*major)
                         for s,q in zip(x_y_z_sq,w_sq,strict=True))
    _angular_trim(radial_minor, bernstein_product(z,w), w_sq, band.z)


def _certify_round_band(span, band):
    x, y, z, w = _homogeneous(span, band)
    x_sq, y_sq = bernstein_product(x,x), bernstein_product(y,y)
    xy_sq = tuple(math.fsum((a,b)) for a,b in zip(x_sq,y_sq,strict=True))
    w_sq = bernstein_product(w,w)
    if band.kind in (cad.GeomType.SPHERE, cad.GeomType.TORUS):
        z_sq = bernstein_product(z,z)
        total_sq = tuple(math.fsum((a,b)) for a,b in zip(xy_sq,z_sq,strict=True))
        if band.kind == cad.GeomType.TORUS:
            _certify_torus_minor(xy_sq,total_sq,z,w,w_sq,band)
        else:
            target = tuple(band.radial_offset**2*q for q in w_sq)
            _coefficients_near_zero(total_sq, target, w_sq, _WORLD * band.radial_offset)
            _linear_trim(z,w,band.z)
    else:
        radius = tuple(band.radial_offset * q + band.radial_slope * c for c,q in zip(z,w,strict=True))
        radii_sq = bernstein_product(radius,radius)
        # |rho²-r²| bounds |rho-r| through rho+r, with r bounded below
        # on the independently certified axial interval.
        _coefficients_near_zero(xy_sq,radii_sq,w_sq,_WORLD * band.minimum_radius * .9)
        _linear_trim(z,w,band.z)
    _angular_trim(x,y,w,band.u)


def certify_round_guide_path(path, face):
    if not 1 <= len(path) <= 32:
        raise ValueError('Choose one to 32 finite native segments for Round Guide Path.')
    try:
        band = RoundBand.from_face(face)
        count = 0
        for edge in path:
            spans = _bezier_spans(edge)
            count += len(spans)
            if count > _MAX_SPANS:
                raise ValueError('Round Guide Path exceeds the exact native span budget.')
            for span in spans:
                _certify_round_band(span, band)
    except Standard_Failure as exc:
        raise ValueError(_CURVE_ERROR) from exc
