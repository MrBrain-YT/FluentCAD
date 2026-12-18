"""Docked preview for linear sweep of a native convex tool body."""

import build123d as cad
from PySide6 import QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.panel_inputs import run_viewport_tool
from UI.main.solid_preview_analysis_panel import SolidPreviewAnalysisPanel
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.feature_graph import Feature
from UI.model.geometry_references import make_reference
from UI.model.plane_along_path import path_plane_references, sketch_path_references
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.solid_sweep_linear import (
    ALIGN_AXIS, BALL_TOOL, BOOLEAN, CLOSED_RING, LINEAR_SOLID_SWEEP, PERPENDICULAR_ENDS, full_sphere_tool,
)


def open_linear_solid_sweep(owner, *, editing=None):
    manager = owner.action_manager
    graph = manager.parametric_graph
    tr = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    if (not owner._direct_model_allowed() or graph is None or manager.active_component_occurrence is not None
            or graph.latest_solid is not manager.current_part):
        return False
    part = manager.current_part
    docs = getattr(owner, 'documents', None)
    document = getattr(docs, 'current', None)
    revision = graph.to_data()

    def current():
        return (owner.action_manager is manager and manager.parametric_graph is graph
                and manager.current_part is part and manager.active_component_occurrence is None
                and getattr(docs, 'current', None) is document and graph.to_data() == revision)

    try:
        if editing is not None:
            if graph.feature_step(editing.id) != editing or editing.kind != LINEAR_SOLID_SWEEP:
                return False
            step, params = editing, editing.parameters
        else:
            picked = owner.selected_body_targets()
            _, curves = manager.selected_sketch_operation_inputs()
            model_edges = manager.selected_edge_indices
            if len(picked) != 1 or len(curves) + len(model_edges) != 1 or graph.latest_solid is None:
                raise ValueError('Select a convex solid and a straight path, or a sphere and a line or circular arc.')
            target, = picked
            solids, names = graph.latest_solid.solids(), graph.body_names.get(graph.latest_solid_id, ())
            if (type(target) is not int or not 0 <= target < len(solids) or len(names) != len(solids)
                    or not names[target] or names.count(names[target]) != 1):
                raise ValueError('Choose one uniquely identified solid as the sweep tool.')
            sphere = full_sphere_tool(solids[target]) is not None
            if curves:
                source, key = curves[0]
                source_sketch = graph.results.get(source)
                matches = [edge for token, edge in projectable_sketch_curves(source_sketch) if token == key]
                if len(matches) != 1:
                    raise ValueError('The selected sweep path is unavailable.')
                closed_ring = sphere and matches[0].geom_type == cad.GeomType.CIRCLE and matches[0].is_closed
                refs = ([{'kind': 'sketch_curve', 'feature_id': source, 'curve': key}] if closed_ring
                        else sketch_path_references(source_sketch, source, key))
            else:
                index, = model_edges
                edges = graph.latest_solid.edges()
                if not 0 <= index < len(edges):
                    raise ValueError('The selected sweep path is unavailable.')
                edge = edges[index]
                closed_ring = sphere and edge.geom_type == cad.GeomType.CIRCLE and edge.is_closed
                refs = ([make_reference(graph.latest_solid_id, graph.latest_solid, 'edge', index, names, body_frame=True)]
                        if closed_ring else path_plane_references(graph.latest_solid, graph.latest_solid_id, names,
                                                                   index, extended=True))
            params = {'body': names[target], 'references': refs, 'fraction': 1., 'reverse': False}
            if sphere:
                params[BALL_TOOL] = True
            if closed_ring:
                params[CLOSED_RING] = True
            step = Feature.create(tr('Spherical Solid Sweep' if params.get(BALL_TOOL) else 'Linear Solid Sweep'),
                                  LINEAR_SOLID_SWEEP, params, graph.latest_solid_id)
    except (ValueError, RuntimeError) as exc:
        owner.report_status(tr(str(exc)))
        return False

    dialog = QtWidgets.QDialog(owner.window)
    dialog.setWindowTitle(tr('Spherical Solid Sweep' if params.get(BALL_TOOL) else 'Linear Solid Sweep'))
    form = QtWidgets.QFormLayout(dialog)
    fraction = ExpressionSpinBox()
    fraction.setDecimals(6)
    fraction.setRange(0.000001, 1.)
    fraction.setKeyboardTracking(False)
    fraction.load_parameter(params['fraction'], graph.values_for(editing.id if editing else None))
    form.addRow(tr('Path fraction'), fraction)
    reverse = QtWidgets.QCheckBox(tr('Reverse path'))
    reverse.setChecked(params['reverse'])
    form.addRow(reverse)
    if params.get(CLOSED_RING):
        form.setRowVisible(fraction, False)
        form.setRowVisible(reverse, False)
    direction = QtWidgets.QComboBox()
    direction.addItem(tr('Keep the initial orientation'), None)
    for axis in 'XYZ':
        direction.addItem(tr('Align local {axis} with path').format(axis=axis), axis)
    direction.setCurrentIndex(max(0, direction.findData(params.get(ALIGN_AXIS))))
    form.addRow(tr('Tool orientation'), direction)
    form.setRowVisible(direction, not params.get(BALL_TOOL))
    extent = QtWidgets.QComboBox()
    extent.addItem(tr('Full Extents'), False)
    extent.addItem(tr('Perpendicular to Path'), True)
    extent.setCurrentIndex(int(params.get(PERPENDICULAR_ENDS) is True))
    form.addRow(tr('Extent'), extent)
    form.setRowVisible(extent, bool(params.get(BALL_TOOL)) and not params.get(CLOSED_RING))

    operation = QtWidgets.QComboBox()
    operation.addItem(tr('New Body'), None)
    operation.addItem(tr('Cut'), 'cut')
    operation.addItem(tr('Join'), 'join')
    prior_operation = params.get(BOOLEAN, {})
    operation.setCurrentIndex(max(0, operation.findData(prior_operation.get('kind'))))
    form.addRow(tr('Operation'), operation)
    target = QtWidgets.QComboBox()
    target.addItem(tr('Select a stationary body'), None)
    input_names = tuple(graph.body_names.get(step.input_id, ()))
    browser = getattr(owner, 'model_browser', None)
    rows = getattr(browser, 'object_rows', {}) if graph.latest_solid_id == step.input_id else {}
    for i, name in enumerate(input_names):
        if name and name != params['body'] and input_names.count(name) == 1:
            row = rows.get(('body', i))
            target.addItem(row.text(0) if row is not None else f"{tr('Body')} {i + 1}", name)
    target.setCurrentIndex(max(0, target.findData(prior_operation.get('target'))))
    form.addRow(tr('Target Body'), target)
    text = QtWidgets.QLabel(tr('Closed spherical sweep uses the full circle.'
                               if params.get(CLOSED_RING) else
                               'Sweep a complete sphere along a line or a circular arc up to 180°. The original body is kept.'
                               if params.get(BALL_TOOL) else
                               'Sweep a convex planar solid along a straight path. The original body is kept.'))
    text.setWordWrap(True)
    form.addRow(text)
    note = QtWidgets.QLabel()
    note.setWordWrap(True)
    note.setTextFormat(QtCore.Qt.PlainText)
    form.addRow(note)
    analysis = SolidPreviewAnalysisPanel(manager, dialog, translate=tr)
    form.addRow(analysis)
    dialog.viewport_pick = lambda *_: analysis.pick_face()
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    candidate = None
    preview_name = 'linear-solid-sweep-preview'
    original_actor = manager.plotter.actors.get('main_part')
    original_visible = original_actor.GetVisibility() if original_actor is not None else False

    def restore_display():
        if original_actor is not None and manager.plotter.actors.get('main_part') is original_actor:
            original_actor.SetVisibility(original_visible)

    def update():
        nonlocal candidate
        candidate = None
        analysis.clear()
        manager.plotter.remove_actor(preview_name, render=False)
        restore_display()
        form.setRowVisible(target, operation.currentData() is not None)
        try:
            if not current():
                raise ValueError('The source model changed. Reopen the Solid Sweep tool.')
            from dataclasses import replace

            values = {**params, 'fraction': fraction.stored_expression() or fraction.value(),
                      'reverse': reverse.isChecked()}
            values.pop(ALIGN_AXIS, None)
            values.pop(BOOLEAN, None)
            values.pop(PERPENDICULAR_ENDS, None)
            if params.get(BALL_TOOL) and not params.get(CLOSED_RING) and extent.currentData():
                values[PERPENDICULAR_ENDS] = True
            if op := operation.currentData():
                if not (chosen := target.currentData()):
                    raise ValueError('Select a stationary body for the Solid Sweep operation.')
                values[BOOLEAN] = {'kind': op, 'target': chosen}
            if not params.get(BALL_TOOL) and (axis := direction.currentData()):
                values[ALIGN_AXIS] = axis
            authored = replace(step, parameters=values)
            staged = graph.replacing(authored) if editing else graph.inserting(len(graph.features), [authored])
            result = staged.results.get(step.id)
            if result is None or staged.blocked.keys() - graph.blocked.keys():
                raise ValueError(staged.blocked.get(step.id, 'Solid Sweep could not be rebuilt.'))
            solids = result.solids()
            if op:
                hidden = set(getattr(owner, 'hidden_extrude_body_ids', lambda: ())() or ())
                names = staged.body_names.get(step.id, ())
                shown_bodies = [solid for identity, solid in zip(names, solids, strict=True)
                                if identity == chosen or identity not in hidden]
                shown = cad.Compound(shown_bodies)
            else:
                shown = solids[-1]
            mesh = b123d_to_pro_mesh(shown)
            actor = manager.plotter.add_mesh(mesh, name=preview_name, color='#75c6ed',
                                             opacity=1. if op else .48, pickable=False, reset_camera=False, render=False)
            analysis.bind(actor, mesh, shown)
            analysis.refresh(render=False)
            if op and original_actor is not None and manager.plotter.actors.get('main_part') is original_actor:
                original_actor.SetVisibility(False)
            note.clear()
            candidate = staged
        except (ValueError, RuntimeError) as exc:
            note.setText(tr(str(exc)))
        buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(candidate is not None)
        manager.plotter.render()

    def accept():
        if fraction.hasAcceptableInput():
            fraction.interpretText()
            update()
            if candidate is not None:
                dialog.accept()

    fraction.valueChanged.connect(update)
    reverse.toggled.connect(update)
    direction.currentIndexChanged.connect(update)
    extent.currentIndexChanged.connect(update)
    operation.currentIndexChanged.connect(update)
    target.currentIndexChanged.connect(update)
    buttons.accepted.connect(accept)
    try:
        update()
        if (run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted or candidate is None
                or not current() or not owner._direct_model_allowed() or candidate.to_data() == revision):
            return False
        restore_display()
        return manager.install_parametric_graph(candidate, preserve_camera=True) is not False
    finally:
        analysis.clear()
        restore_display()
        manager.plotter.remove_actor(preview_name, render=False)
        manager.plotter.render()
        dialog.deleteLater()
