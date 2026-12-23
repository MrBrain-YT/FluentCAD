"""Docked Solid Sweep with reviewed inputs, native previews and Timeline editing."""

from dataclasses import replace

import build123d as cad
from OCP.Standard import Standard_Failure
from PySide6 import QtCore, QtWidgets

from UI.main.operation_fields import clear_selection_button, preview_checkbox
from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.panel_inputs import run_viewport_tool
from UI.main.solid_preview_analysis_panel import SolidPreviewAnalysisPanel
from UI.main.solid_sweep_source_picker import SweepSourcePicker
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.feature_graph import Feature
from UI.model.solid_sweep_rotary_sector import ROTARY_SECTOR
from UI.model.solid_sweep_translation import TRANSLATION_MODE
from UI.model.solid_sweep_linear import (
    ALIGN_AXIS, BOOLEAN, LINEAR_SOLID_SWEEP, PERPENDICULAR_ENDS,
)


_PREVIEW = 'linear-solid-sweep-preview'


class SolidSweepDialog(QtWidgets.QDialog):
    def __init__(self, owner, graph, editing, translate):
        super().__init__(owner.window)
        self.owner = owner
        self.manager = owner.action_manager
        self.graph = graph
        self.editing = editing
        self.text = translate
        self.part = self.manager.current_part
        self.documents = getattr(owner, 'documents', None)
        self.document = getattr(self.documents, 'current', None)
        self.revision = graph.to_data()
        self.params = dict(editing.parameters) if editing else {}
        self.base_id = self.editing.input_id if self.editing else graph.latest_solid_id
        self.step = self.editing or Feature.create(translate('Solid Sweep'), LINEAR_SOLID_SWEEP, {}, self.base_id)
        self.candidate = None
        self.last_arguments = None
        self.last_preview_enabled = False
        self.original_actor = self.manager.plotter.actors.get('main_part')
        self.original_visible = self.original_actor.GetVisibility() if self.original_actor is not None else False
        self.setObjectName('linearSolidSweepDialog')
        self.setProperty('anchorUnderCube', True)
        self.setWindowTitle(translate('Solid Sweep'))
        self.form = form = QtWidgets.QFormLayout(self)

        self.source = SweepSourcePicker(owner, graph, self.base_id, editing, translate, changed=self._source_changed)
        self.body_field, self.clear_body = self._selection_row(
            'Tool Body', self.source.body, lambda: self.source.body.setCurrentIndex(0))
        self.path_field, self.clear_path = self._selection_row(
            'Path source', self.source.paths, lambda: self.source.paths.setCurrentIndex(0))
        self.curve_field, self.clear_curves = self._selection_row(
            'Path curves', self.source.curves, self.source.curves.clearSelection)
        self.fraction = ExpressionSpinBox()
        self.fraction.setObjectName('solidSweepFraction')
        self.fraction.setDecimals(6)
        self.fraction.setRange(.000001, 1.)
        self.fraction.setKeyboardTracking(False)
        self.fraction.load_parameter(self.params.get('fraction', 1.), graph.values_for(editing.id if editing else None))
        form.addRow(translate('Path fraction'), self.fraction)
        self.reverse = QtWidgets.QCheckBox(translate('Reverse path'))
        self.reverse.setChecked(self.params.get('reverse', False))
        form.addRow(self.reverse)

        self.direction = QtWidgets.QComboBox()
        self.direction.addItem(translate('Keep the initial orientation'), None)
        for axis in 'XYZ':
            self.direction.addItem(translate('Align local {axis} with path').format(axis=axis), axis)
        self.direction.addItem(translate('Rotate a coaxial sector along a circular arc'), ROTARY_SECTOR)
        orientation = ROTARY_SECTOR if self.params.get(ROTARY_SECTOR) else self.params.get(ALIGN_AXIS)
        self.direction.setCurrentIndex(max(0, self.direction.findData(orientation)))
        form.addRow(translate('Tool orientation'), self.direction)
        self.translation = QtWidgets.QComboBox()
        self.translation.setObjectName('solidSweepTranslation')
        self.translation.addItem(translate('Standard'), None)
        self.translation.addItem(translate('Nonconvex polyhedral tool'), 'polyhedral')
        self.translation.addItem(translate('Axial constant-section prism'), 'axial_prism')
        self.translation.addItem(translate('Transverse circle or ellipse prism'), 'transverse_round')
        self.translation.setCurrentIndex(max(0, self.translation.findData(self.params.get(TRANSLATION_MODE))))
        self.translation.setToolTip(translate('Polyhedral supports holes and concave planar walls. Axial prism keeps the complete planar cross-section. Transverse round tools can have circular or elliptical holes.'))
        form.addRow(translate('Translation mode'), self.translation)
        self.extent = QtWidgets.QComboBox()
        self.extent.addItem(translate('Full Extents'), False)
        self.extent.addItem(translate('Perpendicular to Path'), True)
        self.extent.setCurrentIndex(int(self.params.get(PERPENDICULAR_ENDS) is True))
        form.addRow(translate('Extent'), self.extent)

        self.operation = QtWidgets.QComboBox()
        for label, kind in (('New Body', None), ('Cut', 'cut'), ('Join', 'join'), ('Intersect', 'intersect')):
            self.operation.addItem(translate(label), kind)
        prior = self.params.get(BOOLEAN, {})
        self.operation.setCurrentIndex(max(0, self.operation.findData(prior.get('kind'))))
        form.addRow(translate('Operation'), self.operation)
        self.target = QtWidgets.QComboBox()
        self.target.setObjectName('solidSweepTarget')
        self.target_field, self.clear_target = self._selection_row(
            'Target Body', self.target, lambda: self.target.setCurrentIndex(0))
        self._refresh_targets(prior.get('target'))

        information = QtWidgets.QLabel(translate(
            'Choose a saved sketch or preselected model edges. Spheres can follow tangent arcs and lines.'))
        information.setWordWrap(True)
        form.addRow(information)
        self.note = QtWidgets.QLabel()
        self.note.setWordWrap(True)
        self.note.setTextFormat(QtCore.Qt.PlainText)
        form.addRow(self.note)
        self.show_preview = preview_checkbox(self, translate, self.update_preview)
        form.addRow(self.show_preview)
        self.analysis = SolidPreviewAnalysisPanel(self.manager, self, translate=translate)
        form.addRow(self.analysis)
        self.viewport_pick = lambda *_: self.analysis.pick_face()
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.rejected.connect(self.reject)
        self.buttons.accepted.connect(self._accept)
        form.addRow(self.buttons)
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(35)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.update_preview)
        self.finished.connect(self.timer.stop)
        self.fraction.valueChanged.connect(self.queue)
        self.reverse.toggled.connect(self.queue)
        self.direction.currentIndexChanged.connect(self._orientation_changed)
        for field in (self.translation, self.extent, self.operation, self.target):
            field.currentIndexChanged.connect(self.queue)

    def _selection_row(self, label, widget, reset):
        row = QtWidgets.QWidget(self)
        layout = QtWidgets.QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        widget.setAccessibleName(self.text(label))
        layout.addWidget(widget, 1)
        def clear():
            reset()
            self.update_preview()

        button = clear_selection_button(row, self.text, label, clear)
        button.setObjectName(widget.objectName() + 'Clear')
        button.setEnabled(False)
        layout.addWidget(button, 0, QtCore.Qt.AlignTop)
        self.form.addRow(self.text(label), row)
        return row, button

    def _update_selection_buttons(self):
        self.clear_body.setEnabled(self.source.body.currentData() is not None)
        self.clear_path.setEnabled(self.source.paths.currentData() is not None)
        self.clear_curves.setEnabled(bool(self.source.selected_keys()))
        self.clear_target.setEnabled(self.target.currentData() is not None)

    def is_current(self):
        manager = self.manager
        return (self.owner.action_manager is manager and manager.parametric_graph is self.graph
                and manager.current_part is self.part and manager.active_component_occurrence is None
                and getattr(self.documents, 'current', None) is self.document
                and self.graph.to_data() == self.revision)

    def _refresh_targets(self, previous=None):
        with QtCore.QSignalBlocker(self.target):
            self.target.clear()
            self.target.addItem(self.text('Select a stationary body'), None)
            for identity, label in self.source.body_labels.items():
                if identity != self.source.body.currentData():
                    self.target.addItem(label, identity)
            self.target.setCurrentIndex(max(0, self.target.findData(previous)))

    def _source_changed(self):
        self._refresh_targets(self.target.currentData())
        self.queue()

    def queue(self, *_):
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(False)
        self._update_selection_buttons()
        self.timer.start()

    def _uses_rotary_orientation(self):
        return not self.source.is_sphere() and self.direction.currentData() == ROTARY_SECTOR

    def _orientation_changed(self, *_):
        self.source.select_rotary(self._uses_rotary_orientation())
        self.queue()

    def _options(self):
        body = self.source.body.currentData()
        if body is None:
            raise ValueError('Select a tool body.')
        path = self.source.path()
        if path.ball != self.source.is_sphere() or path.rotary != self._uses_rotary_orientation():
            raise ValueError('The saved path and the selected tool shape no longer match.')
        args = {'body': body,
                'fraction': 1. if path.ring else self.fraction.stored_expression() or self.fraction.value(),
                'reverse': not path.ring and self.reverse.isChecked()}
        path.apply(args)
        if not (path.ball or path.rotary) and (axis := self.direction.currentData()):
            args[ALIGN_AXIS] = axis
        if not (path.ball or path.rotary) and (mode := self.translation.currentData()):
            args[TRANSLATION_MODE] = mode
        if not (path.ring or path.rotary) and self.extent.currentData():
            args[PERPENDICULAR_ENDS] = True
        if (operation := self.operation.currentData()) is not None:
            if (chosen := self.target.currentData()) is None:
                raise ValueError('Select a stationary body for the Solid Sweep operation.')
            args[BOOLEAN] = {'kind': operation, 'target': chosen}
        return args

    def _restore_display(self):
        if self.original_actor is not None and self.manager.plotter.actors.get('main_part') is self.original_actor:
            self.original_actor.SetVisibility(self.original_visible)

    def clear(self, *, render=True):
        self.analysis.clear()
        self._restore_display()
        plotter = self.manager.plotter
        plotter.remove_actor(_PREVIEW, render=False)
        if render:
            plotter.render()

    def update_preview(self):
        self.timer.stop()
        plotter = self.manager.plotter
        if not self.is_current():
            self.clear()
            self.note.setText(self.text('The source model changed. Reopen the Solid Sweep tool.'))
            self.candidate = None
            self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(False)
            return
        try:
            path = self.source.path()
        except (ValueError, RuntimeError, Standard_Failure):
            path = None
        self._update_selection_buttons()
        self.form.setRowVisible(self.curve_field, self.source.paths.currentData() in self.source.catalog)
        self.form.setRowVisible(self.target_field, self.operation.currentData() is not None)
        self.form.setRowVisible(self.direction, not self.source.is_sphere())
        rotary = self._uses_rotary_orientation()
        self.form.setRowVisible(self.translation, not self.source.is_sphere() and not rotary)
        for widget in (self.extent, self.reverse, self.fraction):
            self.form.setRowVisible(widget, not (path and path.ring) and not (rotary and widget is self.extent))
        show = self.show_preview.isChecked()
        self.form.setRowVisible(self.analysis, show)
        try:
            args = self._options()
            staged = self.candidate if args == self.last_arguments else None
            if staged is not None and show == self.last_preview_enabled:
                self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(True)
                return
            self.clear(render=False)
            self.candidate = None
            if staged is None:
                authored = replace(self.step, parameters=args)
                staged = (self.graph.replacing(authored) if self.editing
                          else self.graph.inserting(len(self.graph.features), [authored]))
                if authored.id not in staged.results or staged.blocked.keys() - self.graph.blocked.keys():
                    raise ValueError(staged.blocked.get(authored.id, 'Solid Sweep could not be rebuilt.'))
            if not self.is_current():
                raise ValueError('The source model changed. Reopen the Solid Sweep tool.')
            if show:
                self._draw_result(staged, self.step.id, args)
            self.candidate, self.last_arguments, self.last_preview_enabled = staged, args, show
            self.note.clear()
        except (ValueError, RuntimeError, Standard_Failure) as error:
            self.clear(render=False)
            self.note.setText(self.text(str(error)))
            self.candidate = None
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(self.candidate is not None)
        plotter.render()

    def _draw_result(self, staged, authored_id, args):
        # With subsequent operations, show their evaluated final state rather
        # than suggesting the intermediate sweep is the final part.
        plotter = self.manager.plotter
        aggregate = BOOLEAN in args or (self.editing is not None and staged.latest_solid_id != authored_id)
        shown = self._display_shape(staged, authored_id, aggregate)
        mesh = b123d_to_pro_mesh(shown)
        actor = plotter.add_mesh(mesh, name=_PREVIEW, color='#75c6ed', opacity=1. if aggregate else .48,
                                 pickable=False, reset_camera=False, render=False)
        actor.UseBoundsOff()
        self.analysis.bind(actor, mesh, shown)
        self.analysis.refresh(render=False)
        if aggregate and self.original_actor is not None and plotter.actors.get('main_part') is self.original_actor:
            self.original_actor.SetVisibility(False)

    def _display_shape(self, staged, authored_id, aggregate):
        if not aggregate:
            return staged.results[authored_id].solids()[-1]
        shapes = tuple(staged.latest_solid.solids())
        names = staged.body_names.get(staged.latest_solid_id, ())
        hidden = set(getattr(self.owner, 'hidden_extrude_body_ids', lambda: ())() or ())
        shown = [solid for identity, solid in zip(names, shapes, strict=True) if identity not in hidden]
        if not shown:
            raise ValueError('Show a resulting body before reviewing this Solid Sweep.')
        return cad.Compound(shown)

    def _accept(self):
        if self.fraction.hasAcceptableInput():
            self.fraction.interpretText()
            self.update_preview()
            if self.candidate is not None and self.is_current():
                self.accept()


def open_linear_solid_sweep(owner, *, editing=None):
    manager = owner.action_manager
    graph = manager.parametric_graph
    tr = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    if (not owner._direct_model_allowed() or graph is None or manager.active_component_occurrence is not None
            or graph.latest_solid is None or graph.latest_solid is not manager.current_part):
        owner.report_status(tr('Open a parametric solid model before using Solid Sweep.'))
        return False
    if editing is not None and (editing.kind != LINEAR_SOLID_SWEEP or editing.suppressed
                                or graph.feature_step(editing.id) != editing):
        return False
    try:
        dialog = SolidSweepDialog(owner, graph, editing, tr)
    except (ValueError, RuntimeError, Standard_Failure) as error:
        owner.report_status(tr(str(error)))
        return False
    try:
        dialog.update_preview()
        if (run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None
                or not dialog.is_current() or not owner._direct_model_allowed()
                or dialog.candidate.to_data() == dialog.revision):
            return False
        dialog.clear(render=False)
        return manager.install_parametric_graph(dialog.candidate, preserve_camera=True) is not False
    finally:
        dialog.clear()
        dialog.deleteLater()
