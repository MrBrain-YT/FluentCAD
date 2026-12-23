"""A reviewed New Body thickness for an exact, extruded polygon shell."""
from dataclasses import replace
from uuid import uuid4

from PySide6 import QtCore, QtWidgets

from UI.main.offset_surface_dialog import _ReviewedSurfaceDistance
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.axial_open_wall import OPEN_AXIAL_WALL_MODE
from UI.model.axial_surface_wall import AXIAL_WALL_KIND, axial_wall_family
from UI.model.axial_wall_boolean import axial_wall_operation, axial_wall_preview
from UI.model.document_units import LENGTH_UNITS
from UI.model.feature_graph import Feature


class AxialSurfaceWallDialog(_ReviewedSurfaceDistance):
    title = 'Thicken Extruded Shell'
    distance_label = 'Thickness'
    description = 'Build an exact mitered wall. The original surface shell is kept.'

    def __init__(self, build, unit, name, initial, side, parent, *, open_chain=False, targets=(), operation="new_body", target=None, **kwargs):
        super().__init__(build, unit, name, initial, parent, **kwargs)
        self.distance.setObjectName('axialShellThickness')
        self.side = QtWidgets.QComboBox()
        self.side.setObjectName('axialShellWallSide')
        choices = (('Right of chain' if open_chain else 'Outward', 'outward'),
                   ('Left of chain' if open_chain else 'Inward', 'inward'), ('Symmetric', 'symmetric'))
        for value, key in choices:
            self.side.addItem(self.translate(value), key)
        self.side.setCurrentIndex(self.side.findData(side))
        self.layout().insertRow(2, self.translate('Direction'), self.side)
        self.operation = QtWidgets.QComboBox()
        self.operation.setObjectName('axialShellWallOperation')
        self.operation.addItem(self.translate('New Body'), 'new_body')
        if targets:
            self.operation.addItem(self.translate('Join'), 'join')
            self.operation.addItem(self.translate('Cut'), 'cut')
        self.operation.setCurrentIndex(self.operation.findData(operation))
        self.target = QtWidgets.QComboBox()
        self.target.setObjectName('axialShellWallBody')
        self.target.addItem(self.translate('Choose target body…'), None)
        for identity, label in targets:
            self.target.addItem(label, identity)
        if target is not None:
            self.target.setCurrentIndex(self.target.findData(target))
        self.layout().insertRow(3, self.translate('Operation'), self.operation)
        self.layout().insertRow(4, self.translate('Target Body'), self.target)
        self.side.currentIndexChanged.connect(self._clear_review_for_choice)
        self.target.currentIndexChanged.connect(self._clear_review_for_choice)
        self.operation.currentIndexChanged.connect(self._clear_review_for_choice)
        self._clear_review_for_choice(0)

    @QtCore.Slot(int)
    def _clear_review_for_choice(self, _index):
        self.layout().setRowVisible(self.target, self.operation.currentData() != 'new_body')
        self._invalidate('')

    def _value(self):
        operation = self.operation.currentData()
        target = self.target.currentData() if operation != 'new_body' else None
        if operation != 'new_body' and target is None:
            raise ValueError('Choose one named solid for this shell wall operation.')
        return super()._value(), self.side.currentData(), operation, target


def open_axial_surface_wall(owner, *, shell_id=None, edit_id=None):
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    graph = manager.parametric_graph
    if graph is None or graph.latest_solid is not manager.current_part:
        return False
    tr = getattr(getattr(owner, 'shell_language', None), 'text', lambda value: value)
    settings = {'base_id': graph.latest_solid_id, 'thickness': LENGTH_UNITS[manager.document_units], 'side': 'outward'}
    editing = graph.feature_step(edit_id) if edit_id is not None else None
    if edit_id is not None:
        if editing is None or editing.kind != AXIAL_WALL_KIND or edit_id not in graph.results:
            return False
        shell_id, settings = editing.input_id, editing.parameters
    try:
        section = axial_wall_family(graph.results.get(shell_id))
    except (ValueError, RuntimeError) as exc:
        owner.report_status(tr(str(exc)))
        return False
    if editing is None and section is not None:
        settings = dict(settings, section=section)
    elif editing is not None:
        # A general closed wall may survive becoming convex, but an open
        # recipe must not switch to different side semantics after editing.
        if (settings.get('section') == OPEN_AXIAL_WALL_MODE) != (section == OPEN_AXIAL_WALL_MODE):
            return False
    authored = editing if editing is not None else Feature.create(tr('Thicken Extruded Shell'), AXIAL_WALL_KIND,
                                                                   settings, shell_id)
    fresh = owner._model_edit_baseline(manager, graph)
    plotter = manager.plotter
    stock = graph.results.get(settings['base_id'])
    names = graph.body_names.get(settings['base_id'], ())
    bodies = tuple(stock.solids()) if stock is not None else ()
    browser = getattr(owner, 'model_browser', None)
    labels = browser._resolved_body_labels(bodies, names) if browser is not None and bodies else {}
    targets = []
    for index, name in enumerate(names[:len(bodies)]):
        if isinstance(name, str) and names.count(name) == 1:
            display = tr('Body {index}').format(index=index+1)
            custom = labels.get(index, {}).get('name')
            targets.append((name, f'{custom} ({display})' if custom else display))
    operation, target = axial_wall_operation(settings)
    preview_name = f'axial-shell-wall-preview-{uuid4().hex}'
    actor = None

    def current():
        return fresh() and manager.plotter is plotter

    def candidate(values):
        if not current():
            raise ValueError('The model changed while editing the surface.')
        thickness, side, op, body = values
        params = {k: v for k, v in settings.items() if k not in ('target_body', 'operation')}
        params.update(thickness=thickness, side=side)
        if op != 'new_body':
            params.update(operation=op, target_body=body)
        step = replace(authored, parameters=params)
        draft = graph.replacing(step) if editing is not None else graph.inserting(len(graph.features), [step])
        result = draft.results.get(step.id)
        if result is None or not result.solids():
            raise ValueError(draft.blocked.get(step.id) or 'Could not build a single exact hollow surface wall.')
        return draft

    def preview(draft):
        nonlocal actor
        if actor is not None and plotter.actors.get(preview_name) is actor:
            plotter.remove_actor(actor, render=False)
        actor = None
        try:
            if draft is not None and current():
                step = draft.feature_step(authored.id)
                change = axial_wall_preview(draft.results[authored.id], stock, names, step.parameters)
                mesh = b123d_to_pro_mesh(change)
                op, _ = axial_wall_operation(step.parameters)
                color = '#ef786e' if op == 'cut' else '#f4a62a'
                actor = plotter.add_mesh(mesh, name=preview_name, color=color, opacity=.65,
                                         pickable=False, reset_camera=False, render=False)
                actor.UseBoundsOff()
        finally:
            plotter.render()

    dialog = AxialSurfaceWallDialog(candidate, manager.document_units, graph.feature_name(shell_id),
                                    settings['thickness'], settings['side'], owner.window,
                                    current=current, preview=preview, translate=tr,
                                    open_chain=section == OPEN_AXIAL_WALL_MODE, targets=targets,
                                    operation=operation, target=target)
    try:
        if owner.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None:
            return False
        if not current() or not owner._direct_model_allowed():
            owner.report_status(tr('The model changed while editing the surface.'))
            return False
        if dialog.candidate.to_data() == graph.to_data():
            return False
        selected_operation, _ = axial_wall_operation(dialog.candidate.feature_step(authored.id).parameters)
        if manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True) is False:
            return False
    finally:
        dialog.clear_review()
        dialog.deleteLater()
    if selected_operation == 'cut':
        summary = 'Cut the selected solid with the wall and kept the source shell.'
    elif selected_operation == 'join':
        summary = 'Joined the wall to the selected solid and kept the source shell.'
    else:
        summary = ('Created one capped wall and kept the source shell.' if section == OPEN_AXIAL_WALL_MODE
                   else 'Created one hollow solid and kept the source shell.')
    owner.report_status(tr(summary))
    return True
