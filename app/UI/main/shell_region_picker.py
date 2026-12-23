"""Clipping- and depth-aware picks for normally non-pickable native surfaces."""
from vtkmodules.vtkRenderingCore import vtkCellPicker


class SurfaceActorPicker:
    def __init__(self, manager):
        self.manager = manager
        self.picker = vtkCellPicker()
        self.picker.SetTolerance(.0005)
        self.picker.PickFromListOn()

    @staticmethod
    def _opaque(actor):
        return (actor is not None and actor.GetVisibility()
                and actor.GetProperty().GetOpacity() >= .999
                and not actor.GetForceTranslucent() and not actor.HasTranslucentPolygonalGeometry())

    def _pick(self, actors, x, y):
        self.picker.InitializePickList()
        state = [(actor, bool(actor.GetPickable())) for actor in actors if actor is not None and actor.GetVisibility()]
        try:
            for actor, _ in state:
                self.picker.AddPickList(actor)
                actor.SetPickable(True)
            if not state or not self.picker.Pick(x, y, 0., self.manager.plotter.renderer):
                return None
            cell = self.picker.GetCellId()
            if cell < 0:
                return None
            actor = self.picker.GetActor()
            if actor not in actors:
                return None
            point = tuple(self.picker.GetPickPosition())
            obscured = self.manager.section_obscures_pick
            if obscured is not None and obscured(self.manager.plotter.renderer, (x, y), point):
                return None
            return actor, cell, point
        finally:
            for actor, pickable in state:
                actor.SetPickable(pickable)

    def _depth(self, point):
        renderer = self.manager.plotter.renderer
        renderer.SetWorldPoint(*point, 1.)
        renderer.WorldToDisplay()
        return renderer.GetDisplayPoint()[2]

    def at_pointer(self, surfaces, stock, *, same_frontier=None):
        if not surfaces:
            return None
        x, y = self.manager.plotter.iren.get_event_position()
        hit = self._pick(surfaces, x, y)
        if hit is None:
            return None
        if stock != hit[0] and self._opaque(stock):
            blocker = self._pick((stock,), x, y)
            if blocker is not None and self._depth(blocker[2]) < self._depth(hit[2]) - 1.e-6:
                if same_frontier is None or not same_frontier(hit[0], blocker[2], hit[2]):
                    return None
        return hit


class ShellRegionPicker:
    def __init__(self, manager, source):
        self.manager, self.source = manager, source
        self.picker = SurfaceActorPicker(manager)

    def face_at_pointer(self):
        stock = self.manager.plotter.actors.get('main_part')
        hit = self.picker.at_pointer((self.source.actor,), stock)
        if hit is None:
            return None
        _, cell, _ = hit
        ids = self.source.mesh.GetCellData().GetArray('face_id')
        return int(ids.GetValue(cell)) if ids is not None and 0 <= cell < ids.GetNumberOfTuples() else None
