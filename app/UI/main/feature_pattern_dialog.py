"""Preview repeated material changes from an operation."""
from dataclasses import replace

from PySide6 import QtWidgets

from UI.main.extrude_dialog import ExtrudeDialog
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.feature_pattern import PATTERNABLE_FEATURES


class FeaturePatternDialog(ExtrudeDialog):
    kind = 'feature_pattern'

    def __init__(self, manager, parent=None, *, feature=None, seed=None, layout_type='rectangular'):
        QtWidgets.QDialog.__init__(self, parent)
        self.manager = manager
        self.graph = manager.parametric_graph
        self.feature = feature or Feature.create('Feature Pattern', self.kind, {}, self.graph.latest_solid_id)
        self.result_shape = self.candidate = None
        self.handle = None
        self.setWindowTitle('Edit Feature Pattern' if feature is not None else 'Feature Pattern')
        self.saved = self.feature.parameters
        self.base_features = self.graph.features
        if feature is not None:
            position = next(i for i, item in enumerate(self.graph.features) if item.id == feature.id)
            self.base_features = self.graph.features[:position]
        self.baselines = {}
        self.seed = QtWidgets.QComboBox()
        baseline = None
        for item in self.base_features:
            source = self.graph.results.get(item.id)
            if not hasattr(source, 'solids') or not source.solids():
                continue
            if item.kind in PATTERNABLE_FEATURES:
                self.seed.addItem(item.name, item.id)
                self.baselines[item.id] = baseline
            baseline = item.id
        seed = self.saved.get('seed_id', seed)
        index = self.seed.findData(seed) if seed else self.seed.count() - 1
        self.seed.setCurrentIndex(index)
        self.seed.currentIndexChanged.connect(self.request_preview)
        self.form = QtWidgets.QFormLayout()
        self.form.addRow('Seed operation', self.seed)
        self.layout_type = QtWidgets.QComboBox()
        self.layout_type.addItem('Rectangular', 'rectangular')
        self.layout_type.addItem('Circular', 'circular')
        self.layout_type.setCurrentIndex(self.layout_type.findData(self.saved.get('layout', layout_type)))
        self.layout_type.currentIndexChanged.connect(self.request_preview)
        self.form.addRow('Pattern', self.layout_type)
        self.fields = {}
        self.length_fields = []
        for key, label, default in [('count_x', 'Count X', 2), ('count_y', 'Count Y', 1), ('count', 'Count', 4)]:
            field = QtWidgets.QSpinBox()
            field.setRange(1, 100)
            field.setValue(int(self.saved.get(key, default)))
            field.valueChanged.connect(self.request_preview)
            self.form.addRow(label, field)
            self.fields[key] = field
        for key, label, default in [('spacing_x', 'Spacing X', 10), ('spacing_y', 'Spacing Y', 10),
                                    ('angle', 'Angle', 360), ('x', 'Axis X', 0), ('y', 'Axis Y', 0), ('z', 'Axis Z', 0)]:
            value = self.saved.get('center', [0, 0, 0])['xyz'.index(key)] if key in 'xyz' else self.saved.get(key, default)
            field = self.number(float(value), -360 if key == 'angle' else -1e6, 360 if key == 'angle' else 1e6)
            field.valueChanged.connect(self.request_preview)
            self.form.addRow(label, field)
            self.fields[key] = field
            if key != 'angle':
                self.length_fields.append(field)
        self.axis = QtWidgets.QComboBox()
        self.axis.addItems(['Z', 'X', 'Y'])
        self.axis.setCurrentText(self.saved.get('axis', 'Z'))
        self.axis.currentIndexChanged.connect(self.request_preview)
        self.form.addRow('Axis', self.axis)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(self.form)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.finished.connect(self.clear_preview)
        self.update_preview()

    def set_document_units(self, unit):
        for field in self.length_fields:
            field.set_length_unit(unit)

    def build_shape(self):
        seed = self.seed.currentData()
        if seed is None:
            raise ValueError('Choose a solid operation to repeat.')
        kind = self.layout_type.currentData()
        params = dict(seed_id=seed, before_id=self.baselines[seed], layout=kind)
        keys = ('count', 'angle') if kind == 'circular' else ('count_x', 'count_y', 'spacing_x', 'spacing_y')
        params.update({key: self.fields[key].value() for key in keys})
        if kind == 'circular':
            params.update(axis=self.axis.currentText(), center=[self.fields[key].value() for key in 'xyz'])
        feature = replace(self.feature, parameters=params)
        features = [feature if item.id == feature.id else item for item in self.graph.features]
        if not any(item.id == feature.id for item in self.graph.features):
            features.append(feature)
        self.candidate = FeatureGraph(features, self.graph.parameters, previous=self.graph)
        return self.candidate.latest_solid

    def update_preview(self):
        circular = self.layout_type.currentData() == 'circular'
        for key, control in self.fields.items():
            self.form.setRowVisible(control, (key in ('count', 'angle', 'x', 'y', 'z')) == circular)
        self.form.setRowVisible(self.axis, circular)
        self._update_common_preview()
        self._finish_preview()
