"""Finite nearest projection with real original trim-owner transitions.

Fit interior intervals separately. Boundary intervals are exact bounded
pieces of the selected original face's native pcurve, not chords through
removed material. The result is a continuous ordered reference wire; no
piece is promoted to an exact profile, downstream path or detached curve.
"""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve,BRepAdaptor_Curve2d
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.TopAbs import TopAbs_IN,TopAbs_ON
from OCP.gp import gp_Pnt2d
from OCP.BOPAlgo import BOPAlgo_ArgumentAnalyzer
from OCP.GeomAPI import GeomAPI_ProjectPointOnCurve,GeomAPI_ProjectPointOnSurf
from OCP.Standard import Standard_Failure

from UI.model.curve_spans import native_curve
from UI.model.sketch_generic_trimmed_closest import (_ClosestDomain,_WITNESS,_MAX_EXTENT,
    _chart_periods,_foot_uv,_lift_chart_path,_pcurve_edge,_whole_path_inside,_edge_from_pcurve,
    _chart_material,valid_generic_approximate_tolerance,_distance_solutions,_owner,
    _boundaries,_surface_extrema,_reject_axial_continuum,_AMBIGUOUS,_TIE)

GENERIC_APPROXIMATE_TRIM_RUNS='approximate_trim_owner_runs'
GENERIC_APPROXIMATE_TRIM_RUNS_ARCHIVE=905
TRIM_RUN_LOST='Restore the original ordered nearest-projection trim owners.'
TRIM_RUN_ERROR='The nearest projection crosses an unreviewed face trim or an ambiguous closest boundary.'
_MAX_QUERIES=1025
_MAX_RUNS=16
_SOURCE_EPS=1.e-9


@dataclass(frozen=True,slots=True)
class GenericClosestRuns:
    edges: tuple
    recipe: tuple
    tolerance: float
    max_reviewed_error: float
    reviewed_stations: int


def _physical_edges(face):
    return tuple(edge for edge in face.edges()
                 if not BRep_Tool.IsClosed_s(edge.wrapped,face.wrapped) and not BRep_Tool.Degenerated_s(edge.wrapped))


def _signature(face,edge,bounds):
    """Rigid-pose-independent, unique actual UV trim descriptor on pinned face."""
    adaptor=BRepAdaptor_Curve2d(edge.wrapped,face.wrapped)
    lo,hi=adaptor.FirstParameter(),adaptor.LastParameter()
    if not math.isfinite(lo) or not math.isfinite(hi) or hi-lo<=1.e-12:raise ValueError(TRIM_RUN_ERROR)
    u0,u1,v0,v1=bounds
    points=[]
    for i in range(9):
        a,b=adaptor.Value(lo+(hi-lo)*i/8.).Coord()
        points.append((round((a-u0)/(u1-u0),9),round((b-v0)/(v1-v0),9)))
    canonical=min(tuple(points),tuple(reversed(points)))
    return (edge.geom_type.name,adaptor.GetType().name,bool(edge.is_closed),canonical)


def _owner_signatures(face,bounds):
    physical=_physical_edges(face)
    return [(edge,_signature(face,edge,bounds)) for edge in physical]


def _signature_json(value):
    kind,pcurve,closed,points=value
    return {'kind':kind,'pcurve':pcurve,'closed':closed,'uv':[list(point) for point in points]}


def _valid_uv(point):
    return (type(point) is list and len(point)==2 and all(type(value) in (int,float)
            and math.isfinite(value) and abs(value)<=100000. for value in point))


def _valid_owner(owner):
    from OCP.GeomAbs import GeomAbs_CurveType
    return (type(owner) is dict and set(owner)=={'kind','pcurve','closed','uv'}
            and type(owner['kind']) is str and owner['kind'] in cad.GeomType.__members__
            and type(owner['pcurve']) is str and owner['pcurve'] in GeomAbs_CurveType.__members__
            and type(owner['closed']) is bool and type(owner['uv']) is list and len(owner['uv'])==9
            and all(_valid_uv(point) for point in owner['uv']))


def _vertex_label(label):
    return type(label) is tuple and len(label)==2 and label[0]=='vertex'


def validate_trim_runs(recipe):
    if type(recipe) is not list or not 1<=len(recipe)<=_MAX_RUNS:raise ValueError(TRIM_RUN_LOST)
    for record in recipe:
        if type(record) is not dict or record.get('role') not in ('surface','edge','vertex'):raise ValueError(TRIM_RUN_LOST)
        if record['role']=='surface':
            if set(record)!={'role'}:raise ValueError(TRIM_RUN_LOST)
        elif record['role']=='vertex':
            owner=record.get('owner')
            if (set(record)!={'role','owner'} or type(owner) is not dict or set(owner)!={'uv','incident'}
                    or not _valid_uv(owner['uv']) or type(owner['incident']) is not list
                    or not 2<=len(owner['incident'])<=16 or not all(_valid_owner(edge) for edge in owner['incident'])
                    or any(edge['closed'] for edge in owner['incident'])
                    or any(a==b for i,a in enumerate(owner['incident']) for b in owner['incident'][i+1:])):
                raise ValueError(TRIM_RUN_LOST)
        else:
            if (set(record) not in ({'role','owner','direction'},{'role','owner','direction','pieces'})
                    or type(record['direction']) is not int or record['direction'] not in (-1,1)
                    or not _valid_owner(record['owner'])):
                raise ValueError(TRIM_RUN_LOST)
            if 'pieces' in record and (type(record['pieces']) is not int or record['pieces']!=2 or not record['owner']['closed']):
                raise ValueError(TRIM_RUN_LOST)
    if not any(item['role'] in ('edge','vertex') for item in recipe) or not any(item['role']!='vertex' for item in recipe):
        raise ValueError(TRIM_RUN_LOST)
    for a,b in zip(recipe,recipe[1:]):
        if a['role']==b['role']=='vertex':raise ValueError(TRIM_RUN_LOST)
        if a['role']=='vertex' and b['role']=='edge' and b['owner'] not in a['owner']['incident']:raise ValueError(TRIM_RUN_LOST)
        if b['role']=='vertex' and a['role']=='edge' and a['owner'] not in b['owner']['incident']:raise ValueError(TRIM_RUN_LOST)


def _native_parameter(edge,point):
    curve,lo,hi=native_curve(edge)
    solver=GeomAPI_ProjectPointOnCurve(point.to_pnt(),curve,lo,hi)
    candidates=[(lo,(cad.Vector(curve.Value(lo).Coord())-point).length),
                (hi,(cad.Vector(curve.Value(hi).Coord())-point).length)]
    candidates.extend((solver.Parameter(i),solver.Distance(i)) for i in range(1,solver.NbPoints()+1))
    value,error=min(candidates,key=lambda pair:pair[1])
    if error>2.*_WITNESS:raise ValueError(TRIM_RUN_ERROR)
    for other,distance in candidates:
        if distance>2.*_WITNESS or abs(other-value)<=1.e-7*(hi-lo):continue
        if edge.is_closed and abs(abs(other-value)-(hi-lo))<=1.e-7*(hi-lo):continue
        raise ValueError(TRIM_RUN_ERROR)
    return min(hi,max(lo,value)),cad.Vector(curve.Value(value).Coord())


class _RunDomain:
    def __init__(self,source,face,tolerance):
        self.domain=_ClosestDomain(face);self.face=face
        self.surface=BRep_Tool.Surface_s(face.wrapped)
        self.periods=_chart_periods(self.surface,self.domain.bounds)
        self.owners=_owner_signatures(face,self.domain.bounds)
        self.vertices=[]
        for vertex in face.vertices():
            incident=tuple(i for i,(edge,_) in enumerate(self.owners) if not edge.is_closed
                           and any(end.is_same(vertex) for end in edge.vertices()))
            if len(incident)>=2:
                self.vertices.append((vertex,incident))
        self.convex_segments=self._convex_planar_segments()
        self.curve,self.lo,self.hi=native_curve(source)
        if not source.is_forward:self.lo,self.hi=self.hi,self.lo
        self.cache={};self.tolerance=tolerance

    def _vertex_signature(self,index):
        vertex,incident=self.vertices[index]
        point=vertex.center();u,v=_foot_uv(self.surface,self.face,self.domain.bounds,point,self.periods)
        u0,u1,v0,v1=self.domain.bounds
        normalized=[]
        for x,lo,hi,period in zip((u,v),(u0,v0),(u1,v1),self.periods,strict=True):
            if period is not None:
                x=lo+(x-lo)%period
                if abs(x-lo-period)<=1.e-7 or abs(x-lo)<=1.e-7:x=lo
            normalized.append(round((x-lo)/(hi-lo),9))
        return {'uv':normalized,'incident':[_signature_json(sig) for sig in sorted(self.owners[i][1] for i in incident)]}

    def _label(self,role,owners):
        if role=='surface':return None
        if len(owners)!=1:raise ValueError(TRIM_RUN_ERROR)
        if role=='vertex':
            matches=tuple(i for i,(vertex,_) in enumerate(self.vertices) if vertex.is_same(owners[0]))
            if len(matches)!=1:raise ValueError(TRIM_RUN_ERROR)
            # Native identity is never silently replaced by an index alone.
            return ('vertex',matches[0])
        if role!='edge':raise ValueError(TRIM_RUN_ERROR)
        matches=tuple(i for i,(edge,_) in enumerate(self.owners) if edge.is_same(owners[0]))
        if len(matches)!=1:raise ValueError(TRIM_RUN_ERROR)
        label=matches[0];signature=self.owners[label][1]
        if sum(sig==signature for _,sig in self.owners)!=1:raise ValueError(TRIM_RUN_ERROR)
        return label

    def _convex_planar_segments(self):
        # A one-wire linear convex polygon has a unique Euclidean foot.
        # Prove every edge is a supporting half-plane of all native
        # vertices. This avoids numerical near-ties at a real corner.
        if (self.face.geom_type!=cad.GeomType.PLANE or len(self.face.inner_wires())
                or len(self.owners)<3 or len(self.vertices)!=len(self.owners)
                or any(edge.geom_type!=cad.GeomType.LINE or edge.is_closed for edge,_ in self.owners)):
            return ()
        normal=self.face.normal_at();vertices=[vertex.center() for vertex,_ in self.vertices]
        center=sum(vertices,cad.Vector(0,0,0))/len(vertices);segments=[]
        for i,(edge,_) in enumerate(self.owners):
            a,b=edge.position_at(0.),edge.position_at(1.);delta=b-a
            if delta.length<=_WITNESS:return ()
            side=normal.cross(delta).normalized()
            if (center-a).dot(side)<0.:side=-side
            if (center-a).dot(side)<=_WITNESS or any((point-a).dot(side)<-1.e-8 for point in vertices):return ()
            segments.append((i,a,b,delta,side))
        return tuple(segments)

    def _convex_planar_foot(self,source):
        if not self.convex_segments:return None
        origin=self.face.center();normal=self.face.normal_at()
        projected=source-normal*(source-origin).dot(normal)
        if all((projected-a).dot(side)>1.e-10 for _,a,_,_,side in self.convex_segments):
            return None  # ordinary exact interior proof below
        candidates=[]
        for label,a,b,delta,_ in self.convex_segments:
            station=(projected-a).dot(delta)/delta.dot(delta)
            t=min(1.,max(0.,station));point=a+delta*t
            if t==0. or t==1.:
                matches=[i for i,(vertex,inc) in enumerate(self.vertices)
                         if label in inc and (vertex.center()-point).length<1.e-8]
                if len(matches)!=1:raise ValueError(TRIM_RUN_ERROR)
                label=('vertex',matches[0]);point=self.vertices[matches[0]][0].center()
            violation=max(0.,max((projected-point).dot(vertex.center()-point) for vertex,_ in self.vertices))
            candidates.append((violation,(projected-point).length,point,label))
        _,_,foot,label=min(candidates,key=lambda row:row[:2])
        # Convex optimality: (q-foot)·(v-foot) <= 0 at every original
        # vertex proves uniqueness over their entire polygon, including
        # cases where the squared distance to another foot is nearly equal.
        if any((projected-foot).dot(vertex.center()-foot)>1.e-8*max(1.,(projected-foot).length)
               for vertex,_ in self.vertices):raise ValueError(TRIM_RUN_ERROR)
        distance,_=_distance_solutions(cad.Vertex(*source),self.face)
        if abs(distance-(source-foot).length)>_WITNESS or self.face.distance_to(cad.Vertex(*foot))>_WITNESS:
            raise ValueError(TRIM_RUN_ERROR)
        return foot,label

    def _incident(self,vertex,edge):
        return _vertex_label(vertex) and type(edge) is int and edge in self.vertices[vertex[1]][1]

    def _compatible_near(self,a,b):
        return (a is None or b is None or self._incident(a,b) or self._incident(b,a))

    def _planar_interior(self,source):
        # Orthogonal projection lying in the original bounded plane is
        # uniquely nearest by the Pythagorean identity. Near a true trim
        # switch the generic numerical tie threshold alone would incorrectly
        # treat a close but strictly worse boundary point as ambiguous.
        if self.face.geom_type!=cad.GeomType.PLANE:return None
        origin=self.face.center();normal=self.face.normal_at()
        foot=source-normal*(source-origin).dot(normal)
        solver=GeomAPI_ProjectPointOnSurf(foot.to_pnt(),self.surface)
        if solver.NbPoints()!=1:return None
        u,v=solver.Parameters(1)
        state=BRepClass_FaceClassifier(self.face.wrapped,gp_Pnt2d(u,v),1.e-9).State()
        if state not in (TopAbs_IN,TopAbs_ON):return None
        if self.face.distance_to(cad.Vertex(*foot))>_WITNESS:return None
        distance,_=_distance_solutions(cad.Vertex(*source),self.face)
        if abs(distance-(source-foot).length)>_WITNESS:raise ValueError(TRIM_RUN_ERROR)
        if state==TopAbs_IN:return foot,None
        role,owners=_owner(self.face,self.domain.edges,foot)
        return foot,self._label(role,owners)

    def _near_trim_transition(self,source):
        """Review a near but strictly ordered incident trim transition.

        Native distance solvers include numerical near-ties at a genuine
        switch. Permit only surface/trim or original incident edge/vertex
        clusters. Do not relax competing distinct edges, distinct corners,
        axial continua or distant candidates. Require one actually nearer
        cluster with independent candidates and kernel support.
        """
        _reject_axial_continuum(source,self.face)
        vertex=cad.Vertex(*source)
        distance,kernel=_distance_solutions(vertex,self.face)
        candidates=_boundaries(source,vertex,self.domain.edges)+_surface_extrema(source,self.face,self.domain.bounds)
        if not candidates:raise ValueError(TRIM_RUN_ERROR)
        near=[p for p in candidates if abs((p-source).length-distance)<=_TIE]
        clusters={}
        for point in near:
            role,owners=_owner(self.face,self.domain.edges,point)
            label=self._label(role,owners)
            if label in clusters and (clusters[label]-point).length>_WITNESS:
                raise ValueError(TRIM_RUN_ERROR)
            if label not in clusters or (point-source).length<(clusters[label]-source).length:
                clusters[label]=point
        if len(clusters)!=2 or not self._compatible_near(*clusters):raise ValueError(TRIM_RUN_ERROR)
        first,second=sorted(clusters.items(),key=lambda item:(item[1]-source).length)
        separation=(first[1]-second[1]).length
        d1,d2=(first[1]-source).length,(second[1]-source).length
        if (separation>min(.003,max(.002,self.tolerance*.25))
                or d2-d1<=16.*math.ulp(max(d1,d2,1.))
                or abs(d1-distance)>_WITNESS
                or not any((point-first[1]).length<=_WITNESS for point in kernel)
                or any(all((point-other).length>_WITNESS for other in clusters.values()) for point in kernel)):
            raise ValueError(TRIM_RUN_ERROR)
        return first[1],first[0]

    def sample(self,t):
        if t not in self.cache:
            if len(self.cache)>=_MAX_QUERIES:raise ValueError(TRIM_RUN_ERROR)
            source=cad.Vector(self.curve.Value(self.lo+(self.hi-self.lo)*t).Coord())
            exact=self._convex_planar_foot(source)
            if exact is None:exact=self._planar_interior(source)
            if exact is None:
                try:
                    foot=self.domain.closest(source)
                    exact=foot.point,self._label(foot.role,foot.owners)
                except ValueError as error:
                    if str(error)!=_AMBIGUOUS:raise
                    exact=self._near_trim_transition(source)
            self.cache[t]=exact
        return self.cache[t]

    def transition(self,a,b,left,right,depth=0):
        if left==right or depth>12:raise ValueError(TRIM_RUN_ERROR)
        for _ in range(32):
            if b-a<=_SOURCE_EPS:break
            middle=(a+b)*.5
            _,label=self.sample(middle)
            if label==left:a=middle
            elif label==right:b=middle
            else:
                # A genuine third owner between sampled endpoints may
                # occupy an interval narrower than a coarse sample cell.
                return (self.transition(a,middle,left,label,depth+1)
                        +self.transition(middle,b,label,right,depth+1))
        t=(a+b)*.5;foot,_=self.sample(t)
        if _vertex_label(left) or _vertex_label(right):
            vertex=left if _vertex_label(left) else right;other=right if vertex==left else left
            if other is not None and not self._incident(vertex,other):raise ValueError(TRIM_RUN_ERROR)
            point=self.vertices[vertex[1]][0].center()
        elif left is not None and right is not None:
            matches=[vertex.center() for vertex,incident in self.vertices if left in incident and right in incident
                     and (vertex.center()-foot).length<=2.*_WITNESS]
            if len(matches)!=1:raise ValueError(TRIM_RUN_ERROR)
            point=matches[0]
        else:
            owner=left if left is not None else right
            _,point=_native_parameter(self.owners[owner][0],foot)
        if (point-foot).length>2.*_WITNESS:raise ValueError(TRIM_RUN_ERROR)
        return [(t,point,left,right)]


def _runs(domain,closed):
    stations=tuple(i/64. for i in range(65))
    samples=[domain.sample(t) for t in stations]
    if closed and ((samples[0][0]-samples[-1][0]).length>_WITNESS or samples[0][1]!=samples[-1][1]):
        raise ValueError(TRIM_RUN_ERROR)
    current=samples[0][1];transitions=[]
    for i in range(64):
        label=samples[i+1][1]
        if label==current:continue
        transitions.extend(domain.transition(stations[i],stations[i+1],current,label))
        if len(transitions)>2*_MAX_RUNS:raise ValueError(TRIM_RUN_ERROR)
        current=label
    # An instantaneous real corner is sometimes sampled exactly, yielding
    # two bisections on either side of one zero-duration owner. Coalesce
    # only a genuine common incident vertex with the same native point;
    # never erase a finite stationary interval or choose a competing edge.
    merged=[];i=0
    while i<len(transitions):
        event=transitions[i]
        if i+1<len(transitions):
            a,p,left,vertex=event;b,q,other,right=transitions[i+1]
            if (vertex==other and _vertex_label(vertex) and left!=right
                    and 0.<=b-a<=2.*_SOURCE_EPS and domain._incident(vertex,left) and domain._incident(vertex,right)
                    and (p-q).length<=_WITNESS):
                corner=domain.vertices[vertex[1]][0].center()
                if max((p-corner).length,(q-corner).length)>_WITNESS:raise ValueError(TRIM_RUN_ERROR)
                merged.append(((a+b)*.5,corner,left,right));i+=2;continue
        merged.append(event);i+=1
    current=samples[0][1];start=0.;start_point=samples[0][0];runs=[]
    for station,point,left,right in merged:
        if left!=current or station-start<=_SOURCE_EPS:raise ValueError(TRIM_RUN_ERROR)
        runs.append((start,station,start_point,point,current))
        if len(runs)>=_MAX_RUNS:raise ValueError(TRIM_RUN_ERROR)
        start=station;start_point=point;current=right
    if current!=samples[-1][1] or 1.-start<=_SOURCE_EPS:raise ValueError(TRIM_RUN_ERROR)
    runs.append((start,1.,start_point,samples[-1][0],current))
    if not any(run[-1] is not None for run in runs):raise ValueError(TRIM_RUN_ERROR)
    return tuple(runs)


def _run_points(domain,run,intervals):
    a,b,start,end,owner=run
    for i in range(intervals+1):
        t=i/intervals
        if i==0:yield t,start;continue
        if i==intervals:yield t,end;continue
        point,label=domain.sample(a+(b-a)*t)
        if label!=owner:
            if owner is not None or min((point-start).length,(point-end).length)>2.*_WITNESS:
                raise ValueError(TRIM_RUN_ERROR)
        yield t,point


def _interior_piece(domain,run,tolerance):
    intervals=8
    while intervals<=64:
        stations=tuple(i/intervals for i in range(intervals+1))
        points=tuple(point for _,point in _run_points(domain,run,intervals))
        if any((a-b).length<=_WITNESS for a,b in zip(points,points[1:])):raise ValueError(TRIM_RUN_ERROR)
        coordinates=_lift_chart_path([_foot_uv(domain.surface,domain.face,domain.domain.bounds,point,domain.periods)
                                      for point in points],domain.periods)
        try:
            curve,edge=_pcurve_edge(domain.surface,stations,coordinates)
            adaptor=BRepAdaptor_Curve(edge.wrapped);maximum=0.
            acceptable=True
            for t,foot in _run_points(domain,run,4*intervals):
                uv=curve.Value(t);point=cad.Vector(domain.surface.Value(uv.X(),uv.Y()).Coord())
                error=(point-foot).length;maximum=max(error,maximum)
                if (error>tolerance or not _chart_material(domain.face,domain.surface,domain.domain.bounds,domain.periods,(uv.X(),uv.Y()))
                        or (cad.Vector(adaptor.Value(t).Coord())-point).length>_WITNESS):
                    acceptable=False;break
            if acceptable:
                _whole_path_inside(edge,domain.face,allow_seam_split=any(p is not None for p in domain.periods))
                return edge,maximum
        except ValueError:
            pass
        intervals*=2
    raise ValueError(TRIM_RUN_ERROR)


def _boundary_piece(domain,run,tolerance):
    _,_,start,end,owner=run
    original,_=domain.owners[owner]
    parameters=[];points=[]
    for _,foot in _run_points(domain,run,64):
        t,point=_native_parameter(original,foot);parameters.append(t);points.append(foot)
    pcurve=BRep_Tool.CurveOnSurface_s(original.wrapped,domain.face.wrapped,0.,0.)
    if pcurve is None:raise ValueError(TRIM_RUN_ERROR)
    closed_piece=False;split_nonperiodic=False
    if original.is_closed:
        _,lo,hi=native_curve(original);period=hi-lo
        lifted=[parameters[0]]
        for value in parameters[1:]:
            delta=math.remainder(value-lifted[-1],period)
            if abs(abs(delta)-period*.5)<=1.e-7:raise ValueError(TRIM_RUN_ERROR)
            lifted.append(lifted[-1]+delta)
        parameters=lifted
        if max(parameters)-min(parameters)>period+1.e-7:raise ValueError(TRIM_RUN_ERROR)
        if min(parameters)<lo-1.e-8 or max(parameters)>hi+1.e-8:
            if not pcurve.IsPeriodic() or abs(pcurve.Period()-period)>1.e-7:
                split_nonperiodic=True
        closed_piece=abs(abs(parameters[-1]-parameters[0])-period)<=1.e-7
    a,b=parameters[0],parameters[-1]
    if abs(b-a)<=1.e-12:raise ValueError(TRIM_RUN_ERROR)
    direction=1 if b>a else -1
    # Native parameter reversal must not silently collapse, retrace or
    # cross to the other arc. A full closed native pcurve owner remains
    # one exact closed edge only when the reviewed run truly winds once.
    if any(direction*(r-l)<-1.e-10 for l,r in zip(parameters,parameters[1:])):
        raise ValueError(TRIM_RUN_ERROR)
    spans=[(a,b)]
    if split_nonperiodic:
        # Lifted source stations proved one ordered arc of the original
        # closed edge. A nonperiodic pcurve itself must never be evaluated
        # outside its actual parameter range. Split at the original seam,
        # map each span back into bounds, and keep both exact native pieces
        # under the same reviewed physical boundary owner.
        low,high=sorted((a,b));seams=[]
        for k in range(math.floor((low-lo)/period),math.ceil((high-lo)/period)+1):
            cut=lo+k*period
            if low+1.e-10*period<cut<high-1.e-10*period:seams.append(cut)
        if len(seams)>1:raise ValueError(TRIM_RUN_ERROR)
        cuts=[a]+(seams if direction>0 else list(reversed(seams)))+[b]
        spans=[]
        for first,last in zip(cuts,cuts[1:]):
            cycle=math.floor(((first+last)*.5-lo)/period)
            first-=cycle*period;last-=cycle*period
            if min(first,last)<lo-1.e-8 or max(first,last)>hi+1.e-8:raise ValueError(TRIM_RUN_ERROR)
            first=max(lo,min(hi,first));last=max(lo,min(hi,last))
            if abs(last-first)<=1.e-12:raise ValueError(TRIM_RUN_ERROR)
            spans.append((first,last))
        if not 1<=len(spans)<=2:raise ValueError(TRIM_RUN_ERROR)
    pieces=[]
    for first,last in spans:
        # Native common may split an exact arc at its original physical
        # owner's parameter seam even on a nonperiodic plane. Check full
        # coverage before applying source reversal.
        edge=_edge_from_pcurve(domain.surface,pcurve,min(first,last),max(first,last),closed=closed_piece and len(spans)==1)
        _whole_path_inside(edge,domain.face,allow_seam_split=original.is_closed or any(p is not None for p in domain.periods))
        if direction<0:edge=edge.reversed()
        pieces.append(edge)
    if ((pieces[0].position_at(0.)-start).length>2.*_WITNESS
            or (pieces[-1].position_at(1.)-end).length>2.*_WITNESS
            or any((left.position_at(1.)-right.position_at(0.)).length>2.*_WITNESS for left,right in zip(pieces,pieces[1:]))):
        raise ValueError(TRIM_RUN_ERROR)
    maximum=max(min(edge.distance_to(cad.Vertex(*foot)) for edge in pieces) for foot in points)
    if not math.isfinite(maximum) or maximum>tolerance:raise ValueError(TRIM_RUN_ERROR)
    return tuple(pieces),maximum,direction


def verify_run_wire(edges,closed):
    if (not 1<=len(edges)<=2*_MAX_RUNS or any(not edge.is_valid or edge.length<=_WITNESS
            or edge.is_closed and (not closed or len(edges)!=1) for edge in edges)
            or any((a.position_at(1.)-b.position_at(0.)).length>2.*_WITNESS for a,b in zip(edges,edges[1:]))
            or bool((edges[-1].position_at(1.)-edges[0].position_at(0.)).length<=2.*_WITNESS)!=closed):
        raise ValueError(TRIM_RUN_ERROR)
    wire=cad.Wire(edges);check=BOPAlgo_ArgumentAnalyzer()
    check.SetShape1(wire.wrapped);check.SelfInterMode=True;check.StopOnFirstFaulty=True;check.SetRunParallel(False);check.Perform()
    if not wire.is_valid or bool(wire.is_closed)!=closed or len(wire.edges())!=len(edges) or check.HasFaulty():
        raise ValueError(TRIM_RUN_ERROR)


def approximate_generic_trimmed_runs(source,face,*,tolerance=.01,allow_periodic=False,allow_closed=False):
    """One explicit approximate reference with ordered physical trim ownership."""
    if (type(allow_periodic) is not bool or type(allow_closed) is not bool or not valid_generic_approximate_tolerance(tolerance)
            or not isinstance(source,cad.Edge) or not source.is_valid or bool(source.is_closed)!=allow_closed
            or not math.isfinite(source.length) or not 1.e-5<source.length<=_MAX_EXTENT
            or source.geom_type not in (cad.GeomType.LINE,cad.GeomType.CIRCLE,cad.GeomType.ELLIPSE,cad.GeomType.BEZIER,cad.GeomType.BSPLINE)):
        raise ValueError(TRIM_RUN_ERROR)
    try:
        box=source.bounding_box(optimal=True)
        if any(not math.isfinite(value) or abs(value)>_MAX_EXTENT for value in (*box.min,*box.max)):
            raise ValueError(TRIM_RUN_ERROR)
        domain=_RunDomain(source,face,tolerance)
        if source.geom_type in (cad.GeomType.BEZIER,cad.GeomType.BSPLINE) and (
                domain.curve.NbPoles()>160 or domain.curve.Degree()>12):raise ValueError(TRIM_RUN_ERROR)
        if any(p is not None for p in domain.periods) and not allow_periodic:raise ValueError(TRIM_RUN_ERROR)
        runs=_runs(domain,allow_closed);edges=[];recipe=[];error=0.
        for run in runs:
            owner=run[-1]
            if owner is None:
                edge,measured=_interior_piece(domain,run,tolerance)
                pieces=(edge,);record={'role':'surface'}
            elif _vertex_label(owner):
                point=domain.vertices[owner[1]][0].center()
                maximum=max((sample-point).length for _,sample in _run_points(domain,run,64))
                if maximum>2.*_WITNESS:raise ValueError(TRIM_RUN_ERROR)
                signature=domain._vertex_signature(owner[1])
                if sum(domain._vertex_signature(i)==signature for i in range(len(domain.vertices)))!=1:
                    raise ValueError(TRIM_RUN_ERROR)
                recipe.append({'role':'vertex','owner':signature});error=max(error,maximum)
                continue
            else:
                pieces,measured,direction=_boundary_piece(domain,run,tolerance)
                record={'role':'edge','owner':_signature_json(domain.owners[owner][1]),'direction':direction}
                if len(pieces)>1:record['pieces']=len(pieces)
            edges.extend(pieces);recipe.append(record);error=max(error,measured)
        verify_run_wire(tuple(edges),allow_closed);validate_trim_runs(recipe)
        return GenericClosestRuns(tuple(edges),tuple(recipe),float(tolerance),error,len(domain.cache))
    except Standard_Failure as error:
        raise ValueError(TRIM_RUN_ERROR) from error
