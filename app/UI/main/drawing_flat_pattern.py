"""Review and explicitly advance a pinned flat-pattern drawing revision."""
from dataclasses import replace
from pathlib import Path

from PySide6 import QtCore, QtWidgets
from PySide6.QtSvgWidgets import QSvgWidget

from UI.main.document_tabs import Document
from UI.main.drawing_from_design import save_reviewed_drawing_svg
from UI.main.external_component_commands import (
    _current_path, _document_context, _linked_source_allowed, _pick_source, _translate,
)
from UI.main.project_access_mode import project_access
from UI.model.derive_solid import derive_graph_digest
from UI.model.drawing_base_view import SCALES
from UI.model.drawing_flat_pattern import (FLAT_DRAWING_KIND, flat_drawing_arguments, flat_drawing_svg,
                                           read_flat_drawing_source, rebuild_flat_drawing)
from UI.model.feature_graph import Feature, FeatureGraph


class FlatDrawingDialog(QtWidgets.QDialog):
    def __init__(self, owner, source, check, translate, *, previous=None):
        super().__init__(owner.window)
        tr = translate
        self.setObjectName('reviewFlatDrawingRevision' if previous else 'flatDrawingFromDesign')
        self.setWindowTitle(tr('Update Flat Drawing Source' if previous else 'Drawing From Flat Pattern'))
        self.reviewed = None
        self.source = source
        self.check = check
        self.tr = tr
        self.previous = previous
        self.pattern = QtWidgets.QComboBox()
        for identity, (step, _) in source.patterns.items():
            self.pattern.addItem(step.name, identity)
        self.scale = QtWidgets.QComboBox()
        for scale in SCALES:
            self.scale.addItem(scale, scale)
        self.centers = QtWidgets.QCheckBox(tr('Bend center lines'))
        self.extents = QtWidgets.QCheckBox(tr('Bend extent lines'))
        self.paper = QSvgWidget()
        self.paper.setMinimumHeight(155)
        self.message = QtWidgets.QLabel()
        self.message.setTextFormat(QtCore.Qt.PlainText)
        self.message.setWordWrap(True)
        self.preview_button = QtWidgets.QPushButton(tr('Preview'))
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.ok = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        form = QtWidgets.QFormLayout(self)
        source_rows = [(tr('Source'), f'{source.basename} · {source.revision[:12]}')]
        if previous is not None:
            source_rows.insert(0, (tr('Current revision'), previous.revision[:12]))
        for label, value in source_rows:
            widget = QtWidgets.QLabel(value)
            widget.setTextFormat(QtCore.Qt.PlainText)
            widget.setWordWrap(True)
            form.addRow(label, widget)
        form.addRow(tr('Flat Pattern'), self.pattern)
        form.addRow(tr('Scale'), self.scale)
        for widget in (self.centers, self.extents, self.paper, self.message, self.preview_button, buttons):
            form.addRow(widget)
        if previous:
            self.pattern.setCurrentIndex(self.pattern.findData(previous.pattern_id))
            self.pattern.setEnabled(False)
            self.scale.setCurrentIndex(self.scale.findData(previous.scale))
            self.centers.setChecked(previous.centerline)
            self.extents.setChecked(previous.extents)
        else:
            self.scale.setCurrentIndex(self.scale.findData('1:1'))
            self.sync_pattern()
        self.pattern.currentIndexChanged.connect(self.sync_pattern)
        self.scale.currentIndexChanged.connect(self.invalidate)
        for widget in (self.centers, self.extents):
            widget.toggled.connect(self.invalidate)
        self.preview_button.clicked.connect(self.preview)
        buttons.accepted.connect(lambda: self.accept() if self.reviewed is not None else None)
        buttons.rejected.connect(self.reject)
        self.invalidate()

    def sync_pattern(self, *_):
        pick = self.source.patterns.get(self.pattern.currentData())
        if pick:
            self.centers.setChecked(pick[0].parameters['centerline'])
            self.extents.setChecked(pick[0].parameters['extents'])
        self.invalidate()

    def invalidate(self, *_):
        self.reviewed = None
        self.ok.setEnabled(False)
        self.message.clear()
        self.paper.load(QtCore.QByteArray())

    def preview(self):
        self.invalidate()
        try:
            self.check()
            args = flat_drawing_arguments(self.source, self.pattern.currentData(), self.scale.currentData(),
                                          guides=(self.centers.isChecked(), self.extents.isChecked()))
            result = rebuild_flat_drawing(args)
            self.paper.load(QtCore.QByteArray(flat_drawing_svg(result)))
            if not self.paper.renderer().isValid():
                raise ValueError('The flat drawing preview is unavailable.')
            self.reviewed = args
            self.ok.setEnabled(True)
        except (ValueError, RuntimeError) as exc:
            self.message.setText(self.tr(str(exc)))


def _pin(owner):
    manager = owner.action_manager
    context = _document_context(owner)
    access = project_access(owner)
    graph = context[1]
    revision = graph.to_data() if graph is not None else None
    original_path = _current_path(owner)
    units = manager.document_units

    def check(*, in_panel=False):
        if (project_access(owner) != access or owner.action_manager is not manager
                or (not in_panel and not owner._direct_model_allowed())
                or manager.active_component_occurrence is not None or _current_path(owner) != original_path
                or manager.document_units != units
                or not all(a is b for a, b in zip(context, _document_context(owner), strict=True))
                or (graph is not None and graph.to_data() != revision)):
            raise ValueError('The drawing or design changed. Reopen this command.')

    return manager, graph, check


def _review(owner, source, check, *, previous=None):
    dialog = FlatDrawingDialog(owner, source, lambda: check(in_panel=True), _translate(owner), previous=previous)
    try:
        if owner.exec_viewport_tool(dialog) == QtWidgets.QDialog.Accepted:
            return dialog.reviewed
        return None
    finally:
        dialog.deleteLater()


def new_flat_pattern_drawing(owner):
    if not _linked_source_allowed(owner):
        return False
    tr = _translate(owner)
    manager, graph, check = _pin(owner)
    path = _current_path(owner)
    if not path or graph is None or manager.current_part is None or not owner.documents.can_switch():
        owner.report_status(tr('Save the sheet design before creating a linked flat drawing.'))
        return False
    try:
        check()
        source = read_flat_drawing_source(path)
        if source.graph_digest != derive_graph_digest(graph):
            raise ValueError('Save the latest sheet design before creating a linked flat drawing.')
        args = _review(owner, source, check)
        if args is None:
            return False
        check()
        if not owner.documents.can_switch() or read_flat_drawing_source(path).revision != source.revision:
            raise ValueError('The saved sheet design changed after preview.')
        baseline = FeatureGraph()
        step = Feature.create(tr('Flat Pattern Drawing'), FLAT_DRAWING_KIND, args)
        result = baseline.inserting(0, (step,))
        title = tr('{name} (Flat Drawing)').format(name=Path(path).stem)
        doc = Document(title=title, dirty=True, state={'graph': result, 'current': None, 'units': manager.document_units,
                                                       'history': {'undo': [baseline.to_data()], 'redo': []}})
        if not owner.documents.add(doc, reuse_blank=False):
            return False
        owner.report_status(tr('Opened a separate unsaved flat drawing. The folded design is unchanged.'))
        return True
    except (OSError, ValueError, RuntimeError) as exc:
        owner.report_status(tr(str(exc)))
        return False


def active_flat_drawing(graph):
    if graph is None:
        return None
    matches = tuple(step for step in graph.features if step.kind == FLAT_DRAWING_KIND and step.id in graph.results)
    return matches[0] if len(matches) == 1 else None


def update_flat_pattern_drawing(owner):
    tr = _translate(owner)
    manager, graph, check = _pin(owner)
    step = active_flat_drawing(graph)
    if step is None:
        owner.report_status(tr('Open a drawing with an active saved flat pattern.'))
        return False
    previous = graph.results[step.id]
    current_path = _current_path(owner)
    try:
        check()
        selected = _pick_source(owner, 'Choose a saved revision of the sheet design')
        if not selected:
            return False
        check()
        source = read_flat_drawing_source(selected, current_path)
        if source.basename.casefold() != previous.basename.casefold() or previous.pattern_id not in source.patterns:
            raise ValueError('Choose a revision of the same sheet design with the same saved Flat Pattern.')
        args = _review(owner, source, check, previous=previous)
        if args is None:
            return False
        check()
        if read_flat_drawing_source(selected, current_path).revision != source.revision:
            raise ValueError('The saved sheet design changed after preview.')
        if args == step.parameters:
            return False
        candidate = graph.replacing(replace(step, parameters=args))
        if step.id not in candidate.results or candidate.blocked.keys() & graph.results.keys():
            raise ValueError('The flat drawing revision could not be updated.')
        manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True)
        owner.report_status(tr('Updated the pinned flat drawing. The source design is unchanged.'))
        return True
    except (OSError, ValueError, RuntimeError) as exc:
        owner.report_status(tr(str(exc)))
        return False


def export_flat_pattern_drawing(owner, graph, step, check_context):
    tr = _translate(owner)
    sheet = graph.results[step.id]
    data = flat_drawing_svg(sheet)

    def check():
        check_context()
        if graph.results.get(step.id) is not sheet:
            raise ValueError('The drawing changed. Review the export again.')

    panel = QtWidgets.QDialog(owner.window)
    panel.setObjectName('reviewFlatDrawingSvg')
    panel.setWindowTitle(tr('Export Drawing SVG'))
    form = QtWidgets.QVBoxLayout(panel)
    info = QtWidgets.QLabel(f'{sheet.basename} · {sheet.revision[:12]} · {sheet.scale}')
    info.setTextFormat(QtCore.Qt.PlainText)
    form.addWidget(info)
    paper = QSvgWidget()
    paper.setMinimumHeight(160)
    paper.load(QtCore.QByteArray(data))
    form.addWidget(paper)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
    buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(paper.renderer().isValid())
    buttons.accepted.connect(panel.accept)
    buttons.rejected.connect(panel.reject)
    form.addWidget(buttons)
    try:
        if owner.exec_viewport_tool(panel) != QtWidgets.QDialog.Accepted:
            return False
        check()
        return save_reviewed_drawing_svg(owner, data, check)
    finally:
        panel.deleteLater()
