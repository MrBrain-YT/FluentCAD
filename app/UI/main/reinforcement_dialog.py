"""Parametric Rib/Web controls with scoped stock and real native previews."""
from dataclasses import replace

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.operation_fields import compact_form, preview_checkbox
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.body_visibility import solid_body_reference,resolve_solid_body_reference
from UI.model.document_units import LENGTH_UNITS
from UI.model.feature_graph import Feature
from UI.model.parametric_sketch import ParametricSketch
from UI.model.reinforcement import REINFORCEMENT_OPTIONS
from UI.model.reinforcement_directional_limit import DIRECTIONAL_PRISM_STOP
from UI.model.reinforcement_round_limit import (ROUND_RIB_STOP,CONVEX_RIB_WEB_STOP,certified_round_stock,certified_convex_stock)
from UI.model.sketch_sweep import sweep_curves

_CHECKED = QtCore.Qt.CheckState.Checked
_ROLE = QtCore.Qt.ItemDataRole.UserRole


class ReinforcementDialog(QtWidgets.QDialog):
    def __init__(self, manager, kind, parent=None, *, editing=None, hidden_body_ids=(), translate=None):
        super().__init__(parent)
        self.manager, self.kind, self.editing = manager, kind, editing
        self.graph = manager.parametric_graph
        if self.graph is None or kind not in ('rib', 'web'):
            raise ValueError('Choose a parametric sketch before opening Rib or Web.')
        self.prefix = self.graph.before(editing.id) if editing else self.graph
        self.source_id = self.prefix.latest_solid_id
        self.source = self.prefix.latest_solid
        self.bodies = tuple(self.source.solids()) if self.source is not None else ()
        self.names = self.prefix.body_names.get(self.source_id, ())
        self.hidden = set(hidden_body_ids)
        self.feature = editing or Feature.create(kind.title(), kind, {}, self.source_id)
        self.result_shape = self.candidate = None
        self._closed = False
        self._curve_actor = self._result_actor = None
        actor = manager.plotter.actors.get('main_part')
        self.original_actor = actor
        self.original_visibility = actor.GetVisibility() if actor is not None else True
        tr = translate if callable(translate) else lambda text: text
        self.translate = tr
        self.setWindowTitle(tr(f'Edit {kind.title()}' if editing else kind.title()))
        self.setMinimumWidth(300)

        saved = self.feature.parameters
        opts = saved.get(REINFORCEMENT_OPTIONS, {})
        self._prefer_convex=CONVEX_RIB_WEB_STOP in opts
        if editing:
            preselected = [tuple(ref) for ref in saved.get('curves', ())]
        else:
            _, preselected = manager.selected_sketch_operation_inputs()
        values = self.prefix.values_for()
        layout = QtWidgets.QVBoxLayout(self)
        self.form = form = compact_form()
        layout.addLayout(form)

        self.sketch = QtWidgets.QComboBox()
        self._curves = {}
        for step in reversed(self.prefix.features):
            sketch = self.prefix.results.get(step.id)
            if not isinstance(sketch, ParametricSketch):
                continue
            curves = {key: edge for key, edge in sweep_curves({step.id: sketch}) if not edge.is_closed}
            if curves:
                self._curves[step.id] = curves
                self.sketch.addItem(step.name, step.id)
        self.sketch.setCurrentIndex(max(0, self.sketch.findData(preselected[0][0] if preselected else None)))
        form.addRow(tr('Sketch'), self.sketch)
        self.curve_list = QtWidgets.QTreeWidget()
        self.curve_list.setAccessibleName(tr('Open sketch curves'))
        self.curve_list.setHeaderLabels([tr('Open Curves'), tr('Length')])
        self.curve_list.setRootIsDecorated(False)
        self.curve_list.setUniformRowHeights(True)
        self.curve_list.setMaximumHeight(120)
        form.addRow(tr('Profiles'), self.curve_list)

        self.thickness_location = QtWidgets.QComboBox()
        for title, key in (('Symmetric', 'center'), ('Side 1', 'side_1'), ('Side 2', 'side_2')):
            self.thickness_location.addItem(tr(title), key)
        self.thickness_location.setCurrentIndex(max(0, self.thickness_location.findData(opts.get('wall', 'center'))))
        form.addRow(tr('Thickness Side'), self.thickness_location)

        self.fields = {}
        for key, title, initial, low, high, length in (
                ('thickness', 'Thickness', 1., 1e-5, 1e6, True),
                ('depth', 'Distance', 5., 1e-5, 1e6, True),
                ('angle', 'In-Plane Direction', 0., -360., 360., False),
                ('root_radius', 'Root Fillet Radius', 0., 0., 1e6, True)):
            if key == 'angle' and kind == 'web':
                continue
            field = ExpressionSpinBox(self)
            field.setAccessibleName(tr(title))
            field.setDecimals(5)
            field.setRange(low, high)
            field.setKeyboardTracking(False)
            field.load_parameter((opts if key == 'root_radius' else saved).get(key, initial), values)
            if length:
                field.set_length_unit(manager.document_units)
            else:
                field.setSuffix('°')
            self.fields[key] = field
            form.addRow(tr(title), field)

        self.extent = QtWidgets.QComboBox()
        self.extent.addItem(tr('Distance'), False)
        self.extent.addItem(tr('To Next'), True)
        self.extent.setCurrentIndex(int(bool(saved.get('to_next', False))))
        form.addRow(tr('Extent'), self.extent)
        self.round_stop = QtWidgets.QCheckBox(tr('Exact round target'))
        self.round_stop.setObjectName('reinforcementRoundStop')
        self.round_stop.setChecked(bool(opts.get(ROUND_RIB_STOP, not editing)))
        self.round_stop.setToolTip(tr('Stop at the first contact with a complete solid cylinder, sphere or capped frustum.'))
        form.addRow('', self.round_stop)
        self.convex_stop=QtWidgets.QCheckBox(tr('Exact convex target'))
        self.convex_stop.setObjectName('reinforcementConvexStop')
        self.convex_stop.setChecked(bool(opts.get(CONVEX_RIB_WEB_STOP,not editing)))
        self.convex_stop.setToolTip(tr('Stop at the first contact with a certified convex planar or round target.'))
        form.addRow('',self.convex_stop)
        self.directional_stop=QtWidgets.QCheckBox(tr('Exact directional target'))
        self.directional_stop.setObjectName('reinforcementDirectionalPrismStop')
        self.directional_stop.setChecked(bool(opts.get(DIRECTIONAL_PRISM_STOP,False)))
        self.directional_stop.setToolTip(tr('Support a uniform prism or turned stock only if each advancing ray meets one material interval.'))
        form.addRow('',self.directional_stop)
        self.flip = QtWidgets.QCheckBox(tr('Flip Direction'))
        self.flip.setChecked(bool(saved.get('flip', False)))
        form.addRow('', self.flip)
        self.operation = QtWidgets.QComboBox()
        self.operation.addItem(tr('Join'), 'join')
        self.operation.addItem(tr('New Body'), 'new_body')
        initial_operation = saved.get('operation', 'join' if self.bodies else 'new_body')
        self.operation.setCurrentIndex(max(0, self.operation.findData(initial_operation)))
        form.addRow(tr('Operation'), self.operation)
        self.targets = QtWidgets.QComboBox()
        self.targets.addItem(tr('Choose one body'), None)
        selected_index = manager.selected_body_index() if not editing and self.bodies else None
        for index in range(len(self.bodies)):
            name = self.names[index] if index < len(self.names) else None
            reference = solid_body_reference(self.bodies, self.names, index)
            if name in self.hidden and opts.get('target') != reference:
                continue
            self.targets.addItem(f'{tr("Body")} {index + 1}', reference)
            if (editing and opts.get('target') == reference or not editing
                    and (selected_index == index or len(self.bodies) == 1)):
                self.targets.setCurrentIndex(self.targets.count() - 1)
        form.addRow(tr('Target Body'), self.targets)
        self.show_result_preview=preview_checkbox(self,tr,self._toggle_result_preview)
        form.addRow(self.show_result_preview)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setProperty('role', 'error')
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.ok = self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.ok.setEnabled(False)
        layout.addWidget(self.buttons)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.finished.connect(self.cleanup)

        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(110)
        self.timer.timeout.connect(self.refresh)
        self.sketch.currentIndexChanged.connect(self.change_sketch)
        self.curve_list.itemChanged.connect(self.schedule)
        for choice in (self.thickness_location, self.extent, self.operation, self.targets):
            choice.currentIndexChanged.connect(self.schedule)
        self.flip.toggled.connect(self.schedule)
        self.round_stop.toggled.connect(self.schedule)
        self.convex_stop.toggled.connect(self.schedule)
        self.directional_stop.toggled.connect(self.schedule)
        for field in self.fields.values():
            field.valueChanged.connect(self.schedule)
            field.editingFinished.connect(self.schedule)
        self._refresh_curves(set(preselected))
        self.refresh()

    def _active_curves(self):
        return self._curves.get(self.sketch.currentData(), {})

    def _refresh_curves(self, selected):
        factor = LENGTH_UNITS[self.manager.document_units]
        with QtCore.QSignalBlocker(self.curve_list):
            self.curve_list.clear()
            for i, (key, edge) in enumerate(self._active_curves().items(), 1):
                item = QtWidgets.QTreeWidgetItem(self.curve_list, [
                    f'{i}: {edge.geom_type.name.title()}', f'{edge.length / factor:.4g} {self.manager.document_units}',
                ])
                item.setFlags(item.flags() | QtCore.Qt.ItemFlag.ItemIsUserCheckable)
                item.setData(0, _ROLE, key)
                item.setCheckState(0, _CHECKED if key in selected else QtCore.Qt.CheckState.Unchecked)

    def change_sketch(self):
        self._refresh_curves(set())
        self.schedule()

    def curve_keys(self):
        return [tuple(item.data(0, _ROLE)) for i in range(self.curve_list.topLevelItemCount())
                if (item := self.curve_list.topLevelItem(i)).checkState(0) == _CHECKED]

    def _stop_modes(self):
        target=self.targets.currentData()
        if target is None:
            return False,False
        try:
            body=self.bodies[resolve_solid_body_reference(target,self.bodies,self.names)]
        except (ValueError,IndexError):
            return False,False
        round_mode=self.kind=='rib' and not self._prefer_convex and certified_round_stock(body)
        convex_mode=not round_mode and certified_convex_stock(body)
        return round_mode,convex_mode

    def _sync_rows(self):
        join = self.operation.currentData() == 'join'
        next_face = self.extent.currentData()
        self.form.setRowVisible(self.targets, join or next_face)
        self.form.setRowVisible(self.fields['root_radius'], join)
        self.form.setRowVisible(self.fields['depth'], not next_face)
        round_mode,convex_mode=self._stop_modes() if next_face else (False,False)
        self.form.setRowVisible(self.round_stop,round_mode and not self.directional_stop.isChecked())
        self.form.setRowVisible(self.convex_stop,convex_mode and not self.directional_stop.isChecked())
        self.form.setRowVisible(self.directional_stop,bool(self.extent.currentData()))

    def schedule(self, *_):
        self._sync_rows()
        self.result_shape = self.candidate = None
        self.ok.setEnabled(False)
        self.timer.start()

    def parameters(self):
        keys = self.curve_keys()
        if not keys:
            raise ValueError('Select one or more open sketch curves.')
        operation, to_next = self.operation.currentData(), self.extent.currentData()

        def value(key):
            field = self.fields[key]
            expression = field.stored_expression()
            return expression if expression is not None else field.value()

        options = {'wall': self.thickness_location.currentData()}
        if operation == 'join' or to_next:
            if self.targets.currentData() is None:
                raise ValueError('Choose one target body for Join or To Next.')
            options['target'] = self.targets.currentData()
        if to_next:
            round_mode,convex_mode=self._stop_modes()
            if self.directional_stop.isChecked():
                options[DIRECTIONAL_PRISM_STOP]=True
            elif round_mode and self.round_stop.isChecked():
                options[ROUND_RIB_STOP]=True
            elif convex_mode and self.convex_stop.isChecked():
                options[CONVEX_RIB_WEB_STOP]=True
        if operation == 'join':
            options['root_radius'] = value('root_radius')
        args = {'curves': [list(key) for key in keys], 'thickness': value('thickness'),
                'operation': operation, 'to_next': to_next, 'flip': self.flip.isChecked(),
                REINFORCEMENT_OPTIONS: options}
        if not to_next:
            args['depth'] = value('depth')
        if self.kind == 'rib':
            args['angle'] = value('angle')
        return args

    def _toggle_result_preview(self):
        self.timer.stop()
        self.refresh()

    def _clear_previews(self):
        plotter = self.manager.plotter
        for actor in (self._curve_actor, self._result_actor):
            if actor is not None:
                plotter.remove_actor(actor, render=False)
        self._curve_actor = self._result_actor = None
        if self.original_actor is not None:
            self.original_actor.SetVisibility(self.original_visibility)

    def refresh(self):
        if self._closed:
            return
        self._sync_rows()
        self._clear_previews()
        self.result_shape = self.candidate = None
        plotter = self.manager.plotter
        if keys := self.curve_keys():
            edges = self._active_curves()
            curves = [pv.lines_from_points(np.asarray([tuple(edges[key].position_at(i / 48.)) for i in range(49)]))
                      for key in keys]
            self._curve_actor = plotter.add_mesh(pv.merge(curves, merge_points=False), name='reinforcement_curves',
                                                 color='#e8a747', line_width=4, pickable=False, reset_camera=False, render=False)
        try:
            feature = replace(self.feature, parameters=self.parameters(), input_id=self.source_id)
            candidate = (self.graph.replacing(feature) if self.editing is not None else
                         self.graph.inserting(len(self.graph.features), [feature]))
            if feature.id not in candidate.results:
                raise ValueError(candidate.blocked.get(feature.id, 'No valid reinforcement result.'))
            result = candidate.results[feature.id]
            if self.editing is None and feature.parameters['operation'] == 'new_body':
                visible = [piece for piece in result.solids() if not any(piece.is_same(body) for body in self.bodies)]
            else:
                names = candidate.body_names.get(feature.id, ())
                visible = [piece for piece, identity in zip(result.solids(), names, strict=True)
                           if identity not in self.hidden]
                if self.original_actor is not None and self.show_result_preview.isChecked():
                    self.original_actor.SetVisibility(False)
            if not visible:
                raise ValueError('No visible reinforcement result.')
            if self.show_result_preview.isChecked():
                mesh = b123d_to_pro_mesh(cad.Part(visible), .02, .12)
                self._result_actor = plotter.add_mesh(mesh, name='reinforcement_preview', color='#51b4de',
                                                      opacity=.78, pickable=False, reset_camera=False, render=False)
            self.candidate, self.result_shape = candidate, result
            self.message.clear()
        except (ValueError, RuntimeError) as exc:
            self.message.setText(str(exc))
            if self.original_actor is not None:
                self.original_actor.SetVisibility(self.original_visibility)
        self.ok.setEnabled(self.candidate is not None)
        if self.original_actor is None and self._result_actor is not None:
            plotter.reset_camera(render=False, bounds=self._result_actor.bounds)
        plotter.render()

    def accept(self):
        if self.timer.isActive():
            self.timer.stop()
            self.refresh()
        if self.candidate is not None and self.manager.parametric_graph is self.graph:
            super().accept()
        elif self.manager.parametric_graph is not self.graph:
            self.message.setText('The active model changed. Reopen this command.')

    def cleanup(self, *_):
        self._closed = True
        self.timer.stop()
        self._clear_previews()
        self.manager.plotter.render()
