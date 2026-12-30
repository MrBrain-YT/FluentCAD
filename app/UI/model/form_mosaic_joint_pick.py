"""Map rendered mosaic cells to witnessed native joints without guessing chart IDs."""
from dataclasses import dataclass
import math

import numpy as np
from vtkmodules.util.numpy_support import vtk_to_numpy

from UI.model.form_mosaic_joint_edit import native_mosaic_joint
from UI.model.form_plane_mosaic import FORM_MOSAIC_KIND
from UI.model.surface_body import SewnSurfaceBody


@dataclass(frozen=True,slots=True)
class JointScreenWitness:
    choice: int
    distance: float
    world: tuple


class MosaicJointPickMap:
    def __init__(self,source,joints):
        native=source.native
        if (type(native) is not SewnSurfaceBody or native.operation!=FORM_MOSAIC_KIND or not native.shell.is_valid
                or not 2<=len(native.source_ids)<=16 or len(native.source_faces)!=len(native.source_ids)
                or len(set(native.source_ids))!=len(native.source_ids)):
            raise ValueError('The displayed mosaic does not identify its original charts.')
        self.source=source
        faces=tuple(native.shell.faces())
        if len(faces)!=len(native.source_ids):
            raise ValueError('The displayed mosaic does not identify its original charts.')
        provenance=tuple(tuple(key for key,original in zip(native.source_ids,native.source_faces,strict=True)
                               if original.is_same(face)) for face in faces)
        if any(len(ids)!=1 for ids in provenance) or len({ids[0] for ids in provenance})!=len(faces):
            raise ValueError('The displayed mosaic does not identify its original charts.')
        self.face_sources=tuple(ids[0] for ids in provenance)
        mesh=source.mesh
        cells=mesh.GetCellData().GetArray('face_id') if mesh is not None else None
        if (cells is None or cells.GetNumberOfComponents()!=1 or cells.GetNumberOfTuples()!=mesh.GetNumberOfCells()):
            raise ValueError('The displayed mosaic does not have a certified face map.')
        ids=vtk_to_numpy(cells)
        if ids.dtype.kind not in 'iu' or set(ids.tolist())!=set(range(len(faces))):
            raise ValueError('The displayed mosaic does not have a certified face map.')
        self.ids=ids.copy();self.mesh_time=mesh.GetMTime()
        self.joints={index:(joint,native_mosaic_joint(native,joint)) for index,joint in joints.items()}

    def current(self,source):
        return self.source.corresponds(source) and self.source.mesh.GetMTime()==self.mesh_time

    def owner(self,cell):
        if not 0<=cell<len(self.ids):return None
        return self.face_sources[int(self.ids[cell])]

    def pick(self,cell,cursor,hit_world,project,world_per_pixel,*,tolerance):
        """Owner- and depth-bounded selection of a projected native joint.

        A hit on an adjacent original chart owns the seam/corner, but no
        other coincident projected joint is eligible. A world-space bound
        derived from local view scale prevents selecting a deep edge solely
        because it projects under the pointer. Reject screen ties.
        """
        owner=self.owner(cell)
        if owner is None or not math.isfinite(world_per_pixel) or world_per_pixel<=0. or not math.isfinite(tolerance) or tolerance<=0.:
            return None
        cursor=np.asarray(cursor,dtype=float);hit=np.asarray(hit_world,dtype=float)
        if cursor.shape!=(2,) or hit.shape!=(3,) or not np.isfinite(cursor).all() or not np.isfinite(hit).all():return None
        by_kind={'junction':[],'seam':[]}
        bound=max(1.e-5,2.*tolerance*world_per_pixel)
        for index,(joint,shape) in self.joints.items():
            if owner not in {key for key,_ in joint.owners}:continue
            if joint.kind=='junction':
                point=np.asarray(tuple(shape.center()),dtype=float)
                screen=np.asarray(project(point),dtype=float)
                if screen.shape!=(3,) or not np.isfinite(screen).all() or not 0.<=screen[2]<=1.:continue
                distance=float(np.linalg.norm(screen[:2]-cursor))
            else:
                count=max(65,min(257,int(shape.length*12)+2))
                points=np.asarray([tuple(shape.position_at(t)) for t in np.linspace(0.,1.,count)],dtype=float)
                screens=np.asarray([project(p) for p in points],dtype=float)
                if screens.shape!=(count,3) or not np.isfinite(screens).all():continue
                valid=(screens[:-1,2]>=0.) & (screens[:-1,2]<=1.) & (screens[1:,2]>=0.) & (screens[1:,2]<=1.)
                start=screens[:-1,:2];delta=np.diff(screens[:,:2],axis=0)
                denom=np.sum(delta*delta,axis=1)
                frac=np.clip(np.divide(np.sum((cursor-start)*delta,axis=1),denom,out=np.zeros_like(denom),where=denom>1.e-12),0.,1.)
                nearest=np.linalg.norm(start+frac[:,None]*delta-cursor,axis=1)
                nearest[~valid]=np.inf
                segment=int(np.argmin(nearest));distance=float(nearest[segment])
                point=points[segment]+frac[segment]*(points[segment+1]-points[segment])
            if distance<=tolerance and np.linalg.norm(point-hit)<=bound:
                by_kind[joint.kind].append(JointScreenWitness(index,distance,tuple(point)))
        # Prefer an actual junction within the click tolerance over its seams.
        for kind in ('junction','seam'):
            hits=sorted(by_kind[kind],key=lambda item:item.distance)
            if not hits:continue
            if len(hits)>1 and hits[1].distance-hits[0].distance<max(1.,tolerance*.2):return None
            return hits[0].choice
        return None
