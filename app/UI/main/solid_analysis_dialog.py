"""Read-only section and interference previews."""
from itertools import combinations

import build123d as cad
from PySide6 import QtCore, QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.document_units import LENGTH_UNITS
from UI.model.split_body import splitting_plane


class SolidAnalysisDialog(QtWidgets.QDialog):
    def __init__(self, manager, mode, parent=None):
        super().__init__(parent)
        self.manager = manager
        self.shape = manager.current_part
        self.setWindowTitle('Section Analysis' if mode == 'section' else 'Interference')
        self.result_shape = None
        self.preview = []
        self.original = manager.plotter.actors.get('main_part')
        self.original_visible = self.original is not None and self.original.GetVisibility()
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        layout = QtWidgets.QVBoxLayout(self)
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(40)
        self.timer.timeout.connect(self.update_section)
        if mode == 'section':
            form = QtWidgets.QFormLayout()
            self.section_plane = QtWidgets.QComboBox()
            for label, normal in (('XY', (0, 0, 1)), ('XZ', (0, 1, 0)), ('YZ', (1, 0, 0))):
                self.section_plane.addItem(label, {'kind': 'plane', 'origin': [0, 0, 0], 'normal': list(normal)})
            for label, plane in manager.extrusion_planes():
                self.section_plane.addItem(label, plane)
            if target := manager.selected_extrusion_target():
                self.section_plane.addItem('Selected face', target[0])
                self.section_plane.setCurrentIndex(self.section_plane.count() - 1)
            self.offset = ExpressionSpinBox()
            self.offset.setRange(-1e6, 1e6)
            self.offset.setDecimals(3)
            self.offset.set_length_unit(manager.document_units)
            self.slider = QtWidgets.QSlider(QtCore.Qt.Horizontal)
            self.slider.setRange(0, 1000)
            self.slider.setAccessibleName('Section offset')
            self.flip = QtWidgets.QCheckBox('Flip section')
            self.section_plane.currentIndexChanged.connect(self.center_section)
            self.offset.valueChanged.connect(self.sync_slider)
            self.slider.valueChanged.connect(self.slider_changed)
            self.flip.toggled.connect(lambda: self.timer.start())
            form.addRow('Plane', self.section_plane)
            form.addRow('Offset', self.offset)
            form.addRow(self.slider)
            form.addRow(self.flip)
            layout.addLayout(form)
            self.center_section()
            self.update_section()
        else:
            self.show_interference()
        layout.addWidget(self.message)
        close = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        close.rejected.connect(self.reject)
        layout.addWidget(close)
        self.finished.connect(self.cleanup)

    def clear_preview(self):
        for actor in self.preview:
            self.manager.plotter.remove_actor(actor, render=False)
        self.preview.clear()
        if self.original is not None:
            self.original.SetVisibility(self.original_visible)

    def cleanup(self):
        self.timer.stop()
        self.clear_preview()
        self.manager.plotter.render()

    def selected_plane(self, offset):
        graph = self.manager.parametric_graph
        source_id = graph.latest_solid_id if graph is not None else None
        names, results = (graph.body_names.get(source_id), graph.results) if graph else (None, None)
        return splitting_plane(self.section_plane.currentData(), offset, self.shape, source_id, names, results)

    def center_section(self):
        try:
            plane = self.selected_plane(0.)
        except ValueError:
            self.timer.start()
            return
        box = self.shape.bounding_box()
        positions = [(cad.Vector(x, y, z) - plane.origin).dot(plane.z_dir)
                     for x in (box.min.X, box.max.X) for y in (box.min.Y, box.max.Y) for z in (box.min.Z, box.max.Z)]
        self.section_range = min(positions), max(positions)
        self.offset.setValue(sum(self.section_range) / 2)
        self.sync_slider()

    def sync_slider(self):
        if hasattr(self, 'section_range'):
            lo, hi = self.section_range
            with QtCore.QSignalBlocker(self.slider):
                self.slider.setValue(round(1000 * (self.offset.value() - lo) / max(hi - lo, 1e-8)))
        self.timer.start()

    def slider_changed(self, position):
        if hasattr(self, 'section_range'):
            lo, hi = self.section_range
            self.offset.setValue(lo + (hi - lo) * position / 1000)

    def update_section(self):
        self.timer.stop()
        self.clear_preview()
        try:
            plane = self.selected_plane(self.offset.value())
            solids = []
            keep = cad.Keep.BOTTOM if self.flip.isChecked() else cad.Keep.TOP
            for body in self.shape.solids():
                section = body.split(plane, keep=keep)
                if isinstance(section, list):
                    solids.extend(section)
                elif section is not None:
                    solids.extend(section.solids())
            if solids:
                mesh = b123d_to_pro_mesh(cad.Part(solids))
                self.preview.append(self.manager.plotter.add_mesh(mesh, color='#8fb5cc', pickable=False,
                                                                   smooth_shading=True, reset_camera=False, render=False))
            if self.original is not None:
                self.original.SetVisibility(False)
            self.message.setText('Drag or enter the section offset.' if solids else 'No geometry on this side of the plane.')
        except (ValueError, RuntimeError) as exc:
            self.message.setText(str(exc))
        self.manager.plotter.render()

    def show_interference(self):
        bodies = list(self.shape.solids())
        groups = []
        unit = self.manager.document_units
        scale = LENGTH_UNITS[unit]
        for (i, first), (j, second) in combinations(enumerate(bodies, 1), 2):
            common = first.intersect(second)
            if common is None or common.volume <= 1e-8:
                continue
            groups.append(f'Body {i} and {j} · {common.volume / scale**3:.6g} {unit}³')
            self.preview.append(self.manager.plotter.add_mesh(b123d_to_pro_mesh(common), color='#ef6570',
                                                               pickable=False, reset_camera=False, render=False))
        if groups and self.original is not None:
            self.original_opacity = self.original.GetProperty().GetOpacity()
            self.original.GetProperty().SetOpacity(.24)
            self.finished.connect(lambda: self.original.GetProperty().SetOpacity(self.original_opacity))
        self.message.setText('\n'.join(groups) if groups else 'No overlapping solid volume.')
        self.manager.plotter.render()
