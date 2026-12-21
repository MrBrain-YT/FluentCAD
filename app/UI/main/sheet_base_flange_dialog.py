"""Transactional Base Flange command and local Sheet Metal Rule controls."""

from PySide6 import QtCore, QtWidgets

from UI.main.panel_inputs import run_viewport_tool
from UI.model.component_graph import COMPONENT_CONTEXT_UNSUPPORTED
from UI.model.document_units import LENGTH_UNITS, length_expression
from UI.model.feature_graph import Feature
from UI.model.sheet_base_flange import BASE_FLANGE_KIND, SHEET_RULE_PRESETS, flange_parameters


class SheetBaseFlangeDialog(QtWidgets.QDialog):
    def __init__(self, source_name, unit, build_candidate, preview, *, parent=None,
                 initial=None, translate=lambda value: value):
        super().__init__(parent)
        self.unit, self.translate = unit, translate
        self.build_candidate, self.preview = build_candidate, preview
        self.candidate, self._accepted_values = None, None
        self.setWindowTitle(translate('Base Flange'))
        layout = QtWidgets.QFormLayout(self)
        source = QtWidgets.QLabel(source_name)
        source.setTextFormat(QtCore.Qt.PlainText)
        layout.addRow(translate('Profile'), source)

        self.preset = QtWidgets.QComboBox()
        self.preset.addItem(translate('Custom / saved rule'), None)
        for name, thickness in SHEET_RULE_PRESETS:
            self.preset.addItem(translate(name), (name, thickness))
        layout.addRow(translate('Sheet Metal Rule'), self.preset)
        self.rule_name = QtWidgets.QLineEdit()
        self.rule_name.setMaxLength(80)
        layout.addRow(translate('Rule name'), self.rule_name)
        self.thickness = QtWidgets.QLineEdit()
        self.thickness.setMaxLength(256)
        layout.addRow(f"{translate('Thickness')} ({unit})", self.thickness)
        self.bend_radius = QtWidgets.QLineEdit()
        self.bend_radius.setObjectName('sheetRuleBendRadius')
        self.bend_radius.setMaxLength(256)
        self.bend_radius.setPlaceholderText(translate('Optional'))
        layout.addRow(f"{translate('Default bend radius')} ({unit})", self.bend_radius)
        self.k_factor = QtWidgets.QLineEdit()
        self.k_factor.setObjectName('sheetRuleKFactor')
        self.k_factor.setMaxLength(32)
        self.k_factor.setPlaceholderText(translate('Optional'))
        layout.addRow(translate('Default K-factor'), self.k_factor)
        self.orientation = QtWidgets.QComboBox()
        for label, key in (('Side 1', 'normal'), ('Side 2', 'reverse'), ('Center', 'center')):
            self.orientation.addItem(translate(label), key)
        layout.addRow(translate('Orientation'), self.orientation)
        layout.addRow(translate('Operation'), QtWidgets.QLabel(translate('New Body')))
        note = QtWidgets.QLabel(translate('One closed sketch region; cutouts stay open. This creates a flat sheet body, not a bend.'))
        note.setWordWrap(True)
        layout.addRow(note)
        self.message = QtWidgets.QLabel()
        self.message.setTextFormat(QtCore.Qt.PlainText)
        self.message.setWordWrap(True)
        layout.addRow(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.buttons.addButton(translate('Preview'), QtWidgets.QDialogButtonBox.ActionRole).clicked.connect(self.update_preview)
        layout.addRow(self.buttons)
        self.resize(430, self.sizeHint().height())

        self._raw_thickness = initial['rule']['thickness'] if initial else SHEET_RULE_PRESETS[0][1]
        self._display_thickness = self.format_thickness(self._raw_thickness)
        self.thickness.setText(self._display_thickness)
        rule = initial['rule'] if initial else {}
        self._raw_radius = rule.get('bend_radius')
        self._display_radius = self.format_thickness(self._raw_radius) if self._raw_radius is not None else ''
        self.bend_radius.setText(self._display_radius)
        self.k_factor.setText(f"{rule['k_factor']:.12g}" if 'k_factor' in rule else '')
        self.rule_name.setText(initial['rule']['name'] if initial else SHEET_RULE_PRESETS[0][0])
        self.orientation.setCurrentIndex(self.orientation.findData(initial['orientation'] if initial else 'normal'))
        self.preset.setCurrentIndex(0 if initial else 1)
        self.preset.currentIndexChanged.connect(self._select_preset)
        self.rule_name.textChanged.connect(self.invalidate)
        self.thickness.textChanged.connect(self.invalidate)
        self.bend_radius.textChanged.connect(self.invalidate)
        self.k_factor.textChanged.connect(self.invalidate)
        self.orientation.currentIndexChanged.connect(self.invalidate)

    def format_thickness(self, value):
        if type(value) in (float, int):
            return f'{value / LENGTH_UNITS[self.unit]:.12g}'
        # Canonical literal text is in mm, while named expressions stay in
        # model units and are entered verbatim.
        try:
            return f'{float(value) / LENGTH_UNITS[self.unit]:.12g}'
        except ValueError:
            return value

    def _select_preset(self, _index):
        if (data := self.preset.currentData()) is not None:
            name, thickness = data
            self._raw_thickness, self._display_thickness = thickness, self.format_thickness(thickness)
            self.rule_name.setText(name)
            self.thickness.setText(self._display_thickness)

    def invalidate(self, *_):
        if self.candidate is not None:
            self.preview(None)
        self.candidate, self._accepted_values = None, None
        self.message.clear()

    def update_preview(self, checked=False, *, render=True):
        raw = self.thickness.text().strip()
        if raw == self._display_thickness:
            thickness = self._raw_thickness
        else:
            try:
                raw = str(float(raw.replace(',', '.')))
            except ValueError:
                pass
            thickness = length_expression(raw, self.unit)
        try:
            rule = {'name': self.rule_name.text().strip(), 'thickness': thickness}
            radius = self.bend_radius.text().strip()
            if radius:
                if radius == self._display_radius:
                    rule['bend_radius'] = self._raw_radius
                else:
                    try:
                        radius = str(float(radius.replace(',', '.')))
                    except ValueError:
                        pass
                    rule['bend_radius'] = length_expression(radius, self.unit)
            factor = self.k_factor.text().strip()
            if factor:
                try:
                    rule['k_factor'] = float(factor.replace(',', '.'))
                except ValueError as exc:
                    raise ValueError('K-factor must be between 0 and 1.') from exc
            values = (rule, self.orientation.currentData())
            if self.candidate is not None and values == self._accepted_values:
                return True
            self.candidate, tool = self.build_candidate(*values)
            self._accepted_values = values
            if render:
                self.preview(tool)
        except (ValueError, RuntimeError) as exc:
            self.candidate, self._accepted_values = None, None
            self.preview(None)
            self.message.setText(self.translate(str(exc)))
            return False
        self.message.clear()
        return True

    def accept(self):
        if self.update_preview(render=False):
            super().accept()


def open_sheet_base_flange(owner, *, edit_id=None):
    """Select a saved profile first, then open the exact Base Flange dialog."""
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    graph = manager.parametric_graph
    translate = getattr(getattr(owner, 'shell_language', None), 'text', lambda value: value)
    if getattr(manager, 'active_component_occurrence', None) is not None:
        owner.report_status(translate(COMPONENT_CONTEXT_UNSUPPORTED))
        return False
    if graph is None or graph.latest_solid is not manager.current_part:
        owner.report_status(translate('Base Flange requires the active parametric model.'))
        return False
    editing = None
    if edit_id is None:
        try:
            source_id, profile_key = owner._selected_saved_planar_profile(graph)
        except ValueError as exc:
            owner.report_status(translate(str(exc)))
            return False
        base_id = graph.latest_solid_id
    else:
        editing = next((feature for feature in graph.features
                        if feature.id == edit_id and feature.kind == BASE_FLANGE_KIND), None)
        if editing is None or edit_id not in graph.results:
            return False
        source_id = editing.input_id
        profile_key, base_id = (editing.parameters[k] for k in ('profile_key', 'base_id'))
    source = next(feature for feature in graph.features if feature.id == source_id)
    initial = editing.parameters if editing else None
    feature_id = editing.id if editing else Feature.create(translate('Base Flange'), BASE_FLANGE_KIND, {}, source_id).id

    baseline = owner._model_edit_baseline(manager, graph)
    plotter = manager.plotter

    def current():
        return (baseline() and manager.plotter is plotter
                and getattr(manager, 'active_component_occurrence', None) is None)

    def candidate(rule, orientation):
        if not current():
            raise ValueError('The model changed while editing the flange.')
        params = flange_parameters(profile_key, base_id, rule, orientation)
        feature = Feature(feature_id, editing.name if editing else translate('Base Flange'),
                          BASE_FLANGE_KIND, params, source_id, editing.suppressed if editing else False)
        result = graph.replacing(feature) if editing else graph.inserting(len(graph.features), [feature])
        return result, result.results[feature_id].solids()[-1]

    preview_actor = None

    def preview(shape):
        nonlocal preview_actor
        if preview_actor is None and shape is None:
            return
        if preview_actor is not None:
            if plotter.actors.get('sheet-base-flange-preview') is preview_actor:
                plotter.remove_actor(preview_actor, render=False)
            preview_actor = None
        if shape is not None and current():
            from UI.model.ModelConverter import b123d_to_pro_mesh
            mesh = b123d_to_pro_mesh(shape, .1, .2)
            preview_actor = plotter.add_mesh(mesh, name='sheet-base-flange-preview', pickable=False,
                                             reset_camera=False, render=False, color='#8bbdf2', opacity=.62)
            preview_actor.UseBoundsOff()
        plotter.render()

    dialog = SheetBaseFlangeDialog(source.name, manager.document_units, candidate, preview,
                                  parent=owner.window, initial=initial, translate=translate)
    try:
        if run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None:
            return False
        if not current() or not owner._direct_model_allowed():
            owner.report_status(translate('The model changed while editing the flange.'))
            return False
        if dialog.candidate.to_data() == graph.to_data():
            return False
        if manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True) is False:
            return False
    finally:
        preview(None)
        dialog.deleteLater()
    owner.report_status(translate('Base Flange created an exact flat sheet body.'))
    return True
