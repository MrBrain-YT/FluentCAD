"""Read-only overlap analysis for pairs of solid bodies."""
from itertools import combinations

from PySide6 import QtWidgets

from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.document_units import LENGTH_UNITS


class InterferenceDialog(QtWidgets.QDialog):
    def __init__(self, manager, parent=None):
        super().__init__(parent)
        self.manager = manager
        self.shape = manager.current_part
        self.setWindowTitle('Interference')
        self.result_shape = None
        self.preview = []
        self.original = manager.plotter.actors.get('main_part')
        self.original_opacity = None
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(self.message)
        close = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        close.rejected.connect(self.reject)
        layout.addWidget(close)
        self.finished.connect(self.cleanup)
        self.show_interference()

    def cleanup(self):
        for actor in self.preview:
            self.manager.plotter.remove_actor(actor, render=False)
        self.preview.clear()
        if self.original is not None and self.original_opacity is not None:
            self.original.GetProperty().SetOpacity(self.original_opacity)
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
        self.message.setText('\n'.join(groups) if groups else 'No overlapping solid volume.')
        self.manager.plotter.render()
