"""Several documents in one viewport, each with its own model and history."""
from dataclasses import dataclass
from pathlib import Path

from PySide6 import QtCore, QtWidgets

from UI.model.snapshot import load_snapshot


@dataclass
class Document:
    path: str | None = None
    title: str = 'Untitled'
    state: dict | None = None
    baseline: object = None
    dirty: bool = False


class StartPanel(QtWidgets.QFrame):
    def __init__(self, owner, documents):
        super().__init__(owner.viewport)
        self.documents = documents
        self.setObjectName('startPanel')
        self.setAccessibleName('Start working')
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        heading = QtWidgets.QLabel('FluentCAD')
        heading.setObjectName('startPanelTitle')
        layout.addWidget(heading)
        actions = QtWidgets.QHBoxLayout()
        for label, callback in (
                ('Create Sketch', lambda: owner.command_actions['sketch'].trigger()),
                ('Open Project…', lambda: documents.open_file()),
                ('Recover…', lambda: documents.open_recovery())):
            button = QtWidgets.QPushButton(label)
            button.clicked.connect(callback)
            actions.addWidget(button)
        layout.addLayout(actions)
        self.recovery_notice = QtWidgets.QLabel('Recovery snapshots are available.')
        layout.addWidget(self.recovery_notice)
        self.recent = QtWidgets.QListWidget()
        self.recent.setAccessibleName('Recent projects')
        self.recent.setMaximumHeight(180)
        self.recent.itemActivated.connect(lambda item: documents.open_file(path=item.data(QtCore.Qt.UserRole)))
        self.recent.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.recent.customContextMenuRequested.connect(self.recent_menu)
        layout.addWidget(self.recent)
        owner.viewport.installEventFilter(self)
        self.hide()

    def eventFilter(self, watched, event):
        if event.type() in (QtCore.QEvent.Resize, QtCore.QEvent.Show):
            self.reposition()
        return super().eventFilter(watched, event)

    def reposition(self):
        width = min(455, max(180, self.parentWidget().width() - 30))
        height = min(self.sizeHint().height(), max(100, self.parentWidget().height() - 26))
        self.setGeometry((self.parentWidget().width() - width) // 2, (self.parentWidget().height() - height) // 2, width, height)

    def refresh(self):
        self.recent.clear()
        owner = self.documents.owner
        directory = owner.recovery.directory
        self.recovery_notice.setVisible(owner.preferences['recovery_on_start'] and directory is not None
                                        and directory.is_dir() and next(directory.glob('*.fcad'), None) is not None)
        pinned = self.documents.read_paths('pinned')
        paths = list(dict.fromkeys([*pinned, *self.documents.read_paths('recent')]))
        for path in paths:
            item = QtWidgets.QListWidgetItem(('★  ' if path in pinned else '') + Path(path).name)
            item.setData(QtCore.Qt.UserRole, path)
            item.setToolTip(path)
            self.recent.addItem(item)
        self.recent.setVisible(bool(paths))
        self.reposition()

    def recent_menu(self, point):
        item = self.recent.itemAt(point)
        if item is None:
            return
        path = item.data(QtCore.Qt.UserRole)
        pinned = path in self.documents.read_paths('pinned')
        menu = QtWidgets.QMenu(self.recent)
        menu.addAction('Unpin project' if pinned else 'Pin project', lambda: self.documents.pin(path, not pinned))
        menu.addAction('Remove from recent projects', lambda: self.documents.remove_recent(path))
        menu.exec(self.recent.viewport().mapToGlobal(point))
        menu.deleteLater()


class Documents:
    def __init__(self, owner, tabs):
        self.owner = owner
        self.tabs = tabs
        self.documents = [Document()]
        self.index = 0
        self.switching = False
        self.start = StartPanel(owner, self)
        self.tabs.addTab('Untitled')
        self.tabs.currentChanged.connect(self.switch)
        self.tabs.tabCloseRequested.connect(self.close)
        self.start.refresh()
        self.refresh()

    @property
    def current(self):
        return self.documents[self.index]

    def read_paths(self, key):
        value = self.owner.settings.value(f'documents/{key}', [])
        return [str(path) for path in value] if isinstance(value, list) else [value] if isinstance(value, str) else []

    def remember(self, path):
        recent = [item for item in self.read_paths('recent') if item != path]
        self.owner.settings.setValue('documents/recent', [path, *recent][:16])
        self.refresh_project_lists()

    def remove_recent(self, path):
        self.owner.settings.setValue('documents/recent', [item for item in self.read_paths('recent') if item != path])
        self.pin(path, False)

    def pin(self, path, enabled):
        pinned = [item for item in self.read_paths('pinned') if item != path]
        self.owner.settings.setValue('documents/pinned', [path, *pinned] if enabled else pinned)
        self.refresh_project_lists()

    def refresh_project_lists(self):
        self.start.refresh()
        if (panel := getattr(self.owner, 'data_panel', None)) is not None and not panel.isHidden():
            panel.refresh()

    def refresh(self):
        if self.switching:
            return
        owner = self.owner
        manager = owner.action_manager
        document = self.current
        fingerprint = owner.document_fingerprint()
        if fingerprint is not None or not manager.interaction_locked and not manager.sketch_editing:
            document.dirty = fingerprint != document.baseline
        self.tabs.setTabText(self.index, document.title + (' *' if document.dirty else ''))
        self.tabs.setTabToolTip(self.index, document.path or document.title)
        show = (getattr(owner, 'show_start_screen', True) and manager.current_part is None and manager.parametric_graph is None
                and not manager.sketch_editing and not manager.selecting_sketch_plane and not manager.interaction_locked)
        self.start.setVisible(show)
        if show:
            self.start.raise_()

    def can_switch(self):
        return not self.owner.action_manager.interaction_locked and self.owner.panel_inputs.active_dialog is None

    def capture(self):
        owner = self.owner
        owner.recovery.capture()
        self.refresh()
        self.current.state = owner.capture_document_state()

    def switch(self, index):
        if self.switching or not 0 <= index < len(self.documents) or index == self.index:
            return
        if not self.can_switch():
            with QtCore.QSignalBlocker(self.tabs):
                self.tabs.setCurrentIndex(self.index)
            self.owner.report_status('Finish or cancel the open operation to switch documents.')
            return
        try:
            self.capture()
        except (ValueError, RuntimeError) as exc:
            with QtCore.QSignalBlocker(self.tabs):
                self.tabs.setCurrentIndex(self.index)
            self.owner.report_status(str(exc))
            return
        self.switching = True
        try:
            self.index = index
            doc = self.current
            self.owner.restore_document_state(doc.state, doc.path)
            if doc.path is not None and doc.baseline is None and not doc.dirty:
                doc.baseline = self.owner.document_fingerprint()
        finally:
            self.switching = False
        self.refresh()

    def add(self, document):
        if not self.can_switch():
            self.owner.report_status('Finish or cancel the open operation first.')
            return False
        manager = self.owner.action_manager
        if (len(self.documents) == 1 and not self.current.path and manager.current_part is None
                and manager.parametric_graph is None and not manager.sketch_editing):
            self.switching = True
            try:
                self.documents[0] = document
                self.owner.restore_document_state(document.state, document.path)
                if document.path is not None:
                    document.baseline = self.owner.document_fingerprint()
            finally:
                self.switching = False
            self.refresh()
            return True
        self.documents.append(document)
        index = self.tabs.addTab(document.title)
        self.tabs.setCurrentIndex(index)
        if self.index != index:
            self.documents.pop()
            self.tabs.removeTab(index)
            return False
        return True

    def new(self):
        self.add(Document())

    def close(self, index):
        if not 0 <= index < len(self.documents) or not self.can_switch():
            return
        if index == self.index:
            self.refresh()
        document = self.documents[index]
        if document.dirty:
            choice = QtWidgets.QMessageBox.question(self.owner.window, 'Close Project', f'Save changes to {document.title}?',
                        QtWidgets.QMessageBox.Save | QtWidgets.QMessageBox.Discard | QtWidgets.QMessageBox.Cancel,
                        QtWidgets.QMessageBox.Save)
            if choice == QtWidgets.QMessageBox.Cancel:
                return
            if choice == QtWidgets.QMessageBox.Save:
                if self.index != index:
                    self.tabs.setCurrentIndex(index)
                if self.index != index or not self.save():
                    return
        if len(self.documents) == 1:
            self.switching = True
            try:
                self.documents[0] = Document()
                self.owner.restore_document_state(None, None)
            finally:
                self.switching = False
            self.refresh()
            return
        if index == self.index:
            target = index - 1 if index > 0 else index + 1
            self.tabs.setCurrentIndex(target)
            if self.index == index:
                return
        self.documents.pop(index)
        if self.index > index:
            self.index -= 1
        with QtCore.QSignalBlocker(self.tabs):
            self.tabs.removeTab(index)
            self.tabs.setCurrentIndex(self.index)
        self.refresh()

    def open_recovery(self):
        directory = self.owner.recovery.directory
        if directory is not None and directory.is_dir():
            paths = [item for item in directory.glob('*.fcad') if item.is_file()]
            if paths:
                choices = sorted(paths, key=lambda item: item.stat().st_mtime, reverse=True)
                labels = [item.stem for item in choices]
                label, ok = self.owner.panel_inputs.getItem(self.owner.window, 'Recover Project', 'Saved recovery snapshot',
                                                             labels, 0, False)
                if ok:
                    self.open_file(path=choices[labels.index(label)], recover=True)
                return
        self.open_file(recover=True)

    def open_file(self, *, path=None, recover=False):
        owner = self.owner
        if not self.can_switch():
            owner.report_status('Finish or cancel the open operation first.')
            return False
        if path is None:
            directory = str(owner.recovery.directory) if recover and owner.recovery.directory else ''
            path, _ = QtWidgets.QFileDialog.getOpenFileName(owner.window, 'Recover Project' if recover else 'Open Project',
                                                            directory, 'FluentCAD model (*.fcad)')
            if not path:
                return False
        path = str(Path(path).resolve())
        if not recover:
            for index, document in enumerate(self.documents):
                if document.path == path:
                    self.tabs.setCurrentIndex(index)
                    return True
        try:
            data = load_snapshot(path, include_planes=True, include_timeline=True, include_feature_graph=True,
                                 include_graph_history=True, include_visibility=True, include_units=True,
                                 include_sketch_draft=True, include_view=True)
            state = owner.document_state_from_snapshot(data)
            restored = recover or state['draft'] is not None
            document = Document(None if restored else path, Path(path).stem, state, dirty=restored)
            if not self.add(document):
                return False
            if not restored:
                self.remember(path)
                owner.recovery.saved()
            owner.report_status('Unfinished sketch recovered.' if state['draft'] is not None else f'Opened {Path(path).name}')
            return True
        except (OSError, ValueError, RuntimeError) as exc:
            QtWidgets.QMessageBox.warning(owner.window, 'Open Project', str(exc))
            return False

    def save(self, *, save_as=False):
        owner = self.owner
        manager = owner.action_manager
        if manager.sketch_editing or manager.pending_sketch or manager.selecting_sketch_plane or manager.interaction_locked:
            owner.report_status('Finish the sketch or operation before saving.')
            return False
        if manager.current_part is None and manager.parametric_graph is None:
            owner.report_status('Create a sketch or solid body before saving.')
            return False
        path = self.current.path
        if not path or save_as:
            path, _ = QtWidgets.QFileDialog.getSaveFileName(owner.window, 'Save Project', path or '', 'FluentCAD model (*.fcad)')
            if not path:
                return False
            if not Path(path).suffix:
                path += '.fcad'
        path = str(Path(path).resolve())
        if any(document is not self.current and document.path == path for document in self.documents):
            owner.report_status('That project is open in another tab. Choose a different path.')
            return False
        try:
            owner.write_document_snapshot(path)
        except (OSError, ValueError, RuntimeError) as exc:
            QtWidgets.QMessageBox.warning(owner.window, 'Save Project', str(exc))
            return False
        self.current.path = path
        self.current.title = Path(path).stem
        owner.set_document_path(path)
        self.current.baseline = owner.document_fingerprint()
        owner.recovery.saved()
        self.remember(path)
        self.refresh()
        owner.report_status(f'Saved {Path(path).name}')
        return True
