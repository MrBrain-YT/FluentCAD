"""Bounded display-only grid for the original untrimmed closed sweep faces.

This is not a replacement CAD mesh: no topology picks, exports, analysis, or
committed model use its nodes. Unsupported faces use the ordinary OCC mesher.
Refinement measures native midpoint/chord errors (not a global error proof).
"""
import math

import numpy as np
import pyvista as pv
from OCP.BRepAdaptor import BRepAdaptor_Curve2d, BRepAdaptor_Surface
from OCP.BRepTools import BRepTools
from OCP.GeomAbs import GeomAbs_BSplineSurface, GeomAbs_Line
from OCP.Standard import Standard_Failure
from OCP.TopAbs import TopAbs_REVERSED
from OCP.TopoDS import TopoDS

from UI.model.ModelConverter import b123d_to_pro_mesh


MAX_GRID_NODES = 32000
MAX_EVALUATIONS = 240000


class UnsupportedClosedPreview(ValueError):
    pass


def _near(point, expected, tolerance):
    return all(abs(a-b)<=tolerance for a,b in zip(point, expected, strict=True))


def closed_face_chart(face):
    """Require both seam edges, all four exact UV box sides, no hidden trim."""
    native=face.wrapped
    adaptor=BRepAdaptor_Surface(native)
    if (adaptor.GetType()!=GeomAbs_BSplineSurface or not adaptor.IsUClosed()
            or not adaptor.IsVClosed() or face.inner_wires()):
        raise UnsupportedClosedPreview('Not a complete doubly closed spline face.')
    u0,u1,v0,v1=BRepTools.UVBounds_s(native)
    bounds=(u0,u1,v0,v1)
    if not all(map(math.isfinite,bounds)) or u1<=u0 or v1<=v0:
        raise UnsupportedClosedPreview('Invalid native surface domain.')
    spline=adaptor.BSpline()
    eps=1.e-10*max(1.,u1-u0,v1-v0)
    if not _near(spline.Bounds(),bounds,eps):
        raise UnsupportedClosedPreview('Native surface is not the full original chart.')
    edges=face.edges()
    if len(edges)!=2 or not all(BRepTools.IsReallyClosed_s(e.wrapped,native) for e in edges):
        raise UnsupportedClosedPreview('The full chart must have two original paired seams.')
    corners=((u0,v0),(u1,v0),(u1,v1),(u0,v1))
    sides=[(corners[i],corners[(i+1)%4]) for i in range(4)]
    for edge in edges:
        for original in (edge.wrapped,TopoDS.Edge_s(edge.wrapped.Reversed())):
            curve=BRepAdaptor_Curve2d(original,native)
            if curve.GetType()!=GeomAbs_Line:
                raise UnsupportedClosedPreview('Nonlinear trim in closed preview.')
            a=curve.Value(curve.FirstParameter()).Coord()
            b=curve.Value(curve.LastParameter()).Coord()
            matches=[i for i,(p,q) in enumerate(sides) if
                     (_near(a,p,eps) and _near(b,q,eps)) or (_near(a,q,eps) and _near(b,p,eps))]
            if len(matches)!=1:
                raise UnsupportedClosedPreview('The paired seams do not cover the original box.')
            sides.pop(matches[0])
    if sides:
        raise UnsupportedClosedPreview('Incomplete UV boundary.')
    # Include every distinct native knot and a conservative initial partition.
    def knots(start,stop,count,value,stations):
        return np.unique(np.concatenate((np.linspace(start,stop,stations+1),
                            [value(i) for i in range(1,count+1) if start<value(i)<stop])))
    return adaptor,knots(u0,u1,spline.NbUKnots(),spline.UKnot,16),knots(v0,v1,spline.NbVKnots(),spline.VKnot,64)


def _refined_stations(axis, mask):
    return np.sort(np.concatenate((axis,(axis[:-1]+axis[1:])[mask]*.5)))


def closed_face_grid(face,tolerance):
    """Return measured native XYZ and UV stations, or refuse a bounded grid."""
    if not math.isfinite(tolerance) or tolerance<=0.:
        raise UnsupportedClosedPreview('Invalid preview tolerance.')
    surface,u,v=closed_face_chart(face)
    samples={}
    def point(a,b):
        key=(float(a),float(b))
        if key not in samples:
            if len(samples)>=MAX_EVALUATIONS:
                raise UnsupportedClosedPreview('Closed preview evaluation limit.')
            xyz=np.asarray(surface.Value(*key).Coord(),dtype=float)
            if not np.all(np.isfinite(xyz)):
                raise UnsupportedClosedPreview('Nonfinite native surface point.')
            samples[key]=xyz
        return samples[key]
    def grid(us,vs):
        return np.asarray([[point(a,b) for b in vs] for a in us])
    # Separate longitudinal and circumferential refinement to avoid a large
    # tensor grid for thin tubes with a long, finely curved spatial axis.
    for unused in range(9):
        if len(u)*len(v)>MAX_GRID_NODES:
            raise UnsupportedClosedPreview('Closed preview grid limit.')
        xyz=grid(u,v)
        mid_u=(u[:-1]+u[1:])*.5;mid_v=(v[:-1]+v[1:])*.5
        errors_u=np.linalg.norm(grid(mid_u,v)-(xyz[:-1]+xyz[1:])*.5,axis=2)
        errors_v=np.linalg.norm(grid(u,mid_v)-(xyz[:,:-1]+xyz[:,1:])*.5,axis=2)
        split_u=np.any(errors_u>tolerance*.45,axis=1)
        split_v=np.any(errors_v>tolerance*.45,axis=0)
        if np.any(split_u) or np.any(split_v):
            u,v=_refined_stations(u,split_u),_refined_stations(v,split_v)
            continue
        # Triangles share the southwest/northeast diagonal. Also check the
        # two actual barycenters, not merely the bilinear surface midpoint.
        a,b,c,d=xyz[:-1,:-1],xyz[1:,:-1],xyz[1:,1:],xyz[:-1,1:]
        mid_error=np.linalg.norm(grid(mid_u,mid_v)-(a+c)*.5,axis=2)
        one=grid((2*u[:-1]+u[1:])/3,(2*v[1:]+v[:-1])/3)
        two=grid((2*u[1:]+u[:-1])/3,(2*v[:-1]+v[1:])/3)
        failed=(mid_error>tolerance)|(np.linalg.norm(one-(a+c+d)/3,axis=2)>tolerance)|(
                np.linalg.norm(two-(a+b+c)/3,axis=2)>tolerance)
        if np.any(failed):
            u,v=_refined_stations(u,np.any(failed,axis=1)),_refined_stations(v,np.any(failed,axis=0))
            continue
        # No visual crevice at either original seam. Do not weld the CAD
        # topology or substitute a geometric point on the other side.
        if (np.max(np.linalg.norm(xyz[0]-xyz[-1],axis=1))>1.e-5 or
                np.max(np.linalg.norm(xyz[:,0]-xyz[:,-1],axis=1))>1.e-5):
            raise UnsupportedClosedPreview('Native surface seams do not coincide.')
        return xyz,u,v
    raise UnsupportedClosedPreview('Closed preview refinement did not converge.')


def _mesh_closed_faces(part,tolerance):
    faces=part.faces()
    if len(faces) not in (1,2) or len(part.solids())!=1 or not all(s.wrapped.Closed() for s in part.shells()):
        raise UnsupportedClosedPreview('Not a single complete closed sweep.')
    points,cells,owners=[],[],[]
    offset=0
    for index,face in enumerate(faces):
        xyz,u,v=closed_face_grid(face,tolerance)
        ids=np.arange(len(u)*len(v),dtype=np.int64).reshape(len(u),len(v))+offset
        lo,hi=ids[:-1,:-1].ravel(),ids[1:,1:].ravel()
        triangles=np.concatenate((np.column_stack((lo,ids[1:,:-1].ravel(),hi)),
                                  np.column_stack((lo,hi,ids[:-1,1:].ravel()))))
        if face.wrapped.Orientation()==TopAbs_REVERSED:
            triangles[:,[1,2]]=triangles[:,[2,1]]
        points.append(xyz.reshape(-1,3));cells.append(triangles)
        owners.append(np.full(len(triangles),index,dtype=np.int32));offset+=len(u)*len(v)
    mesh=pv.PolyData(np.concatenate(points),faces=pv.CellArray.from_regular_cells(np.concatenate(cells),deep=True))
    mesh.cell_data['face_id']=np.concatenate(owners)
    mesh.compute_normals(inplace=True,consistent_normals=False,auto_orient_normals=False,split_vertices=False)
    return mesh


def closed_spline_pipe_preview(part,tolerance=.003):
    try:
        return _mesh_closed_faces(part,tolerance)
    except (UnsupportedClosedPreview,Standard_Failure,RuntimeError):
        return b123d_to_pro_mesh(part,tol=.005,ang=.22)
