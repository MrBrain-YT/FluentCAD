"""Gate toroidal patch tools on one exact current graph and source."""

from collections import ChainMap
import math

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.toroidal_patch_dialog import ToroidalPatchDialog
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.document_units import LENGTH_UNITS
from UI.model.feature_graph import Feature, resolve_parameters
from UI.model.round_surface_thicken import _resolve_face
from UI.model.surface_body import SurfaceBody, TORUS_EXTEND_KIND, TORUS_SECTOR_KIND
from UI.model.toroidal_surface_tools import (
    toroidal_extension_bands, toroidal_solid_reference, toroidal_trim,
)


def _feature_input(graph, manager, initiating_surface, step, *, sector, selected_visible):
    if step is not None:
        source_id, params = step.input_id, step.parameters.copy()
    elif initiating_surface is not None:
        source_id, params = initiating_surface, {}
    elif sector:
        if graph.latest_solid is not manager.current_part or not selected_visible(manager.selected_face_id):
            raise ValueError('Select one visible toroidal face of the current solid.')
        source_id, reference = toroidal_solid_reference(graph, manager.selected_face_id)
        params = {'face': reference}
    else:
        raise ValueError('Select one toroidal surface body in the Browser.')
    source = graph.results.get(source_id)
    if 'face' in params:
        source = SurfaceBody(_resolve_face(source, source_id, graph.body_names.get(source_id, ()), params['face']))
    if not isinstance(source, SurfaceBody):
        raise ValueError('Choose a regular toroidal surface body.')
    return source_id, params, source


def open_toroidal_patch_tool(owner, *, surface_id=None, edit_id=None, sector=False):
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    graph = manager.parametric_graph
    text = getattr(getattr(owner, 'shell_language', None), 'text', lambda message: message)
    if graph is None or manager.active_component_occurrence is not None:
        owner.report_status(text('Activate the root component of a parametric solid to edit toroidal surfaces.'))
        return False
    current = owner._model_edit_baseline(manager, graph)
    kind = TORUS_SECTOR_KIND if sector else TORUS_EXTEND_KIND
    name = text('Extract Toroidal Sector' if sector else 'Extend Toroidal Edges')
    editing = graph.feature_step(edit_id) if edit_id is not None else None
    if edit_id is not None and (editing is None or editing.kind != kind or editing.id not in graph.results):
        return False

    def visible(face):
        if type(face) is not int or face < 0:
            return False
        actor = owner.plotter.actors.get('main_part')
        if actor is None or not actor.GetVisibility():
            return False
        raw = actor.GetMapper().GetInput()
        if raw is None:
            return False
        mesh = pv.wrap(raw)
        return bool(np.any(np.asarray(mesh.cell_data.get('face_id', ())) == face))

    try:
        source_id, initial, source = _feature_input(graph, manager, surface_id, editing, sector=sector,
                                                    selected_visible=visible)
        trim = toroidal_trim(source.face)
        if not sector:
            scene = getattr(owner, 'surface_body_scene', None)
            actor = scene.actors.get(source_id) if scene is not None else None
            if actor is None or not actor.GetVisibility():
                raise ValueError('Show the source surface in the Browser before selecting an edge.')
            if not trim.edge_sides:
                raise ValueError('A closed torus has no open edge. Extract a toroidal sector first.')
        variables = ChainMap(resolve_parameters(graph.parameters, quantities=True), graph.values_for(edit_id))
    except (ValueError, RuntimeError) as error:
        owner.report_status(text(str(error)))
        return False
    reference = initial.get('face')
    plotter = owner.plotter
    names = tuple(f'toroidal-open-edge-{side}' for side, _ in trim.edge_sides)
    available = dict(trim.edge_sides)
    preview_name = 'toroidal-patch-preview'
    baseline = len(graph.features)

    def build(values, numeric):
        if not current():
            raise ValueError('The model changed while editing the surface.')
        if reference is not None:
            values = {**values, 'face': reference}
        if editing is not None:
            changed = Feature(editing.id, editing.name, kind, values, source_id, editing.suppressed)
            draft = graph.replacing(changed)
        else:
            changed = Feature.create(name, kind, values, source_id)
            draft = graph.inserting(baseline, [changed])
        output = draft.results.get(changed.id)
        if not isinstance(output, SurfaceBody):
            raise ValueError(draft.blocked.get(changed.id, 'The toroidal result could not be rebuilt.'))
        if draft.latest_solid is not graph.latest_solid:
            raise ValueError('The original solid changed during the toroidal operation.')
        result_trim = toroidal_trim(output.face)
        shapes = (output.face,) if sector else toroidal_extension_bands(source, numeric)
        if not shapes:
            raise ValueError('Could not build the exact toroidal preview.')
        if not sector:
            added = output.face.area - source.face.area
            if not math.isclose(sum(face.area for face in shapes), added, rel_tol=1.e-8, abs_tol=1.e-8):
                raise ValueError('The review bands do not match the exact extension in the Timeline.')
        report = text('Ring sweep: {u:.3f}° · tube sweep: {v:.3f}° · area: {area:.5g} {unit}²').format(
            u=math.degrees(result_trim.u_span), v=math.degrees(result_trim.v_span),
            area=output.face.area / LENGTH_UNITS[manager.document_units] ** 2, unit=manager.document_units)
        return draft, shapes, report

    def show_selected(sides):
        for item in names:
            plotter.remove_actor(item, render=False)
        if current():
            for side in sides:
                edge = available[side]
                points = np.asarray([tuple(edge.position_at(t)) for t in np.linspace(0., 1., 121)])
                actor = plotter.add_mesh(pv.lines_from_points(points), name=f'toroidal-open-edge-{side}',
                                         color='#f0a42a', line_width=4.5, pickable=False, render=False,
                                         lighting=False, reset_camera=False)
                actor.UseBoundsOff()
                mapper = actor.GetMapper()
                mapper.SetResolveCoincidentTopologyToPolygonOffset()
                mapper.SetRelativeCoincidentTopologyLineOffsetParameters(-6., -6.)
        plotter.render()

    def preview(shapes):
        plotter.remove_actor(preview_name, render=False)
        if shapes and current():
            shape = shapes[0] if len(shapes) == 1 else cad.Compound(shapes)
            actor = plotter.add_mesh(b123d_to_pro_mesh(shape), name=preview_name, color='#ffb749',
                                     pickable=False, reset_camera=False, render=False, opacity=.78)
            actor.UseBoundsOff()
            mapper = actor.GetMapper()
            mapper.SetResolveCoincidentTopologyToPolygonOffset()
            mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(-5., -5.)
        plotter.render()

    fields = initial if sector else initial.get('extensions', {})
    try:
        dialog = ToroidalPatchDialog(build, manager.document_units, graph.feature_name(source_id), trim,
                                     preview, show_selected, owner.window, sector=sector,
                                     initial=fields, variables=variables, translate=text)
    except (ValueError, RuntimeError) as error:
        owner.report_status(text(str(error)))
        return False
    try:
        if owner.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None:
            return False
        if not current() or not owner._direct_model_allowed():
            owner.report_status(text('The model changed while editing the surface.'))
            return False
        if dialog.candidate.to_data() == graph.to_data():
            return False
        preview(None)
        if manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True) is False:
            return False
    finally:
        dialog.deleteLater()
        for item in (*names, preview_name):
            plotter.remove_actor(item, render=False)
        plotter.render()
    owner.report_status(text('Exact toroidal sector created. The source was kept.' if sector else
                             'Exact toroidal extension updated. The source was kept.'))
    return True
