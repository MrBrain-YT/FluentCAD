"""One unambiguous vertex on the visibly drawn active mesh-section contour."""
import numpy as np
from pyvista import PolyData

from UI.main.bezier_z_drag import project
from UI.main.viewport_pick_visibility import logical_cursor,visible_world_point


SECTION_ENDPOINT_ACTOR='mesh-section-endpoint-candidates'
_SECTION_VERTEX_LIMIT=128


def choose_screen_vertex(screen,cursor,radius=10.):
    """Only choose one point if the closest screen-space distance is unique."""
    if not screen:
        return None
    ranked=sorted((float(np.linalg.norm(xy-cursor)),i) for i,xy in screen)
    closest,index=ranked[0]
    if closest>radius or len(ranked)>1 and ranked[1][0]-closest<1.:
        return None
    return index


class MeshSectionEndpoints:
    def __init__(self,view):
        self.view=view
        self.points=None
        self.actor=None

    def show(self,points):
        if points is not None:
            points=np.asarray(points,dtype=float)
            if (points.ndim!=2 or points.shape[1]!=3 or not 1<=len(points)<=_SECTION_VERTEX_LIMIT
                    or not np.isfinite(points).all()):
                points=None
        if self.points is None and points is None:
            return
        if self.points is not None and points is not None and np.array_equal(self.points,points):
            return
        self.points=None
        self.actor=None
        self.view.remove_actor(SECTION_ENDPOINT_ACTOR,reset_camera=False,render=False)
        if points is not None:
            self.points=points.copy()
            self.actor=self.view.add_mesh(PolyData(self.points.copy()),name=SECTION_ENDPOINT_ACTOR,
                color='#f7d565',point_size=10,render_points_as_spheres=True,lighting=False,
                pickable=False,reset_camera=False,render=False)
            self.actor.UseBoundsOff()
        self.view.render()

    def pick(self,manager,occluders):
        view=self.view
        if (self.points is None or self.actor is None or not self.actor.GetVisibility()
                or view.actors.get(SECTION_ENDPOINT_ACTOR) is not self.actor):
            return None
        cursor=logical_cursor(view)
        if cursor is None:
            return None
        logical_width,logical_height=view.width(),view.height()
        visible=[]
        for i,point in enumerate(self.points):
            projected=project(view,point)
            if projected is not None and 0.<=projected[0]<logical_width and 0.<=projected[1]<logical_height:
                visible.append((i,projected[:2]))
        index=choose_screen_vertex(visible,cursor)
        if index is None:
            return None
        # Verify the ray through the exact marker, not merely the cursor nearby.
        return index if visible_world_point(view,manager,self.points[index],occluders) else None
