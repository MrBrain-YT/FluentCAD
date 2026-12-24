"""Docked preview for the exact bounded Form Plane Bridge command."""

from dataclasses import replace

from PySide6 import QtCore, QtWidgets

from UI.main.bezier_control_pick import BezierControlPick
from UI.main.bezier_z_drag import project, viewport_ray
from UI.main.form_bridge_seam_preview import FormBridgeSeamPreview
from UI.main.panel_inputs import run_viewport_tool
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.feature_graph import Feature
from UI.model.form_bridge import FORM_BRIDGE_KIND, UNION_TRANSVERSE, build_form_bridge
from UI.model.form_bridge_seams import reviewed_form_bridge_seams
from UI.model.form_bridge_boundary_pick import pick_form_bridge_boundary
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
    pick_controls={}
    for role,combo,label in (('start',source_a,'Start Form Plane'),('end',source_b,'End Form Plane')):
        pick=QtWidgets.QPushButton(tr('Pick boundary'))
        pick.setObjectName('formBridgePick'+role.title())
        pick.setCheckable(True)
        row=QtWidgets.QHBoxLayout()
        row.addWidget(combo,1);row.addWidget(pick)
        layout.addRow(tr(label),row)
        pick_controls[role]=pick
    direction = QtWidgets.QComboBox()
    direction.setObjectName('formBridgeDirection')
    direction.addItem('+U', 'u')
    direction.addItem('+V', 'v')
    if editing:
        direction.setCurrentIndex(direction.findData(editing.parameters.get('axis', 'u')))
    layout.addRow(tr('Bridge direction'), direction)
    legend=QtWidgets.QLabel()
    legend.setObjectName('formBridgeBoundaryLegend')
    legend.setWordWrap(True)
    legend.setTextFormat(QtCore.Qt.PlainText)
    legend.hide()
    layout.addRow(legend)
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
    seam_preview=FormBridgeSeamPreview(manager.plotter)
    candidate = None
    proposed = None
    pointer = None

    def current(after=False):
        stable = (owner.action_manager is manager and manager.parametric_graph is graph and manager.current_part is part
                  and manager.active_component_occurrence is None and graph.to_data() == snapshot
                  and getattr(getattr(owner, 'documents', None), 'current', None) is document)
        return stable and (not after or owner._direct_model_allowed())

    def feature_for(source,end):
        params={'end':end}
        if direction.currentData()=='v':
            params['axis']='v'
        if warped.isChecked():
            params[WARPED_BRIDGE]=True
            if curvature.isChecked():
                params[CURVATURE_BRIDGE]=True
        elif union.isChecked():
            params[UNION_TRANSVERSE]=True
        elif refine.isChecked():
            params['refine_transverse']=True
        return (Feature.create(tr('Form Bridge'),FORM_BRIDGE_KIND,params,source) if editing is None
                else replace(editing,parameters=params,input_id=source))

    def preview(*_):
        nonlocal proposed
        manager.plotter.remove_actor(name, render=False)
        seam_preview.clear();legend.hide()
        accept.setEnabled(False)
        proposed = None
        curvature.setEnabled(warped.isChecked())
        try:
            if not current():
                raise ValueError('The model changed while editing the surface.')
            feature=feature_for(source_a.currentData(),source_b.currentData())
            source=feature.input_id
            params=feature.parameters
            body = build_form_bridge(feature, prefix.features, prefix.results)
            sources_ids=(source,params['end'])
            seams=reviewed_form_bridge_seams(body,sources_ids,tuple(prefix.results[key] for key in sources_ids),
                                            direction.currentData())
            manager.plotter.add_mesh(b123d_to_pro_mesh(body.face), name=name, color='#f4a62a',
                                     opacity=.6, pickable=False, reset_camera=False, render=False)
            seam_preview.show(seams)
            legend.setText(tr('Cyan: start {start}. Violet: end {end}. Arrows show matching direction along the seams.').format(
                start=seams[0].native_side,end=seams[1].native_side))
            legend.show()
            proposed = feature
            accept.setEnabled(True)
            status.setText(tr('Exact bridge with matched second derivatives at both seams.')
                           if params.get(CURVATURE_BRIDGE) else tr('Exact bridge with matched tangent planes at both seams.'))
        except (ValueError, RuntimeError) as error:
            manager.plotter.remove_actor(name,render=False)
            seam_preview.clear();legend.hide()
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

    def displayed_sources():
        # This bounded route never guesses ownership through an untracked
        # solid or imported display mesh. The lists remain available.
        if (scene is None or editing is not None or not isinstance(manager.plotter,QtWidgets.QWidget)
                or manager.current_part is not None or not current()):
            return ()
        if (meshes:=getattr(owner,'document_meshes',None)) is not None and meshes():
            return ()
        visible=scene.selection_sources(graph)
        if ({item.identity for item in visible}!={identity for identity,_,shown in scene.rows if shown}
                or not visible or len(visible)>24):
            return ()
        return visible

    def change_pick_role(role, checked):
        if not checked:
            preview()
            return
        for other,button in pick_controls.items():
            if other!=role:
                with QtCore.QSignalBlocker(button):
                    button.setChecked(False)
        side=('+' if role=='start' else '−')+direction.currentData().upper()
        status.setText(tr('Click the visible {side} boundary. The other side will not change.').format(side=side))

    def viewport_boundary(position):
        role=next((key for key,control in pick_controls.items() if control.isChecked()),None)
        if role is None or not current() or owner.panel_inputs.active_dialog is not dialog:
            return
        sources_now=displayed_sources()
        eligible=tuple(step.id for step in sources)
        displayed=tuple((item.identity,item.native) for item in sources_now)
        plotter=manager.plotter
        hit=pick_form_bridge_boundary(eligible,displayed,direction.currentData(),role,
                                      (position.x(),position.y()),
                                      project=lambda point:project(plotter,point),ray_at=lambda xy:viewport_ray(plotter,xy))
        if hit is None:
            status.setText(tr('No uniquely visible matching Bridge boundary. Keep the list selection or try another view.'))
            return
        witness=next(item for item in sources_now if item.identity==hit.source_id)
        if not witness.corresponds(scene.selection_source(graph,hit.source_id)):
            status.setText(tr('The displayed Bridge source changed. Pick again.'))
            return
        request=feature_for(hit.source_id,source_b.currentData()) if role=='start' else feature_for(
            source_a.currentData(),hit.source_id)
        try:
            body=build_form_bridge(request,prefix.features,prefix.results)
            end_id=request.parameters['end']
            ids=(request.input_id,end_id)
            seams=reviewed_form_bridge_seams(body,ids,tuple(prefix.results[key] for key in ids),direction.currentData())
            boundary=seams[0 if role=='start' else 1]
            if (boundary.source_id,boundary.native_side)!=(hit.source_id,hit.native_side):
                raise ValueError('The selected Bridge boundary could not be verified.')
        except (ValueError,RuntimeError) as error:
            status.setText(tr(str(error)))
            return
        combo=source_a if role=='start' else source_b
        with QtCore.QSignalBlocker(pick_controls[role]),QtCore.QSignalBlocker(combo):
            pick_controls[role].setChecked(False)
            combo.setCurrentIndex(combo.findData(hit.source_id))
        preview()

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
    for role,button in pick_controls.items():
        button.setEnabled(bool(displayed_sources()))
        if not button.isEnabled():
            button.setToolTip(tr('Viewport boundary picking is available in supported surface-only views. Use the lists here.'))
        button.toggled.connect(lambda checked,key=role:change_pick_role(key,checked))
    try:
        if all(button.isEnabled() for button in pick_controls.values()):
            pointer=BezierControlPick(manager.plotter,getattr(owner,'mouse_navigation',None),
                                      viewport_boundary,lambda _position:None,
                                      lambda _state,_position:None,lambda _state:None)
        if old_visible:
            old_actor.SetVisibility(False)
        preview()
        approved = run_viewport_tool(owner, dialog) == QtWidgets.QDialog.Accepted
    finally:
        if pointer is not None:
            pointer.close()
        manager.plotter.remove_actor(name, render=False)
        seam_preview.clear()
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
