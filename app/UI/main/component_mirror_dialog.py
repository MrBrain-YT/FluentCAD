"""Hosted controls for an associative, independent mirrored component."""

import build123d as cad
from PySide6 import QtCore, QtWidgets

from UI.main.panel_inputs import run_viewport_tool
from UI.model.component_graph import COMPONENT_MIRROR_KIND, component_occurrence_projection
from UI.model.component_mirror import (component_mirror_face_support, component_mirror_members,
                                      edit_component_mirror, prepare_component_mirror)
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.document_units import LENGTH_UNITS, length_expression


class ComponentMirrorDialog(QtWidgets.QDialog):
    def __init__(self, source_name, units, planes, build, preview, parent=None, *, initial=None, translate=None):
        super().__init__(parent)
        tr = translate or (lambda text: text)
        self.setObjectName('componentMirror')
        self.setWindowTitle(tr('Edit Component Mirror' if initial else 'Mirror Component'))
        self.build, self.preview, self.tr = build, preview, tr
        self.candidate, self.last_values = None, None
        self.factor = LENGTH_UNITS[units]
        layout = QtWidgets.QVBoxLayout(self)
        source = QtWidgets.QLabel(source_name)
        source.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(source)
        hint = QtWidgets.QLabel(tr('The mirror makes a separate component and rebuilds when the source geometry changes.'))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        form = QtWidgets.QFormLayout()
        self.name = QtWidgets.QLineEdit(initial['name'] if initial else tr('{name} (mirrored)').format(name=source_name[:63]))
        self.name.setObjectName('mirrorComponentName')
        self.name.setMaxLength(80)
        form.addRow(tr('New component name'), self.name)
        self.support = QtWidgets.QComboBox()
        self.support.setObjectName('mirrorComponentPlane')
        for label, selection in planes:
            self.support.addItem(label, selection)
        index = self.support.findData(initial['support']) if initial else 2
        if initial and index < 0:
            self.support.addItem(tr('Saved mirror plane'), initial['support'])
            index = self.support.count() - 1
        self.support.setCurrentIndex(index)
        form.addRow(tr('Mirror Plane'), self.support)
        self.units = units
        self.original_offset = initial['offset'] if initial else 0.
        self.offset_text = (self.original_offset if isinstance(self.original_offset, str) else
                            f'{self.original_offset / self.factor:.12g}')
        self.offset = QtWidgets.QLineEdit(self.offset_text)
        self.offset.setObjectName('mirrorComponentOffset')
        form.addRow(f"{tr('Offset')} ({units})", self.offset)
        layout.addLayout(form)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.preview_button = self.buttons.addButton(tr('Preview'), QtWidgets.QDialogButtonBox.ActionRole)
        self.preview_button.clicked.connect(self.update_preview)
        self.note = QtWidgets.QLabel()
        self.note.setTextFormat(QtCore.Qt.PlainText)
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        layout.addWidget(self.buttons)
        self.name.textChanged.connect(self.invalidate)
        self.support.currentIndexChanged.connect(self.invalidate)
        self.offset.textChanged.connect(self.invalidate)

    def values(self):
        raw = self.offset.text().strip()
        if raw == self.offset_text:
            offset = self.original_offset
        else:
            try:
                offset = float(raw.replace(',', '.')) * self.factor
            except ValueError:
                offset = length_expression(raw, self.units)
        return self.name.text().strip(), self.support.currentData(), offset

    def invalidate(self, *_):
        self.candidate, self.last_values = None, None
        self.note.clear()
        self.preview(None)

    def update_preview(self):
        try:
            values = self.values()
            if self.candidate is not None and values == self.last_values:
                return
            candidate, mirrored = self.build(*values)
            self.preview(mirrored)
        except (ValueError, RuntimeError) as error:
            self.invalidate()
            self.note.setText(self.tr(str(error)))
            return
        self.candidate, self.last_values = candidate, values

    def accept(self):
        self.update_preview()
        if self.candidate is not None:
            super().accept()


def open_component_mirror(owner, occurrence=None, *, edit_id=None):
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    graph, part = manager.parametric_graph, manager.current_part
    tr = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    selection_message = 'Select one original independent local root component with no linked or nested copies.'
    key = 'component-mirror-copy-preview'
    try:
        if graph is None or part is not graph.latest_solid or manager.active_component_occurrence is not None:
            raise ValueError(selection_message)
        editing = graph.feature_step(edit_id) if edit_id is not None else None
        if edit_id is not None:
            if editing is None or editing.kind != COMPONENT_MIRROR_KIND or editing.suppressed:
                raise ValueError('The mirrored component is unavailable.')
            occurrence = editing.parameters['original']
        elif occurrence is None:
            selected = tuple(identity for kind, identity in owner.model_browser.selected_object_keys()
                             if kind == 'component')
            if len(selected) != 1:
                raise ValueError(selection_message)
            occurrence, = selected
        prefix = graph.before(editing.id) if editing else graph
        records, _, _ = component_occurrence_projection(prefix)
        match = next(((identity, record) for identity, record in records.items()
                      if record.occurrence.identity == occurrence), None)
        if match is None or prefix.feature_step(match[0]).kind != 'component_create':
            raise ValueError(selection_message)
        current, units = owner._model_edit_baseline(manager, graph), manager.document_units
        plotter = owner.plotter
        planes = [(axis, {'kind': 'world', 'plane': axis}) for axis in ('XY', 'XZ', 'YZ')]
        planes.extend((feature.name, {'kind': 'plane', 'feature_id': feature.id}) for feature in prefix.features
                      if feature.kind == 'datum_plane' and isinstance(prefix.results.get(feature.id), cad.Plane))
        selected_faces = (getattr(manager, 'selected_face_ids', ()) or (getattr(manager, 'selected_face_id', -1),)
                          if editing is None else ())
        faces = prefix.latest_solid.faces()
        indices = sorted({i for i in selected_faces if type(i) is int and 0 <= i < len(faces)})
        if len(faces) <= 64:
            indices.extend(i for i in range(len(faces)) if i not in indices)
        default_index = 2 if not editing else None
        for index in indices:
            try:
                support = component_mirror_face_support(prefix, index)
            except ValueError:
                continue
            if index in selected_faces and default_index == 2:
                default_index = len(planes)
            label = 'Selected planar face {index}' if index in selected_faces else 'Planar face {index}'
            planes.append((tr(label).format(index=index + 1), support))
        # Prefer YZ unless a live pick was explicitly made.
        initial = editing.parameters if editing else None

        def build(name, support, offset):
            if (not current() or units != manager.document_units or manager.active_component_occurrence is not None):
                raise ValueError('The component context changed. Open the command again.')
            result, identity = (edit_component_mirror(graph, editing.id, name, support, offset) if editing else
                                prepare_component_mirror(graph, occurrence, name, support, offset))
            ids = component_mirror_members(result.feature_step(identity))
            solids = dict(zip(result.body_names[identity], result.results[identity].solids(), strict=True))
            return result, cad.Compound(children=[solids[body_id] for body_id in ids])

        def preview(mirrored):
            plotter.remove_actor(key, render=False)
            if mirrored is not None and current():
                plotter.add_mesh(b123d_to_pro_mesh(mirrored), name=key, color='#f4a62a', opacity=.7,
                                 pickable=False, reset_camera=False, render=False)
            plotter.render()

        dialog = ComponentMirrorDialog(match[1].definition.name, units, planes, build, preview, owner.window,
                                       initial=initial, translate=tr)
        try:
            if default_index is not None:
                dialog.support.setCurrentIndex(default_index)
            if run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None:
                return False
            if (not owner._direct_model_allowed() or not current() or manager.document_units != units
                    or manager.active_component_occurrence is not None):
                raise ValueError('The component context changed. Open the command again.')
            if dialog.candidate.to_data() == graph.to_data():
                return False
            return manager.install_parametric_graph(dialog.candidate, preserve_camera=True) is not False
        finally:
            plotter.remove_actor(key, render=True)
            dialog.deleteLater()
    except (ValueError, RuntimeError) as exc:
        owner.report_status(tr(str(exc)))
        return False
