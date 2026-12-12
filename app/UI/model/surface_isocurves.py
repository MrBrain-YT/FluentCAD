"""Read-only exact native parameter curves on bounded CAD faces."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.ElSLib import ElSLib
from OCP.TopAbs import TopAbs_IN, TopAbs_ON
from OCP.gp import gp_Pnt2d

from UI.model.cylindrical_surface_offset import cylindrical_rectangle
from UI.model.surface_body import SurfaceBody, rectangular_surface_edges

_MAX_CURVES = 16
_TOL = 1.e-7


@dataclass(frozen=True)
class FaceIsocurves:
    constant_u: tuple
    constant_v: tuple
    radius_mm: float | None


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


def face_isocurves(face, count_u, count_v):
    for count in (count_u, count_v):
        if type(count) is not int or not 0 <= count <= _MAX_CURVES:
            raise ValueError('Choose 0–16 isocurves in each parameter direction.')
    if not isinstance(face, cad.Face) or face.geom_type not in (cad.GeomType.PLANE, cad.GeomType.CYLINDER):
        raise ValueError('Isocurve Analysis supports rectangular planar faces and complete cylindrical sides.')
    if face.geom_type == cad.GeomType.PLANE:
        try:
            planar_edges = rectangular_surface_edges(SurfaceBody(face))
        except ValueError as exc:
            raise ValueError('Planar Isocurve Analysis requires a rectangular face without holes.') from exc
        radius = None
    else:
        try:
            cylinder, _, full, _, _ = cylindrical_rectangle(face)
        except ValueError as exc:
            raise ValueError('Cylindrical Isocurve Analysis needs a cylindrical side without holes or irregular trims.') from exc
        if not full:
            raise ValueError('Cylindrical Isocurve Analysis requires a complete 360° side, not a sector.')
        planar_edges, radius = None, cylinder.Radius()

    adaptor = BRepAdaptor_Surface(face.wrapped, True)
    bounds = ((adaptor.FirstUParameter(), adaptor.LastUParameter()),
              (adaptor.FirstVParameter(), adaptor.LastVParameter()))
    if any(not math.isfinite(lo) or not math.isfinite(hi) or hi - lo <= _TOL for lo, hi in bounds):
        raise ValueError('The face does not have a finite nondegenerate parameter domain.')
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
            circle = radius is not None and index == 1
            if (not edge.is_valid or edge.is_closed != circle
                    or edge.geom_type != (cad.GeomType.CIRCLE if circle else cad.GeomType.LINE)):
                raise ValueError('The native isocurve has an invalid line or circle topology.')
            for fraction in (0., .25, .5, .75, 1.):
                varying = low + fraction * (high - low)
                uv = (fixed, varying) if index == 0 else (varying, fixed)
                point = cad.Vector(adaptor.Value(*uv).Coord())
                # Validate the native BRep edge against actual face space and
                # the independently clipped parameter domain, not a display grid.
                if ((edge.position_at(fraction) - point).length > _TOL
                        or BRepClass_FaceClassifier(face.wrapped, gp_Pnt2d(*uv), _TOL).State()
                        not in (TopAbs_IN, TopAbs_ON)):
                    raise ValueError('The native isocurve could not be verified inside the actual face trims.')
            family.append(edge)
        result.append(tuple(family))
    return FaceIsocurves(*result, radius)
