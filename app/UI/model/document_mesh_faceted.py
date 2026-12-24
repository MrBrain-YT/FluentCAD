"""Bounded, topology-preserving conversion of a closed triangle mesh to a CAD solid."""

from collections import defaultdict
import math

import build123d as cad
import numpy as np
from OCP.BRepAlgoAPI import BRepAlgoAPI_Check
from OCP.BRepBuilderAPI import (
    BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon, BRepBuilderAPI_MakeSolid,
    BRepBuilderAPI_Sewing,
)
from OCP.BRepGProp import BRepGProp
from OCP.BRepLib import BRepLib
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_SHELL
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Pnt

MAX_FACETED_TRIANGLES = 1200
MAX_FACETED_SHELLS = 16
_SEW_TOLERANCE = 1.e-7


def _reachable(graph, first):
    seen = set()
    pending = [first]
    while pending:
        item = pending.pop()
        if item not in seen:
            seen.add(item)
            pending.extend(point for point in graph[item] if point not in seen)
    return seen


def _verified_shell(geometry):
    used_ids, flattened = np.unique(geometry.faces.ravel(), return_inverse=True)
    points, remap = np.unique(geometry.points[used_ids], axis=0, return_inverse=True)
    faces = remap[flattened].reshape(-1, 3)
    adjacency = defaultdict(list)
    links = defaultdict(lambda: defaultdict(list))
    edges = {}
    triangles = set()
    for index, (a, b, c) in enumerate(faces.tolist()):
        key = tuple(sorted((a, b, c)))
        if a == b or b == c or a == c or key in triangles:
            raise ValueError('Faceted conversion requires distinct, nondegenerate triangles.')
        triangles.add(key)
        for v, x, y in ((a, b, c), (b, c, a), (c, a, b)):
            links[v][x].append(y)
            links[v][y].append(x)
        for a0, b0 in ((a, b), (b, c), (c, a)):
            edge = min(a0, b0), max(a0, b0)
            uses = edges.setdefault(edge, [])
            uses.append((index, a0 < b0))
    for uses in edges.values():
        if len(uses) != 2 or uses[0][1] == uses[1][1]:
            raise ValueError('Faceted conversion requires a watertight mesh with consistent face orientation.')
        (a, _), (b, _) = uses
        adjacency[a].append(b)
        adjacency[b].append(a)
    if len(_reachable(adjacency, 0)) != len(faces):
        raise ValueError('Faceted conversion requires one connected shell.')
    for link in links.values():
        if any(len(neighbors) != 2 for neighbors in link.values()) or len(_reachable(link, next(iter(link)))) != len(link):
            raise ValueError('Faceted conversion does not support nonmanifold vertices.')

    used = points[sorted(links)]
    origin = used[0]
    local = points - origin
    vertices = local[faces]
    v1, v2 = vertices[:, 1] - vertices[:, 0], vertices[:, 2] - vertices[:, 0]
    lengths = np.maximum.reduce((np.linalg.norm(v1, axis=1), np.linalg.norm(v2, axis=1),
                                 np.linalg.norm(v2 - v1, axis=1)))
    twice_areas = np.linalg.norm(np.cross(v1, v2), axis=1)
    if (twice_areas <= _SEW_TOLERANCE * lengths * 4).any():
        raise ValueError('Faceted conversion does not support triangles below the CAD tolerance.')
    volume = abs(math.fsum(np.einsum('ij,ij->i', vertices[:, 0],
                                    np.cross(vertices[:, 1], vertices[:, 2]))) / 6)
    if not math.isfinite(volume) or volume <= _SEW_TOLERANCE ** 3:
        raise ValueError('The mesh does not enclose a positive volume.')
    return local, faces, origin, len(edges), len(used), volume


def convert_faceted_mesh(geometry, *, cancelled=None):
    """Build one native planar face per triangle; never rebuild inferred analytic faces."""
    cancelled = cancelled or (lambda: False)
    if cancelled():
        return None
    if not 4 <= geometry.triangle_count <= MAX_FACETED_TRIANGLES:
        raise ValueError('Faceted conversion supports 4–1200 triangles.')
    points, triangles, origin, n_edges, n_vertices, expected_volume = _verified_shell(geometry)
    sewing = BRepBuilderAPI_Sewing(_SEW_TOLERANCE, True, True, False, False)
    sewing.SetLocalTolerancesMode(False)
    native_points = [gp_Pnt(*xyz) for xyz in points]
    for triangle in triangles:
        if cancelled():
            return None
        polygon = BRepBuilderAPI_MakePolygon(*(native_points[int(i)] for i in triangle), True)
        if not polygon.IsDone():
            raise ValueError('A mesh triangle could not be built as a CAD wire.')
        face = BRepBuilderAPI_MakeFace(polygon.Wire(), True)
        if not face.IsDone():
            raise ValueError('A mesh triangle could not be built as a CAD face.')
        sewing.Add(face.Face())
    sewing.Perform()
    if cancelled():
        return None
    result = sewing.SewedShape()
    if (result.IsNull() or result.ShapeType() != TopAbs_SHELL or not result.Closed()
            or sewing.NbFreeEdges() or sewing.NbMultipleEdges() or sewing.NbDeletedFaces()
            or sewing.NbContigousEdges() != n_edges):
        raise ValueError('The triangles could not be sewn into one closed CAD shell without changing seams.')
    builder = BRepBuilderAPI_MakeSolid(TopoDS.Shell_s(result))
    if not builder.IsDone() or not BRepLib.OrientClosedSolid_s(native := builder.Solid()):
        raise ValueError('Could not orient the closed CAD solid.')
    solid = cad.Solid(native)
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(native, props, True, False, False)
    if (not solid.is_valid or len(solid.shells()) != 1 or len(solid.faces()) != len(triangles)
            or len(solid.edges()) != n_edges or len(solid.vertices()) != n_vertices
            or not math.isclose(props.Mass(), expected_volume, rel_tol=1.e-7, abs_tol=1.e-18)
            or not BRepAlgoAPI_Check(native, True, True).IsValid()):
        raise ValueError('Faceted conversion did not produce a valid solid with the original mesh topology.')
    return None if cancelled() else solid.moved(cad.Location(tuple(float(x) for x in origin)))


def _partition_closed_faceted_shells(geometry,cancelled):
    """Build only connectivity, retaining each exact imported triangle."""
    from UI.model.document_mesh import TriangleGeometry

    used,flat=np.unique(geometry.faces.ravel(),return_inverse=True)
    points,vertices=np.unique(geometry.points[used],axis=0,return_inverse=True)
    faces=vertices[flat].reshape(-1,3)
    edge_uses=defaultdict(list)
    for i,(a,b,c) in enumerate(faces.tolist()):
        if cancelled():
            return None
        if a==b or b==c or c==a:
            raise ValueError('Faceted conversion requires distinct, nondegenerate triangles.')
        for left,right in ((a,b),(b,c),(c,a)):
            edge_uses[min(left,right),max(left,right)].append((i,left<right))
    adjacency=defaultdict(list)
    for uses in edge_uses.values():
        if len(uses)!=2 or uses[0][1]==uses[1][1]:
            raise ValueError('Faceted conversion requires a watertight mesh with consistent face orientation.')
        first,second=uses[0][0],uses[1][0]
        adjacency[first].append(second)
        adjacency[second].append(first)
    remaining=set(range(len(faces)))
    shells=[]
    while remaining:
        if cancelled():
            return None
        component=_reachable(adjacency,min(remaining))
        if len(component)<4:
            raise ValueError('Each faceted shell needs at least four triangles.')
        remaining.difference_update(component)
        ids,indices=np.unique(faces[sorted(component)],return_inverse=True)
        shell=TriangleGeometry(points[ids].astype('<f8',copy=False).tobytes(),
                               indices.astype('<u4',copy=False).tobytes())
        shells.append(shell)
        if len(shells)>MAX_FACETED_SHELLS:
            raise ValueError('Separate faceted conversion supports up to 16 closed shells.')
    if len(shells)<2:
        raise ValueError('Separate faceted conversion needs at least two closed shells.')
    return tuple(shells)


def _axis_clearance(first,second,axes):
    # Recenter both point clouds by the same value to avoid subtraction of
    # large world-space projections. Retain an allowance for coordinate and
    # dot-product roundoff, and substantially exceed the sewing tolerance.
    scale=max(1.,np.abs(first).max(),np.abs(second).max())
    eps=max(8.*_SEW_TOLERANCE,64.*np.finfo(float).eps*scale)
    a=(first-first[0])@axes.T
    b=(second-first[0])@axes.T
    gap=np.maximum(a.min(axis=0)-b.max(axis=0),b.min(axis=0)-a.max(axis=0))
    return gap-eps


def _face_normal_axes(shell):
    triangle=shell.points[shell.faces]
    normals=np.cross(triangle[:,1]-triangle[:,0],triangle[:,2]-triangle[:,0])
    length=np.linalg.norm(normals,axis=1)
    valid=np.isfinite(length)&(length>0.)
    axes=normals[valid]/length[valid,None]
    signs=axes[np.arange(len(axes)),np.abs(axes).argmax(axis=1)]<0.
    axes[signs]*=-1.
    return np.unique(axes,axis=0)


def _shell_separation_witnesses(shells,cancelled):
    """Finite positive separation proof, never a guess about overlapping intervals."""
    vertices=tuple(shell.points for shell in shells)
    respective_axes=tuple(_face_normal_axes(shell) for shell in shells)
    witnesses=[]
    for i,first in enumerate(vertices):
        for j,second in enumerate(vertices[:i]):
            if cancelled():
                return None
            world=np.eye(3)
            clearance=_axis_clearance(first,second,world)
            if np.any(clearance>0.):
                witnesses.append((i,j,world[clearance.argmax()]))
                continue
            candidates=np.unique(np.vstack((respective_axes[i],respective_axes[j])),axis=0)
            for start in range(0,len(candidates),32):
                if cancelled():
                    return None
                block=candidates[start:start+32]
                clearance=_axis_clearance(first,second,block)
                if np.any(clearance>0.):
                    witnesses.append((i,j,block[clearance.argmax()]))
                    break
            else:
                raise ValueError('Could not prove clearance between the closed faceted shells.')
    return witnesses


def convert_separate_faceted_shells(geometry,*,cancelled=None):
    """Convert strictly separated closed shells as independent native solids."""
    cancelled=cancelled or (lambda:False)
    if cancelled():
        return None
    if not 8<=geometry.triangle_count<=MAX_FACETED_TRIANGLES:
        raise ValueError('Separate faceted conversion supports 8–1200 triangles in total.')
    shells=_partition_closed_faceted_shells(geometry,cancelled)
    if shells is None:
        return None
    witnesses=_shell_separation_witnesses(shells,cancelled)
    if witnesses is None:
        return None
    solids=[]
    for shell in shells:
        solid=convert_faceted_mesh(shell,cancelled=cancelled)
        if solid is None or cancelled():
            return None
        solids.append(solid)
    native_points=[np.asarray([tuple(vertex.center()) for vertex in solid.vertices()]) for solid in solids]
    for i,j,axis in witnesses:
        if cancelled():
            return None
        if _axis_clearance(native_points[i],native_points[j],axis[None,:])[0]<=0.:
            raise ValueError('The resulting faceted solids did not preserve the certified shell clearance.')
    assembly=cad.Compound(solids)
    if (not assembly.is_valid or len(assembly.solids())!=len(shells)
            or len(assembly.faces())!=geometry.triangle_count):
        raise ValueError('Separate faceted conversion did not preserve the mesh shell topology.')
    return None if cancelled() else assembly
