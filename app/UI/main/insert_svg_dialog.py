"""Insert SVG linework on a construction plane as an editable sketch."""

from pathlib import Path

from PySide6 import QtCore, QtWidgets

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_svg import import_sketch_svg


_WORLD_PLANES = {
    'XY': {'normal': [0, 0, 1], 'x_dir': [1, 0, 0]},
    'XZ': {'normal': [0, -1, 0], 'x_dir': [1, 0, 0]},
    'YZ': {'normal': [1, 0, 0], 'x_dir': [0, 1, 0]},
}


class InsertSvgDialog(QtWidgets.QDialog):
    def __init__(self, path, planes, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Insert SVG')
        layout = QtWidgets.QVBoxLayout(self)
        file_label = QtWidgets.QLabel(Path(path).name)
        file_label.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(file_label)
        form = QtWidgets.QFormLayout()
        self.plane = QtWidgets.QComboBox()
        for name in _WORLD_PLANES:
            self.plane.addItem(f'{name} at origin', (False, name))
        for index, plane in enumerate(planes, 1):
            self.plane.addItem(f'{index}. {plane.name}', (True, plane.id))
        form.addRow('Placement plane', self.plane)
        self.scale = QtWidgets.QDoubleSpinBox()
        self.scale.setDecimals(6)
        self.scale.setRange(.000001, 10000)
        self.scale.setSingleStep(.1)
        self.scale.setValue(1.0)
        form.addRow('Scale factor', self.scale)
        self.x, self.y = (QtWidgets.QDoubleSpinBox() for _ in range(2))
        for label, field in (('Offset X', self.x), ('Offset Y', self.y)):
            field.setDecimals(5)
            field.setRange(-1e6, 1e6)
            field.setSuffix(' mm')
            form.addRow(label, field)
        self.rotation = QtWidgets.QDoubleSpinBox()
        self.rotation.setDecimals(3)
        self.rotation.setRange(-360.0, 360.0)
        self.rotation.setSuffix('°')
        form.addRow('Rotation', self.rotation)
        layout.addLayout(form)
        hint = QtWidgets.QLabel('Editable paths, not fills or stroke widths. SVG origin stays at the upper-left.')
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

    def options(self):
        return dict(scale=self.scale.value(), x=self.x.value(), y=self.y.value(), rotation=self.rotation.value())


def insert_svg_command(owner):
    manager = owner.action_manager
    if (manager.sketch_editing or manager.pending_sketch or manager.selecting_sketch_plane
            or manager.interaction_locked or manager.profile_selection_callback is not None
            or getattr(owner, 'timeline_preview', None) is not None):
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
    dialog = InsertSvgDialog(path, planes, owner.window)
    try:
        if dialog.exec() != QtWidgets.QDialog.Accepted:
            return
        options = dialog.options()
        existing, plane = dialog.plane.currentData()
    finally:
        dialog.deleteLater()
    try:
        params = import_sketch_svg(path, **options)
        if existing:
            plane_id = plane
        else:
            feature = Feature.create('SVG Plane', 'datum_plane', {'origin': [0, 0, 0], **_WORLD_PLANES[plane]})
            features.append(feature)
            plane_id = feature.id
        sketch = Feature.create(Path(path).stem[:128].strip() or 'SVG Sketch', 'planar_sketch', params, plane_id)
        candidate = FeatureGraph([*features, sketch], graph.parameters if graph else {}, previous=graph)
        manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True)
        if graph is None:
            manager.graph_undo.append(FeatureGraph().to_data())
        manager.show_parametric_profiles(sketch.id, append=True)
        owner.report_status(f'Inserted SVG sketch: {sketch.name}')
    except (ValueError, RuntimeError, OSError) as exc:
        QtWidgets.QMessageBox.warning(owner.window, 'Insert SVG', str(exc))
