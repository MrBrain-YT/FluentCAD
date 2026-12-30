"""Transactional scene tool for an associative solid Pipe."""
from dataclasses import replace

import build123d as cad
from PySide6 import QtCore, QtWidgets

from UI.main.operation_fields import CheckedSelectionInput, clear_selection_button, preview_checkbox
from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.pipe_distance_handle import PipeDistanceHandle
from UI.main.timeline_preview import TimelinePreview
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.closed_spline_pipe_preview import closed_spline_pipe_preview
from UI.model.expressions import model_expression
from UI.model.feature_graph import Feature
from UI.model.component_extrude_scope import active_extrude_targets
from UI.model.component_pipe_scope import COMPONENT_PIPE_TARGET
from UI.model.pipe_component import install_new_pipe
from UI.model.sketch_pipe import (
    CYLINDER_SPLINE_RIM_PIPE, cylinder_spline_rim_pipe_candidates,
    EMBEDDED_PIPE_PATH, FIXED_SECTION_PIPE_AXIS, NATIVE_HYPERBOLA_PIPE_PATH, NATIVE_OPEN_CONIC_PIPE_KINDS, NATIVE_CLOSED_SPLINE_PIPE_PATH,
    NATIVE_PARABOLA_PIPE_PATH, PIPE_CURVE_TYPES, PIPE_KIND, is_embedded_pipe_path, native_open_conic_pipe_mode,
    native_open_conic_section_candidates, native_spline_pipe_mode, native_spline_pipe_marker,
    native_spline_section_candidates, pipe_input_edges,
    pipe_input_id, pipe_tangent_expansion, section_pipe_paths,
)
from UI.model.plane_along_path import path_plane_references
from UI.model.parametric_sketch import ParametricSketch
from UI.model.thin_tangent_chain import candidate_curves


def _spin(parent, *, value, variables, maximum=1000000., unit=None):
    spin = ExpressionSpinBox(parent)
    spin.setDecimals(5)
    spin.setRange(.00001, maximum)
    if unit is not None:
        spin.set_length_unit(unit)
    else:
        spin.setSuffix(' %')
    spin.load_parameter(value, variables)
    return spin


class PipeDialog(QtWidgets.QDialog):
    kind = PIPE_KIND

    def __init__(self, manager, parent=None, *, editing=None, hidden_body_ids=(), translate=None):
        super().__init__(parent)
        self.translate = translate or (lambda text: text)
        tr = self.translate
        self.setWindowTitle(tr('Edit Pipe' if editing else 'Pipe'))
        self.setProperty('anchorUnderCube', True)
        self.manager = manager
        self.graph = manager.parametric_graph
        self.revision = self.graph.to_data()
        self.editing = editing
        self.component_occurrence = manager.active_component_occurrence
        self.source = self.graph.before(editing.id) if editing else self.graph
        settings = editing.parameters if editing else {}
        self.base_id = settings.get('base_id') if editing else self.source.latest_solid_id
        self.saved_component_target=settings.get(COMPONENT_PIPE_TARGET)
        if editing and self.component_occurrence is not None and (
                self.saved_component_target is None or self.saved_component_target['occurrence']!=self.component_occurrence):
            raise ValueError('Activate Root or the original owner before editing this Pipe.')
        occurrence=self.saved_component_target['occurrence'] if self.saved_component_target else self.component_occurrence
        self.component_targets=active_extrude_targets(self.source,occurrence) if self.base_id and occurrence is not None else ()
        self.component_boolean=bool(self.saved_component_target or (editing is None and self.component_targets))
        self.curves = {}
        self.section_paths = {}
        self.native_splines = {}
        self.open_conics = {}
        self.cylinder_rims = {}
        for sketch_id, result in self.source.results.items():
            if not isinstance(result, ParametricSketch):
                continue
            try:
                curves = {(sketch_id, token): edge for token, edge in candidate_curves(result, spatial_sections=True, embedded_spatial=True).items()
                          if edge.geom_type in PIPE_CURVE_TYPES}
            except (ValueError, RuntimeError):
                continue
            if self.component_occurrence is None:
                native = native_spline_section_candidates(sketch_id, result)
                curves.update(native)
                self.native_splines.update({ref: native_spline_pipe_marker(edge) for ref, edge in native.items()})
                rims = cylinder_spline_rim_pipe_candidates(sketch_id, result)
                curves.update({ref: edge for ref, (edge, _) in rims.items()})
                self.cylinder_rims.update({ref: mode for ref, (_, mode) in rims.items()})
                for mode in NATIVE_OPEN_CONIC_PIPE_KINDS:
                    conics = native_open_conic_section_candidates(sketch_id, result, mode)
                    curves.update(conics)
                    self.open_conics.update(dict.fromkeys(conics, mode))
            if curves:
                self.curves[sketch_id] = curves
                self.section_paths[sketch_id] = section_pipe_paths(sketch_id, result, curves) + tuple((ref,) for ref in curves if ref in self.cylinder_rims)
        self.solid_path = settings.get('solid_path')
        edge_source = self.solid_path[0]['feature_id'] if self.solid_path else self.base_id
        self.edge_source = edge_source
        self.stock = self.source.results.get(edge_source)
        self.stock_edges = self._eligible_stock_edges(hidden_body_ids)
        if not self.curves and not self.stock_edges:
            raise ValueError('Create an open sketch path or select an open edge of a solid first.')
        _, preselected = manager.selected_sketch_operation_inputs()
        self.path = list(map(tuple, settings.get('path', ()))) if editing else [
            ref for ref in preselected if ref in self.curves.get(ref[0], {})]
        if self.path and len({ref[0] for ref in self.path}) > 1:
            self.path.clear()
        source_id = self.path[0][0] if self.path else None
        self.actors = {}
        self.preview = None
        self.candidate = self.result_shape = self.feature = None
        self._closed = False

        layout = QtWidgets.QVBoxLayout(self)
        self.form = form = QtWidgets.QFormLayout()
        layout.addLayout(form)
        self.path_mode = QtWidgets.QComboBox(self)
        self.path_mode.setObjectName('pipe-path-mode')
        if self.curves:
            self.path_mode.addItem(tr('Sketch'), 'sketch')
        if self.stock_edges:
            self.path_mode.addItem(tr('Solid edge'), 'solid')
        default_mode = 'solid' if self.solid_path or not self.curves else 'sketch'
        self.path_mode.setCurrentIndex(max(0, self.path_mode.findData(default_mode)))
        form.addRow(tr('Path type'), self.path_mode)
        self.sketch = QtWidgets.QComboBox(self)
        self.sketch.setObjectName('pipe-source-sketch')
        self.sketch.addItem(tr('Select a sketch'), None)
        for feature in self.source.features:
            if feature.id in self.curves:
                self.sketch.addItem(feature.name, feature.id)
        index = self.sketch.findData(source_id)
        self.sketch.setCurrentIndex(max(0, index))
        form.addRow(tr('Path sketch'), self.sketch)
        self.section_path = QtWidgets.QComboBox(self)
        self.section_path.setObjectName('pipe-intersection-curve')
        self.section_path.setToolTip(tr('Choose one complete intersection curve, including pieces at a seam.'))
        form.addRow(tr('Intersection curve'), self.section_path)
        self.path_controls = QtWidgets.QWidget(self)
        controls = QtWidgets.QHBoxLayout(self.path_controls)
        controls.setContentsMargins(0, 0, 0, 0)
        self.use_chain = QtWidgets.QPushButton(tr('Use whole sketch'), self.path_controls)
        self.expand_tangent = QtWidgets.QPushButton(tr('Extend tangents'), self.path_controls)
        self.clear_path = clear_selection_button(self.path_controls, tr, 'Path', self._clear_path)
        self.clear_path.setObjectName('pipe-clear-path')
        controls.addWidget(self.use_chain)
        controls.addWidget(self.expand_tangent)
        controls.addWidget(self.clear_path)
        form.addRow(tr('Path'), self.path_controls)
        self.reverse = QtWidgets.QCheckBox(tr('Reverse pipe direction'), self)
        self.reverse.setChecked(settings.get('reverse', False))
        form.addRow('', self.reverse)
        variables = self.source.values_for()
        unit = manager.document_units
        self.percent = _spin(self, value=settings.get('percent', 100.), variables=variables, maximum=100.)
        self.percent.setObjectName('pipe-percent')
        form.addRow(tr('Distance'), self.percent)
        self.section = QtWidgets.QComboBox(self)
        self.section.setObjectName('pipe-section')
        for label, key in [('Circular section', 'circular'), ('Square section', 'square'), ('Triangular section', 'triangular')]:
            self.section.addItem(tr(label), key)
        self.section.setCurrentIndex(max(0, self.section.findData(settings.get('section', 'circular'))))
        form.addRow(tr('Section'), self.section)
        self.size = _spin(self, value=settings.get('size', 10.), variables=variables, unit=unit)
        self.size.setObjectName('pipe-section-size')
        form.addRow(tr('Section size'), self.size)
        self.hollow = QtWidgets.QCheckBox(tr('Hollow'), self)
        self.hollow.setChecked('thickness' in settings)
        form.addRow('', self.hollow)
        self.thickness = _spin(self, value=settings.get('thickness', 1.), variables=variables, unit=unit)
        self.thickness.setObjectName('pipe-thickness')
        form.addRow(tr('Section thickness'), self.thickness)
        self.operation = QtWidgets.QComboBox(self)
        self.operation.setObjectName('pipe-operation')
        if self.saved_component_target is None:
            self.operation.addItem(tr('New Body'), 'new_body')
        if self.base_id and (self.component_occurrence is None or self.component_boolean):
            for label, key in [('Join', 'join'), ('Cut', 'cut'), ('Intersect', 'intersect')]:
                self.operation.addItem(tr(label), key)
        if editing is None and self.component_occurrence is None:
            self.operation.addItem(tr('New Component'), 'new_component')
        self.operation.setCurrentIndex(max(0, self.operation.findData(settings.get('operation', 'new_body'))))
        form.addRow(tr('Operation'), self.operation)
        self.component_target=QtWidgets.QComboBox(self)
        self.component_target.setObjectName('pipe-component-target')
        self.component_target.addItem(tr('Select a reviewed component body'),None)
        for index,record in self.component_targets:
            self.component_target.addItem(tr('Body {number}').format(number=index+1),record)
        if self.saved_component_target:
            self.component_target.setCurrentIndex(max(0,self.component_target.findData(self.saved_component_target)))
        elif len(self.component_targets)==1:
            self.component_target.setCurrentIndex(1)
        form.addRow(tr('Owned body'),self.component_target)
        self.component_name = QtWidgets.QLineEdit(self)
        self.component_name.setMaxLength(80)
        self.component_name.setPlaceholderText(tr('Pipe Component'))
        form.addRow(tr('Component name'), self.component_name)
        self.bodies = QtWidgets.QListWidget(self)
        self.bodies.setObjectName('pipe-affected-bodies')
        self.bodies.setMaximumHeight(110)
        self.bodies.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.NoSelection)
        ids = tuple(self.source.body_names.get(self.base_id, ()))
        saved = settings.get('body_ids', [])
        for i, body_id in enumerate(ids):
            if not body_id or ids.count(body_id) != 1 or (body_id in hidden_body_ids and body_id not in saved):
                continue
            item = QtWidgets.QListWidgetItem(f'Body {i + 1}', self.bodies)
            item.setData(QtCore.Qt.ItemDataRole.UserRole, body_id)
            item.setCheckState(QtCore.Qt.CheckState.Checked if body_id in saved else QtCore.Qt.CheckState.Unchecked)
        self.body_input = CheckedSelectionInput(self, tr, 'Affected bodies', self.bodies, self._schedule)
        form.addRow(tr('Affected bodies'), self.body_input)
        self.message = QtWidgets.QLabel(self)
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.show_preview = preview_checkbox(self, tr, self._toggle_preview)
        layout.addWidget(self.show_preview)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok | QtWidgets.QDialogButtonBox.StandardButton.Cancel, self)
        self.ok = buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.refresh)
        self.history_view = TimelinePreview(manager)
        try:
            self.history_view.show_solid(self.base_id)
        except Exception:
            self.history_view.close()
            raise
        self.finished.connect(self._cleanup)
        self.distance_handle = PipeDistanceHandle(
            self.manager.plotter, self.percent, self._start_distance_drag,
            self.manager.plotter.render, self.refresh)
        self.percent.setToolTip(tr('Enter a percentage or drag the gold endpoint on the path.'))

        self.path_mode.currentIndexChanged.connect(self._change_source)
        self.sketch.currentIndexChanged.connect(self._change_sketch)
        self.section_path.currentIndexChanged.connect(self._select_section_path)
        self.use_chain.clicked.connect(self._whole_sketch)
        self.expand_tangent.clicked.connect(self._extend_tangent)
        for control in (self.size, self.thickness, self.percent):
            control.valueChanged.connect(self._schedule)
            control.lineEdit().textEdited.connect(self._schedule)
            control.editingFinished.connect(self._schedule)
        for control in (self.reverse, self.hollow):
            control.toggled.connect(self._schedule)
        self.section.currentIndexChanged.connect(self._schedule)
        self.operation.currentIndexChanged.connect(self._schedule)
        self.component_target.currentIndexChanged.connect(self._schedule)
        self.component_name.textEdited.connect(self._schedule)
        self.bodies.itemChanged.connect(self._schedule)
        self._update_section_paths()
        self._redraw_path()
        self.refresh()

    def _eligible_stock_edges(self, hidden_body_ids):
        if self.stock is None or not hasattr(self.stock, 'solids'):
            return {}
        bodies = list(self.stock.solids())
        names = self.source.body_names.get(self.edge_source, ())
        # Build cheap topology keys first so the dialog doesn't make a durable
        # edge reference for hundreds of edges that have never been selected.
        stock_edges = list(self.stock.edges())
        if len(stock_edges) > 1024 or len(bodies) != len(names):
            return {}
        saved_body = self.solid_path[0].get('body_id') if self.solid_path else None
        visible = {hash(edge.wrapped) for index, body in enumerate(bodies)
                   if names[index] is not None and names.count(names[index]) == 1
                   and (names[index] not in hidden_body_ids or names[index] == saved_body) for edge in body.edges()}
        return {index: edge for index, edge in enumerate(stock_edges)
                if edge.geom_type in PIPE_CURVE_TYPES and not edge.is_closed
                and hash(edge.wrapped) in visible}

    def _using_solid_edge(self):
        return self.path_mode.currentData() == 'solid'

    def _change_source(self):
        self._redraw_path()
        self._schedule()

    def _redraw_path(self):
        for actor in self.actors:
            self.manager.plotter.remove_actor(actor, render=False)
        self.actors.clear()
        sketch_id = self.sketch.currentData()
        using_solid = self._using_solid_edge()
        self.form.setRowVisible(self.sketch, not using_solid)
        self.form.setRowVisible(self.section_path, not using_solid and self.section_path.count() > 1)
        with QtCore.QSignalBlocker(self.section_path):
            path = set(self.path)
            index = next((i for i in range(1, self.section_path.count())
                          if path == set(map(tuple, self.section_path.itemData(i)))), 0)
            self.section_path.setCurrentIndex(index)
        self.use_chain.setVisible(not using_solid)
        self.expand_tangent.setVisible(not using_solid)
        if using_solid:
            selected = None
            if self.solid_path:
                try:
                    from UI.model.geometry_references import resolve_reference
                    selected = resolve_reference(self.solid_path[0], self.stock, self.edge_source,
                                                 body_names=self.source.body_names.get(self.edge_source))
                except (ValueError, RuntimeError):
                    pass
            for index, edge in self.stock_edges.items():
                actor = self.manager.draw_sketch_edge(edge, '#ffb03b' if index == selected else '#258399', 3)
                self.actors[actor] = index
        else:
            for ref, edge in self.curves.get(sketch_id, {}).items():
                actor = self.manager.draw_sketch_edge(edge, '#ffb03b' if ref in self.path else '#258399', 3)
                self.actors[actor] = ref
            self.use_chain.setEnabled(any(not self._single_curve_only(ref) for ref in self.curves.get(sketch_id, ())))
            self.expand_tangent.setEnabled(bool(self.path) and not any(self._single_curve_only(ref) for ref in self.path))
        self.clear_path.setEnabled(bool(self.solid_path if using_solid else self.path))
        self.manager.plotter.reset_camera_clipping_range()

    def _single_curve_only(self, ref):
        return ref in self.native_splines or ref in self.open_conics or ref in self.cylinder_rims

    def _update_section_paths(self):
        sketch_id = self.sketch.currentData()
        with QtCore.QSignalBlocker(self.section_path):
            self.section_path.clear()
            paths = self.section_paths.get(sketch_id, ())
            includes_rim = any(ref in self.cylinder_rims for path in paths for ref in path)
            prompt = 'Select a linked path' if includes_rim else 'Select an intersection curve'
            self.section_path.addItem(self.translate(prompt), None)
            for i, path in enumerate(paths, 1):
                edges = [self.curves[sketch_id][ref] for ref in path]
                closed = (edges[-1].position_at(1.) - edges[0].position_at(0.)).length <= 2.e-6
                if len(path) == 1 and path[0] in self.cylinder_rims:
                    label = self.translate('Open cylindrical rim')
                elif len(path) == 1 and path[0] in self.open_conics:
                    label = self.translate('Open hyperbolic branch' if self.open_conics[path[0]] == NATIVE_HYPERBOLA_PIPE_PATH
                                           else 'Open parabolic branch')
                elif len(path) == 1 and path[0] in self.native_splines:
                    label = self.translate('Closed B-spline branch' if self.native_splines[path[0]] == NATIVE_CLOSED_SPLINE_PIPE_PATH
                                           else 'Open Bézier branch' if edges[0].geom_type == cad.GeomType.BEZIER
                                           else 'Open B-spline branch')
                else:
                    label = self.translate('Closed curve') if closed else self.translate('Open curve')
                display = self.translate('Curve {index}: {type}').format(index=i, type=label)
                self.section_path.addItem(display, [list(ref) for ref in path])

    def _select_section_path(self, index):
        self.path = list(map(tuple, self.section_path.itemData(index) or ()))
        self._redraw_path()
        self._schedule()

    def _change_sketch(self):
        self.path.clear()
        self._update_section_paths()
        self._redraw_path()
        self._schedule()

    def _whole_sketch(self):
        sketch_id = self.sketch.currentData()
        self.path = [ref for ref in self.curves.get(sketch_id, ()) if not self._single_curve_only(ref)]
        self._redraw_path()
        self._schedule()

    def _extend_tangent(self):
        try:
            expanded = pipe_tangent_expansion([list(ref) for ref in self.path],self.source.results,
                                              embedded_spatial=is_embedded_pipe_path(self.path))
        except (ValueError, RuntimeError) as exc:
            self.timer.stop()
            self.refresh()
            self.message.setText(self.translate(str(exc)))
            return
        self.path = list(map(tuple, expanded))
        self._redraw_path()
        self._schedule()

    def _clear_path(self):
        if self._using_solid_edge():
            self.solid_path = None
        else:
            self.path.clear()
        self._redraw_path()
        self._schedule()

    def scene_click(self):
        picker = self.manager._pick_actor(self.actors, tolerance=.006)
        if picker is None or (ref := self.actors.get(picker.GetActor())) is None:
            return
        if self._using_solid_edge():
            try:
                refs = path_plane_references(self.stock, self.edge_source,
                                             self.source.body_names[self.edge_source], ref, extended=True)
            except (ValueError, RuntimeError) as exc:
                self.message.setText(self.translate(str(exc)))
                return
            self.solid_path = None if refs == self.solid_path else refs
        elif ref in self.path:
            self.path.remove(ref)
        else:
            self.path.append(ref)
        self._redraw_path()
        self._schedule()

    def _clear_preview(self):
        if self.preview is not None:
            self.manager.plotter.remove_actor(self.preview, render=False)
            self.preview = None
        if self.history_view.actor is not None:
            self.history_view.actor.SetVisibility(True)
        self.candidate = self.result_shape = self.feature = None
        self.ok.setEnabled(False)

    def _start_distance_drag(self):
        self.timer.stop()
        self._clear_preview()
        self.message.setText(self.translate('Drag along the path. Release to update the solid preview.'))

    def cancel_geometry_pick(self):
        return self.distance_handle.cancel()

    def _schedule(self):
        if self._closed:
            return
        self._clear_preview()
        self.distance_handle.hide()
        self.manager.plotter.render()
        self.timer.start(140)

    @staticmethod
    def _value(field):
        expression = field._expression(field.lineEdit().text())
        if not field.hasAcceptableInput():
            raise ValueError('Enter a valid distance and section size.')
        if field.stored_expression() == expression:
            return expression
        return expression if model_expression(expression) else field._evaluate(expression)

    def _model_operation(self):
        chosen = self.operation.currentData()
        return 'new_body' if chosen == 'new_component' else chosen

    def _params(self):
        params = dict(section=self.section.currentData(),
                      size=self._value(self.size), percent=self._value(self.percent),
                      reverse=self.reverse.isChecked(), operation=self._model_operation())
        if self._using_solid_edge():
            params['solid_path'] = self.solid_path
        else:
            params['path'] = [list(ref) for ref in self.path]
            if is_embedded_pipe_path(self.path):
                params[EMBEDDED_PIPE_PATH] = True
            rim_modes = [self.cylinder_rims[ref] for ref in self.path if ref in self.cylinder_rims]
            if rim_modes:
                if len(self.path) != 1 or self.operation.currentData() != 'new_body' or params['section'] != 'circular':
                    raise ValueError('A cylindrical rim Pipe needs Circular and New Body with one live exact rim.')
                params[CYLINDER_SPLINE_RIM_PIPE] = rim_modes[0]
            conics = [self.open_conics[ref] for ref in self.path if ref in self.open_conics]
            if conics:
                mode = conics[0]
                if len(self.path) != 1 or self.operation.currentData() != 'new_body' or params['section'] != 'circular':
                    raise ValueError('A hyperbolic Pipe needs one complete live hyperbola, Circular and New Body.'
                                     if mode == NATIVE_HYPERBOLA_PIPE_PATH else
                                     'A parabolic Pipe needs one complete live parabola, Circular and New Body.')
                params[mode] = True
            if any(ref in self.native_splines for ref in self.path):
                if len(self.path) != 1:
                    raise ValueError('Choose a single complete spline intersection branch.')
                if self.operation.currentData() != 'new_body':
                    raise ValueError('A spline intersection Pipe needs Circular and New Body with one native curve kind.')
                params[self.native_splines[self.path[0]]] = True
            if (self.editing is not None and FIXED_SECTION_PIPE_AXIS in self.editing.parameters
                    and params['path'] == self.editing.parameters['path']
                    and params['section'] == 'circular' and params['operation'] == 'new_body'):
                params[FIXED_SECTION_PIPE_AXIS] = self.editing.parameters[FIXED_SECTION_PIPE_AXIS]
        if self.base_id:
            params['base_id'] = self.base_id
        if self.hollow.isChecked():
            params['thickness'] = self._value(self.thickness)
        if params['operation'] != 'new_body':
            if self.component_boolean:
                record=self.component_target.currentData()
                if not record:
                    raise ValueError('Select a reviewed component body')
                params[COMPONENT_PIPE_TARGET]=record
            else:
                params['body_ids'] = [
                    self.bodies.item(i).data(QtCore.Qt.ItemDataRole.UserRole) for i in range(self.bodies.count())
                    if self.bodies.item(i).checkState() == QtCore.Qt.CheckState.Checked]
                if not params['body_ids']:
                    raise ValueError('Select affected bodies.')
        return params

    def _station_plane(self, params, edges, source_id):
        if NATIVE_CLOSED_SPLINE_PIPE_PATH in params:
            return None  # The complete native loop is indivisible in this mode.
        if 'path' in params:
            source = self.source.results[source_id]
            names = {'derived:' + name for name in source.reference_section_curves}
            if (CYLINDER_SPLINE_RIM_PIPE not in params and not is_embedded_pipe_path(params['path'])
                    and not any(token in names for _, token in params['path'])):
                return source.plane
        edge = edges[0]
        tangent = edge.tangent_at(0).normalized()
        if (mode := native_open_conic_pipe_mode(params)) is not None:
            adaptor = edge.geom_adaptor()
            conic = adaptor.Parabola() if mode == NATIVE_PARABOLA_PIPE_PATH else adaptor.Hyperbola()
            normal = cad.Vector(conic.Axis().Direction().Coord())
        elif native_spline_pipe_mode(params) is not None:
            from OCP.BRepBuilderAPI import BRepBuilderAPI_FindPlane

            finder = BRepBuilderAPI_FindPlane(edge.wrapped, 1.e-7)
            if not finder.Found():
                return None
            normal = cad.Vector(finder.Plane().Axis().Direction())
        elif edge.geom_type in (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE):
            normal = tangent.cross(edge.position_at(.5) - edge.position_at(0)).normalized()
        else:
            camera = cad.Vector(self.manager.plotter.renderer.GetActiveCamera().GetDirectionOfProjection())
            normal = camera - tangent * camera.dot(tangent)
            if normal.length < 1.e-6:
                normal = tangent.cross(min((cad.Vector(1, 0, 0), cad.Vector(0, 1, 0), cad.Vector(0, 0, 1)),
                                           key=lambda v: abs(v.dot(tangent))))
        plane = cad.Plane(edge.position_at(0), x_dir=tangent, z_dir=normal.normalized())
        for segment in edges:
            bounds = plane.to_local_coords(segment).bounding_box(optimal=True)
            if max(abs(bounds.min.Z), abs(bounds.max.Z)) > 2.e-6:
                return None
        return plane

    def _toggle_preview(self):
        if self.distance_handle.cancel():
            return  # The handle restores its pre-drag value and refreshes.
        self.refresh()

    def refresh(self):
        if self._closed:
            return
        self.timer.stop()
        self._clear_preview()
        self.distance_handle.hide()
        self.form.setRowVisible(self.thickness, self.hollow.isChecked())
        self.form.setRowVisible(self.body_input,self._model_operation()!='new_body' and not self.component_boolean)
        self.form.setRowVisible(self.component_target,self._model_operation()!='new_body' and self.component_boolean)
        creating_component = self.operation.currentData() == 'new_component'
        self.form.setRowVisible(self.component_name, creating_component)
        if self._using_solid_edge() and not self.solid_path:
            self.message.setText(self.translate('Click one open straight, circular or elliptical edge of the solid.'))
        elif not self._using_solid_edge() and not self.path:
            self.message.setText(self.translate('Choose a sketch and select its connected segments, or use the whole sketch.'))
        else:
            try:
                params = self._params()
                source_id = pipe_input_id(params)
                edges = pipe_input_edges(params, self.source.results, self.source.body_names)
                plane = self._station_plane(params, edges, source_id)
                self.percent.setToolTip(self.translate('This closed spline requires 100% path length.'
                                                       if NATIVE_CLOSED_SPLINE_PIPE_PATH in params else
                                                       'Enter a percentage or drag the gold endpoint on the path.'
                                                       if plane else 'Enter a percentage for this spatial path.'))
                if plane is not None:
                    self.distance_handle.show(edges, plane)
                feature = (replace(self.editing, input_id=source_id, parameters=params) if self.editing
                           else Feature.create('Pipe', PIPE_KIND, params, source_id))
                if self.editing is not None:
                    candidate = self.graph if feature == self.editing else self.graph.replacing(feature)
                elif params['operation'] == 'new_body':
                    candidate = install_new_pipe(
                        self.graph, feature, occurrence=self.component_occurrence,
                        create_name=self.component_name.text() if creating_component else None)
                else:
                    candidate = self.graph.inserting(len(self.graph.features), [feature])
                if feature.id in candidate.blocked:
                    raise ValueError(candidate.blocked[feature.id])
                shape = candidate.results[feature.id]
                new_body = params['operation'] == 'new_body'
                if self.show_preview.isChecked():
                    preview = list(shape.solids())[-1] if new_body else shape
                    # Evaluate the complete native sweep chart for the nonpickable
                    # preview, with bounded refinement and OCC fallback. Keep the
                    # actual candidate solid and ordinary committed mesh unchanged.
                    if NATIVE_CLOSED_SPLINE_PIPE_PATH in params:
                        preview_mesh=closed_spline_pipe_preview(preview)
                    else:
                        preview_mesh=b123d_to_pro_mesh(preview)
                    self.preview = self.manager.plotter.add_mesh(
                        preview_mesh, color='#1ca989', opacity=.44, pickable=False,
                        reset_camera=False, render=False, show_edges=True)
                    if self.history_view.actor is not None and not new_body:
                        self.history_view.actor.SetVisibility(False)
                self.candidate, self.result_shape, self.feature = candidate, shape, feature
                self.ok.setEnabled(True)
                self.message.setText(self.translate('{count} path segment(s). Click OK to apply the pipe.').format(count=len(edges)))
            except (ValueError, RuntimeError) as exc:
                report = str(exc)
                name = self.editing.name if self.editing else 'Pipe'
                prefix = name + ': '
                if report.startswith(prefix):
                    label = self.translate('Pipe') if name == 'Pipe' else name
                    report = label + ': ' + self.translate(report[len(prefix):])
                else:
                    report = self.translate(report)
                self.message.setText(report)
        self.manager.plotter.reset_camera_clipping_range()
        self.manager.plotter.render()

    def accept(self):
        if (self.manager.parametric_graph is not self.graph or self.graph.to_data() != self.revision
                or self.manager.active_component_occurrence != self.component_occurrence):
            self.timer.stop()
            self.distance_handle.hide()
            self._clear_preview()
            self.message.setText(self.translate('The modeling context changed while editing the pipe.'))
            self.manager.plotter.render()
            return
        if self.timer.isActive():
            self.timer.stop()
            self.refresh()
        if self.candidate is not None:
            super().accept()

    def _cleanup(self, _result):
        if self._closed:
            return
        self._closed = True
        self.timer.stop()
        self.distance_handle.dispose()
        plotter = self.manager.plotter
        if self.preview is not None:
            plotter.remove_actor(self.preview, render=False)
            self.preview = None
        for actor in self.actors:
            plotter.remove_actor(actor, render=False)
        self.actors.clear()
        self.history_view.close()
