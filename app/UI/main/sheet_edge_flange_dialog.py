"""Transactional Edge Flange command for a rectangular sheet."""
from PySide6 import QtCore, QtWidgets

from UI.model.component_graph import COMPONENT_CONTEXT_UNSUPPORTED
from UI.model.document_units import LENGTH_UNITS, length_expression
from UI.model.feature_graph import Feature
from UI.model.sheet_base_flange import BASE_FLANGE_KIND
from UI.model.sheet_edge_flange import EDGE_FLANGE_KIND, edge_flange_parameters, flat_edge_side


_DEFAULTS = {'side': 'x-max', 'direction': 'positive', 'radius': 1., 'length': 10., 'angle': 90.}


class EdgeFlangeDialog(QtWidgets.QDialog):
    def __init__(self, owner, name, unit, original, rebuild, preview, translate):
        super().__init__(owner.window)
        self.setWindowTitle(translate('Edge Flange'))
        self.translate = translate
        self.rebuild, self.preview, self.unit = rebuild, preview, unit
        self.candidate, self.accepted_values = None, None
        self.original = original or _DEFAULTS
        form = QtWidgets.QFormLayout(self)
        source = QtWidgets.QLabel(name)
        source.setTextFormat(QtCore.Qt.PlainText)
        form.addRow(translate('Base Flange'), source)
        self.side = QtWidgets.QComboBox()
        for label, key in (('Sketch X minimum', 'x-min'), ('Sketch X maximum', 'x-max'),
                           ('Sketch Y minimum', 'y-min'), ('Sketch Y maximum', 'y-max')):
            self.side.addItem(translate(label), key)
        self.side.setCurrentIndex(self.side.findData(self.original['side']))
        form.addRow(translate('Outside edge'), self.side)
        self.direction = QtWidgets.QComboBox()
        self.direction.addItem(translate('Towards sketch normal'), 'positive')
        self.direction.addItem(translate('Away from sketch normal'), 'negative')
        self.direction.setCurrentIndex(self.direction.findData(self.original['direction']))
        form.addRow(translate('Bend direction'), self.direction)
        self.fields, self.initial_text = {}, {}
        for key, label in (('radius', 'Inside bend radius'), ('length', 'Straight flange length'), ('angle', 'Bend angle')):
            value = self.original[key]
            if key != 'angle':
                try:
                    value = f'{float(value) / LENGTH_UNITS[unit]:.12g}'
                except (TypeError, ValueError):
                    pass
            entry = QtWidgets.QLineEdit(str(value))
            entry.setMaxLength(256)
            form.addRow(f"{translate(label)} ({'°' if key == 'angle' else unit})", entry)
            entry.textChanged.connect(self.invalidate)
            self.fields[key] = entry
            self.initial_text[key] = entry.text()
        self.side.currentIndexChanged.connect(self.invalidate)
        self.direction.currentIndexChanged.connect(self.invalidate)
        note = QtWidgets.QLabel(translate('One full straight edge of a rectangular flat sheet. Straight length starts at the end of the bend.'))
        note.setWordWrap(True)
        form.addRow(note)
        self.message = QtWidgets.QLabel()
        self.message.setTextFormat(QtCore.Qt.PlainText)
        self.message.setWordWrap(True)
        form.addRow(self.message)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.addButton(translate('Preview'), QtWidgets.QDialogButtonBox.ActionRole).clicked.connect(self.update_preview)
        form.addRow(buttons)
        self.setMinimumWidth(420)

    def invalidate(self, *_):
        if self.candidate is not None:
            self.preview(None)
        self.candidate, self.accepted_values = None, None
        self.message.clear()

    def update_preview(self, checked=False, *, render=True):
        try:
            values = {}
            for key, entry in self.fields.items():
                text = entry.text().strip()
                if text == self.initial_text[key]:
                    values[key] = self.original[key]
                    continue
                try:
                    text = str(float(text.replace(',', '.')))
                except ValueError:
                    pass
                values[key] = text if key == 'angle' else length_expression(text, self.unit)
            params = edge_flange_parameters(self.side.currentData(), self.direction.currentData(), **values)
            if self.candidate is None or params != self.accepted_values:
                self.candidate = self.rebuild(params)
                self.accepted_values = params
            if render:
                self.preview(self.candidate)
        except (ValueError, RuntimeError) as exc:
            self.invalidate()
            self.message.setText(self.translate(str(exc)))
            return False
        return True

    def accept(self):
        if self.update_preview(render=False):
            super().accept()


def open_sheet_edge_flange(owner, *, edit_id=None):
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    graph = manager.parametric_graph
    translate = getattr(getattr(owner, 'shell_language', None), 'text', lambda value: value)
    if getattr(manager, 'active_component_occurrence', None) is not None:
        owner.report_status(translate(COMPONENT_CONTEXT_UNSUPPORTED))
        return False
    if graph is None or graph.latest_solid is not manager.current_part:
        owner.report_status(translate('Edge Flange needs the active flat Base Flange as its source.'))
        return False
    by_id = {feature.id: feature for feature in graph.features}
    editing = by_id.get(edit_id) if edit_id is not None else None
    if edit_id is not None and (editing is None or editing.kind != EDGE_FLANGE_KIND or edit_id not in graph.results):
        return False
    base = by_id.get(editing.input_id if editing is not None else graph.latest_solid_id)
    if base is None or base.kind != BASE_FLANGE_KIND:
        owner.report_status(translate('Edge Flange needs the active flat Base Flange as its source.'))
        return False
    initial = editing.parameters if editing else None
    if editing is None and (chosen := getattr(manager, 'selected_edge_indices', ())):
        edges = tuple(manager.current_part.edges())
        try:
            if len(chosen) != 1 or not 0 <= (index := next(iter(chosen))) < len(edges):
                raise ValueError('Select one complete straight outside edge of the flat sheet.')
            edge = edges[index]
            if not any(edge.is_same(candidate) for candidate in manager.current_part.solids()[-1].edges()):
                raise ValueError('Select one complete straight outside edge of the flat sheet.')
            initial = {**_DEFAULTS, 'side': flat_edge_side(graph.results[base.input_id], base.parameters, edge)}
        except ValueError as exc:
            owner.report_status(translate(str(exc)))
            return False
    feature_id = editing.id if editing else Feature.create(translate('Edge Flange'), EDGE_FLANGE_KIND, {}, base.id).id

    def rebuild(params):
        feature = Feature(feature_id, editing.name if editing else translate('Edge Flange'),
                          EDGE_FLANGE_KIND, params, base.id, editing.suppressed if editing else False)
        return graph.replacing(feature) if editing else graph.inserting(len(graph.features), [feature])

    actor = None

    def preview(candidate):
        nonlocal actor
        if actor is None and candidate is None:
            return
        if actor is not None:
            manager.plotter.remove_actor(actor, render=False)
            actor = None
        if candidate is not None:
            from UI.model.ModelConverter import b123d_to_pro_mesh
            mesh = b123d_to_pro_mesh(candidate.results[feature_id], .1, .2)
            actor = manager.plotter.add_mesh(mesh, name='sheet-edge-flange-preview', pickable=False,
                                             reset_camera=False, render=False, color='#8bbdf2', opacity=.62)
        manager.plotter.render()

    dialog = EdgeFlangeDialog(owner, base.name, manager.document_units, initial,
                              rebuild, preview, translate)
    try:
        if dialog.exec() != QtWidgets.QDialog.Accepted or dialog.candidate is None:
            return False
        if manager.parametric_graph is not graph or graph.latest_solid is not manager.current_part:
            owner.report_status(translate('The model changed while editing the flange.'))
            return False
        if dialog.candidate.to_data() == graph.to_data():
            return False
        manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True)
    finally:
        preview(None)
        dialog.deleteLater()
    owner.report_status(translate('Edge Flange updated the sheet.'))
    return True
