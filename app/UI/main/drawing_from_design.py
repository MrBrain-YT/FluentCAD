"""Start a separate local drawing from one saved, revision-pinned design body."""
from dataclasses import replace
from pathlib import Path

from PySide6 import QtWidgets

from UI.main.document_tabs import Document
from UI.main.drawing_base_view_dialog import DrawingBaseViewDialog
from UI.main.external_component_commands import _current_path, _document_context, _translate
from UI.model.derive_solid import derive_graph_digest, prepare_derive_insert, read_derive_source
from UI.model.drawing_base_view import DRAWING_BASE_VIEW_KIND, rebuild_drawing_base_view
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.drawing_projected_view import DRAWING_PROJECTED_VIEW_KIND, PLACEMENT_LABELS, rebuild_projected_view
from UI.main.drawing_base_view_dialog import DrawingSheetPreview


TITLE = 'Drawing From Design…'


def drawing_from_design(owner):
    tr = _translate(owner)
    documents = owner.documents
    manager = owner.action_manager
    _, graph, part = context = _document_context(owner)
    path = _current_path(owner)
    if (path is None or graph is None or part is None or not owner._direct_model_allowed()
            or manager.active_component_occurrence is not None or not documents.can_switch()):
        owner.report_status(tr('Save the root parametric design before creating a linked drawing.'))
        return False
    original = graph.to_data()
    units = manager.document_units
    dialog = None

    def current():
        live = _document_context(owner)
        return (owner.action_manager is manager and all(a is b for a, b in zip(context, live, strict=True))
                and graph.to_data() == original and _current_path(owner) == path and manager.document_units == units
                and manager.active_component_occurrence is None)

    try:
        source = read_derive_source(path)
        # Compare actual saved parametric history, not the name of the tab.
        if derive_graph_digest(graph) != source.graph_digest:
            raise ValueError('The open design differs from its saved revision. Save it before creating a drawing.')
        bodies = {body.identity: body for body in source.bodies}
        if not bodies:
            raise ValueError('The saved design has no supported solid body for a drawing.')

        def preview(settings):
            if not current():
                raise ValueError('The design changed. Reopen Drawing From Design.')
            identity = settings.get('body_id')
            if identity not in bodies:
                raise ValueError('Choose a body from the saved source design.')
            return rebuild_drawing_base_view(bodies[identity].shape, (identity,), settings)

        caption = f'{source.basename} · {source.revision[:12]}'
        dialog = DrawingBaseViewDialog(owner, caption, [(body.identity, body.name) for body in source.bodies],
                                       preview, tr)
        dialog.setObjectName('drawingFromSavedDesign')
        dialog.setWindowTitle(tr(TITLE))
        if owner.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted or dialog.settings is None:
            return False
        if not current() or not owner._direct_model_allowed() or not documents.can_switch():
            raise ValueError('The design changed. Reopen Drawing From Design.')
        reviewed = read_derive_source(path)
        if reviewed.revision != source.revision:
            raise ValueError('The saved design changed after preview. Reopen Drawing From Design.')

        selected = dialog.settings['body_id']
        baseline = FeatureGraph()
        derived, link_id = prepare_derive_insert(baseline, reviewed, (selected,))
        linked_body, = derived.body_names[link_id]
        base = Feature.create(tr('Base Drawing View'), DRAWING_BASE_VIEW_KIND,
                              {**dialog.settings, 'body_id': linked_body}, link_id)
        candidate = derived.inserting(len(derived.features), [base])
        if base.id not in candidate.results:
            raise ValueError(candidate.blocked.get(base.id, 'The linked base drawing view could not be created.'))
        new = Document(title=tr('{name} (Drawing)').format(name=Path(path).stem), dirty=True, state={
            'graph': candidate, 'current': candidate.latest_solid, 'units': units,
            'history': {'undo': [baseline.to_data()], 'redo': []},
        })
        if not documents.add(new, reuse_blank=False):
            return False
        owner.report_status(tr('Opened a separate unsaved drawing. Update the Derive link to use a newer saved source.'))
        return True
    except (OSError, RuntimeError, ValueError) as exc:
        owner.report_status(tr(str(exc)))
        return False
    finally:
        if dialog is not None:
            dialog.deleteLater()


def update_drawing_source(owner):
    """Review a replacement of the one source link used by the current drawing."""
    from UI.main.derive_commands import derive_command
    from UI.model.derive_solid import DERIVE_KIND

    tr = _translate(owner)
    manager = owner.action_manager
    graph = manager.parametric_graph
    if graph is None or not owner._direct_model_allowed() or manager.active_component_occurrence is not None:
        return False
    links = set()
    for step in graph.features:
        if step.kind == DRAWING_BASE_VIEW_KIND and step.id in graph.results:
            source = graph.feature_step(step.input_id)
            if source is not None and source.kind == DERIVE_KIND and source.id in graph.results:
                links.add(source.id)
    if len(links) != 1:
        owner.report_status(tr('Open a drawing that uses exactly one active Derive source.'))
        return False
    return derive_command(owner, next(iter(links)), 'update')



def add_projected_drawing_view(owner, *, edit_id=None):
    tr = _translate(owner)
    manager = owner.action_manager
    document, graph, part = pin = _document_context(owner)
    if graph is None or not owner._direct_model_allowed():
        return False
    editing = graph.feature_step(edit_id) if edit_id is not None else None
    if edit_id is not None and (editing is None or editing.kind != DRAWING_PROJECTED_VIEW_KIND
                                or edit_id not in graph.results):
        return False
    bases = [item for item in graph.features if item.kind == DRAWING_BASE_VIEW_KIND and item.id in graph.results]
    if not bases:
        owner.report_status(tr('Create a base drawing view first.'))
        return False
    revision = graph.to_data()
    by_id = {item.id: item for item in bases}
    panel = QtWidgets.QDialog(owner.window)
    panel.setObjectName('drawingProjectedView')
    panel.setWindowTitle(tr('Projected Drawing View'))
    form = QtWidgets.QFormLayout(panel)
    base = QtWidgets.QComboBox()
    for item in bases:
        base.addItem(item.name, item.id)
    placement = QtWidgets.QComboBox()
    for key, label in PLACEMENT_LABELS.items():
        placement.addItem(tr(label), key)
    gap = QtWidgets.QDoubleSpinBox()
    gap.setRange(1., 75.)
    gap.setValue(12.)
    gap.setSuffix(' mm')
    if editing:
        base.setCurrentIndex(base.findData(editing.input_id))
        base.setEnabled(False)
        placement.setCurrentIndex(placement.findData(editing.parameters['placement']))
        gap.setValue(editing.parameters['gap'])
    form.addRow(tr('Base drawing view'), base)
    form.addRow(tr('Placement'), placement)
    form.addRow(tr('Paper gap'), gap)
    sheet = DrawingSheetPreview()
    form.addRow(sheet)
    message = QtWidgets.QLabel()
    message.setWordWrap(True)
    from PySide6 import QtCore
    message.setTextFormat(QtCore.Qt.PlainText)
    form.addRow(message)
    preview = QtWidgets.QPushButton(tr('Preview'))
    form.addRow(preview)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
    form.addRow(buttons)
    ok = buttons.button(QtWidgets.QDialogButtonBox.Ok)
    ready = None

    def invalidate(*_):
        nonlocal ready
        ready = None
        ok.setEnabled(False)
        sheet.set_views()
        message.clear()

    def build():
        nonlocal ready
        invalidate()
        try:
            parent = by_id[base.currentData()]
            args = {'placement': placement.currentData(), 'gap': gap.value()}
            step = (replace(editing, parameters=args) if editing else
                    Feature.create(tr('Projected Drawing View'), DRAWING_PROJECTED_VIEW_KIND, args, parent.id))
            candidate = graph.replacing(step) if editing else graph.inserting(len(graph.features), (step,))
            if step.id not in candidate.results:
                raise ValueError(candidate.blocked.get(step.id, 'Could not create this projected view.'))
            broken = candidate.blocked.keys() & graph.results.keys()
            if broken:
                raise ValueError(candidate.blocked[next(f.id for f in graph.features if f.id in broken)])
            view = candidate.results[step.id]
            ready = candidate
            sheet.set_views((view.parent, (0., 0.)), (view.child, view.offset))
            message.clear()
            ok.setEnabled(True)
        except (ValueError, RuntimeError) as error:
            message.setText(tr(str(error)))

    invalidate()
    for signal in (base.currentIndexChanged, placement.currentIndexChanged, gap.valueChanged):
        signal.connect(invalidate)
    preview.clicked.connect(build)
    buttons.accepted.connect(panel.accept)
    buttons.rejected.connect(panel.reject)
    try:
        if owner.exec_viewport_tool(panel) != QtWidgets.QDialog.Accepted or ready is None:
            return False
        if (owner.action_manager is not manager or not all(a is b for a, b in zip(pin, _document_context(owner), strict=True))
                or graph.to_data() != revision or not owner._direct_model_allowed()):
            raise ValueError('The drawing changed. Reopen Projected Drawing View.')
        manager.install_parametric_graph(ready, allow_empty=True, preserve_camera=True)
        owner.report_status(tr('Projected drawing view updated.' if editing else 'Projected drawing view added.'))
        return True
    except (ValueError, RuntimeError) as error:
        owner.report_status(tr(str(error)))
        return False
    finally:
        panel.deleteLater()


def export_drawing_svg(owner):
    from UI.main.drawing_svg_dialog import DrawingSvgDialog
    from UI.main.export_overwrite_review import review_export_targets
    from UI.model.drawing_svg import write_drawing_svg

    tr = _translate(owner)
    manager = owner.action_manager
    snapshot = _document_context(owner)
    graph = snapshot[1]
    if graph is None or not owner._direct_model_allowed():
        return False
    bases = {f'{i}. {step.name}': step for i, step in enumerate(graph.features, 1)
             if step.kind == DRAWING_BASE_VIEW_KIND and step.id in graph.results}
    if not bases:
        owner.report_status(tr('Create a base drawing view first.'))
        return False
    revision = graph.to_data()
    title = tr('Export Drawing SVG')
    witnesses = ()

    def check():
        if (owner.action_manager is not manager or graph.to_data() != revision
                or not all(a is b for a, b in zip(snapshot, _document_context(owner), strict=True))
                or any(graph.results.get(key) is not result for key, result in witnesses)):
            raise ValueError('The drawing changed. Review the export again.')

    try:
        panel = DrawingSvgDialog(owner, graph, bases, check, tr)
        try:
            if owner.exec_viewport_tool(panel) != QtWidgets.QDialog.Accepted or panel.reviewed is None:
                return False
            data, witnesses = panel.reviewed
        finally:
            panel.deleteLater()
        check()
        dialog = QtWidgets.QFileDialog(owner.window, title, 'Drawing.svg', tr('SVG drawing (*.svg)'))
        dialog.setAcceptMode(QtWidgets.QFileDialog.AcceptMode.AcceptSave)
        dialog.setDefaultSuffix('svg')
        dialog.setOption(QtWidgets.QFileDialog.Option.DontConfirmOverwrite)
        try:
            paths = dialog.selectedFiles() if dialog.exec() == QtWidgets.QDialog.Accepted else ()
        finally:
            dialog.deleteLater()
        if not paths:
            return False
        check()
        target = Path(paths[0]).absolute()
        if not target.suffix:
            target = target.with_suffix('.svg')
        if target.suffix.casefold() != '.svg':
            raise ValueError('Choose a .svg drawing filename.')
        unchanged = review_export_targets(owner, (target,), identity='drawingSvgOverwrite', title=title,
                                          prompt='Replace the existing drawing SVG?', translate=tr)
        if unchanged is None:
            return False
        def guard():
            check()
            unchanged()
        write_drawing_svg(target, data, guard)
        owner.report_status(tr('Drawing exported: {name}').format(name=target.name))
        return True
    except (OSError, RuntimeError, ValueError) as exc:
        owner.report_status(tr(str(exc)))
        return False


def update_drawing_views(owner):
    """Regenerate the vector caches without mutating source geometry/history."""
    from UI.model.drawing_refresh import refreshed_drawing_results

    tr = _translate(owner)
    manager = owner.action_manager
    pin = _document_context(owner)
    graph = pin[1]
    if graph is None or not owner._direct_model_allowed():
        return False
    try:
        revision = graph.to_data()
        replacements = refreshed_drawing_results(graph)
        if not replacements:
            raise ValueError('Open a drawing with at least one active base view.')
        if (owner.action_manager is not manager or not all(a is b for a, b in zip(
                pin, _document_context(owner), strict=True)) or graph.to_data() != revision):
            raise ValueError('The drawing changed. Reopen Update Drawing.')
        if any(identity not in graph.results for identity in replacements):
            raise ValueError('The drawing no longer contains all of the reviewed views.')
        graph.results = {**graph.results, **replacements}
        owner.report_status(tr('Updated drawing views: {count}').format(count=len(replacements)))
        return True
    except (ValueError, RuntimeError) as exc:
        owner.report_status(tr(str(exc)))
        return False
