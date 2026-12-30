"""Review and commit an exact linked ordinary solid without duplicating the Form."""
from PySide6 import QtCore, QtWidgets

from UI.main.panel_inputs import run_viewport_tool
from UI.model.direct_document_mode import direct_document_root
from UI.model.feature_graph import Feature
from UI.model.form_box import FORM_BOX_KIND, native_form_box_volume
from UI.model.form_box_solid_output import FORM_BOX_SOLID_KIND


TITLE = 'Finish Form Box as Solid…'
ACTIVE_BOX = 'Make the original shared-cage Form Box the active visible solid to finish it.'
STALE_BOX = 'The active Form Box changed. Review it again before finishing.'


def open_finish_form_box_solid(owner):
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    graph = manager.parametric_graph
    tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
    if graph is None or manager.active_component_occurrence is not None or direct_document_root(graph) is not None:
        owner.report_status(tr(ACTIVE_BOX))
        return False

    original_id = graph.latest_solid_id
    original = graph.feature_step(original_id)
    body_id = f'body:{original_id}'
    names = graph.body_names.get(original_id, ())
    browser = owner.model_browser
    if (original is None or original.kind != FORM_BOX_KIND or graph.latest_solid is not manager.current_part
            or names.count(body_id) != 1 or names.index(body_id) in browser.hidden_bodies):
        owner.report_status(tr(ACTIVE_BOX))
        return False
    slot = names.index(body_id)
    baseline = owner._model_edit_baseline(manager, graph)

    def current():
        return (baseline() and manager.active_component_occurrence is None and owner.model_browser is browser
                and graph.latest_solid_id == original_id and slot not in browser.hidden_bodies)

    try:
        addition = Feature.create(tr('Finished Form Box Solid'), FORM_BOX_SOLID_KIND, {'body_id': body_id}, original_id)
        candidate = graph.inserting(len(graph.features), [addition])
        if candidate.latest_solid_id != addition.id or candidate.blocked.keys() - graph.blocked.keys():
            raise ValueError('The ordinary Form Box solid could not be prepared.')
        solid = candidate.results[addition.id].solids()[slot]
        volume = native_form_box_volume(solid)
    except (ValueError, RuntimeError) as error:
        owner.report_status(tr(str(error)))
        return False

    def label(message, name):
        widget = QtWidgets.QLabel(message)
        widget.setTextFormat(QtCore.Qt.PlainText)
        widget.setWordWrap(True)
        widget.setObjectName(name)
        return widget

    dialog = QtWidgets.QDialog(owner.window)
    dialog.setObjectName('finishFormBoxSolidTool')
    dialog.setWindowTitle(tr(TITLE))
    layout = QtWidgets.QFormLayout(dialog)
    layout.setRowWrapPolicy(QtWidgets.QFormLayout.WrapLongRows)
    layout.addRow(tr('Editable Form Box'), label(original.name, 'finishFormBoxSolidSource'))
    layout.addRow(label(tr('{faces} spline faces, {seams} closed seams, volume {volume} mm³.').format(
        faces=len(solid.faces()), seams=len(solid.edges()), volume=format(volume, '.7g')), 'finishFormBoxSolidSummary'))
    notice = label(tr('The current body is replaced in place. The original Form Box stays editable in the Timeline.'),
                   'finishFormBoxSolidNotice')
    layout.addRow(notice)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
    button = buttons.button(QtWidgets.QDialogButtonBox.Ok)
    button.setText(tr('Finish as Solid'))
    layout.addRow(buttons)

    def confirm():
        if current():
            dialog.accept()
        else:
            button.setEnabled(False)
            notice.setText(tr(STALE_BOX))

    buttons.accepted.connect(confirm)
    buttons.rejected.connect(dialog.reject)
    try:
        accepted = run_viewport_tool(owner, dialog) == QtWidgets.QDialog.Accepted
    finally:
        dialog.deleteLater()
    if not accepted:
        return False
    if not current() or not owner._direct_model_allowed():
        owner.report_status(tr(STALE_BOX))
        return False

    try:
        if manager.install_parametric_graph(candidate, preserve_camera=True) is False:
            return False
    except (ValueError, RuntimeError) as error:
        owner.report_status(tr(str(error)))
        return False
    owner.report_status(tr('Finished as an ordinary solid. The editable Form Box was kept.'))
    return True
