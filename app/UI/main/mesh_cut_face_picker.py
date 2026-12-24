"""Prove a visible planar CAD face for a hosted mesh-plane tool."""
from contextlib import contextmanager
from dataclasses import dataclass

import numpy as np
from vtkmodules.vtkRenderingCore import vtkCellPicker

from UI.model.document_mesh_cut import DatumCutFrame
from UI.model.texture_placement import exact_texture_hit


@dataclass(frozen=True)
class CutFaceWitness:
    part: object
    actor: object
    mesh: object
    mesh_time: int
    index: int
    frame: DatumCutFrame

    def current(self, manager):
        actor=manager.plotter.actors.get('main_part')
        if (manager.current_part is not self.part or actor is not self.actor
                or not actor.GetVisibility() or not actor.GetMatrix().IsIdentity()):
            return False
        mesh=actor.GetMapper().GetInput()
        return mesh==self.mesh and mesh.GetMTime()==self.mesh_time


@contextmanager
def _temporarily_pickable(actors):
    flags=[(actor,actor.GetPickable()) for actor in actors if actor is not None and actor.GetVisibility()]
    try:
        for actor,old in flags:
            if not old:
                actor.SetPickable(True)
        yield
    finally:
        for actor,old in flags:
            if not old:
                actor.SetPickable(False)


def _ray_ends(renderer,x,y):
    result=[]
    for depth in (0.,1.):
        renderer.SetDisplayPoint(float(x),float(y),depth)
        renderer.DisplayToWorld()
        coord=np.asarray(renderer.GetWorldPoint(),dtype=float)
        if abs(coord[3])<=1.e-14 or not np.isfinite(coord).all():
            raise ValueError('The selected planar face is outside the visible viewport.')
        result.append(coord[:3]/coord[3])
    return result


def mesh_cut_face_at_cursor(manager, occluders=(), *, display_position=None):
    """Use the first visible actor, then certify native planarity and ray location."""
    part=manager.current_part
    plotter=manager.plotter
    actor=plotter.actors.get('main_part')
    if part is None or actor is None or not actor.GetVisibility() or not actor.GetMatrix().IsIdentity():
        raise ValueError('Choose a visible planar CAD face.')
    mapper=actor.GetMapper()
    mesh=mapper.GetInput()
    labels=None if mesh is None else mesh.GetCellData().GetArray('face_id')
    if labels is None:
        raise ValueError('Choose a visible planar CAD face.')
    mesh_time=mesh.GetMTime()
    x,y=plotter.iren.get_event_position() if display_position is None else display_position
    renderer=plotter.renderer
    picker=vtkCellPicker()
    picker.SetTolerance(.0005)
    with _temporarily_pickable((actor,*occluders)):
        if not picker.Pick(x,y,0.,renderer) or picker.GetActor()!=actor:
            raise ValueError('Choose a visible planar CAD face.')
    picked_world=picker.GetPickPosition()
    obscures=getattr(manager,'section_obscures_pick',None)
    if obscures is not None and obscures(renderer,(x,y),picked_world):
        raise ValueError('Choose a visible planar CAD face.')
    cell=picker.GetCellId()
    if not 0<=cell<labels.GetNumberOfTuples():
        raise ValueError('Choose a visible planar CAD face.')
    index=int(labels.GetValue(cell))
    faces=part.faces()
    if not 0<=index<len(faces):
        raise ValueError('The displayed planar face no longer matches the CAD body.')
    face=faces[index]
    frame=DatumCutFrame.from_planar_face(face)
    if frame is None:
        raise ValueError('A curved face cannot define this plane.')
    near,far=_ray_ends(renderer,x,y)
    try:
        exact_texture_hit(face,near,far,picked_world,tolerance=.03)
    except ValueError as error:
        raise ValueError('Choose a visible planar CAD face.') from error
    witness=CutFaceWitness(part,actor,mesh,mesh_time,index,frame)
    if not witness.current(manager):
        raise ValueError('The displayed planar face no longer matches the CAD body.')
    return witness
