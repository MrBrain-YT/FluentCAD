"""Read-only local mobility witnesses from a solved sketch Jacobian."""

from dataclasses import dataclass
import math

import build123d as cad
import numpy as np

from UI.model.parametric_sketch import circle_radius_name
from UI.model.sketch_relation_review import _sketch_feature, _state

MAX_WITNESSES = 120
POINT_COLOR = '#f1b35a'
RADIUS_COLOR = '#42d4b8'


@dataclass(frozen=True)
class MobilityWitness:
    name: str
    family: str
    point: tuple
    directions: tuple
    radius: float = 0.
    entity_index: int | None = None

    @property
    def key(self):
        return self.family,self.name


def sketch_mobility(state,entities,visible_points,visible_circles,*,points=True,radii=True):
    """Return local motion hints; no change of constraints or selection."""
    if state.status == 'conflict':
        return ()
    result = []
    if points:
        for name in sorted(set(visible_points)&state.point_directions.keys()):
            hint = state.point_directions[name]
            result.append(MobilityWitness(name,'point',tuple(state.points[name]),hint))
    if radii:
        for index in sorted({i for i in visible_circles if type(i) is int and 0 <= i < len(entities)}):
            entity = entities[index]
            center, radius = entity.get('center'),circle_radius_name(index)
            if (entity.get('type')!='circle' or center not in state.points or radius not in state.movable_radii
                    or radius not in state.radii or not math.isfinite(state.radii[radius])
                    or state.radii[radius] <= 1.e-7):
                continue
            result.append(MobilityWitness(radius,'radius',tuple(state.points[center]),((.8,.6),),
                                          state.radii[radius],index))
    return tuple(result)


def _arrow_segments(point,direction,size):
    side = np.array([-direction[1],direction[0]])
    a,b = point-direction*size,point+direction*size
    segments = [(a,b)]
    for tip,facing in ((a,-direction),(b,direction)):
        tail = tip-facing*(size*.35)
        segments.extend(((tip,tail+side*(size*.2)),(tip,tail-side*(size*.2))))
    return segments


def witness_segments(witness,size):
    """The glyph describes local direction, not a displacement command."""
    if not math.isfinite(size) or size <= 0.:
        return ()
    result = []
    origin = np.asarray(witness.point)
    size = min(size, .27*witness.radius) if witness.family == 'radius' else size
    for axis in witness.directions:
        u = np.asarray(axis)
        p = origin+witness.radius*u if witness.family == 'radius' else origin
        result.extend(_arrow_segments(p,u,size))
    return tuple(result)


class SketchFreedomSession:
    command = 'inspect_sketch_freedom'

    def __init__(self,manager):
        self.manager = manager
        self.graph = manager.history_edit_graph
        self.sketch_id = manager.history_edit_id
        self.baseline = self.graph.to_data()
        self.state = _state(self.graph,self.sketch_id)
        self.entities = _sketch_feature(self.graph,self.sketch_id).parameters.get('entities',[])
        self.options = ()
        self.preview = []
        self.remaining = 0
        self.include_points = True
        self.include_radii = True
        self.selected_only = False
        self.focus = None
        self.closed = False
        self.drawn_size = None

    def current(self):
        m = self.manager
        return (not self.closed and m.sketch_modifier is self and m.sketch_editing
                and m.history_edit_id == self.sketch_id and m.history_edit_graph is self.graph
                and self.graph.to_data() == self.baseline)

    def options_for(self,*,points,radii,selected_only):
        self.clear_preview()
        self.include_points,self.include_radii,self.selected_only = points,radii,selected_only
        self.focus = None
        if not self.current():
            self.options,self.remaining = (),0
            return self.options
        m = self.manager
        names = {name for name, actor in m.history_point_actors.items() if actor.GetVisibility()}
        curves = {index for actor,(index,_,kind,_) in m.history_segment_actors.items()
                  if 0 <= index < len(self.entities) and actor.GetVisibility()
                  and self.entities[index].get('type') == 'circle'}
        if selected_only:
            named = set(m._selected_sketch_points())
            ids = {m.history_segment_actors[a][0] for a in m._selected_sketch_segment_actors()}
            names.intersection_update(named)
            curves.intersection_update(ids)
        witnesses = sketch_mobility(self.state,self.entities,names,curves,points=points,radii=radii)
        self.options = witnesses[:MAX_WITNESSES]
        self.remaining = len(witnesses)-len(self.options)
        self._draw()
        return self.options

    def focus_on(self,witness):
        self.clear_preview()
        self.focus = witness if witness in self.options else None
        self._draw()

    def _glyph_size(self):
        camera = self.manager.plotter.camera
        height = max(1,self.manager.plotter.window_size[1])
        if camera.GetParallelProjection():
            value = camera.parallel_scale
        else:
            value = camera.distance * math.tan(math.radians(camera.view_angle/2))
        return min(1.e3,max(1.e-5,value*24./height))

    def _draw(self):
        if self.preview or not self.options or not self.current():
            return
        manager = self.manager
        length = self._glyph_size()
        self.drawn_size = length
        drawn = (self.focus,) if self.focus is not None else self.options
        polylines = {'point': [], 'radius': []}
        for witness in drawn:
            for a,b in witness_segments(witness,length):
                first,last = (manager.get_global_pos_in_sketch(p) for p in (a,b))
                polylines[witness.family].extend((first,last))
        from pyvista import line_segments_from_points
        for family,points in polylines.items():
            if points:
                color = POINT_COLOR if family=='point' else RADIUS_COLOR
                actor = manager.plotter.add_mesh(line_segments_from_points(np.asarray(points)),color=color,
                                                  line_width=3.,pickable=False,reset_camera=False,render=False)
                manager._offset_sketch_stroke(actor)
                self.preview.append(actor)
        manager.plotter.render()

    def clear_preview(self):
        if self.preview:
            for actor in self.preview:
                self.manager.plotter.remove_actor(actor,render=False)
            self.preview.clear()
            self.manager.plotter.render()

    def close(self):
        self.closed = True
        self.clear_preview()

    def refresh_preview(self):
        self.clear_preview()
        self._draw()

    def hover(self):
        if self.preview and self.drawn_size is not None and self.current():
            value = self._glyph_size()
            if abs(value-self.drawn_size) > .05*self.drawn_size:
                self.refresh_preview()
                return
        self._draw()


    def apply(self):
        return False

    def confirm(self):
        return False
