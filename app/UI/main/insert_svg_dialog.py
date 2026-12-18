"""Insert SVG linework on a construction plane as an editable sketch."""

from pathlib import Path

from PySide6 import QtCore, QtWidgets

from UI.main.panel_inputs import viewport_notice
from UI.main.sketch_import_preview import VectorImportPreview, VectorPlacementFields, vector_import_busy
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_import_placement import (
    SELECTED_FACE, WORLD_SKETCH_PLANES, selected_face_support, support_for_commit,
)
from UI.model.sketch_svg import import_sketch_svg

class InsertSvgDialog(QtWidgets.QDialog):
    def __init__(self, path, planes, parent=None, *, units='mm', translate=None, face=None):
        super().__init__(parent)
        text = translate or (lambda value: value)
        self.setWindowTitle(text('Insert SVG'))
        layout = QtWidgets.QVBoxLayout(self)
        file_label = QtWidgets.QLabel(Path(path).name)
        file_label.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(file_label)
        form = QtWidgets.QFormLayout()
        self.plane = QtWidgets.QComboBox()
        self.face = face
        for name in WORLD_SKETCH_PLANES:
            self.plane.addItem(text(f'{name} at origin'), (False, name))
        for index, plane in enumerate(planes, 1):
            self.plane.addItem(f'{index}. {plane.name}', (True, plane.id))
        if face is not None:
            self.plane.addItem(text('Selected planar face'), (False, SELECTED_FACE))
        form.addRow(text('Placement plane'), self.plane)
        self.placement = VectorPlacementFields(form, units, translate)
        self.scale, self.x, self.y, self.rotation = self.placement.fields
        layout.addLayout(form)
        hint = QtWidgets.QLabel(text('Editable paths, not fills or stroke widths. SVG origin stays at the upper-left.'))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

    def selection(self):
        existing, identifier = self.plane.currentData()
        return existing, self.face if identifier == SELECTED_FACE else identifier



def insert_svg_command(owner):
    manager = owner.action_manager
    if vector_import_busy(manager) or getattr(owner, 'timeline_preview', None) is not None:
        owner.report_status('Finish the active operation before inserting an SVG sketch.')
        return
    graph = manager.parametric_graph
    if graph is None and manager.current_part is not None:
        owner.report_status('Convert the snapshot model to parametric before inserting an SVG sketch.')
        return
    path, _ = QtWidgets.QFileDialog.getOpenFileName(owner.window, 'Insert SVG', '', 'SVG drawing (*.svg)')
    if not path:
        return
    features = list(graph.features) if graph is not None else []
    planes = [feature for feature in features if feature.kind == 'datum_plane' and feature.id in graph.results]
    translate = getattr(getattr(owner, 'shell_language', None), 'text', None)
    face = selected_face_support(manager, 'SVG Face Plane')
    dialog = InsertSvgDialog(path, planes, owner.window, units=manager.document_units, translate=translate, face=face)
    panel = getattr(owner, 'panel_inputs', None)
    preview = None
    try:
        try:
            if panel is not None:
                preview = VectorImportPreview(owner, dialog, graph, dialog.selection,
                                              lambda: path, lambda source: ((None, import_sketch_svg(source)),),
                                              translate=translate)
                preview.begin()
            result = panel.exec_dialog(dialog) if panel is not None else dialog.exec()
            if result != QtWidgets.QDialog.Accepted:
                return
            if manager.parametric_graph is not graph:
                raise ValueError('The model changed while placing the SVG sketch.')
            if preview is not None:
                (_, params), = preview.approved()
            else:
                params = dialog.placement.placement().apply(import_sketch_svg(path))
            selection = dialog.selection()
        finally:
            if preview is not None:
                preview.close()
            dialog.deleteLater()
        plane_id, additions = support_for_commit(selection, 'SVG Plane')
        sketch = Feature.create(Path(path).stem[:128].strip() or 'SVG Sketch', 'planar_sketch', params, plane_id)
        additions.append(sketch)
        candidate = graph.inserting(len(features), additions) if graph is not None else FeatureGraph(additions)
        manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True,
                                         initial_undo=FeatureGraph() if graph is None else None)
        manager.show_parametric_profiles(sketch.id, append=True)
        owner.report_status(f'Inserted SVG sketch: {sketch.name}')
    except (ValueError, RuntimeError, OSError) as exc:
        viewport_notice(owner, 'Insert SVG', str(exc), warning=True)
