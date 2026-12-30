"""Repair Body reports saved bridge/quilt findings without any model edit."""
from dataclasses import replace

from PySide6 import QtCore, QtWidgets

from UI.main.form_body_marks_preview import FormBodyMarksPreview
from UI.main.form_bridge_quilt_preview import FormBridgeQuiltRejectionPreview, tolerance_caption, tolerance_row
from UI.main.form_bridge_risk_preview import FormBridgeRiskPreview
from UI.main.form_plane_risk_preview import FormPlaneRiskPreview
from UI.main.panel_inputs import run_viewport_tool
from UI.model.form_body_preflight import FORM_BODY_PREFLIGHT_KINDS, inspect_form_body

from UI.model.form_box import FORM_BOX_KIND
from UI.model.form_box_solid_output import FORM_BOX_SOLID_KIND, editable_source_of_finished_form
from UI.model.form_bridge import FORM_BRIDGE_KIND
from UI.model.form_bridge_output import FORM_BRIDGE_OUTPUT_KIND
from UI.model.form_bridge_chain import FORM_BRIDGE_CHAIN_KIND
from UI.model.form_chain_surface import FORM_CHAIN_SHELL_KIND
from UI.model.form_plane import FORM_PLANE_KIND, FormPlaneProjectionError
from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND
from UI.model.form_plane_mosaic import FORM_MOSAIC_KIND
from UI.model.form_t_junction import FORM_T_JUNCTION_KIND,t_finding_path


_ORIGINAL_EDITORS = {
    FORM_PLANE_KIND: 'open_form_plane',
    FORM_BRIDGE_KIND: 'open_form_bridge',
    FORM_BOX_KIND: 'open_form_box',
}


def _original_edit_owners(graph, report, finding_index):
    """Offer explicitly identified editable originals, never the derived shell."""
    if report is None or report.passed:
        return ()
    if 0 <= finding_index < len(report.findings):
        finding = report.findings[finding_index]
        owners = (*finding.features, *(side.feature_id for side in finding.boundaries))
    elif not report.findings:
        issue = report.issue
        owners = (*issue.features, *(side.feature_id for side in issue.boundaries))
    else:
        # The aggregate row has multiple separate diagnoses; focus one first.
        return ()
    known = {*report.source_ids, report.feature_id}
    return tuple(step for key in dict.fromkeys(owners) if key in known
                 and (step := graph.feature_step(key)) is not None
                 and step.kind in _ORIGINAL_EDITORS and not step.suppressed
                 and key in graph.results and key not in graph.blocked)


def open_form_body_preflight(owner, *, feature_id=None):
    if not owner._direct_model_allowed():
        return False
    manager=owner.action_manager
    tr=getattr(getattr(owner,'shell_language',None),'text',str)
    graph=manager.parametric_graph
    if graph is None or manager.active_component_occurrence is not None:
        owner.report_status(tr('Activate Root and choose a supported Form feature.'))
        return False
    choices=[(index,step) for index,step in enumerate(graph.features,1)
             if not step.suppressed and step.kind in FORM_BODY_PREFLIGHT_KINDS]
    if not choices or feature_id is not None and not any(step.id==feature_id for _,step in choices):
        owner.report_status(tr('Choose an active supported Form feature to inspect.'))
        return False
    current=owner._model_edit_baseline(manager,graph)
    dialog=QtWidgets.QDialog(owner.window)
    dialog.setObjectName('formBodyPreflightTool')
    dialog.setWindowTitle(tr('Repair Body…'))
    layout=QtWidgets.QFormLayout(dialog)
    instructions=QtWidgets.QLabel(tr('Check an editable Form or inspect its saved result. This check does not change the model.'))
    instructions.setWordWrap(True)
    layout.addRow(instructions)
    selector=QtWidgets.QComboBox()
    selector.setObjectName('formBodyPreflightFeature')
    for index,step in choices:
        selector.addItem(f'{index}. {step.name}',step.id)
    selector.setCurrentIndex(len(choices)-1 if feature_id is None else selector.findData(feature_id))
    layout.addRow(tr('Form feature'),selector)
    origin_note=QtWidgets.QLabel()
    origin_note.setObjectName('formBodyPreflightOriginalSource')
    origin_note.setWordWrap(True)
    origin_note.setTextFormat(QtCore.Qt.PlainText)
    layout.addRow(origin_note)
    finding_selector=QtWidgets.QComboBox()
    finding_selector.setObjectName('formBodyPreflightFinding')
    finding_label=QtWidgets.QLabel(tr('Measured problem'))
    layout.addRow(finding_label,finding_selector)
    status=QtWidgets.QLabel()
    status.setObjectName('formBodyPreflightResult')
    status.setWordWrap(True)
    status.setTextFormat(QtCore.Qt.PlainText)
    layout.addRow(status)
    source_picker = QtWidgets.QComboBox()
    source_picker.setObjectName('formBodyPreflightEditOwner')
    source_label = QtWidgets.QLabel(tr('Original feature to edit'))
    source_label.setBuddy(source_picker)
    layout.addRow(source_label, source_picker)
    open_editor = QtWidgets.QPushButton(tr('Open Original Form Editor'))
    open_editor.setObjectName('formBodyPreflightOpenOriginal')
    open_editor.setAutoDefault(False)
    layout.addRow(open_editor)
    buttons=QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
    buttons.button(QtWidgets.QDialogButtonBox.Close).setText(tr('Close'))
    buttons.rejected.connect(dialog.reject)
    layout.addRow(buttons)
    quilt=FormBridgeQuiltRejectionPreview(manager.plotter)
    risk=FormBridgeRiskPreview(manager.plotter)
    plane_risk=FormPlaneRiskPreview(manager.plotter)
    marks=FormBodyMarksPreview(manager.plotter)

    report=None
    requested_editor = None

    def clear():
        quilt.clear()
        risk.clear()
        plane_risk.clear()
        marks.clear()

    def stable():
        return current() and manager.active_component_occurrence is None

    def current_owners():
        if not stable():
            return ()
        if report is not None and report.saved_geometry and 0 <= finding_selector.currentIndex() - 1 < len(report.findings):
            if report.findings[finding_selector.currentIndex() - 1].kind == 'face':
                # A defect in the saved face is not a defect in the separately authored original.
                return ()
        if report is not None and (report.inspected_kind == FORM_CHAIN_SHELL_KIND
                                   or (report.inspected_kind in (FORM_MOSAIC_KIND,FORM_T_JUNCTION_KIND) and report.saved_geometry)):
            # These measured edges belong to the separate ordinary copy, not
            # to the editable chart that supplies the owner's readable name.
            return ()
        if report is not None and report.inspected_kind == FORM_BOX_SOLID_KIND:
            # Even a failed inspection may not offer an editor against
            # mutated output stock. Rollback is the explicit next action.
            try:
                source_id = editable_source_of_finished_form(graph, report.feature_id, manager.current_part)
            except (ValueError, RuntimeError):
                return ()
            source = graph.feature_step(source_id)
            return () if source is None else (source,)
        return _original_edit_owners(graph, report, finding_selector.currentIndex() - 1)

    def update_editor_button():
        eligible = {step.id for step in current_owners()}
        open_editor.setEnabled(source_picker.currentData() in eligible)

    def update_edit_choices():
        owners = current_owners()
        with QtCore.QSignalBlocker(source_picker):
            source_picker.clear()
            if len(owners) > 1:
                source_picker.addItem(tr('Choose an original feature'), None)
            for original in owners:
                source_picker.addItem(original.name, original.id)
        source_label.setVisible(bool(owners))
        source_picker.setVisible(bool(owners))
        open_editor.setVisible(bool(owners))
        update_editor_button()

    def request_edit():
        nonlocal requested_editor
        identity = source_picker.currentData()
        original = next((step for step in current_owners() if step.id == identity), None)
        if original is None:
            display_finding()
            return
        requested_editor = original.id, _ORIGINAL_EDITORS[original.kind]
        dialog.accept()

    def display_finding(*_):
        clear()
        if not stable() or report is None:
            status.setText(tr('The model changed while checking the Form body. Close and reopen the check.'))
            finding_selector.setEnabled(False)
        elif report.passed:
            message=tr({
                FORM_BOX_KIND: 'Saved Form Box checked: six native faces, twelve closed seams and verified volume.',
                FORM_BOX_SOLID_KIND: 'Finished solid checked against its original Form: six native faces, twelve closed seams and verified volume.',
                FORM_PLANE_KIND: 'Form Plane checked before conversion: one native spline face with four verified sides.',
                FORM_PLANE_OUTPUT_KIND: 'Saved Form surface checked: one independent native face that matches its authored chart.',
                FORM_BRIDGE_OUTPUT_KIND: 'Saved Form Bridge surface checked: one independent face with four verified sides and corners.',
            }.get(report.inspected_kind,
                  'Saved quilt checked: three native faces, two shared seams and eight free sides.'
                  if report.shell_checked else
                  'Bridge checked before conversion: three native faces can form an open quilt.'))
            if report.inspected_kind == FORM_BRIDGE_CHAIN_KIND:
                faces = len(report.source_ids)
                message = tr('Saved Form chain checked: {faces} original faces, {seams} shared seams and {free} free sides.').format(
                    faces=faces, seams=faces - 1, free=2 * faces + 2)
            if report.inspected_kind == FORM_MOSAIC_KIND:
                mosaic=graph.results.get(report.feature_id)
                faces=len(report.operands)
                free=len(mosaic.free_edges)
                seams=len(mosaic.shell.edges())-free
                message=tr('Saved Form mosaic checked: {faces} verified charts, {seams} shared seams and {free} free sides.').format(
                    faces=faces,seams=seams,free=free)
            if report.inspected_kind == FORM_T_JUNCTION_KIND:
                shell=graph.results[report.feature_id]
                message=tr('Saved Form T junction checked: {faces} verified charts, {seams} shared seams and {free} free sides.').format(
                    faces=len(shell.source_faces),seams=len(shell.shell.edges())-len(shell.free_edges),free=len(shell.free_edges))
            if report.inspected_kind == FORM_CHAIN_SHELL_KIND:
                faces = len(report.operands)
                message = tr('Linked ordinary Form shell checked: {faces} verified faces, {seams} shared seams and {free} open edges.').format(
                    faces=faces, seams=faces - 1, free=2 * faces + 2)
            status.setText(message)
        elif report.inspected_kind==FORM_T_JUNCTION_KIND and report.saved_geometry:
            # The long finished chart has five edges; its two seam atoms must
            # never be highlighted as the original entire four-sided donor.
            shell=graph.results.get(report.feature_id);operands={key:(name,face) for key,name,face in report.operands}
            index=finding_selector.currentIndex()-1
            selected=(report.findings[index],) if 0<=index<len(report.findings) else report.findings
            witness=selected[0].issue(tolerance_caption(selected[0],tr)) if 0<=index<len(report.findings) else report.issue
            face_owners=tuple(key for finding in selected if finding.kind=='face' for key in finding.features)
            message=quilt.show(replace(witness,boundaries=()),operands,tr,saved_result=True,face_owners=face_owners)
            paths=tuple(path for finding in selected if (path:=t_finding_path(shell,finding)))
            points=tuple(finding.point for finding in selected if finding.point is not None)
            marks.show(replace(report,points=points,paths=paths))
            if paths:
                names=tuple(dict.fromkeys(f'{operands[side.feature_id][0]} ({side.side.upper()})' for finding in selected
                                         for side in finding.boundaries if side.feature_id in operands))
                message+='\n'+tr('Highlighted exact saved T junction segments: {sides}.').format(sides=', '.join(names))
            status.setText(message)
        else:
            operands={key:(name,face) for key,name,face in report.operands}
            saved_result = report.saved_geometry or report.inspected_kind == FORM_BRIDGE_OUTPUT_KIND
            index=finding_selector.currentIndex()-1
            if report.inspected_kind in (FORM_PLANE_OUTPUT_KIND, FORM_BRIDGE_OUTPUT_KIND):
                witness = report.findings[index] if 0 <= index < len(report.findings) else report.issue
                owners = (*witness.features, *(side.feature_id for side in witness.boundaries))
                saved_result = bool(owners) and all(owner == report.feature_id for owner in owners)
            if 0 <= index < len(report.findings):
                finding=report.findings[index]
                message=quilt.show(finding.issue(tolerance_caption(finding,tr)),operands,tr,
                                   saved_result=saved_result,
                                   face_owners=finding.features if finding.kind == 'face' else ())
                marks.show(replace(report,points=() if finding.point is None else (finding.point,),paths=()))
            else:
                face_owners = tuple(owner for finding in report.findings if finding.kind == 'face'
                                    for owner in finding.features)
                message=quilt.show(report.issue,operands,tr,saved_result=saved_result,face_owners=face_owners)
                if report.unavailable_names:
                    message += '\n' + tr('Unavailable Form members: {members}.').format(
                        members=', '.join(report.unavailable_names))
                if report.projection_risk is not None:
                    overlay=plane_risk if isinstance(report.projection_risk,FormPlaneProjectionError) else risk
                    witness=overlay.show(report.projection_risk,report.support,tr)
                    if witness:
                        message+='\n'+witness
                marks.show(report)
                if report.cage_bounds:
                    x,y,z=report.cage_bounds
                    message+='\n'+tr('Unverified cage bounds: X {x:.3f}, Y {y:.3f}, Z {z:.3f}. The highlighted edges do not prove a fold.').format(
                        x=x,y=y,z=z)
            status.setText(message)
        update_edit_choices()
        manager.plotter.render()

    def update(*_):
        nonlocal report
        report=inspect_form_body(graph,selector.currentData()) if stable() else None
        source = None
        if report is not None and report.inspected_kind == FORM_BOX_SOLID_KIND and report.source_ids:
            source = graph.feature_step(report.source_ids[0])
        origin_note.setVisible(source is not None)
        origin_note.setText(tr('Original editable Form: {name}').format(name=source.name) if source is not None else '')
        found=() if report is None else report.findings
        with QtCore.QSignalBlocker(finding_selector):
            finding_selector.clear()
            finding_selector.setEnabled(bool(found))
            if found:
                operands={key:(name,face) for key,name,face in report.operands}
                finding_selector.addItem(tr('All measured problems'))
                for finding in found:
                    finding_selector.addItem(tolerance_row(finding,operands,tr))
        finding_label.setVisible(bool(found))
        finding_selector.setVisible(bool(found))
        display_finding()

    source_picker.currentIndexChanged.connect(update_editor_button)
    open_editor.clicked.connect(request_edit)
    finding_selector.currentIndexChanged.connect(display_finding)
    selector.currentIndexChanged.connect(update)
    try:
        update()
        approved = run_viewport_tool(owner,dialog) == QtWidgets.QDialog.Accepted
    finally:
        clear()
        manager.plotter.render()
        dialog.deleteLater()
    if approved and requested_editor is not None:
        if not stable() or not owner._direct_model_allowed():
            owner.report_status(tr('The model changed while checking the Form body. Close and reopen the check.'))
            return False
        identity, method = requested_editor
        getattr(owner, method)(edit_id=identity)
    return True
