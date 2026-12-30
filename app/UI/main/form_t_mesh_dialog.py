"""Transactional T-spline editing in the hosted viewport panel."""

from copy import deepcopy
from dataclasses import replace
from uuid import uuid4

from PySide6 import QtWidgets

from UI.main.form_display_shortcuts import FormDisplayShortcuts
from UI.main.form_t_mesh_editor import transform_selection
from UI.main.form_t_mesh_cutouts import cut_selection, edit_contours
from UI.main.form_t_mesh_editor_input import TMeshInput
from UI.main.form_t_mesh_editor_lines import edit_segment_table
from UI.main.form_t_mesh_editor_panel import TMeshPanel
from UI.main.form_t_mesh_preview import TMeshPreview
from UI.main.panel_inputs import run_viewport_tool
from UI.model.document_units import LENGTH_UNITS
from UI.model.feature_graph import Feature
from UI.model.form_body_preflight import inspect_form_body
from UI.model.form_plane import FORM_PLANE_KIND, form_chart
from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND
from UI.model.form_plane_t_mesh import FORM_PLANE_T_MESH

TITLE = 'Edit T-spline Mesh…'


def supports_t_mesh(args):
    try:
        if FORM_PLANE_T_MESH in args:
            return form_chart(args).t_mesh is not None
        return (args.keys() <= {'origin', 'span', 'spans', 'heights', 'offsets_uv', 'global_knots'}
                and form_chart(args) is not None)
    except (ValueError, KeyError, TypeError):
        return False


def open_t_mesh(owner, *, edit_id):
    manager = owner.action_manager
    graph = manager.parametric_graph
    tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
    if not owner._direct_model_allowed() or manager.active_component_occurrence is not None:
        return False
    step = graph.feature_step(edit_id) if graph is not None else None
    if (step is None or step.kind != FORM_PLANE_KIND or step.suppressed or edit_id not in graph.results
            or not supports_t_mesh(step.parameters)):
        owner.report_status(tr('Choose an editable regular Form Plane before creating a T-mesh.'))
        return False

    baseline = owner._model_edit_baseline(manager, graph)
    plotter, scene = manager.plotter, owner.surface_body_scene
    units = manager.document_units
    scale = LENGTH_UNITS[units]
    frame = graph.results.get(step.input_id) if step.input_id is not None else None
    outputs = {item.id for item in graph.features if item.kind == FORM_PLANE_OUTPUT_KIND and item.input_id == step.id}
    preview = TMeshPreview(plotter, uuid4().hex)
    hidden = {}
    initial = deepcopy(step.parameters)
    args = deepcopy(initial)
    candidate = approved = None
    failed = finished = dragging = False
    undo, redo = [], []

    def current():
        return (baseline() and manager.document_units == units and manager.active_component_occurrence is None
                and manager.plotter is plotter and owner.surface_body_scene is scene)

    def restore():
        preview.reset()
        if scene is not None:
            shown = {key for key, _, visible in scene.visible_rows() if visible}
            for key, actor in hidden.items():
                if key in shown and scene.actors.get(key) is actor:
                    actor.SetVisibility(True)
        hidden.clear()
        if manager.plotter is plotter:
            manager.refresh_camera_clipping()
        plotter.render()

    def sync(*_):
        valid = current() and candidate is not None
        verified = valid and not failed
        local = args.get(FORM_PLANE_T_MESH)
        panel.enable(verified, local)
        panel.undo.setEnabled(valid and bool(undo))
        panel.redo.setEnabled(valid and bool(redo))
        accept.setEnabled(verified and not dragging and args != initial)
        finish.setEnabled(verified and not dragging and local is not None and not outputs)
        panel.keep.setVisible(failed)

    dialog = QtWidgets.QDialog(owner.window)
    dialog.setObjectName('formTMeshTool')
    dialog.setWindowTitle(tr(TITLE))
    dialog.operation_panel_preferred_width = 375
    layout = QtWidgets.QFormLayout(dialog)
    layout.setRowWrapPolicy(QtWidgets.QFormLayout.WrapLongRows)
    panel = TMeshPanel(owner, layout, preview, scale, sync)
    dialog.preview = preview
    if FORM_PLANE_T_MESH not in args:
        panel.tabs.setCurrentIndex(1)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
    accept = buttons.button(QtWidgets.QDialogButtonBox.Ok)
    accept.setAutoDefault(False)
    finish = buttons.addButton(tr('Finish Form'), QtWidgets.QDialogButtonBox.ActionRole)
    finish.setVisible(not outputs)
    finish.setAutoDefault(False)
    layout.addRow(buttons)

    def validate(checked, identities):
        if (checked.blocked.keys() - graph.blocked.keys()
                or any(issues.keys() - graph.link_issues.get(key, {}).keys() for key, issues in checked.link_issues.items())
                or any(key not in checked.results or not inspect_form_body(checked, key).passed for key in identities)):
            raise ValueError('The linked surface could not be created.')

    def draw(checked, proposal):
        preview.show(checked.results[edit_id].face, proposal, frame, panel.display.currentData())
        if scene is not None:
            for identity in (edit_id, *outputs):
                actor = scene.actors.get(identity)
                if actor is not None and actor.GetVisibility():
                    hidden[identity] = actor
                    actor.SetVisibility(False)
        manager.refresh_camera_clipping()

    def check_preview(proposal):
        if not current():
            raise ValueError('The model changed while editing the surface.')
        checked = graph.replacing(replace(step, parameters=proposal)) if proposal != initial else graph
        validate(checked, {edit_id} | (outputs & graph.results.keys()))
        try:
            draw(checked, proposal)
        except (ValueError, RuntimeError):
            if candidate is not None:
                draw(candidate, args)
                preview.mark_selection(panel.selection)
                plotter.render()
            raise
        return checked

    def summary():
        chart = preview.chart
        mesh = chart.t_mesh
        if mesh:
            panel.status.setText(tr('Verified {authored} anchors, {junctions} T-junctions and {native} native derived poles.').format(
                authored=mesh.authored_count, junctions=len(mesh.junctions),
                native=len(chart.native_rows) * len(chart.native_rows[0])))
            if chart.holes:
                panel.status.setText(panel.status.text() + panel.caption(' Cutouts ', ' Вырезов ') + str(len(chart.holes)))
        else:
            panel.status.setText(tr('Choose a partial knot line to create an original T-mesh.'))

    def snapshot():
        return args, panel.selection, panel.kind.currentData()

    def verify(proposal, selection=None, *, kind=None, record=True):
        nonlocal args, candidate, failed
        checked = check_preview(proposal)
        if candidate is not None and record and proposal != args:
            # Args are replaced on every successful edit. History contains
            # plain recipes and authored identities, never transient actors.
            undo.append(snapshot())
            redo.clear()
        args, candidate, failed = deepcopy(proposal), checked, False
        if selection and isinstance(selection[0], int):
            selection = ((tuple(selection),),)
        if FORM_PLANE_T_MESH not in args:
            panel.tabs.setCurrentIndex(1)
        panel.refresh(args, selection or (), kind or panel.kind.currentData())
        summary()

    def fail(error):
        nonlocal failed
        failed = True
        panel.status.setText(tr(str(error)))
        sync()

    def keep_verified():
        nonlocal failed
        failed = False
        panel.reset_transform()
        panel.status.setText(tr('Last verified shape retained.'))
        sync()

    def history(source, destination):
        pointer.interrupt()
        if not source or not current():
            return
        previous = snapshot()
        proposal, elements, kind = source[-1]
        try:
            verify(proposal, elements, kind=kind, record=False)
        except (ValueError, RuntimeError) as error:
            fail(error)
            return
        destination.append(previous)
        source.pop()
        sync()

    def edit(action):
        pointer.interrupt()
        if failed or not current():
            return
        try:
            if action == 'move':
                verify(panel.transform(args), panel.selection)
            elif action == 'batch':
                edit_segment_table(owner, panel, args, current, verify)
            elif action == 'contours':
                edit_contours(owner, panel, args, current, verify)
            elif action == 'cut':
                verify(cut_selection(panel, args))
            else:
                verify(panel.edit_lines(args, action))
        except (ValueError, RuntimeError) as error:
            fail(error)

    def cancel_drag():
        nonlocal dragging
        if dragging:
            dragging = False
            draw(candidate, args)
            preview.mark_selection(panel.selection)
            summary()
            sync()
            plotter.render()

    def drag(delta, release):
        nonlocal dragging
        # Every sample is relative to the verified pre-press recipe. Release
        # creates one history entry, regardless of how many previews ran.
        if not any(delta):
            cancel_drag()
            return
        try:
            proposal = transform_selection(args, panel.selection, delta)
            if release:
                verify(proposal, panel.selection)
                dragging = False
            else:
                check_preview(proposal)
                dragging = True
                preview.mark_selection(panel.selection)
                panel.status.setText('  '.join(f'{axis} {d / scale:+.5g}' for axis, d in zip('XYZ', delta)))
                plotter.render()
            sync()
        except (ValueError, RuntimeError) as error:
            cancel_drag()
            if release:
                fail(error)
            else:
                panel.status.setText(tr(str(error)))

    def apply():
        nonlocal approved
        if candidate is not None and not failed and not dragging and current() and args != initial:
            approved = candidate
            dialog.accept()

    def approve_extra(new_graph):
        nonlocal approved, finished
        if current():
            approved = new_graph
            finished = True
            dialog.accept()

    def finish_form():
        if candidate is None or failed or dragging or not current() or outputs or FORM_PLANE_T_MESH not in args:
            return
        try:
            result = Feature.create(tr('Surface from {name}').format(name=step.name), FORM_PLANE_OUTPUT_KIND, {}, edit_id)
            staged = candidate.inserting(len(candidate.features), [result])
            validate(staged, (edit_id, result.id))
            approve_extra(staged)
        except (ValueError, RuntimeError) as error:
            fail(error)

    def change_display(*_):
        pointer.interrupt()
        preview.set_mode(panel.display.currentData())
        manager.refresh_camera_clipping()
        sync()
        plotter.render()

    panel.display.currentIndexChanged.connect(change_display)
    panel.undo.clicked.connect(lambda: history(undo, redo))
    panel.redo.clicked.connect(lambda: history(redo, undo))
    for action in ('insert', 'update', 'remove', 'split', 'subdivide', 'batch', 'move', 'cut', 'contours'):
        getattr(panel, action).clicked.connect(lambda _checked=False, action=action: edit(action))
    panel.keep.clicked.connect(keep_verified)
    buttons.accepted.connect(apply)
    buttons.rejected.connect(dialog.reject)
    finish.clicked.connect(finish_form)
    pointer = panel.input = TMeshInput(owner, dialog, panel, preview, frame, current, drag, cancel_drag)
    panel.pick.toggled.connect(lambda _: pointer.interrupt())
    keys = FormDisplayShortcuts(owner, dialog, panel.display.setCurrentIndex)
    try:
        from UI.main.form_t_repair_tools import attach_t_mesh_tools

        attach_t_mesh_tools(layout=layout, dialog=dialog, tr=tr,
                            get_state=lambda: (graph, step, deepcopy(args), candidate),
                            verify=verify, approve=approve_extra, current=current, scale=scale)
        verify(initial)
        accepted = run_viewport_tool(owner, dialog) == QtWidgets.QDialog.Accepted
    except (ValueError, RuntimeError) as error:
        owner.report_status(tr(str(error)))
        accepted = False
    finally:
        pointer.close()
        keys.close()
        restore()
        dialog.deleteLater()
    if not accepted or approved is None or not current() or not owner._direct_model_allowed():
        return False
    if manager.install_parametric_graph(approved, allow_empty=True, preserve_camera=True) is False:
        return False
    from UI.model.freeform_surface_thicken import FREEFORM_THICKEN_KIND
    if finished and approved.features[-1].kind == FREEFORM_THICKEN_KIND:
        owner.report_status(tr('Solid created. The Form remains editable in history.'))
    else:
        owner.report_status(tr('Linked surface created. The Form remains editable in history.' if finished else 'Original T-mesh saved.'))
    return True
