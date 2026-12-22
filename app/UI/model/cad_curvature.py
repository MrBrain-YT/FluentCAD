"""Differential curvature of exact CAD faces and trimmed edges at sampled parameters."""
from dataclasses import dataclass, replace
from math import isfinite

import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepLProp import BRepLProp_SLProps
from OCP.GCPnts import GCPnts_QuasiUniformAbscissa
from OCP.GeomAbs import GeomAbs_C2
from OCP.TColStd import TColStd_Array1OfReal
from OCP.Standard import Standard_Failure
from OCP.TopAbs import TopAbs_REVERSED
from OCP.gp import gp_Pnt, gp_Vec


@dataclass(frozen=True)
class SurfaceCurvature:
    minimum_per_mm: float
    maximum_per_mm: float
    gaussian_per_mm2: float


class SurfaceEvaluator:
    """Reuse the OCC adaptor, including its world transform, for one CAD face."""
    def __init__(self, face):
        self.adaptor = BRepAdaptor_Surface(face.wrapped)
        self.properties = BRepLProp_SLProps(self.adaptor, 2, 1.e-10)
        # OCC's forward surface convention reports convex spheres negative.
        # The display convention is convex positive relative to the outward normal.
        self._sign = 1. if face.wrapped.Orientation() == TopAbs_REVERSED else -1.

    def sample(self, u, v):
        """Return None for a singular point, never substitute 'flat'."""
        if not isfinite(u) or not isfinite(v):
            raise ValueError('Curvature parameters must be finite.')
        props = self.properties
        try:
            props.SetParameters(u, v)
            if not props.IsCurvatureDefined():
                return None
            a, b = sorted((self._sign * props.MinCurvature(), self._sign * props.MaxCurvature()))
            g = props.GaussianCurvature()
        except Standard_Failure:
            return None
        return SurfaceCurvature(a, b, g) if all(map(isfinite, (a, b, g))) else None


@dataclass(frozen=True)
class CurvatureTooth:
    point_mm: tuple[float, float, float]
    vector_per_mm: tuple[float, float, float] | None
    break_before: bool = False

    @property
    def magnitude_per_mm(self):
        return None if self.vector_per_mm is None else float(np.linalg.norm(self.vector_per_mm))


def _curve_sample(adaptor, t):
    point, first, second = gp_Pnt(), gp_Vec(), gp_Vec()
    try:
        adaptor.D2(t, point, first, second)
    except Standard_Failure:
        return CurvatureTooth(adaptor.Value(t).Coord(), None)
    a, b = np.asarray(first.Coord()), np.asarray(second.Coord())
    speed_squared = np.dot(a, a)
    if speed_squared <= 1.e-22 or not np.isfinite(speed_squared):
        return CurvatureTooth(point.Coord(), None)
    # Remove tangential acceleration and convert to derivatives by arc length.
    vector = (b - a * (np.dot(a, b) / speed_squared)) / speed_squared
    return CurvatureTooth(point.Coord(), tuple(map(float, vector)) if np.isfinite(vector).all() else None)


def edge_comb(edge, count):
    """Sample exact derivatives at approximately uniform arc lengths on a trimmed edge."""
    if type(count) is not int or not 2 <= count <= 250:
        raise ValueError('Choose between 2 and 250 curvature samples.')
    adaptor = BRepAdaptor_Curve(edge.wrapped)
    first, last = adaptor.FirstParameter(), adaptor.LastParameter()
    if not isfinite(first) or not isfinite(last) or abs(last - first) <= 1.e-12:
        raise ValueError('Select a curve with a finite length.')
    try:
        spacing = GCPnts_QuasiUniformAbscissa(adaptor, count, first, last)
        if not spacing.IsDone() or spacing.NbPoints() != count:
            raise ValueError('Could not space curvature samples along this curve.')
        parameters = tuple(spacing.Parameter(i) for i in range(1, count + 1))
        if edge.wrapped.Orientation() == TopAbs_REVERSED:
            parameters = parameters[::-1]
        intervals = adaptor.NbIntervals(GeomAbs_C2)
        breaks = ()
        if intervals > 1:
            bounds = TColStd_Array1OfReal(1, intervals + 1)
            adaptor.Intervals(bounds, GeomAbs_C2)
            breaks = tuple(bounds)[1:-1]  # OCP arrays expose iteration, not Value, in pinned bindings.
        output = []
        previous = None
        for parameter in parameters:
            item = _curve_sample(adaptor, parameter)
            if previous is not None and any(min(previous, parameter) < cut <= max(previous, parameter)
                                             for cut in breaks):
                item = replace(item, break_before=True)
            output.append(item)
            previous = parameter
        return tuple(output)
    except Standard_Failure as error:
        raise ValueError('Could not evaluate curvature on this edge.') from error
