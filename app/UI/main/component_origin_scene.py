"""Nonselectable component origin geometry owned by the active document."""

import numpy as np
import pyvista as pv

from UI.model.component_origin_frame import ComponentOriginFrames
from UI.model.component_graph import hidden_component_occurrences


_COLORS = {'point': '#f0ce60', 'X': '#dd675c', 'Y': '#59b471', 'Z': '#588ad4',
           'XY': '#588ad4', 'XZ': '#59b471', 'YZ': '#dd675c'}
_AXES = 'XYZ'


def origin_mesh(pose, element, length):
    origin = np.asarray(tuple(pose.position))
    matrix = pose.wrapped.Transformation()
    basis = {axis: np.asarray([matrix.Value(row, col) for row in (1, 2, 3)])
             for col, axis in enumerate(_AXES, 1)}
    if element == 'point':
        return pv.PolyData(origin.reshape((1, 3)))
    if element in basis:
        return pv.Line(origin, origin + length * basis[element])
    u, v = (0.32 * length * basis[key] for key in element)
    points = np.asarray([origin - u - v, origin + u - v, origin + u + v, origin - u + v])
    return pv.PolyData(points, np.array([4, 0, 1, 2, 3]))


class ComponentOriginScene:
    def __init__(self):
        self.manager = None
        self.plotter = None
        self.graph = None
        self.results = None
        self.index = ComponentOriginFrames(None)
        self.actors = {}
        self._display = None

    def sync_index(self, manager):
        graph = manager.parametric_graph
        results = graph.results if graph is not None else None
        if self.manager is not manager or self.graph is not graph or self.results is not results:
            self.graph, self.results, self.manager = graph, results, manager
            self.index = ComponentOriginFrames(graph)
            self._display = None
        return self.index

    def clear(self):
        plotter = self.plotter
        if plotter is not None and not getattr(plotter, '_closed', False):
            for actor in self.actors.values():
                plotter.remove_actor(actor, render=False)
        self.actors.clear()
        self._display = None

    def sync(self, manager, flags, hidden):
        index = self.sync_index(manager)
        plotter = manager.plotter
        if plotter is not self.plotter:
            self.clear()
            self.plotter = plotter
        excluded = hidden_component_occurrences(index.records, hidden)
        stamp = tuple((identity, tuple(parts)) for identity, parts in flags.items()
                      if identity not in excluded and index.display_frame(identity) is not None)
        if stamp == self._display or plotter is None:
            return False
        changed = bool(self.actors)
        self.clear()
        if not any(elements for _, elements in stamp):
            self._display = stamp
            return changed
        part = manager.current_part
        # This is only the screen decoration scale. Use the already computed
        # viewport extent instead of cleaning and traversing the exact B-rep.
        mesh = getattr(manager, '_canonical_body_mesh', None)
        amplitude = (mesh.GetLength() if mesh is not None and part is not None else
                     part.bounding_box().diagonal if part is not None else 24.)
        length = max(3., min(80., amplitude * .22))
        for identity, elements in stamp:
            frame = index.display_frame(identity)
            for element in elements:
                actor = plotter.add_mesh(origin_mesh(frame, element, length), color=_COLORS[element],
                                         name=f'component-origin-{identity}-{element}', pickable=False,
                                         reset_camera=False, render=False, lighting=False, point_size=10,
                                         line_width=3, opacity=.28 if len(element) == 2 else 1.)
                actor.UseBoundsOff()
                manager.object_visibility.set(actor, 'origin', True)
                self.actors[identity, element] = actor
                changed = True
        self._display = stamp
        return changed
