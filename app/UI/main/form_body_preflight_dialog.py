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
from UI.model.form_bridge_chain import FORM_BRIDGE_CHAIN_KIND
from UI.model.form_plane import FORM_PLANE_KIND, FormPlaneProjectionError
from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND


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
    finding_selector=QtWidgets.QComboBox()
    finding_selector.setObjectName('formBodyPreflightFinding')
    finding_label=QtWidgets.QLabel(tr('Measured problem'))
    layout.addRow(finding_label,finding_selector)
    status=QtWidgets.QLabel()
    status.setObjectName('formBodyPreflightResult')
    status.setWordWrap(True)
    status.setTextFormat(QtCore.Qt.PlainText)
    layout.addRow(status)
    buttons=QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
    buttons.button(QtWidgets.QDialogButtonBox.Close).setText(tr('Close'))
    buttons.rejected.connect(dialog.reject)
    layout.addRow(buttons)
    quilt=FormBridgeQuiltRejectionPreview(manager.plotter)
    risk=FormBridgeRiskPreview(manager.plotter)
    plane_risk=FormPlaneRiskPreview(manager.plotter)
    marks=FormBodyMarksPreview(manager.plotter)

    report=None

    def clear():
        quilt.clear()
        risk.clear()
        plane_risk.clear()
        marks.clear()

    def stable():
        return current() and manager.active_component_occurrence is None

    def display_finding(*_):
        clear()
        if not stable() or report is None:
            status.setText(tr('The model changed while checking the Form body. Close and reopen the check.'))
            finding_selector.setEnabled(False)
        elif report.passed:
            message=tr({
                FORM_BOX_KIND: 'Saved Form Box checked: six native faces, twelve closed seams and verified volume.',
                FORM_PLANE_KIND: 'Form Plane checked before conversion: one native spline face with four verified sides.',
                FORM_PLANE_OUTPUT_KIND: 'Saved Form surface checked: one independent native face that matches its authored chart.',
            }.get(report.inspected_kind,
                  'Saved quilt checked: three native faces, two shared seams and eight free sides.'
                  if report.shell_checked else
                  'Bridge checked before conversion: three native faces can form an open quilt.'))
            if report.inspected_kind == FORM_BRIDGE_CHAIN_KIND:
                faces = len(report.source_ids)
                message = tr('Saved Form chain checked: {faces} original faces, {seams} shared seams and {free} free sides.').format(
                    faces=faces, seams=faces - 1, free=2 * faces + 2)
            status.setText(message)
        else:
            operands={key:(name,face) for key,name,face in report.operands}
            index=finding_selector.currentIndex()-1
            if 0 <= index < len(report.findings):
                finding=report.findings[index]
                message=quilt.show(finding.issue(tolerance_caption(finding,tr)),operands,tr)
                marks.show(replace(report,points=() if finding.point is None else (finding.point,),paths=()))
            else:
                message=quilt.show(report.issue,operands,tr)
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
        manager.plotter.render()

    def update(*_):
        nonlocal report
        report=inspect_form_body(graph,selector.currentData()) if stable() else None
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

    finding_selector.currentIndexChanged.connect(display_finding)
    selector.currentIndexChanged.connect(update)
    try:
        update()
        run_viewport_tool(owner,dialog)
    finally:
        clear()
        manager.plotter.render()
        dialog.deleteLater()
    return True
