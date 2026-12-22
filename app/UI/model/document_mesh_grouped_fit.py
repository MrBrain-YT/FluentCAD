"""Reconstruct native planar faces respecting explicitly authored mesh groups.

Grouping is a topological boundary, not a geometric assertion. A group that
crosses a physical crease or has disconnected islands is split into distinct
connected native faces, while adjacent coplanar groups never get merged
silently. A verified correspondence reports every original triangle.
"""
from collections import Counter,defaultdict
from dataclasses import dataclass
import math

import numpy as np

from UI.model.document_mesh_axial import _LIMIT_ERROR
from UI.model.document_mesh_planar_large import MAX_PLANAR_TRIANGLES,fit_large_planar_regions


@dataclass(frozen=True)
class GroupFace:
    group: int
    face_index: int
    triangle_count: int
    area: float


@dataclass(frozen=True)
class GroupedPlanarFit:
    solid: object
    source_triangles: int
    planar_faces: int
    removed_seams: int
    openings: int
    surface_bound: float
    mesh_volume: float
    solid_volume: float
    groups: tuple[GroupFace,...]

    @property
    def group_count(self):
        return len({entry.group for entry in self.groups})

    def group_summary(self):
        """Stable row order by source group; exact triangle and face totals."""
        rows=defaultdict(list)
        for record in self.groups:
            rows[record.group].append(record)
        return tuple((group,len(items),sum(item.triangle_count for item in items),
                      sum(item.area for item in items))
                     for group,items in sorted(rows.items()))


def fit_grouped_planar_regions(source,limit,*,cancelled=None):
    if type(limit) not in (int,float) or not math.isfinite(limit) or not 1.e-6<=limit<=1.e6:
        raise ValueError(_LIMIT_ERROR)
    stopped=cancelled or (lambda:False)
    if stopped():
        return None
    if not 4<=source.geometry.triangle_count<=MAX_PLANAR_TRIANGLES:
        raise ValueError('Grouped planar reconstruction supports 4–20,000 triangles.')
    labels=source.group_labels
    if len(labels)!=source.geometry.triangle_count:
        raise ValueError('Generate or assign mesh face groups before using grouped planar reconstruction.')
    expected=Counter(map(int,labels))
    reconstructed=fit_large_planar_regions(source,limit,stopped,labels=labels,return_mapping=True)
    if reconstructed is None:
        return None
    fit,mapping=reconstructed
    counts=Counter()
    records=[]
    for native_index,group,triangles,area in mapping:
        if stopped():
            return None
        counts[group]+=triangles
        records.append(GroupFace(group,native_index,triangles,area))
    faces=tuple(fit.solid.faces())
    if (counts!=expected or len(records)!=len(faces) or {record.face_index for record in records}!=set(range(len(faces)))
            or any(not math.isclose(faces[record.face_index].area,record.area,rel_tol=1.e-8,abs_tol=1.e-8)
                   for record in records)):
        raise ValueError('The native face mapping did not preserve all original mesh group triangles.')
    # The source mesh areas are exact planar triangle sums, independently
    # compare all native mapped group areas to the original triangle labels.
    a,b,c=source.geometry.points[source.geometry.faces].transpose(1,0,2)
    areas=np.linalg.norm(np.cross(b-a,c-a),axis=1)/2.
    native_areas=defaultdict(float)
    for record in records:
        native_areas[record.group]+=record.area
    for group in expected:
        if not math.isclose(native_areas[group],float(areas[labels==group].sum()),rel_tol=1.e-8,abs_tol=1.e-8):
            raise ValueError('A native planar group did not preserve its complete source triangle area.')
    return GroupedPlanarFit(fit.solid,fit.source_triangles,fit.planar_faces,fit.removed_seams,fit.openings,
                            fit.surface_bound,fit.mesh_volume,fit.solid_volume,tuple(records))
