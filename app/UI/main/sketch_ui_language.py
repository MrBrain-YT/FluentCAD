"""Local vocabulary for the sketch palette and its viewport editors."""
from PySide6 import QtCore, QtWidgets


_RU = {
    'Sketch palette': 'Палитра эскиза',
    'Expand or collapse Sketch Palette': 'Развернуть или свернуть палитру эскиза',
    'Sketch line type': 'Тип линии эскиза',
    'Normal': 'Обычная',
    'Construction': 'Вспомогательная',
    'Centerline': 'Осевая',
    'Look directly at the active sketch plane': 'Ориентировать вид перпендикулярно плоскости эскиза',
    'Snap to the sketch grid': 'Привязывать точки к узлам сетки эскиза',
    'Temporarily clip the model at the active sketch plane': 'Временно рассечь модель плоскостью эскиза',
    'Points': 'Точки',
    'Points and intersections': 'Точки и пересечения',
    'Projected geometry': 'Проекции',
    'Grid step': 'Шаг сетки',
    'Sketch grid spacing': 'Шаг сетки эскиза',
    'Grid spacing is locked in Grid and Snaps.': 'Шаг зафиксирован в настройках сетки и привязок.',
    'Finish the active tool to review constraints.': 'Завершите команду, чтобы проверить ограничения.',
    'Find free geometry': 'Найти свободные объекты',
    'Degrees of freedom…': 'Степени свободы…',
    'Draw spatial curves in this sketch without finishing it': 'Строить пространственные кривые в текущем эскизе',
    '3D drawing plane': 'Плоскость 3D-эскиза',
    'Inspect this sketch from an isometric direction': 'Показать эскиз в изометрии',
    'Scene axis lock': 'Фиксация оси',
    'Free in plane': 'В плоскости',
    '3D curve type': 'Тип 3D-кривой',
    '3-point arc': 'Дуга по трём точкам',
    'Fit-point spline': 'Сплайн по точкам',
    '3D curves in this sketch': '3D-кривые эскиза',
    'Point to edit in the 3D curve': 'Изменяемая точка 3D-кривой',
    '3D point X': 'Координата X точки',
    '3D point Y': 'Координата Y точки',
    '3D point Z': 'Координата Z точки',
    'Work plane': 'Рабочая плоскость',
    'Plane through edge midpoint': 'Через середину ребра',
    'Plane through vertex': 'Через вершину',
    'Set offset': 'Задать смещение',
    'Reset': 'Сбросить',
    'Plane offset': 'Смещение',
    'Orientation': 'Ориентация',
    'Coordinates': 'Координаты',
    'Break': 'Разорвать',
    'Blend Curve (G1)': 'Переходная кривая (G1)',
    'Offset Copy': 'Копия со смещением',
    'Chain selection': 'Выбор цепочки',
    'Corner join': 'Сопряжение',
    'Bevel': 'Фаска',
    'Round': 'Скругление',
    'Both sides': 'В обе стороны',
    'Create two linked offsets at the same positive distance': 'Создать два связанных смещения на одинаковое расстояние',
    'Match topology': 'Сохранить топологию',
    'Keep one exact curve per source segment; reject joins that add or remove curves':
        'Сохранить по одной кривой для каждого сегмента. Исключить стыки, меняющие число кривых.',
    'Setback': 'Отступ',
    'Select Axis': 'Выбрать ось',
    'Rotate in the sketch plane about the current pivot': 'Повернуть в плоскости эскиза вокруг заданного центра',
    'Pivot': 'Центр вращения',
    'Set Pivot': 'Задать центр вращения',
    'Center Pivot on Selection': 'В центр выделения',
    'Point to point': 'По двум точкам',
    'Factor': 'Коэффициент',
    'Center': 'Центр',
    'Select Center': 'Выбрать центр',
    'Rectangular Pattern': 'Прямоугольный массив',
    'Circular Pattern': 'Круговой массив',
    'Count X': 'Количество по X',
    'Count Y': 'Количество по Y',
    'Count': 'Количество',
    'Distance mode X': 'Режим по X',
    'Distance mode Y': 'Режим по Y',
    'Extent': 'Общая длина',
    'Spacing is the distance between neighbors. Extent is the total distance from the first instance to the last.':
        'Интервал задаёт расстояние между соседями, общая длина — от первого экземпляра до последнего.',
    'Use an odd count including the original at the center. A count of 1 leaves this direction unchanged.':
        'Задайте нечётное число с оригиналом в центре. При 1 копий по этому направлению не будет.',
    'Include copy positions (X:Y)': 'Позиции копий (X:Y)',
    'Include circular copy positions': 'Позиции копий по окружности',
    'Original (0:0) is always included.': 'Оригинал (0:0) всегда включён.',
    'Original (0) is always included.': 'Оригинал (0) всегда включён.',
    'Show Suppression on Canvas': 'Показать исключения на эскизе',
    'Select Direction': 'Выбрать направление',
    'Use Perpendicular Direction': 'Перпендикулярно первой оси',
    'Sweep': 'Угол охвата',
    'Angular Spacing': 'Распределение',
    'Full': 'Полный круг',
    'Symmetric': 'Симметрично',
    'Edit Rectangular Pattern': 'Правка прямоугольного массива',
    'Edit Circular Pattern': 'Правка кругового массива',
    'Edit Sketch Mirror': 'Правка отражения',
    'Change Mirror Axis': 'Изменить ось отражения',
    'Change Center': 'Изменить центр',
    'Change Direction': 'Изменить направление',
    'Edit sketch fillet…': 'Правка скругления',
    'Edit sketch chamfer…': 'Правка фаски',
    'Derived radius': 'Расчётный радиус',
    'Contact station (0–1)': 'Положение касания (0–1)',
    'Flip retained side': 'Сменить сохраняемую сторону',
    'Save the changes and close the editor': 'Сохранить изменения и закрыть редактор',
    'Enter valid counts and distances before applying.': 'Проверьте количество и расстояния.',
    'Enter valid chamfer dimensions before applying.': 'Проверьте размеры фаски.',
    'Enter a number or arithmetic expression, e.g. 10 / 2 or 1 in + 2 mm':
        'Введите число или выражение, например 10 / 2 или 1 in + 2 mm.',
    'Choose an open line, arc or spline.': 'Выберите незамкнутую линию, дугу или сплайн.',
    'Choose a line, conic or spline.': 'Выберите линию, коническую кривую или сплайн.',
    'Trim: move the cursor toward the part to trim, then click to apply.':
        'Укажите щелчком участок для обрезки.',
    'Extend: move the cursor toward the end to extend, then click to apply.':
        'Укажите щелчком конец для удлинения.',
    'Break: click the selected segment.': 'Щёлкните выбранный сегмент.',
    'Break: pick a segment, arc, open spline, or a closed curve with two crossings.':
        'Выберите сегмент, дугу, открытый сплайн или замкнутую кривую с двумя пересечениями.',
    'Break: hover the closed curve between two exact crossings.':
        'Наведите указатель на участок кривой между пересечениями.',
    'Break a closed curve at two bounding intersections.': 'Разделите замкнутую кривую по двум пересечениям.',
    'Break: click to split at the two nearest bounding intersections.':
        'Щёлкните для разделения по двум ближайшим пересечениям.',
    'Break: snapped to the exact intersection. Click to split.':
        'Привязка к пересечению. Щёлкните для разделения.',
    'Break: click to split into two connected segments.': 'Щёлкните, чтобы получить два связанных сегмента.',
    'Segment split. Continue selecting segments or press Enter to finish.':
        'Сегмент разделён. Выберите следующий или завершите команду клавишей Enter.',
    'Offset copy requires a line, circular arc or circle. Use Offset for splines and ellipses.':
        'Выберите отрезок, дугу или окружность. Для сплайнов и эллипсов используйте «Смещение».',
    'Offset: click a chain, a profile, or its segments. Press Enter to apply.':
        'Выберите цепочку, профиль или его сегменты. Нажмите Enter для применения.',
    'Offset: select the source chain first.': 'Сначала выберите исходную цепочку.',
    'Click to select this profile boundary.': 'Щёлкните, чтобы выбрать границу профиля.',
    'Enter a positive distance for both sides.': 'Укажите положительное расстояние для обеих сторон.',
    'Enter a signed distance. A negative value offsets to the opposite side.':
        'Укажите расстояние. Отрицательное значение меняет сторону смещения.',
    'Enter an offset distance or parameter.': 'Введите расстояние смещения или параметр.',
    'Fillet: click a corner or select its two segments.': 'Выберите угол или два его сегмента.',
    'Chamfer: click a corner or select its two segments.': 'Выберите угол или два его сегмента.',
    'Select the second segment sharing an endpoint.': 'Выберите второй сегмент с общей конечной точкой.',
    'Select both segments of the corner first.': 'Сначала выберите оба сегмента угла.',
    'Click the part of each straight line you want to keep.': 'Укажите сохраняемый участок каждой прямой.',
    'Click the first fillet station, then the part of the second line to keep.':
        'Укажите начало скругления и сохраняемую часть второй прямой.',
    'Click to select this corner.': 'Щёлкните, чтобы выбрать этот угол.',
    'Edit the existing corner. The source curves remain linked.':
        'Измените угол. Связи с исходными кривыми сохранятся.',
    'Apply to keep the previewed corner.': 'Нажмите «Применить», чтобы сохранить угол.',
    'Mirror: select curves and points, then press Enter or click Select Axis.':
        'Выберите кривые и точки, затем нажмите Enter или «Выбрать ось».',
    'Select a straight segment for the mirror axis.': 'Выберите прямой сегмент для оси отражения.',
    'Click to select this mirror axis.': 'Щёлкните, чтобы выбрать ось отражения.',
    'Select at least one curve or point to mirror.': 'Выберите хотя бы одну кривую или точку для отражения.',
    'Click a straight sketch segment to select the mirror axis.': 'Укажите прямой сегмент для оси отражения.',
    'Select the new mirror axis before applying.': 'Укажите новую ось отражения.',
    'The mirror axis is unchanged.': 'Ось отражения не изменилась.',
    'The selected geometry already lies on or is symmetric about this axis.':
        'Выбранная геометрия лежит на оси или уже симметрична относительно неё.',
    'Move / Copy: select curves and points by clicking or dragging a box, then enter the displacement and angle.':
        'Выберите кривые и точки щелчком или рамкой. Задайте смещение и угол.',
    'Select the curves or points to move first.': 'Сначала выберите кривые или точки для перемещения.',
    'Click a named point or any position on the sketch plane to set the pivot.':
        'Укажите центр вращения в точке эскиза или в любом месте на его плоскости.',
    'Select the original reference point for the move.': 'Выберите начальную точку перемещения.',
    'Select where the reference point should end up.': 'Выберите конечную точку перемещения.',
    'Scale: select geometry, then click Select Center.': 'Выберите геометрию, затем нажмите «Выбрать центр».',
    'Click a point on the sketch plane for the scale center.': 'Укажите центр масштабирования на плоскости эскиза.',
    'Rectangular Pattern: select curves and points, then click Select Direction.':
        'Выберите кривые и точки, затем нажмите «Выбрать направление».',
    'Circular Pattern: select curves and points, then click Select Center.':
        'Выберите кривые и точки, затем нажмите «Выбрать центр».',
    'Select the first pattern direction before the second.': 'Сначала укажите первое направление массива.',
    'Click a straight sketch segment for the direction.': 'Задайте направление прямым сегментом эскиза.',
    'Click a straight sketch segment for the first direction.': 'Укажите прямой сегмент для первого направления.',
    'Click a straight sketch segment for the second direction.': 'Укажите прямой сегмент для второго направления.',
    'Click a point or a location on the sketch plane for the center.': 'Укажите центр на плоскости эскиза.',
    'Click to select this direction.': 'Щёлкните, чтобы выбрать направление.',
    'Click a new sketch point or location for the center.': 'Укажите новый центр массива.',
    'All pattern instances coincide with the source.': 'Все копии совпадают с оригиналом.',
    'Pattern settings are unchanged.': 'Параметры массива не изменились.',
    **dict.fromkeys((f'Press Enter or click Apply {action}.' for action in ('Pattern', 'Corner', 'Mirror', 'Transform')),
                    'Нажмите Enter или «Применить».'),
    **dict.fromkeys((f'{name}: hover over a segment to preview.' for name in ('Trim', 'Extend', 'Offset')),
                    'Для предварительного просмотра наведите указатель на сегмент.'),
    **dict.fromkeys((f'{name} preview. Click to apply or press Enter to finish.' for name in ('Trim', 'Extend', 'Offset')),
                    'Щёлкните для применения или нажмите Enter для завершения команды.'),
    **dict.fromkeys((f'{name} applied. Continue selecting segments or press Enter to finish.'
                     for name in ('Trim', 'Extend', 'Offset')),
                    'Готово. Выберите следующий сегмент или завершите команду клавишей Enter.'),
    **dict.fromkeys(('Apply Offset', 'Apply Corner', 'Apply Mirror', 'Apply Transform',
                     'Apply Scale', 'Apply Pattern'), 'Применить'),
}


def sketch_text(language, source):
    if language is None:
        return source
    if getattr(language, 'locale', None) == 'Russian':
        if source in _RU:
            return _RU[source]
        if source.startswith('Include copy '):
            return 'Включить копию ' + source.removeprefix('Include copy ')
        if source.startswith('Offset preview: '):
            return 'Смещение ' + source.removeprefix('Offset preview: ')
        if source.startswith(('Mirror applied. ', 'Transform applied. ', 'Pattern applied. ', 'Fillet applied. ',
                              'Chamfer applied. ', 'Associative offset applied. ', 'Two-sided offset applied. ')):
            return 'Готово. ' + sketch_text(language, source.partition(' applied. ')[2])
        if source.startswith('Radius: ') and ' mm. ' in source:
            radius, message = source.removeprefix('Radius: ').split(' mm. ', 1)
            return f'Радиус {radius} мм. ' + sketch_text(language, message)
        for suffix, translated in (
                (' Hold the left button and sweep across several regions to trim them together.',
                 ' Для обрезки нескольких участков проведите по ним с зажатой левой кнопкой.'),
                (' Nearby intersections snap exactly.', ' Действует привязка к пересечениям.')):
            if source.endswith(suffix):
                return sketch_text(language, source.removesuffix(suffix)) + translated
        if source.startswith('Current count expression: '):
            formula = source.removeprefix('Current count expression: ').removesuffix('. Changing the count replaces it.')
            return f'Формула количества — {formula}. Изменение количества заменит формулу.'
        for prefix, translated in (('Signed distance (', 'Со знаком ('), ('Distance (', 'Расстояние (')):
            if source.startswith(prefix):
                return translated + source[len(prefix):]
    return language.text(source)


def translate_choices(combo, language):
    """Translate static choices without changing currentData or firing an edit."""
    role = QtCore.Qt.UserRole + 82
    with QtCore.QSignalBlocker(combo):
        for index in range(combo.count()):
            source = combo.itemData(index, role)
            if source is None:
                source = combo.itemText(index)
                combo.setItemData(index, source, role)
            combo.setItemText(index, sketch_text(language, source))


def translate_controls(root, language):
    """Keep local overrides reversible even when ShellLanguage translated the tree first."""
    def translate(widget, field):
        current = widget.property(field)
        if not current:
            return
        key = '' if field == 'text' else field
        source = current
        for prefix in ('sketch', 'shell'):
            if current == widget.property(prefix + 'Display' + key):
                source = widget.property(prefix + 'Original' + key)
                break
        value = sketch_text(language, source)
        if value != current:
            widget.setProperty('sketchOriginal' + key, source)
            widget.setProperty('sketchDisplay' + key, value)
            widget.setProperty(field, value)

    for widget in (root, *root.findChildren(QtWidgets.QWidget)):
        if isinstance(widget, (QtWidgets.QAbstractButton, QtWidgets.QLabel)):
            translate(widget, 'text')
        elif isinstance(widget, QtWidgets.QGroupBox):
            translate(widget, 'title')
        translate(widget, 'toolTip')
        translate(widget, 'accessibleName')
