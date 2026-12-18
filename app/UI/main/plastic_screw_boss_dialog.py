"""Planar face selection, exact Screw Boss preview and history editing."""
from dataclasses import replace

import build123d as cad
from PySide6 import QtCore, QtWidgets

from UI.main.extrude_dialog import ExtrudeDialog
from UI.model.body_visibility import solid_body_reference
from UI.model.feature_graph import Feature
from UI.model.plastic_boss_presets import KEY, KEYS, decode_presets
from UI.model.plastic_screw_boss import BORE_MODES, PLASTIC_SCREW_BOSS_KIND
from UI.model.surface_operations import hole_face_offsets
from UI.model.transforms import body_index_for_face


TITLE = 'Screw Boss'


class ScrewBossDialog(ExtrudeDialog):
    kind = PLASTIC_SCREW_BOSS_KIND

    def __init__(self, manager, parent=None, *, editing=None, presets=()):
        QtWidgets.QDialog.__init__(self, parent)
        self.manager, self.graph, self.editing = manager, manager.parametric_graph, editing
        if self.graph is None or self.graph.latest_solid_id is None:
            raise ValueError('Create a parametric solid first.')
        if editing is not None and not self.can_edit(self.graph, editing):
            raise ValueError('Choose an active Screw Boss in the Timeline.')
        self.source_id = editing.input_id if editing is not None else self.graph.latest_solid_id
        self.source = self.graph.results[self.source_id]
        if editing is None and manager.current_part is not self.source:
            raise ValueError('Move the Timeline marker to the end before creating a screw boss.')
        self.names = self.graph.body_names.get(self.source_id, ())
        self.result_shape = self.candidate = self.handle = None
        self.feature = editing or Feature.create(TITLE, self.kind, {}, self.source_id)
        saved = self.feature.parameters
        self.selection, self.target = saved.get('face'), saved.get('target')
        self.picking_geometry = editing is None
        self.setWindowTitle(f'Edit {TITLE}' if editing is not None else TITLE)

        self.form = QtWidgets.QFormLayout()
        self.face_button = QtWidgets.QPushButton()
        self.face_button.clicked.connect(self.toggle_face)
        self.face_button.setEnabled(editing is None)
        self.form.addRow('Planar support', self.face_button)
        self.bore = QtWidgets.QComboBox()
        for title, choice in BORE_MODES:
            self.bore.addItem(title, choice)
        self.bore.setCurrentIndex(self.bore.findData(saved.get('bore_mode', 'blind')))
        self.bore.currentIndexChanged.connect(self._bore_changed)
        self.variables = self.graph.values_for(editing.id if editing else None)
        self.controls = {}

        def number(key, label, default, minimum):
            field = self.number(default, minimum, 1e6)
            field.set_length_unit(manager.document_units)
            field.load_parameter(saved.get(key, default), self.variables)
            field.valueChanged.connect(self.request_preview)
            self.controls[key] = field
            self.form.addRow(label, field)

        number('outer_diameter', 'Outer diameter', 8., .001)
        number('height', 'Height above face', 6., .001)
        self.form.addRow('Pilot bore', self.bore)
        number('bore_diameter', 'Bore diameter', 3., .001)
        number('bore_depth', 'Depth from top', 4., .001)
        number('offset_u', 'Center offset U', 0., -1e6)
        number('offset_v', 'Center offset V', 0., -1e6)

        if presets and editing is None:
            self.preset = QtWidgets.QComboBox()
            self.preset.setObjectName('plasticBossPreset')
            self.preset.addItem('Select local preset…', None)
            for row in presets:
                self.preset.addItem(row['name'], row)
            self.preset.currentIndexChanged.connect(self.apply_local_preset)
            self.form.insertRow(1, 'Screw Boss preset', self.preset)

        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(self.form)
        layout.addWidget(self.message)
        layout.addWidget(self.buttons)
        self.finished.connect(self.clear_preview)
        if editing is None:
            selected = manager.selected_face_ids or ({manager.selected_face_id} if manager.selected_face_id >= 0 else set())
            if len(selected) == 1:
                try:
                    self._select_face(next(iter(selected)))
                except ValueError:
                    pass
        self._sync_rows()
        self.update_preview()

    @staticmethod
    def can_edit(graph, feature):
        return (graph is not None and feature.kind == PLASTIC_SCREW_BOSS_KIND
                and feature.id in graph.results and feature.input_id in graph.results)

    def set_document_units(self, unit):
        for field in self.controls.values():
            field.set_length_unit(unit)

    def _sync_rows(self):
        mode = self.bore.currentData()
        for key, enabled in (('bore_diameter', mode != 'none'), ('bore_depth', mode == 'blind')):
            field = self.controls[key]
            self.form.setRowVisible(field, enabled)
            field.setEnabled(enabled)

    def apply_local_preset(self, *_):
        args = self.preset.currentData()
        if not args:
            return
        with QtCore.QSignalBlocker(self.bore):
            self.bore.setCurrentIndex(self.bore.findData(args['bore_mode']))
        for key in KEYS:
            if key in args:
                with QtCore.QSignalBlocker(self.controls[key]):
                    self.controls[key].load_parameter(args[key], self.variables)
        with QtCore.QSignalBlocker(self.preset):
            self.preset.setCurrentIndex(0)
        self._sync_rows()
        self.request_preview()

    def _bore_changed(self, *_):
        self._sync_rows()
        self.request_preview()

    def pick_instruction(self):
        return 'Click a planar surface where the center of the boss should sit.'

    def toggle_face(self, *_):
        if self.editing is None:
            self.picking_geometry = not self.picking_geometry or self.selection is None
            self.update_preview()

    def cancel_geometry_pick(self):
        if not self.picking_geometry or self.selection is None:
            return False
        self.picking_geometry = False
        self.update_preview()
        return True

    def _select_face(self, index, center=None):
        if self.manager.parametric_graph is not self.graph or self.manager.current_part is not self.source:
            raise ValueError('The model changed; reopen Screw Boss.')
        faces = self.source.faces()
        if type(index) is not int or not 0 <= index < len(faces) or faces[index].geom_type != cad.GeomType.PLANE:
            raise ValueError('Select a planar face.')
        owner = body_index_for_face(self.source, index)
        if owner is None:
            raise ValueError('The selected face does not identify one body.')
        offsets = (0., 0.) if center is None else hole_face_offsets(faces[index], center)
        selection = self.manager.operation_geometry_selection('face', index, anchor=center)
        target = solid_body_reference(self.source.solids(), self.names, owner)
        for key, value in zip(('offset_u', 'offset_v'), offsets):
            with QtCore.QSignalBlocker(self.controls[key]):
                self.controls[key].load_parameter(value, self.variables)
        self.selection, self.target = selection, target
        self.picking_geometry = False

    def scene_click(self):
        if not self.picking_geometry:
            return
        index, _ = self.manager._get_face_under_mouse()
        try:
            self._select_face(index, self.manager.cell_picker.GetPickPosition())
        except ValueError as exc:
            self.message.setText(str(exc))
            return
        self.update_preview()

    def feature_parameters(self):
        mode = self.bore.currentData()
        return dict(face=self.selection, target=self.target, bore_mode=mode, **{
            key: field.stored_expression() or field.value()
            for key, field in self.controls.items() if field.isEnabled()
        })

    def build_shape(self):
        if self.selection is None or self.target is None:
            raise ValueError('Select a planar face first.')
        if self.manager.parametric_graph is not self.graph:
            raise ValueError('The model changed; reopen Screw Boss.')
        item = replace(self.feature, parameters=self.feature_parameters())
        candidate = (self.graph.replacing(item) if self.editing is not None
                     else self.graph.inserting(len(self.graph.features), (item,)))
        if item.id not in candidate.results or candidate.blocked.keys() - self.graph.blocked.keys():
            raise ValueError('The boss or a dependent feature would be unavailable.')
        self.candidate = candidate
        return candidate.latest_solid

    def update_preview(self, *_):
        self.candidate = None
        self.face_button.setText('Selecting…' if self.picking_geometry else
                                 'Change selected face' if self.editing is None else 'Saved planar face')
        # Never leave a stale valid preview shown when new dimensions fail.
        self.manager.plotter.remove_actor('extrude_preview', render=False)
        self._update_common_preview()
        self._finish_preview()

    def accept(self):
        for field in self.controls.values():
            if field.isEnabled():
                if not field.hasAcceptableInput():
                    field.setFocus()
                    return
                field.interpretText()
        if (timer := getattr(self, '_preview_timer', None)) is not None:
            timer.stop()
        self.update_preview()
        if self.result_shape is not None and self.candidate is not None:
            QtWidgets.QDialog.accept(self)


def open_screw_boss(owner, *, editing=None):
    manager = owner.action_manager
    if manager.pending_sketch or manager.sketch_editing or manager.selecting_sketch_plane:
        owner.report_status('Finish the active sketch before creating a screw boss.')
        return
    presets = ()
    settings = getattr(owner, 'settings', None)
    if editing is None and settings is not None:
        try:
            presets = decode_presets(settings.value(KEY, '[]', type=str))
        except ValueError as exc:
            owner.report_status(str(exc))
    try:
        dialog = ScrewBossDialog(manager, owner.window, editing=editing, presets=presets)
    except ValueError as exc:
        owner.report_status(str(exc))
        return
    owner.show_scene_operation(dialog, TITLE)
    if dialog.picking_geometry:
        owner.plotter.setFocus()
