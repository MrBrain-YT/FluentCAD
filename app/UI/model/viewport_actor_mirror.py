"""Synchronize scene props into a secondary native renderer without remeshing."""
from dataclasses import dataclass

import vtk


@dataclass(frozen=True)
class ViewportHit:
    name: str
    cell_id: int
    position: tuple[float, float, float]


@dataclass
class _Mirror:
    source: object
    prop: object
    transform: object
    timestamp: tuple | None = None


class ViewportActorMirror:
    """Independent actor properties, shared pipeline and stable canonical names.

    The caller supplies only scene geometry. 2D labels, the selection overlay,
    and camera-dependent silhouettes belong to the owning pane, not this map.
    """

    def __init__(self, renderer):
        self.renderer = renderer
        self._mirrors = {}
        self._sources_by_prop = {}
        self._picker = vtk.vtkCellPicker()
        self._picker.SetTolerance(.004)
        self._picker.PickFromListOn()

    def _remove(self, name):
        entry = self._mirrors.pop(name)
        self._sources_by_prop.pop(entry.prop, None)
        self.renderer.RemoveActor(entry.prop)

    def sync(self, actors):
        actors = {name: actor for name, actor in actors.items()
                  if isinstance(actor, vtk.vtkActor) and actor.GetMapper() is not None}
        changed = False
        for name, entry in tuple(self._mirrors.items()):
            if actors.get(name) != entry.source:
                self._remove(name)
                changed = True
        for name, source in actors.items():
            entry = self._mirrors.get(name)
            if entry is None:
                prop = vtk.vtkActor()
                transform = vtk.vtkMatrix4x4()
                prop.SetUserMatrix(transform)
                entry = self._mirrors[name] = _Mirror(source, prop, transform)
                self._sources_by_prop[prop] = name
                self.renderer.AddActor(prop)
            changed = self._copy_changes(entry) or changed
        return changed

    @staticmethod
    def _copy_changes(entry):
        source, prop = entry.source, entry.prop
        mapper = source.GetMapper()
        mesh = mapper.GetInputDataObject(0, 0)
        version = source.GetMTime(), mapper.GetMTime(), mesh.GetMTime() if mesh is not None else -1
        if version == entry.timestamp:
            return False
        prop.SetMapper(mapper)
        prop.SetVisibility(source.GetVisibility())
        prop.SetPickable(source.GetPickable())
        prop.SetUseBounds(source.GetUseBounds())
        entry.transform.DeepCopy(source.GetMatrix())
        prop.GetProperty().DeepCopy(source.GetProperty())
        entry.timestamp = version
        return True

    def actor(self, name):
        entry = self._mirrors.get(name)
        return entry.prop if entry is not None else None

    def pick(self, pixel):
        if pixel is None or not self.renderer.IsInViewport(*pixel):
            return None
        picker = self._picker
        picker.InitializePickList()
        for prop in self._sources_by_prop:
            if prop.GetVisibility() and prop.GetPickable():
                picker.AddPickList(prop)
        if not picker.Pick(*pixel, 0., self.renderer):
            return None
        name = self._sources_by_prop.get(picker.GetActor())
        cell = picker.GetCellId()
        return ViewportHit(name, cell, tuple(picker.GetPickPosition())) if name and cell >= 0 else None

    def clear(self):
        for name in tuple(self._mirrors):
            self._remove(name)
        self._picker.InitializePickList()
