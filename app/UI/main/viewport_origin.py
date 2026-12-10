"""Camera-specific foreground outlines for the shared origin plane fills."""

from dataclasses import dataclass
import weakref

import vtk


@dataclass
class _Outline:
    source: object
    outline: object
    clip: object
    border: object


class ViewportOriginOutlines:
    def __init__(self, renderer):
        self.renderer = renderer
        self.entries = {}
        self.near = vtk.vtkPlane()
        self.coordinates = vtk.vtkCoordinate()
        self.coordinates.SetCoordinateSystemToWorld()
        self.observer = None

    def _remove(self, name):
        self.renderer.RemoveActor(self.entries.pop(name).outline)

    def sync(self, actors):
        for name, entry in tuple(self.entries.items()):
            if actors.get(name) != entry.source:
                self._remove(name)
        for name, source in actors.items():
            entry = self.entries.get(name)
            if entry is None:
                entry = self._build_outline(source)
                if entry is None:
                    continue
                self.entries[name] = entry
                self.renderer.AddActor(entry.outline)
            entry.outline.SetVisibility(source.GetVisibility())
        if self.entries and self.observer is None:
            ref = weakref.ref(self)

            def before_render(*_args):
                if (outlines := ref()) is not None:
                    outlines.update_near_plane()

            self.observer = self.renderer.AddObserver(vtk.vtkCommand.StartEvent, before_render)
        if not self.entries and self.observer is not None:
            self.renderer.RemoveObserver(self.observer)
            self.observer = None

    def _build_outline(self, source):
        data = source.GetMapper().GetInputDataObject(0, 0)
        if not isinstance(data, vtk.vtkPolyData):
            return None
        border = vtk.vtkFeatureEdges()
        border.SetInputData(data)
        border.BoundaryEdgesOn()
        border.FeatureEdgesOff()
        border.ManifoldEdgesOff()
        border.NonManifoldEdgesOff()
        clip = vtk.vtkClipPolyData()
        clip.SetInputConnection(border.GetOutputPort())
        clip.SetClipFunction(self.near)
        mapper = vtk.vtkPolyDataMapper2D()
        mapper.SetInputConnection(clip.GetOutputPort())
        mapper.SetTransformCoordinate(self.coordinates)
        mapper.TransformCoordinateUseDoubleOn()
        outline = vtk.vtkActor2D()
        outline.SetMapper(mapper)
        outline.PickableOff()
        outline.UseBoundsOff()
        prop = outline.GetProperty()
        prop.SetColor(215 / 255, 162 / 255, 74 / 255)
        prop.SetDisplayLocationToForeground()
        prop.SetLineWidth(1.5)
        return _Outline(source, outline, clip, border)

    def update_near_plane(self):
        camera = self.renderer.GetActiveCamera()
        direction = camera.GetDirectionOfProjection()
        distance = camera.GetClippingRange()[0]
        self.near.SetNormal(*direction)
        self.near.SetOrigin(*(position + vector * distance
                              for position, vector in zip(camera.GetPosition(), direction)))

    def close(self):
        self.sync({})
