"""Split Body with a selected solid, cutting plane and viewport preview."""
from dataclasses import replace

import build123d as cad
from PySide6 import QtCore, QtWidgets
import pyvista as pv

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.extrude_dialog import ExtrudeDialog
from UI.main.timeline_preview import TimelinePreview
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.body_visibility import resolve_solid_body_reference, solid_body_reference
from UI.model.geometry_references import make_reference
from UI.model.component_extrude_scope import _members
from UI.model.component_split_scope import (
    COMPONENT_SPLIT_SCOPE, component_split_arguments, install_component_split, owned_component_split_plane,
)
from UI.model.feature_graph import Feature

from UI.model.round_surface_support import ANALYTIC_SPLITTING_TYPES, ANALYTIC_SPLIT_TOOL, extend_round_split_tool
from UI.model.split_body import split_body, splitting_plane
from UI.model.split_body_surface import extended_cylinder_tool, split_body_with_surface, split_tool_geometry
from UI.model.hinged_split_tool import HINGED_SINGLE_TOOL, can_extend_hinged_sheet, extend_hinged_sheet
from UI.model.toroidal_surface_tools import TOROIDAL_SPLIT_TOOL, extend_toroidal_split_tool
from UI.model.transforms import body_index_for_face
from UI.model.generated_split_tool import (GENERATED_SPLIT_TOOL,generated_split_supported,extend_generated_split_tool,
    HOLED_SPLINE_SPLIT_TOOL, SPLINE_RANGE_SPLIT_TOOL, spline_range_split_supported, extend_spline_range_split_tool)


class SplitBodyDialog(ExtrudeDialog):
    kind = 'split_body'

    def __init__(self, manager, parent=None, *, editing=None, translate=None):
        QtWidgets.QDialog.__init__(self, parent)
        self.manager = manager
        self.editing = editing
        self.text = translate if callable(translate) else str
        self.graph = manager.parametric_graph
        self.revision = self.graph.to_data() if self.graph is not None else None
        self.current_part = manager.current_part
        self.candidate = None
        self.history_preview = None
        self.opening_occurrence = getattr(manager, 'active_component_occurrence', None)
        stored_scope = editing.parameters.get(COMPONENT_SPLIT_SCOPE) if editing is not None else None
        self.component_occurrence = (self.opening_occurrence if editing is None else
                                     stored_scope['occurrence'] if stored_scope is not None else None)
        if self.opening_occurrence is not None and self.opening_occurrence != self.component_occurrence:
            raise ValueError('Activate the original component or Root to edit this Split Body.')
        if editing is not None:
            if not self.can_edit(self.graph, editing):
                raise ValueError('Choose an active single-tool Split Body operation.')
            self.prefix = self.graph.before(editing.id)
            self.source_id = editing.input_id
            self.source = self.prefix.results[self.source_id]
        else:
            self.prefix = self.graph
            self.source = manager.current_part
            self.source_id = self.graph.latest_solid_id if self.graph is not None else None
        self.bodies = list(self.source.solids())
        self.body_names = self.prefix.body_names.get(self.source_id, ()) if self.prefix is not None else ()
        self.target = (resolve_solid_body_reference(editing.parameters['target'], self.bodies, self.body_names)
                       if editing is not None else 0 if len(self.bodies) == 1 else manager.selected_body_index())
        self.split_owner = None
        self.owned_indices = None
        if self.component_occurrence is not None:
            try:
                self.split_owner, members = _members(self.prefix, self.component_occurrence, self.body_names, self.source)
            except ValueError as exc:
                raise ValueError('Component Split Body requires unique bodies of an editable occurrence.') from exc
            self.owned_indices = frozenset(i for i, _ in members)
            if not self.owned_indices:
                raise ValueError('Component Split Body requires a body owned by this occurrence.')
            if self.target not in self.owned_indices:
                self.target = next(iter(self.owned_indices)) if len(self.owned_indices) == 1 and editing is None else None
        self.pick_mode = 'body' if self.target is None else None
        self.face_selection = self.preview_plane = self.preview_surface = None
        self.result_shape = self.handle = None
        self.setWindowTitle(self.text('Edit Split Body' if editing is not None else 'Split Body'))

        self.body_button = QtWidgets.QPushButton()
        self.body_button.clicked.connect(lambda: self.pick('body'))
        self.body_button.setEnabled(stored_scope is None)
        self.plane = QtWidgets.QComboBox()
        for label, normal in (('XY', (0, 0, 1)), ('XZ', (0, 1, 0)), ('YZ', (1, 0, 0))):
            self.plane.addItem(label, {'kind': 'plane', 'origin': [0, 0, 0], 'normal': list(normal)})
        if self.component_occurrence is not None:
            for step in self.prefix.features:
                scope = {'component': self.split_owner, 'occurrence': self.component_occurrence}
                if step.id in self.prefix.results and owned_component_split_plane(step, scope):
                    self.plane.addItem(step.name, {'kind': 'plane', 'feature_id': step.id})
        else:
            for label, selection in manager.extrusion_planes():
                if self.prefix is None or 'feature_id' not in selection or selection['feature_id'] in self.prefix.results:
                    self.plane.addItem(label, selection)
            if self.prefix is not None:
                for _, identity, name, _ in self.prefix.surface_body_steps():
                    self.plane.addItem(name, {'kind': 'surface', 'feature_id': identity})
            self.plane.addItem(self.text('Solid face'), 'face')
        self.extend = QtWidgets.QCheckBox(self.text('Extend Splitting Tool'))
        self.extend.setToolTip(self.text('Extend a planar, round or certified generated surface beyond its trimmed edges.'))
        self.face_button = QtWidgets.QPushButton()
        self.face_button.clicked.connect(lambda: self.pick('face'))
        self.offset = ExpressionSpinBox()
        self.offset.setObjectName('splitBodyOffset')
        self.offset.setDecimals(5)
        self.offset.setRange(-1.e6, 1.e6)
        self.offset.setKeyboardTracking(False)
        self.offset.load_parameter(editing.parameters.get('offset', 0.) if editing is not None else 0.,
                                   self.prefix.values_for() if self.prefix is not None else {})
        self.offset.set_length_unit(manager.document_units)
        if editing is not None:
            data = editing.parameters
            selection = data.get('surface_tool', data.get('plane'))
            if not isinstance(selection, dict):
                raise ValueError('The saved splitting tool is unavailable.')
            if selection.get('kind') == 'face':
                self.face_selection = selection
                self.plane.setCurrentIndex(self.plane.findData('face'))
                self.extend.setChecked(data.get('extend_tool', 'surface_tool' not in data))
            else:
                index = next((i for i in range(self.plane.count()) if self.plane.itemData(i) == selection), -1)
                if index < 0:
                    raise ValueError('The saved splitting tool is unavailable.')
                self.plane.setCurrentIndex(index)
                self.extend.setChecked(data.get('extend_tool', False))
        self.controls = {'offset': self.offset}
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        self.form = QtWidgets.QFormLayout()
        self.form.addRow(self.text('Body to split'), self.body_button)
        self.form.addRow(self.text('Splitting tool'), self.plane)
        self.form.addRow(self.text('Face'), self.face_button)
        self.form.addRow('', self.extend)
        self.form.addRow(self.text('Plane offset'), self.offset)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(self.form)
        layout.addWidget(self.message)
        layout.addWidget(self.buttons)
        self.finished.connect(self.clear_preview)
        self.plane.currentIndexChanged.connect(self._plane_changed)
        self.extend.toggled.connect(self.update_preview)
        self.offset.valueChanged.connect(self.request_preview)
        self.offset.editingFinished.connect(self.request_preview)
        if editing is not None:
            self.history_preview = TimelinePreview(manager)
            self.history_preview.show_solid(self.source_id, pickable=True)
        self.update_preview()

    @staticmethod
    def can_edit(graph, step):
        return (graph is not None and step.kind == 'split_body'
                and not {'split_planes', 'split_supports'} & step.parameters.keys()
                and step.id in graph.results and step.input_id in graph.body_names and 'target' in step.parameters)

    def is_current(self):
        return (self.manager.current_part is self.current_part and self.manager.parametric_graph is self.graph
                and getattr(self.manager, 'active_component_occurrence', None) == self.opening_occurrence
                and (self.graph is None or self.graph.to_data() == self.revision))

    def preview_body(self):
        if self.history_preview is not None:
            return self.history_preview.actor
        return super().preview_body()

    def _plane_changed(self, *args):
        is_face = self.plane.currentData() == 'face'
        self.pick_mode = 'face' if is_face and self.face_selection is None else None
        with QtCore.QSignalBlocker(self.extend):
            self.extend.setChecked(is_face)
        self.update_preview()

    def pick(self, mode):
        self.pick_mode = None if self.pick_mode == mode else mode
        self.update_preview()

    def pick_instruction(self):
        return 'Click the solid body to split.' if self.pick_mode == 'body' else 'Click a solid face.'

    def scene_click(self):
        if self.pick_mode is None:
            return
        actor = self.history_preview.actor if self.history_preview is not None else None
        face, _ = self.manager._get_face_under_mouse(actor) if actor is not None else self.manager._get_face_under_mouse()
        if face < 0:
            return
        if self.pick_mode == 'body':
            target = body_index_for_face(self.source, face)
            if target is None:
                return
            if self.owned_indices is not None and target not in self.owned_indices:
                self.message.setText(self.text('Choose a body owned by the active component.'))
                return
            self.target = target
        else:
            try:
                if self.source_id is None:
                    self.face_selection = {'kind': 'face', 'index': face}
                else:
                    reference = make_reference(self.source_id, self.source, 'face', face,
                                               self.body_names, body_frame=True)
                    self.face_selection = {'kind': 'face', 'reference': reference}
            except ValueError as exc:
                self.message.setText(self.text(str(exc)))
                return
        self.pick_mode = None
        self.update_preview()

    def plane_selection(self):
        return self.face_selection if self.plane.currentData() == 'face' else self.plane.currentData()

    def _surface(self, selection):
        return split_tool_geometry(selection, self.source, self.source_id, self.body_names,
                                   self.prefix.results if self.prefix is not None else {})

    def use_surface_tool(self, selection):
        if selection.get('kind') == 'surface':
            return True
        if selection.get('kind') != 'face':
            return False
        return not self.extend.isChecked() or self._surface(selection).geom_type != cad.GeomType.PLANE

    def build_shape(self):
        self.candidate = None
        if not self.is_current():
            raise ValueError('The source model changed. Reopen Split Body.')
        if self.target is None:
            raise ValueError('Select the solid body to split.')
        selection = self.plane_selection()
        if selection is None:
            raise ValueError('Select a plane or surface.')
        if self.component_occurrence is not None:
            return self._build_component_split(selection)
        if self.use_surface_tool(selection):
            tool = self._surface(selection)
            analytic = self._analytic_tool(tool)
            toroidal = self._toroidal_tool(tool)
            generated=self.extend.isChecked() and generated_split_supported(tool)
            spline_range = self.extend.isChecked() and spline_range_split_supported(tool)
            holed_spline = spline_range and bool(tool.inner_wires())
            hinged = self.extend.isChecked() and selection['kind'] == 'surface' and can_extend_hinged_sheet(tool)
            if hinged:
                self.preview_surface = extend_hinged_sheet(tool, self.bodies[self.target])
            elif spline_range:
                self.preview_surface = extend_spline_range_split_tool(tool, preserve_holes=holed_spline)
            elif generated:
                self.preview_surface=extend_generated_split_tool(tool,self.bodies[self.target])
            elif toroidal and self.extend.isChecked():
                self.preview_surface = extend_toroidal_split_tool(tool)
            elif analytic:
                self.preview_surface = extend_round_split_tool(tool, self.bodies[self.target])
            elif self.extend.isChecked() and isinstance(tool, cad.Face) and tool.geom_type == cad.GeomType.PLANE:
                self.preview_plane = cad.Plane(tool)
            elif self.extend.isChecked() and isinstance(tool, cad.Face) and tool.geom_type == cad.GeomType.CYLINDER:
                self.preview_surface = extended_cylinder_tool(tool, self.bodies[self.target])
            else:
                self.preview_surface = tool
            result = split_body_with_surface(self.source, self.target, tool, extend=self.extend.isChecked(),
                                             analytic_tool=analytic, toroidal_tool=toroidal, generated_tool=generated,
                                             spline_range_tool=spline_range and not holed_spline,
                                             holed_spline_tool=holed_spline, hinged_sheet_tool=hinged)
        else:
            self.preview_plane = splitting_plane(selection, self.offset.value(), self.source, self.source_id,
                                                 self.body_names, self.prefix.results if self.prefix is not None else None)
            result = split_body(self.source, self.target, self.preview_plane)
        if self.editing is not None:
            step = replace(self.editing, parameters=self.feature_parameters(self.body_names))
            self.candidate = self.graph if step == self.editing else self.graph.replacing(step)
        return result

    def _build_component_split(self, selection):
        if self.target not in self.owned_indices:
            raise ValueError('Choose a body owned by the active component.')
        if self.editing is not None and self.body_names[self.target] != self.editing.parameters['target']:
            raise ValueError('The reviewed Split Body target cannot be changed in place.')
        plane = splitting_plane(selection, self.offset.value(), self.source, self.source_id,
                                self.body_names, self.prefix.results)
        record = {'component': self.split_owner, 'occurrence': self.component_occurrence,
                  'body': self.body_names[self.target]}
        value = self.offset.stored_expression()
        normal = plane.z_dir if self.editing is None else self.editing.parameters['reviewed_normal']
        params = component_split_arguments(record, selection, self.offset.value() if value is None else value, normal)
        if self.editing is None:
            feature = Feature.create('Split Body', 'split_body', params, self.source_id)
            candidate = install_component_split(self.graph, feature, record)
        else:
            feature = replace(self.editing, parameters=params)
            candidate = self.graph if feature == self.editing else self.graph.replacing(feature)
        if feature.id not in candidate.results:
            raise ValueError('The reviewed component Split Body is blocked.')
        self.preview_plane = plane
        self.candidate = candidate
        return candidate.results[feature.id]

    def _analytic_tool(self, tool):
        return (self.extend.isChecked() and isinstance(tool, cad.Face)
                and tool.geom_type in (cad.GeomType.CONE, cad.GeomType.SPHERE))

    @staticmethod
    def _toroidal_tool(tool):
        return isinstance(tool, cad.Face) and tool.geom_type == cad.GeomType.TORUS

    def feature_parameters(self, names):
        target = solid_body_reference(self.bodies, names, self.target)
        selection = self.plane_selection()
        if self.use_surface_tool(selection):
            args = {'target': target, 'surface_tool': selection, 'extend_tool': self.extend.isChecked()}
            tool = self._surface(selection)
            if self._analytic_tool(tool):
                args[ANALYTIC_SPLIT_TOOL] = True
            elif self._toroidal_tool(tool):
                args[TOROIDAL_SPLIT_TOOL] = True
            elif self.extend.isChecked() and generated_split_supported(tool):
                args[GENERATED_SPLIT_TOOL]=True
            elif self.extend.isChecked() and spline_range_split_supported(tool):
                args[HOLED_SPLINE_SPLIT_TOOL if tool.inner_wires() else SPLINE_RANGE_SPLIT_TOOL] = True
            elif self.extend.isChecked() and selection['kind'] == 'surface' and can_extend_hinged_sheet(tool):
                args[HINGED_SINGLE_TOOL] = True
            return args
        value = self.offset.stored_expression()
        return {'target': target, 'plane': selection, 'offset': self.offset.value() if value is None else value}

    def update_preview(self, *args):
        self.body_button.setText('Select in scene' if self.target is None else f'Body {self.target + 1}')
        self.face_button.setText('Select in scene' if self.face_selection is None else 'Change selected face')
        selection = self.plane_selection()
        is_face = self.plane.currentData() == 'face'
        surface_kind = is_face or isinstance(selection, dict) and selection.get('kind') == 'surface'
        self.form.setRowVisible(self.face_button, is_face)
        self.form.setRowVisible(self.extend, surface_kind)
        face = None
        if surface_kind and selection is not None:
            try:
                face = self._surface(selection)
            except ValueError:
                pass
        extendable = isinstance(face, cad.Face) and (face.geom_type in (ANALYTIC_SPLITTING_TYPES | {cad.GeomType.TORUS}) or generated_split_supported(face) or spline_range_split_supported(face))
        hinged = surface_kind and not is_face and can_extend_hinged_sheet(face)
        extendable = extendable or hinged
        self.extend.setEnabled(extendable)
        self.extend.setToolTip(self.text(
            'Restore the finite outer spline range without closing any original openings.'
            if spline_range_split_supported(face) and face.inner_wires()
            else 'Extend both planar faces without moving their exact hinge.' if hinged
            else 'Extend the splitting surface on its original mathematical support.'))
        if face is not None and not extendable:
            with QtCore.QSignalBlocker(self.extend):
                self.extend.setChecked(False)
        self.form.setRowVisible(self.offset, not surface_kind
                                or is_face and self.extend.isChecked() and extendable and face.geom_type == cad.GeomType.PLANE)
        self.picking_geometry = self.pick_mode is not None
        self.preview_plane = self.preview_surface = None
        self.manager.plotter.remove_actor('split_plane', render=False)
        self._update_common_preview(discard_stale=True)
        if self.preview_plane is not None:
            body = self.bodies[self.target]
            local = self.preview_plane.to_local_coords(body.center())
            center = self.preview_plane.from_local_coords((local.X, local.Y, 0.))
            size = body.bounding_box().size.length * 1.15
            mesh = pv.Plane(center=tuple(center), direction=tuple(self.preview_plane.z_dir),
                            i_size=size, j_size=size, i_resolution=1, j_resolution=1)
            actor = self.manager.plotter.add_mesh(mesh, name='split_plane', color='#e2ab63', opacity=.26,
                                                  lighting=False, pickable=False, reset_camera=False, render=False)
            actor.UseBoundsOff()
        elif self.preview_surface is not None:
            actor = self.manager.plotter.add_mesh(b123d_to_pro_mesh(self.preview_surface, .025, .16), name='split_plane',
                                                 color='#e2ab63', opacity=.32, lighting=False, pickable=False,
                                                 reset_camera=False, render=False)
            actor.UseBoundsOff()
        self._finish_preview()

    def clear_preview(self, *args):
        self.manager.plotter.remove_actor('split_plane', render=False)
        super().clear_preview(*args)
        if self.history_preview is not None:
            self.history_preview.close()
