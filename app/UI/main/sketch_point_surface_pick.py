"""One explicitly chosen target feature, rendered for face picking only."""
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.sketch_projection_support import projection_support_shape


class PointSurfaceFacePick:
    def __init__(self, manager):
        self.manager = manager
        self.target = self.result = self.actor = self.mesh = None

    def begin(self, feature_id, result):
        self.close()
        shape = projection_support_shape(result)
        if shape is None:
            raise ValueError('The selected target no longer has a pickable face.')
        mesh = b123d_to_pro_mesh(shape)
        self.actor = self.manager.plotter.add_mesh(mesh, color='#8498b2', opacity=.32,
                                                   pickable=True, reset_camera=False, render=False)
        self.actor.UseBoundsOff()
        self.target, self.result, self.mesh = feature_id, result, mesh

    def face_at_pointer(self, result):
        if self.actor is None or self.result is not result:
            return None
        picker = self.manager._pick_actor([self.actor], tolerance=.0005)
        if (picker is None or picker.GetActor() != self.actor
                or not 0 <= picker.GetCellId() < self.mesh.n_cells):
            return None
        return int(self.mesh.cell_data['face_id'][picker.GetCellId()])

    def close(self):
        if self.actor is not None:
            self.manager.plotter.remove_actor(self.actor, render=False)
        self.target = self.result = self.actor = self.mesh = None


def _in_viewport(position, origin, size):
    return all(low <= coordinate < low + extent for coordinate, low, extent in zip(position, origin, size, strict=True))


class NamedSketchPointPick:
    """Explicit foreground markers; a pixel collision is never decided by depth."""

    def __init__(self, manager):
        self.manager = manager
        self.source = self.result = self.renderer = None
        self.markers = {}
        self.positions = {}
        self.highlighted = None

    def begin(self, source, result, positions):
        from pyvista import PolyData

        self.close()
        if not positions:
            raise ValueError('The selected sketch has no standalone named points.')
        self.source, self.result = source, result
        self.renderer = self.manager._viewport_overlay_renderer()
        self.positions = positions
        try:
            for name, position in positions.items():
                actor = self.manager._highlight_geometry(PolyData([position]), '#e4b85c', size=11. * self.scale())
                self.manager.highlight_renderer.RemoveActor(actor)
                self.renderer.AddActor(actor)
                self.markers[name] = actor
        except (ValueError, RuntimeError):
            self.close()
            raise

    def scale(self):
        scale = getattr(self.manager.plotter, 'devicePixelRatioF', lambda: 1.)()
        return max(1., min(float(scale), 4.))

    def candidates(self, result):
        from math import isfinite

        if self.renderer is None or self.result is not result:
            return ()
        # Existing foreground renderer shares the scene camera and viewport.
        # Its displayed dots remain deliberately visible through other geometry.
        renderer = self.manager._viewport_overlay_renderer()
        px, py = self.manager.plotter.iren.get_event_position()
        origin, size = renderer.GetOrigin(), renderer.GetSize()
        if not _in_viewport((px, py), origin, size):
            return ()
        radius_squared = (8. * self.scale()) ** 2
        names = []
        for name, position in self.positions.items():
            renderer.SetWorldPoint(*position, 1.)
            renderer.WorldToDisplay()
            x, y, depth = renderer.GetDisplayPoint()
            if (isfinite(x) and isfinite(y) and 0. <= depth <= 1.
                    and _in_viewport((x, y), origin, size)
                    and (x-px)**2+(y-py)**2 <= radius_squared):
                names.append(name)
        return tuple(names)

    def shade(self, names):
        from pyvista import Color

        selected = tuple(names)
        if selected == self.highlighted:
            return False
        for name, actor in self.markers.items():
            emphasis = name in selected
            color = '#ff806b' if emphasis and len(selected) > 1 else '#ffe6a4' if emphasis else '#e4b85c'
            actor.GetProperty().SetColor(*Color(color).float_rgb)
            actor.GetProperty().SetPointSize((15. if emphasis else 11.) * self.scale())
        self.highlighted = selected
        return True

    def close(self):
        if self.renderer is not None:
            for actor in self.markers.values():
                self.renderer.RemoveActor(actor)
        self.markers.clear()
        self.positions = {}
        self.highlighted = None
        self.source = self.result = self.renderer = None
