"""Preview and export one supported flat pattern without changing the model."""
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from UI.model.document_units import LENGTH_UNITS
from UI.model.feature_graph import Feature
from UI.model.sheet_edge_flange import EDGE_FLANGE_KIND
from UI.model.sheet_flat_pattern import (SHEET_FLAT_PATTERN_KIND, export_flat_pattern_dxf, flat_pattern_input,
                                         flat_pattern_parameters)


class FlatPatternView(QtWidgets.QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.pattern = None
        self.centerline = True
        self.extents = False
        self.setMinimumSize(420, 190)

    def update_pattern(self, pattern, centerline, extents):
        self.pattern, self.centerline, self.extents = pattern, centerline, extents
        self.update()

    def paintEvent(self, _event):
        if self.pattern is None:
            return
        result = self.pattern
        paint = QtGui.QPainter(self)
        try:
            paint.setRenderHint(QtGui.QPainter.Antialiasing)
            area = QtCore.QRectF(self.rect()).adjusted(18, 14, -18, -14)
            if area.isEmpty():
                return
            scale = min(area.width() / result.length, area.height() / result.width)
            height, width = result.width * scale, result.length * scale
            left, top = area.center().x() - width / 2, area.center().y() - height / 2
            outline = QtCore.QRectF(left, top, width, height)
            # Draw at correct aspect ratio, preserve a distinct bend zone.
            paint.fillRect(outline, QtGui.QColor('#b5cce6'))
            paint.fillRect(QtCore.QRectF(left + result.bend_start * scale, top,
                                         result.allowance * scale, height), QtGui.QColor('#86a8cc'))
            paint.setPen(QtGui.QPen(QtGui.QColor('#34495f'), 1.4))
            paint.drawRect(outline)
            for x, visible, style in ((result.bend_center, self.centerline, QtCore.Qt.DashLine),
                                      (result.bend_start, self.extents, QtCore.Qt.DotLine),
                                      (result.bend_end, self.extents, QtCore.Qt.DotLine)):
                if visible:
                    at = left + x * scale
                    paint.setPen(QtGui.QPen(QtGui.QColor('#314d6b'), 1.1, style))
                    paint.drawLine(QtCore.QPointF(at, top), QtCore.QPointF(at, top + height))
        finally:
            paint.end()


class FlatPatternDialog(QtWidgets.QDialog):
    def __init__(self, owner, spec, unit, translate, *, saved=None):
        super().__init__(owner.window)
        self.spec, self.unit, self.translate = spec, unit, translate
        self.action = 'export'
        settings = saved or {'k': .5, 'centerline': True, 'extents': False}
        self.setWindowTitle(translate('Flat Pattern Preview'))
        layout = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        self.k = QtWidgets.QDoubleSpinBox()
        self.k.setRange(0., 1.)
        self.k.setDecimals(4)
        self.k.setSingleStep(.01)
        self.k.setValue(settings['k'])
        self.k.setAccessibleName(translate('K-factor'))
        form.addRow(translate('K-factor'), self.k)
        self.centerline = QtWidgets.QCheckBox(translate('Include bend center line'))
        self.centerline.setChecked(settings['centerline'])
        self.extents = QtWidgets.QCheckBox(translate('Include bend extent lines'))
        self.extents.setChecked(settings['extents'])
        form.addRow(self.centerline)
        form.addRow(self.extents)
        layout.addLayout(form)
        self.view = FlatPatternView(self)
        layout.addWidget(self.view)
        self.dimensions = QtWidgets.QLabel()
        self.dimensions.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.dimensions)
        note = QtWidgets.QLabel(translate('One supported bend. The folded model stays unchanged. DXF is written in millimeters.'))
        note.setWordWrap(True)
        layout.addWidget(note)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel)
        buttons.addButton(translate('Export DXF…'), QtWidgets.QDialogButtonBox.AcceptRole)
        save = buttons.addButton(translate('Update saved pattern' if saved else 'Save pattern in project'),
                                 QtWidgets.QDialogButtonBox.ActionRole)
        save.clicked.connect(self.save_pattern)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.k.valueChanged.connect(self.refresh)
        self.centerline.toggled.connect(self.refresh)
        self.extents.toggled.connect(self.refresh)
        self.refresh()

    def save_pattern(self):
        self.action = 'save'
        self.accept()

    def refresh(self, *_):
        self.pattern = self.spec.develop(self.k.value())
        self.view.update_pattern(self.pattern, self.centerline.isChecked(), self.extents.isChecked())
        scale = LENGTH_UNITS[self.unit]
        self.dimensions.setText(self.translate('Blank: {length} × {width} {unit} · Bend allowance: {allowance} {unit}').format(
            length=f'{self.pattern.length / scale:.6g}', width=f'{self.pattern.width / scale:.6g}',
            allowance=f'{self.pattern.allowance / scale:.6g}', unit=self.unit))


def open_flat_pattern(owner, *, edit_id=None):
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    graph = manager.parametric_graph
    translate = getattr(getattr(owner, 'shell_language', None), 'text', lambda value: value)
    feature = next((item for item in reversed(graph.features) if item.id == graph.latest_solid_id), None) if graph else None
    if (getattr(manager, 'active_component_occurrence', None) is not None
            or feature is None or feature.kind != EDGE_FLANGE_KIND or graph.latest_solid is not manager.current_part):
        owner.report_status(translate('Flat Pattern needs an active Edge Flange.'))
        return False
    existing = next((item for item in reversed(graph.features)
                     if item.input_id == feature.id and item.kind == SHEET_FLAT_PATTERN_KIND
                     and not item.suppressed), None)
    if edit_id is not None and (existing is None or existing.id != edit_id):
        owner.report_status(translate('Flat Pattern needs an active Edge Flange.'))
        return False
    try:
        spec = flat_pattern_input(graph, feature.id)
    except ValueError as exc:
        owner.report_status(translate(str(exc)))
        return False
    original = graph.to_data()
    dialog = FlatPatternDialog(owner, spec, manager.document_units, translate,
                               saved=existing.parameters if existing else None)
    try:
        if dialog.exec() != QtWidgets.QDialog.Accepted:
            return False
        if manager.parametric_graph is not graph or graph.to_data() != original:
            owner.report_status(translate('The sheet changed. Reopen Flat Pattern to export the updated blank.'))
            return False
        if dialog.action == 'save':
            params = flat_pattern_parameters(dialog.k.value(), dialog.centerline.isChecked(), dialog.extents.isChecked())
            if existing is not None and existing.parameters == params:
                return False
            if existing is None:
                saved = Feature.create(translate('Flat Pattern'), SHEET_FLAT_PATTERN_KIND, params, feature.id)
                updated = graph.inserting(len(graph.features), [saved])
            else:
                saved = Feature(existing.id, existing.name, existing.kind, params, existing.input_id)
                updated = graph.replacing(saved)
            if updated.latest_solid is not manager.current_part:
                raise ValueError('The sheet changed. Reopen Flat Pattern to export the updated blank.')
            manager.install_parametric_graph(updated, allow_empty=True, preserve_camera=True)
            owner.report_status(translate('Flat pattern saved and linked to its bend.'))
            return True
        answer, _ = QtWidgets.QFileDialog.getSaveFileName(owner.window, translate('Export Flat Pattern DXF'), '',
                                                         translate('DXF files (*.dxf)'),
                                                         options=QtWidgets.QFileDialog.DontConfirmOverwrite)
        if not answer:
            return False
        destination = Path(answer)
        if destination.suffix.casefold() != '.dxf':
            destination = destination.with_suffix('.dxf')
        if destination.exists() and QtWidgets.QMessageBox.question(
                owner.window, translate('Export Flat Pattern DXF'),
                translate('Replace the existing DXF file?'), QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                QtWidgets.QMessageBox.No) != QtWidgets.QMessageBox.Yes:
            return False
        if manager.parametric_graph is not graph or graph.to_data() != original:
            owner.report_status(translate('The sheet changed. Reopen Flat Pattern to export the updated blank.'))
            return False
        export_flat_pattern_dxf(dialog.pattern, destination, centerline=dialog.centerline.isChecked(),
                                extents=dialog.extents.isChecked())
    except (OSError, ValueError, RuntimeError) as exc:
        owner.report_status(translate(str(exc)))
        return False
    finally:
        dialog.deleteLater()
    owner.report_status(translate('Flat pattern exported in millimeters.'))
    return True
