"""Browser Save Copy As: a reviewed component snapshot, not an assembly link."""

from pathlib import Path

from PySide6 import QtWidgets

from UI.main.model_change_review import review_hosted_model_change
from UI.main.project_workspaces import project_filename
from UI.model.component_project_copy import component_copy_members, write_component_project


def save_component_copy_as(owner, occurrence):
    tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
    documents, manager = owner.documents, owner.action_manager
    document, graph = documents.current, manager.parametric_graph
    if (not owner._direct_model_allowed() or not documents.can_switch()
            or manager.active_component_occurrence is not None or graph is None
            or manager.current_part is not graph.latest_solid):
        owner.report_status(tr('Finish the open operation and return to the root component first.'))
        return False

    fingerprint = owner.document_fingerprint()
    before = graph.to_data()
    units = manager.document_units
    document_meshes = getattr(owner, 'document_meshes', tuple)
    meshes = document_meshes()

    def current():
        return (owner.documents is documents and documents.current is document
                and owner.action_manager is manager and manager.parametric_graph is graph
                and manager.current_part is graph.latest_solid and manager.active_component_occurrence is None
                and owner._direct_model_allowed() and documents.can_switch()
                and owner.document_fingerprint() == fingerprint and graph.to_data() == before
                and document_meshes() is meshes)

    try:
        record, members, owned = component_copy_members(graph, occurrence, meshes)
        name = record.definition.name
        try:
            suggested = project_filename(name)
        except ValueError:
            suggested = 'Component.fcad'
        initial = str(Path(document.path).parent / suggested) if document.path else suggested
        title = tr('Save Component Copy As…')
        filename, _ = QtWidgets.QFileDialog.getSaveFileName(
            owner.window, title, initial, tr('FluentCAD model (*.fcad)'),
            options=QtWidgets.QFileDialog.Option.DontConfirmOverwrite)
        if not filename or not current():
            return False
        path = Path(filename).absolute()
        path = path.with_name(project_filename(path.name))
        if documents.document_at_path(path) is not None:
            raise ValueError('That project is open in another tab. Choose a different path.')
        rows = [name, tr('Solid bodies: {count}').format(count=len(members)),
                tr('Mesh bodies: {count}').format(count=len(owned)), str(path)]
        if review_hosted_model_change(
                owner, identity='saveComponentProjectCopy', title='Save Component Copy As…',
                prompt='Save the selected component as a new independent project?',
                explanation='The copy keeps solids, owned meshes, placement and solid materials, not the assembly history.',
                action='Save Component Copy', details=('Component and destination:', rows),
                project_review=True) is not True:
            return False
        result = write_component_project(path, graph, occurrence, units, current, meshes=meshes)
        documents.remember(str(result))
        owner.report_status(tr('Saved independent component copy: {name}').format(name=result.name))
        return True
    except (OSError, ValueError, RuntimeError) as error:
        owner.report_status(tr(str(error)))
        return False
