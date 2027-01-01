"""Bridge the Projects sidebar's network queue to the normal document tabs."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

from PySide6 import QtCore, QtWidgets as W

from UI.main.button_labels import PanelButton
from UI.main.document_tabs import Document
from UI.main.fusion_source_history import attach_source_history, recovery_notice
from UI.main.fusion_team_strings import translator
from UI.model import fusion_documents
from UI.model.portable_project import MAX_PROJECT_BYTES


def _report(page, message):
    page.message.setText(message)
    page.panel.owner.report_status(message)


def _choose_member(page, assembly, opened):
    """Do not infer a root transform or flatten unplaced external references."""
    tr = page.tr_text
    chooser = page.review = W.QWidget(page)
    layout = W.QVBoxLayout(chooser)
    layout.setContentsMargins(0, 0, 0, 0)
    heading = W.QLabel(tr('Could not reconstruct this assembly. Open a separate F3D component instead.'))
    heading.setWordWrap(True)
    heading.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
    layout.addWidget(heading)
    files = W.QListWidget()
    files.setObjectName('fusionAssemblyMembers')
    files.setTextElideMode(QtCore.Qt.ElideMiddle)
    files.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
    files.addItems([name for name, _ in assembly.entries])
    layout.addWidget(files, 1)
    select = PanelButton(tr('Open component'))
    select.setObjectName('fusionPrimary')
    select.setEnabled(False)
    files.currentRowChanged.connect(lambda row: select.setEnabled(row >= 0))
    layout.addWidget(select)
    back = PanelButton(tr('Cancel'))
    back.clicked.connect(page.dismiss_review)
    layout.addWidget(back)

    def load():
        index = files.currentRow()
        if index < 0 or page.review is not chooser or page.job:
            return
        page.dismiss_review()
        cancel = page.cancel = Event()
        page.start(lambda: fusion_documents.open_member(assembly, index, cancel), opened,
                   note=tr('Opening cloud project…'), failed=lambda error: _report(page, error), opening=True)

    files.itemActivated.connect(load)
    select.clicked.connect(load)
    page.content.addWidget(chooser)
    page.main.hide()
    chooser.show()
    files.setFocus()


class CloudStepLoader:
    """Keep the prepared viewport together with this particular open request."""
    def __init__(self, cancel):
        self.cancel = cancel
        self.display = None

    def __call__(self, source):
        from UI.main.geometry_jobs import LARGE_STEP, process
        from UI.model.fusion_geometry import _solid
        if source.stat().st_size < LARGE_STEP:
            return _solid(source)
        result = process.evaluate(dict(kind='stream', path=str(source)), cancel=self.cancel)
        if result is None:
            raise fusion_documents.FusionError('Opening cancelled.')
        self.display = result.display
        return result.graph

    def prepare(self, state):
        if self.display is not None and self.display.part is state.get('current'):
            state['prepared_display'] = self.display


def open_cloud(page, entry):
    owner = page.panel.owner
    docs = owner.documents
    tr = page.tr_text
    if not docs.can_switch():
        _report(page, tr('Finish or cancel the open operation first.'))
        return
    team, account = page.team, page.account_key
    project, folder = page.project.id, page.stack[-1][0]
    for index, doc in enumerate(docs.documents):
        if doc.fusion and doc.fusion.matches(project, entry.id, account):
            docs.tabs.setCurrentIndex(index)
            if docs.current is doc:
                docs.dismiss_home()
                _report(page, tr('Already open in FluentCAD.'))
            return
    active = docs.current
    cancel = page.cancel = Event()
    load_step = CloudStepLoader(cancel)
    if entry.kind == 'designs' or Path(entry.name).suffix.lower() in ('.step', '.stp', '.f3d'):
        from UI.main.geometry_jobs import process
        process.prewarm()

    def opened(result):
        if (not page.isVisible() or owner.documents is not docs or docs.current is not active
                or not docs.can_switch() or page.team is not team or page.account_key is not account):
            _report(page, tr('The workspace changed. Open the cloud file again.'))
            return
        if isinstance(result, fusion_documents.AssemblyParts):
            _choose_member(page, result, opened)
            return
        names = [page.files.item(i).text() for i in range(page.files.count())]
        names.extend(doc.fusion.name for doc in docs.documents if doc.fusion and
                     doc.fusion.account is account and doc.fusion.project == project and doc.fusion.folder == folder)
        link = result.link.available_name(names)
        try:
            state = owner.document_state_from_snapshot(result.snapshot)
            load_step.prepare(state)
            doc = Document(title=Path(link.name).stem, state=state, default_title=False,
                           fusion=link, dirty=state.get('draft') is not None)
            if not docs.add(doc):
                return
        except (ValueError, RuntimeError, OSError):
            _report(page, tr('Could not open this file in FluentCAD.'))
            return
        attach_source_history(owner, doc, result.source_history)
        if doc.dirty:
            doc.baseline = None
            docs.refresh()
        if link.version:
            message = tr('Opened {name} · v{number}').format(name=link.name, number=link.version.number)
        else:
            message = tr('Ctrl+S creates {name} in this Fusion Team folder.').format(name=link.name)
        if result.geometry_only:
            assembly = bool(state['graph'].steps_of_kind('component_create'))
            if assembly:
                warning = tr('Some components were imported without their original history.')
            elif result.source_history:
                warning = recovery_notice(owner)
            else:
                warning = tr('Only the geometry was recovered. The original history is unavailable.')
            message = warning + ' ' + message
        _report(page, message)

    page.start(lambda: fusion_documents.open_entry(team, project, folder, entry, account, cancel,
                                                   step_loader=load_step),
               opened, note=tr('Opening cloud project…'), failed=lambda error: _report(page, error), opening=True)


def save_cloud(docs, document):
    """Capture exactly this edit. Network I/O must not block the Qt event loop."""
    owner, link = docs.owner, document.fusion
    panel = owner.data_panel
    page = panel.fusion_page
    tr = translator(getattr(owner, 'shell_language', None))
    if not page or panel.project_offline or not page.team or link.account is not page.account_key:
        owner.report_status(tr('Cloud session unavailable. Reconnect or use Save As for a local copy.'))
        return False
    if page.job or page.review:
        owner.report_status(tr('Finish the current Fusion Team operation before saving.'))
        return False
    team = page.team
    fingerprint = owner.document_fingerprint()
    try:
        with TemporaryDirectory(prefix='fluentcad-save-') as work:
            path = Path(work) / 'project.fcad'
            owner.write_document_snapshot(path)
            if path.stat().st_size > MAX_PROJECT_BYTES:
                raise ValueError('Project too large.')
            payload = path.read_bytes()
    except (OSError, ValueError, RuntimeError):
        owner.report_status(tr('Could not prepare the cloud snapshot. Use Save As for a local copy.'))
        return False
    if (docs.current is not document or document.fusion is not link or page.team is not team
            or page.job or panel.project_offline or owner.document_fingerprint() != fingerprint):
        owner.report_status(tr('The project changed. Open Save again.'))
        return False
    document.fusion_saving = True
    document.fusion_fingerprint = fingerprint
    docs.refresh()

    def finish(updated, error=''):
        document.fusion_saving = False
        index = docs.index_of(document)
        if index < 0 or document.fusion is not link:
            return
        if updated:
            document.fusion = updated
            document.baseline = fingerprint
            document.dirty = document.fusion_fingerprint != fingerprint
        document.fusion_fingerprint = None
        if docs.current is document:
            docs.refresh()
            if updated and not document.dirty and owner.document_fingerprint() == fingerprint:
                owner.recovery.saved()
        else:
            docs._label_project_tab(index, document)
        if not updated:
            _report(page, error)
            return
        note = tr('Saved to Fusion Team · {name} · v{number}').format(
            name=link.name, number=updated.version.number)
        if document.dirty:
            note += ' ' + tr('Newer edits are still unsaved.')
        _report(page, note)
        if (page.team is team and page.project and page.project.id == link.project
                and page.stack and page.stack[-1][0] == link.folder):
            if link.version:
                page.update_card(updated.version.item, updated.version)
                history = getattr(panel, 'history', None)
                if history and history.cloud is page and history.source.id == updated.version.item:
                    history.saved(updated.version.number)
            else:
                page.browse(page.stack, note, updated.version.item)

    note = tr('Saving to Fusion Team…')
    owner.report_status(note)
    page.start(lambda: fusion_documents.publish_snapshot(team, link, payload), finish,
               failed=lambda error: finish(None, error), note=note)
    return True
