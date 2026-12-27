"""Exact nearest side generator for a varying-angle rational spline."""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.Standard import Standard_Failure

from UI.model.cylindrical_surface_offset import cylindrical_rectangle
from UI.model.parallel_sweep_native import _convert_edge
from UI.model.sketch_spline_polygon_closest import SPLINE_KINDS
from UI.model.sketch_trimmed_round_closest import NativeAxes, _verify_face


SPLINE_CYLINDER_GENERATOR_START = 'closest_spline_cylinder_generator_start'
SPLINE_CYLINDER_GENERATOR_END = 'closest_spline_cylinder_generator_end'
SPLINE_CYLINDER_GENERATOR_MODES = (SPLINE_CYLINDER_GENERATOR_START, SPLINE_CYLINDER_GENERATOR_END)
SPLINE_CYLINDER_GENERATOR_ARCHIVE = 727
_TOL = 1.e-7


@dataclass(frozen=True)
class CylinderSideTrace:
    mode: str
    frame: NativeAxes
    angle: float
    radius: float
    heights: tuple


def _signed_left(points, angle):
    return math.cos(angle) * points[:, 1] - math.sin(angle) * points[:, 0]


def _strict_wedge(points, low, high):
    return np.all(_signed_left(points, low) > _TOL) and np.all(_signed_left(points, high) < -_TOL)


def _side_trace(source, face):
    if (source.geom_type not in SPLINE_KINDS or not source.is_valid or source.is_closed
            or source.length <= _TOL or face.geom_type != cad.GeomType.CYLINDER):
        raise ValueError('A cylindrical side generator needs an open native spline and one cylindrical sector.')
    cylinder, _, full, _, _ = cylindrical_rectangle(face)
    if full:
        raise ValueError('Choose a finite cylindrical sector with two angular sides.')
    support = BRepAdaptor_Surface(face.wrapped, True)
    low, high = support.FirstUParameter(), support.LastUParameter()
    bottom, top = support.FirstVParameter(), support.LastVParameter()
    radius = cylinder.Radius()
    if (not all(math.isfinite(x) and abs(x) <= 1.e6 for x in (low, high, bottom, top, radius))
            or radius <= _TOL or top - bottom <= 2. * _TOL):
        raise ValueError('The selected cylinder needs finite angular and axial trims.')
    half_complement = (math.tau - (high - low)) * .5
    if not 1.e-8 < half_complement < math.pi - 1.e-8:
        raise ValueError('The cylindrical sector must have an unambiguous angular side.')
    axes = NativeAxes.of(cylinder)
    spans = _convert_edge(source)
    if not 1 <= len(spans) <= 16:
        raise ValueError('Cylindrical side projection supports up to sixteen native spans.')
    nets = []
    for span in spans:
        points = np.array([axes.coords(point) for point in span.poles], dtype=float)
        weights = np.asarray(span.weights, dtype=float)
        if (len(weights) != len(points) or not 2 <= len(points) <= 9 or not np.isfinite(points).all()
                or np.max(np.abs(points)) > 1.e6 or not np.isfinite(weights).all()
                or not 1.e-6 <= float(weights.min()) <= float(weights.max()) <= 1.e6):
            raise ValueError('Cylindrical side projection needs bounded positive native weights and degree up to eight.')
        if nets and np.linalg.norm(nets[-1][-1] - points[0]) > _TOL:
            raise ValueError('The source spline must keep connected native spans.')
        nets.append(points)
    poles = np.concatenate(nets)
    # Each rational span is a convex combination of its poles. For a
    # wedge narrower than pi, the two strict half-space bounds exclude
    # both the axis and the equal-distance angular bisector everywhere.
    if _strict_wedge(poles, low - half_complement, low):
        mode, angle = SPLINE_CYLINDER_GENERATOR_START, low
    elif _strict_wedge(poles, high, high + half_complement):
        mode, angle = SPLINE_CYLINDER_GENERATOR_END, high
    else:
        raise ValueError('The spline leaves its one certified side or touches the angular bisector.')
    pole_rays = np.arctan2(poles[:, 1], poles[:, 0])
    angular_spread = np.max(np.abs(np.arctan2(np.sin(pole_rays - pole_rays[0]), np.cos(pole_rays - pole_rays[0]))))
    if angular_spread <= 1.e-8:
        raise ValueError('Use the meridian projection for a spline on a single radial plane.')
    if poles[:, 2].min() <= bottom + _TOL or poles[:, 2].max() >= top - _TOL:
        raise ValueError('All spline control heights must stay strictly inside the cylinder ends.')
    first, last = float(poles[0, 2]), float(poles[-1, 2])
    if abs(last - first) <= _TOL:
        raise ValueError('The nearest cylindrical side degenerates to one point.')
    direction = math.copysign(1., last - first)
    # Ordered control heights and strictly positive weights certify
    # monotonicity of the scalar rational Bézier height on each span.
    if np.any(np.diff(poles[:, 2]) * direction < 0.):
        raise ValueError('The spline control heights must keep one directed order.')
    return CylinderSideTrace(mode, axes, angle, radius, (first, last))


def cylinder_spline_generator_mode(source, face):
    try:
        return _side_trace(source, face).mode
    except (ValueError, RuntimeError, Standard_Failure):
        return None


def nearest_spline_on_cylinder_generator(source, face, *, mode):
    """Emit the single exact directed side edge; never fit a spatial spline."""
    try:
        trace = _side_trace(source, face)
        if mode != trace.mode:
            raise ValueError('The spline no longer projects onto its original cylindrical side.')
        axes = trace.frame
        radial = axes.radial(trace.angle)
        endpoints = tuple(axes.center + radial * trace.radius + axes.normal * h for h in trace.heights)
        result = cad.Edge.make_line(*endpoints)
        for index, expected in enumerate(endpoints):
            if (result.position_at(float(index)) - expected).length > _TOL:
                raise ValueError('The projected generator endpoints did not keep their directed source order.')
        return _verify_face(result, face, _TOL)
    except Standard_Failure as exc:
        raise ValueError('Could not construct the exact nearest cylindrical side.') from exc
