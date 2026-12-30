"""One exact, bounded three-chart Form T junction with native split-edge ownership.

The original independent cubic charts stay editable. The long chart has a
true topological split only in the finished copy; its native support and
whole rectangular domain remain unchanged. This is a C0 chart junction, not
an arbitrary smooth T-spline or extraordinary-vertex solver.
"""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRep import BRep_Builder,BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface,BRepAdaptor_Curve,BRepAdaptor_Curve2d
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge,BRepBuilderAPI_MakeWire,BRepBuilderAPI_MakeFace,BRepBuilderAPI_Sewing
from OCP.BRepLib import BRepLib
from OCP.Geom2d import Geom2d_Line
from OCP.GeomAbs import GeomAbs_Line,GeomAbs_BSplineCurve
from OCP.gp import gp_Dir2d,gp_Pnt2d
from OCP.Standard import Standard_Failure
from OCP.TopLoc import TopLoc_Location
from OCP.TopAbs import TopAbs_SHELL
from OCP.TopoDS import TopoDS

from UI.model.form_plane import FORM_PLANE_KIND,build_form_plane,_greville
from UI.model.form_plane_mosaic import _tile_chart,_edge_curve,_common_basis,_GEOMETRY_TOL
from UI.model.form_plane_output import _copy_matches,copy_exact_form_face
from UI.model.form_bridge_quilt import FormQuiltBoundary,FormQuiltRejected,_SEAM_TOL
from UI.model.form_tolerance_findings import FormToleranceFinding,measured_face_tolerance,ordered_tolerance_findings

FORM_T_JUNCTION_KIND='form_plane_t_junction_result'
FORM_T_JUNCTION_ARCHIVE=899
_SIDES=('v-','u+','v+','u-')
_UV_TOL=2.e-8
_REJECT='The exact original Form T junction cannot be certified.'


@dataclass(frozen=True,slots=True)
class TAtom:
    owner: int
    side: str
    lo: float=0.
    hi: float=1.

    def uv(self,t):
        fixed=1. if self.side.endswith('+') else 0.
        return (fixed,t) if self.side.startswith('u') else (t,fixed)


@dataclass(frozen=True,slots=True)
class TReview:
    owners: tuple
    direction: str
    split: float
    faces: tuple
    axes: tuple
    groups: tuple


def t_junction_ids(args):
    if (type(args) is not dict or set(args)!={'owners','direction'} or args['direction'] not in _SIDES
            or not isinstance(ids:=args['owners'],list) or len(ids)!=3
            or any(not isinstance(key,str) or not key or len(key)>128 for key in ids) or len(set(ids))!=3):
        raise ValueError('Choose an original long Form chart and two distinct short charts in physical order.')
    return tuple(ids)


def _near(a,b,epsilon=_GEOMETRY_TOL):return abs(a-b)<=epsilon


def _match_pair(a,b):return all(_near(x,y) for x,y in zip(a,b,strict=True))


def _layout(rectangles,direction):
    axis=0 if direction[0]=='u' else 1;cross=1-axis
    long,low,high=rectangles
    positive=direction[1]=='+';other=0 if positive else 1
    if (not _near(long[axis][1-other],low[axis][other]) or not _match_pair(low[axis],high[axis])
            or not _near(long[cross][0],low[cross][0]) or not _near(long[cross][1],high[cross][1])
            or not _near(low[cross][1],high[cross][0]) or not long[cross][0]<low[cross][1]<long[cross][1]):
        raise ValueError('The two short Form charts must exactly partition one full original long side.')
    at=(low[cross][1]-long[cross][0])/(long[cross][1]-long[cross][0])
    if not 1.e-4<at<1.-1.e-4:raise ValueError('The original T junction is too close to an end of the long chart.')
    opposite=direction[0]+('-' if positive else '+');cross_axis='v' if axis==0 else 'u'
    shared=((TAtom(0,direction,0.,at),TAtom(1,opposite)),
            (TAtom(0,direction,at,1.),TAtom(2,opposite)),
            (TAtom(1,cross_axis+'+'),TAtom(2,cross_axis+'-')))
    used={(atom.owner,atom.side) for group in shared for atom in group}
    groups=shared+tuple((TAtom(i,side),) for i in range(3) for side in _SIDES if (i,side) not in used)
    return at,groups


def _affine_boundary(chart,axes,side):
    """The physical split station must be the exact affine native parameter."""
    knots,poles=_edge_curve(chart,side);axis=0 if side[0]=='u' else 1;across=1-axis
    fixed=axes[axis][1 if side[1]=='+' else 0];lo,hi=axes[across]
    if any(not _near(p[axis],fixed) or not _near(p[across],lo+(hi-lo)*t)
           for p,t in zip(poles,_greville(knots),strict=True)):
        raise ValueError('A Form T junction boundary needs an affine original physical parameter.')


def _native_spline(face):
    adaptor=BRepAdaptor_Surface(face.wrapped,True)
    if (not face.is_valid or face.geom_type!=cad.GeomType.BSPLINE or face.inner_wires()
            or not all(_near(a,b) for a,b in zip((adaptor.FirstUParameter(),adaptor.LastUParameter(),
                      adaptor.FirstVParameter(),adaptor.LastVParameter()),(0.,1.,0.,1.),strict=True))):
        raise ValueError(_REJECT)
    return adaptor.BSpline()


def _side_curve(surface,side):
    at=1. if side.endswith('+') else 0.
    return surface.UIso(at) if side.startswith('u') else surface.VIso(at)


def _curve_basis(curve,lo,hi):
    """Exact B-spline subinterval under its normalized affine parameter."""
    if (not all(map(math.isfinite,(lo,hi))) or hi-lo<=1.e-10 or curve.Degree()!=3 or curve.IsPeriodic()):
        raise ValueError(_REJECT)
    part=curve.Copy();part.Segment(lo,hi,1.e-12)
    knots=tuple(round((part.Knot(i)-lo)/(hi-lo),12) for i in range(1,part.NbKnots()+1) for _ in range(part.Multiplicity(i)))
    if (knots[0]!=0. or knots[-1]!=1. or len(knots)!=part.NbPoles()+4
            or any(not math.isfinite(part.Weight(i)) or abs(part.Weight(i)-1.)>1.e-12 for i in range(1,part.NbPoles()+1))):
        raise ValueError(_REJECT)
    return knots,tuple(tuple(part.Pole(i).Coord()) for i in range(1,part.NbPoles()+1))


def _basis_reverse(basis):
    knots,poles=basis
    return tuple(round(1.-k,12) for k in reversed(knots)),tuple(reversed(poles))


def _same_basis(a,b):return _common_basis(a,b) or _common_basis(a,_basis_reverse(b))


def review_t_sources(args,features,results):
    from UI.model.surface_body import SurfaceBody
    ids=t_junction_ids(args);records={step.id:step for step in features};sources=tuple(records.get(key) for key in ids)
    if any(step is None or step.suppressed or step.kind!=FORM_PLANE_KIND for step in sources):
        raise ValueError('Restore all three original editable Form T junction charts.')
    support_id=sources[0].input_id;support=results.get(support_id)
    if (any(step.input_id!=support_id for step in sources) or support_id is not None and not isinstance(support,cad.Plane)):
        raise ValueError('All three Form T junction charts need the same original support plane.')
    faces,rectangles=[],[]
    for step in sources:
        body=results.get(step.id)
        if type(body) is not SurfaceBody or body.operation!=FORM_PLANE_KIND:raise ValueError(_REJECT)
        chart,axes=_tile_chart(step)
        if not _copy_matches(build_form_plane(step.parameters,support).face,body.face):raise ValueError(_REJECT)
        for side in _SIDES:_affine_boundary(chart,axes,side)
        faces.append(body.face);rectangles.append(axes)
    split,groups=_layout(rectangles,args['direction']);native=tuple(_native_spline(face) for face in faces)
    for group in groups[:3]:
        x,y=group;first=_curve_basis(_side_curve(native[x.owner],x.side),x.lo,x.hi);second=_curve_basis(_side_curve(native[y.owner],y.side),y.lo,y.hi)
        if not _common_basis(first,second):
            raise FormQuiltRejected('t-junction-seam','The two exact original Form T junction seam segments do not match.',
                                    boundaries=tuple(FormQuiltBoundary(ids[a.owner],a.side) for a in group))
    return TReview(ids,args['direction'],split,tuple(faces),tuple(rectangles),groups)


def _split_long_face(review):
    """Build the exact 5-edge UV rectangle on an independent native spline copy."""
    original=review.faces[0];surface=_native_spline(original);builder=BRep_Builder();wire=BRepBuilderAPI_MakeWire()
    for side in _SIDES:
        intervals=[(0.,review.split),(review.split,1.)] if side==review.direction else [(0.,1.)]
        if side in ('v+','u-'):intervals.reverse()
        for lo,hi in intervals:
            u_side=side.startswith('u');fixed=1. if side.endswith('+') else 0.
            curve=_side_curve(surface,side)
            line=Geom2d_Line(gp_Pnt2d(fixed,0.) if u_side else gp_Pnt2d(0.,fixed),gp_Dir2d(0.,1.) if u_side else gp_Dir2d(1.,0.))
            maker=BRepBuilderAPI_MakeEdge(curve,lo,hi)
            if not maker.IsDone():raise ValueError(_REJECT)
            edge=maker.Edge();builder.UpdateEdge(edge,line,surface,TopLoc_Location(),1.e-7)
            builder.Range(edge,surface,TopLoc_Location(),lo,hi);BRepLib.SameParameter_s(edge,1.e-7,True)
            if side in ('v+','u-'):edge=TopoDS.Edge_s(edge.Reversed())
            wire.Add(edge)
            if not wire.IsDone():raise ValueError(_REJECT)
    maker=BRepBuilderAPI_MakeFace(surface,wire.Wire(),True)
    if not maker.IsDone():raise ValueError(_REJECT)
    face=cad.Face(maker.Face())
    if not face.is_valid or len(face.edges())!=5 or not _same_support(original,face):raise ValueError(_REJECT)
    return face


def _same_support(original,actual):
    a,b=_native_spline(original),_native_spline(actual)
    if original.wrapped.Orientation()!=actual.wrapped.Orientation():return False
    for axis in 'UV':
        def signature(spline):
            return (getattr(spline,axis+'Degree')(),getattr(spline,'Nb'+axis+'Poles')(),getattr(spline,'Is'+axis+'Periodic')(),
                    tuple((getattr(spline,axis+'Knot')(i),getattr(spline,axis+'Multiplicity')(i))
                          for i in range(1,getattr(spline,'Nb'+axis+'Knots')()+1)))
        if signature(a)!=signature(b):return False
    return all(a.Pole(i,j).Distance(b.Pole(i,j))<=1.e-10 and a.Weight(i,j)==b.Weight(i,j)
               for i in range(1,a.NbUPoles()+1) for j in range(1,a.NbVPoles()+1))


def _pcurve_atom(edge,face,atom):
    curve=BRepAdaptor_Curve2d(edge.wrapped,face.wrapped);lo,hi=curve.FirstParameter(),curve.LastParameter()
    start,end=tuple(curve.Value(lo).Coord()),tuple(curve.Value(hi).Coord());a,b=atom.uv(atom.lo),atom.uv(atom.hi)
    close=lambda p,q:math.dist(p,q)<=_UV_TOL
    if not (close(start,a) and close(end,b) or close(start,b) and close(end,a)):return False
    if curve.GetType()==GeomAbs_Line:return True
    if curve.GetType()!=GeomAbs_BSplineCurve:return False
    # Sewing can re-express a short side as a non-unit-parameter pcurve.
    # Positive collinear monotone control poles prove its whole UV segment.
    spline=curve.BSpline().Copy();spline.Segment(lo,hi)
    if spline.NbPoles()>256 or any(not math.isfinite(spline.Weight(i)) or spline.Weight(i)<=0. for i in range(1,spline.NbPoles()+1)):return False
    axis=0 if atom.side.startswith('u') else 1;cross=1-axis;fixed=a[axis]
    points=[tuple(spline.Pole(i).Coord()) for i in range(1,spline.NbPoles()+1)]
    if any(abs(p[axis]-fixed)>_UV_TOL or p[cross]<atom.lo-_UV_TOL or p[cross]>atom.hi+_UV_TOL for p in points):return False
    sequence=[p[cross] for p in points]
    return all(b>=a-_UV_TOL for a,b in zip(sequence,sequence[1:])) or all(b<=a+_UV_TOL for a,b in zip(sequence,sequence[1:]))


def _xy(axes,uv):return tuple(lo+(hi-lo)*t for (lo,hi),t in zip(axes,uv,strict=True))


def review_t_shell(shell,review):
    from UI.model.surface_body import SewnSurfaceBody
    faces=tuple(shell.faces())
    if not shell.is_valid or shell.wrapped.Closed() or shell.solids() or len(faces)!=3:raise ValueError(_REJECT)
    matches=tuple(tuple(i for i,face in enumerate(faces) if _same_support(original,face)) for original in review.faces)
    if any(len(group)!=1 for group in matches) or len({group[0] for group in matches})!=3:raise ValueError(_REJECT)
    ordered=tuple(faces[group[0]] for group in matches);surface=tuple(_native_spline(face) for face in ordered)
    if tuple(len(f.edges()) for f in ordered)!=(5,4,4):raise ValueError(_REJECT)
    seen,free,vertices,findings=[],[],[],[]
    def owners(group):return tuple(FormQuiltBoundary(review.owners[a.owner],a.side) for a in group)
    for group in review.groups:
        native=[]
        for atom in group:
            face=ordered[atom.owner];edges=[e for e in face.edges() if _pcurve_atom(e,face,atom)]
            if len(edges)!=1:raise FormQuiltRejected('t-junction-edge',_REJECT,boundaries=owners(group))
            edge=edges[0];curve=BRepAdaptor_Curve(edge.wrapped)
            if curve.GetType()!=GeomAbs_BSplineCurve or not _same_basis(_curve_basis(curve.BSpline(),curve.FirstParameter(),curve.LastParameter()),
                          _curve_basis(_side_curve(surface[atom.owner],atom.side),atom.lo,atom.hi)):
                raise FormQuiltRejected('t-junction-edge',_REJECT,boundaries=owners(group))
            native.append(edge)
            for t in (atom.lo,atom.hi):
                uv=atom.uv(t);expected=cad.Vector(surface[atom.owner].Value(*uv).Coord())
                hit=[v for v in edge.vertices() if (v.center()-expected).length<=_SEAM_TOL]
                if len(hit)!=1:raise ValueError(_REJECT)
                xy=_xy(review.axes[atom.owner],uv);candidates=[entry for entry in vertices if math.dist(xy,entry[0])<=_GEOMETRY_TOL]
                if len(candidates)>1:raise ValueError(_REJECT)
                if not candidates:vertices.append((xy,hit[0],{atom}));continue
                if not hit[0].is_same(candidates[0][1]):raise ValueError(_REJECT)
                candidates[0][2].add(atom)
        actual=native[0]
        if any(not actual.is_same(other) for other in native[1:]) or any(actual.is_same(e) for e in seen):raise ValueError(_REJECT)
        seen.append(actual)
        measured=BRep_Tool.Tolerance_s(actual.wrapped)
        if not math.isfinite(measured) or measured<0.:raise ValueError(_REJECT)
        if measured>_SEAM_TOL:findings.append(FormToleranceFinding('seam' if len(group)==2 else 'boundary',measured,_SEAM_TOL,boundaries=owners(group)))
        if len(group)==1:free.append(actual)
    if len(seen)!=10 or len(free)!=7 or len(shell.edges())!=10 or any(sum(e.is_same(other) for other in seen)!=1 for e in shell.edges()):raise ValueError(_REJECT)
    if len(vertices)!=8 or len(shell.vertices())!=8 or any(sum(v.is_same(entry[1]) for entry in vertices)!=1 for v in shell.vertices()):raise ValueError(_REJECT)
    if sum(len({atom.owner for atom in entry[2]})==3 for entry in vertices)!=1:raise ValueError(_REJECT)
    for _,vertex,atoms in vertices:
        measured=BRep_Tool.Tolerance_s(vertex.wrapped)
        if not math.isfinite(measured) or measured<0.:raise ValueError(_REJECT)
        if measured>_SEAM_TOL:
            boundaries=tuple(dict.fromkeys(owners(sorted(atoms,key=lambda a:(a.owner,a.side,a.lo)))))
            findings.append(FormToleranceFinding('corner',measured,_SEAM_TOL,boundaries=boundaries,point=tuple(vertex.center())))
    for owner,face in zip(review.owners,ordered,strict=True):
        if finding:=measured_face_tolerance(face,owner,_SEAM_TOL):findings.append(finding)
    return SewnSurfaceBody(shell,tuple(free),ordered,review.owners,operation=FORM_T_JUNCTION_KIND),ordered_tolerance_findings(findings)


def build_form_t_junction(args,features,results):
    try:
        review=review_t_sources(args,features,results)
        copies=(_split_long_face(review),*(copy_exact_form_face(face,copy_error=_REJECT,match_error=_REJECT) for face in review.faces[1:]))
        sewing=BRepBuilderAPI_Sewing(_SEAM_TOL,True,True,False,False);sewing.SetLocalTolerancesMode(False)
        for face in copies:sewing.Add(face.wrapped)
        sewing.Perform();result=sewing.SewedShape()
        if (result.IsNull() or result.ShapeType()!=TopAbs_SHELL or result.Closed() or sewing.NbMultipleEdges() or sewing.NbDeletedFaces()
                or sewing.NbContigousEdges()!=3 or sewing.NbFreeEdges()!=7):raise ValueError(_REJECT)
        body,findings=review_t_shell(cad.Shell(TopoDS.Shell_s(result)),review)
        if findings:raise FormQuiltRejected('t-junction-tolerance',_REJECT,findings=findings)
        return body
    except Standard_Failure as error:raise ValueError(_REJECT) from error


def review_saved_t_junction(step,features,results):
    from UI.model.surface_body import SewnSurfaceBody
    review=review_t_sources(step.parameters,features,results);actual=results.get(step.id)
    if (type(actual) is not SewnSurfaceBody or actual.operation!=FORM_T_JUNCTION_KIND or actual.source_ids!=review.owners
            or not isinstance(actual.shell,cad.Shell) or step.suppressed):raise ValueError(_REJECT)
    body,findings=review_t_shell(actual.shell,review)
    if (len(actual.source_faces)!=len(body.source_faces) or any(not a.is_same(b) for a,b in zip(actual.source_faces,body.source_faces,strict=True))
            or len(actual.free_edges)!=len(body.free_edges) or any(sum(e.is_same(other) for other in actual.free_edges)!=1 for e in body.free_edges)):
        raise ValueError(_REJECT)
    for original,copied in zip(review.faces,body.source_faces,strict=True):
        if (original.wrapped.IsPartner(copied.wrapped) or BRep_Tool.Surface_s(original.wrapped)==BRep_Tool.Surface_s(copied.wrapped)
                or any(a.wrapped.IsPartner(b.wrapped) for a in original.edges() for b in copied.edges())
                or any(a.wrapped.IsPartner(b.wrapped) for a in original.vertices() for b in copied.vertices())):raise ValueError(_REJECT)
    return body,findings


def t_finding_path(body,finding):
    """Display-only path of the actual measured native atomic edge, never its longer donor side."""
    if body.operation!=FORM_T_JUNCTION_KIND or finding.kind not in ('seam','boundary'):
        return ()
    faces=dict(zip(body.source_ids,body.source_faces,strict=True));boundaries=finding.boundaries
    if finding.kind=='seam' and len(boundaries)==2:
        first,second=(faces.get(side.feature_id) for side in boundaries)
        candidates=tuple(edge for edge in first.edges() if any(edge.is_same(other) for other in second.edges()))
    elif finding.kind=='boundary' and len(boundaries)==1:
        side=boundaries[0];face=faces[side.feature_id]
        candidates=tuple(edge for edge in face.edges() if any(edge.is_same(other) for other in body.free_edges)
                         and _pcurve_atom(edge,face,TAtom(0,side.side)))
    else:
        return ()
    if len(candidates)!=1:
        return ()
    return tuple(tuple(candidates[0].position_at(i/32.)) for i in range(33))
