"""A closed, seam-independent interior intersection of a convex polynomial graph.

The native freeform section is a tolerance-controlled kernel curve. The
positive Hessian of its signed plane-height polynomial, affine body-local
XY chart, positive boundary coefficients and negative interior witness prove
there is a unique smooth interior crossing loop. No OCC parameter seam is
promoted to a physical endpoint or a certified closed Pipe path.
"""
import math

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface,BRepAdaptor_Curve2d
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy,BRepBuilderAPI_FindPlane,BRepBuilderAPI_MakeFace
from OCP.BOPAlgo import BOPAlgo_ArgumentAnalyzer
from OCP.GeomAbs import GeomAbs_Line
from OCP.Standard import Standard_Failure
from OCP.TopoDS import TopoDS

TRACKED_CONVEX_INTERIOR_SECTION='section_face_pair_convex_interior_reference'
CONVEX_INTERIOR_ARCHIVE=900
TRACKED_CONVEX_GRAPH_SECTION='section_face_pair_convex_graph_reference'
CONVEX_GRAPH_ARCHIVE=901
CONVEX_GRAPH_ALIGNMENT='convex_graph_alignment'
CONVEX_GRAPH_LOST='Restore the unique interior closed intersection of the original two polynomial graph charts.'
TRACKED_PARTITIONED_INTERIOR_SECTION='section_face_pair_partitioned_interior_reference'
INTERIOR_REFERENCE_MODES=(TRACKED_CONVEX_INTERIOR_SECTION,TRACKED_CONVEX_GRAPH_SECTION,TRACKED_PARTITIONED_INTERIOR_SECTION)
CONVEX_OPERAND='convex_intersection_operand'
CONVEX_INTERIOR_LOST='Restore the unique interior closed intersection of the original convex chart and plane.'
CONVEX_INTERIOR_REFERENCE_ONLY='The closed interior intersection is a linked reference without a physical seam.'
TOPOLOGY=[{'closed':True,'types':['BSPLINE']}]
_WITNESS=3.e-6
_GAP=8.e-6


def convex_interior_scope(first,second,pieces):
    return (len(pieces)==1 and pieces[0].geom_type==cad.GeomType.BSPLINE and pieces[0].is_closed
            and sum(face.geom_type==cad.GeomType.PLANE for face in (first,second))==1
            and any(face.geom_type in (cad.GeomType.BEZIER,cad.GeomType.BSPLINE) for face in (first,second)))


def validate_convex_interior_link(link):
    if (link.get('section_topology')!=TOPOLOGY or type(link.get(CONVEX_OPERAND)) is not int
            or link[CONVEX_OPERAND] not in (0,1)):
        raise ValueError(CONVEX_INTERIOR_LOST)
    _validate_pinned_refs(link)


def _validate_pinned_refs(link):
    refs=(link.get('source_face'),link.get('target_face'))
    if any(not isinstance(ref,dict) or ref.get('version')!=3 or ref.get('body_frame') is not True
           or ref.get('track_survivors') is not False for ref in refs):
        raise ValueError(CONVEX_INTERIOR_LOST)


def _full_polynomial_chart(face,frame):
    if face.inner_wires() or len(face.edges())!=4 or not face.is_valid:raise ValueError(CONVEX_INTERIOR_LOST)
    adaptor=BRepAdaptor_Surface(face.wrapped,True)
    native=adaptor.Bezier() if face.geom_type==cad.GeomType.BEZIER else adaptor.BSpline()
    u0,u1,v0,v1=(adaptor.FirstUParameter(),adaptor.LastUParameter(),adaptor.FirstVParameter(),adaptor.LastVParameter())
    if max(abs(a-b) for a,b in zip(native.Bounds(),(u0,u1,v0,v1),strict=True))>1.e-10:
        raise ValueError(CONVEX_INTERIOR_LOST)
    if face.geom_type==cad.GeomType.BSPLINE and (native.NbUKnots()!=2 or native.NbVKnots()!=2 or native.IsUPeriodic() or native.IsVPeriodic()):
        raise ValueError(CONVEX_INTERIOR_LOST)
    p,q=native.UDegree(),native.VDegree()
    if not 2<=p<=8 or not 2<=q<=8 or native.NbUPoles()!=p+1 or native.NbVPoles()!=q+1:
        raise ValueError(CONVEX_INTERIOR_LOST)
    # Four native boundary pcurves cover the exact rectangular chart with
    # no substituted trim or missing portion.
    corners=((u0,v0),(u1,v0),(u1,v1),(u0,v1));sides=[(corners[i],corners[(i+1)%4]) for i in range(4)]
    for edge in face.edges():
        curve=BRepAdaptor_Curve2d(edge.wrapped,face.wrapped)
        if curve.GetType()!=GeomAbs_Line:raise ValueError(CONVEX_INTERIOR_LOST)
        a,b=curve.Value(curve.FirstParameter()).Coord(),curve.Value(curve.LastParameter()).Coord()
        found=[i for i,(x,y) in enumerate(sides) if math.dist(a,x)<1.e-9 and math.dist(b,y)<1.e-9 or math.dist(a,y)<1.e-9 and math.dist(b,x)<1.e-9]
        if len(found)!=1:raise ValueError(CONVEX_INTERIOR_LOST)
        sides.pop(found[0])
    if sides:raise ValueError(CONVEX_INTERIOR_LOST)
    points=np.array([[native.Pole(i+1,j+1).Coord() for j in range(q+1)] for i in range(p+1)])
    weights=np.array([[native.Weight(i+1,j+1) for j in range(q+1)] for i in range(p+1)])
    if (not np.isfinite(points).all() or not np.isfinite(weights).all() or weights.min()<=0.
            or not np.allclose(weights,weights[0,0],rtol=0.,atol=1.e-12)):raise ValueError(CONVEX_INTERIOR_LOST)
    local=np.array([[tuple(frame.to_local_coords(tuple(point))) for point in row] for row in points])
    affine=False
    for x,y in ((0,1),(1,0)):
        ux=np.linspace(local[0,0,x],local[-1,0,x],p+1);vy=np.linspace(local[0,0,y],local[0,-1,y],q+1)
        if (abs(ux[-1]-ux[0])>_GAP and abs(vy[-1]-vy[0])>_GAP
                and np.max(np.abs(local[:,:,x]-ux[:,None]))<1.e-7
                and np.max(np.abs(local[:,:,y]-vy[None,:]))<1.e-7):affine=True
    if not affine:raise ValueError(CONVEX_INTERIOR_LOST)
    return adaptor,points,(u0,u1,v0,v1)


def _positive_boundary_bound(values,depth=0):
    """Positive Bernstein lower hull after exact dyadic de Casteljau subdivision."""
    lower=float(min(values))
    if lower>_WITNESS:return lower
    if depth>=8 or max(values)<=_WITNESS:return None
    level=list(values);left=[level[0]];right=[level[-1]]
    while len(level)>1:
        level=[(a+b)*.5 for a,b in zip(level,level[1:])]
        left.append(level[0]);right.append(level[-1])
    a=_positive_boundary_bound(left,depth+1);b=_positive_boundary_bound(right[::-1],depth+1)
    return min(a,b) if a is not None and b is not None else None


def convex_height_proof(face,plane,frame):
    """Strict Hessian positivity in normalized chart coordinates, no sampled curvature."""
    adaptor,points,bounds=_full_polynomial_chart(face,frame)
    normal=np.asarray(tuple(plane.normal_at()))
    origin=np.asarray(tuple(plane.center()))
    height=(points-origin)@normal
    p,q=height.shape[0]-1,height.shape[1]-1
    u0,u1,v0,v1=bounds;center=np.asarray(adaptor.Value((u0+u1)/2,(v0+v1)/2).Coord())
    middle=float((center-origin)@normal)
    # Either orientation of the plane is acceptable. Choose the sign whose
    # boundary is strictly positive and whose center is strictly negative.
    for sign in (1.,-1.):
        h=sign*height
        bounds=[_positive_boundary_bound(side) for side in (h[0,:],h[-1,:],h[:,0],h[:,-1])]
        if any(value is None for value in bounds) or sign*middle>=-_WITNESS:continue
        boundary=min(bounds)
        uu=p*(p-1)*np.diff(h,n=2,axis=0);vv=q*(q-1)*np.diff(h,n=2,axis=1)
        uv=p*q*np.diff(np.diff(h,axis=0),axis=1)
        a,b,c=float(uu.min()),float(vv.min()),float(np.abs(uv).max())
        if not all(map(math.isfinite,(a,b,c))) or min(a,b)<=_WITNESS or a*b-c*c<=_WITNESS**2:continue
        return a,b,c,float(boundary),float(-sign*middle)
    raise ValueError(CONVEX_INTERIOR_LOST)


def _unique_closed_native(edge,faces,*,planar=True):
    if (not edge.is_valid or not edge.is_closed or len(edge.vertices())!=1
            or not math.isfinite(edge.length) or edge.length<=_GAP):raise ValueError(CONVEX_INTERIOR_LOST)
    for face in faces:
        for rim in face.edges():
            distance=edge.distance_to(rim)
            if not math.isfinite(distance) or distance<=_GAP:raise ValueError(CONVEX_INTERIOR_LOST)
    # The kernel wire must be a simple planar, nonzero loop on a detached
    # topology. Do not repair/self-trim the original returned intersection.
    wire=cad.Wire([edge]);builder=BRepBuilderAPI_Copy(wire.wrapped,True,False)
    if not builder.IsDone():raise ValueError(CONVEX_INTERIOR_LOST)
    copied=cad.Wire(TopoDS.Wire_s(builder.Shape()));check=BOPAlgo_ArgumentAnalyzer()
    check.SetShape1(copied.wrapped);check.SelfInterMode=True;check.StopOnFirstFaulty=True;check.SetRunParallel(False);check.Perform()
    if not copied.is_valid or not copied.is_closed or check.HasFaulty():raise ValueError(CONVEX_INTERIOR_LOST)
    if not planar:return
    finder=BRepBuilderAPI_FindPlane(copied.wrapped,3.e-6)
    if not finder.Found():raise ValueError(CONVEX_INTERIOR_LOST)
    maker=BRepBuilderAPI_MakeFace(finder.Plane().Pln(),copied.wrapped,True)
    if not maker.IsDone():raise ValueError(CONVEX_INTERIOR_LOST)
    face=cad.Face(maker.Face())
    if not face.is_valid or not math.isfinite(face.area) or face.area<=_GAP**2:raise ValueError(CONVEX_INTERIOR_LOST)


def convex_interior_geometry(link,pieces,faces,bodies,*,creating):
    from UI.model.sketch_links import LinkedSketchGeometry
    try:
        if not convex_interior_scope(*faces,pieces):raise ValueError(CONVEX_INTERIOR_LOST)
        operand=0 if faces[1].geom_type==cad.GeomType.PLANE else 1
        recipe={**link,'direction_mode':TRACKED_CONVEX_INTERIOR_SECTION,CONVEX_OPERAND:operand,'section_topology':TOPOLOGY}
        validate_convex_interior_link(recipe if creating else link)
        if not creating and link[CONVEX_OPERAND]!=operand:raise ValueError(CONVEX_INTERIOR_LOST)
        convex_height_proof(faces[operand],faces[1-operand],cad.Plane(bodies[operand].location))
        edge=pieces[0];_unique_closed_native(edge,faces)
        if creating:link.update(direction_mode=TRACKED_CONVEX_INTERIOR_SECTION,section_topology=[{'closed':True,'types':['BSPLINE']}],**{CONVEX_OPERAND:operand})
        return LinkedSketchGeometry(((f"{link['id']}:section:1:1",edge),),(),spatial=True,interior_reference_section=True)
    except (Standard_Failure,RuntimeError,ValueError) as error:
        raise ValueError(CONVEX_INTERIOR_LOST) from error


def convex_graph_scope(first,second,pieces):
    return (len(pieces)==1 and pieces[0].geom_type==cad.GeomType.BSPLINE and pieces[0].is_closed
            and all(face.geom_type in (cad.GeomType.BEZIER,cad.GeomType.BSPLINE) for face in (first,second)))


def validate_convex_graph_link(link):
    alignment=link.get(CONVEX_GRAPH_ALIGNMENT)
    if (link.get('section_topology')!=TOPOLOGY or not isinstance(alignment,list)
            or len(alignment)!=4 or any(type(value) is not int for value in alignment)
            or any(bit not in (0,1) for bit in alignment[:3]) or alignment[3] not in (-1,1)):
        raise ValueError(CONVEX_GRAPH_LOST)
    try:_validate_pinned_refs(link)
    except ValueError as error:raise ValueError(CONVEX_GRAPH_LOST) from error


def _elevate_axis(net,axis,degree):
    """Polynomial degree elevation, retaining the very same original graph."""
    net=np.moveaxis(net,axis,0)
    while len(net)-1<degree:
        n=len(net);weights=(np.arange(1,n)/n).reshape((-1,)+(1,)*(net.ndim-1))
        interior=weights*net[:-1]+(1.-weights)*net[1:]
        net=np.concatenate((net[:1],interior,net[-1:]),axis=0)
    return np.moveaxis(net,0,axis)


def _common_degree(first,second):
    p=max(first.shape[0],second.shape[0])-1
    q=max(first.shape[1],second.shape[1])-1
    return tuple(_elevate_axis(_elevate_axis(net,0,p),1,q) for net in (first,second))


def _aligned_graphs(first,second,frame):
    """Match the original affine XY chart, never its approximate bounding box."""
    _,a,_=_full_polynomial_chart(first,frame)
    _,b,_=_full_polynomial_chart(second,frame)
    a,b=(np.array([[tuple(frame.to_local_coords(tuple(p))) for p in row] for row in net])
         for net in (a,b))
    matches=[]
    for transpose in (0,1):
        chart=b.swapaxes(0,1) if transpose else b
        for reverse_u in (0,1):
            for reverse_v in (0,1):
                candidate=chart[::(-1 if reverse_u else 1),::(-1 if reverse_v else 1)]
                original,aligned=_common_degree(a,candidate)
                if np.max(np.abs(original[:,:,:2]-aligned[:,:,:2]))<1.e-7:
                    matches.append(((transpose,reverse_u,reverse_v),original[:,:,2]-aligned[:,:,2]))
    if len(matches)!=1:raise ValueError(CONVEX_GRAPH_LOST)
    return matches[0]


def convex_graph_proof(first,second,frame):
    """The difference of two graph heights has exactly one interior zero loop.

    Each native chart covers the same original, nondegenerate affine XY box.
    A positive definite Bernstein Hessian bound, positive entire boundary and
    negative midpoint imply a smooth strictly convex sublevel set in XY.
    The lift to either actual graph is injective; the 3D loop need not be planar.
    """
    alignment,height=_aligned_graphs(first,second,frame)
    p,q=height.shape[0]-1,height.shape[1]-1
    wu=np.array([math.comb(p,i)/2**p for i in range(p+1)])
    wv=np.array([math.comb(q,j)/2**q for j in range(q+1)])
    middle=float(wu@height@wv)
    for sign in (1,-1):
        h=sign*height
        margins=[_positive_boundary_bound(side) for side in (h[0,:],h[-1,:],h[:,0],h[:,-1])]
        if any(value is None for value in margins) or sign*middle>=-_WITNESS:continue
        uu=p*(p-1)*np.diff(h,n=2,axis=0)
        vv=q*(q-1)*np.diff(h,n=2,axis=1)
        uv=p*q*np.diff(np.diff(h,axis=0),axis=1)
        a,b,c=float(uu.min()),float(vv.min()),float(np.abs(uv).max())
        if not all(map(math.isfinite,(a,b,c))) or min(a,b)<=_WITNESS or a*b-c*c<=_WITNESS**2:continue
        return [*alignment,sign],(a,b,c,min(margins),-sign*middle)
    raise ValueError(CONVEX_GRAPH_LOST)


def convex_graph_geometry(link,pieces,faces,bodies,*,creating):
    from UI.model.sketch_links import LinkedSketchGeometry
    try:
        if not convex_graph_scope(*faces,pieces):raise ValueError(CONVEX_GRAPH_LOST)
        alignment,_=convex_graph_proof(*faces,cad.Plane(bodies[0].location))
        recipe={**link,'direction_mode':TRACKED_CONVEX_GRAPH_SECTION,CONVEX_GRAPH_ALIGNMENT:alignment,
                'section_topology':TOPOLOGY}
        validate_convex_graph_link(recipe if creating else link)
        if not creating and link[CONVEX_GRAPH_ALIGNMENT]!=alignment:raise ValueError(CONVEX_GRAPH_LOST)
        edge=pieces[0]
        _unique_closed_native(edge,faces,planar=False)
        if creating:link.update(direction_mode=TRACKED_CONVEX_GRAPH_SECTION,
                                section_topology=[{'closed':True,'types':['BSPLINE']}],
                                **{CONVEX_GRAPH_ALIGNMENT:alignment})
        return LinkedSketchGeometry(((f"{link['id']}:section:1:1",edge),),(),spatial=True,interior_reference_section=True)
    except (Standard_Failure,RuntimeError,ValueError) as error:
        raise ValueError(CONVEX_GRAPH_LOST) from error
