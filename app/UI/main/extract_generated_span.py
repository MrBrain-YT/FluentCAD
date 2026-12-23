"""Review and publish independent authored shell faces as one Undo step."""
from uuid import uuid4

from PySide6 import QtWidgets

from UI.main.unstitch_surface_dialog import UnstitchSurfaceDialog
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.extract_generated_span import generated_span_faces
from UI.model.feature_graph import Feature
from UI.model.shell_region_bookmark import is_loft_span_id
from UI.model.surface_body import EXTRACT_GENERATED_SPAN_KIND, SurfaceBody


def open_extract_generated_span(owner, shell_id):
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    graph = manager.parametric_graph
    if graph is None:
        return False
    tr = getattr(getattr(owner, 'shell_language', None), 'text', lambda value: value)
    shell = graph.results.get(shell_id)
    try:
        authored = generated_span_faces(shell)
    except (ValueError, RuntimeError) as exc:
        owner.report_status(tr(str(exc)))
        return False

    baseline = owner._model_edit_baseline(manager, graph)
    plotter = manager.plotter
    key = uuid4().hex
    previews = {}
    options = []
    for index, (span, _face) in enumerate(authored, 1):
        label = 'Loft span {index}' if is_loft_span_id(span) else 'Extrusion span {index}'
        options.append((tr(label).format(index=index), span))

    def current():
        return baseline() and manager.plotter is plotter

    def remove(index):
        prior = previews.pop(index, None)
        if prior is not None and plotter.actors.get(f'generated-span-preview-{key}-{index}') is prior:
            plotter.remove_actor(prior, render=False)

    def highlight(index, enabled):
        remove(index)
        try:
            if enabled and current():
                face = authored[index][1]
                mesh = b123d_to_pro_mesh(face)
                name = f'generated-span-preview-{key}-{index}'
                actor = previews[index] = plotter.add_mesh(mesh, name=name, color='#f4a62a', opacity=.76,
                                                           pickable=False, reset_camera=False, render=False)
                actor.UseBoundsOff()
                mapper = actor.GetMapper()
                mapper.SetResolveCoincidentTopologyToPolygonOffset()
                mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(-4., -4.)
        finally:
            plotter.render()

    def candidate(selected):
        if not current():
            raise ValueError('The model changed while editing the surface.')
        ids = set(selected)
        if len(selected) != len(ids) or not ids or not ids.issubset(span for span, _ in authored):
            raise ValueError('Select at least one authored span.')
        steps = tuple(Feature.create(tr('Extracted Shell Span {index}').format(index=index),
                                     EXTRACT_GENERATED_SPAN_KIND, {'span': span}, shell_id)
                      for index, (span, _) in enumerate(authored, 1) if span in ids)
        reviewed = graph.inserting(len(graph.features), steps)
        if any(not isinstance(reviewed.results.get(step.id), SurfaceBody) for step in steps):
            raise ValueError('Could not identify the exact authored shell span.')
        return reviewed

    selected = manager.project_selection.shell_region(shell_id)
    dialog = UnstitchSurfaceDialog(candidate, graph.feature_name(shell_id), options, highlight, owner.window,
                                   generated=True, initial=selected.source_face_ids if selected is not None else (),
                                   translate=tr)
    try:
        if owner.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None:
            return False
        if not current() or not owner._direct_model_allowed():
            owner.report_status(tr('The model changed while editing the surface.'))
            return False
        count = len(dialog.candidate.features) - len(graph.features)
        if manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True) is False:
            return False
    finally:
        for index in tuple(previews):
            remove(index)
        plotter.render()
        dialog.deleteLater()
    owner.report_status(tr('Extracted {count} exact shell span(s). The source shell was kept.').format(count=count))
    return True
