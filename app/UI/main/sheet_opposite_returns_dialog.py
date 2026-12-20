"""Review and commit two independent opposite sheet edge returns."""
from dataclasses import replace
from re import fullmatch

import build123d as cad
from PySide6 import QtCore, QtWidgets

from UI.main.panel_inputs import run_viewport_tool
from UI.model.component_graph import COMPONENT_CONTEXT_UNSUPPORTED
from UI.model.document_units import LENGTH_UNITS, length_expression
from UI.model.feature_graph import Feature
from UI.model.sheet_base_flange import BASE_FLANGE_KIND
from UI.model.sheet_edge_flange import flat_edge_side
from UI.model.sheet_opposite_returns import opposite_return_arguments
from UI.model.sheet_parallel_bends import OPPOSITE_RETURN_KIND


TITLE = 'Opposite Edge Returns…'


class ReturnFields(QtWidgets.QWidget):
    def __init__(self, selection, unit, translate, *, planes=()):
        super().__init__()
        self.translate, self.unit, self.original = translate, unit, selection
        self.form = QtWidgets.QFormLayout(self)
        self.mode = self.combo('Type', (('Edge Flange', 'flange'), ('Open Hem', 'open'),
                                        ('Teardrop Hem', 'teardrop'), ('Rolled Hem', 'rolled')),
                               selection.get('mode', 'flange'))
        self.direction = self.combo('Bend direction', (('Towards sketch normal', 'positive'),
            ('Away from sketch normal', 'negative')), selection.get('direction', 'positive'))
        self.measurement = self.combo('Extent', (('Distance', 'straight'), ('Height from inside face', 'inner'),
            ('Height from outside face', 'outer'), ('Up to Plane', 'plane')), selection.get('height', 'straight'))
        self.target_plane = self.combo('Flange end plane', [('Select a construction plane', None), *planes],
                                       selection.get('target_plane_id'))
        self.fields, self.initial = {}, {}
        for key, label, default in (('radius', 'Inside bend radius', 1.),
                                     ('length', 'Straight flange length', 2. if selection.get('mode') == 'teardrop' else 10.),
                                     ('angle', 'Bend angle', 225. if selection.get('mode') == 'teardrop' else 90.), ('gap', 'Hem gap', 2.)):
            raw = selection.get(key, default)
            formatted = (f'{raw / LENGTH_UNITS[unit]:.12g}' if key != 'angle' and type(raw) in (float, int)
                         else str(raw))
            field = QtWidgets.QLineEdit(formatted)
            field.setMaxLength(256)
            field.setObjectName(f'oppositeReturn_{key}')
            self.fields[key], self.initial[key] = field, formatted
            self.form.addRow(f"{translate(label)} ({'°' if key == 'angle' else unit})", field)
        self.last_mode = self.mode.currentData()
        self.angle_by_mode = {self.last_mode: self.fields['angle'].text()} if self.last_mode in ('flange', 'teardrop') else {}
        self.length_by_mode = {self.last_mode: self.fields['length'].text()}
        self.mode.currentIndexChanged.connect(self.change_mode)
        self.measurement.currentIndexChanged.connect(self.sync)
        self.sync()

    def combo(self, title, values, active):
        field = QtWidgets.QComboBox()
        for label, key in values:
            field.addItem(self.translate(label), key)
        field.setCurrentIndex(max(0, field.findData(active)))
        self.form.addRow(self.translate(title), field)
        return field

    def change_mode(self, *_):
        mode = self.mode.currentData()
        if self.last_mode in ('flange', 'teardrop'):
            self.angle_by_mode[self.last_mode] = self.fields['angle'].text()
        self.length_by_mode[self.last_mode] = self.fields['length'].text()
        if mode in ('flange', 'teardrop'):
            self.fields['angle'].setText(self.angle_by_mode.get(mode, '225' if mode == 'teardrop' else '90'))
        if mode != 'rolled':
            default = f'{(2. if mode == "teardrop" else 10.) / LENGTH_UNITS[self.unit]:.12g}'
            self.fields['length'].setText(self.length_by_mode.get(mode, default))
        self.last_mode = mode
        self.sync()

    def sync(self, *_):
        mode, extent = self.mode.currentData(), self.measurement.currentData()
        to_plane = mode == 'flange' and extent == 'plane'
        self.form.setRowVisible(self.measurement, mode == 'flange')
        self.form.setRowVisible(self.target_plane, to_plane)
        for key, field in self.fields.items():
            visible = key in {'flange': ('radius', 'length', 'angle'), 'open': ('length', 'gap'),
                              'teardrop': ('gap', 'length', 'angle'), 'rolled': ('gap',)}[mode]
            self.form.setRowVisible(field, visible and not (key == 'length' and to_plane))
        text = self.translate('Flange height' if mode == 'flange' and extent in ('inner', 'outer')
                              else 'Straight flange length')
        self.form.labelForField(self.fields['length']).setText(f'{text} ({self.unit})')

    def number(self, name):
        text = self.fields[name].text().strip()
        if text == self.initial[name] and name in self.original:
            return self.original[name]
        # Decimal commas in literal values are accepted without changing
        # commas in saved expressions or argument lists.
        if fullmatch(r'[+-]?(?:\d+,\d+|,\d+)(?:[eE][+-]?\d+)?', text):
            text = text.replace(',', '.')
        if name != 'angle':
            return length_expression(text, self.unit)
        try:
            return float(text)
        except ValueError:
            return text

    def settings(self):
        mode = self.mode.currentData()
        extent = self.measurement.currentData()
        fields = {'flange': ('radius', 'angle') if extent == 'plane' else ('radius', 'length', 'angle'),
                  'open': ('length', 'gap'), 'teardrop': ('gap', 'length', 'angle'), 'rolled': ('gap',)}[mode]
        row = {'mode': mode, 'direction': self.direction.currentData(),
               **{name: self.number(name) for name in fields}}
        if mode == 'flange':
            row['height'] = extent
            if extent == 'plane':
                row['target_plane_id'] = self.target_plane.currentData()
        return row


class OppositeReturnDialog(QtWidgets.QDialog):
    def __init__(self, owner, initial, rebuild, preview, translate, *, planes=()):
        super().__init__(owner.window)
        self.setWindowTitle(translate(TITLE))
        self.setObjectName('sheetOppositeReturnsDialog')
        self.setProperty('anchorUnderCube', True)
        self.translate, self.rebuild, self.show_preview = translate, rebuild, preview
        self.candidate = None
        form = QtWidgets.QFormLayout(self)
        self.axis = QtWidgets.QComboBox()
        self.axis.setObjectName('oppositeReturnAxis')
        self.axis.addItem(translate('Opposite X edges'), 0)
        self.axis.addItem(translate('Opposite Y edges'), 1)
        self.axis.setCurrentIndex(self.axis.findData(initial['axis']))
        self.axis.currentIndexChanged.connect(self.invalidate)
        form.addRow(translate('Outside edges'), self.axis)
        self.tabs = QtWidgets.QTabWidget()
        self.tabs.setObjectName('oppositeReturnEnds')
        self.ends = tuple(ReturnFields(row, owner.action_manager.document_units, translate, planes=planes) for row in initial['ends'])
        for label, fields in zip(('Minimum edge', 'Maximum edge'), self.ends, strict=True):
            self.tabs.addTab(fields, translate(label))
            for combo in (fields.mode, fields.direction, fields.measurement, fields.target_plane):
                combo.currentIndexChanged.connect(self.invalidate)
            for field in fields.fields.values():
                field.textChanged.connect(self.invalidate)
        form.addRow(self.tabs)
        note = QtWidgets.QLabel(translate('The two returns share one base sheet. Each edge has its own bend direction and dimensions.'))
        note.setWordWrap(True)
        form.addRow(note)
        self.notice = QtWidgets.QLabel()
        self.notice.setTextFormat(QtCore.Qt.PlainText)
        self.notice.setWordWrap(True)
        form.addRow(self.notice)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        preview_button = buttons.addButton(translate('Preview'), QtWidgets.QDialogButtonBox.ActionRole)
        preview_button.setObjectName('oppositeReturnPreview')
        preview_button.clicked.connect(self.preview)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def invalidate(self, *_):
        if self.candidate is not None:
            self.show_preview(None)
        self.candidate = None
        self.notice.clear()

    def preview(self):
        self.invalidate()
        try:
            data = {'axis': self.axis.currentData(), 'ends': [field.settings() for field in self.ends]}
            opposite_return_arguments(data)
            graph = self.rebuild(data)
            self.show_preview(graph)
            self.candidate = graph
        except (ValueError, RuntimeError) as error:
            self.notice.setText(self.translate(str(error)))
            return False
        return True

    def accept(self):
        if self.candidate is not None or self.preview():
            super().accept()


def open_opposite_returns(owner, *, edit_id=None):
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    translate = getattr(getattr(owner, 'shell_language', None), 'text', str)
    if getattr(manager, 'active_component_occurrence', None) is not None:
        owner.report_status(translate(COMPONENT_CONTEXT_UNSUPPORTED))
        return False
    graph, part = manager.parametric_graph, manager.current_part
    if graph is None or part is None or graph.latest_solid is not part:
        owner.report_status(translate('Opposite edge returns need the active flat Base Flange.'))
        return False
    editing = graph.feature_step(edit_id) if edit_id is not None else None
    if edit_id is not None and (editing is None or editing.kind != OPPOSITE_RETURN_KIND or editing.id not in graph.results):
        return False
    base = graph.feature_step(editing.input_id if editing is not None else graph.latest_solid_id)
    if base is None or base.kind != BASE_FLANGE_KIND:
        owner.report_status(translate('Opposite edge returns need the active flat Base Flange.'))
        return False
    tabs = getattr(owner, 'documents', None)
    document = getattr(tabs, 'current', None)
    revision = graph.to_data()
    unit = manager.document_units

    def current():
        return (owner.action_manager is manager and manager.parametric_graph is graph and manager.current_part is part
                and graph.to_data() == revision and manager.document_units == unit
                and getattr(owner, 'documents', None) is tabs and getattr(tabs, 'current', None) is document
                and manager.active_component_occurrence is None)

    initial = editing.parameters if editing else {'axis': 0, 'ends': [
        {'mode': 'flange', 'direction': 'positive', 'height': 'straight', 'angle': 90., 'length': 10.,
         'radius': base.parameters['rule'].get('bend_radius', 1.)} for _ in range(2)]}
    if editing is None and (selected := getattr(manager, 'selected_edge_indices', ())):
        try:
            edges = tuple(part.edges())
            sheet_edges = tuple(part.solids()[-1].edges())
            if not 1 <= len(selected) <= 2 or any(type(i) is not int or not 0 <= i < len(edges)
                    or not any(edges[i].is_same(boundary) for boundary in sheet_edges) for i in selected):
                raise ValueError('Select one or two opposite complete edges of the base sheet.')
            sides = {flat_edge_side(graph.results[base.input_id], base.parameters, edges[i]) for i in selected}
            axes = {side[0] for side in sides}
            if len(axes) != 1 or len(sides) != len(selected):
                raise ValueError('Select one or two opposite complete edges of the base sheet.')
            initial['axis'] = 0 if axes == {'x'} else 1
        except (KeyError, ValueError) as error:
            owner.report_status(translate(str(error)))
            return False
    feature = editing or Feature.create(translate('Opposite Edge Returns'), OPPOSITE_RETURN_KIND, {}, base.id)

    def rebuild(args):
        if not current():
            raise ValueError('The sheet changed. Reopen Opposite Edge Returns.')
        entry = replace(feature, parameters=args)
        candidate = graph.replacing(entry) if editing else graph.inserting(len(graph.features), [entry])
        if feature.id not in candidate.results:
            raise ValueError(candidate.blocked.get(feature.id, 'The two edge returns could not be rebuilt.'))
        for step in graph.features:
            if step.id in graph.results and step.id not in candidate.results:
                raise ValueError(f'{step.name}: {candidate.blocked.get(step.id, "rebuild failed")}')
        return candidate

    actor = None

    def show_preview(candidate):
        nonlocal actor
        if actor is not None:
            manager.plotter.remove_actor(actor, render=False)
            actor = None
        elif candidate is None:
            return
        if candidate is not None:
            from UI.model.ModelConverter import b123d_to_pro_mesh

            result = candidate.results[feature.id].solids()[-1]
            mesh = b123d_to_pro_mesh(result, .1, .2)
            actor = manager.plotter.add_mesh(mesh, name='sheet-opposite-returns-preview', pickable=False,
                                             reset_camera=False, render=False, color='#8bbdf2', opacity=.62)
        manager.plotter.render()

    prefix = graph.features[:graph.features.index(editing)] if editing is not None else graph.features
    planes = tuple((item.name, item.id) for item in prefix if item.kind == 'datum_plane'
                   and isinstance(graph.results.get(item.id), cad.Plane))
    dialog = OppositeReturnDialog(owner, initial, rebuild, show_preview, translate, planes=planes)
    try:
        if run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None:
            return False
        candidate = dialog.candidate
    finally:
        show_preview(None)
        dialog.deleteLater()
    if not current() or not owner._direct_model_allowed():
        owner.report_status(translate('The sheet changed. Reopen Opposite Edge Returns.'))
        return False
    if candidate.to_data() == revision:
        return False
    manager.install_parametric_graph(candidate, preserve_camera=True)
    owner.report_status(translate('Both edge returns were saved.'))
    return True
