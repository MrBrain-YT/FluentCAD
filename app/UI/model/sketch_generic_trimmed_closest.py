"""Numerical nearest points on a finite native face, independent of trim family.

The generic operation compares the kernel's distance to the complete BREP
face with separately evaluated support extrema and original boundary
curves. It is a tolerance-controlled kernel result, not a proof of
global analytic uniqueness for arbitrary spline surfaces. Ambiguity,
inconsistent witnesses and unsupported native complexity refuse instead
of allowing an arbitrary nearest branch.
"""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.Extrema import Extrema_ExtAlgo_Grad, Extrema_ExtAlgo_Tree
from OCP.GeomAPI import GeomAPI_ProjectPointOnCurve, GeomAPI_ProjectPointOnSurf
from OCP.gp import gp_Pnt2d
from OCP.TopAbs import TopAbs_IN, TopAbs_ON
from OCP.Standard import Standard_Failure

from UI.model.curve_spans import native_curve

_DOMAIN = 'Choose a finite, valid native face within the generic closest-point limits.'
_UNCERTAIN = 'The native nearest-point witnesses disagree or did not converge.'
_AMBIGUOUS = 'The original trimmed face has distinct competing nearest points.'
_WITNESS = 3.e-6
_TIE = 2.e-7
_MAX_EXTENT = 100_000.
_MAX_EDGES = 96
_MAX_SOLUTIONS = 256


@dataclass(frozen=True)
class GenericTrimmedFoot:
    point: cad.Vector
    distance: float
    role: str
    owners: tuple = ()


def _distance_solutions(vertex, shape):
    solver = BRepExtrema_DistShapeShape(vertex.wrapped, shape.wrapped, _TIE*.1)
    if (not solver.IsDone() or not 1 <= solver.NbSolution() <= _MAX_SOLUTIONS
            or not math.isfinite(solver.Value()) or solver.Value() < 0.):
        raise ValueError(_UNCERTAIN)
    points = tuple(cad.Vector(solver.PointOnShape2(i).Coord()) for i in range(1,solver.NbSolution()+1))
    if any(not all(map(math.isfinite,p)) or abs((p-vertex.center()).length-solver.Value()) > _WITNESS
           for p in points):
        raise ValueError(_UNCERTAIN)
    return solver.Value(), points


def _native_limits(face):
    if (not isinstance(face,cad.Face) or not face.is_valid or not math.isfinite(face.area)
            or face.area <= _WITNESS**2 or not 1 <= len(face.edges()) <= _MAX_EDGES
            or BRep_Tool.Tolerance_s(face.wrapped) > _WITNESS):
        raise ValueError(_DOMAIN)
    box = face.bounding_box(optimal=True)
    if any(not math.isfinite(value) or abs(value) > _MAX_EXTENT for value in (*box.min,*box.max)):
        raise ValueError(_DOMAIN)
    adaptor = BRepAdaptor_Surface(face.wrapped,True)
    bounds = (adaptor.FirstUParameter(),adaptor.LastUParameter(),adaptor.FirstVParameter(),adaptor.LastVParameter())
    if (not all(math.isfinite(value) and abs(value) <= _MAX_EXTENT for value in bounds)
            or min(bounds[1]-bounds[0],bounds[3]-bounds[2]) <= 1.e-10):
        raise ValueError(_DOMAIN)
    # A finite complexity budget is necessary for interactive native
    # minimization. This does not require the face to use a rectangular trim.
    if face.geom_type in (cad.GeomType.BEZIER,cad.GeomType.BSPLINE):
        surface=adaptor.Bezier() if face.geom_type==cad.GeomType.BEZIER else adaptor.BSpline()
        if surface.NbUPoles()*surface.NbVPoles() > 1024 or max(surface.UDegree(),surface.VDegree()) > 12:
            raise ValueError(_DOMAIN)
        for u in range(1,surface.NbUPoles()+1):
            for v in range(1,surface.NbVPoles()+1):
                if (not all(math.isfinite(x) and abs(x)<=_MAX_EXTENT for x in surface.Pole(u,v).Coord())
                        or not 1.e-6<=surface.Weight(u,v)<=1.e6):
                    raise ValueError(_DOMAIN)
    edges=tuple(face.edges())
    for edge in edges:
        if BRep_Tool.Tolerance_s(edge.wrapped) > 5.e-6:
            raise ValueError(_DOMAIN)
        if BRep_Tool.Degenerated_s(edge.wrapped):
            continue
        if not edge.is_valid or not math.isfinite(edge.length) or edge.length <= 1.e-8:
            raise ValueError(_DOMAIN)
        if edge.geom_type in (cad.GeomType.BEZIER,cad.GeomType.BSPLINE):
            curve,_,_=native_curve(edge)
            if curve.NbPoles()>160 or curve.Degree()>12:
                raise ValueError(_DOMAIN)
    return bounds, edges


def _boundaries(source, vertex, edges):
    candidates = []
    for edge in edges:
        if BRep_Tool.Degenerated_s(edge.wrapped):
            candidates.extend(cad.Vector(item.center()) for item in edge.vertices())
            continue
        curve, low, high = native_curve(edge)
        endpoint = [cad.Vector(curve.Value(t).Coord()) for t in (low, high)]
        if not all(map(math.isfinite,(low,high))) or high-low <= 1.e-12:
            raise ValueError(_DOMAIN)
        projection = GeomAPI_ProjectPointOnCurve(source.to_pnt(),curve,low,high)
        candidates_on_edge=endpoint + [cad.Vector(projection.Point(i).Coord()) for i in range(1,projection.NbPoints()+1)]
        # A circular boundary may have a continuum of equally near
        # points for a query on its axis. A single kernel foot is not enough.
        if edge.geom_type == cad.GeomType.CIRCLE:
            native=BRepAdaptor_Curve(edge.wrapped).Circle()
            offset=source-cad.Vector(native.Location().Coord())
            axis=cad.Vector(native.Axis().Direction().Coord())
            if offset.cross(axis).length <= _TIE:
                candidates_on_edge.extend(cad.Vector(curve.Value(low+f*(high-low)).Coord()) for f in (.25,.5,.75))
        distance, witnesses=_distance_solutions(vertex,edge)
        if abs(min((point-source).length for point in candidates_on_edge)-distance) > _WITNESS:
            raise ValueError(_UNCERTAIN)
        candidates.extend(candidates_on_edge)
        candidates.extend(witnesses)
    return candidates


def _surface_extrema(source,face,bounds):
    surface=BRep_Tool.Surface_s(face.wrapped)
    candidates=[]
    # Distinct native search algorithms provide supplementary checks.
    # Neither is a global mathematical certificate on arbitrary splines.
    for algorithm in (Extrema_ExtAlgo_Grad,Extrema_ExtAlgo_Tree):
        projection=GeomAPI_ProjectPointOnSurf(source.to_pnt(),surface,*bounds,1.e-10,algorithm)
        if projection.NbPoints()>_MAX_SOLUTIONS:
            raise ValueError(_DOMAIN)
        for i in range(1,projection.NbPoints()+1):
            u,v=projection.Parameters(i)
            if not all(map(math.isfinite,(u,v))):
                raise ValueError(_UNCERTAIN)
            state=BRepClass_FaceClassifier(face.wrapped,gp_Pnt2d(u,v),1.e-9).State()
            if state not in (TopAbs_IN,TopAbs_ON):
                continue
            point=cad.Vector(projection.Point(i).Coord())
            if (point-cad.Vector(surface.Value(u,v).Coord())).length > _WITNESS:
                raise ValueError(_UNCERTAIN)
            candidates.append(point)
    return candidates


def _reject_axial_continuum(source,face):
    """Do not let a numerical solver invent an azimuth for an axial query.

    A restricted trim could isolate a vertex at this station; the generic
    solver conservatively leaves that case to the existing analytic modes.
    """
    adaptor=BRepAdaptor_Surface(face.wrapped,True)
    kind=face.geom_type
    if kind == cad.GeomType.SPHERE:
        if (source-cad.Vector(adaptor.Sphere().Location().Coord())).length <= _TIE:
            raise ValueError(_AMBIGUOUS)
        return
    if kind == cad.GeomType.CYLINDER:
        axis=adaptor.Cylinder().Axis()
    elif kind == cad.GeomType.CONE:
        axis=adaptor.Cone().Axis()
    elif kind == cad.GeomType.TORUS:
        axis=adaptor.Torus().Axis()
    elif kind == cad.GeomType.REVOLUTION:
        axis=adaptor.AxeOfRevolution()
    else:
        return
    offset=source-cad.Vector(axis.Location().Coord())
    if offset.cross(cad.Vector(axis.Direction().Coord())).length <= _TIE:
        raise ValueError(_AMBIGUOUS)


def _owner(face,edges,point):
    vertex = cad.Vertex(*point)
    # Native periodic face seams and degenerate chart edges are not
    # physical trim boundaries. The single vertex of a closed circle
    # or closed spline boundary is likewise only its parameter seam.
    physical=tuple(edge for edge in edges if not BRep_Tool.IsClosed_s(edge.wrapped,face.wrapped)
                   and not BRep_Tool.Degenerated_s(edge.wrapped))
    corners=tuple(item for item in face.vertices() if (item.center()-point).length <= _WITNESS
                  and any(not edge.is_closed and any(end.is_same(item) for end in edge.vertices())
                          for edge in physical))
    if corners:
        return 'vertex',corners
    owners=tuple(edge for edge in physical if edge.distance_to(vertex) <= _WITNESS)
    return ('edge',owners) if owners else ('surface',())


class _ClosestDomain:
    """One bounded native face, reused only during a single calculation."""

    def __init__(self,face):
        self.face=face
        self.bounds,self.edges=_native_limits(face)

    def closest(self,source):
        if not isinstance(source,cad.Vector) or any(not math.isfinite(value) or abs(value)>_MAX_EXTENT for value in source):
            raise ValueError(_DOMAIN)
        face=self.face
        _reject_axial_continuum(source,face)
        vertex=cad.Vertex(*source)
        distance,kernel=_distance_solutions(vertex,face)
        independent=_boundaries(source,vertex,self.edges)+_surface_extrema(source,face,self.bounds)
        if not independent:
            raise ValueError(_UNCERTAIN)
        nearest=min(independent,key=lambda point:(point-source).length)
        if abs((nearest-source).length-distance)>_WITNESS:
            raise ValueError(_UNCERTAIN)
        if any((point-nearest).length>_WITNESS for point in kernel):
            raise ValueError(_AMBIGUOUS)
        if any(abs((point-source).length-distance)<=_TIE and (point-nearest).length>_WITNESS for point in independent):
            raise ValueError(_AMBIGUOUS)
        if face.distance_to(cad.Vertex(*nearest)) > _WITNESS:
            raise ValueError(_UNCERTAIN)
        role,owners=_owner(face,self.edges,nearest)
        return GenericTrimmedFoot(nearest,(nearest-source).length,role,owners)


def closest_generic_trimmed_point(source, face):
    """Return one reviewed finite nearest point or refuse inconsistent results."""
    try:
        return _ClosestDomain(face).closest(source)
    except Standard_Failure as error:
        raise ValueError(_UNCERTAIN) from error


_APPROXIMATE_ERROR = 'The finite nearest-point path could not be reviewed at the requested approximation tolerance.'
_APPROXIMATE_TRIM = 'The approximate nearest-point path leaves or splits at an original face trim.'
_MAX_FIT_INTERVALS = 64
_MAX_FOOT_QUERIES = 257


@dataclass(frozen=True)
class GenericClosestPath:
    edge: cad.Edge
    tolerance: float
    max_reviewed_error: float
    reviewed_stations: int


def _chart_periods(surface,bounds):
    periods=(surface.UPeriod() if surface.IsUPeriodic() else None,
             surface.VPeriod() if surface.IsVPeriodic() else None)
    if any(period is not None and (not math.isfinite(period) or period<=1.e-9 or high-low>period+1.e-7)
           for period,low,high in zip(periods,bounds[::2],bounds[1::2],strict=True)):
        raise ValueError(_APPROXIMATE_ERROR)
    return periods


def _chart_equivalents(value,low,high,period):
    if period is None:
        return (value,) if low-1.e-8<=value<=high+1.e-8 else ()
    # There is at most one turn in each original finite chart. Include
    # both representations of the exact native seam; neither is a trim
    # exit merely because its numeric coordinate wraps.
    turn=math.floor((low-value)/period)
    return tuple(value+i*period for i in range(turn,turn+3)
                 if low-1.e-8<=value+i*period<=high+1.e-8)


def _chart_material(face,surface,bounds,periods,uv):
    first,second=(_chart_equivalents(value,low,high,period)
                  for value,low,high,period in zip(uv,bounds[::2],bounds[1::2],periods,strict=True))
    point=cad.Vector(surface.Value(*uv).Coord())
    return any(BRepClass_FaceClassifier(face.wrapped,gp_Pnt2d(u,v),1.e-9).State() in (TopAbs_IN,TopAbs_ON)
               and (point-cad.Vector(surface.Value(u,v).Coord())).length<=_WITNESS
               for u in first for v in second)


def _foot_uv(surface,face,bounds,point,periods=(None,None)):
    project=GeomAPI_ProjectPointOnSurf(point.to_pnt(),surface,*bounds,1.e-10)
    solutions=[]
    for i in range(1,project.NbPoints()+1):
        uv=project.Parameters(i)
        if project.Distance(i)<=_WITNESS and _chart_material(face,surface,bounds,periods,uv):
            if (point-cad.Vector(surface.Value(*uv).Coord())).length>_WITNESS:
                raise ValueError(_APPROXIMATE_ERROR)
            solutions.append(uv)
    if not solutions:
        raise ValueError(_APPROXIMATE_ERROR)
    # Distinct chart feet are permitted only when they are exact
    # periodic aliases, never different singular/folded UV stations.
    if any(any(abs(math.remainder(a-b,period) if period is not None else a-b)>1.e-7
               for a,b,period in zip(solutions[0],value,periods,strict=True)) for value in solutions[1:]):
        raise ValueError(_APPROXIMATE_ERROR)
    return solutions[0]


def _lift_chart_path(coordinates,periods):
    lifted=[coordinates[0]]
    for uv in coordinates[1:]:
        station=[]
        for value,prior,period in zip(uv,lifted[-1],periods,strict=True):
            if period is None:
                station.append(value)
                continue
            delta=math.remainder(value-prior,period)
            # At a half-turn two continuous lifts compete. Refinement of
            # the source, not a random choice of chart, is required.
            if abs(abs(delta)-period*.5)<=1.e-7:
                raise ValueError(_APPROXIMATE_ERROR)
            station.append(prior+delta)
        lifted.append(tuple(station))
    if any(period is not None and max(row[i] for row in lifted)-min(row[i] for row in lifted)>period+1.e-7
           for i,period in enumerate(periods)):
        raise ValueError(_APPROXIMATE_ERROR)
    return lifted


def _edge_from_pcurve(surface,curve,lo,hi,*,closed=False):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
    from OCP.BRepLib import BRepLib

    maker=BRepBuilderAPI_MakeEdge(curve,surface,lo,hi)
    if not maker.IsDone() or not BRepLib.BuildCurve3d_s(maker.Edge(),1.e-7,MaxDegree=12,MaxSegment=96):
        raise ValueError(_APPROXIMATE_ERROR)
    edge=cad.Edge(maker.Edge())
    if (not edge.is_valid or bool(edge.is_closed)!=closed or edge.length<=_WITNESS
            or edge.geom_type not in (cad.GeomType.LINE,cad.GeomType.CIRCLE,cad.GeomType.ELLIPSE,cad.GeomType.BEZIER,cad.GeomType.BSPLINE)
            or BRep_Tool.Tolerance_s(edge.wrapped)>_WITNESS):
        raise ValueError(_APPROXIMATE_ERROR)
    return edge


def _pcurve_edge(surface,stations,coordinates,*,closed=False,periodic_fit=False):
    from OCP.Geom2dAPI import Geom2dAPI_Interpolate
    from OCP.TColgp import TColgp_HArray1OfPnt2d
    from OCP.TColStd import TColStd_HArray1OfReal

    # OCC's periodic interpolation takes N distinct ordered points and N+1
    # parameters. The repeated final source foot belongs to the same seam.
    fit_coordinates=coordinates[:-1] if periodic_fit else coordinates
    points=TColgp_HArray1OfPnt2d(1,len(fit_coordinates))
    parameters=TColStd_HArray1OfReal(1,len(stations))
    for index,station in enumerate(stations,1):parameters.SetValue(index,station)
    for index,(u,v) in enumerate(fit_coordinates,1):points.SetValue(index,gp_Pnt2d(u,v))
    fit=Geom2dAPI_Interpolate(points,parameters,periodic_fit,1.e-10)
    fit.Perform()
    if not fit.IsDone():raise ValueError(_APPROXIMATE_ERROR)
    curve=fit.Curve()
    return curve,_edge_from_pcurve(surface,curve,0.,1.,closed=closed)


def _closed_chart_lift(coordinates,periods):
    """Match the terminal UV to the original foot's exact periodic alias."""
    result=list(coordinates);winding=[];end=[]
    for first,last,period in zip(result[0],result[-1],periods,strict=True):
        if period is None:
            if abs(last-first)>1.e-7:raise ValueError(_APPROXIMATE_ERROR)
            winding.append(0);end.append(first);continue
        turns=round((last-first)/period)
        if abs(turns)>1 or abs(last-first-turns*period)>1.e-7:raise ValueError(_APPROXIMATE_ERROR)
        winding.append(turns);end.append(first+turns*period)
    result[-1]=tuple(end)
    return result,not any(winding)


def _verify_closed_reference(edge,curve,surface,face,*,periodic=False):
    """One native closed reference with a checked full trim, never a fake profile."""
    from OCP.BOPAlgo import BOPAlgo_ArgumentAnalyzer

    if not edge.is_closed or len(edge.vertices())!=1:raise ValueError(_APPROXIMATE_ERROR)
    wire=cad.Wire([edge]);check=BOPAlgo_ArgumentAnalyzer()
    check.SetShape1(wire.wrapped);check.SelfInterMode=True;check.StopOnFirstFaulty=True;check.SetRunParallel(False);check.Perform()
    if not wire.is_closed or not wire.is_valid or check.HasFaulty():raise ValueError(_APPROXIMATE_ERROR)
    try:_whole_path_inside(edge,face,allow_seam_split=periodic)
    except ValueError:
        if not periodic:raise
        # A cyclic interval has no unique vertex parameter at its seam.
        # Prove the same exact fitted pcurve in two disjoint open parameter
        # windows; these are verification pieces only, not saved branches.
        halves=tuple(_edge_from_pcurve(surface,curve,a,b) for a,b in ((0.,.5),(.5,1.)))
        if abs(sum(piece.length for piece in halves)-edge.length)>_WITNESS:
            raise ValueError(_APPROXIMATE_TRIM)
        native=BRepAdaptor_Curve(edge.wrapped)
        for piece,(a,b) in zip(halves,((0.,.5),(.5,1.)),strict=True):
            actual=BRepAdaptor_Curve(piece.wrapped)
            if (abs(actual.FirstParameter()-a)>1.e-9 or abs(actual.LastParameter()-b)>1.e-9
                    or any(actual.Value(t).Distance(native.Value(t))>_WITNESS for t in (a,(a+b)*.5,b))):
                raise ValueError(_APPROXIMATE_TRIM)
            _whole_path_inside(piece,face,allow_seam_split=True)


def _whole_path_inside(edge,face,*,allow_seam_split=False):
    """Native common must retain the entire pcurve-backed edge, not just samples."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
    from OCP.TopTools import TopTools_ListOfShape
    args=TopTools_ListOfShape()
    tools=TopTools_ListOfShape()
    args.Append(edge.wrapped)
    tools.Append(face.wrapped)
    common=BRepAlgoAPI_Common()
    common.SetArguments(args)
    common.SetTools(tools)
    common.SetNonDestructive(True)
    common.Build()
    if not common.IsDone() or common.Shape().IsNull():
        raise ValueError(_APPROXIMATE_TRIM)
    result=cad.Compound(common.Shape())
    pieces=result.edges()
    if len(pieces)==1:
        if (not pieces[0].is_valid or abs(pieces[0].length-edge.length)>_WITNESS
                or any(pieces[0].distance_to(cad.Vertex(*edge.position_at(t)))>_WITNESS for t in (0.,1.))
                or any(vertex.distance_to(pieces[0])>_WITNESS for vertex in result.vertices())):
            raise ValueError(_APPROXIMATE_TRIM)
        return
    if not allow_seam_split or not 2<=len(pieces)<=16:
        raise ValueError(_APPROXIMATE_TRIM)
    _verify_periodic_common_coverage(edge,pieces,result.vertices())


def _verify_periodic_common_coverage(edge,pieces,vertices):
    from UI.model.curve_spans import curve_interval

    curve,lo,hi=native_curve(edge)
    if not edge.is_forward or hi-lo<=1.e-12:
        raise ValueError(_APPROXIMATE_TRIM)
    def parameter(point):
        projection=GeomAPI_ProjectPointOnCurve(point.to_pnt(),curve,lo,hi)
        candidates=[(lo,(cad.Vector(curve.Value(lo).Coord())-point).length),
                    (hi,(cad.Vector(curve.Value(hi).Coord())-point).length)]
        candidates.extend((projection.Parameter(i),projection.Distance(i)) for i in range(1,projection.NbPoints()+1))
        nearest,distance=min(candidates,key=lambda item:item[1])
        if distance>_WITNESS or any(abs(station-nearest)>1.e-7*(hi-lo) and error<=_WITNESS
                                    for station,error in candidates):
            raise ValueError(_APPROXIMATE_TRIM)
        return min(1.,max(0.,(nearest-lo)/(hi-lo)))
    windows=[]
    for piece in pieces:
        if not piece.is_valid or piece.is_closed or piece.length<=_WITNESS:
            raise ValueError(_APPROXIMATE_TRIM)
        a,b=sorted(parameter(piece.position_at(t)) for t in (0.,1.))
        if b-a<=1.e-9:
            raise ValueError(_APPROXIMATE_TRIM)
        segment=curve_interval(edge,a,b)
        if (abs(segment.length-piece.length)>_WITNESS or any(
                segment.distance_to(cad.Vertex(*piece.position_at(t)))>_WITNESS for t in (.23,.51,.79))):
            raise ValueError(_APPROXIMATE_TRIM)
        windows.append((a,b))
    # Coverage in the *original* oriented native parameter domain
    # catches genuine gaps and overlaps even when their lengths cancel.
    ordered=sorted(windows)
    allowance=min(1.e-7,_WITNESS/max(edge.length,1.))
    if (ordered[0][0]>allowance or 1.-ordered[-1][1]>allowance
            or any(abs(left[1]-right[0])>allowance for left,right in zip(ordered,ordered[1:]))
            or abs(sum(piece.length for piece in pieces)-edge.length)>_WITNESS
            or any(all(vertex.distance_to(piece)>_WITNESS for piece in pieces) for vertex in vertices)):
        raise ValueError(_APPROXIMATE_TRIM)


def approximate_generic_trimmed_curve(source, face, *, tolerance=.01,allow_periodic=False,allow_closed=False,require_interior=False):
    """Fit verified nearest feet in a finite native chart, with optional periodic lift.

    The pcurve lies on the underlying surface and a native common checks
    the complete trim. Error against the independently queried nearest
    foot is *measured* at adaptive stations; no claim is made about a
    global continuous error bound between those stations. The resulting
    native edge is approximate, not an analytic closest-curve certificate.
    """
    if (type(allow_periodic) is not bool or type(allow_closed) is not bool or type(require_interior) is not bool or type(tolerance) not in (float,int) or not math.isfinite(tolerance) or not .0001<=tolerance<=.05
            or not isinstance(source,cad.Edge) or not source.is_valid or bool(source.is_closed)!=allow_closed
            or not math.isfinite(source.length) or not 1.e-5<source.length<=_MAX_EXTENT
            or source.geom_type not in (cad.GeomType.LINE,cad.GeomType.CIRCLE,cad.GeomType.ELLIPSE,cad.GeomType.BEZIER,cad.GeomType.BSPLINE)):
        raise ValueError(_APPROXIMATE_ERROR)
    try:
        domain=_ClosestDomain(face)
        surface=BRep_Tool.Surface_s(face.wrapped)
        periods=_chart_periods(surface,domain.bounds)
        periodic=any(period is not None for period in periods)
        if periodic and not allow_periodic:
            raise ValueError(_APPROXIMATE_ERROR)
        box=source.bounding_box(optimal=True)
        if any(not math.isfinite(value) or abs(value)>_MAX_EXTENT for value in (*box.min,*box.max)):
            raise ValueError(_APPROXIMATE_ERROR)
        source_curve,lo,hi=native_curve(source)
        if source.geom_type in (cad.GeomType.BEZIER,cad.GeomType.BSPLINE) and (
                source_curve.NbPoles()>160 or source_curve.Degree()>12):
            raise ValueError(_APPROXIMATE_ERROR)
        # A periodic interpolator can fit different endpoint derivatives
        # when fed a reversed cyclic sample sequence. Establish a single
        # canonical native orientation, then reverse its actual pcurve.
        reverse_closed=allow_closed and not source.is_forward
        if not source.is_forward and not reverse_closed:
            lo,hi=hi,lo
        if not all(map(math.isfinite,(lo,hi))) or abs(hi-lo)<=1.e-12:
            raise ValueError(_APPROXIMATE_ERROR)
        cache={}
        def sample(t):
            if t not in cache:
                if len(cache)>=_MAX_FOOT_QUERIES:
                    raise ValueError(_APPROXIMATE_ERROR)
                foot=domain.closest(cad.Vector(source_curve.Value(lo+(hi-lo)*t).Coord()))
                if require_interior and foot.role!='surface':
                    raise ValueError(_APPROXIMATE_TRIM)
                cache[t]=(foot,_foot_uv(surface,face,domain.bounds,foot.point,periods))
            return cache[t]
        intervals=8
        max_error=0.
        while intervals<=_MAX_FIT_INTERVALS:
            stations=tuple(i/intervals for i in range(intervals+1))
            feet=[sample(t) for t in stations]
            if any((a[0].point-b[0].point).length <= _WITNESS for a,b in zip(feet,feet[1:])):
                raise ValueError(_APPROXIMATE_ERROR)
            coordinates=_lift_chart_path([uv for _,uv in feet],periods)
            periodic_fit=False
            if allow_closed:
                if (feet[0][0].point-feet[-1][0].point).length>_WITNESS:
                    raise ValueError(_APPROXIMATE_ERROR)
                if any((feet[i][0].point-feet[j][0].point).length<=_WITNESS
                       for i in range(len(feet)-1) for j in range(i+1,len(feet)-1)):
                    raise ValueError(_APPROXIMATE_ERROR)
                coordinates,periodic_fit=_closed_chart_lift(coordinates,periods)
            curve,edge=_pcurve_edge(surface,stations,coordinates,closed=allow_closed,periodic_fit=periodic_fit)
            adaptor=BRepAdaptor_Curve(edge.wrapped)
            max_error=0.
            acceptable=True
            # Query both interpolation points and interstitial validation
            # stations in the original normalized source parameter, not
            # by normalized fitted arc length.
            for index in range(4*intervals+1):
                t=index/(4*intervals)
                foot,_=sample(t)
                uv=curve.Value(t)
                inside=_chart_material(face,surface,domain.bounds,periods,(uv.X(),uv.Y()))
                point=cad.Vector(surface.Value(uv.X(),uv.Y()).Coord())
                native_point=cad.Vector(adaptor.Value(t).Coord())
                error=(point-foot.point).length
                max_error=max(max_error,error)
                if not inside or error>tolerance or (point-native_point).length>_WITNESS:
                    acceptable=False
                    break
            if acceptable:
                if allow_closed:
                    _verify_closed_reference(edge,curve,surface,face,periodic=periodic)
                    if reverse_closed:
                        reversed_curve=curve.Copy();reversed_curve.Reverse()
                        reversed_edge=_edge_from_pcurve(surface,reversed_curve,0.,1.,closed=True)
                        reversed_adaptor=BRepAdaptor_Curve(reversed_edge.wrapped)
                        if (abs(reversed_curve.FirstParameter())>1.e-9 or abs(reversed_curve.LastParameter()-1.)>1.e-9
                                or any(reversed_adaptor.Value(i/(4*intervals)).Distance(
                                    adaptor.Value(1.-i/(4*intervals)))>_WITNESS for i in range(4*intervals+1))):
                            raise ValueError(_APPROXIMATE_ERROR)
                        _verify_closed_reference(reversed_edge,reversed_curve,surface,face,periodic=periodic)
                        edge=reversed_edge
                else:_whole_path_inside(edge,face,allow_seam_split=periodic)
                return GenericClosestPath(edge,float(tolerance),max_error,4*intervals+1)
            intervals*=2
        raise ValueError(_APPROXIMATE_ERROR)
    except Standard_Failure as error:
        raise ValueError(_APPROXIMATE_ERROR) from error


GENERIC_APPROXIMATE_CURVE_CLOSEST='closest_generic_approximate_curve'
GENERIC_APPROXIMATE_CURVE_ARCHIVE=889
GENERIC_APPROXIMATE_CLOSED_SOURCE='approximate_closed_source'
GENERIC_APPROXIMATE_CLOSED_ARCHIVE=904
GENERIC_APPROXIMATE_TOLERANCE='approximate_closest_tolerance_mm'
GENERIC_APPROXIMATE_SUFFIX=':approximate-curve'
GENERIC_APPROXIMATE_LOST='Restore the original named source and finite face for the approximate closest curve.'
GENERIC_APPROXIMATE_REFERENCE_ONLY='The approximate closest curve is a linked reference, not exact profile or Pipe geometry.'


def is_generic_approximate_curve_name(name):
    return isinstance(name,str) and name.endswith(GENERIC_APPROXIMATE_SUFFIX) and len(name)>len(GENERIC_APPROXIMATE_SUFFIX)


def valid_generic_approximate_tolerance(value):
    return type(value) in (int,float) and math.isfinite(value) and .0001<=value<=.05


def approximate_reference_names(link):
    """Stable names of the reviewed approximation, including owner runs."""
    from UI.model.sketch_generic_closest_runs import GENERIC_APPROXIMATE_TRIM_RUNS
    if GENERIC_APPROXIMATE_TRIM_RUNS in link:
        names=[]
        for index,run in enumerate(link[GENERIC_APPROXIMATE_TRIM_RUNS],1):
            if run['role']=='vertex':continue
            prefix=f"{link['id']}:run:{index}"
            if run.get('pieces',1)==1:names.append(prefix+GENERIC_APPROXIMATE_SUFFIX)
            else:names.extend(f"{prefix}:piece:{part}"+GENERIC_APPROXIMATE_SUFFIX for part in range(1,run['pieces']+1))
        return tuple(names)
    return (link['id']+GENERIC_APPROXIMATE_SUFFIX,)


def verify_generic_approximate_cache(link,geometry):
    """A lost approximate reference cannot be renamed as an exact edge."""
    from UI.model.sketch_generic_closest_runs import GENERIC_APPROXIMATE_TRIM_RUNS,validate_trim_runs,verify_run_wire

    if (not geometry.spatial or geometry.points or geometry.endpoint_anchors
            or tuple(name for name,edge in geometry.edges)!=approximate_reference_names(link)
            or any(not edge.is_valid or edge.geom_type not in (
                   cad.GeomType.LINE,cad.GeomType.CIRCLE,cad.GeomType.ELLIPSE,cad.GeomType.BEZIER,cad.GeomType.BSPLINE)
                   for _,edge in geometry.edges)):
        raise ValueError('Invalid saved approximate closest curve.')
    closed=link.get(GENERIC_APPROXIMATE_CLOSED_SOURCE) is True
    if GENERIC_APPROXIMATE_TRIM_RUNS in link:
        validate_trim_runs(link[GENERIC_APPROXIMATE_TRIM_RUNS])
        verify_run_wire(tuple(edge for _,edge in geometry.edges),closed)
    elif bool(geometry.edges[0][1].is_closed)!=closed:
        raise ValueError('Invalid saved approximate closest curve.')


GENERIC_NUMERICAL_NAMED_POINT_CLOSEST='closest_generic_numerical_named_point'
GENERIC_NUMERICAL_DATUM_POINT_CLOSEST='closest_generic_numerical_datum_point'
GENERIC_NUMERICAL_VERTEX_CLOSEST='closest_generic_numerical_solid_vertex'
GENERIC_NUMERICAL_POINT_MODES=(GENERIC_NUMERICAL_NAMED_POINT_CLOSEST,
                               GENERIC_NUMERICAL_DATUM_POINT_CLOSEST,
                               GENERIC_NUMERICAL_VERTEX_CLOSEST)
GENERIC_NUMERICAL_POINT_ARCHIVE=890
GENERIC_NUMERICAL_POINT_LOST='Restore the original point source and finite face for the numerical closest point.'
GENERIC_NUMERICAL_POINT_REFERENCE_ONLY='The numerical closest point is a linked reference, not a certified exact point.'


def numerical_closest_support_available(face):
    """Filter the picker by bounded native geometry, not by a fixed trim family."""
    try:
        _native_limits(face)
        return True
    except (ValueError,RuntimeError,Standard_Failure):
        return False


GENERIC_INDEPENDENT_TRIM_WITNESS='generic_independent_trim_witness'
GENERIC_INDEPENDENT_TRIM_ARCHIVE=891
GENERIC_INDEPENDENT_TRIM_LOST='Restore the original native boundary topology of the independent projection surface.'


def _canonical_wire_cycle(tokens):
    cycle=tuple(tokens)
    if not cycle:
        raise ValueError(GENERIC_INDEPENDENT_TRIM_LOST)
    # Native explorer start and orientation can change under a rebuild.
    # Preserve connected cyclic adjacency and repeated real seam uses.
    return min(sequence[i:]+sequence[:i] for sequence in (cycle,cycle[::-1]) for i in range(len(sequence)))


def _trim_wire_tokens(wire,face):
    from OCP.BRepAdaptor import BRepAdaptor_Curve2d
    from OCP.BRepTools import BRepTools_WireExplorer
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopExp import TopExp_Explorer

    count=0
    explorer=TopExp_Explorer(wire.wrapped,TopAbs_EDGE)
    while explorer.More():
        count+=1
        explorer.Next()
    if not 1<=count<=192:
        raise ValueError(GENERIC_INDEPENDENT_TRIM_LOST)
    walker=BRepTools_WireExplorer(wire.wrapped,face.wrapped)
    tokens=[]
    while walker.More():
        edge=walker.Current()
        degenerate=BRep_Tool.Degenerated_s(edge)
        seam=BRep_Tool.IsClosed_s(edge,face.wrapped)
        kind='DEGENERATE' if degenerate else BRepAdaptor_Curve(edge).GetType().name
        pcurve=BRepAdaptor_Curve2d(edge,face.wrapped).GetType().name
        tokens.append((kind,pcurve,seam,degenerate))
        walker.Next()
    if len(tokens)!=count:
        raise ValueError(GENERIC_INDEPENDENT_TRIM_LOST)
    return _canonical_wire_cycle(tokens)


def generic_independent_trim_witness(face):
    """Native loop topology of one authored member, not an index or shape hash.

    Same-topology authored geometry edits may legitimately change the
    nearest point. A different loop type, segmentation, opening or seam
    pattern must not silently replace the reviewed independent support.
    """
    _native_limits(face)
    try:
        outer=_trim_wire_tokens(face.outer_wire(),face)
        holes=sorted(_trim_wire_tokens(wire,face) for wire in face.inner_wires())
        result={'outer':[list(item) for item in outer],
                'holes':[[list(item) for item in loop] for loop in holes]}
        validate_generic_independent_trim_witness(result)
        return result
    except Standard_Failure as error:
        raise ValueError(GENERIC_INDEPENDENT_TRIM_LOST) from error


def validate_generic_independent_trim_witness(record):
    from OCP.GeomAbs import GeomAbs_CurveType

    native=set(GeomAbs_CurveType.__members__)
    if (type(record) is not dict or set(record)!={'outer','holes'}
            or type(record['holes']) is not list or len(record['holes'])>96):
        raise ValueError(GENERIC_INDEPENDENT_TRIM_LOST)
    loops=(record['outer'],*record['holes'])
    canonical=[]
    count=0
    for loop in loops:
        if type(loop) is not list or not 1<=len(loop)<=192:
            raise ValueError(GENERIC_INDEPENDENT_TRIM_LOST)
        count+=len(loop)
        if any(type(token) is not list or len(token)!=4 or type(token[0]) is not str
               or type(token[1]) is not str or type(token[2]) is not bool or type(token[3]) is not bool
               or token[1] not in native or (token[0]!='DEGENERATE' if token[3] else token[0] not in native)
               for token in loop):
            raise ValueError(GENERIC_INDEPENDENT_TRIM_LOST)
        cycle=tuple(map(tuple,loop))
        if cycle!=_canonical_wire_cycle(cycle):
            raise ValueError(GENERIC_INDEPENDENT_TRIM_LOST)
        canonical.append(cycle)
    if count>192 or canonical[1:]!=sorted(canonical[1:]):
        raise ValueError(GENERIC_INDEPENDENT_TRIM_LOST)


GENERIC_APPROXIMATE_PERIODIC_CHART='generic_approximate_periodic_chart'
GENERIC_APPROXIMATE_PERIODIC_ARCHIVE=892


def uses_periodic_closest_chart(face):
    surface=BRep_Tool.Surface_s(face.wrapped)
    return bool(surface.IsUPeriodic() or surface.IsVPeriodic())
