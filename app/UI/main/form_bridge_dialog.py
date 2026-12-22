"""Docked preview for the exact bounded Form Plane Bridge command."""

from dataclasses import replace

from PySide6 import QtCore, QtWidgets

from UI.main.panel_inputs import run_viewport_tool
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.feature_graph import Feature
from UI.model.form_bridge import FORM_BRIDGE_KIND, UNION_TRANSVERSE, build_form_bridge
from UI.model.form_warped_bridge import WARPED_BRIDGE, CURVATURE_BRIDGE
from UI.model.form_plane import FORM_PLANE_KIND


def open_form_bridge(owner, *, edit_id=None):
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
    graph, part = manager.parametric_graph, manager.current_part
    if graph is None or manager.active_component_occurrence is not None:
        owner.report_status(tr('Open a root design with two active Form Planes.'))
        return False
    editing = graph.feature_step(edit_id) if edit_id is not None else None
    if edit_id is not None and (editing is None or editing.kind != FORM_BRIDGE_KIND or editing.suppressed):
        return False
    snapshot = graph.to_data()
    document = getattr(getattr(owner, 'documents', None), 'current', None)
    prefix = graph.before(editing.id) if editing else graph
    sources = [step for step in prefix.features if step.kind == FORM_PLANE_KIND and step.id in prefix.results]
    if len(sources) < 2:
        owner.report_status(tr('Open a root design with two active Form Planes.'))
        return False

    title = tr('Bridge Form Planes…')
    dialog = QtWidgets.QDialog(owner.window)
    dialog.setObjectName('formBridgeTool')
    dialog.setWindowTitle(title)
    layout = QtWidgets.QFormLayout(dialog)
    instructions = QtWidgets.QLabel(tr('Bridge the end of one Form Plane to the start of another along +U or +V. Both source planes stay unchanged.'))
    instructions.setWordWrap(True)
    layout.addRow(instructions)
    source_a, source_b = QtWidgets.QComboBox(), QtWidgets.QComboBox()
    source_a.setObjectName('formBridgeStart')
    source_b.setObjectName('formBridgeEnd')
    for step in sources:
        name = f'{step.name} · {step.id[:6]}'
        source_a.addItem(name, step.id)
        source_b.addItem(name, step.id)
    source_b.setCurrentIndex(1)
    if editing:
        source_a.setCurrentIndex(source_a.findData(editing.input_id))
        source_b.setCurrentIndex(source_b.findData(editing.parameters['end']))
    layout.addRow(tr('Start Form Plane'), source_a)
    layout.addRow(tr('End Form Plane'), source_b)
    direction = QtWidgets.QComboBox()
    direction.setObjectName('formBridgeDirection')
    direction.addItem('+U', 'u')
    direction.addItem('+V', 'v')
    if editing:
        direction.setCurrentIndex(direction.findData(editing.parameters.get('axis', 'u')))
    layout.addRow(tr('Bridge direction'), direction)
    refine = QtWidgets.QCheckBox(tr('Match different transverse station counts exactly'))
    refine.setObjectName('formBridgeMatchStations')
    refine.setChecked(bool(editing is not None and editing.parameters.get('refine_transverse')))
    layout.addRow(refine)
    union = QtWidgets.QCheckBox(tr('Combine transverse stations without a uniform grid'))
    union.setObjectName('formBridgeUnionStations')
    union.setChecked(bool(editing is not None and editing.parameters.get(UNION_TRANSVERSE)))
    layout.addRow(union)
    warped = QtWidgets.QCheckBox(tr('Bridge warped cage boundaries'))
    warped.setObjectName('formBridgeWarped')
    warped.setToolTip(tr('Match the actual 3D seam curves of both source cages and verify a fold-free combined projection.'))
    warped.setChecked(bool(editing is not None and editing.parameters.get(WARPED_BRIDGE)))
    layout.addRow(warped)
    curvature = QtWidgets.QCheckBox(tr('Match curvature at both ends'))
    curvature.setObjectName('formBridgeCurvature')
    curvature.setChecked(bool(editing is not None and editing.parameters.get(CURVATURE_BRIDGE)))
    layout.addRow(curvature)
    status = QtWidgets.QLabel()
    status.setWordWrap(True)
    status.setTextFormat(QtCore.Qt.PlainText)
    layout.addRow(status)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
    accept = buttons.button(QtWidgets.QDialogButtonBox.Ok)
    accept.setText(tr('Finish Bridge'))
    accept.setAutoDefault(False)
    buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
    layout.addRow(buttons)

    scene = getattr(owner, 'surface_body_scene', None)
    old_actor = None if editing is None or scene is None else scene.actors.get(editing.id)
    old_visible = old_actor is not None and bool(old_actor.GetVisibility())
    name = 'form-bridge-preview'
    candidate = None
    proposed = None

    def current(after=False):
        stable = (owner.action_manager is manager and manager.parametric_graph is graph and manager.current_part is part
                  and manager.active_component_occurrence is None and graph.to_data() == snapshot
                  and getattr(getattr(owner, 'documents', None), 'current', None) is document)
        return stable and (not after or owner._direct_model_allowed())

    def preview(*_):
        nonlocal proposed
        manager.plotter.remove_actor(name, render=False)
        accept.setEnabled(False)
        proposed = None
        curvature.setEnabled(warped.isChecked())
        try:
            if not current():
                raise ValueError('The model changed while editing the surface.')
            source = source_a.currentData()
            params = {'end': source_b.currentData()}
            if direction.currentData() == 'v':
                params['axis'] = 'v'
            if warped.isChecked():
                params[WARPED_BRIDGE] = True
                if curvature.isChecked():
                    params[CURVATURE_BRIDGE] = True
            elif union.isChecked():
                params[UNION_TRANSVERSE] = True
            elif refine.isChecked():
                params['refine_transverse'] = True
            feature = (Feature.create(tr('Form Bridge'), FORM_BRIDGE_KIND, params, source)
                       if editing is None else replace(editing, parameters=params, input_id=source))
            body = build_form_bridge(feature, prefix.features, prefix.results)
            manager.plotter.add_mesh(b123d_to_pro_mesh(body.face), name=name, color='#f4a62a',
                                     opacity=.6, pickable=False, reset_camera=False, render=False)
            proposed = feature
            accept.setEnabled(True)
            status.setText(tr('Exact bridge with matched second derivatives at both seams.')
                           if params.get(CURVATURE_BRIDGE) else tr('Exact bridge with matched tangent planes at both seams.'))
        except (ValueError, RuntimeError) as error:
            status.setText(tr(str(error)))
        manager.refresh_camera_clipping()
        manager.plotter.render()

    def finish():
        nonlocal candidate
        if proposed is None or not current():
            return
        try:
            draft = graph.inserting(len(graph.features), [proposed]) if editing is None else graph.replacing(proposed)
            if proposed.id not in draft.results or draft.blocked.keys() - graph.blocked.keys():
                raise ValueError(draft.blocked.get(proposed.id, 'A dependent feature would be unavailable.'))
            candidate = draft
            dialog.accept()
        except (ValueError, RuntimeError) as error:
            status.setText(tr(str(error)))

    buttons.accepted.connect(finish)
    buttons.rejected.connect(dialog.reject)
    source_a.currentIndexChanged.connect(preview)
    source_b.currentIndexChanged.connect(preview)
    direction.currentIndexChanged.connect(preview)
    def select_station_mode(active, *others):
        if active:
            for other in others:
                with QtCore.QSignalBlocker(other):
                    other.setChecked(False)
        preview()

    refine.toggled.connect(lambda checked: select_station_mode(checked, union, warped))
    union.toggled.connect(lambda checked: select_station_mode(checked, refine, warped))
    warped.toggled.connect(lambda checked: select_station_mode(checked, refine, union))
    curvature.toggled.connect(preview)
    try:
        if old_visible:
            old_actor.SetVisibility(False)
        preview()
        approved = run_viewport_tool(owner, dialog) == QtWidgets.QDialog.Accepted
    finally:
        manager.plotter.remove_actor(name, render=False)
        if old_visible:
            old_actor.SetVisibility(True)
        manager.refresh_camera_clipping()
        manager.plotter.render()
        dialog.deleteLater()
    if not approved or candidate is None or not current(after=True) or candidate.to_data() == graph.to_data():
        return False
    manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True)
    owner.report_status(tr('Form Bridge saved as an associative surface.'))
    return True
