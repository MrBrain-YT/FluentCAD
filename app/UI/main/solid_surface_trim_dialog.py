"""Transactional surface/solid trim review hosted under the navigation cube."""
from PySide6 import QtWidgets

from UI.main.trim_surface_dialog import SolidSurfaceTrimDialog
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.feature_graph import Feature
from UI.model.solid_surface_trim import solid_trim_arguments
from UI.model.surface_body import SOLID_TRIM_SURFACE_KIND, SurfaceBody


def open_solid_surface_trim(owner, *, surface_id=None, edit_id=None):
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    graph = manager.parametric_graph
    if graph is None:
        return False
    current = owner._model_edit_baseline(manager, graph)
    tr = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    editing = None
    existing = None
    mode = 'remove'
    if edit_id is not None:
        editing = next((f for f in graph.features if f.id == edit_id and f.kind == SOLID_TRIM_SURFACE_KIND), None)
        if editing is None or editing.id not in graph.results:
            return False
        surface_id = editing.input_id
        existing = solid_trim_arguments(editing.parameters)
        mode = editing.parameters['operation']
    if not isinstance(graph.results.get(surface_id), SurfaceBody):
        owner.report_status(tr('Choose one valid surface face to trim.'))
        return False
    prefix = graph.before(edit_id) if editing else graph
    tool_source, shape = prefix.latest_solid_id, prefix.latest_solid
    labels = [(tr('Select a trim solid'), None)] if existing is None else []
    if existing is not None:
        identity, body_id = existing
        labels.append((tr('Current trim solid: {name}').format(name=graph.feature_name(identity)), list(existing)))
    if shape is not None:
        names = tuple(prefix.body_names.get(tool_source, ()))
        for index, (identity, _body) in enumerate(zip(names, shape.solids()), 1):
            if not isinstance(identity, str) or not identity or names.count(identity) != 1:
                continue
            if (tool_source, identity) != existing:
                labels.append((tr('Body {index} · {step}').format(index=index, step=graph.feature_name(tool_source)),
                               [tool_source, identity]))
    if len(labels) == 1 and existing is None:
        owner.report_status(tr('No stable solid body is available as a trim tool.'))
        return False

    def candidate(ref, operation):
        if not current():
            raise ValueError('The model changed while editing the surface.')
        parameters = {'tool': {'feature_id': ref[0], 'body_id': ref[1]}, 'operation': operation}
        if editing is not None:
            step = Feature(editing.id, editing.name, editing.kind, parameters, surface_id, editing.suppressed)
            draft = graph.replacing(step)
        else:
            step = Feature.create(tr(SolidSurfaceTrimDialog.title), SOLID_TRIM_SURFACE_KIND, parameters, surface_id)
            draft = graph.inserting(len(graph.features), [step])
        result = draft.results.get(step.id)
        if not isinstance(result, SurfaceBody):
            raise ValueError(draft.blocked.get(step.id, 'The exact surface trim by solid failed.'))
        return draft, result.face

    plotter = owner.plotter
    preview_name = 'trim-surface-solid-preview'

    def preview(face):
        plotter.remove_actor(preview_name, render=False)
        if face is not None and current():
            actor = plotter.add_mesh(b123d_to_pro_mesh(face), name=preview_name, color='#f4a62a',
                                     opacity=.72, pickable=False, reset_camera=False, render=False)
            mapper = actor.GetMapper()
            mapper.SetResolveCoincidentTopologyToPolygonOffset()
            mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(-6., -6.)
        plotter.render()

    dialog = SolidSurfaceTrimDialog(candidate, graph.feature_name(surface_id), labels, mode, owner.window,
                                   preview=preview, translate=tr)
    try:
        dialog.refresh_preview()
        if owner.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None:
            return False
        if not current():
            owner.report_status(tr('The model changed while editing the surface.'))
            return False
        if dialog.candidate.to_data() == graph.to_data():
            return False
        if manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True) is False:
            return False
    finally:
        dialog.deleteLater()
        preview(None)
    owner.report_status(tr('Surface trim saved. The original surface and solid were kept.'))
    return True
