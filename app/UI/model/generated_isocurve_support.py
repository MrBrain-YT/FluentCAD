"""Finite native generator certificates for extruded and revolved surfaces.

An extrusion is regular when its generator has nonzero transverse tangent.
A revolution additionally needs a regular meridian on one side of the axis.
Positive rational Bezier weights and exact derivative bounds certify these
conditions across complete trimmed generator spans; no sampled grid is used.
"""
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
from OCP.Geom import Geom_RectangularTrimmedSurface,Geom_SurfaceOfLinearExtrusion,Geom_SurfaceOfRevolution

from UI.model.parallel_sweep_native import _convert_edge,certify_monotone_projection

_TOL=1.e-7
_MAX_GENERATOR_SPANS=64


def _generator_spans(surface,bounds,index):
    curve=surface.BasisCurve()
    low,high=bounds[index]
    if curve is None or not all(map(math.isfinite,(low,high))) or high-low<=1.e-12:
        raise ValueError('The native surface generator does not have a finite parameter domain.')
    maker=BRepBuilderAPI_MakeEdge(curve,low,high)
    if not maker.IsDone():
        raise ValueError('Could not retain the exact native surface generator.')
    edge=cad.Edge(maker.Edge())
    if not edge.is_valid or edge.length<=_TOL:
        raise ValueError('The native surface generator is degenerate.')
    spans=_convert_edge(edge)
    if not spans or len(spans)>_MAX_GENERATOR_SPANS:
        raise ValueError('The native surface generator exceeds the isocurve verification budget.')
    return spans


def _prove_regular_spans(spans,axis=None):
    for span in spans:
        chord=span.poles[-1]-span.poles[0]
        if axis is not None:
            chord-=axis*chord.dot(axis)
        if chord.length<=_TOL:
            raise ValueError('The native generator has an uncertified transverse tangent.')
        try:
            certify_monotone_projection((span,),span.poles[0],chord.normalized())
        except ValueError as exc:
            raise ValueError('The native generator has an uncertified transverse tangent.') from exc


def certify_generated_isocurve_support(face,bounds):
    if not isinstance(face,cad.Face) or not face.is_valid:
        raise ValueError('Choose a valid bounded native extrusion or revolution face.')
    surface=BRep_Tool.Surface_s(face.wrapped)
    while isinstance(surface,Geom_RectangularTrimmedSurface):
        surface=surface.BasisSurface()
    if isinstance(surface,Geom_SurfaceOfLinearExtrusion):
        spans=_generator_spans(surface,bounds,0)
        axis=cad.Vector(surface.Direction().Coord())
        # A nonzero projected tangent excludes parallel generator/extrusion
        # directions and guarantees the cross product of U and V tangents.
        _prove_regular_spans(spans,axis)
        return 'extrusion'
    if isinstance(surface,Geom_SurfaceOfRevolution):
        spans=_generator_spans(surface,bounds,1)
        native=surface.Axis()
        origin=cad.Vector(native.Location().Coord())
        axis=cad.Vector(native.Direction().Coord())
        initial=spans[0].poles[0]-origin
        initial-=axis*initial.dot(axis)
        if initial.length<=_TOL:
            raise ValueError('The native revolution generator touches the rotation axis.')
        radial=initial.normalized()
        lateral=axis.cross(radial).normalized()
        scale=max(1.,*( (point-origin).length for span in spans for point in span.poles))
        tolerance=max(_TOL,scale*2.e-9)
        for span in spans:
            if any(abs((point-origin).dot(lateral))>tolerance for point in span.poles):
                raise ValueError('The native revolution generator must stay in one meridian plane.')
            if any((point-origin).dot(radial)<=tolerance for point in span.poles):
                raise ValueError('The native revolution generator touches or crosses the rotation axis.')
        _prove_regular_spans(spans)
        return 'revolution'
    raise ValueError('Choose a bounded native extrusion or revolution face.')


def certify_generated_surface_range(face,bounds):
    """Prove a rectangular generated trim injective over the complete range.

    A strictly monotone transverse coordinate uniquely identifies the
    extrusion generator station, and then the axial coordinate identifies
    its translation. For revolution, a monotone coordinate in the meridian
    identifies its (radius,height), then a proper non-full angular range
    gives a unique point on that station's circle.
    """
    category=certify_generated_isocurve_support(face,bounds)
    support=BRep_Tool.Surface_s(face.wrapped)
    while isinstance(support,Geom_RectangularTrimmedSurface):
        support=support.BasisSurface()
    spans=_generator_spans(support,bounds,0 if category=='extrusion' else 1)
    chord=spans[-1].poles[-1]-spans[0].poles[0]
    if category=='extrusion':
        axis=cad.Vector(support.Direction().Coord())
        chord-=axis*chord.dot(axis)
    elif bounds[0][1]-bounds[0][0]>=math.tau-1.e-7:
        raise ValueError('Choose an open rectangular revolution trim below a full turn.')
    if chord.length<=_TOL:
        raise ValueError('The complete native generator is not certified injective for range changes.')
    try:
        certify_monotone_projection(spans,spans[0].poles[0],chord.normalized())
    except ValueError as exc:
        raise ValueError('The complete native generator is not certified injective for range changes.') from exc
    return category
