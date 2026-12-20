"""Review a solved mechanical follower at a proposed support drive coordinate."""
from PySide6 import QtCore, QtWidgets

from UI.main.panel_inputs import run_viewport_tool
from UI.main.tangent_relationship_dialog import TangentOverlay
from UI.model.document_units import LENGTH_UNITS
from UI.model.tangent_drive import TangentDrive

FRAME_COUNT = 12


class TangentDriveDialog(QtWidgets.QDialog):
    def __init__(self, plan, units, current, overlay, parent=None, *, translate=str):
        super().__init__(parent)
        self.setWindowTitle(translate('Drive Tangent Relationship'))
        self.setObjectName('tangentDriveDialog')
        self.setProperty('anchorUnderCube', True)
        self.plan, self.current, self.overlay, self.tr_text = plan, current, overlay, translate
        self.factor = LENGTH_UNITS[units] if plan.linear else 1.
        self.suffix = f" {translate(units)}" if plan.linear else '°'
        self.travel_factor, self.travel_suffix = LENGTH_UNITS[units], f" {translate(units)}"
        self.preview = None
        self._coordinates = []
        self._index = 0
        self._target = None
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(110)
        self._timer.timeout.connect(self._step)
        layout = QtWidgets.QVBoxLayout(self)
        message = QtWidgets.QLabel(translate('Drive the supporting joint and review where the Slider comes into contact. '
                                              'An unreachable or penetrating position cannot be applied.'))
        message.setWordWrap(True)
        layout.addWidget(message)
        form = QtWidgets.QFormLayout()
        driver = QtWidgets.QLabel(plan.driver.name)
        driver.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        driver.setWordWrap(True)
        form.addRow(translate('Support drive'), driver)
        self.target = QtWidgets.QDoubleSpinBox()
        self.target.setKeyboardTracking(False)
        self.target.setDecimals(9)
        self.target.setRange(plan.minimum / self.factor, plan.maximum / self.factor)
        self.target.setSuffix(self.suffix)
        self.target.setValue(plan.initial / self.factor)
        self.reference_field = self.target.value()
        form.addRow(translate('Proposed driver position'), self.target)
        layout.addLayout(form)

        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok
                                                  | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.ok = self.buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok)
        self.ok.setEnabled(False)
        self.review_button = self.buttons.addButton(translate('Pose'), QtWidgets.QDialogButtonBox.ButtonRole.ActionRole)
        self.review_button.setToolTip(translate('Preview the target position'))
        self.play_button = self.buttons.addButton(translate('Range'), QtWidgets.QDialogButtonBox.ButtonRole.ActionRole)
        self.play_button.setToolTip(translate('Review range'))
        self.review_button.clicked.connect(self.review)
        self.play_button.clicked.connect(self.play)
        self.target.valueChanged.connect(self._invalidate)
        layout.addWidget(self.buttons)
        self._display_start()

    @property
    def busy(self):
        return self._timer.isActive()

    def coordinate(self):
        if self.target.value() == self.reference_field:
            return self.plan.initial
        return float(self.target.value() * self.factor)

    def _value_label(self, pose):
        travel = f'{pose.contact.travel / self.travel_factor:.7g}{self.travel_suffix}'
        angle = f'{pose.coordinate / self.factor:.7g}{self.suffix}'
        return self.tr_text('Driver {coordinate} · Follower {travel}').format(coordinate=angle, travel=travel)

    def _display_start(self):
        self.overlay.update(self.plan.graph, self.plan.start, ())
        self.message.setText(self._value_label(self.plan.review(self.plan.initial)))

    def _invalidate(self, *_):
        self.stop()
        self.preview = None
        self.ok.setEnabled(False)
        self.overlay.clear()

    def _error(self, error):
        self._invalidate()
        self.message.setText(self.tr_text(str(error)))

    def _obtain(self, coordinate):
        if not self.current():
            raise ValueError('The assembly changed. Reopen Tangent Drive.')
        pose = self.plan.review(coordinate)
        self.overlay.update(pose.candidate, pose.contact, pose.moved_indices)
        return pose

    def review(self):
        self._invalidate()
        try:
            self.preview = self._obtain(self.coordinate())
        except (ValueError, RuntimeError) as error:
            self._error(error)
            return False
        self.ok.setEnabled(self.preview.candidate is not self.plan.graph)
        self.message.setText(self._value_label(self.preview))
        return True

    def stop(self):
        self._timer.stop()
        self._coordinates = []
        self._index = 0
        self._target = None
        self.target.setEnabled(True)
        self.review_button.setEnabled(True)
        self.play_button.setText(self.tr_text('Range'))

    def play(self):
        if self.busy:
            self._invalidate()
            self.message.setText(self.tr_text('Range review stopped without changing the model.'))
            return False
        coordinate = self.coordinate()
        if coordinate == self.plan.initial:
            self.message.setText(self.tr_text('Choose a different target to review a range.'))
            return False
        self._invalidate()
        self._target = coordinate
        start = self.plan.initial
        distance = coordinate - start
        # The model is rebuilt at each discrete frame; no interpolation is
        # passed off as a certified continuous collision or contact check.
        self._coordinates = [start + distance * i / FRAME_COUNT for i in range(1, FRAME_COUNT)]
        self._coordinates.append(coordinate)
        self.target.setEnabled(False)
        self.review_button.setEnabled(False)
        self.play_button.setText(self.tr_text('Stop'))
        self._timer.start()
        self._step()
        return True

    def _step(self):
        if not self._coordinates:
            self.stop()
            return
        value = self._coordinates[self._index]
        try:
            pose = self._obtain(value)
        except (ValueError, RuntimeError) as error:
            message = self.tr_text('Range blocked at {value}: {reason}').format(
                value=f'{value / self.factor:.7g}{self.suffix}', reason=self.tr_text(str(error)))
            self._error(message)
            return
        self._index += 1
        self.message.setText(self.tr_text('Frame {index}/{total}: {pose}').format(
            index=self._index, total=FRAME_COUNT, pose=self._value_label(pose)))
        if self._index == len(self._coordinates):
            self.stop()
            self.preview = pose
            self.ok.setEnabled(pose.candidate is not self.plan.graph)

    def accept(self):
        if self.current() and not self.busy and self.preview is not None and self.preview.coordinate == self.coordinate():
            super().accept()
        elif not self.current():
            self._error('The assembly changed. Reopen Tangent Drive.')

    def reject(self):
        self.stop()
        super().reject()


def open_tangent_drive(owner, identity):
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    translate = getattr(getattr(owner, 'shell_language', None), 'text', str)
    if manager.active_component_occurrence is not None:
        owner.report_status(owner._component_context_notice())
        return False
    graph = manager.parametric_graph
    if graph is None or graph.latest_solid is None or manager.current_part is not graph.latest_solid:
        return False
    from UI.model.ModelConverter import b123d_to_pro_mesh

    units = manager.document_units
    baseline = owner._model_edit_baseline(manager, graph)

    def current():
        return baseline() and manager.document_units == units and manager.active_component_occurrence is None

    overlay = TangentOverlay(owner.plotter, current, b123d_to_pro_mesh, manager)
    dialog = None
    locked = manager.interaction_locked
    try:
        plan = TangentDrive(graph, identity)
        dialog = TangentDriveDialog(plan, units, current, overlay, owner.window, translate=translate)
        manager.interaction_locked = True
        accepted = run_viewport_tool(owner, dialog) == QtWidgets.QDialog.DialogCode.Accepted
        if not accepted or dialog.preview is None:
            return False
        if not current():
            raise ValueError('The assembly changed. Reopen Tangent Drive.')
        candidate = plan.capture(manager.parametric_graph, dialog.preview)
        manager.interaction_locked = locked
        overlay.clear()
        if candidate is graph or manager.install_parametric_graph(candidate, preserve_camera=True) is False:
            return False
        owner.report_status(translate('Driver position saved with tangent contact.'))
        return True
    except (ValueError, RuntimeError) as error:
        owner.report_status(translate(str(error)))
        return False
    finally:
        manager.interaction_locked = locked
        if dialog is not None:
            dialog.stop()
            dialog.deleteLater()
        overlay.clear()


def offer_tangent_animation(owner, graph, *, focus_joint=None, focus_link=None):
    """Route a managed driver/follower to native contact review, not free motion."""
    from UI.model.tangent_relationship import active_tangent_relationship

    relation = active_tangent_relationship(graph)
    if relation is None or focus_link is not None:
        return None
    driver = relation.parameters.get('driver')
    follower = relation.parameters.get('follower')
    if focus_joint is not None and focus_joint not in (driver, follower):
        return None
    if relation.id not in graph.results:
        tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
        owner.report_status(tr('Resolve or suppress the unavailable tangent relationship before animation.'))
        return False
    if not driver:
        tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
        owner.report_status(tr('This tangent relationship has a fixed support, not a drive joint.'))
        return False
    return open_tangent_drive(owner, relation.id)
