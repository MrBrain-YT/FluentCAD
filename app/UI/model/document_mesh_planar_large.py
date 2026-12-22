"""Direct planar-region reconstruction for densely triangulated polyhedra.

Instead of constructing thousands of temporary CAD faces, prove connected
coplanar oriented partitions in the indexed manifold mesh, extract their
oriented boundary loops, validate each complete projected trim, and sew one
native face per partition. The original mesh remains untouched.
"""
from collections import defaultdict, deque
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from OCP.BRepAlgoAPI import BRepAlgoAPI_Check
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeSolid, BRepBuilderAPI_Sewing
from OCP.BRepLib import BRepLib
from OCP.TopAbs import TopAbs_SHELL
from OCP.TopoDS import TopoDS

from UI.model.document_mesh_axial import MeshFitDeviationError
from UI.model.document_mesh_contours import triangulate_cut_loops
from UI.model.document_mesh_faceted import _verified_shell
from UI.model.document_mesh_planar_regions import (
    PlanarRegionFit, _ANGULAR, _MAX_REGIONS, _TOLERANCE, _euler, _same_boundary, _segment,
)

MAX_PLANAR_TRIANGLES = 20_000
_MAX_BOUNDARY_EDGES = 2048


@dataclass(frozen=True)
class Patch:
    indices: tuple
    origin: np.ndarray
    normal: np.ndarray
    boundary: np.ndarray
    area: float
    deviation: float


def _patches(points,triangles,stopped,labels=None):
    if labels is not None:
        labels=np.asarray(labels)
        if labels.shape!=(len(triangles),) or not np.issubdtype(labels.dtype,np.integer):
            raise ValueError('The requested mesh face groups do not match the source triangles.')
    coordinates=points[triangles]
    a,b,c=coordinates.transpose(1,0,2)
    crosses=np.cross(b-a,c-a)
    lengths=np.linalg.norm(crosses,axis=1)
    if np.any(lengths<=0):
        raise ValueError('A source planar triangle has zero area.')
    normals=crosses/lengths[:,None]
    edge_uses=defaultdict(list)
    for index,(i,j,k) in enumerate(triangles.tolist()):
        if index%512==0 and stopped():
            return None
        for first,last in ((i,j),(j,k),(k,i)):
            edge_uses[min(first,last),max(first,last)].append((index,first,last))
    adjacency=defaultdict(set)
    seams=0
    for uses in edge_uses.values():
        if len(uses)!=2:
            raise ValueError('The source planar mesh is not a closed manifold.')
        (i,_,_),(j,_,_)=uses
        if ((labels is None or labels[i]==labels[j])
                and np.dot(normals[i],normals[j])>0
                and np.linalg.norm(np.cross(normals[i],normals[j]))<=_ANGULAR
                and abs(float((a[j]-a[i])@normals[i]))<=_TOLERANCE):
            adjacency[i].add(j)
            adjacency[j].add(i)
            seams+=1
    if not seams:
        raise ValueError('No connected coplanar triangle partitions were found.')
    remaining=set(range(len(triangles)))
    groups=[]
    while remaining:
        if stopped():
            return None
        seed=min(remaining)
        partition={seed}
        queue=deque([seed])
        while queue:
            i=queue.popleft()
            for j in adjacency[i]:
                if j in partition:
                    continue
                if (np.dot(normals[seed],normals[j])<=0
                        or np.linalg.norm(np.cross(normals[seed],normals[j]))>_ANGULAR
                        or abs(float((a[j]-a[seed])@normals[seed]))>_TOLERANCE):
                    raise ValueError('A connected planar patch accumulates nonplanar drift.')
                partition.add(j)
                queue.append(j)
        remaining.difference_update(partition)
        indices=tuple(sorted(partition))
        positions=coordinates[list(indices)]
        deviation=float(np.max(np.abs((positions-a[seed])@normals[seed])))
        if deviation>_TOLERANCE:
            raise ValueError('A source patch crosses its reviewed planar support.')
        boundary=[]
        for i in indices:
            x,y,z=map(int,triangles[i])
            for first,last in ((x,y),(y,z),(z,x)):
                uses=edge_uses[min(first,last),max(first,last)]
                if any(other not in partition for other,_,_ in uses):
                    boundary.append((first,last))
        if not 3<=len(boundary)<=_MAX_BOUNDARY_EDGES:
            raise ValueError('The planar patch boundary exceeds the reviewed contour range.')
        groups.append(Patch(indices,a[seed],normals[seed],np.asarray(boundary,dtype=np.int64),
                            float(lengths[list(indices)].sum()/2),deviation))
        if len(groups)>_MAX_REGIONS:
            raise ValueError('Planar-region reconstruction supports at most 128 native planar regions.')
    return tuple(groups),seams


def _oriented_loops(edges):
    successor={int(a):int(b) for a,b in edges}
    if len(successor)!=len(edges) or len(set(successor.values()))!=len(edges) or set(successor)!=set(successor.values()):
        raise ValueError('The planar patch has a branching or touching boundary.')
    remaining=set(successor)
    loops=[]
    while remaining:
        first=min(remaining)
        ring=[]
        current=first
        while current in remaining:
            ring.append(current)
            remaining.remove(current)
            current=successor[current]
        if current!=first or len(ring)<3:
            raise ValueError('The planar patch does not have simple closed boundary loops.')
        loops.append(np.asarray(ring,dtype=int))
    return tuple(loops)


def _collinear_vertices(points,patches):
    """Remove only degree-two straight crease subdivisions, shared by both patches."""
    neighbors=defaultdict(set)
    for patch in patches:
        for i,j in patch.boundary.tolist():
            neighbors[i].add(j)
            neighbors[j].add(i)
    remove=set()
    for vertex,adjacent in neighbors.items():
        if len(adjacent)!=2:
            continue
        a,b=points[list(adjacent)]-points[vertex]
        first,second=np.linalg.norm(a),np.linalg.norm(b)
        if (min(first,second)>_TOLERANCE and np.dot(a,b)<0
                and np.linalg.norm(np.cross(a,b))<=_ANGULAR*first*second):
            remove.add(vertex)
    return remove


def _cross(a,b):
    return a[...,0]*b[...,1]-a[...,1]*b[...,0]


def _inside(point,polygon):
    following=np.roll(polygon,-1,axis=0)
    y=point[1]
    across=(polygon[:,1]>y)!=(following[:,1]>y)
    a,b=polygon[across],following[across]
    xs=a[:,0]+(b[:,0]-a[:,0])*(y-a[:,1])/(b[:,1]-a[:,1])
    return np.count_nonzero(point[0]<xs)%2==1


def _native_patch(points,triangles,patch,collinear,stopped):
    # Project onto an orthonormal chart; all source triangles have a common
    # orientation. Their boundary winding and summed signed area certify
    # complete coverage of the validated nonintersecting planar trim.
    x=points[patch.boundary[0,1]]-points[patch.boundary[0,0]]
    x-=patch.normal*float(x@patch.normal)
    x/=np.linalg.norm(x)
    y=np.cross(patch.normal,x)
    local=points-patch.origin
    chart=np.column_stack((local@x,local@y))
    planar=np.column_stack((chart,np.zeros(len(chart))))
    rings=_oriented_loops(patch.boundary)
    simplified=[]
    for ring in rings:
        ids=np.asarray([vertex for vertex in ring if vertex not in collinear],dtype=int)
        if len(ids)<3:
            raise ValueError('Removing straight boundary subdivisions collapsed a planar rim.')
        simplified.append(ids)
    areas=[float(_cross(chart[ring],np.roll(chart[ring],-1,axis=0)).sum()/2) for ring in simplified]
    outer_index=int(np.argmax(np.abs(areas)))
    outer=simplified[outer_index]
    holes=[ring for i,ring in enumerate(simplified) if i!=outer_index]
    if areas[outer_index]<=0 or any(areas[i]>=0 for i in range(len(areas)) if i!=outer_index):
        raise ValueError('The patch does not have one consistently oriented outer boundary.')
    for i,ring in enumerate(holes):
        if not _inside(chart[ring[0]],chart[outer]) or any(
                j!=i and _inside(chart[ring[0]],chart[other]) for j,other in enumerate(holes)):
            raise ValueError('The planar patch has an ambiguous nested or outside rim.')
    edges=np.concatenate([np.column_stack((ring,np.roll(ring,-1))) for ring in (outer,*holes)])
    check=triangulate_cut_loops(planar,edges,2,cancelled=stopped)
    if check is None:
        return None
    original=chart[triangles[list(patch.indices)]]
    a,b,c=original.transpose(1,0,2)
    signed=_cross(b-a,c-a)/2
    if np.any(signed<=0):
        raise ValueError('A source planar patch has a reversed or collapsed triangle.')
    a,b,c=chart[check].transpose(1,0,2)
    reference=float(np.abs(_cross(b-a,c-a)).sum()/2)
    if (not math.isclose(float(signed.sum()),reference,rel_tol=1.e-8,abs_tol=_TOLERANCE**2)
            or not math.isclose(patch.area,reference,rel_tol=1.e-8,abs_tol=_TOLERANCE**2)):
        raise ValueError('The planar source partition does not exactly cover its reviewed trim.')
    source_segments=tuple((points[a],points[b]) for a,b in patch.boundary)
    simplified_segments=tuple((points[a],points[b]) for a,b in edges)
    if not _same_boundary(source_segments,simplified_segments,_TOLERANCE):
        raise ValueError('Simplifying straight crease subdivisions changed the planar boundary.')

    def wire(ids):
        return cad.Wire.make_polygon([tuple(points[i]) for i in ids],close=True)

    face=cad.Face(wire(outer),[wire(ring) for ring in holes])
    if (not face.is_valid or face.geom_type!=cad.GeomType.PLANE
            or len(face.inner_wires())!=len(holes)
            or not math.isclose(face.area,reference,rel_tol=1.e-8,abs_tol=_TOLERANCE**2)):
        raise ValueError('The reviewed planar trim could not be rebuilt as a valid native face.')
    if np.asarray(tuple(face.normal_at()))@patch.normal<0:
        face=-face
    if np.asarray(tuple(face.normal_at()))@patch.normal<1.-1.e-10:
        raise ValueError('The native planar face did not preserve source orientation.')
    boundary=tuple(_segment(edge) for edge in face.edges())
    if not _same_boundary(source_segments,boundary,_TOLERANCE):
        raise ValueError('Building the native face changed the reviewed mesh boundary.')
    source_points=points[np.unique(triangles[list(patch.indices)])]
    origin=np.asarray(tuple(face.vertices()[0].center()))
    normal=np.asarray(tuple(face.normal_at()))
    residual=float(np.max(np.abs((source_points-origin)@normal)))
    if residual>_TOLERANCE:
        raise ValueError('The native face does not support all original source vertices.')
    return face,boundary,max(residual,patch.deviation)


def fit_large_planar_regions(source,limit,stopped,*,labels=None,return_mapping=False):
    if stopped():
        return None
    mesh=source.geometry
    if mesh.triangle_count>MAX_PLANAR_TRIANGLES:
        raise ValueError('Direct planar-region reconstruction supports up to 20,000 triangles.')
    points,triangles,translation,n_edges,n_vertices,volume=_verified_shell(mesh)
    a,b,c=points[triangles].transpose(1,0,2)
    signed=math.fsum(np.einsum('ij,ij->i',a,np.cross(b,c)))/6
    if signed<0:
        triangles=triangles[:,::-1].copy()
    reviewed=_patches(points,triangles,stopped,labels)
    if reviewed is None:
        return None
    patches,seams=reviewed
    collinear=_collinear_vertices(points,patches)
    native=[]
    sewing=BRepBuilderAPI_Sewing(_TOLERANCE,True,True,False,False)
    sewing.SetLocalTolerancesMode(False)
    bound=0.
    for patch in patches:
        if stopped():
            return None
        built=_native_patch(points,triangles,patch,collinear,stopped)
        if built is None:
            return None
        face,boundary,residual=built
        sewing.Add(face.wrapped)
        native.append((face,boundary))
        bound=max(bound,residual)
    sewing.Perform()
    if stopped():
        return None
    shell=sewing.SewedShape()
    if (shell.IsNull() or shell.ShapeType()!=TopAbs_SHELL or not shell.Closed()
            or sewing.NbFreeEdges() or sewing.NbMultipleEdges() or sewing.NbDeletedFaces()):
        raise ValueError('Native planar patches could not be sewn into one closed manifold shell.')
    builder=BRepBuilderAPI_MakeSolid(TopoDS.Shell_s(shell))
    if not builder.IsDone() or not BRepLib.OrientClosedSolid_s(solid:=builder.Solid()):
        raise ValueError('Could not orient the direct planar-region solid.')
    result=cad.Solid(solid)
    if (not result.is_valid or len(result.shells())!=1 or len(result.faces())!=len(patches)
            or _euler(result)!=n_vertices-n_edges+len(triangles)
            or not math.isclose(result.volume,volume,rel_tol=1.e-8,abs_tol=_TOLERANCE**3)
            or not BRepAlgoAPI_Check(result.wrapped,True,True).IsValid()):
        raise ValueError('Direct planar-region reconstruction did not preserve mesh topology and volume.')
    remaining=list(enumerate(result.faces()))
    mappings=[]
    for patch,(original,boundary) in zip(patches,native,strict=True):
        matches=[]
        for i,(native_index,face) in enumerate(remaining):
            if (math.isclose(original.area,face.area,rel_tol=1.e-8,abs_tol=_TOLERANCE**2)
                    and original.normal_at().dot(face.normal_at())>=1.-1.e-10
                    and _same_boundary(boundary,tuple(_segment(edge) for edge in face.edges()),_TOLERANCE)):
                matches.append(i)
        if len(matches)!=1:
            raise ValueError('A sewn native plane did not preserve exactly one reviewed patch.')
        native_index,face=remaining.pop(matches[0])
        if return_mapping:
            if labels is None:
                raise ValueError('Face group mapping requires explicit source labels.')
            values={int(labels[i]) for i in patch.indices}
            if len(values)!=1:
                raise ValueError('A reviewed native face contains triangles from multiple source groups.')
            mappings.append((native_index,values.pop(),len(patch.indices),float(face.area)))
    if remaining:
        raise ValueError('The sewn native solid has unreviewed planar faces.')
    bound+=_TOLERANCE
    if bound>limit:
        raise MeshFitDeviationError('Planar region',bound,limit)
    if stopped():
        return None
    result=result.moved(cad.Location(tuple(map(float,translation))))
    fit=PlanarRegionFit(result,mesh.triangle_count,len(patches),seams,
                        sum(len(face.inner_wires()) for face in result.faces()),bound,volume,result.volume)
    return (fit,tuple(sorted(mappings))) if return_mapping else fit
