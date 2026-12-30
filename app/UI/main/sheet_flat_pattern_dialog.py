"""Preview and export a supported flat pattern without changing the model."""
import math

from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.panel_inputs import run_viewport_tool
from UI.model.document_units import LENGTH_UNITS
from UI.model.feature_graph import Feature
from UI.model.sheet_edge_flange import EDGE_FLANGE_KIND
from UI.model.sheet_line_bend import LINE_BEND_KIND
from UI.model.sheet_parallel_bends import STRIP_SHEET_KINDS, StripSpec
from UI.model.sheet_corner_relief import SHEET_CORNER_RELIEF_KIND
from UI.model.sheet_unfold import REFOLD_KIND
from UI.model.sheet_flat_pattern import (SHEET_FLAT_PATTERN_KIND, export_flat_pattern_dxf, flat_pattern_input,
                                         flat_pattern_parameters, dxf_destination_stamp, rectangle_corners, slot_profile,
                                         bend_table_destination_stamp, export_bend_table_csv,
                                         export_split_flat_pattern_dxf, split_flat_pattern_dxf_paths)

from UI.model.sheet_flat_pattern_refresh import prepare_flat_pattern_refresh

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
            def point(x, y):
                return QtCore.QPointF(left + scale * x, top + height - scale * y)

            vertices = result.outline
            contour = QtGui.QPainterPath(point(*vertices[0]))
            arcs = dict(result.outline_arcs)
            for index, (x, y) in enumerate(vertices):
                tx, ty = vertices[(index + 1) % len(vertices)]
                if index in arcs:
                    # The same quarter circle as in the native solid and DXF;
                    # subdivision here is for the preview only.
                    # For a clockwise quarter arc the center is half a
                    # chord-length to the right of the chord midpoint.
                    dx, dy = tx - x, ty - y
                    cx, cy = x + (dx + dy) / 2., y + (dy - dx) / 2.
                    radius = math.hypot(x - cx, y - cy)
                    start = math.atan2(y - cy, x - cx)
                    for i in range(1, 13):
                        angle = start - (math.pi / 2.) * i / 12.
                        contour.lineTo(point(cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
                else:
                    contour.lineTo(point(tx, ty))
            contour.closeSubpath()
            paint.fillPath(contour, QtGui.QColor('#b5cce6'))
            for guide in result.bend_guides:
                band = QtGui.QPainterPath(point(*guide.band[0]))
                for corner in guide.band[1:]:
                    band.lineTo(point(*corner))
                band.closeSubpath()
                paint.fillPath(band, QtGui.QColor('#86a8cc'))
            paint.setPen(QtGui.QPen(QtGui.QColor('#34495f'), 1.4))
            paint.drawPath(contour)
            for x, y, radius in result.holes:
                hole = QtGui.QPainterPath()
                hole.addEllipse(point(x, y), radius * scale, radius * scale)
                paint.fillPath(hole, self.palette().base())
                paint.drawPath(hole)
            for rectangle in result.rectangles:
                corners = rectangle_corners(*rectangle)
                hole = QtGui.QPainterPath(point(*corners[0]))
                for corner in corners[1:]:
                    hole.lineTo(point(*corner))
                hole.closeSubpath()
                paint.fillPath(hole, self.palette().base())
                paint.drawPath(hole)
            for slot in result.slots:
                vertices, arcs = slot_profile(*slot)
                hole = QtGui.QPainterPath(point(*vertices[0]))
                for i, start_vertex in enumerate(vertices):
                    end_vertex = vertices[(i + 1) % len(vertices)]
                    if i not in arcs:
                        hole.lineTo(point(*end_vertex))
                        continue
                    cx, cy = ((a + b) * .5 for a, b in zip(start_vertex, end_vertex))
                    radius = slot[3] * .5
                    start_angle = math.atan2(start_vertex[1] - cy, start_vertex[0] - cx)
                    for segment in range(1, 25):
                        angle = start_angle + math.pi * segment / 24.
                        hole.lineTo(point(cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
                hole.closeSubpath()
                paint.fillPath(hole, self.palette().base())
                paint.drawPath(hole)
            for guide in result.bend_guides:
                for segment, visible, style in ((guide.center, self.centerline, QtCore.Qt.DashLine),
                                                (guide.start, self.extents, QtCore.Qt.DotLine),
                                                (guide.end, self.extents, QtCore.Qt.DotLine)):
                    if visible:
                        paint.setPen(QtGui.QPen(QtGui.QColor('#314d6b'), 1.1, style))
                        paint.drawLine(*(point(*end) for end in segment))
        finally:
            paint.end()


class FlatPatternDialog(QtWidgets.QDialog):
    def __init__(self, owner, spec, unit, translate, *, saved=None, source_name=None, historical=False):
        super().__init__(owner.window)
        self.spec, self.unit, self.translate = spec, unit, translate
        self.action = 'export'
        settings = saved or {'k': spec.default_k, 'centerline': True, 'extents': False}
        self.setWindowTitle(translate('Flat Pattern Preview'))
        layout = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        if source_name is not None:
            source = QtWidgets.QLabel(source_name)
            source.setObjectName('sheetFlatPatternSource')
            source.setTextFormat(QtCore.Qt.PlainText)
            source.setWordWrap(True)
            form.addRow(translate('Source sheet operation'), source)
        if historical:
            pinned = QtWidgets.QLabel(translate('This pattern follows the selected Timeline step, not the latest folded model.'))
            pinned.setWordWrap(True)
            form.addRow(pinned)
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
        self.setProperty('anchorUnderCube', True)
        self.view = FlatPatternView(self)
        layout.addWidget(self.view)
        self.dimensions = QtWidgets.QLabel()
        self.dimensions.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.dimensions)
        two = getattr(spec, 'bend_count', 1) == 2
        if isinstance(spec, StripSpec):
            note_text = translate('{count} parallel bends. The folded model stays unchanged. DXF is written in millimeters.').format(
                count=spec.bend_count)
        elif getattr(spec, 'bend_count', 1) == 4:
            note_text = translate('Four perimeter bends. The folded model stays unchanged. DXF is written in millimeters.')
        else:
            note_text = translate('Two corner bends. The folded model stays unchanged. DXF is written in millimeters.' if two else
                                  'One supported bend. The folded model stays unchanged. DXF is written in millimeters.')
        self.note = note = QtWidgets.QLabel(note_text)
        note.setWordWrap(True)
        layout.addWidget(note)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel)
        buttons.addButton(translate('Export DXF…'), QtWidgets.QDialogButtonBox.AcceptRole)
        self.split = buttons.addButton(translate('Export Separate DXFs…'), QtWidgets.QDialogButtonBox.ActionRole)
        self.split.setObjectName('exportSeparateFlatDxfs')
        self.split.clicked.connect(self.export_split)
        table = buttons.addButton(translate('Export Bend Table CSV…'), QtWidgets.QDialogButtonBox.ActionRole)
        table.setObjectName('exportFlatBendTableCsv')
        table.clicked.connect(self.export_bend_table)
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

    def export_split(self):
        self.k.interpretText()
        if self.centerline.isChecked() or self.extents.isChecked():
            self.action = 'split'
            self.accept()

    def export_bend_table(self):
        self.k.interpretText()
        self.action = 'bend_table'
        self.accept()

    def save_pattern(self):
        self.k.interpretText()
        self.action = 'save'
        self.accept()

    def refresh(self, *_):
        self.pattern = self.spec.develop(self.k.value())
        self.view.update_pattern(self.pattern, self.centerline.isChecked(), self.extents.isChecked())
        self.split.setEnabled(self.centerline.isChecked() or self.extents.isChecked())
        scale = LENGTH_UNITS[self.unit]
        label = ('Blank: {length} × {width} {unit} · Allowance per bend: {allowance} {unit}'
                 if len(self.pattern.bend_guides) > 1 else 'Blank: {length} × {width} {unit} · Bend allowance: {allowance} {unit}')
        if isinstance(self.spec, StripSpec) or getattr(self.pattern, 'allowances', ()):
            label = 'Blank: {length} × {width} {unit} · Total bend allowance: {allowance} {unit}'
        self.dimensions.setText(self.translate(label).format(
            length=f'{self.pattern.length / scale:.6g}', width=f'{self.pattern.width / scale:.6g}',
            allowance=f'{self.pattern.allowance / scale:.6g}', unit=self.unit))


def confirm_dxf_replace(owner, destination, tr):
    return confirm_flat_export_replace(owner, destination, tr, as_table=False)


def confirm_flat_export_replace(owner, destination, tr, *, as_table):
    dialog = QtWidgets.QDialog(owner.window)
    dialog.setWindowTitle(tr('Export Bend Table CSV…' if as_table else 'Export Flat Pattern DXF'))
    form = QtWidgets.QVBoxLayout(dialog)
    label = QtWidgets.QLabel(dialog)
    label.setTextFormat(QtCore.Qt.PlainText)
    label.setWordWrap(True)
    question = 'Replace the existing bend table CSV?' if as_table else 'Replace the existing DXF file?'
    label.setText(tr(question) + '\n' + str(destination))
    form.addWidget(label)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel)
    replace_button = buttons.addButton(tr('Replace'), QtWidgets.QDialogButtonBox.AcceptRole)
    replace_button.setAutoDefault(False)
    cancel = buttons.button(QtWidgets.QDialogButtonBox.Cancel)
    cancel.setDefault(True)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    form.addWidget(buttons)
    cancel.setFocus()
    try:
        return run_viewport_tool(owner, dialog) == QtWidgets.QDialog.Accepted
    finally:
        dialog.deleteLater()


def confirm_split_flat_export(owner, paths, tr):
    dialog = QtWidgets.QDialog(owner.window)
    dialog.setObjectName('reviewSeparateFlatDxfs')
    dialog.setWindowTitle(tr('Review Separate Flat Pattern DXFs'))
    form = QtWidgets.QFormLayout(dialog)
    for label, path in zip(('Cutting DXF', 'Bend Guides DXF'), paths, strict=True):
        message = QtWidgets.QLabel(str(path), dialog)
        message.setTextFormat(QtCore.Qt.PlainText)
        message.setWordWrap(True)
        message.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        form.addRow(tr(label), message)
    note = QtWidgets.QLabel(tr('Both DXFs use the same millimeter coordinates. Existing files are not overwritten.'))
    note.setWordWrap(True)
    form.addRow(note)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel)
    export = buttons.addButton(tr('Export DXFs'), QtWidgets.QDialogButtonBox.AcceptRole)
    export.setAutoDefault(False)
    buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    form.addWidget(buttons)
    try:
        return run_viewport_tool(owner, dialog) == QtWidgets.QDialog.Accepted
    finally:
        dialog.deleteLater()


class FlatPatternRefreshDialog(QtWidgets.QDialog):
    def __init__(self, owner, rows, tr, *, blocked=False):
        super().__init__(owner.window)
        self.setObjectName('sheetFlatPatternRefresh')
        self.setWindowTitle(tr('Review Flat Pattern Update'))
        self.setProperty('anchorUnderCube', True)
        layout = QtWidgets.QVBoxLayout(self)
        heading = QtWidgets.QLabel(tr(
            'No patterns can be updated while a saved source is unavailable.' if blocked
            else 'Only changed manufacturing results will be replaced. The folded model and exported files stay unchanged.'))
        heading.setWordWrap(True)
        layout.addWidget(heading)
        table = QtWidgets.QTableWidget(len(rows), 3)
        table.setObjectName('sheetFlatPatternRefreshRows')
        table.setHorizontalHeaderLabels([tr('Flat Pattern'), tr('Source sheet operation'), tr('Result')])
        table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        table.setWordWrap(True)
        table.verticalHeader().hide()
        table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.Stretch)
        for index, row in enumerate(rows):
            source = (f'{row.source_timeline}. {row.source_name}' if row.source_timeline is not None
                      else tr('The source sheet is unavailable.'))
            if row.error is not None:
                status = tr('Blocked: {error}').format(error=tr(row.error))
            elif not row.delta.changed:
                status = tr('Already current')
            else:
                types = [tr(label) for changed, label in ((row.delta.cut, 'Cut geometry'),
                         (row.delta.bends, 'Bend guides'), (row.delta.manufacturing, 'Manufacturing dimensions')) if changed]
                status = tr('Changed: {details}').format(details=', '.join(types))
            for column, value in enumerate((f'{row.timeline}. {row.name}', source, status)):
                table.setItem(index, column, QtWidgets.QTableWidgetItem(value))
        table.resizeRowsToContents()
        table.setMinimumSize(420, 160)
        layout.addWidget(table)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close if blocked else
                                            QtWidgets.QDialogButtonBox.Cancel | QtWidgets.QDialogButtonBox.Ok)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


def update_saved_flat_patterns(owner):
    """Compare all pinned blanks before replacing only changed cached results."""
    from UI.main.external_component_commands import _document_context, _translate

    tr = _translate(owner)
    manager = owner.action_manager
    if not owner._direct_model_allowed():
        owner.report_status(tr('Finish the current operation before updating flat patterns.'))
        return False
    pin = _document_context(owner)
    graph = pin[1]
    if graph is None or getattr(manager, 'active_component_occurrence', None) is not None:
        owner.report_status(tr('Open a root design with a saved Flat Pattern.'))
        return False
    original = graph.to_data()
    results = graph.results
    original_results = results.copy()
    unit = manager.document_units
    rows = prepare_flat_pattern_refresh(graph, flat_pattern_input)
    changed = tuple(row for row in rows if row.delta is not None and row.delta.changed)
    blocked = tuple(row for row in rows if row.error is not None)
    if not rows:
        owner.report_status(tr('There are no active saved flat patterns to update.'))
        return False
    if not blocked and not changed:
        owner.report_status(tr('Flat patterns already current: {count}').format(count=len(rows)))
        return False
    dialog = FlatPatternRefreshDialog(owner, rows, tr, blocked=bool(blocked))
    try:
        confirmed = run_viewport_tool(owner, dialog) == QtWidgets.QDialog.Accepted
    finally:
        dialog.deleteLater()
    if blocked:
        first = blocked[0]
        owner.report_status(tr('No flat patterns updated. Blocked ({count}): {pattern} · {error}').format(
            count=len(blocked), pattern=f'{first.timeline}. {first.name}', error=tr(first.error)))
        return False
    if not confirmed:
        return False
    if (owner.action_manager is not manager or not owner._direct_model_allowed()
            or getattr(manager, 'active_component_occurrence', None) is not None or unit != manager.document_units
            or any(old is not new for old, new in zip(pin, _document_context(owner), strict=True))
            or graph.to_data() != original or graph.results is not results
            or results.keys() != original_results.keys()
            or any(results[key] is not value for key, value in original_results.items())):
        owner.report_status(tr('The sheet changed. Reopen Update Flat Pattern.'))
        return False
    graph.results = {**results, **{row.feature_id: row.rebuilt for row in changed}}
    owner.report_status(tr('Flat patterns updated: {count} · Already current: {unchanged}').format(
        count=len(changed), unchanged=len(rows)-len(changed)))
    return True


def open_flat_pattern(owner, *, edit_id=None):
    try:
        return _flat_pattern(owner, edit_id=edit_id)
    except (OSError, ValueError, RuntimeError) as exc:
        tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
        owner.report_status(tr(str(exc)))
        return False


def flat_export_page(owner, *, as_table=False):
    return _flat_pattern(owner, output='bend_csv' if as_table else 'flat_dxf')


def _flat_pattern(owner, *, edit_id=None, output=None):
    from UI.main.export_dialog import ExportPage
    from UI.main.external_component_commands import _document_context

    if not owner._direct_model_allowed():
        raise ValueError('Finish the active operation first.')
    manager = owner.action_manager
    graph = manager.parametric_graph
    translate = getattr(getattr(owner, 'shell_language', None), 'text', lambda value: value)
    if (graph is None or getattr(manager, 'active_component_occurrence', None) is not None
            or graph.latest_solid is None or graph.latest_solid is not manager.current_part):
        raise ValueError('Flat Pattern needs an active Edge Flange, sketch-line bend, Corner Relief, or Refold step.')

    if edit_id is not None:
        existing = graph.feature_step(edit_id)
        if (existing is None or existing.kind != SHEET_FLAT_PATTERN_KIND or existing.suppressed
                or existing.id not in graph.results):
            raise ValueError('The selected saved flat pattern is unavailable.')
        feature = graph.feature_step(existing.input_id)
    else:
        feature = graph.feature_step(graph.latest_solid_id)
        existing = next((item for item in reversed(graph.features)
                         if item.input_id == graph.latest_solid_id and item.kind == SHEET_FLAT_PATTERN_KIND
                         and not item.suppressed), None)
    if (feature is None or feature.id not in graph.results or feature.suppressed
            or feature.kind not in (EDGE_FLANGE_KIND, LINE_BEND_KIND, SHEET_CORNER_RELIEF_KIND, *STRIP_SHEET_KINDS, REFOLD_KIND)):
        raise ValueError('Flat Pattern needs an active Edge Flange, sketch-line bend, Corner Relief, or Refold step.')
    spec = flat_pattern_input(graph, feature.id)
    original = graph.to_data()
    pin = _document_context(owner)
    unit = manager.document_units
    source_number = graph.features.index(feature) + 1
    dialog = FlatPatternDialog(owner, spec, unit, translate, saved=existing.parameters if existing else None,
                               source_name=f'{source_number}. {feature.name}',
                               historical=feature.id != graph.latest_solid_id)

    def check_sheet():
        if (owner.action_manager is not manager or not owner._direct_model_allowed()
                or getattr(manager, 'active_component_occurrence', None) is not None
                or manager.document_units != unit or manager.current_part is not graph.latest_solid
                or graph.to_data() != original
                or any(old is not new for old, new in zip(pin, _document_context(owner), strict=True))):
            raise ValueError('The sheet changed. Reopen Flat Pattern to export the updated blank.')

    def publish(destination, as_table, split):
        check_sheet()
        stamp_for = bend_table_destination_stamp if as_table else dxf_destination_stamp
        if split:
            paths = split_flat_pattern_dxf_paths(destination)
            if any(dxf_destination_stamp(path) is not None for path in paths):
                raise ValueError('A target DXF already exists. Choose a new name for the split export.')
            if not confirm_split_flat_export(owner, paths, translate):
                return False
            export_split_flat_pattern_dxf(dialog.pattern, destination, centerline=dialog.centerline.isChecked(),
                                          extents=dialog.extents.isChecked(), before_write=check_sheet)
            owner.report_status(translate('Cut outline and bend guides exported as separate DXFs.'))
            return True

        stamp = stamp_for(destination)
        if stamp is not None:
            replace_ok = (confirm_flat_export_replace(owner, destination, translate, as_table=True) if as_table
                          else confirm_dxf_replace(owner, destination, translate))
            if not replace_ok:
                return False

        def before_write():
            check_sheet()
            if stamp_for(destination) != stamp:
                error = ('The CSV destination changed. Review it and try again.' if as_table
                         else 'The DXF destination changed. Review it and try again.')
                raise ValueError(error)

        before_write()
        if as_table:
            export_bend_table_csv(spec, dialog.k.value(), destination, before_write=before_write)
        else:
            export_flat_pattern_dxf(dialog.pattern, destination, centerline=dialog.centerline.isChecked(),
                                    extents=dialog.extents.isChecked(), before_write=before_write)
        owner.report_status(translate('Bend table exported in millimeters and degrees.' if as_table
                                      else 'Flat pattern exported in millimeters.'))
        return True

    if output:
        as_table = output == 'bend_csv'
        dialog.dimensions.setWordWrap(True)
        separate = QtWidgets.QCheckBox(translate('Export Separate DXFs…'))
        dialog.layout().insertWidget(1, separate)
        separate.setVisible(not as_table)
        dialog.centerline.setVisible(not as_table)
        dialog.extents.setVisible(not as_table)
        if as_table:
            dialog.note.setText(translate('Bend table values are in millimeters and degrees.'))

        def update():
            available = dialog.centerline.isChecked() or dialog.extents.isChecked()
            if not available:
                separate.setChecked(False)
            separate.setEnabled(available)

        dialog.centerline.toggled.connect(update)
        dialog.extents.toggled.connect(update)
        update()

        def save_file(destination):
            try:
                dialog.k.interpretText()
                return publish(destination, as_table, separate.isChecked())
            except (OSError, ValueError, RuntimeError) as exc:
                owner.report_status(translate(str(exc)))
                return False

        return ExportPage(dialog, save_file)

    try:
        if run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted:
            return False
        check_sheet()
        if dialog.action == 'save':
            params = flat_pattern_parameters(dialog.k.value(), dialog.centerline.isChecked(), dialog.extents.isChecked())
            if existing is not None and existing.parameters == params:
                return False
            if existing is None:
                saved = Feature.create(translate('Flat Pattern'), SHEET_FLAT_PATTERN_KIND, params, feature.id)
                updated = graph.inserting(len(graph.features), [saved])
            else:
                saved = existing
                updated = graph.with_flat_pattern_settings(existing.id, params)
            if updated.latest_solid is not manager.current_part:
                raise ValueError('The sheet changed. Reopen Flat Pattern to export the updated blank.')
            if saved.id not in updated.results or graph.results.keys() - updated.results.keys():
                raise ValueError('This change would break a later sheet operation.')
            if manager.install_parametric_graph(updated, allow_empty=True, preserve_camera=True) is False:
                return False
            owner.report_status(translate('Flat pattern saved and linked to its bend.'))
            return True
        from UI.main.export_dialog import reviewed_destination
        as_table = dialog.action == 'bend_table'
        title = ('Export Bend Table CSV…' if as_table else 'Export Flat Pattern DXF')
        destination = reviewed_destination(owner, title, 'bends.csv' if as_table else 'flat.dxf')
        return bool(destination and publish(destination, as_table, dialog.action == 'split'))
    finally:
        dialog.deleteLater()
