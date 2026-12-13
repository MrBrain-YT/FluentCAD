"""Body picking and reversible preview for the Combine command."""
from PySide6 import QtWidgets

from UI.main.extrude_dialog import ExtrudeDialog
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.body_visibility import resolve_solid_body_reference, solid_body_reference
from UI.model.combine_bodies import combine_bodies
from UI.model.feature_graph import FeatureGraph
from UI.model.transforms import body_index_for_face


class CombineDialog(ExtrudeDialog):
    kind = 'combine'

    def __init__(self, manager, parent=None, *, feature_id=None):
        QtWidgets.QDialog.__init__(self, parent)
        self.manager = manager
        self.graph = manager.parametric_graph
        self.feature_id = feature_id
        self.candidate = None
        self.input_actor = None
        self.input_names = ()
        params = self._read_feature() if feature_id is not None else None
        self.source = self.graph.results[self.input_id] if params is not None else manager.current_part
        self.bodies = list(self.source.solids())
        if params is None:
            self.target = manager.selected_body_index()
            self.tools = {body_index_for_face(self.source, face) for face in manager.selected_face_ids}
            self.tools.difference_update((None, self.target))
        else:
            self.target = self.resolve_pick(params['target'])
            self.tools = {self.resolve_pick(reference) for reference in params['tools']}
        self.pick_mode = 'target' if self.target is None else 'tools' if not self.tools else None
        self.result_shape = self.handle = None
        self.controls = {}
        self.highlights = []
        self.setWindowTitle('Edit Combine' if params is not None else 'Combine')

        self.target_button = QtWidgets.QPushButton()
        self.tools_button = QtWidgets.QPushButton()
        self.target_button.clicked.connect(lambda: self.pick('target'))
        self.tools_button.clicked.connect(lambda: self.pick('tools'))
        self.operation = QtWidgets.QComboBox()
        for label in ('Join', 'Cut', 'Intersect'):
            self.operation.addItem(label, label.lower())
        self.keep_tools = QtWidgets.QCheckBox('Keep tools')
        self.new_component = QtWidgets.QCheckBox('New Component')
        self.new_component.setVisible(params is None and self.graph is not None)
        self.component_name = QtWidgets.QLineEdit()
        self.component_name.setPlaceholderText('Combine Component')
        if params is not None:
            self.operation.setCurrentIndex(self.operation.findData(params['operation']))
            self.keep_tools.setChecked(params.get('keep_tools', False))
        self.operation.currentIndexChanged.connect(self.request_preview)
        self.keep_tools.toggled.connect(self.request_preview)
        self.new_component.toggled.connect(self.update_preview)
        self.component_name.textChanged.connect(self.request_preview)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        self.form = form = QtWidgets.QFormLayout()
        form.addRow('Target body', self.target_button)
        form.addRow('Tool bodies', self.tools_button)
        form.addRow('Operation', self.operation)
        form.addRow(self.keep_tools)
        form.addRow(self.new_component)
        form.addRow('Name', self.component_name)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.message)
        layout.addWidget(self.buttons)
        self.finished.connect(self.clear_preview)
        self.update_preview()

    def _read_feature(self):
        if self.graph is None:
            raise ValueError('Open a parametric model first.')
        feature = next((item for item in self.graph.features if item.id == self.feature_id), None)
        if feature is None or feature.kind != 'combine' or feature.id not in self.graph.results:
            raise ValueError('Choose an active Combine operation.')
        self.input_id = feature.input_id
        self.input_names = self.graph.body_names.get(self.input_id, ())
        return feature.parameters

    def resolve_pick(self, reference):
        return resolve_solid_body_reference(reference, self.bodies, self.input_names)

    def pick(self, mode):
        self.pick_mode = None if self.pick_mode == mode else mode
        self.update_preview()

    def pick_instruction(self):
        if self.pick_mode == 'target':
            return 'Click the body to modify.'
        return 'Click a tool body. Ctrl-click adds or removes more tools.'

    def scene_click(self):
        if self.pick_mode is None:
            return
        face, _ = self.manager._get_face_under_mouse(self.input_actor)
        index = body_index_for_face(self.source, face)
        if index is None:
            return
        if self.pick_mode == 'target':
            self.target = index
            self.tools.discard(index)
            self.pick_mode = None if self.tools else 'tools'
        elif index != self.target:
            self.tools.symmetric_difference_update((index,))
            if not self.manager.control_modifier_active():
                self.pick_mode = None
        self.update_preview()

    def build_shape(self):
        if self.target is None:
            raise ValueError('Select a target body.')
        if not self.tools:
            raise ValueError('Select one or more tool bodies.')
        if self.feature_id is not None:
            candidate = FeatureGraph.from_data(self.graph.to_data())
            candidate.edit(self.feature_id, parameters=self.feature_parameters(self.input_names))
            self.candidate = candidate
            return candidate.results[self.feature_id]
        if self.new_component.isChecked():
            from UI.model.combine_component import install_combined_component

            identities = self.graph.body_names.get(self.graph.latest_solid_id, ())
            self.candidate, feature = install_combined_component(
                self.graph, self.feature_parameters(identities), self.component_name.text())
            return self.candidate.results[feature.id]
        return combine_bodies(self.source, self.target, sorted(self.tools),
                              self.operation.currentData(), self.keep_tools.isChecked())

    def feature_parameters(self, names):
        target = solid_body_reference(self.bodies, names, self.target)
        tools = [solid_body_reference(self.bodies, names, index) for index in sorted(self.tools)]
        return dict(target=target, tools=tools, operation=self.operation.currentData(),
                    keep_tools=self.keep_tools.isChecked())

    def update_preview(self, *args):
        self.candidate = None
        self.form.setRowVisible(self.new_component, self.feature_id is None and self.graph is not None)
        self.form.setRowVisible(self.component_name, self.new_component.isChecked())
        self.target_button.setText('Select in scene' if self.target is None else f'Body {self.target + 1}')
        self.tools_button.setText(f'{len(self.tools)} selected' if self.tools else 'Select in scene')
        self.picking_geometry = self.pick_mode is not None
        self._clear_highlights()
        self._update_common_preview()
        if self.feature_id is not None:
            self._show_edit_input(self.result_shape is None)
        if self.picking_geometry:
            selected = [(index, '#38b6ab') for index in sorted(self.tools)]
            if self.target is not None:
                selected.append((self.target, '#63acff'))
            for index, color in selected:
                mesh = b123d_to_pro_mesh(self.bodies[index], .01, .1)
                self.highlights.append(self.manager._highlight_geometry(mesh, color, opacity=.55))
        self._finish_preview()

    def _show_edit_input(self, visible):
        plotter = self.manager.plotter
        if visible and self.input_actor is None:
            mesh = b123d_to_pro_mesh(self.source, .01, .1)
            self.input_actor = plotter.add_mesh(mesh, name='combine_input', color='#d1d8e2',
                                                reset_camera=False, render=False)
        if self.input_actor is not None:
            self.input_actor.SetVisibility(visible)
        original = plotter.actors.get('main_part')
        if original is not None:
            original.SetVisibility(False)
        self.manager.refresh_camera_clipping()

    def _clear_highlights(self):
        for actor in self.highlights:
            self.manager.highlight_renderer.RemoveActor(actor)
        self.highlights.clear()

    def clear_preview(self, *args):
        self._clear_highlights()
        if self.input_actor is not None:
            self.manager.plotter.remove_actor(self.input_actor, render=False)
            self.input_actor = None
        super().clear_preview(*args)
