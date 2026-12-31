"""Compact sketch controls for the viewport overlay."""
from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.icons import tool_icon
from UI.main.inline_spatial_sketch import CURVE_TITLES, InlineSpatialSketch
from UI.main.sketch_ui_language import sketch_text, translate_choices


def section_label(text):
    label = QtWidgets.QLabel(text)
    label.setProperty('role', 'sectionTitle')
    return label


def palette_button(text, icon, tip, callback):
    button = QtWidgets.QToolButton()
    button.setObjectName('sketchPaletteDisclosure')
    button.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
    button.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
    button.setText(text)
    button.setToolTip(tip)
    button.setIcon(tool_icon(icon))
    button.setIconSize(QtCore.QSize(18, 18))
    button.clicked.connect(callback)
    return button


class PaletteCheckBox(QtWidgets.QCheckBox):
    def hitButton(self, position):
        return self.rect().contains(position)


class PaletteSection(QtWidgets.QWidget):
    def __init__(self, caption, *, expanded=True):
        super().__init__()
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        rule = QtWidgets.QFrame()
        rule.setProperty('role', 'navigationSeparator')
        rule.setFixedHeight(1)
        layout.addWidget(rule)
        self.title = QtWidgets.QToolButton()
        self.title.setObjectName('sketchPaletteDisclosure')
        self.title.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        self.title.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        self.title.setText(caption)
        font = self.title.font()
        font.setBold(True)
        self.title.setFont(font)
        self.title.setCheckable(True)
        self.title.setChecked(expanded)
        layout.addWidget(self.title)
        self.body = QtWidgets.QWidget()
        layout.addWidget(self.body)
        self.rows = QtWidgets.QVBoxLayout(self.body)
        self.rows.setContentsMargins(12, 1, 10, 5)
        self.rows.setSpacing(1)
        self.title.toggled.connect(self._expand)
        self._expand(expanded)

    def _expand(self, expanded):
        self.title.setArrowType(QtCore.Qt.DownArrow if expanded else QtCore.Qt.RightArrow)
        self.body.setVisible(expanded)


class LineTypeSelector(QtWidgets.QComboBox):
    """Use actual stroke samples so the line types are clear before drawing."""
    def __init__(self):
        super().__init__()
        self.setAccessibleName('Sketch line type')
        self.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToContents)
        self.setIconSize(QtCore.QSize(28, 12))
        for title, key in (('Normal', 'standard'), ('Construction', 'construction'), ('Centerline', 'centerline')):
            self.addItem(title, key)
        self._samples()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QtCore.QEvent.PaletteChange:
            self._samples()

    def minimumSizeHint(self):
        size = super().minimumSizeHint()
        option = QtWidgets.QStyleOptionComboBox()
        self.initStyleOption(option)
        option.rect = QtCore.QRect(QtCore.QPoint(), size)
        edit = self.style().subControlRect(QtWidgets.QStyle.CC_ComboBox, option,
                                           QtWidgets.QStyle.SC_ComboBoxEditField, self)
        label = max((self.fontMetrics().horizontalAdvance(self.itemText(i)) for i in range(self.count())), default=0)
        # Account for both the stroke sample and the styled drop-down.
        size.setWidth(size.width() + max(0, label + self.iconSize().width() + 8 - edit.width()))
        return size

    def _samples(self):
        with QtCore.QSignalBlocker(self):
            for index, pattern in enumerate(((), (4, 2), (7, 2, 1, 2))):
                pixmap = QtGui.QPixmap(56, 24)
                pixmap.fill(QtCore.Qt.transparent)
                pen = QtGui.QPen(self.palette().color(QtGui.QPalette.Text), 3)
                pen.setCapStyle(QtCore.Qt.FlatCap)
                if pattern:
                    pen.setDashPattern(pattern)
                with QtGui.QPainter(pixmap) as painter:
                    painter.setPen(pen)
                    painter.drawLine(1, 12, 55, 12)
                self.setItemIcon(index, QtGui.QIcon(pixmap))


class PaletteSpatialSketch(InlineSpatialSketch):
    """Reflow the existing 3D editor without replacing its fields or session."""
    def __init__(self, owner):
        super().__init__(owner)
        self.layout().setSpacing(3)
        form = self.controls.layout()
        form.setSpacing(4)
        form.setLabelAlignment(QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter)
        form.setFieldGrowthPolicy(QtWidgets.QFormLayout.AllNonFixedFieldsGrow)
        # A long reference name should never make the entire palette wider.
        for combo in (self.orientation, self.work_plane_point, self.curves, self.types, self.point_index):
            combo.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(9)
        self.work_plane_point_controls.layout().setDirection(QtWidgets.QBoxLayout.TopToBottom)
        self.work_plane_point_controls.layout().setSpacing(3)
        self.pick_offset_midpoint.setText('Plane through edge midpoint')
        self.pick_offset_vertex.setText('Plane through vertex')
        self.apply_plane_offset.setText('Set offset')
        self.reset_plane_offset.setText('Reset')
        # Give the value the full field column and place actions below it.
        for row in range(form.rowCount()):
            item = form.itemAt(row, QtWidgets.QFormLayout.FieldRole)
            if item is None or (line := item.layout()) is None:
                continue
            if line.indexOf(self.next_plane_offset) >= 0:
                line.removeWidget(self.apply_plane_offset)
                line.removeWidget(self.reset_plane_offset)
                form.itemAt(row, QtWidgets.QFormLayout.LabelRole).widget().setText('Plane offset')
                buttons = QtWidgets.QHBoxLayout()
                buttons.addWidget(self.apply_plane_offset)
                buttons.addWidget(self.reset_plane_offset)
                form.insertRow(row + 1, buttons)
            elif line.indexOf(self.pick_face) >= 0:
                line.setDirection(QtWidgets.QBoxLayout.TopToBottom)
                line.setSpacing(3)
        # Keep the curve selector and the live drawing controls near the
        # checkbox, ahead of the optional plane construction tools.
        for field, button in ((self.types, self.draw), (self.add, self.done),
                              (self.curves, self.remove), (self.point_index, self.update_point)):
            row = 0 if button is self.draw else form.getWidgetPosition(button)[0]
            form.takeRow(button)
            form.insertRow(row, field)
            form.insertRow(row + 1, button)
        form.insertRow(2, section_label('Work plane'))
        form.insertRow(form.getWidgetPosition(self.coordinate_units)[0], section_label('Coordinates'))
        form.labelForField(self.orientation).setText('Orientation')
        self._show_edit_controls()
        self.work_plane_tilt.fields.layout().setRowWrapPolicy(QtWidgets.QFormLayout.WrapLongRows)

    def _show_edit_controls(self):
        form = self.controls.layout()
        for widget in (self.curves, self.remove, self.point_index, self.update_point):
            form.setRowVisible(widget, bool(self.curves.count()))

    def translate_options(self):
        language = getattr(self.owner, 'shell_language', None)
        translate_choices(self.types, language)
        translate_choices(self.axis_lock, language)
        self.refresh_coordinate_units()
        self._translate_records()

    def sync_points(self):
        super().sync_points()
        self._show_edit_controls()
        self._translate_records()

    def _translate_records(self):
        language = getattr(self.owner, 'shell_language', None)
        if language is None:
            return
        with QtCore.QSignalBlocker(self.curves), QtCore.QSignalBlocker(self.point_index):
            for index, (_, kind) in enumerate(self._display_record_ids):
                self.curves.setItemText(index, f'{index + 1}. {sketch_text(language, CURVE_TITLES[kind])}')
            label = sketch_text(language, 'Point')
            for index in range(self.point_index.count()):
                self.point_index.setItemText(index, f'{label} {index + 1}')
