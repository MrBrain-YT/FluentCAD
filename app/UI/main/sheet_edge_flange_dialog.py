"""Transactional Edge Flange command for a rectangular sheet."""
import build123d as cad
from PySide6 import QtCore, QtWidgets

from UI.model.component_graph import COMPONENT_CONTEXT_UNSUPPORTED
from UI.model.document_units import LENGTH_UNITS, length_expression
from UI.model.feature_graph import Feature
from UI.model.sheet_base_flange import BASE_FLANGE_KIND
from UI.model.sheet_bend_relief import RELIEF_DEPTH, RELIEF_MODE, RELIEF_WIDTH
from UI.main.panel_inputs import run_viewport_tool
from UI.model.sheet_edge_flange import (EDGE_FLANGE_KIND, FLANGE_HEIGHT_DATUM, FLANGE_PROJECTED_HEIGHT,
                                       FLANGE_TARGET_PLANE,
                                       edge_flange_parameters, flat_edge_side, has_base_cutouts,
                                       open_hem_parameters, rolled_hem_parameters, teardrop_hem_parameters, TEARDROP_HEM,
                                       closed_hem_parameters,CLOSED_HEM)


_DEFAULTS = {'side': 'x-max', 'direction': 'positive', 'radius': 1., 'length': 10., 'angle': 90.}


class EdgeFlangeDialog(QtWidgets.QDialog):
    def __init__(self, owner, name, unit, original, rebuild, preview, translate, *, target_planes=()):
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
        self.mode = QtWidgets.QComboBox()
        for label, key in (('Edge Flange', 'bend'), ('Open Hem', 'open'), ('Closed Hem','closed'), ('Teardrop Hem', 'teardrop'), ('Rolled Hem', 'rolled')):
            self.mode.addItem(translate(label), key)
        self.mode.setCurrentIndex(self.mode.findData('closed' if self.original.get(CLOSED_HEM) else 'rolled' if self.original.get('rolled_hem') else
                                                    'teardrop' if self.original.get(TEARDROP_HEM) else
                                                    'open' if self.original.get('open_hem') else 'bend'))
        form.addRow(translate('Type'), self.mode)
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
        self.extent = QtWidgets.QComboBox()
        self.extent.addItem(translate('Distance'), 'distance')
        self.extent.addItem(translate('Up to Plane'), 'plane')
        self.extent.addItem(translate('Height from inside face'), 'inner')
        self.extent.addItem(translate('Height from outside face'), 'outer')
        saved_extent = ('plane' if FLANGE_TARGET_PLANE in self.original
                        else self.original.get(FLANGE_HEIGHT_DATUM, 'distance'))
        self.extent.setCurrentIndex(max(0, self.extent.findData(saved_extent)))
        form.addRow(translate('Extent'), self.extent)
        self.target = QtWidgets.QComboBox()
        self.target.setAccessibleName(translate('Flange end plane'))
        self.target.addItem(translate('Select a construction plane'), None)
        for label, identity in target_planes:
            self.target.addItem(label, identity)
        saved_plane = self.original.get(FLANGE_TARGET_PLANE)
        self.target.setCurrentIndex(max(0, self.target.findData(saved_plane)))
        form.addRow(translate('Flange end plane'), self.target)
        self.target.currentIndexChanged.connect(self.invalidate)
        self.fields, self.initial_text = {}, {}
        for key, label in (('radius', 'Inside bend radius'), ('gap', 'Hem gap'),
                           ('length', 'Straight flange length'), ('angle', 'Bend angle')):
            value = self.original.get(key, 2. if key == 'gap' else _DEFAULTS[key])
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
        # Ordinary bend and teardrop use disjoint angle ranges. Store each
        # input independently; switching modes must never silently clamp it.
        self._last_mode = self.mode.currentData()
        self._mode_fields = {
            'bend': {'angle': str(_DEFAULTS['angle']), 'length': f'{10. / LENGTH_UNITS[unit]:.12g}'},
            'open': {'length': f'{10. / LENGTH_UNITS[unit]:.12g}'},
            'closed': {'length': f'{10. / LENGTH_UNITS[unit]:.12g}'},
            'teardrop': {'angle': '225', 'length': f'{2. / LENGTH_UNITS[unit]:.12g}'},
            'rolled': {},
        }
        for key in self._mode_fields[self._last_mode]:
            self._mode_fields[self._last_mode][key] = self.fields[key].text()

        def switch_mode():
            previous, current = self._last_mode, self.mode.currentData()
            for key in self._mode_fields[previous]:
                self._mode_fields[previous][key] = self.fields[key].text()
            self._last_mode = current
            for key, value in self._mode_fields[current].items():
                with QtCore.QSignalBlocker(self.fields[key]):
                    self.fields[key].setText(value)
            update_relief()

        self.relief_mode = QtWidgets.QComboBox()
        for label, key in (('None', 'none'), ('Straight', 'straight'), ('Rounded', 'rounded')):
            self.relief_mode.addItem(translate(label), key)
        self.relief_mode.setCurrentIndex(self.relief_mode.findData(
            self.original.get(RELIEF_MODE, 'straight' if RELIEF_WIDTH in self.original else 'none')))
        form.addRow(translate('Bend-end relief'), self.relief_mode)
        self.relief_fields, self.relief_initial = {}, {}
        for key, label in ((RELIEF_WIDTH, 'Relief width'), (RELIEF_DEPTH, 'Relief depth')):
            value = self.original.get(key, 2.)
            if not isinstance(value, str):
                value = f'{value / LENGTH_UNITS[unit]:.12g}'
            entry = QtWidgets.QLineEdit(value)
            entry.setMaxLength(256)
            form.addRow(f'{translate(label)} ({unit})', entry)
            self.relief_fields[key] = entry
            self.relief_initial[key] = value
            entry.textChanged.connect(self.invalidate)
        def update_relief():
            mode = self.mode.currentData()
            extent = self.extent.currentData()
            to_plane = mode == 'bend' and extent == 'plane'
            by_face = mode == 'bend' and extent in ('inner', 'outer')
            length_label = form.labelForField(self.fields['length'])
            length_label.setText(f"{translate('Flange height' if by_face else 'Straight flange length')} ({unit})")
            note.setText(translate(
                'The height is measured normal to the chosen stock face up to the matching flange tip.'
                if by_face else 'The square end of the flange must sit on the selected plane.'
                if to_plane else
                'The teardrop curl uses a 185° to 265° bend and a straight tangent return that must clear the base sheet.'
                if mode == 'teardrop' else
                'The closed hem returns through 180° with exact zero gap; the flat pattern retains both sheet layers.'
                if mode == 'closed' else
                'One full straight edge of a rectangular flat sheet. Straight length starts at the end of the bend.'))
            form.setRowVisible(self.extent, mode == 'bend')
            form.setRowVisible(self.target, to_plane)
            allow_relief = mode == 'bend' and not to_plane
            form.setRowVisible(self.relief_mode, allow_relief)
            for entry in self.relief_fields.values():
                form.setRowVisible(entry, allow_relief and self.relief_mode.currentData() != 'none')
            for key, entry in self.fields.items():
                keep = key in (('radius', 'length', 'angle') if mode == 'bend' else
                               ('gap', 'length') if mode == 'open' else
                               ('length',) if mode=='closed' else
                               ('gap', 'length', 'angle') if mode == 'teardrop' else ('gap',))
                form.setRowVisible(entry, keep and not (to_plane and key == 'length'))
            self.invalidate()
        self.extent.currentIndexChanged.connect(update_relief)
        self.relief_mode.currentIndexChanged.connect(update_relief)
        self.mode.currentIndexChanged.connect(switch_mode)

        self.side.currentIndexChanged.connect(self.invalidate)
        self.direction.currentIndexChanged.connect(self.invalidate)
        note = QtWidgets.QLabel()
        note.setWordWrap(True)
        form.addRow(note)
        if self.original.get('base_cutouts', False):
            cutouts = QtWidgets.QLabel(translate('Preserve circular and rectangular cutouts from the base sketch.'))
            cutouts.setWordWrap(True)
            form.addRow(cutouts)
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
        update_relief()

    def invalidate(self, *_):
        if self.candidate is not None:
            self.preview(None)
        self.candidate, self.accepted_values = None, None
        self.message.clear()

    def update_preview(self, checked=False, *, render=True):
        try:
            values = {}
            shape = self.mode.currentData()
            keys = ('radius', 'length', 'angle') if shape == 'bend' else (
                ('gap', 'length') if shape == 'open' else
                ('length',) if shape=='closed' else
                ('gap', 'length', 'angle') if shape == 'teardrop' else ('gap',))
            extent = self.extent.currentData()
            to_plane = shape == 'bend' and extent == 'plane'
            by_face = shape == 'bend' and extent in ('inner', 'outer')
            mode = self.relief_mode.currentData()
            if by_face:
                values[FLANGE_HEIGHT_DATUM] = extent
                legacy = (mode == 'none' and FLANGE_HEIGHT_DATUM in self.original
                          and FLANGE_PROJECTED_HEIGHT not in self.original
                          and self.fields['angle'].text().strip() == self.initial_text['angle'])
                if not legacy:
                    values[FLANGE_PROJECTED_HEIGHT] = True
            if to_plane:
                if (identity := self.target.currentData()) is None:
                    raise ValueError('Choose an earlier construction plane for the flange end.')
                values[FLANGE_TARGET_PLANE] = identity
            for key in keys:
                if to_plane and key == 'length':
                    continue
                text = self.fields[key].text().strip()
                if key in self.original and text == self.initial_text[key]:
                    values[key] = self.original[key]
                    continue
                try:
                    text = str(float(text.replace(',', '.')))
                except ValueError:
                    pass
                values[key] = text if key == 'angle' else length_expression(text, self.unit)
            if shape == 'bend' and not to_plane and mode != 'none':
                for key, entry in self.relief_fields.items():
                    text = entry.text().strip()
                    if key in self.original and text == self.relief_initial[key]:
                        values[key] = self.original[key]
                    else:
                        values[key] = length_expression(text.replace(',', '.'), self.unit)
                if mode == 'rounded':
                    values[RELIEF_MODE] = mode
            if self.original.get('base_cutouts', False):
                values['base_cutouts'] = True
            builder = {'bend': edge_flange_parameters, 'open': open_hem_parameters, 'closed':closed_hem_parameters, 'teardrop': teardrop_hem_parameters, 'rolled': rolled_hem_parameters}[shape]
            params = builder(self.side.currentData(), self.direction.currentData(), **values)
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


def open_sheet_edge_flange(owner, *, edit_id=None, start_hem=False):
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
    limit = graph.features.index(editing) if editing is not None else len(graph.features)
    target_planes = [(f'{index}. {feature.name}', feature.id)
                     for index, feature in enumerate(graph.features[:limit], 1)
                     if feature.kind == 'datum_plane' and isinstance(graph.results.get(feature.id), cad.Plane)]
    initial = editing.parameters if editing else dict(_DEFAULTS)
    if editing is None:
        if 'bend_radius' in base.parameters['rule']:
            initial['radius'] = base.parameters['rule']['bend_radius']
        if start_hem:
            initial.update(open_hem=True, gap=2.)
        try:
            initial['base_cutouts'] = has_base_cutouts(graph.results[base.input_id], base.parameters)
        except (KeyError, ValueError) as exc:
            owner.report_status(translate(str(exc)))
            return False
    if editing is None and (chosen := getattr(manager, 'selected_edge_indices', ())):
        edges = tuple(manager.current_part.edges())
        try:
            if len(chosen) != 1 or not 0 <= (index := next(iter(chosen))) < len(edges):
                raise ValueError('Select one complete straight outside edge of the flat sheet.')
            edge = edges[index]
            if not any(edge.is_same(candidate) for candidate in manager.current_part.solids()[-1].edges()):
                raise ValueError('Select one complete straight outside edge of the flat sheet.')
            initial['side'] = flat_edge_side(graph.results[base.input_id], base.parameters, edge)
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
                              rebuild, preview, translate, target_planes=target_planes)
    try:
        if run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None:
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
