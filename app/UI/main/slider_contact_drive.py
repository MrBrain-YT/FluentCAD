"""Review a contact-limited Slider position below the ViewCube."""

from PySide6 import QtCore, QtWidgets

from UI.main.move_display_preview import IndependentMoveDisplayPreview, display_location_matrix
from UI.main.panel_inputs import run_viewport_tool
from UI.model.document_units import LENGTH_UNITS
from UI.main.joint_symbols import JOINT_SYMBOL_PREFIX
from UI.model.slider_contact_drive import SliderContactDrive


class SliderContactDialog(QtWidgets.QDialog):
    def __init__(self, owner, plan, stable, translate):
        super().__init__(owner.window)
        self.setObjectName('sliderContactDrive')
        self.setWindowTitle(translate('Drive Slider with Contacts…'))
        self.setProperty('anchorUnderCube', True)
        self.manager, self.plan, self.stable, self.translate = owner.action_manager, plan, stable, translate
        self.reviewed = self.candidate = None
        self.plotter = self.manager.plotter
        self.display = IndependentMoveDisplayPreview(self.manager, actor_prefix='fluent_slider_contact_')
        self.symbols = ()
        self.factor = LENGTH_UNITS[self.manager.document_units]
        form = QtWidgets.QFormLayout(self)
        note = QtWidgets.QLabel(translate('Review the first contact along the current Slider axis before applying.'))
        note.setWordWrap(True)
        form.addRow(note)
        self.position = QtWidgets.QDoubleSpinBox(self)
        self.position.setObjectName('sliderContactTarget')
        self.position.setDecimals(12)
        self.position.setRange(*(value / self.factor for value in plan.review_bounds))
        self.position.setValue(plan.initial / self.factor)
        self.position.setSuffix(' ' + translate(self.manager.document_units))
        form.addRow(translate('Requested position'), self.position)
        self.readout = QtWidgets.QLabel(self)
        self.readout.setObjectName('sliderContactReadout')
        self.readout.setTextFormat(QtCore.Qt.PlainText)
        self.readout.setWordWrap(True)
        form.addRow(self.readout)
        self.range_readout = QtWidgets.QLabel(self)
        self.range_readout.setObjectName('sliderContactRange')
        self.range_readout.setTextFormat(QtCore.Qt.PlainText)
        self.range_readout.setWordWrap(True)
        self.range_readout.hide()
        form.addRow(self.range_readout)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel, self)
        buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
        preview = buttons.addButton(translate('Preview Position'), QtWidgets.QDialogButtonBox.ActionRole)
        preview.setObjectName('sliderContactPreview')
        check_range = buttons.addButton(translate('Review Travel Range'), QtWidgets.QDialogButtonBox.ActionRole)
        check_range.setObjectName('sliderContactReviewRange')
        self.apply = buttons.addButton(translate('Capture Position'), QtWidgets.QDialogButtonBox.AcceptRole)
        self.apply.setObjectName('sliderContactCapture')
        self.apply.setEnabled(False)
        form.addRow(buttons)
        preview.clicked.connect(self.preview)
        check_range.clicked.connect(self.check_range)
        buttons.accepted.connect(self.capture)
        buttons.rejected.connect(self.reject)
        self.position.valueChanged.connect(self.invalidate)

    def close_preview(self):
        active = self.display.source is not None
        self.display.close(refresh_clipping=self.stable())
        if not getattr(self.plotter, '_closed', False):
            for name, actor in self.symbols:
                if self.plotter.actors.get(name) is actor:
                    actor.SetVisibility(True)
            if active:
                self.plotter.render()
        self.symbols = ()

    def invalidate(self):
        self.close_preview()
        self.reviewed = None
        self.apply.setEnabled(False)
        self.readout.clear()

    def position_text(self, value):
        locale = self.position.locale()
        return locale.toString(value / self.factor, 'f', 9) + self.position.suffix()

    def requested_position(self):
        value = self.position.value()
        # Qt rounds its displayed limits; an exact endpoint survives the
        # unit conversion even when its decimal representation rounds out.
        if self.position.minimum() == self.position.maximum():
            return self.plan.initial
        if value == self.position.minimum():
            return self.plan.review_bounds[0]
        if value == self.position.maximum():
            return self.plan.review_bounds[1]
        return value * self.factor

    def check_range(self):
        tr = self.translate

        def describe(review, limit, saved_bound):
            if review.blocker is not None:
                cause = review.blocker
            elif limit == saved_bound:
                cause = tr('Joint limit')
            else:
                cause = tr('Review distance limit')
            return tr('{position} ({cause})').format(position=self.position_text(review.reached), cause=cause)

        try:
            if not self.stable():
                raise ValueError('The assembly changed. Reopen Contact Drive.')
            lower, upper = self.plan.range_review()
            data = [describe(review, limit, bound) for review, limit, bound
                    in zip((lower, upper), self.plan.review_bounds, self.plan.bounds, strict=True)]
            message = tr('Reviewed travel: {lower} to {upper}').format(lower=data[0], upper=data[1])
        except (ValueError, RuntimeError) as error:
            message = tr(str(error))
        self.range_readout.setText(message)
        self.range_readout.show()

    def preview(self):
        self.invalidate()
        tr = self.translate
        try:
            if not self.stable():
                raise ValueError('The assembly changed. Reopen Contact Drive.')
            review = self.plan.review(self.requested_position())
            source = self.plotter.actors.get('main_part')
            if not self.display.prepare_groups(source, (self.plan.indices,), ('moving',)):
                raise ValueError('Show the moving component before reviewing Contact Drive.')
            self.symbols = tuple((name, actor) for name, actor in self.plotter.actors.items()
                                 if isinstance(name, str) and name.startswith(JOINT_SYMBOL_PREFIX)
                                 and actor.GetVisibility())
            for _, actor in self.symbols:
                actor.SetVisibility(False)
            if not self.display.apply_group_matrices({'moving': display_location_matrix(review.location)}):
                raise ValueError('Show the moving component before reviewing Contact Drive.')
            self.plotter.render()
        except (ValueError, RuntimeError) as error:
            self.invalidate()
            self.readout.setText(tr(str(error)))
            return
        self.reviewed = review
        position = self.position_text(review.reached)
        message = ('Stops at {position}: {component}' if review.blocker is not None
                   else 'Reaches {position} without a contact stop.')
        self.readout.setText(tr(message).format(position=position, component=review.blocker))
        self.apply.setEnabled(abs(review.reached - self.plan.initial) > 1.e-10)

    def capture(self):
        if self.reviewed is None or not self.apply.isEnabled():
            return
        try:
            if not self.stable() or self.plotter.actors.get('main_part') is not self.display.source:
                raise ValueError('The assembly changed. Reopen Contact Drive.')
            self.candidate = self.plan.capture(self.manager.parametric_graph, self.reviewed)
        except (ValueError, RuntimeError) as error:
            self.invalidate()
            self.readout.setText(self.translate(str(error)))
            return
        self.accept()


def open_slider_contact_drive(owner, identity):
    manager = owner.action_manager
    graph, part = manager.parametric_graph, manager.current_part
    tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
    if (not owner._direct_model_allowed() or graph is None or graph.latest_solid is not part
            or manager.active_component_occurrence is not None):
        return False
    tabs = getattr(owner, 'documents', None)
    document = getattr(tabs, 'current', None)
    revision = graph.to_data()

    def stable():
        return (owner.action_manager is manager and manager.parametric_graph is graph and manager.current_part is part
                and graph.to_data() == revision and manager.active_component_occurrence is None
                and getattr(owner, 'documents', None) is tabs and getattr(tabs, 'current', None) is document
                and not getattr(manager.plotter, '_closed', False))

    try:
        plan = SliderContactDrive(graph, identity)
    except (ValueError, RuntimeError) as error:
        owner.report_status(tr(str(error)))
        return False
    dialog = SliderContactDialog(owner, plan, stable, tr)
    try:
        if run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None:
            return False
        candidate = dialog.candidate
    finally:
        dialog.close_preview()
        dialog.deleteLater()
    if not stable() or not owner._direct_model_allowed():
        owner.report_status(tr('The assembly changed. Reopen Contact Drive.'))
        return False
    if candidate is not graph:
        manager.install_parametric_graph(candidate, preserve_camera=True)
        owner.report_status(tr('Slider position captured. Undo restores the previous position.'))
        return True
    return False
