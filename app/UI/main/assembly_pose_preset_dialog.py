"""Review captured assembly position presets in the operation panel."""

from PySide6 import QtCore, QtWidgets

from UI.main.assembly_animation import AssemblyDisplayPreview
from UI.main.move_display_preview import display_location_matrix
from UI.main.panel_inputs import run_viewport_tool
from UI.model.assembly_pose_preset import (
    MAX_PRESET_NAME, POSE_PRESET_KIND, normalize_preset_name, review_assembly_pose, save_assembly_pose,
)
from UI.model.document_units import LENGTH_UNITS


class AssemblyPosePresetDialog(QtWidgets.QDialog):
    def __init__(self, owner, graph, *, selected=None, current=lambda: True, translate=lambda text: text):
        super().__init__(owner.window)
        self.setObjectName('assemblyPosePresets')
        self.setProperty('anchorUnderCube', True)
        self.setWindowTitle(translate('Assembly Position Presets'))
        self.manager, self.graph = owner.action_manager, graph
        self.translate, self.current = translate, current
        self.candidate = None
        self.action = None
        self.preview = None
        self.pending = None
        self.selection_owned = False
        self.units = self.manager.document_units
        self.factor = LENGTH_UNITS[self.units]
        layout = QtWidgets.QVBoxLayout(self)
        note = QtWidgets.QLabel(translate('Save the current joint positions by name, or preview a saved position before applying it.'))
        note.setWordWrap(True)
        note.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(note)
        form = QtWidgets.QFormLayout()
        self.presets = QtWidgets.QComboBox(self)
        self.presets.setObjectName('assemblyPresetSelect')
        self.presets.addItem(translate('Choose a saved position…'), None)
        for step in graph.steps_of_kind(POSE_PRESET_KIND):
            self.presets.addItem(step.name, step.id)
        index = self.presets.findData(selected) if selected is not None else -1
        self.presets.setCurrentIndex(max(0, index))
        form.addRow(translate('Saved position'), self.presets)
        self.name = QtWidgets.QLineEdit(self)
        self.name.setObjectName('assemblyPresetName')
        self.name.setMaxLength(MAX_PRESET_NAME)
        form.addRow(translate('New preset name'), self.name)
        layout.addLayout(form)
        self.summary = QtWidgets.QLabel(self)
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.summary)
        self.status = QtWidgets.QLabel(self)
        self.status.setWordWrap(True)
        self.status.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.status)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel, self)
        self.preview_button = buttons.addButton(translate('Preview Position'), QtWidgets.QDialogButtonBox.ActionRole)
        self.preview_button.setObjectName('assemblyPresetPreview')
        self.apply_button = buttons.addButton(translate('Apply Position Preset'), QtWidgets.QDialogButtonBox.ActionRole)
        self.apply_button.setObjectName('assemblyPresetApply')
        self.save_button = buttons.addButton(translate('Save Current Position'), QtWidgets.QDialogButtonBox.ActionRole)
        self.save_button.setObjectName('assemblyPresetSave')
        for action in (self.preview_button, self.apply_button, self.save_button):
            action.setAutoDefault(False)
        buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
        self.preview_button.clicked.connect(self.preview_preset)
        self.apply_button.clicked.connect(self.apply_preset)
        self.save_button.clicked.connect(self.save_preset)
        buttons.rejected.connect(self.reject)
        self.presets.currentIndexChanged.connect(self.clear)
        self.name.textChanged.connect(self.update_buttons)
        layout.addWidget(buttons)
        self.update_buttons()

    def update_buttons(self, *_):
        self.preview_button.setEnabled(self.presets.currentData() is not None)
        self.apply_button.setEnabled(self.pending is not None)
        try:
            normalize_preset_name(self.name.text())
        except ValueError:
            self.save_button.setEnabled(False)
        else:
            self.save_button.setEnabled(self.preview is None)

    def close_preview(self):
        if self.preview is not None:
            marker, self.preview = self.preview, None
            try:
                marker.close(refresh_clipping=self.current())
            finally:
                if self.selection_owned:
                    self.manager.interaction_locked = False
                    self.selection_owned = False
            plotter = self.manager.plotter
            if not getattr(plotter, '_closed', False):
                plotter.render()

    def clear(self, *_):
        self.close_preview()
        self.pending = None
        self.summary.clear()
        self.status.clear()
        self.update_buttons()

    def preview_preset(self):
        identity = self.presets.currentData()
        self.clear()
        try:
            if not self.current() or self.manager.interaction_locked:
                raise ValueError('The model changed. Reopen Assembly Position Presets.')
            plan, coordinates = review_assembly_pose(self.graph, identity)
            candidate = plan.capture(self.graph, coordinates)
            rows = []
            for mechanism, values in zip(plan.mechanisms, coordinates, strict=True):
                for feature, endpoint, value in zip(mechanism.features, mechanism.endpoints, values, strict=True):
                    suffix = ' ' + self.units if endpoint.linear else '°'
                    rate = self.factor if endpoint.linear else 1.
                    rows.append(f'{feature.name}: {value / rate:.6g}{suffix}')
            self.summary.setText('\n'.join(rows))
            if candidate is self.graph:
                self.status.setText(self.translate('The assembly is already in this saved position.'))
                return False
            self.preview = AssemblyDisplayPreview(self.manager, actor_prefix='fluent_assembly_preset_')
            source = self.manager.plotter.actors.get('main_part')
            if not self.preview.prepare_display(source, plan.groups):
                raise ValueError('Show the moving components before previewing their saved position.')
            self.manager.interaction_locked = self.selection_owned = True
            matrices = tuple(display_location_matrix(item) for item in plan.coordinates(coordinates))
            if not self.preview.apply_display_matrix(matrices):
                raise ValueError('The saved position preview is no longer available.')
            self.manager.plotter.render()
            self.pending = candidate
            self.status.setText(self.translate('Preview only. Apply to save this position in the assembly.'))
            self.update_buttons()
            return True
        except (ValueError, RuntimeError) as error:
            self.clear()
            self.status.setText(self.translate(str(error)))
            return False

    def apply_preset(self):
        if self.pending is None or not self.current():
            self.clear()
            self.status.setText(self.translate('The model changed. Reopen Assembly Position Presets.'))
            return False
        self.candidate, self.action = self.pending, 'apply'
        self.accept()
        return True

    def save_preset(self):
        if not self.current() or self.preview is not None:
            return False
        try:
            self.candidate, _ = save_assembly_pose(self.graph, self.name.text())
        except (ValueError, RuntimeError) as error:
            self.status.setText(self.translate(str(error)))
            return False
        self.action = 'save'
        self.accept()
        return True

    def done(self, result):
        self.close_preview()
        super().done(result)


def open_position_presets(owner, identity=None):
    manager = owner.action_manager
    graph = manager.parametric_graph
    if (not owner._direct_model_allowed() or graph is None or graph.latest_solid is not manager.current_part
            or manager.active_component_occurrence is not None):
        return False
    part, revision = manager.current_part, graph.to_data()
    tabs = getattr(owner, 'documents', None)
    document = getattr(tabs, 'current', None)
    translate = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)

    def current():
        return (owner.action_manager is manager and manager.parametric_graph is graph and manager.current_part is part
                and graph.to_data() == revision and getattr(owner, 'documents', None) is tabs
                and getattr(tabs, 'current', None) is document and manager.active_component_occurrence is None)

    panel = AssemblyPosePresetDialog(owner, graph, selected=identity, current=current, translate=translate)
    try:
        if run_viewport_tool(owner, panel) != QtWidgets.QDialog.Accepted or panel.candidate is None:
            return False
        candidate, action = panel.candidate, panel.action
    finally:
        panel.close_preview()
        panel.deleteLater()
    if not current() or not owner._direct_model_allowed():
        owner.report_status(translate('The model changed. Reopen Assembly Position Presets.'))
        return False
    manager.install_parametric_graph(candidate, preserve_camera=True)
    owner.report_status(translate('Position preset saved.' if action == 'save' else 'Saved assembly position applied.'))
    return True
