"""Temporary, non-pickable component origin and sketch projection markers."""
import math

import build123d as cad
import pyvista as pv

from UI.model.sketch_component_origin import project_origin_point


def preview_plane(manager, graph, sketch_id):
    if graph is not None and sketch_id is not None:
        return getattr(graph.results.get(sketch_id), 'plane', None)
    # A new unsaved sketch already has a live drawing frame, but no Timeline
    # result. Reading it here does not promote or write that sketch.
    try:
        return cad.Plane(origin=tuple(manager.active_center), x_dir=tuple(manager.u_axis),
                         z_dir=tuple(manager.active_normal))
    except (AttributeError, TypeError, ValueError):
        return None


class SketchOriginPreview:
    def __init__(self, manager, plane):
        self.manager = manager
        self.plotter = manager.plotter
        self.renderer = getattr(manager, 'highlight_renderer', None)
        self.plane = plane
        self.current = None
        self.markers = []

    def _clear(self):
        if self.renderer is not None:
            for actor in self.markers:
                self.renderer.RemoveActor(actor)
        had_markers = bool(self.markers)
        self.markers.clear()
        self.current = None
        return had_markers

    def close(self):
        if (self._clear() and self.plotter is not None and self.manager.plotter is self.plotter
                and not getattr(self.plotter, '_closed', False)):
            self.plotter.render()

    def show(self, world):
        if world is None or self.plane is None or self.renderer is None or self.plotter is None:
            self.close()
            return
        origin = tuple(world)
        if len(origin) != 3 or not all(math.isfinite(value) for value in origin):
            self.close()
            return
        if origin == self.current:
            return
        if (getattr(self.plotter, '_closed', False) or self.manager.plotter is not self.plotter
                or self.manager.highlight_renderer is not self.renderer):
            self.close()
            return
        self._clear()
        point = tuple(project_origin_point(self.plane, origin))
        if math.dist(origin, point) > 1.e-7:
            self.markers.append(self.manager._highlight_geometry(pv.Line(origin, point), '#f2ce65', opacity=.7, width=2.))
            self.markers.append(self.manager._highlight_geometry(pv.PolyData([origin]), '#f2ce65', size=11.))
        self.markers.append(self.manager._highlight_geometry(pv.PolyData([point]), '#55dbcc', size=13.))
        self.current = origin
        self.plotter.render()
