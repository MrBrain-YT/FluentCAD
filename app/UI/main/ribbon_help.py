"""Small original tool clips for the Design and Sketch toolbars (no scene or network access)."""
from functools import lru_cache
from html import escape

from PySide6 import QtCore, QtGui, QtSvg, QtWidgets
from UI.main.ribbon_help_geometry import DIAGRAMS as _NATIVE_DIAGRAMS, HELP as _NATIVE_HELP
from UI.main.ribbon_language import RUSSIAN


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
    'sweep': (
        'M53 88C79 33 133 20 195 36L191 55C137 48 109 62 77 103Z '
        'M77 103C67 102 59 97 53 88M195 36C201 41 199 51 191 55',
        'M65 94C101 44 137 32 194 46M53 88C56 80 67 86 77 103'),
    'linear_solid_sweep': (
        'M49 85L68 62 92 69 75 93ZM49 85v18l26 7 17-24V69M75 93v17 '
        'M68 62L164 29l24 7-96 33M188 36v17L92 86M75 110l96-33 17-24',
        'M105 99L197 67m-14-2 14 2-9 10'),
    'pipe': (
        'M57 92V62c0-21 17-38 38-38h87v22H95a16 16 0 0 0-16 16v30 '
        'M182 24c12 0 12 22 0 22s-12-22 0-22M57 92c0 12 22 12 22 0s-22-12-22 0',
        'M68 92V62c0-15 12-27 27-27h87M181 30c5 0 5 10 0 10s-5-10 0-10'),
    'loft': (
        'M53 85C53 105 109 108 133 94s4-28-25-28-55 9-55 19Z '
        'M53 85C66 62 80 51 115 33M133 94c10-21 32-37 60-50',
        'M115 33c0-12 26-18 50-16s39 13 28 27-36 17-58 11-27-13-20-22Z'),
    'loft_surface': ('M50 93L78 45 191 27 194 63Z M89 85l28-46M128 77l29-44M168 68l24-39',
                     'M50 93L194 63M78 45L191 27'),
    'ruled_surface_loft': ('M47 95L65 67 64 46 84 19l118 21-14 24 7 27-10 17Z',
                           'M47 95l138 13M65 67l130 24M64 46l124 18M84 19l118 21'),
    'sweep_surface': ('M48 91C87 97 68 74 105 70L185 27C147 25 163 53 125 48Z '
                      'M61 79l77-45M82 84l80-45',
                      'M48 91C87 97 68 74 105 70M48 91l77-43m-14 0h14l-7 12'),
    'coil': ('M64 90v-8M185 90v-8M124 15v95M64 30h121M64 77h121',
             'M64 89C64 105 184 102 184 87c0-14-120-3-120-18s120-4 120-17S64 50 64 35s120-4 120-16'),
    'select_by_boundary': (
        'M38 85l78-30 70 26-78 27ZM111 57V28l47-18v35l-47 20M111 28l43 17 4-35',
        'M72 55l71-28 54 25-71 28ZM72 55v30l54 24 71-27V52M126 80v29'),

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
    'sweep': ('Select a closed profile and a connected path. Review the solid before applying; guide rails are optional.',
              'Выберите замкнутый профиль и связную траекторию. Проверьте тело перед применением. Направляющая необязательна.'),
    'linear_solid_sweep': (
        'Choose a tool body and path. Non-spherical tools follow a straight path; spheres can also follow supported circular edges.',
        'Выберите тело-инструмент и траекторию. Обычные тела идут по прямой; для шара доступны также поддерживаемые круговые рёбра.'),
    'pipe': ('Select connected sketch curves or a supported model edge. Set the section size and optional wall thickness.',
             'Выберите связанные кривые эскиза или поддерживаемое ребро. Задайте размер сечения и при необходимости толщину стенки.'),
    'loft': ('Place closed profiles in order. Add guides that meet the section boundaries, or use a supported centerline.',
             'Расположите замкнутые профили по порядку. Добавьте направляющие через контуры сечений или поддерживаемую осевую линию.'),
    'loft_surface': ('Select straight sections on different parallel sketch planes. Review the open surface between them.',
                     'Выберите прямые сечения в разных параллельных плоскостях. Проверьте открытую поверхность между ними.'),
    'ruled_surface_loft': ('Order two to eight supported open sections. The exact surface passes through each section without adding thickness.',
                           'Упорядочите от двух до восьми поддерживаемых открытых сечений. Поверхность проходит через них без добавления толщины.'),
    'sweep_surface': ('Choose an open section and a straight path meeting at an endpoint. The section keeps its orientation.',
                      'Выберите открытое сечение и прямую траекторию с общей конечной точкой. Ориентация сечения сохраняется.'),
    'coil': ('Choose an axis, then set the diameter and turns. Change the mode for a flat spiral.',
             'Выберите ось, затем задайте диаметр и число витков. Для плоской спирали переключите режим.'),
    'select_by_boundary': ('Set a box in world coordinates and choose the geometry type. Include contact or require complete containment.',
                           'Задайте коробку в мировых координатах и тип геометрии. Выберите, учитывать касания или выделять только объекты целиком внутри объёма.'),

}


_DIAGRAMS.update(_NATIVE_DIAGRAMS)
_HELP.update(_NATIVE_HELP)


@lru_cache(maxsize=96)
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


def ribbon_help_html(action, locale, scale=1, *, variants=False):
    key = action.property('toolKey')
    if key not in _HELP:
        return None
    description = _HELP[key][locale == 'Russian']
    title = escape(action.text().replace('&', ''))
    shortcut = action.property('shortcutLabel')
    if shortcut:
        title += ' · ' + escape(shortcut)
    if variants:
        hint = 'Right-click for variants'
        description += '<br><i>' + (RUSSIAN[hint] if locale == 'Russian' else hint) + '</i>'
    return (f'<qt><table width="250" cellpadding="3"><tr><td><b>{title}</b></td></tr>'
            f'<tr><td>{escape(description)}</td></tr><tr><td>'
            f'<img width="250" height="120" src="data:image/png;base64,{_clip(key, scale)}">'
            '</td></tr></table></qt>')


def show_ribbon_help(widget, action, point, bounds, locale):
    if action.isEnabled():
        markup = ribbon_help_html(action, locale, 2 if widget.devicePixelRatioF() > 1 else 1,
                                  variants=widget.property('hasVariants'))
        if markup:
            QtWidgets.QToolTip.showText(point, markup, widget, bounds)
            return True
    return False
