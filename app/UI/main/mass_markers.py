"""Screen-sized Center of Mass glyphs in each native viewport.

The symbol is an annotation rather than a CAD actor: it does not affect Fit,
part opacity, selection or scene bounds. An internal centroid is intentionally
visible through the solid, like other Inspect annotations.
"""
from math import cos, hypot, pi, sin
from weakref import ref

from vtkmodules.vtkCommonCore import vtkCommand, vtkPoints
from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData
from vtkmodules.vtkRenderingCore import vtkActor2D, vtkPolyDataMapper2D


def _paths(paths):
    points, cells = vtkPoints(), vtkCellArray()
    for path in paths:
        cells.InsertNextCell(len(path))
        for x, y in path:
            cells.InsertCellPoint(points.InsertNextPoint(x, y, 0))
    data = vtkPolyData()
    data.SetPoints(points)
    data.SetLines(cells)
    return data


def _shape(scale):
    # A two-tone reticle stays legible against light and dark geometry.
    arc = [(7 * scale * cos(2 * pi * step / 36), 7 * scale * sin(2 * pi * step / 36))
           for step in range(37)]
    stem = [[(0., -11.), (0., 11.)], [(-11., 0.), (11., 0.)]]
    return _paths([arc, *[[(x * scale, y * scale) for x, y in line] for line in stem]])


def _actors(data, scale, preview):
    mapper = vtkPolyDataMapper2D()
    mapper.SetInputData(data)
    ink = ((1., .96, .65) if preview else (.32, .91, 1.))
    pair = []
    for color, width in (((.09, .12, .15), 4.), (ink, 1.6)):
        actor = vtkActor2D()
        actor.SetMapper(mapper)
        actor.SetPickable(False)
        actor.SetUseBounds(False)
        actor.GetProperty().SetColor(*color)
        actor.GetProperty().SetLineWidth(width * scale)
        pair.append(actor)
    return pair


class MassMarkers:
    def __init__(self, plotter, renderers, scale=lambda: 1.):
        self.plotter = plotter
        self.renderers = renderers
        self.scale = scale
        self.points = {}
        self._actors = {}
        self._projected = {}
        self._observer = None
        self._window = None
        self._scale = None
        self._data = None

    def assign(self, points):
        changed = points != self.points
        self.points = dict(points)
        if not self.points:
            if self._observer is not None:
                self._window.RemoveObserver(self._observer)
                self._observer = self._window = None
            self.sync()
            return changed
        if self._observer is None:
            marker = ref(self)
            def before_render(*_):
                if (instance := marker()) is not None:
                    instance.sync()
            self._window = self.plotter.ren_win
            self._observer = self._window.AddObserver(vtkCommand.StartEvent, before_render, -1.)
        self.sync()
        return changed

    def sync(self):
        scale = max(1., float(self.scale())) if self.points else self._scale
        live = set(self.renderers()) if self.points else set()
        keys = {(renderer, identity) for renderer in live for identity in self.points}
        if scale != self._scale:
            self._scale = scale
            self._data = _shape(scale)
            self._clear_actors(set())
        else:
            self._clear_actors(keys)
        self._projected.clear()
        for renderer, identity in sorted(keys, key=lambda key: key[1]):
            point, preview = self.points[identity]
            key = renderer, identity
            actors = self._actors.get(key)
            if actors is None or actors[0] != preview:
                if actors is not None:
                    for actor in actors[1]:
                        renderer.RemoveViewProp(actor)
                pair = _actors(self._data, scale, preview)
                for actor in pair:
                    renderer.AddViewProp(actor)
                self._actors[key] = preview, pair
            else:
                pair = actors[1]
            renderer.SetWorldPoint(*point, 1.)
            renderer.WorldToDisplay()
            x, y, z = renderer.GetDisplayPoint()
            ox, oy = renderer.GetOrigin()
            width, height = renderer.GetSize()
            margin = 12 * scale
            visible = (0. <= z <= 1. and ox + margin <= x <= ox + width - margin
                       and oy + margin <= y <= oy + height - margin)
            if visible:
                self._projected[key] = (x, y, z)
            for actor in pair:
                actor.SetVisibility(visible)
                if visible:
                    actor.SetPosition(x - ox, y - oy)

    def _clear_actors(self, retain):
        for key in self._actors.keys() - retain:
            renderer, _identity = key
            _preview, actors = self._actors.pop(key)
            for actor in actors:
                renderer.RemoveViewProp(actor)

    def pick(self, renderer, x, y):
        """Return the exact 3-D anchor of a visible, non-preview glyph."""
        if not self.points or not renderer.IsInViewport(x, y):
            return None
        self.sync()
        hits = []
        for (pane, identity), (px, py, depth) in self._projected.items():
            point, preview = self.points[identity]
            if pane == renderer and not preview and (distance := hypot(px - x, py - y)) <= 9 * self._scale:
                hits.append((distance, depth, identity, point))
        return min(hits)[3] if hits else None
