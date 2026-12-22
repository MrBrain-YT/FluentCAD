"""Directed axial-line projections onto certified native spline extrusions."""
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.Geom import Geom_RectangularTrimmedSurface,Geom_SurfaceOfLinearExtrusion
from OCP.Standard import Standard_Failure

from UI.model.generated_isocurve_support import _generator_spans
from UI.model.parallel_sweep_native import certify_monotone_projection
from UI.model.parametric_surface_extension import _support
from UI.model.surface_body import SurfaceBody

GENERATED_VECTOR_SPLIT='split_generated_vector'
GENERATED_CLOSEST_SPLIT='split_generated_closest'
GENERATED_VECTOR_SPLIT_ARCHIVE=385
_TOL=2.e-7


def project_axial_line_to_extrusion(edge,face,vector):
    """Project the whole axial segment; the transverse hit is unique.

    A strictly monotone generator along the normal to the ray/axis plane
    proves that there is exactly one station on the finite target strip
    intersecting any source ray. The axial coordinate subsequently changes
    affinely over the line. This proves first-forward and trim coverage
    for the complete source, without sampled nearest-point reconstruction.
    """
    if not isinstance(edge,cad.Edge) or edge.geom_type!=cad.GeomType.LINE or not edge.is_valid:
        raise ValueError('Choose one straight source edge parallel to the native extrusion axis.')
    if not isinstance(face,cad.Face) or face.geom_type!=cad.GeomType.EXTRUSION:
        raise ValueError('Choose a certified native spline extrusion face.')
    try:
        support=_support(SurfaceBody(face),generated=True)
        surface=BRep_Tool.Surface_s(face.wrapped)
        while isinstance(surface,Geom_RectangularTrimmedSurface):
            surface=surface.BasisSurface()
        if not isinstance(surface,Geom_SurfaceOfLinearExtrusion):
            raise ValueError('The selected face does not have a native extrusion generator.')
        return _project(edge,surface,support.trim,vector)
    except Standard_Failure as error:
        raise ValueError('Could not project the axial line onto the native extrusion.') from error


def _project(edge,surface,trim,vector):
    u0,u1,v0,v1=trim
    axis=cad.Vector(surface.Direction().Coord()).normalized()
    p,q=edge.position_at(0.),edge.position_at(1.)
    delta=q-p
    if delta.length<=_TOL or delta.normalized().cross(axis).length>1.e-8:
        raise ValueError('The source edge must be parallel to the native extrusion axis.')
    ray=cad.Vector(vector)
    if not math.isfinite(ray.length) or ray.length<=_TOL:
        raise ValueError('Choose a finite nonzero projection vector.')
    ray=ray.normalized()
    transverse=ray-axis*ray.dot(axis)
    if transverse.length<1.e-6:
        raise ValueError('The projection vector must cross the extrusion axis.')
    transverse_normal=axis.cross(transverse).normalized()
    basis=surface.BasisCurve()
    spans=_generator_spans(surface,((u0,u1),(v0,v1)),0)
    # Strictly monotone in the coordinate constant along all directed rays.
    a,b=cad.Vector(basis.Value(u0).Coord()),cad.Vector(basis.Value(u1).Coord())
    sign=(b-a).dot(transverse_normal)
    if abs(sign)<=_TOL:
        raise ValueError('No unique directed hit is certified for this generator and vector.')
    normal=transverse_normal*(1. if sign>0 else -1.)
    try:
        certify_monotone_projection(spans,a,normal)
    except ValueError as exc:
        raise ValueError('No unique directed hit is certified for this generator and vector.') from exc
    coordinate=(p-a).dot(normal)
    width=(b-a).dot(normal)
    if coordinate<-_TOL or coordinate>width+_TOL:
        raise ValueError('The forward ray misses the finite extrusion trim.')
    # The monotonic certificate covers the full range, not just endpoints.
    lo,hi=u0,u1
    for _ in range(72):
        mid=(lo+hi)*.5
        value=(cad.Vector(basis.Value(mid).Coord())-a).dot(normal)
        if value<coordinate:
            lo=mid
        else:
            hi=mid
    station=(lo+hi)*.5
    start=cad.Vector(basis.Value(station).Coord())
    if abs((start-p).dot(normal))>_TOL:
        raise ValueError('The native station did not satisfy the directed projection.')
    hits=[]
    for endpoint in (p,q):
        travel=(start-endpoint).dot(transverse)/transverse.length**2
        if travel<-_TOL:
            raise ValueError('The selected vector points away from the finite extrusion.')
        projected=endpoint+ray*travel
        height=(projected-start).dot(axis)
        if height<v0-_TOL or height>v1+_TOL:
            raise ValueError('The projected line exceeds the finite extrusion trim.')
        native=cad.Vector(surface.Value(station,min(v1,max(v0,height))).Coord())
        if (native-projected).length>_TOL:
            raise ValueError('The directed hit did not preserve the exact native surface.')
        hits.append(native)
    result=cad.Edge.make_line(*hits)
    if not result.is_valid or result.length<=_TOL or not math.isclose(result.length,edge.length,rel_tol=1.e-8,abs_tol=_TOL):
        raise ValueError('The directed projection did not preserve the source axial segment.')
    return result


def closest_axial_line_on_extrusion(edge,face):
    """Use native rational transverse spans to minimize the whole axial line.

    Translation along the extrusion direction leaves the perpendicular
    distance problem unchanged. A globally nearest generator station with
    a unique native transverse point thus gives the entire exact projected
    line, provided both endpoints lie in the finite native trim.
    """
    if not isinstance(edge,cad.Edge) or edge.geom_type!=cad.GeomType.LINE or not edge.is_valid:
        raise ValueError('Choose a straight source parallel to the native extrusion axis.')
    if not isinstance(face,cad.Face) or face.geom_type!=cad.GeomType.EXTRUSION:
        raise ValueError('Choose a certified native spline extrusion face.')
    try:
        support=_support(SurfaceBody(face),generated=True)
        surface=BRep_Tool.Surface_s(face.wrapped)
        while isinstance(surface,Geom_RectangularTrimmedSurface):
            surface=surface.BasisSurface()
        if not isinstance(surface,Geom_SurfaceOfLinearExtrusion):
            raise ValueError('The selected face does not have a native extrusion generator.')
        return _closest(edge,surface,support.trim)
    except Standard_Failure as error:
        raise ValueError('Could not establish a native closest axial line.') from error


def _closest(edge,surface,trim):
    from UI.model.parallel_sweep_native import BezierSpan
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    from OCP.GeomAPI import GeomAPI_ProjectPointOnCurve
    from UI.model.curve_spans import native_curve

    u0,u1,v0,v1=trim
    axis=cad.Vector(surface.Direction().Coord()).normalized()
    p,q=edge.position_at(0.),edge.position_at(1.)
    delta=q-p
    if delta.length<=_TOL or delta.normalized().cross(axis).length>1.e-8:
        raise ValueError('The source edge must be parallel to the native extrusion axis.')

    def transverse(point):
        offset=point-p
        return offset-axis*offset.dot(axis)

    basis=surface.BasisCurve()
    spans=_generator_spans(surface,((u0,u1),(v0,v1)),0)
    a,b=cad.Vector(basis.Value(u0).Coord()),cad.Vector(basis.Value(u1).Coord())
    chord=transverse(b)-transverse(a)
    if chord.length<=_TOL:
        raise ValueError('The complete native generator is not certified injective.')
    normal=chord.normalized()
    certify_monotone_projection(spans,a,normal)
    vertex=cad.Vertex(0.,0.,0.)
    candidates=[]
    for span in spans:
        planar=BezierSpan(tuple(transverse(point) for point in span.poles),span.weights).edge()
        if not planar.is_valid or planar.length<=_TOL:
            raise ValueError('The exact transverse generator span is degenerate.')
        distance=BRepExtrema_DistShapeShape(vertex.wrapped,planar.wrapped)
        if not distance.IsDone() or not distance.NbSolution() or not math.isfinite(distance.Value()):
            raise ValueError('Could not establish the nearest point of every native generator span.')
        nearest=[cad.Vector(distance.PointOnShape2(i).Coord()) for i in range(1,distance.NbSolution()+1)]
        curve,first,last=native_curve(planar)
        extrema=GeomAPI_ProjectPointOnCurve(cad.Vector().to_pnt(),curve,first,last)
        # Compare independent curve extrema including both endpoints against
        # topological minimum distance, retaining every competing minimum.
        witnesses=[cad.Vector(curve.Value(t).Coord()) for t in (first,last)]
        witnesses.extend(cad.Vector(extrema.Point(i).Coord()) for i in range(1,extrema.NbPoints()+1))
        minimum=min(point.length for point in witnesses)
        if abs(minimum-distance.Value())>_TOL:
            raise ValueError('Independent native closest-point witnesses disagree.')
        candidates.extend(point for point in (*nearest,*witnesses) if abs(point.length-minimum)<=_TOL)
    if not candidates:
        raise ValueError('No native transverse closest point was established.')
    best=min(candidates,key=lambda point:point.length)
    if any((point-best).length>5.e-6 and abs(point.length-best.length)<=_TOL for point in candidates):
        raise ValueError('The closest point on the native generator is ambiguous.')
    coordinate=(best-transverse(a)).dot(normal)
    lo,hi=u0,u1
    for _ in range(72):
        mid=(lo+hi)*.5
        position=cad.Vector(basis.Value(mid).Coord())
        if (position-a).dot(normal)<coordinate:
            lo=mid
        else:
            hi=mid
    station=(lo+hi)*.5
    start=cad.Vector(basis.Value(station).Coord())
    if (transverse(start)-best).length>2.e-6:
        raise ValueError('Could not match the global closest point to its native generator station.')
    hits=[]
    for endpoint in (p,q):
        height=(endpoint-start).dot(axis)
        if height<v0-_TOL or height>v1+_TOL:
            raise ValueError('The closest axial line exceeds the finite extrusion trim.')
        native=cad.Vector(surface.Value(station,min(v1,max(v0,height))).Coord())
        if not math.isclose((native-endpoint).length,best.length,rel_tol=1.e-8,abs_tol=2.e-6):
            raise ValueError('The native station did not retain the verified minimum distance.')
        hits.append(native)
    result=cad.Edge.make_line(*hits)
    if not result.is_valid or not math.isclose(result.length,edge.length,rel_tol=1.e-8,abs_tol=_TOL):
        raise ValueError('The closest projection did not retain the complete source line.')
    return result
