"""Isolated viewport picking for a normally non-pickable native shell."""
from vtkmodules.vtkRenderingCore import vtkCellPicker


class ShellRegionPicker:
    def __init__(self, manager, source):
        self.manager, self.source = manager, source
        self.picker = vtkCellPicker()
        self.picker.SetTolerance(.0005)
        self.picker.PickFromListOn()

    def _opaque_model(self):
        # The native solid is drawn in the same scene as the shell. Do not
        # tunnel through an opaque model simply because it is not our target.
        actor = self.manager.plotter.actors.get('main_part')
        if (actor is None or actor is self.source.actor or not actor.GetVisibility()
                or actor.GetProperty().GetOpacity() < .999
                or actor.GetForceTranslucent() or actor.HasTranslucentPolygonalGeometry()):
            return None
        return actor

    def _pick_actor(self, actor, x, y):
        self.picker.InitializePickList()
        self.picker.AddPickList(actor)
        original = bool(actor.GetPickable())
        actor.SetPickable(True)
        try:
            if not self.picker.Pick(x, y, 0., self.manager.plotter.renderer):
                return None
            if self.picker.GetActor() != actor or self.picker.GetCellId() < 0:
                return None
            point = tuple(self.picker.GetPickPosition())
            obscured = self.manager.section_obscures_pick
            if obscured is not None and obscured(self.manager.plotter.renderer, (x, y), point):
                return None
            return self.picker.GetCellId(), point
        finally:
            actor.SetPickable(original)

    def _depth(self, point):
        renderer = self.manager.plotter.renderer
        renderer.SetWorldPoint(*point, 1.)
        renderer.WorldToDisplay()
        return renderer.GetDisplayPoint()[2]

    def face_at_pointer(self):
        x, y = self.manager.plotter.iren.get_event_position()
        hit = self._pick_actor(self.source.actor, x, y)
        if hit is None:
            return None
        cell, point = hit
        if (solid := self._opaque_model()) is not None:
            blocker = self._pick_actor(solid, x, y)
            if blocker is not None and self._depth(blocker[1]) < self._depth(point) - 1.e-6:
                return None
        ids = self.source.mesh.GetCellData().GetArray('face_id')
        return int(ids.GetValue(cell)) if ids is not None and 0 <= cell < ids.GetNumberOfTuples() else None
