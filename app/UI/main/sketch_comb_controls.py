"""Sketch Palette controls for inspecting the selected spline's curvature."""
from PySide6 import QtCore, QtWidgets

from UI.main.sketch_comb_overlay import SketchCombOverlay, spline_key


class SketchCombControls(QtWidgets.QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.manager = owner.action_manager
        self.overlay = SketchCombOverlay(owner.plotter)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        self.toggle = QtWidgets.QCheckBox('Curvature Comb')
        self.toggle.toggled.connect(self.set_visible_comb)
        layout.addWidget(self.toggle)
        self.options = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(self.options)
        form.setContentsMargins(12, 0, 0, 0)
        form.setSpacing(4)
        self.density = QtWidgets.QSpinBox()
        self.density.setRange(2, 250)
        self.density.setKeyboardTracking(False)
        self.density.setValue(self.overlay.settings.count)
        self.density.valueChanged.connect(lambda count: self.configure(count=count))
        self.scale = QtWidgets.QDoubleSpinBox()
        self.scale.setRange(.01, 1000000.)
        self.scale.setDecimals(2)
        self.scale.setKeyboardTracking(False)
        self.scale.setValue(self.overlay.settings.scale_mm2)
        self.scale.valueChanged.connect(lambda scale: self.configure(scale_mm2=scale))
        for title, field in (('Density', self.density), ('Scale (mm²)', self.scale)):
            label = QtWidgets.QLabel(title)
            label.setBuddy(field)
            field.setAccessibleName(title)
            form.addRow(label, field)
        layout.addWidget(self.options)
        self.hide()

    def source(self):
        manager = self.manager
        graph = manager.history_edit_graph
        sketch_id = manager.history_edit_id
        if not manager.sketch_editing or graph is None or sketch_id is None:
            return None, None
        return sketch_id, graph.results.get(sketch_id)

    def selection(self, sketch):
        manager = self.manager
        if (sketch is None or manager.interaction_locked or manager.active_tool is not None
                or manager.sketch_modifier is not None or len(manager.history_selection_items) != 1):
            return None
        kind, index = next(iter(manager.history_selection_items))
        if (kind == 'entity' and type(index) is int and 0 <= index < len(sketch.entities)
                and spline_key(sketch.entities[index]) is not None):
            return index
        return None

    def set_visible_comb(self, enabled):
        sketch_id, sketch = self.source()
        index = self.selection(sketch)
        if index is None:
            return
        try:
            changed = self.overlay.show(sketch_id, sketch, index) if enabled else self.overlay.clear()
        except ValueError as error:
            self.manager.status_callback(str(error))
            changed = True
        if changed:
            self.overlay.plotter.render()
        self.refresh()

    def toggle_for_selection(self):
        if self.selection(self.source()[1]) is not None:
            self.set_visible_comb(not self.toggle.isChecked())

    def configure(self, **values):
        try:
            if self.overlay.configure(*self.source(), **values):
                self.overlay.plotter.render()
        except ValueError as error:
            self.manager.status_callback(str(error))
            with QtCore.QSignalBlocker(self.density), QtCore.QSignalBlocker(self.scale):
                self.density.setValue(self.overlay.settings.count)
                self.scale.setValue(self.overlay.settings.scale_mm2)

    def refresh(self):
        sketch_id, sketch = self.source()
        try:
            changed = self.overlay.refresh(sketch_id, sketch)
        except ValueError as error:
            changed = self.overlay.clear()
            self.manager.status_callback(str(error))
        if changed:
            self.overlay.plotter.render()
        index = self.selection(sketch)
        self.setVisible(index is not None)
        enabled = (index is not None
                   and self.overlay.target == (sketch_id, spline_key(sketch.entities[index])))
        with QtCore.QSignalBlocker(self.toggle):
            self.toggle.setChecked(enabled)
        self.options.setVisible(enabled)
