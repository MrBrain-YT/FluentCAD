"""Non-pickable native badges with separate, DPI-aware screen hit targets."""

from PySide6 import QtCore
import vtk


ABBREVIATIONS = {
    'horizontal': 'H', 'vertical': 'V', 'coincident': 'Coincident',
    'parallel': 'Parallel', 'perpendicular': 'Perp', 'equal': 'Equal',
    'fixed': 'Fix', 'midpoint': 'Midpoint', 'concentric': 'Concentric',
    'collinear': 'Collinear', 'symmetric': 'Symmetry',
}


class ConstraintBadges:
    def __init__(self, plotter):
        self.plotter = plotter
        self.labels = {}

    def add(self, index, world, kind, slot, selected):
        if not isinstance(getattr(self.plotter, 'renderer', None), vtk.vtkRenderer):
            return
        actor = vtk.vtkTextActor()
        actor.GetProperty().SetDisplayLocationToForeground()
        actor.PickableOff()
        actor.UseBoundsOff()
        anchor = vtk.vtkCoordinate()
        anchor.SetCoordinateSystemToWorld()
        anchor.SetValue(*world)
        coord = actor.GetPositionCoordinate()
        coord.SetCoordinateSystemToDisplay()
        coord.SetReferenceCoordinate(anchor)
        text = actor.GetTextProperty()
        text.SetFontFamilyToArial()
        text.SetFontSize(11)
        text.SetBold(True)
        text.SetColor(.94, .97, .99)
        text.SetBackgroundOpacity(.95)
        text.SetFrame(True)
        text.SetFrameColor(.39, .50, .60)
        actor.SetInput(' ' + ABBREVIATIONS.get(kind, kind.replace('_', ' ').capitalize()) + ' ')
        self.labels[index] = actor, anchor, slot
        self._position(index)
        self.style(index, selected=selected)
        self.plotter.renderer.AddViewProp(actor)

    def _position(self, index):
        actor, _, slot = self.labels[index]
        # Native rendering scales font size with DPI, so the picking rectangles
        # and the separation between badges share that physical-pixel scale.
        actor.SetPosition(round(12 * self.scale()), round((8 + slot * 18) * self.scale()))

    def scale(self):
        return max(1., self.plotter.ren_win.GetDPI() / 72.)

    def style(self, index, *, selected=False, hover=False):
        if index not in self.labels:
            return
        actor = self.labels[index][0]
        color = (.12, .43, .76) if selected else (.18, .34, .50) if hover else (.16, .21, .27)
        actor.GetTextProperty().SetBackgroundColor(*color)

    def bounds(self, index):
        renderer = self.plotter.renderer
        actor, anchor, _ = self.labels[index]
        ax, ay, az = anchor.GetValue()
        renderer.SetWorldPoint(ax, ay, az, 1.)
        renderer.WorldToDisplay()
        if not 0 <= renderer.GetDisplayPoint()[2] <= 1:
            return None
        px, py = actor.GetPositionCoordinate().GetComputedDoubleDisplayValue(renderer)
        size = [0., 0.]
        actor.GetSize(renderer, size)
        return QtCore.QRectF(px, py, *size)

    def hit(self, cursor):
        point = QtCore.QPointF(*cursor)
        radius = 2 * self.scale() if self.labels else 0
        for index in reversed(self.labels):
            rectangle = self.bounds(index)
            if rectangle is not None and rectangle.adjusted(-radius, -radius, radius, radius).contains(point):
                return index
        return None

    def close(self):
        for actor, _, _ in self.labels.values():
            self.plotter.renderer.RemoveViewProp(actor)
        self.labels.clear()
