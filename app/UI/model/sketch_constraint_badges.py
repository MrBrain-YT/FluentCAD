"""Vector constraint symbols, rendered in the CAD viewport with screen-space hit targets."""

import math

from PySide6 import QtCore
import vtk

from UI.model.sketch_line_snap import PROJECTED_ORIGIN_COINCIDENT


def _ring(x, y, radius):
    return tuple((x + radius * math.cos(i * math.pi / 10),
                  y + radius * math.sin(i * math.pi / 10)) for i in range(21))


# Fine gray glyphs in the drawing; the larger transparent tile is the hit area.
SYMBOLS = {
    'polygon': (((5, 6), (4, 10), (7, 14), (11, 14), (14, 10), (13, 6), (9, 4), (5, 6)),),
    'horizontal': (((3, 9), (15, 9)), ((6, 8), (11, 8))),
    'vertical': (((9, 3), (9, 15)), ((8, 6), (8, 11))),
    'coincident': (((5, 14), (5, 5), (14, 5)), ((4, 5), (6, 5))),
    'parallel': (((4, 6), (11, 13)), ((7, 4), (14, 11))),
    'perpendicular': (((4, 6), (13, 6)), ((8, 6), (8, 14))),
    'equal': (((4, 7), (14, 7)), ((4, 11), (14, 11))),
    'fixed': (((5, 9), (5, 4), (13, 4), (13, 9), (5, 9)),
              ((7, 9), (7, 12), (9, 14), (11, 12), (11, 9))),
    PROJECTED_ORIGIN_COINCIDENT: (_ring(9, 9, 3.1), ((3, 9), (6, 9)), ((12, 9), (15, 9)),
                                  ((9, 3), (9, 6)), ((9, 12), (9, 15))),
    'midpoint': (((4, 5), (9, 14), (14, 5), (4, 5)),),
    'concentric': (_ring(9, 9, 5), _ring(9, 9, 2.5)),
    'collinear': (((4, 5), (8, 9)), ((10, 11), (14, 15))),
    'symmetric': (((9, 4), (9, 6)), ((9, 8), (9, 10)), ((9, 12), (9, 14)),
                  ((7, 5), (4, 5), (4, 13), (7, 13)), ((11, 5), (14, 5), (14, 13), (11, 13))),
    'tangent': (_ring(8, 10, 4), ((3, 6), (13, 6))),
    'curvature': (((4, 13), (6, 13), (8, 11), (10, 7), (12, 5), (14, 5)), ((5, 11), (9, 9), (13, 7))),
    'point_on': (((4, 9), (14, 9)), _ring(9, 9, 2)),
    'offset': (((3, 10), (6, 12), (11, 12), (14, 10)), ((3, 6), (6, 8), (11, 8), (14, 6)),
               ((9, 4), (9, 15)), ((7, 6), (9, 4), (11, 6)), ((7, 13), (9, 15), (11, 13))),
    'move_plane': (((4, 9), (14, 9)), ((9, 4), (9, 14)), ((4, 9), (6, 11)),
                   ((9, 14), (11, 12)), ((14, 9), (12, 7)), ((9, 4), (7, 6))),
    'move_axis_x': (((3, 9), (15, 9)), ((10, 5), (15, 9), (10, 13))),
    'move_axis_y': (((9, 3), (9, 15)), ((5, 10), (9, 15), (13, 10))),
    'pattern_count': (((4, 6), (14, 6)), ((4, 10), (14, 10)), ((7, 14), (11, 14))),
    'pattern_distance': (((3, 9), (15, 9)), ((6, 6), (3, 9), (6, 12)), ((12, 6), (15, 9), (12, 12))),
    'pattern_sweep': (((4, 12), (5, 14), (10, 15), (14, 12), (15, 8), (14, 5)), ((10, 7), (14, 5), (15, 10))),
    'pattern_included': (((3, 3), (15, 3), (15, 15), (3, 15), (3, 3)), ((5, 9), (8, 6), (13, 12))),
    'pattern_excluded': (((3, 3), (15, 3), (15, 15), (3, 15), (3, 3)),),
    'rectangular_pattern': (_ring(5, 5, 1.65), _ring(13, 5, 1.65), _ring(5, 13, 1.65), _ring(13, 13, 1.65)),
    'circular_pattern': (_ring(9, 14, 1.65), _ring(5, 6, 1.65), _ring(13, 6, 1.65), _ring(9, 9, 1.05)),
    'generic': (((4, 9), (9, 14), (14, 9), (9, 4), (4, 9)),),
}

BADGE_SIZE = 15


def _light_canvas(renderer):
    return sum(a * b for a, b in zip(renderer.GetBackground(), (.2126, .7152, .0722))) > .55


def _glyph(kind):
    kind = kind.lower()
    if kind == 'fixed_curve':
        return 'fixed'
    if kind in ('point_sliding_spline', 'point on spline', 'point_sliding_ellipse', 'point on ellipse'):
        return 'point_on'
    if kind in SYMBOLS:
        return kind
    return next((family for family in ('tangent', 'curvature', 'concentric', 'equal', 'point_on', 'symmetric', 'perpendicular', 'coincident')
                 if kind.startswith(family + '_')), 'generic')


def _actor(paths, scale, anchor, offset, *, fill=False):
    points = vtk.vtkPoints()
    cells = vtk.vtkCellArray()
    for path in paths:
        cells.InsertNextCell(len(path))
        for x, y in path:
            cells.InsertCellPoint(points.InsertNextPoint(x * scale, y * scale, 0.))
    poly = vtk.vtkPolyData()
    poly.SetPoints(points)
    (poly.SetPolys if fill else poly.SetLines)(cells)
    mapper = vtk.vtkPolyDataMapper2D()
    mapper.SetInputData(poly)
    actor = vtk.vtkActor2D()
    actor.SetMapper(mapper)
    actor.PickableOff()
    actor.UseBoundsOff()
    coord = actor.GetPositionCoordinate()
    coord.SetCoordinateSystemToDisplay()
    coord.SetReferenceCoordinate(anchor)
    actor.SetPosition(*offset)
    actor.GetProperty().SetDisplayLocationToForeground()
    return actor


class ConstraintBadges:
    def __init__(self, plotter):
        self.plotter = plotter
        self.labels = {}
        self.backgrounds = {}

    def add(self, index, world, kind, slot, selected):
        if not isinstance(getattr(self.plotter, 'renderer', None), vtk.vtkRenderer):
            return
        scale = self.scale()
        anchor = vtk.vtkCoordinate()
        anchor.SetCoordinateSystemToWorld()
        anchor.SetValue(*world)
        offset = round(6 * scale), round((5 + slot * 17) * scale)
        tile = _actor((((0, 0), (BADGE_SIZE, 0), (BADGE_SIZE, BADGE_SIZE), (0, BADGE_SIZE)),),
                      scale, anchor, offset, fill=True)
        strokes = tuple(tuple((x * BADGE_SIZE / 18, y * BADGE_SIZE / 18) for x, y in path)
                              for path in SYMBOLS[_glyph(kind)])
        glyph = _actor(strokes, scale, anchor, offset)
        self.labels[index] = glyph, anchor, slot
        self.backgrounds[index] = tile, scale
        self.style(index, selected=selected)
        renderer = self.plotter.renderer
        renderer.AddViewProp(tile)
        renderer.AddViewProp(glyph)

    def scale(self):
        return max(1., self.plotter.ren_win.GetDPI() / 72.)

    def style(self, index, *, selected=False, hover=False):
        if index not in self.backgrounds:
            return
        light = _light_canvas(self.plotter.renderer)
        tile = self.backgrounds[index][0].GetProperty()
        glyph = self.labels[index][0].GetProperty()
        glyph.SetLineWidth((1.9 if selected else 1.5 if hover else 1.15) * self.backgrounds[index][1])
        if selected:
            tile.SetColor(.08, .40, .72)
            tile.SetOpacity(1.)
            glyph.SetColor(1., 1., 1.)
        elif hover:
            tile.SetColor(.84, .88, .91) if light else tile.SetColor(.30, .39, .48)
            tile.SetOpacity(.9)
            glyph.SetColor(.22, .26, .29) if light else glyph.SetColor(.95, .97, 1.)
        else:
            tile.SetColor(.90, .90, .90) if light else tile.SetColor(.22, .27, .32)
            tile.SetOpacity(.44)
            glyph.SetColor(.36, .37, .39) if light else glyph.SetColor(.74, .77, .81)

    def bounds(self, index):
        renderer = self.plotter.renderer
        actor, anchor, _ = self.labels[index]
        renderer.SetWorldPoint(*anchor.GetValue(), 1.)
        renderer.WorldToDisplay()
        if not 0 <= renderer.GetDisplayPoint()[2] <= 1:
            return None
        px, py = actor.GetPositionCoordinate().GetComputedDoubleDisplayValue(renderer)
        side = BADGE_SIZE * self.backgrounds[index][1]
        return QtCore.QRectF(px, py, side, side)

    def hit(self, cursor):
        point = QtCore.QPointF(*cursor)
        radius = 2 * self.scale() if self.labels else 0
        nearby = None
        for index in reversed(self.labels):
            rectangle = self.bounds(index)
            if rectangle is None:
                continue
            if rectangle.contains(point):
                return index
            # Padding on a neighbouring badge must not steal an actual hit.
            if nearby is None and rectangle.adjusted(-radius, -radius, radius, radius).contains(point):
                nearby = index
        return nearby

    def close(self):
        for props in (self.labels, self.backgrounds):
            for entry in props.values():
                self.plotter.renderer.RemoveViewProp(entry[0])
            props.clear()
