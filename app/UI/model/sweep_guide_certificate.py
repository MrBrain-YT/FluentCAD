"""Whole-interval certificates for Sweep guide surfaces, excluding sampled guesses."""

import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.Geom import Geom_TrimmedCurve
from OCP.Geom2dAdaptor import Geom2dAdaptor_Curve
from OCP.Geom2dInt import Geom2dInt_GInter
from OCP.GeomAPI import GeomAPI
from OCP.GeomConvert import GeomConvert
from OCP.Standard import Standard_Failure
from OCP.TopAbs import TopAbs_IN, TopAbs_ON

from UI.model.curve_spans import native_curve


CERTIFIED_GUIDE_SURFACE = 'sweep_certified_guide_surface'
_MAX_BOUNDARIES = 96
_MAX_CURVES = 32
_MAX_POLES = 192
_MAX_EVENTS = 768


def exact_guide_ref(value):
    from UI.model.sweep_surface_guide import is_independent_guide, independent_guide_reference

    if is_independent_guide(value):
        independent_guide_reference(value)
        return value
    ref = value.get('reference') if isinstance(value, dict) and value.get('kind') == 'face' else None
    if (not isinstance(ref, dict) or ref.get('kind') != 'face' or ref.get('version') != 3
            or ref.get('body_frame') is not True or ref.get('track_survivors') is not False
            or not isinstance(ref.get('body_id'), str) or not ref['body_id']
            or not isinstance(ref.get('feature_id'), str) or not ref['feature_id']):
        raise ValueError('Exact guide trim requires a stable body-local support face.')
    return value


def _planar_adaptor(edge, plane, *, verify=True):
    curve, first, last = native_curve(edge)
    if not all(math.isfinite(t) for t in (first, last)) or last-first <= 1.e-12:
        raise ValueError('Guide path has an unusable native parameter interval.')
    if verify:
        # Positive rational weights place the entire curve in the affine
        # hull of its trimmed control points. Validate this, not a sample
        # of displayed vertices on the plane.
        trimmed = Geom_TrimmedCurve(curve, first, last)
        poles = GeomConvert.CurveToBSplineCurve_s(trimmed)
        if poles.NbPoles() > _MAX_POLES:
            raise ValueError('The selected guide curve exceeds the exact verification limit.')
        axis = plane.Axis().Direction()
        ox, oy, oz = plane.Location().Coord()
        dx, dy, dz = axis.Coord()
        for index in range(1, poles.NbPoles()+1):
            x,y,z = poles.Pole(index).Coord()
            w = poles.Weight(index)
            distance = (x-ox)*dx + (y-oy)*dy + (z-oz)*dz
            if not math.isfinite(w) or w <= 0. or not math.isfinite(distance) or abs(distance) > 1.e-7:
                raise ValueError('The complete guide path must lie on the supporting plane.')
    return curve, Geom2dAdaptor_Curve(GeomAPI.To2d_s(curve, plane), first, last), first, last


def _events(source, boundary, first, last):
    result = Geom2dInt_GInter(source, boundary, 1.e-9, 1.e-9)
    if not result.IsDone():
        raise ValueError('Could not prove intersections with the guide trim.')
    if result.NbPoints() + 2*result.NbSegments() > _MAX_EVENTS:
        raise ValueError('The guide trim has too many exact intersections.')
    points = [result.Point(i).ParamOnFirst() for i in range(1,result.NbPoints()+1)]
    for i in range(1,result.NbSegments()+1):
        segment = result.Segment(i)
        points.append(segment.FirstPoint().ParamOnFirst() if segment.HasFirstPoint() else first)
        points.append(segment.LastPoint().ParamOnFirst() if segment.HasLastPoint() else last)
    if any(not math.isfinite(t) for t in points):
        raise ValueError('Could not prove intersections with the guide trim.')
    return tuple(max(first,min(last,t)) for t in points)


def certify_planar_guide(path, support):
    """Intersect with every trimmed wire, including hole boundaries, before classifying intervals."""
    edges = tuple(support.edges())
    if not 1 <= len(path) <= _MAX_CURVES or not 1 <= len(edges) <= _MAX_BOUNDARIES:
        raise ValueError('Exact trim review supports up to 32 path curves and 96 face edges.')
    plane = BRepAdaptor_Surface(support.wrapped, True).Plane()
    try:
        boundary = tuple(_planar_adaptor(edge, plane)[1] for edge in edges)
        for edge in path:
            curve, bounded, first, last = _planar_adaptor(edge, plane)
            events = {first, last}
            for trim in boundary:
                events.update(_events(bounded, trim, first, last))
                if len(events) > _MAX_EVENTS:
                    raise ValueError('The guide trim has too many exact intersections.')
            parameters = sorted(events)
            witnesses = (*parameters, *(a+(b-a)*.5 for a,b in zip(parameters[:-1],parameters[1:],strict=True)))
            for parameter in witnesses:
                classifier = BRepClass_FaceClassifier(support.wrapped, curve.Value(parameter), 2.e-7)
                if classifier.State() not in (TopAbs_IN, TopAbs_ON):
                    raise ValueError('The sweep path leaves the exact guide trim or crosses a hole.')
    except Standard_Failure as exc:
        raise ValueError('Could not prove intersections with the guide trim.') from exc


def certify_native_curved_edges(path, guide_face):
    """A native boundary incidence is a stronger certificate than a sampled 3D fit."""
    boundaries = tuple(guide_face.edges())
    if (not 1 <= len(path) <= _MAX_CURVES or not 1 <= len(boundaries) <= _MAX_BOUNDARIES
            or not all(any(edge.is_same(boundary) for boundary in boundaries) for edge in path)):
        raise ValueError('Exact curved guide trim needs native boundary edges of the selected guide face.')
