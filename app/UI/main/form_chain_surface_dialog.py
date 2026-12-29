"""Review and publish ordinary faces from the saved exact Form shell."""

from uuid import uuid4

from PySide6 import QtCore, QtWidgets

from UI.main.form_chain_chart_picker import FormChainChartPicker
from UI.main.unstitch_surface_dialog import UnstitchSurfaceDialog
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.feature_graph import Feature
from UI.model.form_bridge_chain import FORM_BRIDGE_CHAIN_KIND, check_saved_form_bridge_chain
from UI.model.form_chain_surface import FORM_CHAIN_SURFACE_KIND


def _review_chart_selection(dialog, translate):
    row = QtWidgets.QVBoxLayout()
    count = QtWidgets.QLabel()
    count.setObjectName('selectedFormChainChartCount')
    count.setWordWrap(True)
    row.addWidget(count)
    clear = QtWidgets.QPushButton(translate('Clear Form chart selection'))
    clear.setObjectName('clearFormChainChartSelection')
    clear.setAutoDefault(False)
    row.addWidget(clear, alignment=QtCore.Qt.AlignmentFlag.AlignLeft)
    dialog.layout().insertRow(2, row)

    def update(*_):
        chosen = sum(check.isChecked() for check in dialog.faces)
        count.setText(translate('Original charts selected: {count} of {total}.').format(
            count=chosen, total=len(dialog.faces)))
        clear.setEnabled(chosen > 0)

    def clear_selection():
        for check in dialog.faces:
            if check.isChecked():
                check.setChecked(False)
        update()

    clear.clicked.connect(clear_selection)
    for check in dialog.faces:
        check.toggled.connect(update)
    update()


def open_copy_form_chain_charts(owner, surface_id):
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    graph = manager.parametric_graph
    tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
    step = graph.feature_step(surface_id) if graph is not None else None
    if step is None or step.suppressed or step.kind != FORM_BRIDGE_CHAIN_KIND or manager.active_component_occurrence is not None:
        owner.report_status(tr('Choose a finished Form chain in the Browser.'))
        return False
    try:
        checked = check_saved_form_bridge_chain(step, graph.features, graph.results)
    except (ValueError, RuntimeError) as error:
        owner.report_status(tr(str(error)))
        return False

    authored = dict(zip(checked.source_ids, checked.source_faces, strict=True))
    existing = {item.parameters['source_face_id'] for item in graph.features
                if item.kind == FORM_CHAIN_SURFACE_KIND and item.input_id == surface_id and item.id in graph.results}
    options = [(tr('Face {index}: {source}').format(index=index, source=graph.feature_name(key)), key)
               for index, key in enumerate(authored, 1) if key not in existing]
    if not options:
        owner.report_status(tr('All original charts of this Form chain already have linked ordinary surfaces.'))
        return False
    eligible = {key for _, key in options}
    baseline = owner._model_edit_baseline(manager, graph)
    shell = graph.results[surface_id]
    plotter = manager.plotter
    preview_tag = 'form-chain-chart-preview-' + uuid4().hex
    previews = {}

    def current():
        return (baseline() and manager.active_component_occurrence is None and manager.plotter is plotter
                and graph.results.get(surface_id) is shell)

    def remove(index):
        actor = previews.pop(index, None)
        if actor is not None and plotter.actors.get(f'{preview_tag}-{index}') is actor:
            plotter.remove_actor(actor, render=False)

    def highlight(index, enabled):
        remove(index)
        try:
            if enabled:
                if not current():
                    raise ValueError('The model changed while editing the surface.')
                _, identity = options[index]
                mesh = b123d_to_pro_mesh(authored[identity])
                actor = previews[index] = plotter.add_mesh(
                    mesh, name=f'{preview_tag}-{index}', color='#f4a62a', opacity=.82,
                    pickable=False, reset_camera=False, render=False)
                actor.UseBoundsOff()
                mapper = actor.GetMapper()
                mapper.SetResolveCoincidentTopologyToPolygonOffset()
                mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(-6., -6.)
        finally:
            plotter.render()

    def candidate(identities):
        if not current():
            raise ValueError('The model changed while editing the surface.')
        selected = set(identities)
        if not selected or len(selected) != len(identities) or not selected <= eligible:
            raise ValueError('Select at least one original Form chart.')
        steps = tuple(Feature.create(tr('Copied Form Chart: {name}').format(name=graph.feature_name(key))[:128],
                                     FORM_CHAIN_SURFACE_KIND, {'source_face_id': key}, surface_id)
                      for key in authored if key in selected)
        draft = graph.inserting(len(graph.features), steps)
        for addition in steps:
            if addition.id not in draft.results:
                raise ValueError(draft.blocked.get(addition.id, 'Could not copy the native Form chain chart.'))
        return draft

    region = manager.project_selection.shell_region(surface_id)
    initial = tuple(key for key in region.source_face_ids if key in eligible) if region else ()
    dialog = UnstitchSurfaceDialog(candidate, step.name, options, highlight, owner.window,
                                   form_chain=True, initial=initial, translate=tr)
    canvas = FormChainChartPicker(owner, dialog, graph, surface_id, current, tr)
    _review_chart_selection(dialog, tr)
    try:
        if owner.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None:
            return False
        canvas.close()
        if not current() or not owner._direct_model_allowed():
            owner.report_status(tr('The model changed while editing the surface.'))
            return False
        count = len(dialog.candidate.features) - len(graph.features)
        if manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True) is False:
            return False
    finally:
        canvas.close()
        for index in tuple(previews):
            remove(index)
        plotter.render()
        dialog.deleteLater()
    owner.report_status(tr('Created {count} linked surface copies. The Form chain was kept.').format(count=count))
    return True
