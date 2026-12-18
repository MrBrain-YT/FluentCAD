"""Review and save a certified pair of selected faces for Slider Tangency."""

from PySide6 import QtWidgets

from UI.main.model_change_review import review_hosted_model_change
from UI.model.document_units import LENGTH_UNITS
from UI.model.tangent_relationship import prepare_tangent_relationship


def open_tangent_relationship(owner):
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
    graph, part = manager.parametric_graph, manager.current_part
    if graph is None or part is None or part is not graph.latest_solid or manager.active_component_occurrence is not None:
        owner.report_status(tr('Open a root assembly with one active Slider joint.'))
        return False
    document = getattr(getattr(owner, 'documents', None), 'current', None)
    revision = graph.to_data()
    units = manager.document_units

    def selected():
        return tuple(sorted({index for index in {*manager.selected_face_ids, manager.selected_face_id}
                             if index >= 0}))

    indices = selected()
    try:
        feature, proof = prepare_tangent_relationship(graph, indices)
        title = tr('Tangent Relationship')
        scale = LENGTH_UNITS[units]
        prompt = tr('Maintain exact cylinder-to-plane contact over Slider travel {low:g} to {high:g} {unit}?').format(
            low=proof.minimum / scale, high=proof.maximum / scale, unit=units)
        details = tr('The current pose stays unchanged. Drives outside this certified face contact will be rejected.')
        accepted = review_hosted_model_change(owner, identity='sliderTangencyReview', title=title,
                                              prompt=prompt, explanation=details, action=tr('Add Relationship'))
        if accepted is None:
            accepted = QtWidgets.QMessageBox.question(owner.window, title, prompt + '\n' + details,
                                                       QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.Cancel,
                                                       QtWidgets.QMessageBox.Cancel) == QtWidgets.QMessageBox.Yes
        if not accepted:
            return False
        if (owner.action_manager is not manager or not owner._direct_model_allowed()
                or manager.active_component_occurrence is not None or manager.document_units != units
                or manager.parametric_graph is not graph or manager.current_part is not part
                or revision != graph.to_data() or selected() != indices
                or getattr(getattr(owner, 'documents', None), 'current', None) is not document):
            raise ValueError('The model or selected faces changed. Reopen Tangent Relationship.')
        candidate = graph.inserting(len(graph.features), [feature])
        if feature.id not in candidate.results or candidate.latest_solid is not part:
            raise ValueError(candidate.blocked.get(feature.id, 'The Tangency relationship could not be saved.'))
        manager.install_parametric_graph(candidate, preserve_camera=True)
        owner.report_status(tr('Slider tangency saved.'))
        return True
    except (ValueError, RuntimeError) as error:
        owner.report_status(tr(str(error)))
        return False
