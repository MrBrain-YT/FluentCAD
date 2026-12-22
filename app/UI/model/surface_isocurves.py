"""Read-only exact native parameter curves on bounded CAD faces."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy, BRepBuilderAPI_MakeEdge
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.ElSLib import ElSLib
from OCP.TopAbs import TopAbs_IN, TopAbs_ON
from OCP.gp import gp_Pnt2d

from UI.model.conical_surface_offset import conical_sector
from UI.model.cylindrical_surface_offset import _FRACTIONS, _exact_edge_set, _same_points, cylindrical_rectangle
from UI.model.surface_body import SurfaceBody, rectangular_surface_edges
from UI.model.spline_isocurve_trim import spline_isocurve_families

_MAX_CURVES = 16
_TOL = 1.e-7


@dataclass(frozen=True)
class FaceIsocurves:
    constant_u: tuple
    constant_v: tuple
    radius_mm: float | None

    @property
    def circular_edges(self):
        return tuple(edge for edge in (*self.constant_u, *self.constant_v) if edge.geom_type == cad.GeomType.CIRCLE)

    @property
    def circular_radii_mm(self):
        return tuple(float(edge.radius) for edge in self.circular_edges)


def _axis_trim(edges, plane, index, fixed):
    """Intersect a constant parameter line with the actual four linear boundary edges."""
    varying = 1 - index
    stations = []
    for edge in edges:
        a, b = (ElSLib.Parameters_s(plane, edge.position_at(t).to_pnt()) for t in (0., 1.))
        if abs(a[index] - b[index]) <= _TOL:
            continue
        t = (fixed - a[index]) / (b[index] - a[index])
        if -1.e-10 <= t <= 1. + 1.e-10:
            value = a[varying] + t * (b[varying] - a[varying])
            if all(abs(value - previous) > _TOL for previous in stations):
                stations.append(value)
    if len(stations) != 2 or abs(stations[0] - stations[1]) <= _TOL:
        raise ValueError('Could not isolate exactly two trim intersections on the planar face.')
    return tuple(sorted(stations))


def _clipped_planar_isos(face, adaptor, bounds, counts):
    """Intersect complete exact UV lines with the face, respecting every wire."""
    trim_count = len(face.edges())
    if not face.is_valid or not 1 <= trim_count <= 128:
        raise ValueError('Planar Isocurve Analysis requires a valid face with at most 128 boundary edges.')
    plane = adaptor.Plane()
    families = []
    for index, count in enumerate(counts):
        family = []
        a, b = bounds[index]
        lo, hi = bounds[1 - index]
        margin = max(100. * _TOL, (hi - lo) * .01)
        for i in range(1, count + 1):
            fixed = a + (b - a) * i / (count + 1)

            def uv(varying):
                return (fixed, varying) if index == 0 else (varying, fixed)

            # Overrun the conservative UV bounds so the line ends of the
            # Boolean result are intersections with the actual face wires.
            probe = cad.Edge.make_line(*(tuple(adaptor.Value(*uv(v)).Coord()) for v in (lo - margin, hi + margin)))
            copied = BRepBuilderAPI_Copy(face.wrapped)
            if not copied.IsDone():
                raise ValueError('Could not clip planar isocurves to the original boundary.')
            operation = BRepAlgoAPI_Common(probe.wrapped, copied.Shape())
            if not operation.IsDone() or operation.Shape().IsNull():
                raise ValueError('Could not clip planar isocurves to the original boundary.')
            spans = []
            for edge in cad.Compound(operation.Shape()).edges():
                if edge.geom_type != cad.GeomType.LINE or not edge.is_valid:
                    raise ValueError('Could not clip planar isocurves to the original boundary.')
                ends = tuple(ElSLib.Parameters_s(plane, edge.position_at(t).to_pnt()) for t in (0., 1.))
                first, last = sorted(p[1 - index] for p in ends)
                if (abs(fixed - ends[0][index]) > _TOL or abs(fixed - ends[1][index]) > _TOL
                        or first < lo - _TOL or last > hi + _TOL):
                    raise ValueError('Could not clip planar isocurves to the original boundary.')
                if last - first <= 10. * _TOL:
                    continue
                states = [BRepClass_FaceClassifier(face.wrapped, gp_Pnt2d(*uv(first + f * (last - first))),
                                                   _TOL).State() for f in (.2, .5, .8)]
                if all(state == TopAbs_ON for state in states):
                    continue  # coincident with an outline rather than inside the face
                if any(state not in (TopAbs_IN, TopAbs_ON) for state in states):
                    raise ValueError('Could not clip planar isocurves to the original boundary.')
                spans.append((first, last, edge))
            spans.sort(key=lambda hit: (hit[0], hit[1]))
            if any(previous[1] > follow[0] + _TOL for previous, follow in zip(spans, spans[1:])):
                raise ValueError('Could not clip planar isocurves to the original boundary.')
            family.extend(edge for _, _, edge in spans)
        families.append(tuple(family))
    return FaceIsocurves(*families, None)


def _sphere_trim(face, adaptor, bounds):
    """Distinguish a whole sphere from a regular four-arc UV patch."""
    radius = adaptor.Sphere().Radius()
    (u0, u1), (v0, v1) = bounds
    error = ('Spherical Isocurve Analysis requires a whole sphere or a simple patch '
             'between meridians and latitudes, away from the poles.')
    if not face.is_valid or face.inner_wires() or not math.isfinite(radius) or radius <= _TOL:
        raise ValueError(error)
    full_u = math.isclose(u1 - u0, math.tau, rel_tol=0., abs_tol=1.e-9)
    if full_u:
        if (math.isclose(v0, -math.pi / 2., rel_tol=0., abs_tol=1.e-9)
                and math.isclose(v1, math.pi / 2., rel_tol=0., abs_tol=1.e-9)
                and math.isclose(face.area, 4. * math.pi * radius ** 2, rel_tol=1.e-8, abs_tol=1.e-8)):
            return True
        raise ValueError(error)
    if (u1 - u0 >= math.tau or v0 <= -math.pi / 2. + _TOL or v1 >= math.pi / 2. - _TOL
            or not math.isclose(face.area, radius ** 2 * (u1 - u0) * (math.sin(v1) - math.sin(v0)),
                                rel_tol=1.e-8, abs_tol=1.e-8)):
        raise ValueError(error)

    def point(u, v):
        return cad.Vector(adaptor.Value(u, v).Coord())

    samples = [(cad.GeomType.CIRCLE, tuple(point(u, v0 + t * (v1 - v0)) for t in _FRACTIONS))
               for u in (u0, u1)]
    samples += [(cad.GeomType.CIRCLE, tuple(point(u0 + t * (u1 - u0), v) for t in _FRACTIONS))
                for v in (v0, v1)]
    if not _exact_edge_set(face, samples, False):
        raise ValueError(error)
    return False


def _torus_trim(face, adaptor, bounds):
    """Prove a regular torus trimmed only along native meridians and parallels."""
    error = 'Toroidal Isocurve Analysis requires a regular torus without holes or irregular trims.'
    torus = adaptor.Torus()
    a, b = torus.MajorRadius(), torus.MinorRadius()
    (u0, u1), (v0, v1) = bounds
    widths = u1 - u0, v1 - v0
    full = tuple(math.isclose(span, math.tau, rel_tol=0., abs_tol=1.e-9) for span in widths)
    if (not face.is_valid or face.inner_wires() or not 1.e-7 < b < a - 1.e-7
            or any(span > math.tau + 1.e-9 for span in widths)):
        raise ValueError(error)
    # Integrate the exact area element b * (a + b cos(v)) du dv.
    area = b * widths[0] * (a * widths[1] + b * (math.sin(v1) - math.sin(v0)))
    if not math.isclose(face.area, area, rel_tol=1.e-8, abs_tol=1.e-8):
        raise ValueError(error)
    if all(full):
        return full

    def point(u, v):
        return cad.Vector(adaptor.Value(u, v).Coord())

    samples = [(full[1], full[0], tuple(point(u, v0 + t * widths[1]) for t in _FRACTIONS))
               for u in ((u0,) if full[0] else (u0, u1))]
    samples += [(full[0], full[1], tuple(point(u0 + t * widths[0], v) for t in _FRACTIONS))
                for v in ((v0,) if full[1] else (v0, v1))]
    edges = list(face.edges())
    if len(edges) != len(samples):
        raise ValueError(error)
    for closed, seam, points in samples:
        matches = [i for i, edge in enumerate(edges)
                   if edge.geom_type == cad.GeomType.CIRCLE and edge.is_closed == closed
                   and BRep_Tool.IsClosed_s(edge.wrapped, face.wrapped) == seam
                   and _same_points(points, tuple(edge.position_at(t) for t in _FRACTIONS))]
        if len(matches) != 1:
            raise ValueError(error)
        edges.pop(matches[0])
    return full


def face_isocurves(face, count_u, count_v):
    for count in (count_u, count_v):
        if type(count) is not int or not 0 <= count <= _MAX_CURVES:
            raise ValueError('Choose 0–16 isocurves in each parameter direction.')
    spline_kinds = (cad.GeomType.BEZIER, cad.GeomType.BSPLINE)
    generated_kinds = (cad.GeomType.EXTRUSION,cad.GeomType.REVOLUTION)
    kinds = (cad.GeomType.PLANE, cad.GeomType.CYLINDER, cad.GeomType.CONE, cad.GeomType.TORUS, cad.GeomType.SPHERE,
             *spline_kinds,*generated_kinds)
    if not isinstance(face, cad.Face) or face.geom_type not in kinds:
        raise ValueError('Isocurve Analysis supports bounded analytic, Bézier and B-spline faces.')
    planar_edges, radius, full = None, None, False
    analytic_trim = False
    toroidal = face.geom_type == cad.GeomType.TORUS
    spherical = face.geom_type == cad.GeomType.SPHERE
    if face.geom_type == cad.GeomType.PLANE:
        try:
            planar_edges = rectangular_surface_edges(SurfaceBody(face))
        except ValueError:
            pass  # fall back to exact intersection with the actual boundary wires
    elif face.geom_type == cad.GeomType.CYLINDER:
        try:
            cylinder, _, full, _, _ = cylindrical_rectangle(face)
        except ValueError:
            analytic_trim = True
            cylinder = BRepAdaptor_Surface(face.wrapped, True).Cylinder()
        radius = cylinder.Radius()
    elif face.geom_type == cad.GeomType.CONE:
        try:
            _, _, _, _, full, _ = conical_sector(face)
        except ValueError:
            analytic_trim = True

    adaptor = BRepAdaptor_Surface(face.wrapped, True)
    bounds = ((adaptor.FirstUParameter(), adaptor.LastUParameter()),
              (adaptor.FirstVParameter(), adaptor.LastVParameter()))
    if any(not math.isfinite(lo) or not math.isfinite(hi) or hi - lo <= _TOL for lo, hi in bounds):
        raise ValueError('The face does not have a finite nondegenerate parameter domain.')
    if face.geom_type in generated_kinds:
        from UI.model.generated_isocurve_support import certify_generated_isocurve_support

        certify_generated_isocurve_support(face,bounds)
        # Native extrusion/revolution U/V curves have exact kernel
        # representations; the analytic pcurve trimming route handles
        # holes and periodic meridians without changing their support.
        return FaceIsocurves(*spline_isocurve_families(face,(count_u,count_v),bounds,analytic=True),None)
    if face.geom_type in spline_kinds:
        return FaceIsocurves(*spline_isocurve_families(face, (count_u, count_v), bounds), None)
    if face.geom_type == cad.GeomType.PLANE and planar_edges is None:
        return _clipped_planar_isos(face, adaptor, bounds, (count_u, count_v))
    torus_periodic = (False, False)
    if toroidal:
        try:
            torus_periodic = _torus_trim(face, adaptor, bounds)
        except ValueError:
            torus = adaptor.Torus()
            if not 1.e-7 < torus.MinorRadius() < torus.MajorRadius() - 1.e-7:
                raise
            analytic_trim = True
    if spherical:
        try:
            full = _sphere_trim(face, adaptor, bounds)
        except ValueError:
            analytic_trim = True
    if analytic_trim:
        if face.geom_type == cad.GeomType.CONE:
            cone = adaptor.Cone()
            radii = [cone.RefRadius() + v * math.sin(cone.SemiAngle()) for v in bounds[1]]
            if min(radii) < -_TOL and max(radii) > _TOL:
                raise ValueError('Conical isocurves cannot cross the singular apex inside the face.')
        return FaceIsocurves(*spline_isocurve_families(face, (count_u, count_v), bounds, analytic=True), radius)
    support = BRep_Tool.Surface_s(face.wrapped)  # global native surface, including TopLoc
    result = []
    for index, count in enumerate((count_u, count_v)):
        family = []
        start, final = bounds[index]
        for line in range(1, count + 1):
            fixed = start + (final - start) * line / (count + 1)
            low, high = (_axis_trim(planar_edges, adaptor.Plane(), index, fixed) if planar_edges is not None
                         else bounds[1 - index])
            curve = support.UIso(fixed) if index == 0 else support.VIso(fixed)
            builder = BRepBuilderAPI_MakeEdge(curve, low, high)
            if not builder.IsDone():
                raise ValueError('OCC could not build a finite native isocurve on this face.')
            edge = cad.Edge(builder.Edge())
            circle = toroidal or spherical or planar_edges is None and index == 1
            closed = torus_periodic[1 - index] if toroidal else circle and full and (not spherical or index == 1)
            if (not edge.is_valid or edge.is_closed != closed
                    or edge.geom_type != (cad.GeomType.CIRCLE if circle else cad.GeomType.LINE)):
                raise ValueError('The native isocurve has an invalid line or circle topology.')
            for fraction in (0., .25, .5, .75, 1.):
                varying = low + fraction * (high - low)
                uv = (fixed, varying) if index == 0 else (varying, fixed)
                point = cad.Vector(adaptor.Value(*uv).Coord())
                # Validate the native BRep edge against actual face space and
                # the independently clipped parameter domain, not a display grid.
                # A complete sphere's meridians end at singular poles with no
                # unique U coordinate. Check exact XYZ at both ends, and face
                # membership by the trim classifier everywhere else.
                at_pole = spherical and full and index == 0 and fraction in (0., 1.)
                if ((edge.position_at(fraction) - point).length > _TOL
                        or not at_pole and BRepClass_FaceClassifier(face.wrapped, gp_Pnt2d(*uv), _TOL).State()
                        not in (TopAbs_IN, TopAbs_ON)):
                    raise ValueError('The native isocurve could not be verified inside the actual face trims.')
            family.append(edge)
        result.append(tuple(family))
    return FaceIsocurves(*result, radius)
