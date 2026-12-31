"""Adaptive sizing and presentation of embedded command fields."""

import re

from PySide6 import QtCore, QtWidgets


_RU = {
    'Thin': 'Тонкое',
    'Select': 'Выбрать',
    '{count} selected': 'Выбрано: {count}',
    '{count} curves selected': 'Выбрано кривых: {count}',
    '{count} curves from {seeds} seeds': 'Кривых: {count}, исходных: {seeds}',
    'Start': 'Начало',
    'Start object': 'Объект начала',
    'Start plane': 'Плоскость начала',
    'Start offset': 'Смещение начала',
    'Extent Type': 'Граница',
    'Profile Plane': 'Плоскость профиля',
    'Object: Face': 'Грань объекта',
    'Object: Plane': 'Плоскость объекта',
    'Through all (Cut / Intersect)': 'Через всё',
    'Through All (Cut / Intersect)': 'Через всё',
    'To Object': 'До объекта',
    'Measurement': 'Измерение',
    'Half Length': 'Половина длины',
    'Whole Length': 'Полная длина',
    'Flip direction': 'Обратить направление',
    'Wall Thickness': 'Толщина стенки',
    'Wall Location': 'Положение стенки',
    'Highlight added and removed material': 'Показать изменение объёма',
    'Select a profile or planar face, or choose a sketch in the Browser or Timeline.':
        'Выберите профиль или плоскую грань в модели либо эскиз в дереве или истории.',
    'Pick': 'Выбор',
    'Radius Type': 'Тип радиуса',
    'Radius Points': 'Точки радиуса',
    'Variable': 'Переменный',
    'Constant': 'Постоянный',
    'Asymmetric': 'Асимметричный',
    'Chord Length': 'Длина хорды',
    'Curvature (G2)': 'Кривизна (G2)',
    'Select one or more edges in every selection set.': 'В каждом наборе выберите хотя бы одно ребро.',
}


class _FilletSetText(QtWidgets.QStyledItemDelegate):
    """Translate the live summary without changing selection-set data."""

    def displayText(self, value, locale):
        text = super().displayText(value, locale)
        if match := re.fullmatch(r'(\d+): (\d+) edges?', text):
            return f'{match[1]} · рёбер {match[2]}'
        return _RU.get(text, text)


def _translate_caption(control):
    source = control.text()
    if source in _RU and not control.property('shellLiteralText'):
        # Preserve the source in the same properties used by the shell
        # when switching the active workspace back to English.
        control.setProperty('shellOriginal', source)
        control.setProperty('shellDisplay', _RU[source])
        control.setText(_RU[source])


def translate_feedback(dialog, language):
    if language is None or language.locale != 'Russian' or type(dialog).__module__ != 'UI.main.extrude_dialog':
        return
    # Picking and preview validation update these captions after Show.
    for name in ('profile_count', 'message', 'edge_button'):
        control = getattr(dialog, name, None)
        if isinstance(control, (QtWidgets.QLabel, QtWidgets.QAbstractButton)):
            _translate_caption(control)


def translate_choices(dialog, language):
    """Translate fixed tool options only. Never rewrite a model name or a prompt value."""
    if type(dialog).__module__ != 'UI.main.extrude_dialog' or language is None:
        return
    russian = language.locale == 'Russian'
    if hasattr(dialog, 'profile_input'):
        # Extrude refreshes its selection after each preview, even without a relayout.
        dialog.profile_labels = _RU if russian else {}
        dialog._update_profile_count()
    if russian:
        for cls in (QtWidgets.QLabel, QtWidgets.QAbstractButton):
            for control in dialog.findChildren(cls):
                _translate_caption(control)

    if (sets := getattr(dialog, 'fillet_set_list', None)) is not None:
        table = sets.table
        table.setHeaderLabels(['Набор', 'Тип', 'Радиус'] if russian else ['Selection Set', 'Type', 'Radius'])
        if russian and not isinstance(table.itemDelegate(), _FilletSetText):
            table.setItemDelegate(_FilletSetText(table))
        elif not russian and isinstance(table.itemDelegate(), _FilletSetText):
            table.setItemDelegate(QtWidgets.QStyledItemDelegate(table))

    role = int(QtCore.Qt.UserRole) + 39  # ShellLanguage's original option text
    for name in ('start', 'direction', 'measurement', 'extent', 'second_extent',
                 'operation', 'wall', 'target', 'second_target', 'radius_type'):
        field = getattr(dialog, name, None)
        if not isinstance(field, QtWidgets.QComboBox):
            continue
        with QtCore.QSignalBlocker(field):
            for index in range(field.count()):
                # The tool consumes currentData(), not the displayed text.
                if not isinstance(field.itemData(index), str):
                    continue
                source = field.itemData(index, role) or field.itemText(index)
                display = _RU.get(source, language.text(source)) if russian else source
                if field.itemText(index) != display:
                    field.setItemData(index, source, role)
                    field.setItemText(index, display)


def prepare_fields(widget, panel):
    # LayoutManager allows choice and numeric fields to shrink freely.
    # Reserve a readable value and let Qt move long labels above the field.
    for form in widget.findChildren(QtWidgets.QFormLayout):
        if form.rowWrapPolicy() == QtWidgets.QFormLayout.DontWrapRows:
            form.setRowWrapPolicy(QtWidgets.QFormLayout.WrapLongRows)
    for cls in (QtWidgets.QAbstractSpinBox, QtWidgets.QComboBox):
        for field in widget.findChildren(cls):
            if field.sizePolicy().horizontalPolicy() == QtWidgets.QSizePolicy.Ignored:
                field.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            if (type(field) is QtWidgets.QComboBox and not field.isEditable()
                    and field.labelDrawingMode() == QtWidgets.QComboBox.LabelDrawingMode.UseStyle):
                field.installEventFilter(panel)
    if isinstance(widget, QtWidgets.QInputDialog):
        # A native QInputDialog fixes the prompt's height and requests the
        # entire label on one line. The hosted version can grow vertically.
        widget.layout().setSizeConstraint(QtWidgets.QLayout.SetDefaultConstraint)
        widget.setMinimumSize(0, 0)
        widget.setMaximumSize(panel.content.maximumSize())
        for label in widget.findChildren(QtWidgets.QLabel):
            label.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Preferred)
            label.setWordWrap(True)


def choice_event(field, event):
    """Keep long read-only choices legible without modifying their model/delegate."""
    if field.isEditable() or event.type() not in (QtCore.QEvent.ToolTip, QtCore.QEvent.Paint):
        return False
    option = QtWidgets.QStyleOptionComboBox()
    field.initStyleOption(option)
    style = QtWidgets.QStyle
    bounds = field.style().subControlRect(style.CC_ComboBox, option, style.SC_ComboBoxEditField, field)
    width = bounds.width() - 6 - (option.iconSize.width() + 4 if not option.currentIcon.isNull() else 0)
    text = field.currentText()
    if not text or field.fontMetrics().horizontalAdvance(text) <= width:
        return False
    if event.type() == QtCore.QEvent.ToolTip:
        tip = text if not field.toolTip() else f'{text}\n{field.toolTip()}'
        QtWidgets.QToolTip.showText(event.globalPos(), tip, field)
    else:
        option.currentText = field.fontMetrics().elidedText(text, QtCore.Qt.ElideRight, max(0, width))
        painter = QtWidgets.QStylePainter(field)
        try:
            painter.drawComplexControl(style.CC_ComboBox, option)
            painter.drawControl(style.CE_ComboBoxLabel, option)
        finally:
            painter.end()
    return True
