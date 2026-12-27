"""Start a separate local drawing from one saved, revision-pinned design body."""
from dataclasses import replace
from pathlib import Path

from PySide6 import QtCore, QtWidgets

from UI.main.document_tabs import Document
from UI.main.drawing_base_view_dialog import DrawingBaseViewDialog, DrawingSheetPreview
from UI.main.external_component_commands import _current_path, _document_context, _linked_source_allowed, _translate
from UI.main.project_access_mode import project_access
from UI.model.derive_solid import derive_graph_digest, prepare_derive_insert, read_derive_source
from UI.model.drawing_base_view import DRAWING_BASE_VIEW_KIND, rebuild_drawing_base_view
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.drawing_projected_view import DRAWING_PROJECTED_VIEW_KIND, PLACEMENT_LABELS


TITLE = 'Drawing From Design…'


def drawing_from_design(owner):
    if not _linked_source_allowed(owner):
        return False
    access = project_access(owner)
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
        return (project_access(owner) == access and owner.action_manager is manager
                and all(a is b for a, b in zip(context, live, strict=True))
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
    return derive_command(owner, next(iter(links)), 'update', viewport_review=True)



def edit_base_drawing_view(owner, edit_id):
    from UI.main.drawing_dimension_dialog import validate_drawing_sheet

    tr = _translate(owner)
    manager = owner.action_manager
    pin = _document_context(owner)
    graph = pin[1]
    if graph is None or not owner._direct_model_allowed() or manager.active_component_occurrence is not None:
        return False
    step = graph.feature_step(edit_id)
    if step is None or step.kind != DRAWING_BASE_VIEW_KIND or edit_id not in graph.results:
        return False
    revision = graph.to_data()
    source = graph.results.get(step.input_id)
    names = graph.body_names.get(step.input_id, ())
    if source is None or not names:
        return False

    def ready():
        return (owner.action_manager is manager and graph.to_data() == revision
                and all(a is b for a, b in zip(pin, _document_context(owner), strict=True)))

    def preview(params):
        if not ready():
            raise ValueError('The drawing changed. Reopen Base Drawing View.')
        trial = graph.replacing(replace(step, parameters=params))
        if edit_id not in trial.results or trial.blocked.keys() & graph.results.keys():
            raise ValueError('The new base view would invalidate a dependent drawing view or dimension.')
        validate_drawing_sheet(trial, edit_id)
        return trial.results[edit_id]

    dialog = DrawingBaseViewDialog(owner, step.name,
                                   [(key, tr('Body {number}').format(number=i)) for i, key in enumerate(names, 1)],
                                   preview, tr, initial=step.parameters)
    dialog.setObjectName('editBaseDrawingView')
    try:
        if owner.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted or dialog.settings is None:
            return False
        if not ready() or not owner._direct_model_allowed():
            raise ValueError('The drawing changed. Reopen Base Drawing View.')
        if dialog.settings == step.parameters:
            return False
        preview(dialog.settings)
        candidate = graph.replacing(replace(step, parameters=dialog.settings))
        manager.install_parametric_graph(candidate, preserve_camera=True)
        owner.report_status(tr('Base drawing view updated.'))
        return True
    except (ValueError, RuntimeError) as exc:
        owner.report_status(tr(str(exc)))
        return False
    finally:
        dialog.deleteLater()


def add_projected_drawing_view(owner, *, edit_id=None):
    from UI.main.drawing_dimension_dialog import sheet_children, validate_drawing_sheet

    tr = _translate(owner)
    manager = owner.action_manager
    pin = _document_context(owner)
    graph = pin[1]
    if graph is None or not owner._direct_model_allowed() or manager.active_component_occurrence is not None:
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
    gap = QtWidgets.QDoubleSpinBox()
    gap.setDecimals(3)
    gap.setRange(1., 75.)
    gap.setValue(12.)
    gap.setSuffix(' mm')
    form.addRow(tr('Base drawing view'), base)
    if editing:
        base.setCurrentIndex(base.findData(editing.input_id))
        base.setEnabled(False)
        placement = QtWidgets.QComboBox()
        for key, label in PLACEMENT_LABELS.items():
            placement.addItem(tr(label), key)
        placement.setCurrentIndex(placement.findData(editing.parameters['placement']))
        gap.setValue(editing.parameters['gap'])
        form.addRow(tr('Placement'), placement)
        directions = {}
    else:
        placement = None
        grid = QtWidgets.QGridLayout()
        directions = {}
        for i, (key, label) in enumerate(PLACEMENT_LABELS.items()):
            widget = QtWidgets.QCheckBox(tr(label))
            widget.setObjectName(f'drawingProjection-{key}')
            directions[key] = widget
            grid.addWidget(widget, i // 2, i % 2)
        form.addRow(tr('Projection directions'), grid)
    gap.setObjectName('drawingProjectionGap')
    form.addRow(tr('Paper gap'), gap)
    sheet = DrawingSheetPreview()
    form.addRow(sheet)
    message = QtWidgets.QLabel()
    message.setWordWrap(True)
    message.setTextFormat(QtCore.Qt.PlainText)
    form.addRow(message)
    preview = QtWidgets.QPushButton(tr('Preview'))
    preview.setObjectName('previewDrawingProjections')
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
            if (owner.action_manager is not manager or graph.to_data() != revision
                    or not all(a is b for a, b in zip(pin, _document_context(owner), strict=True))):
                raise ValueError('The drawing changed. Reopen Projected Drawing View.')
            parent = by_id[base.currentData()]
            if editing:
                args = {'placement': placement.currentData(), 'gap': gap.value()}
                steps = (replace(editing, parameters=args),)
                candidate = graph.replacing(steps[0])
            else:
                steps = tuple(Feature.create(tr('Projected Drawing View'), DRAWING_PROJECTED_VIEW_KIND,
                                             {'placement': key, 'gap': gap.value()}, parent.id)
                              for key, widget in directions.items() if widget.isChecked() and widget.isEnabled())
                if not steps:
                    raise ValueError('Select at least one free projection direction.')
                candidate = graph.inserting(len(graph.features), steps)
            for step in steps:
                if step.id not in candidate.results:
                    raise ValueError(candidate.blocked.get(step.id, 'Could not create this projected view.'))
            broken = candidate.blocked.keys() & graph.results.keys()
            if broken:
                raise ValueError(candidate.blocked[next(f.id for f in graph.features if f.id in broken)])
            views = sheet_children(candidate, parent.id)
            validate_drawing_sheet(candidate, parent.id)
            ready = candidate
            sheet.set_views((candidate.results[parent.id], (0., 0.)),
                            *((view.child, view.offset) for view in views))
            message.clear()
            ok.setEnabled(True)
        except (ValueError, RuntimeError) as error:
            message.setText(tr(str(error)))

    def sync_directions(*_):
        if directions:
            occupied = {step.parameters.get('placement') for step in graph.features
                        if step.kind == DRAWING_PROJECTED_VIEW_KIND and step.input_id == base.currentData()
                        and step.id in graph.results}
            for key, widget in directions.items():
                with QtCore.QSignalBlocker(widget):
                    widget.setEnabled(key not in occupied)
                    widget.setChecked(False)
            first = next((widget for widget in directions.values() if widget.isEnabled()), None)
            if first is not None:
                with QtCore.QSignalBlocker(first):
                    first.setChecked(True)
        invalidate()

    sync_directions()
    base.currentIndexChanged.connect(sync_directions)
    gap.valueChanged.connect(invalidate)
    if placement is not None:
        placement.currentIndexChanged.connect(invalidate)
    else:
        for widget in directions.values():
            widget.toggled.connect(invalidate)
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
        owner.report_status(tr('Projected drawing view updated.' if editing else 'Projected drawing views added.'))
        return True
    except (ValueError, RuntimeError) as error:
        owner.report_status(tr(str(error)))
        return False
    finally:
        panel.deleteLater()


def export_drawing_svg(owner):
    return _export_reviewed_sheet(owner,'svg')


def export_drawing_pdf(owner):
    return _export_reviewed_sheet(owner,'pdf')


def _export_reviewed_sheet(owner, output):
    from UI.main.drawing_svg_dialog import DrawingSvgDialog

    tr = _translate(owner)
    manager = owner.action_manager
    snapshot = _document_context(owner)
    graph = snapshot[1]
    if graph is None or not owner._direct_model_allowed():
        return False
    bases = {f'{i}. {step.name}': step for i, step in enumerate(graph.features, 1)
             if step.kind == DRAWING_BASE_VIEW_KIND and step.id in graph.results}
    revision = graph.to_data()
    witnesses = ()

    def check():
        if (owner.action_manager is not manager or graph.to_data() != revision
                or not all(a is b for a, b in zip(snapshot, _document_context(owner), strict=True))
                or any(graph.results.get(key) is not result for key, result in witnesses)):
            raise ValueError('The drawing changed. Review the export again.')

    try:
        from UI.main.drawing_flat_pattern import active_flat_drawing, export_flat_pattern_drawing

        if flat := active_flat_drawing(graph):
            if output == 'svg':
                return export_flat_pattern_drawing(owner, graph, flat, check)
            from UI.model.drawing_flat_pattern import flat_drawing_svg
            from UI.main.drawing_sheet_dialog import DrawingSheetDialog

            data = flat_drawing_svg(graph.results[flat.id])
            panel = DrawingSheetDialog(owner, [(flat.id, flat.name)], lambda key: data, tr, review_export=True)
            try:
                if owner.exec_viewport_tool(panel) != QtWidgets.QDialog.Accepted or not panel.paper.renderer().isValid():
                    return False
            finally:
                panel.deleteLater()
            witnesses = ((flat.id, graph.results[flat.id]),)
            check()
            return save_reviewed_drawing_pdf(owner, data, check)
        if not bases:
            raise ValueError('Create a base drawing view first.')
        panel = (DrawingSvgDialog(owner, graph, bases, check, tr) if output == 'svg'
                 else DrawingSvgDialog(owner, graph, bases, check, tr, output='pdf'))
        try:
            if owner.exec_viewport_tool(panel) != QtWidgets.QDialog.Accepted or panel.reviewed is None:
                return False
            data, witnesses = panel.reviewed
        finally:
            panel.deleteLater()
        check()
        return (save_reviewed_drawing_svg(owner, data, check) if output == 'svg'
                else save_reviewed_drawing_pdf(owner, data, check))
    except (OSError, RuntimeError, ValueError) as exc:
        owner.report_status(tr(str(exc)))
        return False


def save_reviewed_drawing_svg(owner, data, check):
    from UI.model.drawing_svg import write_drawing_svg
    return _save_reviewed_drawing(owner, data, check, 'svg', write_drawing_svg)


def save_reviewed_drawing_pdf(owner, data, check):
    from UI.main.drawing_pdf_export import write_reviewed_drawing_pdf
    return _save_reviewed_drawing(owner, data, check, 'pdf', write_reviewed_drawing_pdf)


def _save_reviewed_drawing(owner, data, check, output, writer):
    from UI.main.export_overwrite_review import review_export_targets

    tr = _translate(owner)
    title = tr('Export Drawing SVG' if output == 'svg' else 'Export Drawing PDF')
    file_filter = tr('SVG drawing (*.svg)' if output == 'svg' else 'PDF drawing (*.pdf)')
    suffix = '.' + output
    dialog = QtWidgets.QFileDialog(owner.window, title, 'Drawing' + suffix, file_filter)
    dialog.setAcceptMode(QtWidgets.QFileDialog.AcceptMode.AcceptSave)
    dialog.setDefaultSuffix(output)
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
        target = target.with_suffix(suffix)
    if target.suffix.casefold() != suffix:
        raise ValueError('Choose a .svg drawing filename.' if output == 'svg' else 'Choose a .pdf drawing filename.')
    unchanged = review_export_targets(owner, (target,), identity='drawingSvgOverwrite' if output == 'svg' else 'drawingPdfOverwrite',
                                      title=title, prompt='Replace the existing drawing SVG?' if output == 'svg'
                                      else 'Replace the existing drawing PDF?', translate=tr)
    if unchanged is None:
        return False

    def guard():
        check()
        unchanged()

    writer(target, data, guard)
    owner.report_status(tr('Drawing exported: {name}').format(name=target.name))
    return True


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
