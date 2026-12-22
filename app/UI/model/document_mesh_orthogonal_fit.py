"""Explicit, displacement-bounded orthogonal approximation of a mesh.

Fit one right-handed orthogonal triad to nearly axis-aligned source facet
normals, preserve the mesh's connected support regions and shared vertices,
and snap only the coordinates constrained by those regions. Each source
triangle retains its identical indexed partner in the snapped mesh, providing
a global piecewise-affine distance bound (not sampled-only error). Native
planar reconstruction then certifies the snapped mesh as a closed solid.
"""
from collections import defaultdict,deque
from dataclasses import dataclass,replace
import math

import build123d as cad
import numpy as np

from UI.model.document_mesh import TriangleGeometry
from UI.model.document_mesh_axial import MeshFitDeviationError,_LIMIT_ERROR
from UI.model.document_mesh_faceted import _verified_shell
from UI.model.document_mesh_planar_large import MAX_PLANAR_TRIANGLES,fit_large_planar_regions

MAX_ORTHOGONAL_ANGLE_DEG=2.
_MAX_SUPPORTS=128
_MIN_STATION_GAP=1.e-6
_NATIVE_MARGIN=2.e-7


@dataclass(frozen=True)
class OrthogonalSupport:
    triangles: tuple
    axis: int
    sign: int
    station: float
    members: tuple
    spread: float


@dataclass(frozen=True)
class OrthogonalFit:
    solid: cad.Solid
    source_triangles: int
    planar_faces: int
    removed_seams: int
    openings: int
    surface_bound: float
    mesh_volume: float
    solid_volume: float
    vertex_displacement: float
    normal_deviation_deg: float
    supports: int


def _normal_data(points,faces):
    a,b,c=points[faces].transpose(1,0,2)
    crosses=np.cross(b-a,c-a)
    lengths=np.linalg.norm(crosses,axis=1)
    if np.any(lengths<=0) or not np.all(np.isfinite(lengths)):
        raise ValueError('The orthogonal fit requires finite nondegenerate source triangles.')
    return crosses/lengths[:,None],lengths/2


def _assign(normals,axes):
    alignment=normals@axes.T
    nearest=np.argmax(np.abs(alignment),axis=1)
    signed=alignment[np.arange(len(normals)),nearest]
    cos_limit=math.cos(math.radians(MAX_ORTHOGONAL_ANGLE_DEG))
    if np.any(np.abs(signed)<cos_limit):
        raise ValueError('The mesh normals exceed the reviewed two-degree orthogonal range.')
    return nearest,np.where(signed>0,1,-1),np.abs(signed)


def _fit_axes(normals,areas):
    # A largest-area facet is a stable initial support, followed by a
    # maximal-area approximately perpendicular facet. Every triangle must
    # subsequently admit a unique axis/sign, not a weighted average that
    # conceals curved or oblique regions.
    first=int(np.argmax(areas))
    x=normals[first]
    candidates=np.flatnonzero(np.abs(normals@x)<=math.sin(math.radians(2*MAX_ORTHOGONAL_ANGLE_DEG)))
    if not len(candidates):
        raise ValueError('The source has no independent orthogonal support directions.')
    second=int(candidates[np.argmax(areas[candidates])])
    y=normals[second]-x*float(normals[second]@x)
    y/=np.linalg.norm(y)
    z=np.cross(x,y)
    axes=np.stack((x,y,z))
    # Initial source facet error can be up to twice the final angle; use
    # nearest-axis assignment for fitting then strictly verify all normals.
    for _ in range(3):
        alignment=normals@axes.T
        assignment=np.argmax(np.abs(alignment),axis=1)
        sign=np.where(alignment[np.arange(len(normals)),assignment]>0,1,-1)
        vectors=[]
        for axis in range(3):
            selected=assignment==axis
            if not selected.any():
                raise ValueError('The source does not have three independent orthogonal directions.')
            unit=np.sum(normals[selected]*(areas[selected]*sign[selected])[:,None],axis=0)
            length=np.linalg.norm(unit)
            if length<=0:
                raise ValueError('The weighted support direction is ambiguous.')
            vectors.append(unit/length)
        left,_,right=np.linalg.svd(np.stack(vectors))
        axes=left@right
        if np.linalg.det(axes)<0:
            # Proper orthogonal transform; changing an axis sign is valid
            # because each support's orientation is reclassified below.
            axes[-1]*=-1
    assignment,sign,dots=_assign(normals,axes)
    for axis in range(3):
        if not np.any((assignment==axis)&(sign==1)) or not np.any((assignment==axis)&(sign==-1)):
            raise ValueError('The closed orthogonal source lacks opposing support directions.')
    return axes,assignment,sign,float(np.degrees(np.arccos(np.clip(dots,-1.,1.))).max())


def _supports(local,faces,assignment,sign,limit,stopped):
    uses=defaultdict(list)
    for index,(a,b,c) in enumerate(faces.tolist()):
        if index%512==0 and stopped():
            return None
        for i,j in ((a,b),(b,c),(c,a)):
            uses[min(i,j),max(i,j)].append(index)
    adjacency=defaultdict(list)
    for pairs in uses.values():
        if len(pairs)!=2:
            raise ValueError('The orthogonal source is not an oriented closed manifold.')
        a,b=pairs
        if assignment[a]==assignment[b] and sign[a]==sign[b]:
            adjacency[a].append(b)
            adjacency[b].append(a)
    remaining=set(range(len(faces)))
    supports=[]
    while remaining:
        if stopped():
            return None
        root=min(remaining)
        found={root}
        frontier=deque((root,))
        while frontier:
            for neighbor in adjacency[frontier.popleft()]:
                if neighbor not in found:
                    found.add(neighbor)
                    frontier.append(neighbor)
        remaining.difference_update(found)
        ids=tuple(sorted(found))
        axis=int(assignment[root])
        direction=int(sign[root])
        members=tuple(map(int,np.unique(faces[list(ids)])))
        coordinates=local[list(members),axis]
        low,high=float(min(coordinates)),float(max(coordinates))
        # Minimax station for this connected region, independent of how
        # densely individual areas were subdivided in the original mesh.
        station=low+(high-low)/2
        spread=max(abs(low-station),abs(high-station))
        if spread+_NATIVE_MARGIN>limit:
            raise MeshFitDeviationError('Orthogonal region',spread+_NATIVE_MARGIN,limit)
        supports.append(OrthogonalSupport(ids,axis,direction,station,members,spread))
        if len(supports)>_MAX_SUPPORTS:
            raise ValueError('Orthogonal reconstruction supports at most 128 connected planar supports.')
    return tuple(supports)


def _snap(local,supports,limit,stopped):
    vertices=defaultdict(dict)
    for index,support in enumerate(supports):
        if stopped():
            return None
        for vertex in support.members:
            # Same axis constrained by two distinct connected regions may
            # indicate a touching trim or an unmodelled shallow step. Never
            # choose a region arbitrarily or collapse a wall.
            prior=vertices[vertex].get(support.axis)
            if prior is not None and prior!=index:
                raise ValueError('A mesh vertex belongs to two different parallel support regions.')
            vertices[vertex][support.axis]=index
    if len(vertices)!=len(local):
        raise ValueError('The source mesh has an unsupported vertex.')
    snapped=local.copy()
    # Canonicalize physically coincident stations of *disconnected* regions
    # only when they agree to native tolerance. Real close distinct stations
    # are not merged to satisfy a loose geometric deviation limit.
    canonical={}
    for axis in range(3):
        ordered=sorted((support.station,i) for i,support in enumerate(supports) if support.axis==axis)
        groups=[]
        for station,i in ordered:
            if groups and station-groups[-1][0][0]<=_NATIVE_MARGIN:
                groups[-1].append((station,i))
            else:
                groups.append([(station,i)])
        previous=None
        for group in groups:
            value=(group[0][0]+group[-1][0])/2
            if previous is not None and value-previous<_MIN_STATION_GAP:
                raise ValueError('Distinct orthogonal support stations are too close to certify separately.')
            previous=value
            for _,index in group:
                canonical[index]=value
    for vertex,axes in vertices.items():
        for axis,index in axes.items():
            snapped[vertex,axis]=canonical[index]
    shifts=np.linalg.norm(snapped-local,axis=1)
    maximum=float(shifts.max())
    if not np.isfinite(maximum) or maximum+_NATIVE_MARGIN>limit:
        raise MeshFitDeviationError('Orthogonal region',maximum+_NATIVE_MARGIN,limit)
    if len(np.unique(snapped,axis=0))!=len(snapped):
        raise ValueError('Snapping orthogonal supports would collapse distinct source vertices.')
    return snapped,maximum


def _verify_snapped(local,snapped,faces,assignment,sign):
    old_normals,old_area=_normal_data(local,faces)
    new_normals,new_area=_normal_data(snapped,faces)
    expected=np.eye(3)[assignment]*sign[:,None]
    if (np.max(np.linalg.norm(new_normals-expected,axis=1))>1.e-10
            or np.min(np.einsum('ij,ij->i',old_normals,new_normals))<=0):
        raise ValueError('Snapping orthogonal supports would reverse a triangle or leave a nonplanar patch.')
    # Even a loose distance limit must not collapse a small feature's area.
    if np.any(new_area<old_area*.1) or np.any(new_area>old_area*10):
        raise ValueError('The orthogonal fit changes a source triangle area excessively.')
    return True


def fit_orthogonal_regions(source,limit,*,cancelled=None):
    if type(limit) not in (int,float) or not math.isfinite(limit) or not 1.e-6<=limit<=1.e6:
        raise ValueError(_LIMIT_ERROR)
    stopped=cancelled or (lambda:False)
    if stopped():
        return None
    if not 4<=source.geometry.triangle_count<=MAX_PLANAR_TRIANGLES:
        raise ValueError('Orthogonal reconstruction supports 4–20,000 triangles.')
    points,faces,origin,_,_,source_volume=_verified_shell(source.geometry)
    a,b,c=points[faces].transpose(1,0,2)
    if math.fsum(np.einsum('ij,ij->i',a,np.cross(b,c)))<0:
        faces=faces[:,::-1].copy()
    normals,areas=_normal_data(points,faces)
    axes,assignment,sign,angle=_fit_axes(normals,areas)
    local=points@axes.T
    supports=_supports(local,faces,assignment,sign,limit,stopped)
    if supports is None:
        return None
    prepared=_snap(local,supports,limit,stopped)
    if prepared is None:
        return None
    snapped,displacement=prepared
    _verify_snapped(local,snapped,faces,assignment,sign)
    if stopped():
        return None
    geometry=TriangleGeometry(snapped.astype('<f8',copy=False).tobytes(),
                              faces.astype('<u4',copy=False).tobytes())
    # The snapped mesh lies exactly on a finite set of orthogonal stations.
    # Its indexed partner for every original triangle has the same vertices
    # by barycentric correspondence, proving the direct displacement bound.
    # The direct planar fitter independently verifies manifold topology,
    # trim coverage, exact forward planes and native sewing.
    candidate=fit_large_planar_regions(replace(source,geometry=geometry),limit-displacement,stopped)
    if candidate is None:
        return None
    bound=displacement+candidate.surface_bound
    if bound>limit:
        raise MeshFitDeviationError('Orthogonal region',bound,limit)
    transform=cad.Plane(origin=tuple(origin),x_dir=tuple(axes[0]),z_dir=tuple(axes[2])).location
    world=candidate.solid.moved(transform)
    if not world.is_valid or not math.isclose(world.volume,candidate.solid_volume,rel_tol=1.e-9,abs_tol=1.e-8):
        raise ValueError('Restoring the orthogonal reconstruction placement changed the native solid.')
    return None if stopped() else OrthogonalFit(world,source.geometry.triangle_count,candidate.planar_faces,
        candidate.removed_seams,candidate.openings,bound,source_volume,world.volume,displacement,angle,len(supports))
