"""Review a linked ordinary shell without altering the editable Form route."""

from uuid import uuid4

from PySide6 import QtWidgets

from UI.main.form_bridge_chain_dialog import _ChainPreview
from UI.main.panel_inputs import run_viewport_tool
from UI.model.feature_graph import Feature
from UI.model.form_bridge_chain import FORM_BRIDGE_CHAIN_KIND
from UI.model.form_chain_surface import FORM_CHAIN_SHELL_KIND
from UI.model.surface_body import SewnSurfaceBody


def open_copy_form_chain_shell(owner, source_id):
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    graph = manager.parametric_graph
    tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
    step = graph.feature_step(source_id) if graph is not None else None
    source = graph.results.get(source_id) if step else None
    if (step is None or step.suppressed or step.kind != FORM_BRIDGE_CHAIN_KIND
            or type(source) is not SewnSurfaceBody or source.operation != FORM_BRIDGE_CHAIN_KIND
            or manager.active_component_occurrence is not None):
        owner.report_status(tr('Choose a finished Form chain in the Browser.'))
        return False
    if any(item.input_id == source_id and item.kind == FORM_CHAIN_SHELL_KIND and item.id in graph.results
           for item in graph.features):
        owner.report_status(tr('This Form chain already has a linked ordinary shell.'))
        return False
    baseline = owner._model_edit_baseline(manager, graph)
    plotter = manager.plotter
    scene = getattr(owner, 'surface_body_scene', None)

    def current():
        return (baseline() and manager.active_component_occurrence is None
                and manager.plotter is plotter and getattr(owner, 'surface_body_scene', None) is scene
                and graph.results.get(source_id) is source)

    try:
        addition = Feature.create(tr('Linked Form Shell'), FORM_CHAIN_SHELL_KIND,
                                  {'source_face_ids': list(source.source_ids)}, source_id)
        candidate = graph.inserting(len(graph.features), [addition])
        if addition.id not in candidate.results:
            raise ValueError(candidate.blocked.get(addition.id, 'The ordinary shell would change the original Form chain topology.'))
        if candidate.blocked.keys() - graph.blocked.keys():
            raise ValueError('A dependent feature would be unavailable.')
    except (ValueError, RuntimeError) as error:
        owner.report_status(tr(str(error)))
        return False
    if not current():
        owner.report_status(tr('The model changed while editing the surface.'))
        return False

    shell = candidate.results[addition.id]
    dialog = QtWidgets.QDialog(owner.window)
    dialog.setObjectName('copyFormChainShellTool')
    dialog.setWindowTitle(tr('Copy Form Chain Shell…'))
    layout = QtWidgets.QFormLayout(dialog)
    layout.addRow(tr('Source Form chain'), QtWidgets.QLabel(step.name))
    summary = QtWidgets.QLabel(tr('One linked open shell: {faces} faces, {seams} shared seams, {free} perimeter edges.').format(
        faces=len(shell.source_faces), seams=len(shell.source_faces) - 1, free=len(shell.free_edges)))
    summary.setObjectName('copyFormChainShellSummary')
    summary.setWordWrap(True)
    layout.addRow(summary)
    route = QtWidgets.QLabel(' → '.join(graph.feature_name(member) for member in shell.source_ids))
    route.setWordWrap(True)
    route.setObjectName('copyFormChainShellRoute')
    layout.addRow(route)
    notice = QtWidgets.QLabel(tr('The original Form chain stays editable. The copy follows it without sewing again.'))
    notice.setWordWrap(True)
    layout.addRow(notice)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
    accept = buttons.button(QtWidgets.QDialogButtonBox.Ok)
    accept.setText(tr('Create Linked Shell'))
    buttons.rejected.connect(dialog.reject)

    def confirm():
        if current():
            dialog.accept()
        else:
            accept.setEnabled(False)
            notice.setText(tr('The model changed while editing the surface.'))

    buttons.accepted.connect(confirm)
    layout.addRow(buttons)
    preview = _ChainPreview(plotter, scene)
    preview.name = 'copy-form-chain-shell-preview-' + uuid4().hex
    aliases = {item.id for item in graph.features if item.input_id == source_id and item.kind == 'copy_form_chain_chart'}
    try:
        preview.show(shell, cover={source_id, *aliases})
        plotter.render()
        approved = run_viewport_tool(owner, dialog) == QtWidgets.QDialog.Accepted
    except (ValueError, RuntimeError) as error:
        owner.report_status(tr(str(error)))
        return False
    finally:
        preview.reset()
        plotter.render()
        dialog.deleteLater()
    if not approved or not current() or not owner._direct_model_allowed():
        return False
    if manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True) is False:
        return False
    owner.report_status(tr('Linked ordinary shell created. The original Form chain was kept.'))
    return True
