"""Fit explicitly authored connected mesh face groups to planar supports.

Unlike orthogonal fitting, supports may meet at arbitrary well-conditioned
angles. The user chooses this approximate reconstruction mode. A connected
group must describe one nearly planar surface; separate groups remain
separate. One shared constrained least-squares solution per source vertex
preserves the crease graph. The original/snap indexed triangle pairing gives
a global piecewise-affine distance certificate before exact planar sewing.
"""
from collections import defaultdict,deque,Counter
from dataclasses import dataclass,replace
import math

import numpy as np

from UI.model.document_mesh import TriangleGeometry
from UI.model.document_mesh_axial import MeshFitDeviationError,_LIMIT_ERROR
from UI.model.document_mesh_faceted import _verified_shell
from UI.model.document_mesh_grouped_fit import GroupedPlanarFit,GroupFace
from UI.model.document_mesh_orthogonal_fit import _normal_data,MAX_ORTHOGONAL_ANGLE_DEG
from UI.model.document_mesh_planar_large import MAX_PLANAR_TRIANGLES,fit_large_planar_regions

_NATIVE_TOLERANCE=1.e-7
_BOUND_MARGIN=2.e-7
_MAX_PATCHES=128
_MIN_SINGULAR_RATIO=1.e-6
_RANK_ZERO=1.e-10


@dataclass(frozen=True)
class GroupPlane:
    group: int
    triangles: tuple
    members: tuple
    normal: np.ndarray
    station: float
    spread: float
    angle: float


@dataclass(frozen=True)
class GroupPlaneFit(GroupedPlanarFit):
    vertex_displacement: float
    normal_deviation_deg: float
    original_group_areas: tuple

    def area_comparison(self):
        before=dict(self.original_group_areas)
        return tuple((group,before[group],area) for group,_,_,area in self.group_summary())


def _group_components(triangles,labels,stopped):
    uses=defaultdict(list)
    for index,(a,b,c) in enumerate(triangles.tolist()):
        if index%512==0 and stopped():
            return None
        for i,j in ((a,b),(b,c),(c,a)):
            uses[min(i,j),max(i,j)].append(index)
    neighbors=defaultdict(list)
    for incidence in uses.values():
        if len(incidence)!=2:
            raise ValueError('Group plane fitting requires a connected watertight mesh.')
        a,b=incidence
        if labels[a]==labels[b]:
            neighbors[a].append(b)
            neighbors[b].append(a)
    remaining=set(range(len(triangles)))
    components=[]
    while remaining:
        if stopped():
            return None
        seed=min(remaining)
        visited={seed}
        queue=deque((seed,))
        while queue:
            for neighbor in neighbors[queue.popleft()]:
                if neighbor not in visited:
                    visited.add(neighbor)
                    queue.append(neighbor)
        remaining.difference_update(visited)
        components.append((int(labels[seed]),tuple(sorted(visited))))
        if len(components)>_MAX_PATCHES:
            raise ValueError('Group plane fitting supports at most 128 connected source patches.')
    return tuple(components)


def _fit_group_planes(points,faces,labels,limit,stopped):
    components=_group_components(faces,labels,stopped)
    if components is None:
        return None
    normals,areas=_normal_data(points,faces)
    planes=[]
    for group,indices in components:
        if stopped():
            return None
        selection=list(indices)
        members=tuple(map(int,np.unique(faces[selection])))
        vertices=points[list(members)]
        # Derive a stable initial orientation from area-weighted facet
        # normals, then use an area-weighted continuous triangle moment
        # matrix rather than independent vertex density. Its smallest
        # eigenvector minimizes squared orthogonal residual over the mesh.
        weighted=np.sum(normals[selection]*areas[selection,None],axis=0)
        if np.linalg.norm(weighted)<=_NATIVE_TOLERANCE:
            raise ValueError('A source face group has inconsistent planar orientation.')
        tris=points[faces[selection]]
        weights=areas[selection]
        total=float(weights.sum())
        center=np.einsum('t,tij->j',weights,tris)/(3*total)
        shifted=tris-center
        first=shifted.sum(axis=1)
        covariance=(np.einsum('t,ti,tj->ij',weights,first,first)
                    +np.einsum('t,tki,tkj->ij',weights,shifted,shifted))/(12*total)
        eigenvalues,eigenvectors=np.linalg.eigh(covariance)
        if eigenvalues[1]<=_NATIVE_TOLERANCE**2:
            raise ValueError('A source face group has no stable two-dimensional planar support.')
        normal=eigenvectors[:,0]
        if float(normal@weighted)<0:
            normal=-normal
        alignment=normals[selection]@normal
        angle=float(np.degrees(np.arccos(np.clip(alignment,-1,1))).max())
        if angle>MAX_ORTHOGONAL_ANGLE_DEG:
            raise ValueError('A connected source group is not nearly planar within two degrees.')
        projections=vertices@normal
        # Minimax translation along the fitted normal. Keeps the largest
        # vertex residual explicit even for unevenly tessellated surfaces.
        low,high=float(min(projections)),float(max(projections))
        station=low+(high-low)/2
        spread=max(abs(low-station),abs(high-station))
        if spread+_BOUND_MARGIN>limit:
            raise MeshFitDeviationError('Grouped plane',spread+_BOUND_MARGIN,limit)
        planes.append(GroupPlane(group,indices,members,normal,station,spread,angle))
    return tuple(planes)


def _solve_vertex(point,supports,limit):
    """Minimum translation satisfying the intersection of all incident planes.

    Rank one keeps planar tangential position; rank two keeps position along
    the crease; rank three fixes the native corner. Independent but almost
    parallel constraints cannot manufacture a far-away intersection.
    """
    matrix=np.stack([support.normal for support in supports])
    rhs=np.asarray([support.station for support in supports])-matrix@point
    left,values,right=np.linalg.svd(matrix,full_matrices=False)
    rank=int(np.count_nonzero(values>values[0]*_RANK_ZERO))
    if rank==0:
        raise ValueError('A source vertex has no usable planar support.')
    if values[rank-1]/values[0]<_MIN_SINGULAR_RATIO:
        raise ValueError('A source crease has an ill-conditioned planar intersection.')
    # Singular-value components below rank tolerance are only redundant if
    # their right-hand side is consistent with the solved point.
    delta=right[:rank].T@((left[:,:rank].T@rhs)/values[:rank])
    if not np.all(np.isfinite(delta)):
        raise ValueError('A native planar corner could not be calculated.')
    adjusted=point+delta
    residual=float(np.max(np.abs(matrix@adjusted-np.asarray([support.station for support in supports]))))
    if residual>_NATIVE_TOLERANCE/4:
        raise ValueError('The fitted incident planes do not have one common crease or corner.')
    movement=float(np.linalg.norm(delta))
    if movement+_BOUND_MARGIN>limit:
        raise MeshFitDeviationError('Grouped plane',movement+_BOUND_MARGIN,limit)
    return adjusted,movement


def _snap_shared(points,planes,limit,stopped):
    incident=defaultdict(list)
    for plane in planes:
        for i in plane.members:
            incident[i].append(plane)
    if len(incident)!=len(points):
        raise ValueError('A source mesh vertex has no fitted planar region.')
    snapped=np.empty_like(points)
    bound=0.
    for index,point in enumerate(points):
        if index%256==0 and stopped():
            return None
        snapped[index],movement=_solve_vertex(point,incident[index],limit)
        bound=max(bound,movement)
    if len(np.unique(snapped,axis=0))!=len(points):
        raise ValueError('Fitting the native group planes collapses distinct mesh vertices.')
    return snapped,bound


def _verify_mesh_correspondence(before,after,faces,planes):
    old_normals,old_areas=_normal_data(before,faces)
    new_normals,new_areas=_normal_data(after,faces)
    if np.any(np.einsum('ij,ij->i',old_normals,new_normals)<=0):
        raise ValueError('Fitting group planes would reverse a source triangle.')
    if np.any(new_areas<old_areas*.1) or np.any(new_areas>old_areas*10):
        raise ValueError('Fitting group planes changes a source triangle area excessively.')
    for plane in planes:
        ids=list(plane.triangles)
        if np.any(np.linalg.norm(new_normals[ids]-plane.normal,axis=1)>1.e-10):
            raise ValueError('The adjusted source triangles do not lie on their reviewed native support.')
        if np.max(np.abs(after[list(plane.members)]@plane.normal-plane.station))>_NATIVE_TOLERANCE:
            raise ValueError('A source vertex could not be retained on its fitted support.')
    return True


def fit_group_planes(source,limit,*,cancelled=None):
    if type(limit) not in (int,float) or not math.isfinite(limit) or not 1.e-6<=limit<=1.e6:
        raise ValueError(_LIMIT_ERROR)
    stopped=cancelled or (lambda:False)
    if stopped():
        return None
    if not 4<=source.geometry.triangle_count<=MAX_PLANAR_TRIANGLES:
        raise ValueError('Group plane fitting supports 4–20,000 triangles.')
    labels=source.group_labels
    if len(labels)!=source.geometry.triangle_count:
        raise ValueError('Generate or assign mesh face groups before fitting planar supports.')
    points,triangles,translation,_,_,volume=_verified_shell(source.geometry)
    a,b,c=points[triangles].transpose(1,0,2)
    if math.fsum(np.einsum('ij,ij->i',a,np.cross(b,c)))<0:
        triangles=triangles[:,::-1].copy()
    planes=_fit_group_planes(points,triangles,labels,limit,stopped)
    if planes is None:
        return None
    prepared=_snap_shared(points,planes,limit,stopped)
    if prepared is None:
        return None
    snapped,displacement=prepared
    _verify_mesh_correspondence(points,snapped,triangles,planes)
    if stopped():
        return None
    geometry=TriangleGeometry(snapped.astype('<f8',copy=False).tobytes(),
                              triangles.astype('<u4',copy=False).tobytes())
    # No source paths or executable reconstruction state are stored in the
    # receiving graph. The exact native BRep can reopen independently.
    reconstructed=fit_large_planar_regions(replace(source,geometry=geometry),
        limit-displacement,stopped,labels=labels,return_mapping=True)
    if reconstructed is None:
        return None
    fit,mapping=reconstructed
    counts=Counter()
    records=[]
    for index,group,quantity,area in mapping:
        counts[group]+=quantity
        records.append(GroupFace(group,index,quantity,area))
    if counts!=Counter(map(int,labels)) or len(records)!=len(fit.solid.faces()):
        raise ValueError('The fitted native planes did not retain all source mesh group triangles.')
    bound=displacement+fit.surface_bound
    if bound>limit:
        raise MeshFitDeviationError('Grouped plane',bound,limit)
    if stopped():
        return None
    import build123d as cad
    solid=fit.solid.moved(cad.Location(tuple(map(float,translation))))
    if not solid.is_valid or not math.isclose(solid.volume,fit.solid_volume,rel_tol=1.e-9,abs_tol=1.e-8):
        raise ValueError('Restoring the fitted planar solid placement changed its native geometry.')
    _,source_areas=_normal_data(points,triangles)
    original_areas=tuple((group,float(source_areas[labels==group].sum())) for group in sorted(counts))
    return GroupPlaneFit(solid,source.geometry.triangle_count,fit.planar_faces,fit.removed_seams,
        fit.openings,bound,volume,solid.volume,tuple(records),displacement,max(plane.angle for plane in planes),original_areas)
