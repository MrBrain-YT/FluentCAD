"""Small original tool clips for the Design and Sketch toolbars (no scene or network access)."""
from functools import lru_cache
from html import escape

from PySide6 import QtCore, QtGui, QtSvg, QtWidgets


# Each diagram highlights the input in blue and the resulting geometry in grey.
_BOX = ('M52 57l62-23 51 21-62 23z M52 57v28l51 21V78 M103 106l62-24V55')
_UP = 'M191 85V42m-9 10 9-10 9 10'


def _sketch_points(*points):
    return ' '.join(f'M{x - 3} {y}a3 3 0 1 0 6 0a3 3 0 1 0-6 0' for x, y in points)


_DIAGRAMS = {
    'extrude': (_BOX, 'M52 85l62-23 51 20-62 24z ' + _UP),
    'move': (_BOX + ' M85 37l62-23 51 21-34 13', 'M131 81l65 12m-12-11 12 11-15 6 M131 81V19m-9 10 9-10 9 10'),
    'fillet_selected': ('M58 90V35h93l30 28v29H58z M67 82h68q20 0 20-20V42',
                        'M135 82q20 0 20-20V42'),
    'patch_surface': ('M66 68l94-43 25 43-94 32z', 'M66 68l94-43 25 43-94 32z'),
    'sheet_base_flange': ('M58 73l90-38 49 24-91 39z M58 73v9l48 24 91-38v-9',
                          'M58 73l90-38 49 24-91 39z'),
    'plastic_screw_boss': ('M48 80l103-37 52 23-103 38z M105 78V36m53 42V36 M105 78a26 10 0 1 0 53 0',
                           'M105 36a26 11 0 1 0 53 0a26 11 0 1 0-53 0 M119 36a12 5 0 1 0 24 0a12 5 0 1 0-24 0'),
    'insert_mesh': ('M64 87l58-65 62 59-58 21z M64 87l62-26 58 20 M122 22l4 80 M126 61l28-10m-59 2 31 8',
                    'M64 87l58-65 62 59-58 21z'),
    'inspect': ('M66 70l77-31 50 21-77 31z M66 70v17l50 21 77-31V60',
                'M62 50l78-30m-68 31-10-1 6-8m62-21 10-1-6 8 M66 61v-7m77-18V25'),
    'curve': ('M60 67.5H190', 'M60 67.5A75 75 0 0 1 190 67.5 ' +
              _sketch_points((60, 67.5), (125, 30), (190, 67.5))),
    'center_arc': ('M118 30V90H178', 'M178 90A60 60 0 0 0 118 30 ' +
                   _sketch_points((118, 30), (118, 90), (178, 90))),
    'tangent_arc': ('M48 91H105', 'M105 91A66 66 0 0 0 171 25 ' +
                    _sketch_points((105, 91), (171, 25))),
}

_HELP = {
    'extrude': ('Extend a closed sketch profile or face into a solid. Choose the distance and whether to join, cut, or create a body.',
                'Вытяните замкнутый профиль или грань. Задайте расстояние и выберите объединение, вырез или новое тело.'),
    'move': ('Select one or more bodies. Drag an arrow to move, a pad to slide in a plane, or an arc to turn.',
             'Выберите одно или несколько тел. Стрелка перемещает по оси, площадка — в плоскости, дуга поворачивает.'),
    'fillet_selected': ('Pick edges and enter a radius to round them without moving the adjacent faces.',
                        'Выберите рёбра и введите радиус, чтобы скруглить их, не сдвигая соседние грани.'),
    'patch_surface': ('Create a surface without thickness from a supported closed profile.',
                      'Создайте поверхность без толщины по поддерживаемому замкнутому профилю.'),
    'sheet_base_flange': ('Turn one flat sketch profile into a sheet body with a uniform thickness.',
                          'Создайте листовое тело постоянной толщины по одному плоскому профилю.'),
    'plastic_screw_boss': ('Add a raised boss to a flat face. Choose its height, diameter, and optional hole.',
                           'Добавьте бобышку на плоскую грань. Задайте высоту, диаметр и, при необходимости, отверстие.'),
    'insert_mesh': ('Import an STL, OBJ, or 3MF as a separate triangle mesh. Insertion does not convert it to a solid.',
                    'Импортируйте STL, OBJ или 3MF как отдельную сетку треугольников, без преобразования в твёрдое тело.'),
    'inspect': ('Select model geometry to measure distances or angles without changing the model.',
                'Выберите геометрию модели, чтобы измерить расстояние или угол без изменения модели.'),
    'curve': ('Pick the two endpoints, then a point on the arc. To set the size exactly, enter a radius before placing the third point.',
              'Выберите два конца, затем точку на дуге. Для точного размера введите радиус перед размещением третьей точки.'),
    'center_arc': ('Set the center, then the start. Pick the end or enter a sweep angle.',
                   'Укажите центр, затем начало дуги. Выберите конец или введите угол раствора.'),
    'tangent_arc': ('Start at the end of a line or an arc to keep tangency. Pick the second endpoint or enter a radius.',
                    'Начните с конца отрезка или дуги, чтобы сохранить касательность. Выберите второй конец или введите радиус.'),
}


@lru_cache(maxsize=24)
def _clip(key, scale):
    shape, accent = _DIAGRAMS[key]
    renderer = QtSvg.QSvgRenderer(QtCore.QByteArray(f'''
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 250 120">
            <rect width="250" height="120" rx="8" fill="#222b37"/>
            <path d="{shape}" stroke="#c6d2e1" fill="none" stroke-width="2.1" stroke-linejoin="round"/>
            <path d="{accent}" stroke="#64b6ff" fill="none" stroke-width="3" stroke-linecap="round"
                  stroke-linejoin="round"/>
        </svg>'''.encode()))
    raster = QtGui.QImage(250 * scale, 120 * scale, QtGui.QImage.Format_ARGB32_Premultiplied)
    raster.fill(QtCore.Qt.transparent)
    paint = QtGui.QPainter(raster)
    paint.setRenderHint(QtGui.QPainter.Antialiasing)
    renderer.render(paint)
    paint.end()
    buffer = QtCore.QBuffer()
    buffer.open(QtCore.QIODevice.WriteOnly)
    raster.save(buffer, 'PNG')
    return bytes(buffer.data().toBase64()).decode('ascii')


def ribbon_help_html(action, locale, scale=1):
    key = action.property('toolKey')
    if key not in _HELP:
        return None
    description = _HELP[key][locale == 'Russian']
    title = escape(action.text().replace('&', ''))
    shortcut = action.property('shortcutLabel')
    if shortcut:
        title += ' · ' + escape(shortcut)
    return (f'<qt><table width="250" cellpadding="3"><tr><td><b>{title}</b></td></tr>'
            f'<tr><td>{escape(description)}</td></tr><tr><td>'
            f'<img width="250" height="120" src="data:image/png;base64,{_clip(key, scale)}">'
            '</td></tr></table></qt>')


def show_ribbon_help(widget, action, point, bounds, locale):
    if action.isEnabled():
        markup = ribbon_help_html(action, locale, 2 if widget.devicePixelRatioF() > 1 else 1)
        if markup:
            QtWidgets.QToolTip.showText(point, markup, widget, bounds)
            return True
    return False
