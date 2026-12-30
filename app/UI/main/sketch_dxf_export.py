"""Review the exact DXF payload before publishing a saved planar sketch."""

from ezdxf import DXFError
from PySide6 import QtCore, QtWidgets

from UI.main.export_overwrite_review import review_export_targets
from UI.main.panel_inputs import viewport_notice
from UI.main.export_dialog import ExportPage, export_file
from UI.model.sketch_dxf import DXF_SKETCH_KINDS, prepare_sketch_dxf, save_reviewed_sketch_dxf


class SketchDXFExportDialog(QtWidgets.QDialog):
    def __init__(self, source_label, result, parent=None, *, translate=lambda message: message):
        super().__init__(parent)
        self.setObjectName('sketchDXFExportReview')
        self.setWindowTitle(translate('Review sketch DXF'))
        self.translate = translate
        self.prepared = result
        layout = QtWidgets.QVBoxLayout(self)
        self.source = source = QtWidgets.QLabel(source_label)
        source.setTextFormat(QtCore.Qt.PlainText)
        source.setWordWrap(True)
        layout.addWidget(source)
        plane = QtWidgets.QLabel(translate('DXF uses the sketch plane’s local XY coordinates in millimeters.'))
        plane.setWordWrap(True)
        layout.addWidget(plane)
        self.include_construction = QtWidgets.QCheckBox(translate('Include construction geometry'))
        self.include_construction.setObjectName('dxfIncludeConstruction')
        self.include_construction.setChecked(True)
        self.include_construction.setEnabled(bool(result and result.full.construction))
        layout.addWidget(self.include_construction)
        self.rows = QtWidgets.QTreeWidget()
        self.rows.setObjectName('dxfExportEntityCounts')
        self.rows.setHeaderLabels([translate(label) for label in ('DXF entity', 'Sketch geometry', 'Construction')])
        self.rows.setRootIsDecorated(False)
        self.rows.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.rows.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.rows.setMinimumHeight(104)
        self.rows.setMaximumHeight(155)
        self.rows.setAccessibleName(translate('DXF entity'))
        self.rows.header().setStretchLastSection(False)
        self.rows.header().setSectionResizeMode(QtWidgets.QHeaderView.Stretch)
        self.rows.header().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeToContents)
        self.rows.header().setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeToContents)
        layout.addWidget(self.rows)
        self.summary = QtWidgets.QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.include_construction.toggled.connect(self._sync)
        if result:
            self._sync()
        else:
            self.buttons.button(QtWidgets.QDialogButtonBox.Save).setEnabled(False)

    def variant(self):
        return self.prepared.full if self.include_construction.isChecked() else self.prepared.without_construction

    def _sync(self, *_):
        variant = self.variant()
        geometry, construction = dict(variant.geometry), dict(variant.construction)
        self.rows.clear()
        for name in sorted(geometry.keys() | construction.keys()):
            values = [name, str(geometry.get(name, 0)), str(construction.get(name, 0))]
            row = QtWidgets.QTreeWidgetItem(values)
            for column in (1, 2):
                row.setTextAlignment(column, QtCore.Qt.AlignCenter)
            self.rows.addTopLevelItem(row)
        text = self.translate('DXF entities: {count}').format(count=variant.entity_count)
        if not variant.entity_count:
            text = self.translate('There are no sketch entities to export.')
        self.summary.setText(text)
        self.buttons.button(QtWidgets.QDialogButtonBox.Save).setEnabled(bool(variant.entity_count))

    def accept(self):
        if self.prepared and self.variant().entity_count:
            super().accept()


def save_sketch_dxf_command(owner, feature_id=None, *, history_preview=None):
    return export_file(owner, 'dxf', feature_id=feature_id, history_preview=history_preview)


def sketch_page(owner, feature_id, *, history_preview=None):
    manager = owner.action_manager
    graph = manager.parametric_graph
    document = getattr(getattr(owner, 'documents', None), 'current', None)
    sketches = [(row, step, graph.results[step.id]) for row, step in enumerate(graph.features, 1)
                if step.kind in DXF_SKETCH_KINDS and step.id in graph.results
                and (feature_id is None or step.id == feature_id)] if graph is not None else []
    if not sketches:
        raise ValueError('Create a parametric sketch before exporting DXF.')
    marker = owner.timeline_widget.marker_row if history_preview is not None else None
    tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
    stale = 'The selected sketch or history marker changed. Choose the sketch again.'

    def verify():
        if (owner.action_manager is not manager or manager.parametric_graph is not graph
                or getattr(getattr(owner, 'documents', None), 'current', None) is not document
                or graph.results.get(feature.id) is not sketch
                or getattr(owner, 'timeline_preview', None) is not history_preview):
            raise ValueError(stale)
        current_features = graph.features
        if row > len(current_features) or current_features[row - 1] != feature:
            raise ValueError(stale)
        if history_preview is not None:
            if history_preview.graph is not graph or row > marker or owner.timeline_widget.marker_row != marker:
                raise ValueError(stale)
        elif manager.interaction_locked or manager.sketch_editing:
            raise ValueError('Finish the active operation first.')

    row, feature, sketch = sketches[-1]
    verify()
    dialog = SketchDXFExportDialog('', None, owner.window, translate=tr)
    ready = dialog.buttons.button(QtWidgets.QDialogButtonBox.Save)
    picker = QtWidgets.QComboBox()
    picker.setObjectName('exportSketch')
    picker.setAccessibleName(tr('Sketch'))
    for number, item, _ in sketches:
        picker.addItem(tr('Timeline step {number}: {name}').format(number=number, name=item.name), item.id)
    picker.setCurrentIndex(len(sketches) - 1)
    dialog.layout().insertWidget(0, picker)
    dialog.source.hide()

    def choose(index):
        nonlocal row, feature, sketch
        row, feature, sketch = sketches[index]
        ready.setEnabled(False)
        dialog.rows.clear()
        dialog.prepared = None
        dialog.include_construction.setEnabled(False)
        try:
            verify()
            dialog.prepared = prepare_sketch_dxf(sketch)
            dialog.include_construction.setEnabled(bool(dialog.prepared.full.construction))
            dialog._sync()
        except (DXFError, OSError, ValueError, RuntimeError, TypeError) as exc:
            dialog.summary.setText(tr(str(exc)))

    picker.currentIndexChanged.connect(choose)
    choose(picker.currentIndex())

    def publish(path):
        variant = dialog.variant()
        verify()
        unchanged = review_export_targets(owner, (path,), identity='sketchDXFOverwriteReview',
                                          title='Replace sketch DXF?', prompt='Replace the selected DXF file?',
                                          translate=tr)
        if unchanged is None:
            return False

        def before_replace():
            verify()
            unchanged()

        before_replace()
        save_reviewed_sketch_dxf(variant, path, before_replace=before_replace)
        owner.report_status(tr('Exported sketch: {name}').format(name=path.name))
        return True

    def save(path):
        try:
            return publish(path)
        except (DXFError, OSError, ValueError, RuntimeError, TypeError) as exc:
            if str(exc) == stale:
                owner.report_status(tr(stale))
            else:
                viewport_notice(owner, 'Save As DXF', str(exc), warning=True)
            return False

    return ExportPage(dialog, save, ready, feature.name if feature_id is not None else '')
