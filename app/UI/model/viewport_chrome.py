"""Paint pane labels and borders into the same window as the CAD model."""
import vtk


class ViewportChrome:
    """The renderer owns its own non-pickable, viewport-relative decoration.

    A transparent QWidget covering a native Qt/VTK child occludes the 3D
    surface on some window systems. Native 2D props instead remain below
    the Browser, ViewCube, and operation panels, without a second surface.
    """

    def __init__(self, renderer):
        self.renderer = renderer
        self.signature = None
        self.corners = vtk.vtkPoints()
        self.corners.SetNumberOfPoints(4)
        boundary = vtk.vtkCellArray()
        boundary.InsertNextCell(5)
        for index in (0, 1, 2, 3, 0):
            boundary.InsertCellPoint(index)
        wire = vtk.vtkPolyData()
        wire.SetPoints(self.corners)
        wire.SetLines(boundary)
        coordinate = vtk.vtkCoordinate()
        coordinate.SetCoordinateSystemToViewport()
        mapper = vtk.vtkPolyDataMapper2D()
        mapper.SetInputData(wire)
        mapper.SetTransformCoordinate(coordinate)
        self.border = vtk.vtkActor2D()
        self.border.SetMapper(mapper)
        self.border.GetProperty().SetDisplayLocationToForeground()
        self.label = vtk.vtkTextActor()
        self.label.GetPositionCoordinate().SetCoordinateSystemToViewport()
        self.label.GetProperty().SetDisplayLocationToForeground()
        text = self.label.GetTextProperty()
        text.SetFontFamilyToArial()
        text.SetFontSize(11)
        text.SetColor(.92, .95, .98)
        text.SetBackgroundColor(.106, .149, .20)
        text.SetBackgroundOpacity(.9)
        for actor in (self.border, self.label):
            actor.PickableOff()
            actor.UseBoundsOff()
            renderer.AddViewProp(actor)

    def update(self, index, active, dpi):
        width, height = self.renderer.GetSize()
        scale = max(1., dpi / 72.)
        signature = (index, active, width, height, scale)
        if signature == self.signature:
            return
        self.signature = signature
        inset = max(1, round(2 * scale))
        self.border.SetVisibility(min(width, height) >= 2 * inset + 2)
        self.label.SetVisibility(width >= round(31 * scale) and height >= round(28 * scale))
        x0, y0 = inset, inset
        x1, y1 = max(x0, width - inset - 1), max(y0, height - inset - 1)
        for j, (x, y) in enumerate(((x0, y0), (x1, y0), (x1, y1), (x0, y1))):
            self.corners.SetPoint(j, x, y, 0.)
        self.corners.Modified()
        prop = self.border.GetProperty()
        prop.SetLineWidth(round((2 if active else 1) * scale))
        prop.SetColor(*((.40, .72, .96) if active else (.43, .47, .51)))
        self.label.SetPosition(round(9 * scale), round(9 * scale))
        self.label.SetInput(f' {index} ')

    def close(self):
        for actor in (self.border, self.label):
            self.renderer.RemoveViewProp(actor)
