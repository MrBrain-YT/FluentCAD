"""Original vector symbols shared by the ribbon, menus and timeline."""
from functools import lru_cache
import math

from PySide6 import QtCore, QtGui


INK = '#4c8db2'
LIGHT = '#c1e0f0'
MID = '#95bcd4'
SHADE = '#648eae'
ACCENT = '#bd701d'
TEAL = '#228b79'
VIOLET = '#8863b6'
RED = '#cc5551'


class Glyph:
    def __init__(self, painter, chrome_colors=None):
        self.painter = painter
        self.chrome_colors = chrome_colors

    def color(self, value):
        source = QtGui.QColor(value)
        if self.chrome_colors is None:
            return source
        ink, surface = self.chrome_colors
        # Keep light fills distinguishable from outlines in both themes.
        lightness = (11 * source.red() + 16 * source.green() + 5 * source.blue()) / 32
        fill = min(.82, max(0., (lightness - 142) / 118))
        return QtGui.QColor(*(round(a + (b - a) * fill)
                              for a, b in zip(ink.getRgb()[:3], surface.getRgb()[:3])))

    def pen(self, color, width, dashed):
        pen = QtGui.QPen(self.color(color), width, QtCore.Qt.DashLine if dashed else QtCore.Qt.SolidLine,
                         QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin)
        if dashed:
            pen.setDashPattern([2.0, 2.0])
        self.painter.setPen(pen)

    def brush(self, fill):
        self.painter.setBrush(self.color(fill) if fill else QtCore.Qt.NoBrush)

    @staticmethod
    def points(points):
        return QtGui.QPolygonF([QtCore.QPointF(x, y) for x, y in points])

    def line(self, *points, color=INK, width=1.8, dashed=False):
        self.pen(color, width, dashed)
        self.painter.drawPolyline(self.points(points))

    def polygon(self, *points, fill=None, color=INK, width=1.55):
        self.pen(color, width, False)
        self.brush(fill)
        self.painter.drawPolygon(self.points(points))

    def rect(self, x, y, w, h, fill=None, color=INK, radius=0):
        self.pen(color, 1.65, False)
        self.brush(fill)
        self.painter.drawRoundedRect(QtCore.QRectF(x, y, w, h), radius, radius)

    def oval(self, x, y, rx, ry=None, *, color=INK, fill=None, width=1.65):
        self.pen(color, width, False)
        self.brush(fill)
        self.painter.drawEllipse(QtCore.QPointF(x, y), rx, rx if ry is None else ry)

    def dot(self, x, y, color=TEAL):
        self.oval(x, y, 1.35, color=color, fill=color, width=1)

    def arc(self, x, y, w, h, start, span, color=INK):
        self.pen(color, 1.85, False)
        self.brush(None)
        self.painter.drawArc(QtCore.QRectF(x, y, w, h), start * 16, span * 16)

    def curve(self, start, *controls, color=INK, width=1.85):
        self.pen(color, width, False)
        self.brush(None)
        path = QtGui.QPainterPath(QtCore.QPointF(*start))
        if len(controls) == 2:
            path.quadTo(*(value for xy in controls for value in xy))
        else:
            path.cubicTo(*(value for xy in controls for value in xy))
        self.painter.drawPath(path)

    def arrow(self, start, end, color=ACCENT, *, both=False):
        self.line(start, end, color=color)
        if both:
            self.head(end, start, color)
        self.head(start, end, color)

    def head(self, start, end, color=ACCENT):
        x, y = end
        angle = math.atan2(y - start[1], x - start[0])
        back = (x - 3.8 * math.cos(angle), y - 3.8 * math.sin(angle))
        wing = (1.9 * math.sin(angle), -1.9 * math.cos(angle))
        self.line((back[0] + wing[0], back[1] + wing[1]), end,
                  (back[0] - wing[0], back[1] - wing[1]), color=color)

    def cube(self, x=16, y=4, half=11, height=12, *, top=LIGHT, left=MID, right=SHADE):
        cy = y + half
        edge = half / 2
        a, b, c, d = (x, y), (x + half, y + edge), (x, cy), (x - half, y + edge)
        lower = (x, cy + height)
        self.polygon(d, c, lower, (d[0], d[1] + height), fill=left)
        self.polygon(c, b, (b[0], b[1] + height), lower, fill=right)
        self.polygon(a, b, c, d, fill=top)


def _plane(g, *, color=VIOLET, fill='#ded2ed'):
    g.polygon((4, 13), (22, 7), (28, 19), (10, 25), color=color, fill=fill)


def _solid(g, key):
    if key in ('box', 'frozen_body', 'view_menu'):
        g.cube()
        return
    if key == 'projection':
        g.rect(5, 9, 15, 15, fill=LIGHT)
        g.line((5, 9), (24, 5), (28, 12), (28, 21), (20, 24), color=VIOLET)
        g.line((20, 9), (28, 12), color=VIOLET)
    elif key == 'cylinder':
        g.rect(7, 9, 18, 14, fill=MID)
        g.oval(16, 23, 9, 4, fill=MID)
        g.rect(7, 10, 18, 12, fill=MID, color=MID)
        g.line((7, 10), (7, 23))
        g.line((25, 10), (25, 23))
        g.oval(16, 9, 9, 4, fill=LIGHT)
    elif key == 'sphere':
        g.oval(16, 16, 11, fill=LIGHT)
        g.oval(16, 16, 5, 11)
        g.arc(5, 11, 22, 10, 180, 180)
    elif key == 'cone':
        g.polygon((16, 4), (26, 22), (6, 22), fill=MID)
        g.oval(16, 22, 10, 4, fill=LIGHT)
        g.line((16, 4), (16, 19), color=VIOLET, dashed=True)
    elif key == 'torus':
        g.oval(16, 17, 12, 8, fill=MID)
        g.oval(16, 14, 6, 3, fill=LIGHT)
        g.arc(4, 10, 24, 11, 180, 180)
    elif key == 'placed_primitive':
        g.polygon((3, 21), (20, 14), (29, 19), (12, 27), color=TEAL, fill='#d4ece9')
        g.cube(14, 9, 8, 8)
        g.line((14, 9), (14, 3), color=ACCENT)
        g.arrow((14, 24), (27, 24), TEAL)
    elif key == 'emboss':
        g.polygon((4, 17), (17, 10), (28, 15), (15, 23), fill=LIGHT)
        g.polygon((4, 17), (15, 23), (28, 15), (28, 20), (15, 28), (4, 22), fill=MID)
        g.oval(16, 16, 5.2, 2.8, fill=TEAL)
        g.arrow((17, 12), (17, 4), ACCENT)
    elif key == 'extrude':
        g.cube(14, 8, 10, 9)
        g.arrow((25, 15), (25, 3))
    elif key == 'revolve':
        g.line((15, 3), (15, 29), color=VIOLET, dashed=True)
        g.polygon((16, 7), (24, 11), (24, 21), (16, 25), fill=MID)
        g.arc(4, 11, 24, 13, 160, 205, ACCENT)
        g.head((23, 22), (28, 17), ACCENT)
    elif key == 'boundary_fill':
        g.cube(11, 12, 12, 11)
        g.polygon((8, 15), (16, 11), (23, 15), (15, 20), fill=LIGHT)
        g.polygon((15, 20), (23, 15), (23, 22), (15, 27), fill=ACCENT)
        g.line((8, 15), (15, 20), color=VIOLET, dashed=True)
    elif key == 'coil':
        g.line((16, 3), (16, 29), color=VIOLET, dashed=True)
        for y in (8, 15, 22):
            g.curve((8, y+1), (6, y-3), (24, y-5), (25, y-1), color=INK, width=3.4)
            g.curve((25, y-1), (27, y+4), (7, y+4), (8, y+8), color=MID, width=3.4)
    elif key == 'pipe':
        g.curve((8, 24), (10, 9), (18, 5), (28, 8), color=INK, width=9)
        g.curve((8, 24), (10, 9), (18, 5), (28, 8), color=MID, width=7)
        g.oval(8, 24, 5, 4, fill=LIGHT)
        g.oval(8, 24, 2.5, 1.8, fill=INK)
    elif key in ('loft', 'sweep'):
        if key == 'loft':
            g.polygon((10, 7), (22, 7), (28, 24), (4, 24), fill=MID)
            g.oval(16, 24, 12, 4, fill=LIGHT)
            g.oval(16, 7, 6, 3, fill=LIGHT)
            g.line((6, 24), (10, 7), color=TEAL, width=1.3, dashed=True)
        else:
            g.curve((8, 25), (10, 8), (17, 5), (28, 8), color=MID, width=7)
            g.curve((8, 25), (10, 8), (17, 5), (28, 8), color=INK)
            g.oval(8, 24, 5, 3, fill=LIGHT)
            g.head((22, 7), (28, 8), TEAL)
    elif key == 'combine':
        g.cube(11, 5, 7, 8)
        g.cube(21, 12, 8, 7, top='#b9e8da', left='#8fcabb', right='#54a093')
    elif key == 'split_body':
        g.cube(10, 6, 7, 11)
        g.cube(23, 10, 6, 11, top='#ded2ed', left='#c3a9dc', right='#9f7cbe')
        g.line((21, 4), (13, 28), color=ACCENT, dashed=True)
    elif key in ('hole_point_flat', 'hole_point_angle'):
        # Cross section: a bore enters the top of a solid block.
        g.rect(5, 6, 22, 20, fill=LIGHT)
        bottom = ((21, 20), (16, 24), (11, 20)) if key == 'hole_point_angle' else ((21, 21), (11, 21))
        g.polygon((11, 6), (21, 6), *bottom, fill=SHADE)
        g.line((16, 3), (16, 24), color=ACCENT, width=1., dashed=True)
    elif key in ('shell_sharp', 'shell_rounded'):
        g.rect(4, 5, 24, 22, fill=LIGHT, radius=5 if key == 'shell_rounded' else 0)
        g.rect(9, 10, 14, 12, fill=SHADE, radius=2 if key == 'shell_rounded' else 0)
        g.arrow((10, 16), (3, 16))
    elif key == 'press_pull':
        g.polygon((4, 9), (14, 4), (14, 22), (4, 27), fill=LIGHT)
        g.polygon((14, 4), (22, 8), (22, 25), (14, 22), fill=MID)
        g.line((7, 10), (7, 24), color=TEAL, width=2.3)
        g.arrow((18, 17), (29, 17), color=ACCENT)
    elif key in ('replace_face', 'delete_face_heal', 'move_planar_faces'):
        g.cube(15, 11, 12, 12)
        top = ((8, 10), (18, 5), (26, 9), (16, 15))
        g.polygon(*top, fill=LIGHT if key == 'replace_face' else MID)
        if key in ('replace_face', 'move_planar_faces'):
            g.arrow((26, 13), (26, 4), color=VIOLET)
        else:
            g.line((12, 8), (21, 12), color=INK)
            g.line((14, 12), (21, 7), color=INK)
    elif key in ('split_face', 'hole', 'shell', 'offset_solid', 'offset_face', 'offset_face_sets', 'delete_body', 'split_body_mixed'):
        g.cube(16, 5, 10, 12)
        if key in ('split_face', 'split_body_mixed'):
            g.line((11, 12.5), (21, 7.5), color=ACCENT, width=2.4)
        elif key == 'hole':
            g.oval(16, 10, 4, 2, color=INK, fill=SHADE)
            g.arrow((16, 2), (16, 7))
        elif key == 'shell':
            g.polygon((9, 10), (16, 6.5), (23, 10), (16, 13.5), fill='#355e80')
            g.line((10, 10), (16, 12), (22, 10), color=LIGHT, width=1)
        elif key in ('offset_solid', 'offset_face', 'offset_face_sets'):
            if key in ('offset_face', 'offset_face_sets'):
                g.polygon((16, 16), (26, 11), (26, 23), (16, 28), fill=LIGHT, color=TEAL)
            g.arrow((22, 15), (29, 11))
        else:
            g.line((9, 7), (25, 24), color=RED, width=2.6)
            g.line((25, 7), (9, 24), color=RED, width=2.6)
    else:
        rounded = key.startswith('fillet')
        g.line((6, 26), (6, 6), (26, 6), color=INK, width=4)
        if rounded:
            g.curve((6, 19), (6, 6), (19, 6), color=ACCENT, width=2.5)
        else:
            g.line((6, 18), (18, 6), color=ACCENT, width=2.5)


def _draw_sketch(g, key):
    if key == 'sketch':
        _plane(g)
        g.arrow((12, 23), (25, 7), TEAL)
        g.line((7, 5), (7, 11), color=INK)
        g.line((4, 8), (10, 8), color=INK)
    elif key in ('line', 'midpoint_line'):
        g.line((5, 24), (26, 7))
        g.dot(5, 24)
        g.dot(26, 7)
        if key == 'midpoint_line':
            g.dot(15.5, 15.5, ACCENT)
    elif 'rectangle' in key:
        if key == 'three_point_rectangle':
            g.polygon((4, 19), (22, 6), (29, 14), (11, 27), fill=LIGHT)
            for x, y in ((4, 19), (22, 6), (29, 14)):
                g.dot(x, y)
        else:
            g.rect(5, 8, 22, 16, fill=LIGHT)
            g.dot(5, 8)
            g.dot(27, 24)
            if key == 'center_rectangle':
                g.line((7, 10), (25, 22), color=VIOLET, width=1.2, dashed=True)
                g.dot(16, 16, ACCENT)
    elif key.startswith('circle'):
        g.oval(16, 16, 9 if 'tangent' in key else 10, fill=LIGHT)
        if 'tangent' in key:
            g.line((7, 7), (7, 27), color=TEAL)
            g.line((7, 25), (27, 25), color=TEAL)
            if key.endswith('3'):
                g.line((7, 7), (27, 7), color=TEAL)
            g.dot(7, 16, ACCENT)
            g.dot(16, 25, ACCENT)
        elif key == 'circle_3point':
            for point in ((16, 6), (24, 22), (8, 22)):
                g.dot(*point)
        elif key == 'circle_2point':
            g.arrow((6, 16), (26, 16), TEAL, both=True)
            g.dot(6, 16)
            g.dot(26, 16)
        else:
            g.dot(16, 16)
            if key == 'circle_center_diameter':
                g.arrow((6, 16), (26, 16), ACCENT, both=True)
    elif key in ('ellipse', 'ellipse_arc'):
        if key == 'ellipse':
            g.oval(16, 16, 12, 7, fill=LIGHT)
            g.line((4, 16), (28, 16), color=VIOLET, width=1.1, dashed=True)
        else:
            g.arc(4, 9, 24, 14, -25, 232)
            g.dot(28, 18)
            g.dot(5, 19)
        g.dot(16, 16)
    elif key in ('curve', 'center_arc', 'tangent_arc'):
        g.arc(5, 6, 22, 22, 0, 180)
        g.dot(5, 17)
        g.dot(27, 17)
        if key == 'tangent_arc':
            g.line((5, 17), (5, 27), color=TEAL)
        elif key == 'center_arc':
            g.line((16, 17), (16, 6), color=VIOLET, width=1.1, dashed=True)
            g.dot(16, 17, ACCENT)
        else:
            g.dot(16, 6, ACCENT)
    elif key in ('spline', 'fit_spline', 'control_point_spline', 'nurbs', 'periodic_nurbs', 'conic'):
        if key == 'periodic_nurbs':
            g.curve((6, 19), (2, 1), (26, 3), (26, 12))
            g.curve((26, 12), (29, 26), (10, 30), (6, 19))
            for point in ((6, 19), (26, 12), (15, 26)):
                g.dot(*point)
        elif key == 'conic':
            g.line((5, 25), (16, 2), (27, 25), color=VIOLET, width=1.1, dashed=True)
            g.curve((5, 25), (16, 2), (27, 25))
            g.dot(16, 2, ACCENT)
        else:
            g.curve((4, 24), (8, 2), (22, 28), (28, 8))
            if key in ('spline', 'control_point_spline', 'nurbs'):
                g.line((4, 24), (8, 2), color=VIOLET, width=1.1, dashed=True)
                g.line((22, 28), (28, 8), color=VIOLET, width=1.1, dashed=True)
                g.dot(8, 2)
                g.dot(22, 28)
                if key == 'nurbs':
                    g.oval(22, 28, 2.4, color=ACCENT)
            else:
                g.dot(16, 15, ACCENT)
            g.dot(4, 24)
            g.dot(28, 8)
    elif 'polygon' in key:
        vertices = ((10, 6), (22, 6), (28, 16), (22, 26), (10, 26), (4, 16))
        g.polygon(*vertices, fill=LIGHT)
        if key == 'edge_polygon':
            g.line(vertices[0], vertices[1], color=ACCENT, width=2.5)
        else:
            g.oval(16, 16, 13 if key == 'polygon' else 9.5, color=VIOLET, width=1)
            g.dot(16, 16)
    elif key.startswith('slot'):
        if key == 'slot_arc':
            g.arc(3, 5, 26, 27, 23, 134)
            g.arc(9, 11, 14, 15, 23, 134)
            g.line((4, 13), (10, 15))
            g.line((28, 13), (22, 15))
        elif key in ('slot_polyline', 'slot_spline', 'slot_composite'):
            path = ((5, 23), (14, 11), (26, 13))
            if key == 'slot_polyline':
                g.line(*path, color=INK, width=8)
                g.line(*path, color=LIGHT, width=4)
            else:
                for color, width in ((INK, 8), (LIGHT, 4)):
                    g.curve(path[0], (7, 9), (20, 7), path[-1], color=color, width=width)
                if key == 'slot_composite':
                    g.dot(16, 13, ACCENT)
        else:
            g.rect(4, 10, 24, 12, fill=LIGHT, radius=6)
            points = ((4, 16), (28, 16)) if key == 'slot_overall' else ((10, 16), (22, 16))
            for point in points:
                g.dot(*point)
            if key == 'slot_center':
                g.dot(16, 16, ACCENT)
    else:
        g.oval(16, 16, 6, color=TEAL)
        g.dot(16, 16, TEAL)


def _modify(g, key):
    if key == 'trim':
        g.line((4, 9), (28, 23))
        g.line((8, 27), (24, 5), color=TEAL, dashed=True)
        g.oval(9, 11, 3, color=RED)
        g.oval(9, 21, 3, color=RED)
        g.line((11, 13), (23, 23), color=RED)
        g.line((11, 19), (23, 9), color=RED)
    elif key == 'break':
        g.line((4, 24), (15, 17))
        g.line((18, 14), (28, 7))
        g.line((14, 12), (19, 20), color=TEAL)
        g.dot(16, 16, TEAL)
    elif key == 'blend':
        g.line((3, 23), (9, 23))
        g.curve((9, 23), (17, 23), (14, 9), (23, 9), color=TEAL)
        g.line((23, 9), (29, 9))
        g.dot(9, 23, TEAL)
        g.dot(23, 9, TEAL)
    elif key == 'extend':
        g.line((5, 24), (16, 15))
        g.line((16, 15), (25, 8), color=TEAL, dashed=True)
        g.line((24, 4), (29, 13), color=VIOLET)
        g.head((16, 15), (25, 8), TEAL)
    elif key in ('offset', 'offset_copy'):
        g.line((5, 12), (13, 19), (26, 9))
        g.line((5, 20), (13, 27), (26, 17), color=TEAL)
        if key == 'offset_copy':
            g.line((17, 7), (25, 7), color=ACCENT)
            g.line((21, 3), (21, 11), color=ACCENT)
        else:
            g.arrow((21, 13), (21, 21))
    elif key == 'move':
        g.arrow((5, 16), (27, 16), TEAL, both=True)
        g.arrow((16, 5), (16, 27), TEAL, both=True)
        g.dot(16, 16, INK)
    elif key == 'move_linear':
        g.arrow((4, 17), (28, 17), TEAL, both=True)
        g.dot(16, 17, ACCENT)
    elif key == 'move_rotation':
        g.arc(5, 5, 22, 22, 35, 285, color=TEAL)
        g.head((18, 8), (24, 9), TEAL)
        g.dot(16, 16, ACCENT)
    elif key == 'move_between_points':
        g.dot(6, 24, TEAL)
        g.arrow((9, 21), (23, 8), TEAL)
        g.dot(26, 6, ACCENT)
    elif key == 'move_absolute_position':
        g.line((6, 7), (6, 25), (27, 25), color=VIOLET, width=1.2)
        g.arrow((9, 22), (21, 10), TEAL)
        g.dot(23, 8, ACCENT)
        g.line((23, 12), (23, 25), color=VIOLET, width=1.1, dashed=True)
    elif key == 'align':
        g.polygon((4, 10), (13, 5), (24, 10), (15, 15), fill=LIGHT, color=TEAL)
        g.polygon((8, 24), (17, 19), (28, 24), (19, 29), fill=LIGHT)
        g.arrow((15, 13), (17, 23), TEAL)
    elif key in ('scale', 'scale_referenced'):
        g.rect(5, 10, 17, 17, fill=LIGHT)
        g.rect(5, 17, 10, 10, color=TEAL)
        g.arrow((17, 16), (27, 6))
    elif key in ('mirror', 'entity_mirror', 'construction_mirror', 'material_mirror'):
        g.line((16, 3), (16, 29), color=VIOLET, dashed=True)
        g.polygon((5, 8), (12, 15), (5, 24), fill=MID)
        g.polygon((27, 8), (20, 15), (27, 24), fill=LIGHT, color=TEAL)
    elif key in ('path_pattern', 'path_direction_pattern'):
        g.line((4, 24), (10, 20), (15, 13), (21, 10), (28, 12), color=TEAL)
        for x, y in ((4, 24), (13, 16), (20, 10), (28, 12)):
            g.oval(x, y, 2.6, fill=LIGHT, color=TEAL)
    elif key == 'construction_pattern':
        for x, y in ((4, 17), (13, 11), (22, 5)):
            g.polygon((x, y + 4), (x + 5, y), (x + 10, y + 4), (x + 5, y + 8),
                      fill=LIGHT, color=TEAL)
    elif key == 'rectangular_pattern':
        for x in (5, 18):
            for y in (5, 18):
                g.rect(x, y, 9, 9, fill=SHADE if (x, y) == (5, 18) else LIGHT, radius=1)
    else:
        g.oval(16, 16, 9, color=VIOLET, width=1)
        for x, y in ((16, 6), (26, 16), (16, 26), (6, 16)):
            g.oval(x, y, 2.7, fill=MID)
        g.dot(16, 16, ACCENT)


def _dimension(g, key):
    mode = key.removeprefix('dimension_')
    if mode == 'angle':
        g.line((7, 25), (27, 25))
        g.line((7, 25), (21, 5))
        g.arc(-4, 14, 22, 22, 0, 54, ACCENT)
    elif mode == 'line_angle':
        g.line((6, 25), (27, 25), color=TEAL, dashed=True)
        g.line((6, 25), (23, 6))
        g.arc(-3, 16, 18, 18, 0, 49, ACCENT)
    elif mode == 'arc_sweep':
        g.arc(5, 5, 22, 22, 0, 235, ACCENT)
        g.line((16, 16), (27, 16), color=TEAL, dashed=True)
        g.line((16, 16), (10, 25), color=TEAL, dashed=True)
        g.dot(16, 16, INK)
    elif mode in ('radius', 'diameter'):
        g.oval(16, 16, 10, fill=LIGHT)
        start = (8.5, 23.5) if mode == 'diameter' else (16, 16)
        g.arrow(start, (23.5, 8.5), both=mode == 'diameter')
        g.dot(16, 16)
    elif mode == 'ellipse_axis':
        g.oval(16, 16, 12, ry=8)
        g.arrow((16, 16), (27, 16))
        g.dot(16, 16, INK)
    elif mode == 'circle_tangent':
        g.oval(9, 15, 5)
        g.line((14, 5), (14, 26), color=TEAL, dashed=True)
        g.line((28, 5), (28, 26))
        g.arrow((15, 17), (27, 17), both=True)
    elif mode == 'center_distance':
        g.oval(8, 16, 5)
        g.arc(18, 10, 12, 12, 20, 245, ACCENT)
        g.dot(8, 16, INK)
        g.dot(24, 16, INK)
        g.arrow((9, 16), (23, 16), both=True)
    elif mode == 'axis_diameter':
        g.line((16, 4), (16, 28), color=TEAL, dashed=True)
        g.line((5, 10), (5, 25))
        g.line((27, 10), (27, 25))
        g.arrow((6, 18), (26, 18), both=True)
        g.dot(27, 9, INK)
    elif mode == 'vertical':
        g.line((14, 6), (27, 6))
        g.line((14, 26), (27, 26))
        g.arrow((20, 7), (20, 25), both=True)
    elif mode == 'distance':
        g.line((4, 22), (11, 28))
        g.line((21, 4), (28, 10))
        g.arrow((8, 24), (25, 8), both=True)
    else:
        g.line((5, 10), (5, 25))
        g.line((27, 10), (27, 25))
        g.arrow((6, 18), (26, 18), both=True)
        if mode == 'dimension':
            g.dot(16, 11, INK)


def _constraint(g, key):
    # The Sketch constraints family uses thin red marks over graphite
    # construction strokes, distinct from the filled modelling tools.
    mode = key.removeprefix('constraint_')
    red, gray, soft = '#b33e42', '#5f6267', '#df9b9d'

    def red_line(*points, width=1.35):
        g.line(*points, color=red, width=width)

    def gray_line(*points, dashed=False):
        g.line(*points, color=gray, width=1.15, dashed=dashed)

    if mode == 'horizontal_vertical':
        gray_line((5, 23), (28, 23))
        red_line((9, 3), (9, 18))
        red_line((14, 3), (14, 18))
        for y in (22, 26, 30):
            red_line((6, y), (11, y - 5), width=1.05)
    elif mode == 'coincident':
        gray_line((7, 4), (7, 25), (29, 25))
        red_line((7, 4), (7, 25))
        g.dot(7, 25, red)
    elif mode in ('tangent', 'tangent_internal'):
        g.oval(13, 19, 9.5, color=red, width=1.45)
        if mode == 'tangent':
            gray_line((3, 5), (28, 26))
        else:
            g.oval(14, 21, 5, color=gray, width=1.2)
    elif mode == 'equal':
        red_line((6, 11), (27, 11), width=3.)
        gray_line((6, 21), (27, 21))
    elif mode == 'parallel':
        red_line((4, 22), (21, 5))
        gray_line((11, 27), (28, 10))
    elif mode == 'perpendicular':
        red_line((5, 24), (25, 4))
        gray_line((9, 11), (27, 29))
    elif mode == 'fixed':
        g.arc(9, 3, 14, 16, 0, 180, red)
        g.rect(7, 13, 18, 15, fill=soft, color=red, radius=2)
        red_line((16, 18), (16, 23))
    elif mode == 'midpoint':
        red_line((16, 5), (28, 26), (4, 26), (16, 5))
    elif mode == 'concentric':
        g.oval(16, 16, 12, color=gray, width=1.2)
        g.oval(16, 16, 7.5, color=red, width=1.35)
        g.dot(16, 16, red)
    elif mode == 'collinear':
        gray_line((4, 27), (28, 4), dashed=True)
        red_line((6, 24), (14, 16), width=2.)
        red_line((18, 12), (26, 4), width=2.)
    elif mode == 'symmetric':
        gray_line((16, 3), (16, 29), dashed=True)
        red_line((11, 8), (6, 8), (6, 24), (11, 24))
        red_line((21, 8), (26, 8), (26, 24), (21, 24))
    elif mode == 'curvature':
        g.curve((3, 8), (10, 4), (20, 17), (28, 25), color=red, width=1.45)
        g.curve((6, 15), (15, 11), (20, 18), (23, 28), color=gray, width=1.15)
    elif mode == 'polygon':
        red_line((8, 24), (5, 13), (13, 5), (23, 8), (28, 17), (20, 26), (8, 24))
    elif mode == 'vertical':
        red_line((16, 5), (16, 27))
    elif mode == 'horizontal':
        red_line((5, 16), (27, 16))
    else:
        red_line((7, 7), (7, 25), (26, 25))
        gray_line((7, 15), (15, 15), (15, 25))


def _link(g, key):
    if key == 'derive_sketch':
        _plane(g)
        g.oval(9, 10, 13, 10, fill=LIGHT)
        g.line((13, 22), (25, 22), color=TEAL, width=2.3)
        g.line((21, 18), (25, 22), color=TEAL, width=2.3)
        g.line((21, 26), (25, 22), color=TEAL, width=2.3)
    elif key in ('derive_solid', 'derive_to_new', 'derive_parameter_pin'):
        g.cube(4, 10, 10, 12)
        g.cube(17, 10, 10, 12)
        g.line((12, 9), (21, 9), color=TEAL, width=2.2)
        g.line((18, 6), (21, 9), color=TEAL, width=2.2)
        g.line((18, 12), (21, 9), color=TEAL, width=2.2)
    elif key == 'animate_model':
        g.cube(10, 7, 8, 10)
        g.cube(22, 8, 7, 9)
        g.line((12, 16), (19, 16), color=VIOLET, width=2.)
        g.polygon((11, 21), (11, 30), (19, 25.5), fill=TEAL, color=TEAL)
        g.line((22, 24), (28, 24), color=TEAL, width=1.5)
        g.line((22, 28), (26, 28), color=TEAL, width=1.5)
    elif key == 'assembly_pose_preset':
        g.rect(6, 6, 20, 20, fill=LIGHT, radius=2)
        g.line((10, 12), (22, 12), color=VIOLET, width=1.6)
        g.line((10, 17), (22, 17), color=VIOLET, width=1.6)
        g.line((10, 22), (22, 22), color=VIOLET, width=1.6)
        g.dot(13, 12, TEAL)
        g.dot(19, 17, TEAL)
        g.dot(15, 22, TEAL)
    elif key == 'tangent_slider_relationship':
        g.oval(13, 11, 6, 6, fill=None, color=VIOLET, width=1.6)
        g.line((7, 17), (25, 17), color=LIGHT, width=1.7)
        g.dot(13, 17, TEAL)
        g.line((25, 8), (25, 16), color=VIOLET, width=1.5)
    elif key == 'motion_link_scalar_pair':
        g.oval(9, 15, 5, 5, fill=LIGHT)
        g.line((9, 15), (9, 10), color=VIOLET, width=2.)
        g.line((9, 15), (13, 17), color=VIOLET, width=2.)
        g.rect(19, 11, 9, 8, fill=LIGHT)
        g.line((15, 22), (28, 22), color=TEAL, width=2.2)
        g.head((24, 22), (28, 22), TEAL)
        g.line((14, 14), (19, 14), color=INK, width=2.2)
    elif key in ('relink', 'break_link', 'manage_lost_projections', 'external_component'):
        g.rect(4, 11, 11, 9, color=INK, radius=4)
        g.rect(17, 11, 11, 9, color=TEAL, radius=4)
        if key == 'manage_lost_projections':
            g.line((22, 17), (22, 24), color=RED)
            g.dot(22, 26, RED)
        elif key in ('relink', 'external_component'):
            g.line((12, 16), (21, 16), color=TEAL, width=2.3)
        else:
            g.line((18, 7), (14, 13), (18, 18), (14, 25), color=RED)
    elif key.startswith('intersect'):
        _plane(g)
        g.polygon((13, 5), (22, 10), (19, 28), (10, 23), fill=LIGHT)
        g.line((12, 17), (21, 14), color=ACCENT, width=2.4)
    elif key in ('include', 'include_curve'):
        g.cube(15, 5, 10, 11)
        g.line((15, 15), (25, 10), color=TEAL, width=2.6)
        g.line((23, 22), (29, 22), color=TEAL)
        g.line((26, 19), (26, 25), color=TEAL)
    else:
        _plane(g)
        if key == 'project_silhouette':
            g.oval(16, 10, 8, 5, fill=LIGHT)
        elif key in ('project_face', 'project_surface', 'project_vertex_surface'):
            g.polygon((8, 9), (17, 4), (23, 8), (14, 13), fill=LIGHT)
        elif key == 'project_vertex':
            g.dot(19, 7, VIOLET)
        elif key == 'project_curve':
            g.curve((4, 13), (9, 0), (19, 16), (26, 5))
        else:
            g.line((6, 8), (23, 4))
        g.arrow((19, 11), (19, 21), VIOLET)


def _utility(g, key):
    if key == 'calibrate_canvas':
        g.rect(3, 5, 25, 21, color=INK)
        g.line((8, 20), (23, 10), color=TEAL, width=2)
        g.dot(8, 20, ACCENT)
        g.dot(23, 10, ACCENT)
        return
    if key == 'finish':
        g.line((5, 16), (12, 23), (27, 7), color=TEAL, width=3)
    elif key in ('undo', 'redo'):
        if key == 'redo':
            g.painter.translate(32, 0)
            g.painter.scale(-1, 1)
        g.curve((26, 24), (26, 11), (15, 12), (6, 13))
        g.head((17, 12), (6, 13), INK)
    elif key.startswith('timeline_'):
        if key in ('timeline_next', 'timeline_last'):
            g.painter.translate(32, 0)
            g.painter.scale(-1, 1)
        g.line((22, 8), (12, 16), (22, 24))
        if key in ('timeline_first', 'timeline_last'):
            g.line((7, 8), (7, 24))
    elif key == 'section_analysis':
        g.cube(13, 5, 8, 11)
        g.polygon((16, 7), (27, 3), (27, 22), (16, 28), fill='#ded2ed', color=VIOLET)
        for y in (12, 17, 22):
            g.line((17, y + 4), (25, y - 3), color=VIOLET, width=1.)
    elif key == 'draft_analysis':
        g.polygon((8, 24), (12, 9), (24, 9), (28, 24), fill=LIGHT)
        g.line((8, 24), (12, 9), color=ACCENT, width=2.6)
        g.arrow((18, 19), (18, 3), TEAL)
    elif key == 'comb_analysis':
        g.curve((4, 25), (10, 4), (23, 7), (29, 22), color=INK, width=2.)
        for a, b in (((8, 17), (4, 12)), ((12, 12), (9, 4)), ((17, 11), (17, 3)),
                     ((22, 13), (24, 6)), ((26, 17), (30, 11))):
            g.line(a, b, color=TEAL, width=1.6)
    elif key == 'isocurve_analysis':
        g.polygon((4, 21), (10, 8), (24, 5), (28, 20), (21, 28), fill=LIGHT)
        g.curve((7, 15), (12, 15), (19, 13), (25, 10), color=TEAL, width=1.8)
        g.curve((6, 20), (13, 22), (22, 19), (27, 16), color=TEAL, width=1.8)
        g.curve((14, 7), (12, 13), (13, 20), (14, 25), color=ACCENT, width=1.8)
        g.curve((20, 6), (19, 13), (20, 23), (20, 27), color=ACCENT, width=1.8)
    elif key == 'curvature_analysis':
        g.polygon((4, 21), (11, 7), (21, 6), (28, 12), (25, 24), (10, 28), fill=LIGHT)
        g.curve((8, 24), (11, 16), (12, 11), (19, 7), color=VIOLET, width=2.1)
        g.curve((14, 26), (18, 19), (19, 15), (24, 10), color=TEAL, width=2.1)
        g.curve((21, 25), (22, 21), (24, 17), (27, 16), color=ACCENT, width=2.1)
    elif key == 'environment_analysis':
        g.oval(16, 16, 10.5, fill=LIGHT)
        g.curve((8, 18), (10, 10), (15, 7), (19, 8), color=ACCENT, width=2.1)
        g.curve((9, 23), (14, 19), (20, 18), (25, 13), color=TEAL, width=1.8)
        g.dot(21, 11, color=LIGHT)
    elif key == 'zebra_analysis':
        g.oval(16, 16, 11., fill=LIGHT)
        g.curve((8, 11), (11, 12), (15, 20), (12, 25), color=SHADE, width=2.1)
        g.curve((14, 5), (15, 11), (23, 16), (19, 26), color=INK, width=2.1)
        g.curve((21, 7), (22, 10), (27, 16), (25, 21), color=SHADE, width=2.1)
    elif key == 'center_of_mass':
        g.oval(16, 16, 8, fill=LIGHT)
        g.line((16, 3), (16, 29), color=TEAL)
        g.line((3, 16), (29, 16), color=TEAL)
        g.dot(16, 16, color=INK)
    elif key == 'app_home':
        g.polygon((5, 15), (16, 5), (27, 15), (24, 15), (24, 27), (8, 27), (8, 15), fill=LIGHT)
        g.line((13, 26), (13, 19), (19, 19), (19, 26), color=INK)
    elif key == 'app_new_tab':
        g.line((16, 7), (16, 25), color=INK, width=2.6)
        g.line((7, 16), (25, 16), color=INK, width=2.6)
    elif key.startswith('inspect'):
        g.oval(13, 13, 8, fill=LIGHT)
        g.line((19, 19), (27, 27), width=2.8)
        if key == 'inspect':
            g.line((9, 15), (15, 9), color=TEAL)
        else:
            g.line((9, 13), (17, 13), color=TEAL)
    elif key == 'clear_selection':
        g.line((5, 16), (5, 6), (25, 6), (25, 16), color=INK, dashed=True)
        g.line((5, 16), (5, 24), (16, 24), color=INK, dashed=True)
        g.line((17, 17), (27, 27), color=ACCENT)
        g.line((27, 17), (17, 27), color=ACCENT)
    elif key == 'nav_orbit':
        g.oval(16, 16, 8, 8, fill=LIGHT)
        g.arc(4, 10, 24, 12, 210, 305)
        g.head((27, 16), (22, 21), color=INK)
    elif key in ('direct_model', 'base_feature'):
        g.polygon((5, 14), (15, 8), (26, 13), (16, 20), fill=LIGHT)
        g.polygon((5, 14), (16, 20), (16, 28), (5, 22), fill=MID)
        g.polygon((16, 20), (26, 13), (26, 21), (16, 28), fill=LIGHT)
        g.line((16, 4), (16, 13), color=TEAL)
        g.head((16, 7), (16, 13), color=TEAL)
    elif key == 'nav_look':
        g.polygon((4, 20), (17, 15), (28, 20), (15, 26), fill=LIGHT)
        g.line((16, 5), (16, 17), color=TEAL)
        g.head((16, 10), (16, 17), color=TEAL)
    elif key == 'nav_pan':
        g.polygon((8, 16), (10, 15), (13, 18), (13, 7), (15, 5), (17, 7),
                  (17, 13), (19, 10), (22, 13), (24, 13), (26, 16), (24, 23),
                  (21, 28), (14, 28), (11, 24), fill=LIGHT)
    elif key in ('nav_zoom', 'nav_window'):
        if key == 'nav_window':
            g.rect(3, 5, 23, 18, fill=LIGHT, radius=1)
            g.line((9, 15), (9, 10), (20, 10), (20, 17), (9, 17), (9, 15), dashed=True)
        else:
            g.oval(12, 12, 8, fill=LIGHT)
            g.line((10, 12), (15, 12), color=TEAL)
            g.line((12.5, 9.5), (12.5, 14.5), color=TEAL)
        g.line((18, 18), (27, 27), width=2.8)
    elif key == 'nav_viewports':
        g.rect(4, 5, 24, 21, fill=LIGHT, radius=1)
        g.line((16, 5), (16, 26), color=TEAL)
        g.line((4, 15.5), (28, 15.5), color=TEAL)
    elif key == 'nav_display':
        g.rect(4, 5, 24, 17, fill=LIGHT, radius=1)
        g.line((12, 27), (20, 27))
        g.line((16, 23), (16, 27))
        g.line((8, 17), (14, 12), (19, 15), (23, 10), color=TEAL)
    elif key == 'nav_more':
        for x in (8, 16, 24):
            g.dot(x, 16, INK)
    elif key == 'compute_all':
        g.arc(5, 5, 22, 22, 48, 260)
        g.head((22, 24), (25, 16), color=INK)
        g.line((11, 16), (15, 20), (22, 12), color=TEAL)
    elif key == 'fit':
        g.rect(10, 10, 12, 12, fill=LIGHT)
        for x, dx in ((4, 5), (28, -5)):
            for y, dy in ((4, 5), (28, -5)):
                g.line((x + dx, y), (x, y), (x, y + dy))
    elif key == 'point_extended_arc':
        g.arc(5, 6, 21, 21, 35, 155, color=TEAL)
        g.line((8, 24), (25, 16), color=VIOLET, width=2)
        g.dot(19, 19, ACCENT)
    elif key == 'point_extended_edges':
        g.line((5, 12), (13, 15), color=TEAL, width=2)
        g.line((13, 15), (22, 18), color=TEAL, dashed=True)
        g.line((8, 26), (14, 19), color=VIOLET, width=2)
        g.line((14, 19), (20, 12), color=VIOLET, dashed=True)
        g.dot(16, 16, ACCENT)
    elif key == 'point_two_edges':
        g.line((5, 12), (27, 21), color=TEAL, width=2)
        g.line((8, 26), (24, 6), color=VIOLET, width=2)
        g.dot(16, 16, ACCENT)
    elif key == 'point_three_planes':
        _plane(g)
        g.polygon((10, 6), (23, 11), (23, 26), (10, 21), fill=LIGHT, color=VIOLET)
        g.line((6, 22), (22, 9), color=TEAL, width=2)
        g.dot(16, 15, ACCENT)
    elif key == 'point_center':
        g.oval(16, 16, 10, color=INK)
        g.line((5, 16), (27, 16), color=TEAL, dashed=True)
        g.line((16, 5), (16, 27), color=TEAL, dashed=True)
        g.dot(16, 16, ACCENT)
    elif key == 'point_edge_plane':
        _plane(g)
        g.line((6, 27), (25, 5), color=VIOLET, width=2)
        g.dot(16, 15, TEAL)
    elif key == 'user_coordinate_system':
        for point, color in (((28, 22), ACCENT), ((5, 23), TEAL), ((16, 4), VIOLET)):
            g.arrow((16, 18), point, color)
        g.dot(16, 18, INK)
    elif key == 'axis_normal_through_point':
        _plane(g)
        g.arrow((16, 26), (16, 4), TEAL)
        g.dot(16, 12, ACCENT)
    elif key == 'axis_two_planes':
        g.polygon((4, 18), (16, 10), (28, 15), (15, 24), fill=LIGHT)
        g.polygon((8, 11), (22, 4), (22, 21), (8, 27), fill=LIGHT, color=VIOLET)
        g.line((7, 19), (25, 11), color=TEAL, width=2)
    elif key == 'point_along_path':
        g.arc(2, 5, 28, 25, 0, 175, color=TEAL)
        g.dot(16, 6, ACCENT)
    elif key == 'plane_along_path':
        _plane(g)
        g.arc(2, 5, 28, 25, 0, 175, color=TEAL)
        g.dot(16, 17, ACCENT)
    elif key == 'plane_perpendicular':
        _plane(g)
        g.polygon((11, 24), (24, 19), (24, 5), (11, 10), fill=LIGHT, color=TEAL)
        g.line((11, 24), (24, 19), color=VIOLET, width=2)
    elif key == 'plane_two_edges':
        _plane(g)
        g.line((7, 18), (22, 10), color=TEAL, width=2)
        g.line((12, 24), (27, 16), color=VIOLET, width=2)
    elif key == 'plane_tangent':
        g.oval(15, 17, 8, color=INK)
        g.polygon((22, 4), (28, 9), (28, 28), (22, 23), fill=LIGHT, color=TEAL)
        g.dot(23, 17, ACCENT)
    elif key in ('plane', 'plane_visibility'):
        _plane(g)
        if key == 'plane_visibility':
            g.oval(16, 16, 6, 3, color=VIOLET, fill=LIGHT)
            g.dot(16, 16, VIOLET)
        else:
            g.line((10, 19), (23, 15), color=VIOLET)
    elif key in ('open', 'folder'):
        g.polygon((4, 9), (13, 9), (16, 12), (28, 12), (28, 25), (4, 25), fill=MID)
        if key == 'open':
            g.polygon((4, 25), (8, 15), (30, 15), (26, 25), fill=LIGHT)
    elif key == 'save':
        g.polygon((6, 4), (22, 4), (27, 9), (27, 27), (6, 27), fill=MID)
        g.rect(10, 5, 11, 7, fill=LIGHT)
        g.rect(10, 17, 13, 9, fill=LIGHT)
    elif key == 'data_panel':
        for x in (8, 16, 24):
            for y in (8, 16, 24):
                g.rect(x - 2, y - 2, 4, 4, fill=MID, radius=.8)
    elif key.startswith('style_'):
        style = key.removeprefix('style_')
        shaded = style in ('shaded', 'edges', 'shaded_hidden', 'xray')
        if shaded:
            colors = ('#d4e5ef', '#abc6d9', '#7798b1') if style != 'xray' else ('#edf7fc', '#d2e8f4', '#b9dbe9')
            g.cube(top=colors[0], left=colors[1], right=colors[2])
        else:
            g.polygon((16, 5), (27, 11), (27, 23), (16, 29), (5, 23), (5, 11), color=SHADE)
            g.line((5, 11), (16, 17), (27, 11), color=SHADE)
            g.line((16, 17), (16, 29), color=SHADE)
        if style in ('wireframe', 'wireframe_hidden', 'shaded_hidden'):
            g.line((16, 5), (16, 17), color=VIOLET, width=1.1, dashed=True)
            g.line((5, 23), (16, 17), (27, 23), color=VIOLET, width=1.1, dashed=True)
        if style == 'edges':
            g.line((5, 11), (16, 17), (27, 11), color=INK, width=2.)
            g.line((16, 17), (16, 28), color=INK, width=2.)
    elif key == 'appearance':
        g.oval(15, 15, 11, 10, fill=LIGHT)
        g.oval(10, 11, 2.2, fill=TEAL, color=TEAL)
        g.oval(17, 9.5, 2.2, fill=VIOLET, color=VIOLET)
        g.oval(22, 14, 2.2, fill=ACCENT, color=ACCENT)
        g.oval(10, 19, 2.2, fill=RED, color=RED)
        g.line((16, 25), (25, 16), color=SHADE, width=3)
        g.polygon((15, 24), (20, 24), (14, 30), fill=MID)
    elif key == 'close_panel':
        g.line((9, 9), (23, 23), color=SHADE)
        g.line((23, 9), (9, 23), color=SHADE)
    elif key in ('browser', 'grid', 'view_options'):
        if key == 'browser':
            g.rect(4, 6, 24, 20, fill=LIGHT, radius=2)
            g.line((13, 7), (13, 25))
            for y in (11, 16, 21):
                g.line((7, y), (10, y))
        elif key == 'grid':
            for x in (7, 13, 19, 25):
                g.line((x, 6), (x, 26), width=1.15)
                g.line((6, x), (26, x), width=1.15)
            g.dot(19, 19, TEAL)
        else:
            for x, y in ((11, 8), (22, 16), (15, 24)):
                g.line((5, y), (27, y))
                g.oval(x, y, 2.6, fill=MID)
    else:
        g.polygon((7, 4), (20, 4), (25, 9), (25, 27), (7, 27), fill=LIGHT)
        g.line((20, 4), (20, 9), (25, 9))
        if key in ('import', 'export', 'parametric_convert'):
            a, b = (16, 22), (16, 10)
            if key == 'import':
                a, b = b, a
            g.arrow(a, b, TEAL)
        elif key in ('parametric_new', 'parametric_add'):
            g.line((12, 17), (21, 17), color=TEAL)
            g.line((16.5, 12.5), (16.5, 21.5), color=TEAL)
        else:
            g.line((11, 15), (21, 15))
            g.line((11, 20), (19, 20))


SOLID = set('box cylinder sphere cone torus placed_primitive extrude revolve sweep pipe coil loft combine split_body split_face '
            'fillet fillet_all fillet_selected chamfer chamfer_all chamfer_selected shell offset_solid '
            'shell_sharp shell_rounded hole hole_point_flat hole_point_angle press_pull offset_face offset_face_sets split_body_mixed emboss delete_body frozen_body view_menu projection'.split())
SKETCH = set('sketch line midpoint_line rectangle center_rectangle three_point_rectangle circle circle_center_diameter '
             'circle_2point circle_3point circle_tangent_2 circle_tangent_3 curve center_arc tangent_arc ellipse '
             'ellipse_arc spline fit_spline control_point_spline nurbs periodic_nurbs conic point polygon circumscribed_polygon edge_polygon '
             'slot slot_overall slot_center slot_polyline slot_arc slot_spline slot_composite'.split())
MODIFY = set('trim extend break blend offset offset_copy move move_linear move_rotation move_between_points move_absolute_position align scale mirror rectangular_pattern circular_pattern path_pattern path_direction_pattern construction_pattern entity_mirror construction_mirror material_mirror'.split())
LINK = set('project project_face project_silhouette project_curve project_vertex project_surface include include_curve '
           'intersect intersect_face intersect_edge intersection_curve intersection_sketch_pair relink break_link manage_lost_projections external_component derive_solid derive_to_new derive_sketch derive_parameter_pin motion_link_scalar_pair tangent_slider_relationship animate_model assembly_pose_preset'.split())


def _draw(g, key):
    if key == 'sheet_base_flange':
        g.polygon((4, 17), (18, 8), (28, 12), (14, 21), fill='#bccfdd')
        g.polygon((4, 17), (14, 21), (28, 12), (28, 16), (14, 25), (4, 21), fill='#7195b4')
        g.oval(16, 15, 3.4, 1.8, fill='#e7f2f7')
    elif key == 'sheet_flat_pattern':
        g.polygon((5, 9), (24, 6), (28, 22), (9, 25), fill='#bccfdd')
        g.line((13, 8), (17, 24), color='#5c84aa', width=1.6)
        g.line((18, 7), (22, 23), color='#5c84aa', width=1.6)
    elif key in ('sheet_parallel_bends', 'sheet_position_bends', 'sheet_opposite_returns'):
        g.polygon((4, 9), (12, 5), (18, 8), (10, 12), fill='#bccfdd')
        g.polygon((4, 9), (10, 12), (18, 19), (12, 16), fill='#8fbce0')
        g.polygon((12, 16), (18, 19), (28, 14), (22, 11), fill='#bccfdd')
        g.polygon((22, 11), (28, 14), (28, 22), (22, 19), fill='#8fbce0')
        g.line((12, 16), (18, 19), color=TEAL, width=1.5)
        g.line((22, 11), (28, 14), color=TEAL, width=1.5)
    elif key == 'sheet_edge_flange':
        g.polygon((4, 17), (18, 11), (28, 15), (14, 22), fill='#bccfdd')
        g.polygon((4, 17), (14, 22), (28, 15), (28, 18), (14, 25), (4, 20), fill='#7195b4')
        g.polygon((18, 11), (28, 15), (28, 7), (18, 3), fill='#8fbce0')
        g.line((18, 11), (28, 15), color=TEAL, width=1.5)
    elif key == 'plastic_screw_boss':
        g.polygon((4, 22), (15, 16), (28, 21), (18, 27), fill='#a0c9e2')
        g.rect(10, 10, 12, 10, fill='#7eadcf')
        g.oval(16, 20, 6, 2.8, fill='#7eadcf')
        g.oval(16, 10, 6, 3, fill='#c9e5f2')
        g.oval(16, 10, 2.8, 1.35, fill='#436985')
    elif key == 'tessellate_body':
        g.polygon((4, 12), (14, 6), (27, 11), (17, 18), fill=LIGHT)
        g.polygon((4, 12), (17, 18), (27, 11), (27, 23), (17, 28), (4, 22), fill='#adcec6')
        g.line((17, 18), (17, 28))
        g.line((4, 22), (17, 18), (27, 23))
    elif key == 'mesh_combine_face_groups':
        g.polygon((4, 17), (14, 6), (27, 16), (18, 24), fill='#adcec6')
        g.line((4, 17), (17, 15), (14, 6), width=1.2)
        g.arrow((8, 24), (15, 20), TEAL)
        g.arrow((28, 23), (20, 20), TEAL)
    elif key == 'mesh_generate_face_groups':
        g.polygon((4, 17), (14, 6), (17, 15), fill='#90c3e3')
        g.polygon((14, 6), (27, 16), (17, 15), fill='#e7ae75')
        g.polygon((4, 17), (17, 15), (18, 24), fill='#9dc4a5')
        g.polygon((17, 15), (27, 16), (18, 24), fill='#b9aadf')
    elif key == 'mesh_section_sketch':
        g.polygon((4, 18), (14, 8), (28, 15), (18, 25), fill='#b1d1cc')
        g.line((14, 8), (18, 25), width=1.1)
        g.line((4, 18), (28, 15), width=1.1)
        g.line((7, 15), (16, 20), (25, 16), color='#df833a', width=2.1)
    elif key == 'mesh_convert_faceted':
        g.polygon((4, 16), (12, 5), (20, 16), (12, 22), fill='#a7c8dc')
        g.line((4, 16), (20, 16))
        g.line((12, 5), (12, 22))
        g.arrow((20, 12), (27, 12), TEAL)
        g.polygon((19, 22), (25, 17), (30, 22), (25, 27), fill='#bddad1')
    elif key == 'mesh_plane_cut':
        g.polygon((4, 17), (14, 6), (27, 16), (18, 24), fill='#adcec6')
        g.line((4, 17), (17, 15), (14, 6))
        g.line((17, 15), (27, 16))
        g.line((17, 15), (18, 24))
        g.polygon((9, 6), (22, 12), (22, 25), (9, 19), color=TEAL)
    elif key == 'mesh_reduce_ribbon':
        g.polygon((4, 17), (14, 6), (27, 16), (18, 24), fill='#adcec6')
        g.line((4, 17), (17, 15), (14, 6))
        g.line((17, 15), (27, 16))
        g.line((17, 15), (18, 24))
        g.arrow((26, 22), (26, 29), TEAL)
    elif key == 'parts_list':
        g.rect(5, 5, 22, 23, fill='#c6dce7', radius=2)
        for y in (11, 17, 23):
            g.line((9, y), (23, y), width=1.3)
        g.line((16, 8), (16, 26), width=1.2)
    elif key in ('manage_materials', 'physical_material'):
        g.rect(5, 7, 21, 20, fill=LIGHT, radius=2)
        g.line((10, 7), (10, 27), color=SHADE)
        g.line((13, 13), (23, 13), color=SHADE)
        g.line((13, 18), (23, 18), color=TEAL)
        g.line((13, 23), (23, 23), color=SHADE)
        if key == 'physical_material':
            g.oval(24, 24, 4., fill=LIGHT, color=TEAL)
    elif key == 'check_model_geometry':
        g.polygon((5, 12), (14, 7), (24, 12), (14, 17), fill=LIGHT)
        g.polygon((5, 12), (14, 17), (24, 12), (24, 22), (14, 27), (5, 22), fill=MID)
        g.line((15, 20), (20, 24), (28, 16), color=TEAL, width=2.5)
    elif key == 'sketch_text_frame':
        g.rect(4, 6, 24, 20, color=TEAL)
        g.line((10, 12), (22, 12), width=2.)
        g.line((16, 12), (16, 21), width=2.)
    elif key in SOLID:
        _solid(g, key)
    elif key in SKETCH:
        _draw_sketch(g, key)
    elif key in MODIFY:
        _modify(g, key)
    elif key.startswith('dimension'):
        _dimension(g, key)
    elif key.startswith('constraint'):
        _constraint(g, key)
    elif key in LINK:
        _link(g, key)
    else:
        _utility(g, key)


@lru_cache(maxsize=224)
def _raster_icon(kind, ink=None, surface=None):
    icon = QtGui.QIcon()
    chrome_colors = None if ink is None else (QtGui.QColor(ink), QtGui.QColor(surface))
    for size in (32, 64):
        pixmap = QtGui.QPixmap(size, size)
        pixmap.fill(QtCore.Qt.transparent)
        painter = QtGui.QPainter(pixmap)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.scale(size / 32, size / 32)
        try:
            _draw(Glyph(painter, chrome_colors), kind)
        finally:
            painter.end()
        icon.addPixmap(pixmap)
    return icon


def tool_icon(kind):
    if kind in ('export_fusion_archive', 'export_step', 'export_native_package', 'drawing_export_svg',
                'drawing_export_pdf', 'drawing_export_circular_csv', 'export_dxf', 'save_as_mesh', 'capture_image'):
        kind = 'export'
    return QtGui.QIcon(_raster_icon(kind if isinstance(kind, str) else 'feature'))


def chrome_icon(kind, palette):
    """Use neutral shell icons without changing the model/feature symbols."""
    ink = palette.color(QtGui.QPalette.ColorRole.WindowText).name()
    surface = palette.color(QtGui.QPalette.ColorRole.Button).name()
    return QtGui.QIcon(_raster_icon(kind, ink, surface))
