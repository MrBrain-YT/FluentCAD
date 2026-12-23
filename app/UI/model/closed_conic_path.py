"""Directed native distance along a closed conic from an explicit datum."""
import math

import build123d as cad
from OCP.GCPnts import GCPnts_AbscissaPoint

from UI.model.geometry_references import make_reference,resolve_reference
from UI.model.plane_along_path import _native_derivative,_native_path_sample,native_path_length
from UI.model.sketch_projection_curves import projectable_sketch_curves


POINT_CLOSED_PATH = 'point_along_closed_conic'
CLOSED_PATH_POINT_ARCHIVE = 549
PLANE_CLOSED_PATH = 'plane_along_closed_conic'
CLOSED_PATH_PLANE_ARCHIVE = 550
CLOSED_PATH_START_KINDS = frozenset({'datum_point','vertex','sketch_point','spatial_point'})
_CONICS = frozenset((cad.GeomType.CIRCLE,cad.GeomType.ELLIPSE))
_EDGE_ERROR = 'Select one complete closed circular or elliptical edge.'
_START_ERROR = 'The selected start point must lie on the closed conic path.'


def is_closed_conic(edge):
    return isinstance(edge,cad.Edge) and edge.is_valid and edge.geom_type in _CONICS and edge.is_closed


def _closed_adaptor(edge):
    if not is_closed_conic(edge):
        raise ValueError(_EDGE_ERROR)
    adaptor = edge.geom_adaptor()
    first,last = adaptor.FirstParameter(),adaptor.LastParameter()
    if (not all(math.isfinite(value) for value in (first,last))
            or abs(last-first-math.tau) > 1.e-8):
        raise ValueError(_EDGE_ERROR)
    return adaptor,first,last


def _unique_named_edge(sketch,token):
    matches = tuple(edge for name,edge in projectable_sketch_curves(sketch) if name==token)
    return matches[0] if len(matches)==1 else None


def closed_named_conic_reference(sketch, feature_id, token, *, accepts=is_closed_conic):
    if not accepts(_unique_named_edge(sketch,token)):
        return None
    return {'kind':'sketch_curve','feature_id':feature_id,'curve':token}


def closed_body_conic_reference(shape, feature_id, names, index, *, accepts=is_closed_conic):
    if not accepts(shape.edges()[index]):
        return None
    ref = make_reference(feature_id,shape,'edge',index,names,body_frame=True)
    if ref.get('version') != 3 or ref.get('body_frame') is not True:
        raise ValueError('The selected closed edge needs a unique stable body identity.')
    return ref


def resolve_closed_path(reference,results,names,*,spline=False):
    error = _EDGE_ERROR if not spline else 'Select one complete closed native B-spline.'
    if not isinstance(reference,dict) or not isinstance(source_id:=reference.get('feature_id'),str):
        raise ValueError(error)
    source = results.get(source_id)
    if reference.get('kind') == 'sketch_curve':
        if not isinstance(reference.get('curve'),str):
            raise ValueError(error)
        edge = _unique_named_edge(source,reference['curve'])
    elif (reference.get('kind') == 'edge' and reference.get('version') == 3
          and reference.get('body_frame') is True and hasattr(source,'edges')):
        index = resolve_reference(reference,source,source_id,body_names=names.get(source_id))
        edge = source.edges()[index]
    else:
        raise ValueError(error)
    if spline:
        from UI.model.closed_spline_path import is_closed_spline

        if not is_closed_spline(edge):
            raise ValueError(error)
    else:
        _closed_adaptor(edge)
    return edge


def _conic_station(edge,start):
    adaptor,first,last = _closed_adaptor(edge)
    if not isinstance(start,cad.Vector) or not all(math.isfinite(value) for value in start):
        raise ValueError(_START_ERROR)
    if edge.geom_type == cad.GeomType.CIRCLE:
        conic = adaptor.Circle()
        major = minor = conic.Radius()
    else:
        conic = adaptor.Ellipse()
        major,minor = conic.MajorRadius(),conic.MinorRadius()
    if not all(math.isfinite(r) for r in (major,minor)) or min(major,minor) <= 1.e-8:
        raise ValueError(_EDGE_ERROR)
    frame = conic.Position()
    delta = start-cad.Vector(frame.Location().Coord())
    x,y = (cad.Vector(axis.Coord()) for axis in (frame.XDirection(),frame.YDirection()))
    phase = math.atan2(delta.dot(y)/minor,delta.dot(x)/major)
    parameter = first+(phase-first)%math.tau
    # Round-off at the periodic endpoint should not select a different start.
    if abs(parameter-last) <= 1.e-12:
        parameter = first
    exact = cad.Vector(adaptor.Value(parameter).Coord())
    tolerance = max(2.e-7,64.*math.ulp(max(abs(value) for value in start)))
    if (exact-start).length > tolerance:
        raise ValueError(_START_ERROR)
    from_first = GCPnts_AbscissaPoint.Length_s(adaptor,first,parameter,1.e-10) if parameter>first else 0.
    length = native_path_length(edge)
    if not math.isfinite(length) or length<=1.e-8 or not math.isfinite(from_first):
        raise ValueError(_EDGE_ERROR)
    start_station = from_first if edge.is_forward else length-from_first
    return start_station,length,adaptor,parameter,cad.Vector(frame.Direction().Coord())


def _closed_sample(edge,start,mode,value,reverse):
    if type(reverse) is not bool or mode not in ('relative','distance') or not math.isfinite(value):
        raise ValueError('Choose a finite distance or relative position on one full loop.')
    start_station,length,adaptor,parameter,binormal = _conic_station(edge,start)
    travel = length*value if mode=='relative' else value
    tolerance = max(1.e-9,1.e-10*length)
    if travel < -tolerance or travel > length+tolerance:
        raise ValueError('The selected distance must stay within one full loop.')
    if abs(travel) > tolerance and abs(travel-length) > tolerance:
        station = (start_station-travel if reverse else start_station+travel)%length
        adaptor,parameter = _native_path_sample(edge,station)
    return adaptor,parameter,binormal


def point_along_closed_conic(edge,start,mode,value,*,reverse=False):
    adaptor,parameter,_ = _closed_sample(edge,start,mode,value,reverse)
    return cad.Vector(adaptor.Value(parameter).Coord())


def plane_along_closed_conic(edge,start,mode,value,*,reverse=False,roll=0.):
    if not math.isfinite(roll) or abs(roll) > 360.:
        raise ValueError('The closed path plane roll must be between −360° and 360°.')
    adaptor,parameter,binormal = _closed_sample(edge,start,mode,value,reverse)
    position,tangent = _native_derivative(adaptor,parameter)
    if edge.is_forward == reverse:
        tangent = -tangent
    # The conic binormal is constant around the whole loop. It defines a
    # stable zero-roll frame even at the periodic parameter seam.
    angle = math.radians(roll)
    x = binormal*math.cos(angle)+tangent.cross(binormal)*math.sin(angle)
    return cad.Plane(origin=position,x_dir=x,z_dir=tangent)
