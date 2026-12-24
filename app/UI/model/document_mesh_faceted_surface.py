"""Conservative conversion of an open indexed mesh into a native faceted sheet."""
from collections import defaultdict
import math

import build123d as cad
import numpy as np
from OCP.BRepAlgoAPI import BRepAlgoAPI_Check
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace,BRepBuilderAPI_MakePolygon,BRepBuilderAPI_Sewing
from OCP.TopAbs import TopAbs_SHELL
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Pnt
from scipy.spatial import cKDTree

from UI.model.document_mesh_faceted import MAX_FACETED_TRIANGLES,_SEW_TOLERANCE,_reachable


FACETED_SURFACE_KIND='faceted_mesh_surface'
FACETED_SURFACE_ARCHIVE=609


def _open_topology(geometry,cancelled):
    used,flat=np.unique(geometry.faces.ravel(),return_inverse=True)
    points,welded=np.unique(geometry.points[used],axis=0,return_inverse=True)
    facets=welded[flat].reshape(-1,3)
    origin=points[0]
    points=points-origin
    tree=cKDTree(points)
    if len(points)>1 and np.any(tree.query(points,k=2)[0][:,1]<=4.*_SEW_TOLERANCE):
        raise ValueError('Distinct sheet vertices are too close to sew without changing the boundary.')
    incidence=defaultdict(list)
    links=defaultdict(lambda:defaultdict(list))
    seen=set()
    for i,(a,b,c) in enumerate(facets.tolist()):
        if cancelled():
            return None
        key=tuple(sorted((a,b,c)))
        if len(set(key))!=3 or key in seen:
            raise ValueError('A faceted sheet needs distinct, nondegenerate triangles.')
        seen.add(key)
        for corner,left,right in ((a,b,c),(b,c,a),(c,a,b)):
            incidence[min(corner,left),max(corner,left)].append((i,corner<left))
            links[corner][left].append(right)
            links[corner][right].append(left)
    boundary=set()
    adjacent=defaultdict(list)
    for edge,uses in incidence.items():
        if len(uses)==1:
            boundary.add(edge)
        elif len(uses)==2 and uses[0][1]!=uses[1][1]:
            left,right=uses[0][0],uses[1][0]
            adjacent[left].append(right)
            adjacent[right].append(left)
        else:
            raise ValueError('A faceted sheet needs manifold edges and consistent winding.')
    if not boundary or len(_reachable(adjacent,0))!=len(facets):
        raise ValueError('Choose one connected open mesh shell.')
    rim_points={v for edge in boundary for v in edge}
    for corner,link in links.items():
        ends=sum(len(neighbors)==1 for neighbors in link.values())
        if (ends!=(2 if corner in rim_points else 0)
                or any(not 1<=len(neighbors)<=2 for neighbors in link.values())
                or len(_reachable(link,next(iter(link))))!=len(link)):
            raise ValueError('A faceted sheet cannot contain a nonmanifold vertex fan.')
    triangle=points[facets]
    sides=np.column_stack(tuple(np.linalg.norm(triangle[:,i]-triangle[:,j],axis=1)
                                for i,j in ((0,1),(1,2),(2,0))))
    raw=np.cross(triangle[:,1]-triangle[:,0],triangle[:,2]-triangle[:,0])
    area2=np.linalg.norm(raw,axis=1)
    if np.any(area2<=4.*_SEW_TOLERANCE*sides.max(axis=1)):
        raise ValueError('A sheet triangle is below the CAD tolerance.')
    return points,facets,origin,tree,incidence,boundary,area2,raw/area2[:,None]


def _make_faces(points,facets,cancelled):
    native=[gp_Pnt(*row) for row in points]
    faces=[]
    for row in facets:
        if cancelled():
            return None
        polygon=BRepBuilderAPI_MakePolygon(*(native[int(i)] for i in row),True)
        if not polygon.IsDone():
            raise ValueError('Could not build a native wire from the sheet triangle.')
        face=BRepBuilderAPI_MakeFace(polygon.Wire(),True)
        if not face.IsDone():
            raise ValueError('Could not build a native face from the sheet triangle.')
        faces.append(face.Face())
    return faces


def _match_native_vertices(shape,tree,scale):
    edges={}
    def index(vertex):
        gap,i=tree.query(tuple(vertex.center()))
        if gap>max(1.e-10,scale*64.*np.finfo(float).eps):
            raise ValueError('The native sheet moved a source vertex.')
        return int(i)
    for edge in shape.edges():
        ends=tuple(sorted(index(vertex) for vertex in edge.vertices()))
        if len(ends)!=2 or ends[0]==ends[1] or ends in edges or edge.geom_type!=cad.GeomType.LINE:
            raise ValueError('The native sheet has unexpected edge geometry.')
        edges[ends]=edge
    return edges,index


def convert_open_faceted_mesh(geometry,*,cancelled=None):
    """Return one exact native face or sewn shell, without adding caps."""
    from UI.model.surface_body import SewnSurfaceBody,SurfaceBody

    cancelled=cancelled or (lambda:False)
    if cancelled():
        return None
    if not 1<=geometry.triangle_count<=MAX_FACETED_TRIANGLES:
        raise ValueError('Faceted surface conversion supports 1–1200 triangles.')
    verified=_open_topology(geometry,cancelled)
    if verified is None:
        return None
    points,facets,origin,tree,incidence,boundary,area2,normals=verified
    faces=_make_faces(points,facets,cancelled)
    if faces is None:
        return None
    if len(faces)==1:
        shape=cad.Face(faces[0])
    else:
        sewing=BRepBuilderAPI_Sewing(_SEW_TOLERANCE,True,True,False,False)
        sewing.SetLocalTolerancesMode(False)
        for face in faces:
            sewing.Add(face)
        sewing.Perform()
        raw_shape=sewing.SewedShape()
        if (raw_shape.IsNull() or raw_shape.ShapeType()!=TopAbs_SHELL or raw_shape.Closed()
                or sewing.NbFreeEdges()!=len(boundary) or sewing.NbContigousEdges()!=len(incidence)-len(boundary)
                or sewing.NbMultipleEdges() or sewing.NbDeletedFaces()):
            raise ValueError('Sewing did not preserve the exact open-sheet topology.')
        shape=cad.Shell(TopoDS.Shell_s(raw_shape))
    if cancelled():
        return None
    if (not shape.is_valid or shape.solids() or len(shape.faces())!=len(facets)
            or len(shape.vertices())!=len(points)
            or not BRepAlgoAPI_Check(shape.wrapped,True,True).IsValid()):
        raise ValueError('Faceted conversion did not produce one valid non-intersecting open sheet.')
    edges,index=_match_native_vertices(shape,tree,float(np.abs(points).max()))
    expected={tuple(sorted(face)):i for i,face in enumerate(facets.tolist())}
    ordered=[None]*len(facets)
    use_count=defaultdict(int)
    for face in shape.faces():
        if cancelled():
            return None
        key=tuple(sorted(index(vertex) for vertex in face.vertices()))
        i=expected.get(key)
        if (i is None or ordered[i] is not None or len(face.edges())!=3
                or face.geom_type!=cad.GeomType.PLANE or face.inner_wires()
                or not math.isclose(2.*face.area,area2[i],rel_tol=1.e-9,abs_tol=1.e-18)
                or float(np.dot(tuple(face.normal_at()),normals[i]))<1.-1.e-9):
            raise ValueError('The native sheet did not preserve a source facet and its winding.')
        ordered[i]=face
        for edge in face.edges():
            use_count[tuple(sorted(index(vertex) for vertex in edge.vertices()))]+=1
    if set(edges)!=set(incidence) or any(use_count[key]!=len(uses) for key,uses in incidence.items()):
        raise ValueError('The native sheet did not preserve the exact free edges and seams.')
    location=cad.Location(tuple(map(float,origin)))
    if cancelled():
        return None
    if len(facets)==1:
        return SurfaceBody(shape.moved(location),FACETED_SURFACE_KIND)
    placed=shape.moved(location)
    return SewnSurfaceBody(placed,tuple(edges[key].moved(location) for key in sorted(boundary)),
                           tuple(face.moved(location) for face in ordered),operation=FACETED_SURFACE_KIND)


def faceted_surface_parameters(geometry):
    """Own only the referenced source coordinates, independent of the mesh body."""
    if not 1<=geometry.triangle_count<=MAX_FACETED_TRIANGLES:
        raise ValueError('Faceted surface conversion supports 1–1200 triangles.')
    used,indices=np.unique(geometry.faces.ravel(),return_inverse=True)
    return {'vertices':geometry.points[used].tolist(),'triangles':indices.reshape(-1,3).tolist()}


def build_faceted_surface(parameters,*,cancelled=None):
    """Strictly decode an archived independent source and reconstruct exact geometry."""
    from UI.model.document_mesh import TriangleGeometry

    if not isinstance(parameters,dict) or set(parameters)!={'vertices','triangles'}:
        raise ValueError('Invalid native faceted sheet source.')
    points,triangles=parameters['vertices'],parameters['triangles']
    if (type(points) is not list or type(triangles) is not list
            or not 1<=len(triangles)<=MAX_FACETED_TRIANGLES or not 3<=len(points)<=3*len(triangles)):
        raise ValueError('Invalid native faceted sheet source.')
    if any(type(point) is not list or len(point)!=3 or any(
            type(value) not in (int,float) or not -1.e9<=value<=1.e9 for value in point) for point in points):
        raise ValueError('Invalid native faceted sheet coordinates.')
    if any(type(face) is not list or len(face)!=3 or any(
            type(index) is not int or not 0<=index<len(points) for index in face) for face in triangles):
        raise ValueError('Invalid native faceted sheet triangles.')
    if len({index for face in triangles for index in face})!=len(points):
        raise ValueError('Invalid unused coordinate in native faceted sheet source.')
    geometry=TriangleGeometry(np.asarray(points,dtype='<f8').tobytes(),
                              np.asarray(triangles,dtype='<u4').tobytes())
    return convert_open_faceted_mesh(geometry,cancelled=cancelled)
