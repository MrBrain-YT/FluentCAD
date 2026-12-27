"""Choose an earlier axis, local plane direction, or named straight sketch span."""
from PySide6 import QtCore, QtWidgets

from UI.model.sketch_projection_model_direction import make_model_direction

from UI.model.sketch_projection_direction import (
    make_projection_direction, make_projection_line_direction, make_projection_model_direction, resolve_projection_direction,
)


class SketchProjectionVectorSource(QtWidgets.QWidget):
    changed = QtCore.Signal()
    use_xyz = QtCore.Signal(object)
    pick_requested = QtCore.Signal(str, str)
    pick_cancelled = QtCore.Signal()

    def __init__(self, choices, graph, translate=str, *, can_copy_xyz=True, can_pick_model=None):
        super().__init__()
        self.setObjectName('sketchProjectionVectorSource')
        self.translate = translate
        self.can_copy_xyz = can_copy_xyz
        self.can_pick_model = can_copy_xyz if can_pick_model is None else can_pick_model
        self.graph = graph
        initial = graph()
        self.original_results = dict(initial.results)
        self.original_body_names = dict(initial.body_names)
        self.model_choices = {}
        self.choice_error = ''
        self.choices = {step.id: axes for step, axes in choices}
        tr = translate
        self.feature = QtWidgets.QComboBox()
        self.feature.setAccessibleName(tr('Vector source'))
        self.feature.addItem(tr('World XYZ values'), None)
        for i, (step, _) in enumerate(choices, 1):
            self.feature.addItem(f'{i}. {step.name}', step.id)
        self.axis = QtWidgets.QComboBox()
        self.axis.setAccessibleName(tr('Direction on the construction feature'))
        self.reverse = QtWidgets.QCheckBox(tr('Reverse Direction'))
        self.vector = QtWidgets.QLabel()
        self.copy_xyz = QtWidgets.QPushButton(tr('Use This Direction as World XYZ'))
        self.copy_xyz.setToolTip(tr('Copy the current vector to editable values without following the direction feature.'))
        self.copy_xyz.clicked.connect(self._copy_xyz)
        self.pick = QtWidgets.QPushButton(tr('Pick Direction on Model'))
        self.pick_cancel = QtWidgets.QPushButton(tr('Cancel Direction Pick'))
        self.pick.clicked.connect(self._request_pick)
        self.pick_cancel.clicked.connect(self.pick_cancelled.emit)
        self.pick_active = False
        self.resolved = None
        self.vector.setTextFormat(QtCore.Qt.PlainText)
        self.vector.setWordWrap(True)
        self.vector.setAccessibleName(tr('Resolved world vector'))
        self.layout = QtWidgets.QFormLayout(self)
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.layout.addRow(tr('Vector source'), self.feature)
        self.layout.addRow(tr('Direction on the construction feature'), self.axis)
        self.layout.addRow(self.reverse)
        self.layout.addRow(self.vector)
        self.layout.addRow(self.copy_xyz)
        self.layout.addRow(self.pick)
        self.layout.addRow(self.pick_cancel)
        self.feature.currentIndexChanged.connect(self._feature_changed)
        self.axis.currentIndexChanged.connect(self._direction_changed)
        self.reverse.toggled.connect(self._direction_changed)
        self._feature_changed()

    def reference(self):
        feature_id, axis = self.feature.currentData(), self.axis.currentData()
        if feature_id is None or axis is None:
            return None
        self.choice_error = ''
        if isinstance(axis, (tuple, list)):
            if axis[0] == 'curve':
                return make_projection_line_direction(feature_id, axis[1], self.reverse.isChecked())
            key = feature_id, tuple(axis)
            if key not in self.model_choices:
                try:
                    self.model_choices[key] = (make_model_direction(
                        feature_id, self.original_results.get(feature_id), self.original_body_names.get(feature_id),
                        key[1]), '')
                except (ValueError, RuntimeError) as exc:
                    self.model_choices[key] = (None, str(exc))
            witness, self.choice_error = self.model_choices[key]
            if witness is not None:
                return make_projection_model_direction(feature_id, witness, self.reverse.isChecked())
            # The invalid selection must never turn into manual coordinates.
            return {'feature_id': feature_id, 'model': None, 'sense': -1 if self.reverse.isChecked() else 1}
        return make_projection_direction(feature_id, axis, self.reverse.isChecked())

    def _feature_changed(self, *_):
        if self.pick_active:
            self.pick_cancelled.emit()
        identifier = self.feature.currentData()
        previous = self.axis.currentData()
        axes = self.choices.get(identifier, ())
        with QtCore.QSignalBlocker(self.axis):
            self.axis.clear()
            for index, axis in enumerate(axes, 1):
                if isinstance(axis, tuple) and axis[0] == 'curve':
                    label = self.translate('Straight segment {number}').format(number=index)
                    tooltip = self.translate('Name in the source sketch: {name}').format(name=axis[1])
                elif isinstance(axis, tuple):
                    label = self.translate('Planar face {number} normal' if axis[0] == 'model_face'
                                           else 'Straight model edge {number}').format(number=axis[1] + 1)
                    tooltip = label
                else:
                    label = self.translate('Along the construction axis') if axis == 'axis' else axis.upper()
                    tooltip = label
                self.axis.addItem(label, axis)
                self.axis.setItemData(self.axis.count() - 1, tooltip, QtCore.Qt.ToolTipRole)
            existing = self.axis.findData(previous)
            selected = existing if existing >= 0 else self.axis.findData('z')
            self.axis.setCurrentIndex(max(0, selected))
        self.layout.setRowVisible(self.axis, len(axes) > 1 or bool(axes and isinstance(axes[0], tuple)))
        self.layout.setRowVisible(self.reverse, bool(axes))
        self.layout.setRowVisible(self.vector, bool(axes))
        self.layout.setRowVisible(self.copy_xyz, self.can_copy_xyz and bool(axes))
        self._direction_changed()

    def _request_pick(self):
        value = self.axis.currentData()
        if self.can_pick_model and isinstance(value, (tuple, list)) and value[0] in ('model_face', 'model_edge'):
            self.pick_requested.emit(self.feature.currentData(), value[0])

    def set_pick_active(self, active):
        self.pick_active = active
        self.layout.setRowVisible(self.pick_cancel, active)
        self.pick.setEnabled(not active)

    def accept_model_pick(self, identifier, kind, index):
        if identifier != self.feature.currentData():
            return False
        for row in range(self.axis.count()):
            data = self.axis.itemData(row)
            if isinstance(data, (tuple, list)) and tuple(data) == (kind, index):
                self.axis.setCurrentIndex(row)
                self._direction_changed()
                return True
        return False

    def _copy_xyz(self):
        if self.resolved is not None:
            self.use_xyz.emit(self.resolved)

    def _direction_changed(self, *_):
        self.resolved = None
        reference = self.reference()
        if reference is not None:
            try:
                graph = self.graph()
                self.resolved = values = resolve_projection_direction(reference, graph.results, graph.body_names)
                text = self.translate('Resolved world vector: ({x}, {y}, {z})').format(
                    **{axis: self.locale().toString(value, 'f', 4) for axis, value in zip('xyz', values)})
            except (AttributeError, ValueError) as exc:
                text = self.translate(self.choice_error or str(exc)
                                      or 'The construction feature for the projection direction is unavailable.')
            self.vector.setText(text)
        else:
            self.vector.clear()
        self.copy_xyz.setEnabled(self.resolved is not None)
        value = self.axis.currentData()
        is_model = isinstance(value, (tuple, list)) and value[0] in ('model_face', 'model_edge')
        self.layout.setRowVisible(self.pick, self.can_pick_model and is_model)
        self.layout.setRowVisible(self.pick_cancel, self.pick_active)
        self.changed.emit()
