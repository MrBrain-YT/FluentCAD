"""Non-selectable, transient curvature display for one planar sketch spline."""
from dataclasses import replace

import pyvista as pv

from UI.main.comb_overlay import comb_geometry
from UI.model.sketch_spline_comb import SPLINE_COMB_TYPES, sketch_spline_comb
from UI.model.surface_analysis import CombSettings


SKETCH_COMB_ACTOR = 'sketch_curvature_comb_overlay'


def spline_key(entity):
    if entity.get('type') in ('line_blend', 'curve_blend'):
        from UI.model.sketch_projection_curves import sketch_curve_name

        return 'blend', sketch_curve_name(entity, 0)
    points = entity.get('points', ())
    if entity.get('type') in SPLINE_COMB_TYPES and points and all(isinstance(point, str) for point in points):
        return entity['type'], tuple(points)
    return None


class SketchCombOverlay:
    def __init__(self, plotter):
        self.plotter = plotter
        self.settings = CombSettings()
        self.target = None
        self.actor = None
        self._source = None
        self._sample_count = None
        self._samples = ()
        self._style = None

    def clear(self):
        changed = self.actor is not None
        if changed:
            self.plotter.remove_actor(self.actor, render=False)
        self.actor = self.target = self._source = self._sample_count = self._style = None
        self._samples = ()
        return changed

    def show(self, sketch_id, sketch, index):
        key = (spline_key(sketch.entities[index])
               if type(index) is int and 0 <= index < len(sketch.entities) else None)
        if key is None or sum(spline_key(item) == key for item in sketch.entities) != 1:
            raise ValueError('Select one identifiable planar spline.')
        self.target = sketch_id, key
        self._source = None
        try:
            return self.refresh(sketch_id, sketch)
        except ValueError:
            self.clear()
            raise

    def configure(self, sketch_id, sketch, **values):
        previous = self.settings
        self.settings = replace(previous, **values)
        try:
            return self.refresh(sketch_id, sketch)
        except ValueError:
            self.settings = previous
            raise

    def refresh(self, sketch_id, sketch):
        if self.target is None:
            return False
        if sketch is None or self.target[0] != sketch_id:
            return self.clear()
        styled = self.settings.scale_mm2, self.settings.flip
        if self._source is not sketch or self._sample_count != self.settings.count:
            indices = [index for index, entity in enumerate(sketch.entities) if spline_key(entity) == self.target[1]]
            if len(indices) != 1:
                return self.clear()
            samples = sketch_spline_comb(sketch, indices[0], self.settings.count)
            self._source = sketch
            self._sample_count = self.settings.count
            self._samples = samples
            self._style = None
        changed = False
        if self._style != styled:
            mesh = comb_geometry(self._samples, self.settings, include_baseline=False)
            if mesh.GetNumberOfCells() == 0:
                raise ValueError('Curvature is not defined along the selected spline spans.')
            if self.actor is None:
                self.actor = self.plotter.add_mesh(pv.wrap(mesh), name=SKETCH_COMB_ACTOR, color='#1a87bf',
                                                   line_width=2., lighting=False, render=False,
                                                   reset_camera=False, pickable=False)
                self.actor.UseBoundsOff()
                mapper = self.actor.GetMapper()
                mapper.SetResolveCoincidentTopologyToPolygonOffset()
                mapper.SetRelativeCoincidentTopologyLineOffsetParameters(-2., -4.)
            else:
                self.actor.GetMapper().SetInputData(mesh)
            self._style = styled
            changed = True
        if self.plotter.actors.get(SKETCH_COMB_ACTOR) is not self.actor:
            self.plotter.add_actor(self.actor, name=SKETCH_COMB_ACTOR, reset_camera=False,
                                   pickable=False, render=False)
            changed = True
        return changed
