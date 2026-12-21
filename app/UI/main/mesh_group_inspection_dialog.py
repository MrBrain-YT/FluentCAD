"""Read-only table hosted under the ViewCube, synchronized with mesh picking."""

from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.export_overwrite_review import review_export_targets
from UI.main.mesh_scene import face_group_color
from UI.model.document_units import LENGTH_UNITS
from UI.model.mesh_group_inspection import group_inspection_csv


class GroupInspectionTable(QtCore.QAbstractTableModel):
    COLUMNS = ('Group', 'Faces', 'Area', 'Open rim', 'Shared rim', 'Nonmanifold', 'Winding')
    METRIC_HEADINGS = {2: 'Area ({unit}²)', 3: 'Open rim ({unit})', 4: 'Shared rim ({unit})'}
    VALUE = QtCore.Qt.ItemDataRole.UserRole

    def __init__(self, report, unit, translate, parent=None):
        super().__init__(parent)
        self.unit, self.translate = unit, translate
        scale = LENGTH_UNITS[unit]
        self.values = (None, report.triangle_count, report.area / scale**2,
                       report.open_length / scale, report.shared_length / scale,
                       report.nonmanifold_edges, report.winding_edges)

    def rowCount(self, parent=QtCore.QModelIndex()):
        return 0 if parent.isValid() else len(self.values[1])

    def columnCount(self, parent=QtCore.QModelIndex()):
        return 0 if parent.isValid() else len(self.COLUMNS)

    def headerData(self, section, orientation, role=QtCore.Qt.DisplayRole):
        if orientation != QtCore.Qt.Horizontal or not 0 <= section < len(self.COLUMNS):
            return None
        if role == QtCore.Qt.DisplayRole:
            return self.translate(self.COLUMNS[section])
        if role == QtCore.Qt.ToolTipRole:
            return self.translate(self.METRIC_HEADINGS.get(section, self.COLUMNS[section])).format(unit=self.unit)
        return None

    def data(self, index, role=QtCore.Qt.DisplayRole):
        if not index.isValid():
            return None
        row, column = index.row(), index.column()
        if role == QtCore.Qt.DecorationRole and column == 0:
            return QtGui.QColor(*map(int, face_group_color(row)))
        if role not in (QtCore.Qt.DisplayRole, self.VALUE):
            return None
        value = row + 1 if column == 0 else self.values[column][row].item()
        if role == self.VALUE:
            return value
        if column in (2, 3, 4):
            return QtCore.QLocale().toString(value, 'g', 7)
        return str(value)


class GroupInspectionFilter(QtCore.QSortFilterProxyModel):
    def __init__(self, report, parent=None):
        super().__init__(parent)
        self.needs_attention = (report.nonmanifold_edges != 0) | (report.winding_edges != 0)
        self.faults_only = False

    def filterAcceptsRow(self, source_row, _parent):
        return not self.faults_only or bool(self.needs_attention[source_row])

    def only_faults(self, enabled):
        if self.faults_only != bool(enabled):
            self.beginFilterChange()
            self.faults_only = bool(enabled)
            self.endFilterChange(QtCore.QSortFilterProxyModel.Direction.Rows)


class MeshGroupInspectionDialog(QtWidgets.QDialog):
    kind = 'mesh_inspect_groups'
    result_shape = None

    def __init__(self, parent, name, report, unit, translate, *, pick, preview, owner=None, current=None, create_sketch=None):
        super().__init__(parent)
        self.pick, self.preview, self.translate = pick, preview, translate
        self.report, self.unit = report, unit
        self.create_sketch = create_sketch
        self.group = None
        self.owner, self.is_current = owner, current
        self.setProperty('anchorUnderCube', True)
        self.setObjectName('meshGroupInspectionDialog')
        self.setWindowTitle(translate('Inspect Mesh Face Groups'))
        self.setMinimumWidth(330)
        layout = QtWidgets.QVBoxLayout(self)
        title = QtWidgets.QLabel(name)
        title.setTextFormat(QtCore.Qt.PlainText)
        title.setWordWrap(True)
        layout.addWidget(title)
        help_label = QtWidgets.QLabel(translate(
            'Click a group in the mesh or in the table. Only indexed mesh edges are compared.'))
        help_label.setWordWrap(True)
        layout.addWidget(help_label)

        self.faults_only = QtWidgets.QCheckBox(translate('Only flagged groups'))
        self.faults_only.setObjectName('meshGroupInspectionFaultsOnly')
        filter_row = QtWidgets.QHBoxLayout()
        filter_row.addWidget(self.faults_only)
        self.sketch_button = None
        if create_sketch is not None:
            self.sketch_button = QtWidgets.QPushButton(translate('Create Group Sketch'))
            self.sketch_button.setObjectName('planarMeshGroupSketch')
            self.sketch_button.setToolTip(translate('Create an independent editable sketch from one planar group.'))
            self.sketch_button.clicked.connect(self.request_sketch)
            filter_row.addWidget(self.sketch_button)
        layout.addLayout(filter_row)
        self.table = QtWidgets.QTableView()
        self.table.setObjectName('meshGroupInspectionTable')
        self.model = GroupInspectionTable(report, unit, translate, self)
        self.sorted = GroupInspectionFilter(report, self)
        self.faults_only.toggled.connect(self.sorted.only_faults)
        self.sorted.setSourceModel(self.model)
        self.sorted.setSortRole(self.model.VALUE)
        self.table.setModel(self.sorted)
        self.table.verticalHeader().hide()
        # Fixed row height; do not measure every row to lay out a large mesh.
        self.table.verticalHeader().setDefaultSectionSize(self.table.fontMetrics().height() + 8)
        self.table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.Interactive)
        self.table.horizontalHeader().setDefaultSectionSize(86)
        self.table.horizontalHeader().setTextElideMode(QtCore.Qt.ElideRight)
        for index, width in enumerate((62, 51, 86, 87, 86, 105, 86)):
            self.table.setColumnWidth(index, width)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(0, QtCore.Qt.AscendingOrder)
        self.table.setMinimumHeight(155)
        layout.addWidget(self.table)

        self.legend = QtWidgets.QLabel()
        self.legend.setWordWrap(True)
        self.legend.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.legend)
        self.detail = QtWidgets.QLabel()
        self.detail.setWordWrap(True)
        layout.addWidget(self.detail)
        self.reset = QtWidgets.QPushButton(translate('Clear Group'))
        self.reset.setEnabled(False)
        self.reset.clicked.connect(self.table.clearSelection)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        buttons.button(QtWidgets.QDialogButtonBox.Close).setText(translate('Close'))
        buttons.rejected.connect(self.reject)
        buttons.addButton(self.reset, QtWidgets.QDialogButtonBox.ResetRole)
        if self.owner is not None:
            export = buttons.addButton(translate('Group CSV…'), QtWidgets.QDialogButtonBox.ActionRole)
            export.clicked.connect(self.choose_export)
        layout.addWidget(buttons)
        self.table.selectionModel().selectionChanged.connect(self.selection_changed)
        self.faults_only.toggled.connect(self.selection_changed)
        self.selection_changed()

    def selection_changed(self, *_args):
        rows = self.table.selectionModel().selectedRows()
        group = self.sorted.mapToSource(rows[0]).row() if rows else None
        self.group = group
        self.reset.setEnabled(group is not None)
        if self.sketch_button is not None:
            self.sketch_button.setEnabled(group is not None)
        outline = None if group is None else self.report.outline(group)
        if self.preview(group, outline) is False:
            note = 'The source mesh changed or is no longer visible. Close this analysis.'
        elif group is None:
            note = 'Select a group to see its rims and topology warnings.'
        elif outline is None:
            note = 'Too many rim edges to draw. The highlight and the table still apply.'
        elif not len(outline[0]):
            note = 'No open rim, shared rim or flagged edge in this group.'
        else:
            note = 'Amber: open rim. Cyan: shared rim. Red: nonmanifold edge or inconsistent winding.'
        self.legend.setText(self.translate(note))
        if group is None:
            self.detail.setText(self.translate('{shown} of {total} groups').format(
                shown=self.sorted.rowCount(), total=self.model.rowCount()))
        else:
            values = [self.model.data(self.model.index(group, col)) for col in range(7)]
            self.detail.setText(self.translate(
                'Group {group}: {faces} faces, {area} {unit}². Open: {open} {unit}; shared: {shared} {unit}. '
                'Nonmanifold: {nonmanifold}; winding: {winding}.'
            ).format(group=values[0], faces=values[1], area=values[2], unit=self.unit, open=values[3],
                     shared=values[4], nonmanifold=values[5], winding=values[6]))

    def scene_click(self):
        group = self.pick()
        if group is not None:
            index = self.sorted.mapFromSource(self.model.index(group, 0))
            if index.isValid():
                self.table.selectRow(index.row())
                self.table.scrollTo(index)

    def request_sketch(self):
        if self.group is None or self.create_sketch is None:
            return False
        return self.create_sketch(self.group, self)

    def choose_export(self):
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, self.translate('Export Mesh Group CSV'), 'mesh-groups.csv', 'CSV (*.csv)',
            options=QtWidgets.QFileDialog.DontConfirmOverwrite)
        return self.export_to(path) if path else False

    def export_to(self, path):
        if self.owner is None or not self.is_current():
            self.legend.setText(self.translate('The source mesh changed or is no longer visible. Close this analysis.'))
            return False
        target = Path(path)
        if target.suffix.casefold() != '.csv':
            target = target.with_suffix('.csv')
        try:
            unchanged = review_export_targets(
                self.owner, (target,), identity='meshGroupCsvOverwriteReview',
                title='Replace Mesh Group CSV?', prompt='Replace the selected mesh group CSV file?',
                parent=self, translate=self.translate)
            if unchanged is None:
                return False
            if not self.is_current():
                raise ValueError('The source mesh changed or is no longer visible. Close this analysis.')
            content = group_inspection_csv(self.report, self.unit).encode('utf-8')
            output = QtCore.QSaveFile(str(target))
            if not output.open(QtCore.QIODevice.WriteOnly):
                raise OSError(output.errorString())
            try:
                if output.write(content) != len(content):
                    raise OSError(output.errorString())
                unchanged()
                if not self.is_current():
                    raise ValueError('The source mesh changed or is no longer visible. Close this analysis.')
                if not output.commit():
                    raise OSError(output.errorString())
            except Exception:
                output.cancelWriting()
                raise
        except (OSError, ValueError, RuntimeError) as exc:
            self.legend.setText(self.translate(str(exc)))
            return False
        self.legend.setText(self.translate('Saved mesh group CSV: {name}').format(name=target.name))
        return True
