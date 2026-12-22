"""Whole-curve proof of interior native isoparametric guide paths.

A nearest point only proposes a U or V constant. Acceptance requires a
native common-edge result covering the complete authored path, inside one
continuous exact iso interval bounded by every trim wire, including holes
and periodic seams. The support and authored path are never modified.
"""
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.GeomAPI import GeomAPI_ProjectPointOnSurf
from OCP.Precision import Precision
from OCP.Standard import Standard_Failure

from UI.model.spline_isocurve_trim import _IsoLine,_make_segment,_periodic_intervals,_trim_curves

INTERIOR_GUIDE='sweep_certified_interior_guide'
INTERIOR_GUIDE_ARCHIVE=380
_WORLD_TOL=2.e-7
_SUPPORTED=(cad.GeomType.CYLINDER,cad.GeomType.CONE,cad.GeomType.BEZIER,cad.GeomType.BSPLINE,
            cad.GeomType.EXTRUSION,cad.GeomType.REVOLUTION,cad.GeomType.SPHERE,cad.GeomType.TORUS)


def interior_guide_archive_used(manifest):
    from UI.model.snapshot import _feature_records
    from UI.model.sweep_guide_certificate import CERTIFIED_GUIDE_SURFACE,exact_guide_ref

    used=False
    for args in _feature_records(manifest,'sweep'):
        if INTERIOR_GUIDE in args:
            if args[INTERIOR_GUIDE] is not True or args.get(CERTIFIED_GUIDE_SURFACE) is not True:
                raise ValueError('Invalid exact interior guide setting.')
            exact_guide_ref(args.get('guide_surface'))
            used=True
    return used


def _surface_review(face):
    from UI.model.sketch_surface_intersections import _check_face

    if not isinstance(face,cad.Face) or face.geom_type not in _SUPPORTED:
        raise ValueError('Choose a supported regular native interior guide face.')
    _check_face(face)
    adaptor=BRepAdaptor_Surface(face.wrapped,True)
    bounds=((adaptor.FirstUParameter(),adaptor.LastUParameter()),
            (adaptor.FirstVParameter(),adaptor.LastVParameter()))
    if any(not all(math.isfinite(value) for value in pair) or pair[1]-pair[0]<=1.e-9 for pair in bounds):
        raise ValueError('Choose a finite native interior guide face.')
    if face.geom_type==cad.GeomType.CONE:
        cone=adaptor.Cone()
        if min(cone.RefRadius()+v*math.sin(cone.SemiAngle()) for v in bounds[1])<=_WORLD_TOL:
            raise ValueError('Interior guide verification cannot include a singular cone apex.')
    if face.geom_type==cad.GeomType.SPHERE:
        radius=adaptor.Sphere().Radius()
        if (radius<=_WORLD_TOL or bounds[1][0]<=-math.pi/2. or bounds[1][1]>=math.pi/2.
                or min(radius*math.cos(v) for v in bounds[1])<=_WORLD_TOL):
            raise ValueError('Interior guide verification cannot include a singular sphere pole.')
    if face.geom_type==cad.GeomType.TORUS:
        torus=adaptor.Torus()
        if torus.MinorRadius()<=_WORLD_TOL or torus.MajorRadius()-torus.MinorRadius()<=_WORLD_TOL:
            raise ValueError('Interior guide verification requires a regular ring torus.')
    surface=BRep_Tool.Surface_s(face.wrapped)
    periods=(surface.UPeriod() if surface.IsUPeriodic() else None,
             surface.VPeriod() if surface.IsVPeriodic() else None)
    if any(period is not None and bounds[i][1]-bounds[i][0]>period+1.e-7 for i,period in enumerate(periods)):
        raise ValueError('The guide spans more than one native parameter period.')
    analytic=face.geom_type not in (cad.GeomType.BEZIER,cad.GeomType.BSPLINE)
    trims=_trim_curves(face,analytic=analytic,periodic=any(periods))
    return adaptor,surface,bounds,periods,trims


def _candidate_station(edge,surface,bounds,periods):
    point=edge.position_at(.43)
    projected=GeomAPI_ProjectPointOnSurf(point.to_pnt(),surface,*bounds[0],*bounds[1],1.e-9)
    if not projected.IsDone() or not projected.NbPoints() or projected.LowerDistance()>_WORLD_TOL:
        raise ValueError('The source curve is not on the native guide support.')
    best=projected.LowerDistanceParameters()
    for i in range(1,projected.NbPoints()+1):
        if projected.Distance(i)>_WORLD_TOL:
            continue
        alternate=projected.Parameters(i)
        for a,b,period in zip(best,alternate,periods,strict=True):
            distance=abs(a-b)
            if period is not None:
                distance=abs(math.remainder(a-b,period))
            if distance>2.e-6:
                raise ValueError('The source curve has ambiguous native guide surface parameters.')
    return best


def _same_finite_path(edge,iso):
    first=BRepBuilderAPI_Copy(edge.wrapped,True,False)
    second=BRepBuilderAPI_Copy(iso.wrapped,True,False)
    if not first.IsDone() or not second.IsDone():
        raise ValueError('Could not isolate the native interior guide path.')
    common=BRepAlgoAPI_Common(first.Shape(),second.Shape())
    if not common.IsDone() or common.Shape().IsNull():
        return False
    result=cad.Compound(common.Shape())
    pieces=result.edges()
    if len(pieces)!=1:
        return False
    piece=pieces[0]
    if (not piece.is_valid or piece.is_closed!=edge.is_closed or
            not math.isclose(piece.length,edge.length,rel_tol=1.e-9,abs_tol=_WORLD_TOL)):
        return False
    start,stop=edge.position_at(0.),edge.position_at(1.)
    a,b=piece.position_at(0.),piece.position_at(1.)
    if min(max((a-start).length,(b-stop).length),max((a-stop).length,(b-start).length))>_WORLD_TOL:
        return False
    return not any(vertex.distance_to(piece)>_WORLD_TOL for vertex in result.vertices())


def certify_interior_guide(path,face):
    from UI.model.sweep_guide_certificate import certify_native_curved_edges

    boundaries=tuple(face.edges()) if isinstance(face,cad.Face) else ()
    if (not 1<=len(path)<=32 or not 1<=len(boundaries)<=96
            or any(not isinstance(edge,cad.Edge) or not edge.is_valid or edge.length<=_WORLD_TOL for edge in path)):
        raise ValueError('Choose a finite native guide with at most 32 path edges.')
    try:
        try:
            certify_native_curved_edges(path,face)
            return
        except ValueError:
            pass
        adaptor,surface,bounds,periods,trims=_surface_review(face)
        for edge in path:
            if any(edge.is_same(boundary) for boundary in boundaries):
                continue
            guess=_candidate_station(edge,surface,bounds,periods)
            matches=0
            uv_resolution=min(adaptor.UResolution(_WORLD_TOL),adaptor.VResolution(_WORLD_TOL))
            tolerance=max(Precision.PConfusion_s(),min(uv_resolution,max(b-a for a,b in bounds)*1.e-8))
            for index in (0,1):
                start,end=bounds[index]
                fixed=guess[index]
                # Exact boundary incidences are handled above. A detached
                # isocurve must have a truly interior fixed parameter.
                if not start+tolerance*4.<fixed<end-tolerance*4.:
                    continue
                low,high=bounds[1-index]
                line=_IsoLine(index,fixed,low,high,tolerance)
                curve=surface.UIso(fixed) if index==0 else surface.VIso(fixed)
                for a,b in _periodic_intervals(face,line,trims,periods[1-index]):
                    iso=_make_segment(adaptor,line,curve,a,b)
                    if _same_finite_path(edge,iso):
                        matches+=1
            if matches!=1:
                raise ValueError('The complete source curve is not one certified interior guide isocurve, or crosses a trim hole.')
    except Standard_Failure as exc:
        raise ValueError('Could not verify the native interior guide curve.') from exc
