"""Choose two orthogonal full sheet edges without editing selection or geometry."""
import numpy as np
import pyvista as pv

from UI.main.bezier_z_drag import project,viewport_ray
from UI.main.mesh_cut_face_picker import mesh_cut_face_at_cursor
from UI.main.viewport_pick_visibility import logical_cursor,visible_world_point
from UI.model.sheet_edge_flange import flat_edge_side


CORNER_EDGE_GUIDE='sheet-corner-relief-reference-edge'
_AMBIGUITY_PX=1.
_HIT_RADIUS_PX=10.


def _closest_on_screen(cursor,a,b):
    vector=b-a
    squared=float(vector@vector)
    if squared<=4.:
        return None
    ratio=np.clip(float((cursor-a)@vector)/squared,0.,1.)
    return a+ratio*vector


def _closest_world(view,screen,edge):
    result=viewport_ray(view,screen)
    if result is None:
        return None
    begin,end=(np.asarray(tuple(edge.position_at(t))) for t in (0.,1.))
    axis=end-begin
    origin,ray=result
    along=float(axis@ray)
    denom=float(axis@axis)-along**2
    if denom<=1.e-10:
        return None
    gap=origin-begin
    parameter=(float(axis@gap)-along*float(ray@gap))/denom
    return begin+np.clip(parameter,0.,1.)*axis


class SheetOuterEdgePicker:
    def __init__(self,manager,target,sketch,base_parameters):
        self.manager=manager
        self.view=manager.plotter
        self.target_faces=tuple(target.faces())
        allowed=[]
        for edge in target.edges():
            try:
                allowed.append((flat_edge_side(sketch,base_parameters,edge),edge))
            except ValueError:
                continue
        self.allowed=tuple(allowed)

    def hit(self,occluders):
        try:
            witness=mesh_cut_face_at_cursor(self.manager,occluders)
        except ValueError:
            return None
        active=self.manager.current_part.faces()[witness.index]
        if not any(active.is_same(face) for face in self.target_faces):
            return None
        cursor=logical_cursor(self.view)
        if cursor is None:
            return None
        face_edges=tuple(active.edges())
        hits=[]
        for side,edge in self.allowed:
            if not any(edge.is_same(candidate) for candidate in face_edges):
                continue
            start,end=(project(self.view,tuple(edge.position_at(t))) for t in (0.,1.))
            if start is None or end is None:
                continue
            closest=_closest_on_screen(cursor,start[:2],end[:2])
            if closest is not None:
                hits.append((float(np.linalg.norm(closest-cursor)),side,edge,closest))
        hits.sort(key=lambda hit:hit[0])
        if (not hits or hits[0][0]>_HIT_RADIUS_PX
                or len(hits)>1 and hits[1][0]-hits[0][0]<_AMBIGUITY_PX):
            return None
        _,side,edge,screen=hits[0]
        point=_closest_world(self.view,screen,edge)
        if point is None or not visible_world_point(self.view,self.manager,point,(witness.actor,*occluders)):
            return None
        return side,edge

class SheetCornerScenePick(SheetOuterEdgePicker):
    def __init__(self,*args):
        super().__init__(*args)
        self.first=None
        self.guide=None

    def clear(self):
        self.first=None
        if self.guide is not None:
            self.view.remove_actor(self.guide,reset_camera=False,render=False)
            self.guide=None
            self.view.render()

    def choose(self,side,edge):
        if self.first is None:
            points=np.asarray([tuple(edge.position_at(t)) for t in (0.,1.)])
            self.guide=self.view.add_mesh(pv.lines_from_points(points),name=CORNER_EDGE_GUIDE,color='#f5cb6b',
                                          pickable=False,reset_camera=False,render=False,line_width=5)
            self.guide.UseBoundsOff()
            self.view.render()
            self.first=side
            return None
        if self.first[0]==side[0]:
            raise ValueError('Choose an outside edge perpendicular to the first edge.')
        x,y=(self.first,side) if self.first.startswith('x') else (side,self.first)
        self.clear()
        return f'{x}/{y}'
