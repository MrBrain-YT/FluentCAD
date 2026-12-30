"""OCCT analytic and rational B-spline carriers for desktop ASM records."""

from math import atan2, cos, isfinite, sin
from struct import pack

from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepTools import BRepTools
from OCP.Convert import Convert_QuasiAngular
from OCP.Geom import (
    Geom_BSplineCurve, Geom_BSplineSurface, Geom_Circle, Geom_Ellipse,
    Geom_RectangularTrimmedSurface, Geom_TrimmedCurve,
)
from OCP.Geom2d import Geom2d_BSplineCurve, Geom2d_TrimmedCurve
from OCP.Geom2dConvert import Geom2dConvert
from OCP.GeomAbs import (
    GeomAbs_BezierCurve, GeomAbs_BezierSurface, GeomAbs_BSplineCurve, GeomAbs_BSplineSurface,
    GeomAbs_Circle, GeomAbs_Cone, GeomAbs_Cylinder, GeomAbs_Ellipse, GeomAbs_Hyperbola,
    GeomAbs_Line, GeomAbs_Parabola, GeomAbs_Plane, GeomAbs_Sphere, GeomAbs_SurfaceOfExtrusion,
    GeomAbs_SurfaceOfRevolution, GeomAbs_Torus,
)
from OCP.GeomConvert import GeomConvert
from OCP.Precision import Precision
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.TColStd import TColStd_Array2OfReal
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Vec

from UI.model.f3d_asm import UnsupportedGeometry, _ENUM, _FALSE, _IDENT, _integer


_TRUE = (10, b'')
_OPEN = (15, b'')
_CLOSE = (16, b'')
_REVISION = _integer(23100)
_ZERO = _integer(0)
_NONE = _integer(0, _ENUM)
_UNBOUNDED = [_FALSE] * 4


def flag(value):
    return _TRUE if value else _FALSE


def real(value):
    if not isfinite(value):
        raise UnsupportedGeometry('Non-finite ASM parameter.')
    return 6, pack('<d', value)


def point(p):
    return 19, _triple(p, .1)


def _vector(v, scale=1.):
    return 20, _triple(v, scale)


def _triple(v, scale):
    values = tuple(x * scale for x in v.Coord())
    if not all(map(isfinite, values)):
        raise UnsupportedGeometry('Non-finite ASM coordinates.')
    return pack('<3d', *values)


def _bounds(start, end):
    return [_TRUE, real(start), _TRUE, real(end)]


def _knots(count, knot, multiplicity, interval):
    # GeomConvert normalizes a trimmed Bezier to [0,1]. Restore the domain
    # shared by the edge and its 2D trim. A reversed coedge runs from -b to -a.
    start, end = interval
    lo, hi = knot(1), knot(count)
    indices = range(1, count + 1)
    for i in indices if start < end else reversed(indices):
        value = knot(i)
        if (lo, hi) != interval:
            value = start + (value - lo) * (end - start) / (hi - lo)
        # ASM stores the first and last multiplicities minus one.
        mult = multiplicity(i) - int(i in (1, count))
        if mult <= 0:
            raise UnsupportedGeometry('Unclamped ASM knot vector.')
        yield real(value)
        yield _integer(mult)


def _nurbs(rational):
    return _IDENT, b'nurbs' if rational else b'nubs'


def _spline_curve(c, interval, *, uv=False):
    rational = c.IsRational()
    yield _nurbs(rational)
    yield _integer(c.Degree())
    yield _NONE
    yield _integer(c.NbKnots())
    yield from _knots(c.NbKnots(), c.Knot, c.Multiplicity, interval)
    indices = range(1, c.NbPoles() + 1)
    for i in indices if interval[0] < interval[1] else reversed(indices):
        for value in c.Pole(i).Coord():
            yield real(value if uv else value / 10)
        if rational:
            yield real(c.Weight(i))


def _spline_surface(s, bounds):
    rational = s.IsURational() or s.IsVRational()
    yield _nurbs(rational)
    yield _integer(s.UDegree())
    yield _integer(s.VDegree())
    if rational:
        # OCCT checks the rows for IsURational and the columns for IsVRational.
        if s.IsURational() and s.IsVRational():
            yield _IDENT, b'both'
        else:
            yield _IDENT, b'u' if s.IsVRational() else b'v'
    yield from [_NONE] * 4
    yield _integer(s.NbUKnots())
    yield _integer(s.NbVKnots())
    yield from _knots(s.NbUKnots(), s.UKnot, s.UMultiplicity, bounds[:2])
    yield from _knots(s.NbVKnots(), s.VKnot, s.VMultiplicity, bounds[2:])
    # OCCT's pole grid has U as its first index. ASM varies U fastest.
    for v in range(1, s.NbVPoles() + 1):
        for u in range(1, s.NbUPoles() + 1):
            for value in s.Pole(u, v).Coord():
                yield real(value / 10)
            if rational:
                yield real(s.Weight(u, v))


def _interior_knot(c, parameter):
    lo, hi = c.LocateU(parameter, Precision.PConfusion_s())
    return lo == hi and 1 < lo < c.NbKnots()


def _ellipse_fields(c, circular):
    major = c.Radius() if circular else c.MajorRadius()
    ratio = 1. if circular else c.MinorRadius() / major
    return [point(c.Location()), _vector(c.Axis().Direction()),
            _vector(c.XAxis().Direction(), major / 10), real(ratio)]


def curve(edge):
    """Return carrier type, fields and the corresponding edge parameters."""
    a = BRepAdaptor_Curve(edge)
    kind = a.GetType()
    start, end = a.FirstParameter(), a.LastParameter()
    if kind == GeomAbs_Line:
        line = a.Line()
        fields = [point(line.Location()), _vector(line.Direction()), _FALSE, _FALSE]
        return 'straight-curve', fields, start / 10, end / 10
    if kind in (GeomAbs_Circle, GeomAbs_Ellipse):
        circle = kind == GeomAbs_Circle
        fields = _ellipse_fields(a.Circle() if circle else a.Ellipse(), circle)
        return 'ellipse-curve', [*fields, _FALSE, _FALSE], start, end
    if kind not in (GeomAbs_BSplineCurve, GeomAbs_BezierCurve, GeomAbs_Hyperbola, GeomAbs_Parabola):
        raise UnsupportedGeometry(f'Unsupported ASM curve {kind}.')
    if kind == GeomAbs_BSplineCurve:
        # Preserve a clamped basis for arbitrary partial trims. Variable
        # rounds also generate splines extended past both end knots. Drop
        # these complete extra spans so projected trims on adjacent planes
        # retain OCCT's original knot partition after STEP readback.
        c = a.BSpline()
        if (not c.IsPeriodic() and c.Multiplicity(1) == c.Degree() + 1
                and c.Multiplicity(c.NbKnots()) == c.Degree() + 1
                and not (_interior_knot(c, start) and _interior_knot(c, end))):
            fields = _intcurve(c, c.FirstParameter(), c.LastParameter())
            return 'intcurve-curve', [*fields, _FALSE, _FALSE], start, end
        # An identity placement can return the shared basis itself.
        c = c.Copy()
        c.Segment(start, end)
    else:
        source = BRep_Tool.Curve_s(edge, start, end)
        c = GeomConvert.CurveToBSplineCurve_s(Geom_TrimmedCurve(source, start, end))
    return 'intcurve-curve', [*_intcurve(c, start, end), _FALSE, _FALSE], start, end


def _intcurve(c, start, end):
    return [
        _FALSE, _OPEN, (_IDENT, b'exact_int_cur'), _REVISION, _NONE, *_spline_curve(c, (start, end)),
        real(0.), (_IDENT, b'null_surface'), (_IDENT, b'null_surface'),
        (_IDENT, b'nullbs'), (_IDENT, b'nullbs'), _FALSE, _FALSE,
        _ZERO, _ZERO, _ZERO, _ZERO, *_bounds(end, start), _NONE, _NONE, _CLOSE,
    ]


def pcurve(edge, face, support, reversed_use):
    """Explicit trimming curve on the unchanged parameter chart of a spline.

    Embed the support instead of caching an ASM subtype ordinal. Subtype ordinals
    are distinct from entity references and would alias across rollback boards.
    """
    if BRep_Tool.Degenerated_s(edge) or not BRep_Tool.SameParameter_s(edge):
        return None
    if BRepAdaptor_Surface(face).GetType() == GeomAbs_SurfaceOfRevolution:
        # Conversion of the angular chart to a rational spline is nonlinear.
        return None
    start, end = BRep_Tool.Range_s(edge, face)
    source = BRep_Tool.CurveOnSurface_s(edge, face, start, end)
    if isinstance(source, Geom2d_BSplineCurve):
        c = source.Copy()
        c.Segment(start, end)
    else:
        c = Geom2dConvert.CurveToBSplineCurve_s(Geom2d_TrimmedCurve(source, start, end))
    if BRepAdaptor_Curve(edge).GetType() == GeomAbs_Line:
        start, end = start / 10, end / 10
    if reversed_use:
        start, end = -start, -end
    return [
        _ZERO, _FALSE, _OPEN, (_IDENT, b'exp_par_cur'), *_spline_curve(c, (start, end), uv=True),
        real(0.), (_IDENT, b'spline'), *support, _CLOSE, real(0.), real(0.),
    ]


def _exact_surface(face, adaptor):
    bounds = BRepTools.UVBounds_s(face)
    if adaptor.GetType() == GeomAbs_BSplineSurface:
        # Trim a private, world-space copy. Re-converting a periodic spline
        # through a rectangular surface can crash GeomConvert.
        s = adaptor.BSpline().Copy()
        s.Segment(*bounds)
    else:
        # Finite trims make swept surfaces convertible without fitting or sampling.
        source = BRep_Tool.Surface_s(face)
        patch = Geom_RectangularTrimmedSurface(source, *bounds)
        s = GeomConvert.SurfaceToBSplineSurface_s(patch)
        if s.IsUPeriodic() or s.IsVPeriodic():
            s.Segment(*s.Bounds())
    u0, u1, v0, v1 = bounds
    fields = [
        _FALSE, _OPEN, (_IDENT, b'exact_spl_sur'), _REVISION, _NONE, *_spline_surface(s, bounds),
        real(0.), *([_ZERO] * 6), _FALSE, *_bounds(u0, u1), *_bounds(v0, v1), _NONE,
        _CLOSE, *_UNBOUNDED,
    ]
    return 'spline-surface', fields, False


def _rotation_net(axis, meridian, arc):
    """Tensor product of an exact meridian with a rational unit-circle arc."""
    origin, z = axis.Location(), gp_Vec(axis.Direction())
    poles = TColgp_Array2OfPnt(1, meridian.NbPoles(), 1, arc.NbPoles())
    weights = TColStd_Array2OfReal(1, meridian.NbPoles(), 1, arc.NbPoles())
    for i in range(1, meridian.NbPoles() + 1):
        p = meridian.Pole(i)
        center = origin.Translated(z.Multiplied(z.Dot(gp_Vec(origin, p))))
        x = gp_Vec(center, p)
        y = z.Crossed(x)
        for j in range(1, arc.NbPoles() + 1):
            q = arc.Pole(j)
            poles.SetValue(i, j, center.Translated(x.Multiplied(q.X()).Added(y.Multiplied(q.Y()))))
            weights.SetValue(i, j, meridian.Weight(i) * arc.Weight(j))
    return Geom_BSplineSurface(
        poles, weights, meridian.Knots(), arc.Knots(), meridian.Multiplicities(),
        arc.Multiplicities(), meridian.Degree(), arc.Degree(),
    )


def _revolution(face):
    # ASM rot_spl_sur orders the meridian first and angle second, opposite
    # to OCCT. Its solved carrier also needs to stand alone in STEP. Use a
    # single rational quasi-angular law to avoid integration across the
    # internal joins of a piecewise-quadratic circle in the STEP reader.
    source = BRep_Tool.Surface_s(face)
    while isinstance(source, Geom_RectangularTrimmedSurface):
        source = source.BasisSurface()
    axis = source.Axis()
    u0, u1, v0, v1 = BRepTools.UVBounds_s(face)
    circle = Geom_Circle(gp_Ax2(gp_Pnt(), gp_Dir(0, 0, 1), gp_Dir(1, 0, 0)), 1.)
    arc = GeomConvert.CurveToBSplineCurve_s(Geom_TrimmedCurve(circle, u0, u1), Convert_QuasiAngular)
    basis = source.BasisCurve()
    c = GeomConvert.CurveToBSplineCurve_s(Geom_TrimmedCurve(basis, v0, v1), Convert_QuasiAngular)
    if c.IsPeriodic():
        c = c.Copy()
        c.Segment(c.FirstParameter(), c.LastParameter())
    # Expose the antipodal station of closed conics to OCCT's bounds and
    # integration routines. Knot insertion preserves the rational curve.
    if arc.IsClosed():
        arc.InsertKnot((arc.FirstParameter() + arc.LastParameter()) / 2)
    while isinstance(basis, Geom_TrimmedCurve):
        basis = basis.BasisCurve()
    if isinstance(basis, (Geom_Circle, Geom_Ellipse)):
        if c.IsClosed():
            c.InsertKnot((c.FirstParameter() + c.LastParameter()) / 2)
        directrix = [(_IDENT, b'ellipse'), *_ellipse_fields(basis, isinstance(basis, Geom_Circle))]
    else:
        directrix = [(_IDENT, b'intcurve'), *_intcurve(c, v0, v1)]
    s = _rotation_net(axis, c, arc)
    fields = [
        _FALSE, _OPEN, (_IDENT, b'rot_spl_sur'), _REVISION,
        *directrix, *_bounds(v0, v1),
        point(axis.Location()), _vector(axis.Direction()), _NONE,
        *_spline_surface(s, (v0, v1, u0, u1)), real(0.), *([_ZERO] * 6),
        _FALSE, _CLOSE, *_UNBOUNDED,
    ]
    return 'spline-surface', fields, True


def _cone(origin, axis, x_dir, radius, angle, ratio, flip):
    if radius <= 0.:
        raise UnsupportedGeometry('Degenerate ASM cone section.')
    fields = [
        point(origin), _vector(axis), _vector(x_dir, radius / 10),
        real(ratio), _FALSE, _FALSE, real(sin(angle)), real(cos(angle)), real(radius / 10),
        _FALSE, *_UNBOUNDED,
    ]
    return 'cone-surface', fields, flip


def _extrusion(face):
    source = BRep_Tool.Surface_s(face)
    while isinstance(source, Geom_RectangularTrimmedSurface):
        source = source.BasisSurface()
    basis = source.BasisCurve()
    while isinstance(basis, Geom_TrimmedCurve):
        basis = basis.BasisCurve()
    if isinstance(basis, Geom_BSplineCurve):
        # Preserve the directrix and its original parameter scale. Converting
        # this swept surface through a rectangular BSpline trim can lose the
        # directrix's knot partition on readback. V is in mm, positions in cm.
        u0, u1, v0, v1 = BRepTools.UVBounds_s(face)
        c = basis.Copy()
        c.Segment(u0, u1)
        fields = [
            _FALSE, _OPEN, (_IDENT, b'cyl_spl_sur'), _REVISION,
            (_IDENT, b'intcurve'), *_intcurve(c, u0, u1), *_bounds(u0, u1),
            _vector(source.Direction(), .1), point(c.StartPoint()),
            _integer(2, _ENUM), *_bounds(u0, u1), *_bounds(v0, v1), *([_NONE] * 4),
            *([_ZERO] * 6), _FALSE, _CLOSE, *_UNBOUNDED,
        ]
        return 'spline-surface', fields, False
    if isinstance(basis, Geom_Ellipse):
        major, minor = basis.MajorRadius(), basis.MinorRadius()
    elif isinstance(basis, Geom_Circle):
        major = minor = basis.Radius()
    else:
        return None
    axis = source.Direction()
    normal = basis.Axis().Direction()
    x_dir = basis.XAxis().Direction()
    if not axis.IsParallel(normal, 1.e-12):
        # Project an oblique section onto the normal plane of the generators.
        # A rotation of the ellipse parameter makes the two projected vectors
        # orthogonal again, with the longer vector first.
        direction = gp_Vec(axis)
        x = gp_Vec(x_dir).Multiplied(major)
        y = gp_Vec(basis.YAxis().Direction()).Multiplied(minor)
        x.Subtract(direction.Multiplied(x.Dot(direction)))
        y.Subtract(direction.Multiplied(y.Dot(direction)))
        angle = .5 * atan2(2 * x.Dot(y), x.SquareMagnitude() - y.SquareMagnitude())
        a = x.Multiplied(cos(angle)).Added(y.Multiplied(sin(angle)))
        b = y.Multiplied(cos(angle)).Subtracted(x.Multiplied(sin(angle)))
        x_dir, major, minor = gp_Dir(a), a.Magnitude(), b.Magnitude()
    return _cone(basis.Location(), axis, x_dir, major, 0., minor / major, axis.Dot(normal) < 0.)


def surface(face):
    """Return a world-space support and any change of the parameter frame's handedness."""
    a = BRepAdaptor_Surface(face)
    kind = a.GetType()
    if kind == GeomAbs_Plane:
        frame = a.Plane().Position()
        fields = [point(frame.Location()), _vector(frame.Direction()), _vector(frame.XDirection())]
        name = 'plane-surface'
    elif kind in (GeomAbs_Cylinder, GeomAbs_Cone):
        if kind == GeomAbs_Cylinder:
            c = a.Cylinder()
            angle, radius = 0., c.Radius()
        else:
            c = a.Cone()
            angle, radius = c.SemiAngle(), c.RefRadius()
        frame = c.Position()
        origin = frame.Location()
        if not radius:
            # A cone may start at its apex. ASM needs a nonzero reference ellipse.
            v = (a.FirstVParameter() + a.LastVParameter()) / 2
            origin = origin.Translated(gp_Vec(frame.Direction()).Multiplied(v * cos(angle)))
            radius = v * sin(angle)
        return _cone(origin, frame.Direction(), frame.XDirection(), radius, angle, 1., not frame.Direct())
    elif kind == GeomAbs_Sphere:
        c = a.Sphere()
        frame = c.Position()
        fields = [point(frame.Location()), real(c.Radius() / 10),
                  _vector(frame.XDirection()), _vector(frame.Direction())]
        name = 'sphere-surface'
    elif kind == GeomAbs_Torus:
        c = a.Torus()
        frame = c.Position()
        fields = [point(frame.Location()), _vector(frame.Direction()), real(c.MajorRadius() / 10),
                  real(c.MinorRadius() / 10), _vector(frame.XDirection())]
        name = 'torus-surface'
    elif kind == GeomAbs_SurfaceOfRevolution:
        return _revolution(face)
    elif kind in (GeomAbs_BSplineSurface, GeomAbs_BezierSurface, GeomAbs_SurfaceOfExtrusion):
        if kind == GeomAbs_SurfaceOfExtrusion:
            extrusion = _extrusion(face)
            if extrusion:
                return extrusion
        return _exact_surface(face, a)
    else:
        raise UnsupportedGeometry(f'Unsupported ASM surface {kind}.')
    return name, [*fields, _FALSE, *_UNBOUNDED], not frame.Direct()
