"""Pick and round a BREP edge on the rolled-back solid."""
import numpy as np
from PySide6 import QtCore, QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.edge_selection import nearest_screen_polyline
from UI.model.timeline_fillet import fillet_at_boundary, insert_timeline_fillet


class TimelineFilletDialog(QtWidgets.QDialog):
    def __init__(self, preview, step, manager):
        super().__init__()
        self.setWindowTitle('Fillet at Marker')
        self.preview, self.step, self.manager = preview, step, manager
        self.edge, self.result_actor, self.candidate = None, None, None
        self.opacity = preview.actor.GetProperty().GetOpacity()
        self.source = preview.graph.results[preview.solid_id]
        self.faces = list(self.source.faces())
        self.edges = list(self.source.edges())
        self.edge_ids = {edge: index for index, edge in enumerate(self.edges)}
        layout = QtWidgets.QVBoxLayout(self)
        self.hint = QtWidgets.QLabel('Select an edge on the rolled-back body.')
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        form = QtWidgets.QFormLayout()
        self.radius = ExpressionSpinBox()
        self.radius.setRange(.00001, 1.e6)
        self.radius.setDecimals(5)
        self.radius.set_length_unit(manager.document_units)
        self.radius.setAccessibleName('Radius')
        self.radius.setValue(1.)
        self.radius.setKeyboardTracking(False)
        self.radius.valueChanged.connect(self.update_preview)
        form.addRow('Radius', self.radius)
        layout.addLayout(form)
        self.issue = QtWidgets.QLabel()
        self.issue.setTextFormat(QtCore.Qt.PlainText)
        self.issue.setWordWrap(True)
        self.issue.hide()
        layout.addWidget(self.issue)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(False)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

    def scene_click(self):
        picker = self.manager._pick_actor([self.preview.actor], tolerance=.006)
        picked = self.preview.picked_face(picker)
        if picked is None or not 0 <= picked[0] < len(self.faces):
            return
        renderer = self.preview.plotter.renderer

        def screen_line(edge):
            for parameter in np.linspace(0, 1, 25):
                renderer.SetWorldPoint(*edge.position_at(parameter), 1.)
                renderer.WorldToDisplay()
                yield renderer.GetDisplayPoint()[:2]

        choices = [(self.edge_ids[edge], list(screen_line(edge))) for edge in self.faces[picked[0]].edges()
                   if edge in self.edge_ids]
        selected = nearest_screen_polyline(choices, self.preview.plotter.iren.get_event_position(), 12.)
        if selected is not None:
            self.edge = selected
            self.update_preview()

    def reset_preview(self):
        if self.result_actor is not None:
            self.preview.plotter.remove_actor(self.result_actor, render=False)
            self.result_actor = None
        self.preview.actor.GetProperty().SetOpacity(self.opacity)
        self.preview.plotter.render()

    def show_issue(self, exc):
        self.issue.setText(str(exc))
        self.issue.show()

    def update_preview(self):
        self.reset_preview()
        self.issue.hide()
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(False)
        if self.edge is None:
            return
        self.hint.setText('One edge selected. Pick another edge to replace it.')
        try:
            _, prefix = fillet_at_boundary(self.preview.graph, self.step, self.edge, self.radius.value())
            self.result_actor = self.preview.plotter.add_mesh(
                b123d_to_pro_mesh(prefix.latest_solid), color='#adc9e8',
                smooth_shading=True, pickable=False, reset_camera=False, render=False)
        except (ValueError, RuntimeError) as exc:
            self.show_issue(exc)
            return
        self.preview.actor.GetProperty().SetOpacity(.15)
        self.preview.plotter.render()
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(True)

    def accept(self):
        self.radius.interpretText()
        try:
            self.candidate = insert_timeline_fillet(self.preview.graph, self.step, self.edge, self.radius.value())
        except (ValueError, RuntimeError) as exc:
            self.show_issue(exc)
            return
        super().accept()
