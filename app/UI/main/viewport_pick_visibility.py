"""Common Qt/VTK point visibility check for hosted selection guides."""
import numpy as np
from vtkmodules.vtkRenderingCore import vtkCellPicker

from UI.main.bezier_z_drag import project
from UI.main.mesh_cut_face_picker import _temporarily_pickable


def logical_cursor(view):
    width,height=view.ren_win.GetSize()
    logical_width,logical_height=view.width(),view.height()
    if min(width,height,logical_width,logical_height)<=1:
        return None
    x,y=view.iren.get_event_position()
    cursor=np.array((x*logical_width/width,(height-1-y)*logical_height/height))
    return cursor if 0.<=cursor[0]<logical_width and 0.<=cursor[1]<logical_height else None


def visible_world_point(view,manager,point,occluders):
    anchor=project(view,point)
    if anchor is None:
        return False
    width,height=view.ren_win.GetSize()
    logical_width,logical_height=view.width(),view.height()
    if not (0.<=anchor[0]<logical_width and 0.<=anchor[1]<logical_height):
        return False
    px,py=float(anchor[0]*width/logical_width),float(height-1-anchor[1]*height/logical_height)
    renderer=view.renderer
    blocked=getattr(manager,'section_obscures_pick',None)
    if blocked is not None and blocked(renderer,(px,py),point):
        return False
    solids=tuple(actor for actor in occluders if actor is not None and actor.GetVisibility())
    picker=vtkCellPicker()
    picker.SetTolerance(1.e-6)
    picker.PickFromListOn()
    with _temporarily_pickable(solids):
        for actor in solids:
            picker.AddPickList(actor)
        if picker.Pick(px,py,0.,renderer):
            hit=np.asarray(picker.GetPickPosition())
            forward=np.asarray(renderer.GetActiveCamera().GetDirectionOfProjection())
            rounding=max(1.e-7,64.*np.finfo(float).eps*max(np.linalg.norm(point),np.linalg.norm(hit)))
            if float(np.dot(point-hit,forward))>rounding:
                return False
    return True
