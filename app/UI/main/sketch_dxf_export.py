"""Review the exact DXF payload before publishing a saved planar sketch."""

from pathlib import Path

from ezdxf import DXFError
from PySide6 import QtCore, QtWidgets

from UI.main.export_overwrite_review import review_export_targets
from UI.main.panel_inputs import run_viewport_tool, viewport_notice
from UI.model.sketch_dxf import DXF_SKETCH_KINDS, prepare_sketch_dxf, save_reviewed_sketch_dxf


class SketchDXFExportDialog(QtWidgets.QDialog):
    def __init__(self, source_label, result, parent=None, *, translate=lambda message: message):
        super().__init__(parent)
        self.setObjectName('sketchDXFExportReview')
        self.setWindowTitle(translate('Review sketch DXF'))
        self.translate = translate
        self.prepared = result
        layout = QtWidgets.QVBoxLayout(self)
        source = QtWidgets.QLabel(source_label)
        source.setTextFormat(QtCore.Qt.PlainText)
        source.setWordWrap(True)
        layout.addWidget(source)
        plane = QtWidgets.QLabel(translate('DXF uses the sketch plane’s local XY coordinates in millimeters.'))
        plane.setWordWrap(True)
        layout.addWidget(plane)
        self.include_construction = QtWidgets.QCheckBox(translate('Include construction geometry'))
        self.include_construction.setObjectName('dxfIncludeConstruction')
        self.include_construction.setChecked(True)
        self.include_construction.setEnabled(bool(result.full.construction))
        layout.addWidget(self.include_construction)
        self.rows = QtWidgets.QTreeWidget()
        self.rows.setObjectName('dxfExportEntityCounts')
        self.rows.setHeaderLabels([translate(label) for label in ('DXF entity', 'Sketch geometry', 'Construction')])
        self.rows.setRootIsDecorated(False)
        self.rows.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.rows.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.rows.setMinimumHeight(145)
        self.rows.header().setSectionResizeMode(QtWidgets.QHeaderView.Stretch)
        layout.addWidget(self.rows)
        self.summary = QtWidgets.QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.include_construction.toggled.connect(self._sync)
        self._sync()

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
        if self.variant().entity_count:
            super().accept()


def save_sketch_dxf_command(owner, feature_id, *, history_preview=None):
    manager = owner.action_manager
    graph = manager.parametric_graph
    document = getattr(getattr(owner, 'documents', None), 'current', None)
    if graph is None or feature_id not in graph.results:
        return False
    source = next(((row, feature) for row, feature in enumerate(graph.features, 1)
                   if feature.id == feature_id and feature.kind in DXF_SKETCH_KINDS), None)
    if source is None:
        return False
    row, feature = source
    sketch = graph.results[feature_id]
    marker = owner.timeline_widget.marker_row if history_preview is not None else None
    tr = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    stale = 'The selected sketch or history marker changed. Choose the sketch again.'

    def verify():
        if (owner.action_manager is not manager or manager.parametric_graph is not graph
                or getattr(getattr(owner, 'documents', None), 'current', None) is not document
                or graph.results.get(feature_id) is not sketch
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

    dialog = None
    try:
        verify()
        result = prepare_sketch_dxf(sketch)
        title = tr('Timeline step {number}: {name}').format(number=row, name=feature.name)
        dialog = SketchDXFExportDialog(title, result, owner.window, translate=tr)
        if run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted:
            return False
        variant = dialog.variant()
        verify()
        unsafe = '<>:"/\\|?*'
        filename = ''.join('_' if char in unsafe or ord(char) < 32 else char for char in feature.name)
        filename = (filename.strip(' .')[:100] or tr('Sketch')) + '.dxf'
        path, _ = QtWidgets.QFileDialog.getSaveFileName(owner.window, tr('Save As DXF'), filename,
            tr('DXF drawing (*.dxf)'), options=QtWidgets.QFileDialog.DontConfirmOverwrite)
        if not path:
            return False
        verify()
        path = Path(path).absolute()
        if path.suffix.casefold() != '.dxf':
            path = path.with_suffix('.dxf')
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
    except (DXFError, OSError, ValueError, RuntimeError, TypeError) as exc:
        if str(exc) == stale:
            owner.report_status(tr(stale))
        else:
            viewport_notice(owner, 'Save As DXF', str(exc), warning=True)
        return False
    finally:
        if dialog is not None:
            dialog.deleteLater()
