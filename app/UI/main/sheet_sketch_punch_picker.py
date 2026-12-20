"""Small stable-key picker for several exact saved sketch regions."""
from PySide6 import QtCore, QtWidgets

from UI.model.sheet_sketch_punch import CUT_PROFILES, CUT_SKETCH, SKETCH_CROSS_RECTANGLES, sketch_on_strip_face


class SketchPunchPicker(QtWidgets.QWidget):
    changed = QtCore.Signal()

    def __init__(self, graph, frame, initial, parent=None, *, tr=lambda x: x):
        super().__init__(parent)
        self.tr, self.graph, self.initial = tr, graph, initial
        self.saved_checks = {}
        self.current_id = None
        self.sketch = QtWidgets.QComboBox()
        self.sketch.setObjectName('sheetPunchSketch')
        self.regions = QtWidgets.QListWidget()
        self.regions.setObjectName('sheetPunchRegions')
        self.regions.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.regions.setMinimumHeight(76)
        self.regions.setMaximumHeight(150)
        for index, step in enumerate(graph.features, 1):
            if self.sketch.count() >= 128:
                break
            if (step.kind != 'planar_sketch' or step.id not in graph.results
                    or not sketch_on_strip_face(graph.results[step.id], frame)
                    or not any(getattr(graph.results[step.id], 'profile_keys', ()))):
                continue
            self.sketch.addItem(tr('{timeline}. {name}').format(timeline=index, name=step.name), step.id)
        initial_id = initial.get(CUT_SKETCH)
        if initial_id:
            self.saved_checks[initial_id] = set(initial.get(CUT_PROFILES, ()))
            index = self.sketch.findData(initial_id)
            if index < 0:
                self.sketch.addItem(tr('Unavailable cutout sketch'), initial_id)
                index = self.sketch.count() - 1
            self.sketch.setCurrentIndex(index)
        layout = QtWidgets.QFormLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addRow(tr('Cutout sketch'), self.sketch)
        layout.addRow(tr('Closed regions'), self.regions)
        self.cross_bends = QtWidgets.QCheckBox(tr('Allow axis-aligned rectangles across bends'))
        self.cross_bends.setObjectName('sheetSketchCrossBends')
        self.cross_bends.setChecked(initial.get(SKETCH_CROSS_RECTANGLES, False))
        layout.addRow(self.cross_bends)
        self.cross_bends.toggled.connect(lambda _: self.changed.emit())
        self.sketch.currentIndexChanged.connect(self._rebuild)
        self.regions.itemChanged.connect(lambda _: self.changed.emit())
        self._rebuild()

    def _checked(self):
        return [self.regions.item(i).data(QtCore.Qt.UserRole) for i in range(self.regions.count())
                if self.regions.item(i).checkState() == QtCore.Qt.Checked]

    def _rebuild(self, *_):
        if self.current_id is not None:
            self.saved_checks[self.current_id] = set(self._checked())
        self.current_id = identity = self.sketch.currentData()
        sketch = self.graph.results.get(identity)
        checked = self.saved_checks.get(identity, set())
        keys = tuple(getattr(sketch, 'profile_keys', ()))[:128]
        with QtCore.QSignalBlocker(self.regions):
            self.regions.clear()
            for index, key in enumerate(keys, 1):
                if not key:
                    continue
                self._row(key, self.tr('Region {number}').format(number=index), key in checked)
            for key in sorted(checked - set(keys)):
                self._row(key, self.tr('Unavailable cutout region'), True)
        self.changed.emit()

    def _row(self, key, label, checked):
        item = QtWidgets.QListWidgetItem(label)
        item.setFlags(QtCore.Qt.ItemIsEnabled | QtCore.Qt.ItemIsUserCheckable)
        item.setData(QtCore.Qt.UserRole, key)
        item.setCheckState(QtCore.Qt.Checked if checked else QtCore.Qt.Unchecked)
        self.regions.addItem(item)

    def arguments(self):
        args = {CUT_SKETCH: self.sketch.currentData(), CUT_PROFILES: self._checked()}
        if self.cross_bends.isChecked():
            args[SKETCH_CROSS_RECTANGLES] = True
        return args
