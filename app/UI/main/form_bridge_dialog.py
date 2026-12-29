"""Docked preview for the exact bounded Form Plane Bridge command."""

from dataclasses import replace

from PySide6 import QtCore, QtWidgets

from UI.main.bezier_control_pick import BezierControlPick
from UI.main.bezier_z_drag import project, viewport_ray
from UI.main.form_bridge_display_preview import FormBridgeDisplayPreview
from UI.main.form_display_shortcuts import FormDisplayShortcuts
from UI.main.form_bridge_quilt_preview import FormBridgeQuiltRejectionPreview
from UI.main.form_bridge_risk_preview import FormBridgeRiskPreview
from UI.main.form_bridge_seam_preview import FormBridgeCreasePreview, FormBridgeSeamPreview
from UI.main.panel_inputs import run_viewport_tool
from UI.model.feature_graph import Feature
from UI.model.form_bridge import FORM_BRIDGE_KIND, UNION_TRANSVERSE, build_form_bridge
from UI.model.form_bridge_crease_witnesses import reviewed_form_bridge_creases
from UI.model.form_bridge_output import FORM_BRIDGE_OUTPUT_KIND, build_form_bridge_output
from UI.model.form_bridge_quilt import FORM_BRIDGE_QUILT_KIND, FormQuiltRejected, sew_form_bridge_quilt
from UI.model.form_bridge_repair import review_form_bridge_repair
from UI.model.form_bridge_seams import reviewed_form_bridge_seams
from UI.model.form_bridge_boundary_pick import pick_form_bridge_boundary
from UI.model.form_transverse_crease_bridge import MIXED_DONOR_CREASE, TRANSVERSE_DONOR_CREASE
from UI.model.form_warped_bridge import WARPED_BRIDGE, CURVATURE_BRIDGE, DONOR_CREASE_BRIDGE, BridgeProjectionRisk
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

    outputs=tuple(step for step in graph.features if editing is not None and step.input_id==editing.id
                  and step.kind in (FORM_BRIDGE_OUTPUT_KIND, FORM_BRIDGE_QUILT_KIND))
    has_surface=any(step.kind==FORM_BRIDGE_OUTPUT_KIND for step in outputs)
    has_quilt=any(step.kind==FORM_BRIDGE_QUILT_KIND for step in outputs)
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
    display=QtWidgets.QComboBox()
    display.setObjectName('formBridgeDisplay')
    for key,label in (('box','Box Display'),('frame','Control Frame Display'),('smooth','Smooth Display')):
        display.addItem(tr(label),key)
    display.setCurrentIndex(2)
    display.setToolTip(tr('Show the bridge control net, the net and surface, or only the smooth surface. Alt+1, Alt+2, Alt+3.'))
    layout.addRow(tr('Bridge display'),display)
    legend=QtWidgets.QLabel()
    legend.setObjectName('formBridgeBoundaryLegend')
    legend.setWordWrap(True)
    legend.setTextFormat(QtCore.Qt.PlainText)
    legend.hide()
    layout.addRow(legend)
    crease_legend=QtWidgets.QLabel()
    crease_legend.setObjectName('formBridgeCreaseLegend')
    crease_legend.setWordWrap(True)
    crease_legend.setTextFormat(QtCore.Qt.PlainText)
    crease_legend.hide()
    layout.addRow(crease_legend)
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
    donor_crease = QtWidgets.QCheckBox(tr('Keep crease stations on the source forms'))
    donor_crease.setObjectName('formBridgeDonorCrease')
    donor_crease.setToolTip(tr('Keep the original crease stations in the bridge U or V coordinate and match the actual endpoint derivatives.'))
    donor_crease.setChecked(bool(editing is not None and editing.parameters.get(DONOR_CREASE_BRIDGE)))
    layout.addRow(donor_crease)
    transverse_crease = QtWidgets.QCheckBox(tr('Carry transverse creases across the bridge'))
    transverse_crease.setObjectName('formBridgeTransverseCrease')
    transverse_crease.setToolTip(tr('Keep the original transverse crease stations and the native slope change on both sides.'))
    transverse_crease.setChecked(bool(editing is not None and editing.parameters.get(TRANSVERSE_DONOR_CREASE)))
    layout.addRow(transverse_crease)
    mixed_crease = QtWidgets.QCheckBox(tr('Keep mixed U and V donor creases'))
    mixed_crease.setObjectName('formBridgeMixedCrease')
    mixed_crease.setToolTip(tr('Carry transverse folds through the bridge without adding new longitudinal folds inside it.'))
    mixed_crease.setChecked(bool(editing is not None and editing.parameters.get(MIXED_DONOR_CREASE)))
    layout.addRow(mixed_crease)
    finish_surface=QtWidgets.QCheckBox(tr('Create a linked exact surface for the bridge'))
    finish_surface.setObjectName('formBridgeFinishSurface')
    finish_surface.setChecked(has_surface)
    finish_surface.setEnabled(not has_surface and not has_quilt)
    finish_surface.setToolTip(tr('The bridge and both Form Planes remain editable in history.'))
    layout.addRow(finish_surface)
    finish_quilt=QtWidgets.QCheckBox(tr('Finish both Form Planes and bridge as an open quilt'))
    finish_quilt.setObjectName('formBridgeFinishQuilt')
    finish_quilt.setChecked(has_quilt)
    finish_quilt.setEnabled(not has_quilt)
    finish_quilt.setToolTip(tr('Create one open shell with the two original seams. The three source faces remain editable.'))
    layout.addRow(finish_quilt)
    status = QtWidgets.QLabel()
    status.setObjectName('formBridgeStatus')
    status.setWordWrap(True)
    status.setTextFormat(QtCore.Qt.PlainText)
    layout.addRow(status)
    repair=QtWidgets.QPushButton(tr('Preview tangent-only alternative'))
    repair.setObjectName('formBridgeRepairTangent')
    repair.setAutoDefault(False)
    repair.hide()
    layout.addRow(repair)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
    accept = buttons.button(QtWidgets.QDialogButtonBox.Ok)
    accept.setText(tr('Finish Bridge'))
    accept.setAutoDefault(False)
    buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
    layout.addRow(buttons)

    scene = getattr(owner, 'surface_body_scene', None)
    prior_ids=set() if editing is None else {editing.id,*(step.id for step in outputs)}
    temporarily_hidden={}
    display_preview=FormBridgeDisplayPreview(manager.plotter)
    seam_preview=FormBridgeSeamPreview(manager.plotter)
    crease_preview=FormBridgeCreasePreview(manager.plotter)
    risk_preview=FormBridgeRiskPreview(manager.plotter)
    quilt_rejection = FormBridgeQuiltRejectionPreview(manager.plotter)
    candidate = None
    proposed = None
    pointer = None
    repair_candidate = None

    def current(after=False):
        stable = (owner.action_manager is manager and manager.parametric_graph is graph and manager.current_part is part
                  and manager.active_component_occurrence is None and graph.to_data() == snapshot
                  and getattr(getattr(owner, 'documents', None), 'current', None) is document)
        return stable and (not after or owner._direct_model_allowed())

    def preview_cover(identities):
        if scene is None:
            return
        shown={key for key,_,visible in scene.visible_rows() if visible}
        for identity in set(temporarily_hidden)-identities:
            actor=temporarily_hidden.pop(identity)
            if identity in shown and scene.actors.get(identity) is actor:
                actor.SetVisibility(True)
        for identity in identities:
            actor=scene.actors.get(identity)
            if actor is not None and actor.GetVisibility():
                temporarily_hidden[identity]=actor
                actor.SetVisibility(False)

    def requested_output():
        if finish_quilt.isChecked():
            return None if has_quilt else FORM_BRIDGE_QUILT_KIND
        if finish_surface.isChecked() and not has_surface:
            return FORM_BRIDGE_OUTPUT_KIND
        return None

    def feature_for(source,end):
        params={'end':end}
        if direction.currentData()=='v':
            params['axis']='v'
        if warped.isChecked():
            params[WARPED_BRIDGE]=True
            if curvature.isChecked():
                params[CURVATURE_BRIDGE]=True
            if donor_crease.isChecked():
                params[DONOR_CREASE_BRIDGE]=True
            if transverse_crease.isChecked():
                params[TRANSVERSE_DONOR_CREASE]=True
            if mixed_crease.isChecked():
                params[MIXED_DONOR_CREASE]=True
        elif union.isChecked():
            params[UNION_TRANSVERSE]=True
        elif refine.isChecked():
            params['refine_transverse']=True
        return (Feature.create(tr('Form Bridge'),FORM_BRIDGE_KIND,params,source) if editing is None
                else replace(editing,parameters=params,input_id=source))

    def preview(*_):
        nonlocal proposed, candidate, repair_candidate
        candidate = None
        repair_candidate = None
        repair.hide()
        target=requested_output()
        accept.setText(tr({FORM_BRIDGE_OUTPUT_KIND:'Finish Bridge as Surface',
                           FORM_BRIDGE_QUILT_KIND:'Finish Bridge as Open Quilt'}.get(target,'Finish Bridge')))
        display_preview.clear()
        seam_preview.clear();legend.hide()
        crease_preview.clear();crease_legend.hide()
        risk_preview.clear()
        quilt_rejection.clear()
        accept.setEnabled(False)
        proposed = None
        curvature.setEnabled(warped.isChecked())
        donor_crease.setEnabled(warped.isChecked())
        transverse_crease.setEnabled(warped.isChecked())
        mixed_crease.setEnabled(warped.isChecked())
        feature = None
        quilt_operands = {}
        try:
            if not current():
                raise ValueError('The model changed while editing the surface.')
            feature=feature_for(source_a.currentData(),source_b.currentData())
            source=feature.input_id
            params=feature.parameters
            body = build_form_bridge(feature, prefix.features, prefix.results)
            sources_ids=(source,params['end'])
            start,end=(prefix.results[key] for key in sources_ids)
            if target == FORM_BRIDGE_OUTPUT_KIND:
                build_form_bridge_output(body,{})
            quilt=None
            covered=set(prior_ids)
            if finish_quilt.isChecked():
                first,last=(prefix.feature_step(key) for key in sources_ids)
                quilt_operands = {step.id: (step.name, face.face)
                                  for step, face in zip((first, feature, last), (start, body, end), strict=True)}
                quilt=sew_form_bridge_quilt(feature,(first,last),(start,body,end),prefix.results.get(first.input_id))
                covered.update(sources_ids)
                if scene is not None:
                    covered.update(output for output,members in scene.form_outputs.items()
                                   if len(members)==1 and members[0] in sources_ids)
            preview_cover(covered)
            seams=reviewed_form_bridge_seams(body,sources_ids,(start,end),direction.currentData())
            crease_witnesses = ()
            if TRANSVERSE_DONOR_CREASE in params or MIXED_DONOR_CREASE in params:
                crease_witnesses=reviewed_form_bridge_creases(body,sources_ids,(start,end),direction.currentData())
                locations=', '.join(f'{item.axis.upper()}={item.station:.6g}' for item in crease_witnesses)
                crease_legend.setText(tr('Yellow: continued creases ({stations}). Dots mark original source ends.').format(
                    stations=locations))
                crease_legend.show()
            crease_preview.show(crease_witnesses)
            display_preview.prepare(body,quilt)
            display_preview.show(display.currentData())
            seam_preview.show(seams)
            legend.setText(tr('Cyan: start {start}. Violet: end {end}. Arrows show matching direction along the seams.').format(
                start=seams[0].native_side,end=seams[1].native_side))
            legend.show()
            proposed = feature
            accept.setEnabled(True)
            status.setText(tr('Exact open quilt: three native faces and two complete seams.'
                              if quilt is not None else 'Exact bridge with matched second derivatives at both seams.'
                              if params.get(CURVATURE_BRIDGE) else 'Exact bridge with matched tangent planes at both seams.'))
        except (ValueError, RuntimeError) as error:
            preview_cover(prior_ids)
            display_preview.clear()
            seam_preview.clear();legend.hide()
            crease_preview.clear();crease_legend.hide()
            status.setText(quilt_rejection.show(error.issue, quilt_operands, tr)
                           if isinstance(error, FormQuiltRejected) and quilt_operands else tr(str(error)))
            if feature is not None:
                repair_candidate=review_form_bridge_repair(feature,prefix.features,prefix.results,rejected=error)
                if repair_candidate is not None:
                    region=tr({'start':'start surface','bridge':'bridge','end':'end surface'}[repair_candidate.piece])
                    status.setText(tr('Curvature matching was not verified at the {region}. A tangent-only alternative is available.').format(region=region))
                    repair.show()
                if isinstance(error,BridgeProjectionRisk):
                    source_step=prefix.feature_step(feature.input_id)
                    frame=prefix.results.get(source_step.input_id) if source_step.input_id is not None else None
                    diagnostic=risk_preview.show(error,frame,tr)
                    if diagnostic:
                        status.setText(status.text()+'\n'+diagnostic)
        manager.refresh_camera_clipping()
        manager.plotter.render()

    def finish():
        nonlocal candidate
        candidate = None
        if proposed is None or not current():
            return
        try:
            target=requested_output()
            label='Open quilt from {name}' if target==FORM_BRIDGE_QUILT_KIND else 'Surface from {name}'
            new_output=Feature.create(tr(label).format(name=proposed.name),target,{},proposed.id) if target else None
            if editing is None:
                steps=[proposed,new_output] if new_output is not None else [proposed]
                draft=graph.inserting(len(graph.features),steps)
            else:
                draft=graph.replacing(proposed) if proposed!=editing else graph
                if new_output is not None:
                    draft=draft.inserting(len(draft.features),[new_output])
            if (proposed.id not in draft.results or draft.blocked.keys()-graph.blocked.keys()
                    or new_output is not None and new_output.id not in draft.results
                    or any(issues.keys()-graph.link_issues.get(key,{}).keys()
                           for key,issues in draft.link_issues.items())):
                issue=draft.blocked.get(new_output.id) if new_output is not None else None
                raise ValueError(issue or draft.blocked.get(proposed.id,'A dependent feature would be unavailable.'))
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
        quilt_rejection.clear()
        manager.plotter.render()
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

    def preview_repair():
        if repair_candidate is None or not current():
            return
        # Changes the draft mode only. Finish still requires a fresh certified preview.
        curvature.setChecked(False)

    repair.clicked.connect(preview_repair)
    buttons.accepted.connect(finish)
    def update_display(*_):
        if proposed is None or not current():
            display_preview.clear()
        else:
            display_preview.show(display.currentData())
        manager.refresh_camera_clipping()
        manager.plotter.render()

    display.currentIndexChanged.connect(update_display)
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
    donor_crease.toggled.connect(lambda checked: select_station_mode(checked, transverse_crease, mixed_crease))
    transverse_crease.toggled.connect(lambda checked: select_station_mode(checked, donor_crease, mixed_crease))
    mixed_crease.toggled.connect(lambda checked: select_station_mode(checked, donor_crease, transverse_crease))
    def change_finish(checked, other):
        if checked and other.isEnabled():
            with QtCore.QSignalBlocker(other):
                other.setChecked(False)
        preview()

    finish_surface.toggled.connect(lambda checked:change_finish(checked,finish_quilt))
    finish_quilt.toggled.connect(lambda checked:change_finish(checked,finish_surface))
    for role,button in pick_controls.items():
        button.setEnabled(bool(displayed_sources()))
        if not button.isEnabled():
            button.setToolTip(tr('Viewport boundary picking is available in supported surface-only views. Use the lists here.'))
        button.toggled.connect(lambda checked,key=role:change_pick_role(key,checked))
    shortcuts=FormDisplayShortcuts(owner,dialog,display.setCurrentIndex)
    try:
        if all(button.isEnabled() for button in pick_controls.values()):
            pointer=BezierControlPick(manager.plotter,getattr(owner,'mouse_navigation',None),
                                      viewport_boundary,lambda _position:None,
                                      lambda _state,_position:None,lambda _state:None)
        preview_cover(prior_ids)
        preview()
        approved = run_viewport_tool(owner, dialog) == QtWidgets.QDialog.Accepted
    finally:
        shortcuts.close()
        if pointer is not None:
            pointer.close()
        display_preview.clear()
        seam_preview.clear()
        crease_preview.clear()
        risk_preview.clear()
        quilt_rejection.clear()
        preview_cover(set())
        manager.refresh_camera_clipping()
        manager.plotter.render()
        dialog.deleteLater()
    if not approved or candidate is None or not current(after=True) or candidate.to_data() == graph.to_data():
        return False
    if manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True) is False:
        return False
    added={step.kind for step in candidate.features if graph.feature_step(step.id) is None}
    owner.report_status(tr('Linked open quilt created. The three Form faces remain editable.'
                           if FORM_BRIDGE_QUILT_KIND in added else
                           'Linked surface created. The Form remains editable in history.'
                           if FORM_BRIDGE_OUTPUT_KIND in added else 'Form Bridge saved as an associative surface.'))
    return True
