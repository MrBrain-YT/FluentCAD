"""A native spline construction axis has one verified trimmed chart point."""
import math

import build123d as cad
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.BRepTools import BRepTools
from OCP.Geom import Geom_BSplineSurface
from OCP.gp import gp_Pnt, gp_Pnt2d, gp_Vec
from OCP.TopAbs import TopAbs_IN, TopAbs_ON, TopAbs_REVERSED

from UI.model.exact_spline_spline_section import _native_surface, intrinsic_spline_height
from UI.model.spline_iso_vector import _affine_chart
from UI.model.weighted_spline_chart import certified_weighted_chart, is_weighted_spline
from UI.model.weighted_spline_pair_section import intrinsic_weighted_height


AXIS_NORMAL_SPLINE = 'axis_normal_native_spline_through_point'
SPLINE_NORMAL_ARCHIVE = 546
SPLINE_NORMAL_FACES = frozenset((cad.GeomType.BEZIER,cad.GeomType.BSPLINE))
_POINT_ERROR = 'The selected point must lie on the finite trimmed spline face.'


def _derivatives(native,u,v):
    point,du,dv = gp_Pnt(),gp_Vec(),gp_Vec()
    native.D1(u,v,point,du,dv)
    return (cad.Vector(item.Coord()) for item in (point,du,dv))


def _unit_normal(du,dv):
    magnitude = du.length*dv.length
    cross = du.cross(dv)
    if not math.isfinite(magnitude) or magnitude <= 1.e-14 or cross.length <= magnitude*1.e-9:
        raise ValueError('The selected spline chart has no regular normal at this point.')
    return cross.normalized()


def _chart_coordinates(face,native,point):
    weighted = is_weighted_spline(native)
    try:
        # The linear chart image determines unique U/V, not a local
        # minimum of point-to-surface distance. A flat chart can use its
        # center normal, but still must pass the complete coefficient proof.
        ray = intrinsic_weighted_height(native,native) if weighted else intrinsic_spline_height(face,face)
    except ValueError:
        u0,u1,v0,v1 = native.Bounds()
        _,du,dv = _derivatives(native,(u0+u1)/2.,(v0+v1)/2.)
        ray = _unit_normal(du,dv)
    certify = certified_weighted_chart if weighted else _affine_chart
    try:
        coords,_ = certify(native,ray)
        return coords(point)
    except ValueError as exc:
        raise ValueError('The native spline face needs a unique affine transverse chart for a normal axis.') from exc


def _smooth_station(native,axis,value,low,high,tolerance):
    if not isinstance(native,Geom_BSplineSurface):
        return
    degree = getattr(native,axis+'Degree')()
    count = getattr(native,'Nb'+axis+'Knots')()
    knot = getattr(native,axis+'Knot')
    multiplicity = getattr(native,axis+'Multiplicity')
    for index in range(2,count):
        station = knot(index)
        if (low+tolerance < station < high-tolerance and abs(station-value) <= tolerance
                and degree-multiplicity(index) < 1):
            raise ValueError('The selected spline point is on an internal knot without a unique smooth normal.')


def axis_normal_on_native_spline(face,point):
    if not isinstance(face,cad.Face) or face.geom_type not in SPLINE_NORMAL_FACES:
        raise ValueError('Select a finite native spline face for the normal axis.')
    if not isinstance(point,cad.Vector) or not all(math.isfinite(value) for value in point):
        raise ValueError(_POINT_ERROR)
    native = _native_surface(face)
    u,v = _chart_coordinates(face,native,point)
    u0,u1,v0,v1 = BRepTools.UVBounds_s(face.wrapped)
    if not all(map(math.isfinite,(u,v,u0,u1,v0,v1))) or min(u1-u0,v1-v0) <= 1.e-10:
        raise ValueError(_POINT_ERROR)
    tolerance = max(1.e-10, min(1.e-7, min(u1-u0,v1-v0)*1.e-8),
                    32.*math.ulp(max(abs(value) for value in (u0,u1,v0,v1))))
    if not (u0-tolerance <= u <= u1+tolerance and v0-tolerance <= v <= v1+tolerance):
        raise ValueError(_POINT_ERROR)
    u,v = max(u0,min(u,u1)),max(v0,min(v,v1))
    state = BRepClass_FaceClassifier(face.wrapped,gp_Pnt2d(u,v),tolerance).State()
    if state not in (TopAbs_IN,TopAbs_ON):
        raise ValueError(_POINT_ERROR)
    # Reject globally interior C0 knots, including a trim lying on a
    # native crease: trimming to one side does not choose a different recipe.
    a,b,c,d = native.Bounds()
    _smooth_station(native,'U',u,a,b,tolerance)
    _smooth_station(native,'V',v,c,d,tolerance)
    actual,du,dv = _derivatives(native,u,v)
    distance = (actual-point).length
    world_tol = max(2.e-7, 64.*math.ulp(max(abs(value) for value in point)))
    if not math.isfinite(distance) or distance > world_tol:
        raise ValueError(_POINT_ERROR)
    normal = _unit_normal(du,dv)
    return cad.Axis(point,-normal if face.wrapped.Orientation()==TopAbs_REVERSED else normal)
