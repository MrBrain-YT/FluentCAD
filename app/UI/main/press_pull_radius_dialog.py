"""Edit exactly the Fillet set that generated the selected cylindrical patch."""
from copy import deepcopy
from dataclasses import replace

import build123d as cad
from PySide6 import QtCore, QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.operation_fields import compact_form
from UI.main.scene_value_editor import SceneValueEditor
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.fillet_face_edit import grouped_fillet_face


class PressPullRadiusDialog(QtWidgets.QDialog):
    kind = 'press_pull'
    _preview_key = 'press_pull_fillet_set_preview'

    def __init__(self, owner, feature, group, index):
        super().__init__(owner.window)
        self.owner = owner
        self.manager = manager = owner.action_manager
        self.graph = manager.parametric_graph
        self.shape = manager.current_part
        self.feature, self.group = feature, group
        self.current = owner._model_edit_baseline(manager, self.graph)
        proof = grouped_fillet_face(self.graph, self.shape, index)
        if proof is None or proof[0].id != feature.id or proof[1] != group or group is None:
            raise ValueError('The selected fillet set can no longer be identified.')
        tr = self.translate = getattr(getattr(owner, 'shell_language', None), 'text', str)
        self.setProperty('anchorUnderCube', True)
        self.setWindowTitle(tr('Edit Fillet Set Radius'))
        self.setMinimumWidth(300)

        self.preview_actor = self.candidate = self.result_shape = self.badge = None
        self._closed = False
        self._last_value = None
        self._camera = self._camera_observer = None
        self.source_actor = manager.plotter.actors.get('main_part')
        self.original_opacity = self.source_actor.GetProperty().GetOpacity() if self.source_actor is not None else 1.
        chosen = self.shape.faces()[index]
        self.anchor = tuple(chosen.position_at(.43, .49))
        self.hidden = set(owner.hidden_extrude_body_ids() or ())

        layout = QtWidgets.QVBoxLayout(self)
        form = compact_form()
        layout.addLayout(form)
        name = QtWidgets.QLabel(feature.name)
        name.setTextFormat(QtCore.Qt.PlainText)
        name.setWordWrap(True)
        form.addRow(tr('Timeline Operation'), name)
        form.addRow(tr('Selection Set'), QtWidgets.QLabel(str(group + 1)))
        self.radius = ExpressionSpinBox()
        self.radius.setAccessibleName(tr('Radius'))
        self.radius.setDecimals(5)
        self.radius.setRange(.001, 1.e6)
        self.radius.setKeyboardTracking(False)
        self.radius.set_length_unit(manager.document_units)
        self.radius.load_parameter(feature.parameters['edge_groups'][group]['radius'], self.graph.values_for(feature.id))
        form.addRow(tr('Radius'), self.radius)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setProperty('role', 'error')
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.ok = self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(110)
        self.timer.timeout.connect(self.review)
        self.badge_timer = QtCore.QTimer(self)
        self.badge_timer.setSingleShot(True)
        self.badge_timer.timeout.connect(self.sync_badge)
        self.radius.valueChanged.connect(self.changed)
        self.radius.editingFinished.connect(self.changed)
        self.finished.connect(self.cleanup)

        if isinstance(manager.plotter, QtWidgets.QWidget):
            self.badge = SceneValueEditor(manager.plotter, self.radius, name=tr('Fillet Set Radius'))
            self._camera = manager.plotter.renderer.GetActiveCamera()
            self._camera_observer = self._camera.AddObserver('ModifiedEvent', self.schedule_badge)
            manager.plotter.installEventFilter(self)
        self.outline = None
        if self.source_actor is not None:
            mesh = manager._face_mesh([index], self.source_actor)
            self.outline = manager._highlight_geometry(mesh, '#57c1ff', opacity=.4)
        self.review()
        self.sync_badge()

    def schedule_badge(self, *_):
        if not self._closed and not self.badge_timer.isActive():
            self.badge_timer.start(0)

    def sync_badge(self):
        if self.badge is not None and not self._closed:
            self.badge.set_point(self.anchor)

    def eventFilter(self, watched, event):
        if watched is self.manager.plotter and event.type() == QtCore.QEvent.Resize:
            self.schedule_badge()
        return super().eventFilter(watched, event)

    def _value(self):
        expression = self.radius.stored_expression()
        return expression if expression is not None else self.radius.value()

    def _clear_preview(self):
        if self.preview_actor is not None:
            self.manager.plotter.remove_actor(self.preview_actor, render=False)
            self.preview_actor = None
        if self.source_actor is not None:
            self.source_actor.GetProperty().SetOpacity(self.original_opacity)

    def changed(self, *_):
        if not self._closed:
            self._last_value = self.candidate = self.result_shape = None
            self.ok.setEnabled(False)
            self.timer.start()

    def review(self):
        if self._closed:
            return
        self.timer.stop()
        self.candidate = self.result_shape = self._last_value = None
        self.ok.setEnabled(False)
        self._clear_preview()
        try:
            if not self.current():
                raise ValueError('The model changed. Reopen this tool.')
            value = self._value()
            params = deepcopy(self.feature.parameters)
            old = params['edge_groups'][self.group]['radius']
            if value == old:
                candidate = self.graph
            else:
                params['edge_groups'][self.group]['radius'] = value
                candidate = self.graph.replacing(replace(self.feature, parameters=params))
            if (candidate.latest_solid is None or candidate.blocked.keys() - self.graph.blocked.keys()
                    or any(issues.keys() - self.graph.link_issues.get(key, {}).keys()
                           for key, issues in candidate.link_issues.items())):
                raise ValueError('This radius would leave a dependent operation unresolved.')
            if candidate is not self.graph:
                names = candidate.body_names[candidate.latest_solid_id]
                shown = [body for body, name in zip(candidate.latest_solid.solids(), names, strict=True)
                         if name not in self.hidden]
                if not shown:
                    raise ValueError('No edited body is visible.')
                if self.source_actor is not None:
                    self.source_actor.GetProperty().SetOpacity(min(.18, self.original_opacity))
                self.preview_actor = self.manager.plotter.add_mesh(
                    b123d_to_pro_mesh(cad.Part(shown), .025, .16), name=self._preview_key,
                    pickable=False, color='#64bfd1', opacity=.78, render=False, reset_camera=False)
            self.candidate, self.result_shape, self._last_value = candidate, candidate.latest_solid, value
            self.ok.setEnabled(True)
            self.message.clear()
        except (ValueError, RuntimeError) as exc:
            self.message.setText(self.translate(str(exc)))
        self.manager.refresh_camera_clipping()
        self.manager.plotter.render()

    def accept(self):
        self.radius.interpretText()
        if self.badge is not None and not self.badge.finish_edit(commit=True, keep_invalid=True):
            return
        if self._value() != self._last_value or self.timer.isActive():
            self.review()
        if self.current() and self.candidate is not None:
            super().accept()
        elif not self.current():
            self.message.setText(self.translate('The model changed. Reopen this tool.'))

    def cleanup(self, *_):
        if self._closed:
            return
        self._closed = True
        self.timer.stop()
        self.badge_timer.stop()
        if self._camera_observer is not None:
            self._camera.RemoveObserver(self._camera_observer)
        if self.badge is not None:
            self.manager.plotter.removeEventFilter(self)
            self.badge.dispose()
            self.badge = None
        if self.outline is not None:
            self.manager.highlight_renderer.RemoveActor(self.outline)
        self._clear_preview()
        self.manager.refresh_camera_clipping()
        self.manager.plotter.render()
