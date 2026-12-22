"""Reconstruct explicit planar regions from a manifold polyhedral mesh.

No curved surface is inferred. Coplanar adjacent source triangles may be
merged into a native plane face, with their original boundary and holes.
Creases are retained, and every resulting face is certified against its
whole connected source patch, rather than approximated from a point cloud.
"""
from collections import defaultdict, deque
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from OCP.BRepAlgoAPI import BRepAlgoAPI_Check
from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
from OCP.TopTools import TopTools_IndexedMapOfShape

from UI.model.document_mesh_axial import MeshFitDeviationError, _LIMIT_ERROR
from UI.model.document_mesh_faceted import MAX_FACETED_TRIANGLES, convert_faceted_mesh
from UI.model.heal_face_partitions import _area_covered

_MAX_REGIONS = 128
_ANGULAR = 1.e-10
_TOLERANCE = 1.e-7


@dataclass(frozen=True)
class PlanarRegion:
    source_faces: tuple
    boundary: tuple
    normal: np.ndarray
    origin: np.ndarray
    area: float


@dataclass(frozen=True)
class PlanarRegionFit:
    solid: cad.Solid
    source_triangles: int
    planar_faces: int
    removed_seams: int
    openings: int
    surface_bound: float
    mesh_volume: float
    solid_volume: float


def _point(vertex):
    return np.asarray(tuple(vertex.center()),dtype=float)


def _segment(edge):
    if edge.geom_type != cad.GeomType.LINE:
        raise ValueError('A reviewed planar mesh region requires straight edges.')
    vertices = tuple(edge.vertices())
    if len(vertices)!=2:
        raise ValueError('A planar region edge must have two endpoints.')
    start,end = map(_point,vertices)
    if np.linalg.norm(end-start)<=_TOLERANCE:
        raise ValueError('A planar region edge is below the native tolerance.')
    return start,end


def _face_plane(face):
    if face.geom_type!=cad.GeomType.PLANE:
        raise ValueError('The source does not consist of planar native triangles.')
    origin = _point(face.vertices()[0])
    normal = np.asarray(tuple(face.normal_at()),dtype=float)
    normal /= np.linalg.norm(normal)
    return origin,normal


def _same_plane(a,b,tolerance):
    origin,normal = a
    other,axis = b
    return (np.dot(normal,axis)>0
            and np.linalg.norm(np.cross(normal,axis))<=_ANGULAR
            and abs(float(np.dot(other-origin,normal)))<=tolerance)


def _review_regions(body, tolerance, stopped):
    faces = tuple(body.faces())
    planes = tuple(_face_plane(face) for face in faces)
    mapper = TopTools_IndexedMapOfShape()
    uses = defaultdict(list)
    face_edges = []
    for i,face in enumerate(faces):
        if stopped():
            return None
        indices = tuple(mapper.Add(edge.wrapped) for edge in face.edges())
        if len(indices)!=3 or len(set(indices))!=3:
            raise ValueError('The original faceted solid needs three edges per source face.')
        face_edges.append(indices)
        for edge in indices:
            uses[edge].append(i)
    if any(len(ids)!=2 for ids in uses.values()):
        raise ValueError('The source planar patches do not form one manifold shell.')
    adjacency = defaultdict(set)
    seams = set()
    for edge,(a,b) in uses.items():
        if _same_plane(planes[a],planes[b],tolerance):
            adjacency[a].add(b)
            adjacency[b].add(a)
            seams.add(edge)
    if not seams:
        raise ValueError('No connected coplanar triangle partitions were found.')
    remaining = set(range(len(faces)))
    regions = []
    while remaining:
        seed = min(remaining)
        origin,normal = planes[seed]
        group, pending = {seed},deque((seed,))
        while pending:
            if stopped():
                return None
            for neighbor in adjacency[pending.popleft()]:
                if neighbor in group:
                    continue
                # A chain of almost-coplanar facets must not accumulate drift.
                if not _same_plane(planes[seed],planes[neighbor],tolerance):
                    raise ValueError('Adjacent mesh facets drift away from a single native plane.')
                group.add(neighbor)
                pending.append(neighbor)
        remaining.difference_update(group)
        edges = {edge for i in group for edge in face_edges[i]
                 if not set(uses[edge])<=group}
        source = tuple(faces[i] for i in sorted(group))
        if any(abs(float((_point(vertex)-origin)@normal))>tolerance
               for face in source for vertex in face.vertices()):
            raise ValueError('A mesh region contains vertices off its reviewed plane.')
        boundary = tuple(_segment(cad.Edge(mapper.FindKey(edge))) for edge in sorted(edges))
        if len(boundary)<3:
            raise ValueError('The reviewed planar region does not have a closed boundary.')
        regions.append(PlanarRegion(source,boundary,normal,origin,sum(face.area for face in source)))
        if len(regions)>_MAX_REGIONS:
            raise ValueError('Planar-region reconstruction supports at most 128 native planar regions.')
    return tuple(regions), len(seams)


def _segment_covered(segment, others, tolerance):
    """Certify a whole straight boundary segment by projected interval union."""
    start,end = segment
    delta = end-start
    length = float(np.linalg.norm(delta))
    axis = delta/length
    spans = []
    for a,b in others:
        # Parallel / collinear in actual 3D, not just projected endpoints.
        offsets = np.stack((a-start,b-start))
        projected = offsets@axis
        if np.max(np.linalg.norm(offsets-projected[:,None]*axis,axis=1))>tolerance:
            continue
        lo,hi = sorted(map(float,projected))
        lo,hi = max(0.,lo),min(length,hi)
        if hi>lo:
            spans.append((lo,hi))
    covered = 0.
    for lo,hi in sorted(spans):
        if lo>covered+tolerance:
            return False
        covered=max(covered,hi)
    return covered>=length-tolerance


def _same_boundary(old,new,tolerance):
    return (all(_segment_covered(segment,new,tolerance) for segment in old)
            and all(_segment_covered(segment,old,tolerance) for segment in new))


def _verify_region(region,face,tolerance,stopped):
    origin,normal = _face_plane(face)
    if (not _same_plane((region.origin,region.normal),(origin,normal),tolerance)
            or not math.isclose(region.area,face.area,rel_tol=1.e-8,abs_tol=tolerance**2)):
        return None
    boundary = tuple(_segment(edge) for edge in face.edges())
    if not _same_boundary(region.boundary,boundary,tolerance):
        return None
    # Native exact overlap checks enforce the trim, including concavity and
    # holes, rather than trusting polygon area and boundary samples alone.
    bound = 0.
    for triangle in region.source_faces:
        if stopped():
            return None
        if not _area_covered(triangle,face,tolerance):
            return None
        for vertex in triangle.vertices():
            bound=max(bound,abs(float((_point(vertex)-origin)@normal)))
    for vertex in face.vertices():
        bound=max(bound,abs(float((_point(vertex)-region.origin)@region.normal)))
    return bound


def _euler(body):
    # A planar trimmed face with h holes has Euler contribution 1-h.
    return len(body.vertices())-len(body.edges())+sum(1-len(face.inner_wires()) for face in body.faces())


def fit_planar_regions(source,limit,*,cancelled=None):
    if type(limit) not in (int,float) or not math.isfinite(limit) or not 1.e-6<=limit<=1.e6:
        raise ValueError(_LIMIT_ERROR)
    stopped=cancelled or (lambda:False)
    if stopped():
        return None
    geometry=source.geometry
    if geometry.triangle_count > MAX_FACETED_TRIANGLES:
        from UI.model.document_mesh_planar_large import fit_large_planar_regions

        return fit_large_planar_regions(source,limit,stopped)
    if geometry.triangle_count<4:
        raise ValueError('Planar-region reconstruction requires at least four triangles.')
    try:
        # Isolated native BRep, checked manifold orientation, source triangle
        # correspondence and positive volume before any seam is removed.
        original=convert_faceted_mesh(geometry,cancelled=stopped)
        if original is None:
            return None
        tolerance=min(_TOLERANCE,limit)
        reviewed=_review_regions(original,tolerance,stopped)
        if reviewed is None:
            return None
        regions,seams=reviewed
        unify=ShapeUpgrade_UnifySameDomain(original.wrapped,True,True,False)
        unify.SetSafeInputMode(True)
        unify.AllowInternalEdges(False)
        unify.SetLinearTolerance(tolerance)
        unify.SetAngularTolerance(_ANGULAR)
        unify.Build()
        if stopped():
            return None
        pieces=tuple(cad.Compound(unify.Shape()).solids())
        if len(pieces)!=1:
            raise ValueError('The planar triangles did not merge into one native solid.')
        result=pieces[0]
        if (not result.is_valid or len(result.shells())!=1
                or len(result.faces())!=len(regions) or len(result.faces())>=len(original.faces())
                or _euler(result)!=_euler(original)
                or not math.isclose(result.volume,original.volume,rel_tol=1.e-8,abs_tol=tolerance**3)
                or not BRepAlgoAPI_Check(result.wrapped,True,True).IsValid()):
            raise ValueError('Planar-region reconstruction did not preserve the reviewed native topology or volume.')
        unmatched=list(result.faces())
        bound=0.
        for region in regions:
            hits=[]
            for i,face in enumerate(unmatched):
                if stopped():
                    return None
                residual=_verify_region(region,face,tolerance,stopped)
                if residual is not None:
                    hits.append((i,residual))
            if len(hits)!=1:
                raise ValueError('A reconstructed planar face did not cover exactly one reviewed connected patch.')
            index,residual=hits[0]
            unmatched.pop(index)
            bound=max(bound,residual)
        if unmatched:
            raise ValueError('The planar reconstruction produced an unreviewed face.')
        # In addition to plane offset, reserve the tolerance used to certify
        # complete bidirectional straight boundaries; never report exact
        # zero for finite precision kernel reconstruction.
        bound += tolerance
        if bound>limit:
            raise MeshFitDeviationError('Planar region',bound,limit)
        return None if stopped() else PlanarRegionFit(result,geometry.triangle_count,len(regions),seams,
                sum(len(face.inner_wires()) for face in result.faces()),bound,original.volume,result.volume)
    except RuntimeError as exc:
        raise ValueError('OpenCascade could not reconstruct the reviewed planar regions.') from exc
