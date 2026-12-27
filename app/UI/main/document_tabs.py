"""Several documents in one viewport, each with its own model and history."""
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6 import QtCore, QtWidgets

from UI.main.workspace_controls import chrome_button
from UI.main.icons import tool_icon
from UI.main.panel_inputs import PanelInputs, run_viewport_tool

from UI.main.project_access_mode import project_access
from UI.model.snapshot import load_snapshot

if TYPE_CHECKING:
    from UI.main.offline_document_recovery import OfflineRecoveryState
    from UI.model.offline_linked_recovery import LinkedOfflineRecoveryEntry
    from UI.model.offline_project_copy import OfflineWorkspace


def _tracked_revision(path):
    if path:
        from UI.model.named_project_versions import project_revision
        try:
            return project_revision(Path(path))
        except (OSError, ValueError, RuntimeError):
            return None
    return None


@dataclass
class Document:
    path: str | None = None
    title: str = 'Untitled'
    state: dict | None = None
    baseline: object = None
    dirty: bool = False
    shared_source: str | None = None
    shared_output: str | None = None
    file_revision: tuple | None = None
    default_title: bool = True
    offline_copy_workspace: "OfflineWorkspace | None" = None
    resident_bundle_workspace: "OfflineWorkspace | None" = None
    offline_recovery: "OfflineRecoveryState | None" = None
    linked_recovery_source: "LinkedOfflineRecoveryEntry | None" = None


class StartPanel(QtWidgets.QFrame):
    def __init__(self, owner, documents):
        super().__init__(owner.viewport)
        self.documents = documents
        self.setObjectName('startPanel')
        self.setAccessibleName('Start working')
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        header = QtWidgets.QHBoxLayout()
        heading = QtWidgets.QLabel('FluentCAD · Home')
        heading.setObjectName('startPanelTitle')
        header.addWidget(heading, 1)
        header.addWidget(chrome_button('close_panel', 'Close Home', documents.dismiss_home))
        layout.addLayout(header)
        actions = QtWidgets.QGridLayout()
        for index, (label, callback) in enumerate((
                ('New Design', documents.new),
                ('Create Sketch', lambda: owner.command_actions['sketch'].trigger()),
                ('Open Project…', documents.open_file),
                ('Recover…', documents.open_recovery))):
            button = QtWidgets.QPushButton(label)
            button.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            button.clicked.connect(lambda _checked=False, action=callback: self._run(action))
            actions.addWidget(button, index // 2, index % 2)
        layout.addLayout(actions)
        self.recovery_notice = QtWidgets.QLabel('Recovery snapshots are available.')
        layout.addWidget(self.recovery_notice)
        self.recent = QtWidgets.QListWidget()
        self.recent.setAccessibleName('Recent projects')
        self.recent.setMaximumHeight(180)
        self.recent.itemActivated.connect(
            lambda item: self._run(lambda: documents.open_file(path=item.data(QtCore.Qt.UserRole))))
        self.recent.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.recent.customContextMenuRequested.connect(self.recent_menu)
        layout.addWidget(self.recent)
        owner.viewport.installEventFilter(self)
        self.hide()

    def _run(self, callback):
        self.documents.dismiss_home()
        callback()

    def eventFilter(self, watched, event):
        if event.type() in (QtCore.QEvent.Resize, QtCore.QEvent.Show):
            self.reposition()
        return super().eventFilter(watched, event)

    def hideEvent(self, event):
        super().hideEvent(event)
        # Exposing a native VTK child underneath this Qt overlay does not
        # reliably invalidate its entire canvas on Windows. Queue a fresh
        # frame after the Home overlay has been removed.
        plotter = getattr(self.documents.owner, 'plotter', None)
        if plotter is not None and plotter.isVisible():
            plotter.update()

    def reposition(self):
        width = min(455, max(180, self.parentWidget().width() - 30))
        height = min(self.sizeHint().height(), max(100, self.parentWidget().height() - 26))
        self.setGeometry((self.parentWidget().width() - width) // 2, (self.parentWidget().height() - height) // 2, width, height)

    def refresh(self):
        self.recent.clear()
        owner = self.documents.owner
        offline = self.documents.project_offline()
        available = False
        if owner.preferences['recovery_on_start']:
            if offline:
                available = self.documents.has_offline_recovery()
            else:
                directory = owner.recovery.directory
                available = directory is not None and directory.is_dir() and next(directory.glob('*.fcad'), None) is not None
        self.recovery_notice.setVisible(available)
        pinned = () if offline else self.documents.read_paths('pinned')
        paths = () if offline else dict.fromkeys([*pinned, *self.documents.read_paths('recent')])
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


class DocumentTabBar(QtWidgets.QTabBar):
    """Keep canvas activation separate from the click-and-drag tab gesture."""

    gesture_finished = QtCore.Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.press = None
        self.drag_index = -1
        self.dragged = False

    def tabInserted(self, index):
        super().tabInserted(index)
        self.setTabIcon(index, tool_icon('document'))
        if not self.tabsClosable():
            return
        side = QtWidgets.QTabBar.ButtonPosition(
            self.style().styleHint(QtWidgets.QStyle.SH_TabBar_CloseButtonPosition, None, self))
        native = self.tabButton(index, side)
        button = chrome_button('close_panel', 'Close design tab', neutral=True)
        button.setObjectName('documentTabClose')
        button.setIconSize(QtCore.QSize(14, 14))
        button.setFixedSize(20, 20)
        button.setFocusPolicy(QtCore.Qt.NoFocus)
        self.setTabButton(index, side, button)
        if native is not None:
            native.deleteLater()

        def close():
            live = next((i for i in range(self.count()) if self.tabButton(i, side) is button), -1)
            if live >= 0:
                self.tabCloseRequested.emit(live)

        button.clicked.connect(close)

    @property
    def defers_switch(self):
        return self.press is not None

    def mousePressEvent(self, event):
        index = self.tabAt(event.position().toPoint())
        if event.button() == QtCore.Qt.LeftButton and index >= 0:
            self.press = event.position().toPoint()
            self.drag_index = index
            self.dragged = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.press is not None and event.buttons() & QtCore.Qt.LeftButton:
            point = event.position().toPoint()
            delta = point - self.press
            if not self.dragged and abs(delta.x()) >= QtWidgets.QApplication.startDragDistance():
                self.dragged = True
                self.setCursor(QtCore.Qt.ClosedHandCursor)
            if self.dragged:
                target = self.tabAt(point)
                if target >= 0 and target != self.drag_index:
                    self.moveTab(self.drag_index, target)
                    self.drag_index = target
                event.accept()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() == QtCore.Qt.LeftButton:
            self.finish_gesture()

    def event(self, event):
        if event.type() in (QtCore.QEvent.Hide, QtCore.QEvent.WindowDeactivate):
            self.finish_gesture(cancelled=True)
        return super().event(event)

    def finish_gesture(self, *, cancelled=False):
        if getattr(self, 'press', None) is not None:
            moved = self.dragged or cancelled
            self.press = None
            self.drag_index = -1
            self.dragged = False
            self.unsetCursor()
            self.gesture_finished.emit(moved)


class Documents:
    def __init__(self, owner, tabs):
        self.owner = owner
        self.tabs = tabs
        self.documents = [Document()]
        self.index = 0
        self.switching = False
        self.home_open = False
        self.home_dismissed = False
        self.start = StartPanel(owner, self)
        self.tabs.addTab(self._visible_project_title(self.current))
        self.tabs.setTabData(0, self.current)
        self.tabs.setMovable(True)
        self.tabs.currentChanged.connect(self.switch)
        self.tabs.tabMoved.connect(self.move)
        if hasattr(self.tabs, 'gesture_finished'):
            self.tabs.gesture_finished.connect(self.finish_tab_gesture)
        self.tabs.tabCloseRequested.connect(self.close)
        self.tabs.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.tabs.customContextMenuRequested.connect(self.show_tab_menu)
        self.start.refresh()
        self.refresh()
        self.install_drop_targets()

    def install_drop_targets(self):
        from UI.main.project_drop import ProjectDropTarget
        self.project_tab_drop = ProjectDropTarget(self.tabs, self.can_edit_for_project_drop, self.open_dropped_projects)
        plotter = getattr(self.owner, 'plotter', None)
        if isinstance(plotter, QtWidgets.QWidget):
            self.project_view_drop = ProjectDropTarget(plotter, self.can_insert_projects, self.insert_dropped_projects)

    def open_dropped_projects(self, paths):
        if not self.can_edit_for_project_drop():
            return
        for path in paths:
            if not self.open_file(path=path):
                break

    def can_edit_for_project_drop(self):
        manager = self.owner.action_manager
        return (self.can_switch() and not (manager.pending_sketch or manager.sketch_editing
                or manager.selecting_sketch_plane or getattr(self.owner, 'timeline_preview', None) is not None))

    def can_insert_projects(self):
        printing = getattr(self.owner, 'printing_workspace', None)
        return not self.project_offline() and self.can_edit_for_project_drop() and (printing is None or printing.isHidden())

    def insert_dropped_projects(self, paths):
        if self.project_offline():
            self._project_status('Project insertion is unavailable in Project Offline Mode.')
            return False
        if not self.can_insert_projects():
            self.owner.report_status('Finish or cancel the open operation and return to the end of the Timeline first.')
            return False
        from UI.model.project_insert import import_saved_projects
        try:
            count = import_saved_projects(self.owner.action_manager, paths)
        except (OSError, ValueError, RuntimeError) as exc:
            self.owner.report_status(str(exc))
            return False
        self.owner.report_status(f'Inserted {count} solid bodies from the dropped projects.')
        return True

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

    def document_at_path(self, path):
        resolved = Path(path).resolve()
        return next((doc for doc in self.documents
                     if doc.path is not None and Path(doc.path).resolve() == resolved), None)

    def project_renamed(self, old, target, document=None):
        target = str(Path(target).resolve())
        old = Path(old).resolve()
        for key in ('recent', 'pinned'):
            paths = [target if Path(path).resolve() == old else path for path in self.read_paths(key)]
            self.owner.settings.setValue(f'documents/{key}', list(dict.fromkeys(paths)))
        if document is not None:
            previous_revision = document.file_revision
            document.path, document.title = target, Path(target).stem
            observed = _tracked_revision(target)
            # A rename may alter ctime but must not silently adopt new bytes.
            if (previous_revision is not None and observed is not None
                    and previous_revision[:4] == observed[:4]):
                document.file_revision = observed
            index = self.index_of(document)
            if index >= 0:
                Documents._label_project_tab(self, index, document)
            if document is self.current:
                self.owner.set_document_path(target)
        self.refresh_project_lists()
        self.refresh()

    def refresh_project_lists(self):
        self.start.refresh()
        if (panel := getattr(self.owner, 'data_panel', None)) is not None and not panel.isHidden():
            panel.refresh()

    def _visible_project_title(self, document, translate=None):
        if translate is None:
            translate = getattr(getattr(self.owner, 'shell_language', None), 'text', str)
        # A filename or restored title can literally be "Untitled". Only
        # the default caption is vocabulary, not a document identifier.
        if document.default_title and document.path is None and document.title == 'Untitled':
            return translate('Untitled')
        return document.title

    def _label_project_tab(self, index, document, translate=None):
        title = Documents._visible_project_title(self, document, translate)
        self.tabs.setTabText(index, title + (' *' if document.dirty else ''))
        self.tabs.setTabToolTip(index, document.path or title)

    def set_language(self, translate):
        # Do not switch, reopen or recompute dirty state on a locale change.
        for index, document in enumerate(self.documents):
            Documents._label_project_tab(self, index, document, translate)

    def refresh(self):
        if self.switching:
            return
        owner = self.owner
        manager = owner.action_manager
        document = self.current
        fingerprint = owner.document_fingerprint()
        if fingerprint is not None or not manager.interaction_locked and not manager.sketch_editing:
            document.dirty = fingerprint != document.baseline
        Documents._label_project_tab(self, self.index, document)
        available = not (manager.sketch_editing or manager.selecting_sketch_plane or manager.interaction_locked)
        empty = (manager.current_part is None and manager.parametric_graph is None
                 and not (getattr(owner, 'mesh_scene', None) is not None and owner.document_meshes())
                 and getattr(getattr(owner, 'canvas_images', None), 'image', None) is None)
        preferences = getattr(owner, 'preferences', {})
        automatic = (empty and preferences.get('home_auto_show', False)
                     and not getattr(self, 'home_dismissed', False))
        show = available and (getattr(self, 'home_open', False) or automatic)
        if not available:
            self.home_open = False
        self.start.setVisible(show)
        if home := getattr(owner, 'home_button', None):
            with QtCore.QSignalBlocker(home):
                home.setChecked(show)
        if show:
            self.start.raise_()

    def toggle_home(self):
        manager = self.owner.action_manager
        if not self.can_switch() or manager.sketch_editing or manager.selecting_sketch_plane:
            self.owner.report_status('Finish or cancel the open operation before opening Home.')
            self.refresh()
        elif self.start.isVisible():
            self.dismiss_home()
        else:
            self.home_open = True
            self.home_dismissed = False
            self.start.refresh()
            self.refresh()

    def dismiss_home(self):
        self.home_open = False
        self.home_dismissed = True
        self.refresh()

    def index_of(self, document):
        return next((index for index, candidate in enumerate(self.documents) if candidate is document), -1)

    def move(self, source, target):
        if not 0 <= source < len(self.documents) or not 0 <= target < len(self.documents) or source == target:
            return
        active = self.current
        self.documents.insert(target, self.documents.pop(source))
        self.index = self.index_of(active)
        self.refresh()

    def finish_tab_gesture(self, moved):
        if moved:
            with QtCore.QSignalBlocker(self.tabs):
                self.tabs.setCurrentIndex(self.index)
            self.refresh()
        else:
            self.switch(self.tabs.currentIndex())

    def tab_menu(self, document):
        index = self.index_of(document)
        if index < 0:
            return None
        menu = QtWidgets.QMenu(self.tabs)
        close = menu.addAction('Close Tab', lambda: self.close(self.index_of(document)))
        close.setEnabled(self.can_switch())
        others = menu.addAction('Close Other Tabs', lambda: self.close_relative(document))
        right = menu.addAction('Close Tabs to the Right', lambda: self.close_relative(document, right_only=True))
        others.setEnabled(self.can_switch() and len(self.documents) > 1)
        right.setEnabled(self.can_switch() and index < len(self.documents) - 1)
        menu.addSeparator()

        def shift(delta):
            current = self.index_of(document)
            if 0 <= current < len(self.documents) and 0 <= current + delta < len(self.documents):
                self.tabs.moveTab(current, current + delta)

        menu.addAction('Move Tab Left', lambda: shift(-1)).setEnabled(index > 0)
        menu.addAction('Move Tab Right', lambda: shift(1)).setEnabled(index < len(self.documents) - 1)
        return menu

    def show_tab_menu(self, point):
        index = self.tabs.tabAt(point)
        if 0 <= index < len(self.documents):
            menu = self.tab_menu(self.documents[index])
            menu.aboutToHide.connect(menu.deleteLater)
            menu.popup(self.tabs.mapToGlobal(point))

    def close_relative(self, keep, *, right_only=False):
        index = self.index_of(keep)
        if index < 0:
            return
        targets = self.documents[index + 1:] if right_only else [doc for doc in self.documents if doc is not keep]
        for document in reversed(targets):
            target = self.index_of(document)
            if target < 0:
                continue
            self.close(target)
            if self.index_of(document) >= 0:
                break  # Respect a cancelled save/close prompt.

    def can_switch(self):
        return not self.owner.action_manager.interaction_locked and self.owner.panel_inputs.active_dialog is None

    def capture(self):
        owner = self.owner
        owner.recovery.capture()
        self.refresh()
        self.current.state = owner.capture_document_state()

    def switch(self, index):
        if self.switching or getattr(self.tabs, 'defers_switch', False) or not 0 <= index < len(self.documents):
            return
        # Qt can emit currentChanged after tabMoved without switching the active document.
        if self.tabs.tabData(index) is self.current or index == self.index:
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
            self.home_open = self.home_dismissed = False
            doc = self.current
            self.owner.restore_document_state(doc.state, doc.path)
            if doc.path is not None and doc.baseline is None and not doc.dirty:
                doc.baseline = self.owner.document_fingerprint()
        finally:
            self.switching = False
        self.refresh()

    def add(self, document, *, reuse_blank=True):
        if not self.can_switch():
            self.owner.report_status('Finish or cancel the open operation first.')
            return False
        manager = self.owner.action_manager
        if (reuse_blank and len(self.documents) == 1 and not self.current.path and manager.current_part is None
                and manager.parametric_graph is None and not manager.sketch_editing
                and not (getattr(self.owner, 'mesh_scene', None) is not None and self.owner.document_meshes())
                and getattr(getattr(self.owner, 'canvas_images', None), 'image', None) is None):
            self.switching = True
            try:
                self.documents[0] = document
                self.tabs.setTabData(0, document)
                self.home_open = self.home_dismissed = False
                self.owner.restore_document_state(document.state, document.path)
                if document.path is not None:
                    document.baseline = self.owner.document_fingerprint()
            finally:
                self.switching = False
            self.refresh()
            return True
        self.documents.append(document)
        index = self.tabs.addTab(self._visible_project_title(document))
        self.tabs.setTabData(index, document)
        self.tabs.setCurrentIndex(index)
        if self.index != index:
            self.documents.pop()
            self.tabs.removeTab(index)
            return False
        return True

    def new(self, *, design_intent=None):
        from UI.model.design_intent import HYBRID_DESIGN, validate_design_intent

        value = validate_design_intent(design_intent if design_intent is not None else
                                       getattr(self.owner, 'preferences', {}).get('default_design_intent', HYBRID_DESIGN))
        if value == HYBRID_DESIGN:
            return self.add(Document(), reuse_blank=False)
        from UI.model.feature_graph import FeatureGraph

        state = {'graph': FeatureGraph(design_intent=value), 'new_design': True,
                 'history': {'undo': [], 'redo': []}}
        return self.add(Document(state=state), reuse_blank=False)

    def choose_new(self):
        if not self.can_switch():
            self.owner.report_status('Finish or cancel the open operation first.')
            return False
        from UI.main.design_type_dialog import DesignTypeDialog
        from UI.model.design_intent import HYBRID_DESIGN

        initial = getattr(self.owner, 'preferences', {}).get('default_design_intent', HYBRID_DESIGN)
        current = self.current
        chooser = DesignTypeDialog(self.owner, initial)
        inputs = getattr(self.owner, 'panel_inputs', None)
        try:
            result = inputs.exec_dialog(chooser) if hasattr(inputs, 'exec_dialog') else chooser.exec()
            if result != QtWidgets.QDialog.Accepted or self.current is not current or not self.can_switch():
                return False
            return self.new(design_intent=chooser.design_intent())
        finally:
            chooser.deleteLater()

    def _confirm_close(self, document):
        owner = self.owner
        tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
        title = tr('Close Project')
        prompt = tr('Save changes to {project}?').format(project=self._visible_project_title(document, tr))
        options = QtWidgets.QMessageBox
        if not isinstance(getattr(owner, 'panel_inputs', None), PanelInputs):
            return options.question(owner.window, title, prompt, options.Save | options.Discard | options.Cancel,
                                    options.Cancel)
        dialog = QtWidgets.QDialog(owner.window)
        dialog.setObjectName('closeProjectReview')
        dialog.setProperty('anchorUnderCube', True)
        dialog.setWindowTitle(title)
        layout = QtWidgets.QVBoxLayout(dialog)
        label = QtWidgets.QLabel(prompt)
        label.setTextFormat(QtCore.Qt.PlainText)
        label.setWordWrap(True)
        layout.addWidget(label)
        choices = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Discard | QtWidgets.QDialogButtonBox.Cancel)
        for option, name in ((QtWidgets.QDialogButtonBox.Save, 'Save'),
                             (QtWidgets.QDialogButtonBox.Discard, "Don't Save"),
                             (QtWidgets.QDialogButtonBox.Cancel, 'Cancel')):
            button = choices.button(option)
            button.setText(tr(name))
            button.setAutoDefault(False)
        cancel = choices.button(QtWidgets.QDialogButtonBox.Cancel)
        cancel.setDefault(True)
        cancel.setFocus()
        choices.button(QtWidgets.QDialogButtonBox.Save).clicked.connect(lambda: dialog.done(options.Save.value))
        choices.button(QtWidgets.QDialogButtonBox.Discard).clicked.connect(lambda: dialog.done(options.Discard.value))
        choices.rejected.connect(dialog.reject)
        layout.addWidget(choices)
        manager = owner.action_manager
        old_lock = manager.interaction_locked
        manager.interaction_locked = True
        try:
            choice = run_viewport_tool(owner, dialog)
        finally:
            manager.interaction_locked = old_lock
            dialog.deleteLater()
        return {options.Save.value: options.Save, options.Discard.value: options.Discard}.get(choice, options.Cancel)

    def close(self, index):
        if not 0 <= index < len(self.documents) or not self.can_switch():
            return
        if index == self.index:
            self.refresh()
        document = self.documents[index]
        if document.dirty:
            active, state = self.current, document.state
            path, baseline = document.path, document.baseline
            manager = self.owner.action_manager
            fingerprint = self.owner.document_fingerprint() if active is document else None
            choice = self._confirm_close(document)
            if choice == QtWidgets.QMessageBox.Cancel:
                return
            if (self.owner.action_manager is not manager or not self.can_switch() or self.index_of(document) != index
                    or self.current is not active or document.state is not state or document.path != path
                    or document.baseline is not baseline
                    or (active is document and self.owner.document_fingerprint() != fingerprint)):
                tr = getattr(getattr(self.owner, 'shell_language', None), 'text', str)
                self.owner.report_status(tr('The project changed. Close the tab again.'))
                return
            if choice == QtWidgets.QMessageBox.Save:
                if self.index != index:
                    self.tabs.setCurrentIndex(index)
                if self.current is not document or self.index != index or not self.save():
                    return
                if self.current is not document or self.index_of(document) != index:
                    return
        if len(self.documents) == 1:
            self.switching = True
            try:
                self.documents[0] = Document()
                self.tabs.setTabData(0, self.current)
                self.home_open = self.home_dismissed = False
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

    def reload_promoted_current(self, document, state):
        if self.current is not document or document.path is None or document.dirty or not self.can_switch():
            return False
        owner = self.owner
        previous = owner.capture_document_state()
        self.switching = True
        try:
            owner.restore_document_state(state, document.path)
            baseline = owner.document_fingerprint()
        except (ValueError, RuntimeError, OSError):
            owner.restore_document_state(previous, document.path)
            raise
        finally:
            self.switching = False
        document.baseline = baseline
        document.file_revision = _tracked_revision(document.path)
        document.state = state
        owner.recovery.saved()
        self.refresh()
        return True

    def has_offline_recovery(self):
        from UI.main.offline_document_recovery import desktop_offline_recovery
        from UI.model.offline_linked_recovery import LinkedOfflineRecoveryStore

        # The start panel is first refreshed while Documents is being built.
        if getattr(self.owner, 'documents', None) is not self:
            return False
        try:
            route = desktop_offline_recovery(self.owner)
            store = route.store() if route is not None else None
            return store is not None and (bool(store.entries(limit=1))
                                          or bool(LinkedOfflineRecoveryStore(store).candidates(current=route.current)))
        except (OSError, ValueError, RuntimeError):
            return False

    def open_offline_recovery(self, path=None):
        from UI.main.offline_document_recovery import OfflineRecoveryState, desktop_offline_recovery
        from UI.model.offline_linked_recovery import LinkedOfflineRecoveryEntry, LinkedOfflineRecoveryStore

        if not self.can_switch():
            self._project_status('Finish or cancel the open operation first.')
            return False
        owner = self.owner
        tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
        route = desktop_offline_recovery(owner)
        if route is None:
            return False
        fingerprint = owner.document_fingerprint()

        def current():
            return route.current() and self.can_switch() and owner.document_fingerprint() == fingerprint

        try:
            store = route.store()
            if store is None:
                self._project_status('No recovery snapshots in the offline folder.')
                return False
            if path is None:
                entries = route.entries(store)
                if not entries:
                    self._project_status('No recovery snapshots in the offline folder.')
                    return False
                labels = [tr('Linked recovery — {name}').format(name=entry.title)
                          if isinstance(entry, LinkedOfflineRecoveryEntry) else entry.title for entry in entries]
                label, accepted = owner.panel_inputs.getItem(owner.window, tr('Recover Offline Project'),
                                                            tr('Saved recovery snapshot'), labels, 0, False)
                if not accepted or label not in labels:
                    return False
                selected = entries[labels.index(label)]
            else:
                selected = route.select(store, path)
            linked = selected if isinstance(selected, LinkedOfflineRecoveryEntry) else None
            if linked is not None and current():
                # Do not open the same backing recovery into a second editable tab.
                for index, document in enumerate(self.documents):
                    if document.linked_recovery_source == linked:
                        self.tabs.setCurrentIndex(index)
                        return self.current is document
            backend = store if linked is None else LinkedOfflineRecoveryStore(store)
            state = owner.document_state_from_snapshot(backend.load(selected, current=current))
            if not current():
                raise ValueError('The offline recovery folder or snapshot changed. Open the recovery list again.')
            document = Document(title=selected.title, state=state, dirty=True, default_title=False,
                                linked_recovery_source=linked)
            if not self.add(document):
                return False
            document.offline_recovery = OfflineRecoveryState(route.access.offline, owner.document_fingerprint(), selected)
            self._project_status('Unfinished sketch recovered.' if state['draft'] is not None else
                                 'Offline recovery opened as an unsaved project.')
            return True
        except (OSError, ValueError, RuntimeError) as exc:
            self._project_status(str(exc))
            return False

    def open_recovery(self):
        if self.project_offline():
            return self.open_offline_recovery()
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

    def _project_route(self):
        return project_access(self.owner)

    def project_offline(self):
        return self._project_route()[2] is not None

    def _project_status(self, message):
        tr = getattr(getattr(self.owner, 'shell_language', None), 'text', str)
        self.owner.report_status(tr(message))

    def _shared_folder_path(self):
        value = getattr(getattr(self.owner, 'data_panel', None), 'shared_path', '')
        return Path(value) if value else None

    def add_shared_project_copy(self, data, path):
        if self.project_offline():
            self._project_status('Shared project actions are unavailable in Project Offline Mode.')
            return False
        owner = self.owner
        tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
        source = Path(path)
        state = owner.document_state_from_snapshot(data)
        document = Document(title=tr('Shared copy — {name}').format(name=source.stem),
                            state=state, dirty=True, shared_source=str(source), default_title=False)
        if not self.add(document, reuse_blank=False):
            return False
        owner.recovery.last = owner.document_fingerprint()
        owner.report_status(tr('Opened an unsaved shared copy. The folder original was not changed.'))
        return True

    def open_file(self, *, path=None, recover=False, offline_workspace=None):
        owner = self.owner
        if not self.can_switch():
            owner.report_status('Finish or cancel the open operation first.')
            return False
        active = self.current
        route = self._project_route()
        panel, _, offline = route
        if offline:
            if recover:
                return self.open_offline_recovery(path)
            try:
                reviewed = panel.offline_folder()
                if offline_workspace is not None and offline_workspace != reviewed:
                    raise ValueError('The offline project folder changed. Open the project again.')
                offline_workspace = reviewed
            except (OSError, ValueError, RuntimeError) as exc:
                self._project_status(str(exc))
                return False
        if path is None:
            fingerprint = owner.document_fingerprint()
            directory = (str(offline_workspace.path) if offline_workspace is not None else
                         str(owner.recovery.directory) if recover and owner.recovery.directory else '')
            path, _ = QtWidgets.QFileDialog.getOpenFileName(owner.window, 'Recover Project' if recover else 'Open Project',
                                                            directory, 'FluentCAD model (*.fcad)')
            if not path:
                return False
            if (self.current is not active or not self.can_switch() or self._project_route() != route
                    or owner.document_fingerprint() != fingerprint):
                self._project_status('The project changed. Open the file chooser again.')
                return False
        selected = Path(path).absolute()
        try:
            if not recover and offline_workspace is None and panel is not None:
                from UI.model.offline_project_copy import OfflineWorkspace

                if OfflineWorkspace.package_candidate(getattr(panel, 'offline_path', ''), selected):
                    offline_workspace = panel.offline_folder()
            shared = self._shared_folder_path() if offline_workspace is None else None
            if offline_workspace is not None:
                selected = offline_workspace.project_path(selected)
            if not recover and shared is not None and selected.parent.resolve() == shared:
                from UI.model.shared_project_folder import SharedProjectFolder

                folder = SharedProjectFolder.from_path(shared)
                source = folder.path / selected.name
                return self.add_shared_project_copy(folder.open_copy(source), source)
            resolved = selected if offline_workspace is not None else selected.resolve()
            if (not recover and offline_workspace is None and panel is not None
                    and OfflineWorkspace.package_candidate(getattr(panel, 'offline_path', ''), resolved)):
                raise ValueError('Select a regular local file, not a linked path.')
            if not recover and shared is not None and resolved.parent == shared:
                raise ValueError('Open shared projects directly from their folder, not through an alias.')
        except (OSError, ValueError, RuntimeError) as exc:
            owner.report_status(getattr(getattr(owner, 'shell_language', None), 'text', str)(str(exc)))
            return False
        path = str(resolved)
        if not recover and offline_workspace is None:
            for index, document in enumerate(self.documents):
                if document.path and Path(document.path) == resolved:
                    self.tabs.setCurrentIndex(index)
                    return True
        try:
            if offline_workspace is not None:
                data, observed = offline_workspace.open_project(path)
                offline_workspace.project_path(path)
            else:
                observed = _tracked_revision(path)
                data = load_snapshot(path, include_planes=True, include_timeline=True, include_feature_graph=True,
                                     include_graph_history=True, include_visibility=True, include_units=True,
                                     include_sketch_draft=True, include_view=True, include_meshes=True, include_canvas_image=True)
            if self._project_route() != route:
                raise ValueError('The project changed. Open the file chooser again.')
            if observed is not None and _tracked_revision(path) != observed:
                raise ValueError('The project file changed while opening. Open it again.')
            bundle_workspace = (offline_workspace
                                if offline_workspace is not None and resolved.parent != offline_workspace.path
                                else None)
            if offline_workspace is not None:
                for index, document in enumerate(self.documents):
                    if document.path and Path(document.path) == resolved:
                        document.resident_bundle_workspace = bundle_workspace
                        self.tabs.setCurrentIndex(index)
                        return True
            state = owner.document_state_from_snapshot(data)
            restored = recover or state['draft'] is not None
            document = Document(None if restored else path, Path(path).stem, state, dirty=restored,
                                file_revision=None if restored else observed, default_title=False,
                                resident_bundle_workspace=None if restored else bundle_workspace)
            if not self.add(document):
                return False
            if not restored:
                self.remember(path)
                owner.recovery.saved()
            owner.report_status('Unfinished sketch recovered.' if state['draft'] is not None else f'Opened {Path(path).name}')
            return True
        except (OSError, ValueError, RuntimeError) as exc:
            tr = getattr(getattr(owner, 'shell_language', None), 'text', str) if offline_workspace else str
            QtWidgets.QMessageBox.warning(owner.window, tr('Open Project'), tr(str(exc)))
            return False

    def save(self, *, save_as=False):
        owner = self.owner
        manager = owner.action_manager
        if manager.sketch_editing or manager.pending_sketch or manager.selecting_sketch_plane or manager.interaction_locked:
            owner.report_status('Finish the sketch or operation before saving.')
            return False
        if (manager.current_part is None and manager.parametric_graph is None
                and not (getattr(owner, 'mesh_scene', None) is not None and owner.document_meshes())
                and getattr(getattr(owner, 'canvas_images', None), 'image', None) is None):
            owner.report_status('Create a sketch, canvas, solid body, or mesh before saving.')
            return False
        document = self.current
        path = document.path
        original_path = path
        selecting_target = save_as or not path
        fingerprint = owner.document_fingerprint()
        route = self._project_route()
        panel, _, offline = route
        copy_workspace = document.offline_copy_workspace
        bundle_workspace = document.resident_bundle_workspace
        linked_recovery = document.linked_recovery_source
        if linked_recovery is not None and not offline:
            self._project_status('Use the original offline folder to save this recovered linked package.')
            return False
        offline_workspace = None
        resident_review = None
        try:
            if offline:
                offline_workspace = route.workspace(owner)
            durable_workspace = bundle_workspace if bundle_workspace is not None else copy_workspace
            if durable_workspace is not None:
                from UI.model.offline_project_copy import OfflineWorkspace

                configured_share = getattr(panel, 'shared_path', '')
                verified = OfflineWorkspace.from_path(durable_workspace.path, configured_share)
                if (verified.folder != durable_workspace.folder
                        or (offline_workspace is not None and offline_workspace.folder != verified.folder)):
                    raise ValueError('The offline project folder changed. Open the project again.')
                offline_workspace = verified
            if (linked_recovery is None and offline_workspace is not None and original_path
                    and Path(original_path).parent.parent == offline_workspace.path):
                resident_review = offline_workspace.review_package_export(Path(original_path))
                if resident_review.revision.stamp != document.file_revision:
                    if selecting_target:
                        raise ValueError('The offline project changed on disk. Reopen it before making a linked copy.')
                    raise ValueError('The offline project or its sources changed. Reopen it before saving.')
        except (OSError, ValueError, RuntimeError) as exc:
            self._project_status(str(exc))
            return False

        def current():
            return (self.current is document and owner.action_manager is manager
                    and document.path == original_path and document.offline_copy_workspace is copy_workspace
                    and document.resident_bundle_workspace is bundle_workspace
                    and document.linked_recovery_source is linked_recovery and self.can_switch()
                    and self._project_route() == route and owner.document_fingerprint() == fingerprint
                    and (offline_workspace is None or offline_workspace.folder.unchanged()))

        if document.shared_output is not None and not save_as:
            self._project_status('Choose a new filename; existing shared project copies are not replaced.')
            return False
        if selecting_target:
            start = path or ''
            if offline_workspace is not None:
                start = str(offline_workspace.path / (Path(document.title).name + '.fcad'))
            elif panel is not None and panel.isVisible() and (
                    panel.showing_examples() or getattr(panel, 'showing_local_folder', lambda: False)()):
                try:
                    start = str(Path(panel.choose_directory()) / (self.current.title + '.fcad'))
                except (OSError, ValueError):
                    # An unavailable Example folder shouldn't block saving elsewhere.
                    pass
            tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
            title = tr('Save Recovered Linked Package') if (
                linked_recovery is not None or resident_review is not None) else 'Save Project'
            path, _ = QtWidgets.QFileDialog.getSaveFileName(
                owner.window, title, start, 'FluentCAD model (*.fcad)',
                options=QtWidgets.QFileDialog.Option.DontConfirmOverwrite)
            if not path:
                return False
            if not current():
                tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
                owner.report_status(tr('The project changed. Open Save again.'))
                return False
            if Path(path).suffix.casefold() != '.fcad':
                path += '.fcad'
        tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
        try:
            chosen = Path(path).absolute()
            if offline_workspace is not None:
                shared, shared_target = None, False
                target = offline_workspace.save_target(chosen, existing_bundle=not selecting_target)
            else:
                if chosen.is_symlink():
                    raise ValueError('Choose the project file itself, not a symbolic link.')
                shared = self._shared_folder_path()
                shared_target = shared is not None and chosen.parent.resolve() == shared
                # Keep the final name unresolved for shared targets; an existing
                # alias is an occupied filename, not permission to replace it.
                target = shared / chosen.name if shared_target else chosen.parent.resolve(strict=True) / chosen.name
            immutable = {Path(p) for p in (document.shared_source, document.shared_output) if p is not None}
            if target in immutable or (not shared_target and shared is not None and target.parent == shared):
                raise ValueError('Choose a new filename; existing shared project copies are not replaced.')
            path = str(target)
        except (OSError, ValueError, RuntimeError) as exc:
            owner.report_status(tr(str(exc)))
            return False
        if any(other is not document and other.path and Path(other.path) == target for other in self.documents):
            owner.report_status('That project is open in another tab. Choose a different path.')
            return False
        try:
            if linked_recovery is not None:
                from UI.main.offline_document_recovery import desktop_offline_recovery
                from UI.model.offline_linked_recovery import LinkedOfflineRecoveryStore

                recovery = desktop_offline_recovery(owner, route)
                store = recovery.store()
                if store is None or target.exists():
                    raise ValueError('Choose a new filename in the offline folder for the recovered linked package.')
                target = LinkedOfflineRecoveryStore(store).publish_copy(
                    linked_recovery, target.name, write_snapshot=owner.write_document_snapshot, current=current)
                path = str(target)
            elif resident_review is not None:
                if selecting_target:
                    from UI.model.offline_linked_recovery import save_resident_linked_copy

                    target = save_resident_linked_copy(resident_review, target.name,
                                                       owner.write_document_snapshot, current)
                else:
                    target = offline_workspace.save_reviewed_bundle(resident_review, owner.write_document_snapshot,
                                                                   current)
                path = str(target)
            elif shared_target:
                from UI.model.shared_project_folder import SharedProjectFolder, save_shared_snapshot

                folder = SharedProjectFolder.from_path(shared)
                save_shared_snapshot(folder, target.name, owner.write_document_snapshot,
                                     lambda: current() and self._shared_folder_path() == shared)
            else:
                from UI.model.local_project_save import review_local_save, write_local_project

                review = review_local_save(target)
                if (original_path and target == Path(original_path) and document.file_revision is not None
                        and review.previous != document.file_revision):
                    owner.report_status(tr('This file changed on disk. Use Save As to save your edits to a different file.'))
                    return False
                if copy_workspace is not None and review.previous is not None:
                    self._project_status('Choose a new local filename for the offline source copy.')
                    return False
                if selecting_target and review.previous is not None:
                    from UI.main.model_change_review import review_hosted_model_change

                    question = 'Replace the selected FluentCAD project file?'
                    accepted = review_hosted_model_change(
                        owner, identity='replaceSavedProjectReview', title='Replace Project File',
                        prompt=question, action='Replace Project File',
                        details=('Selected project:', (str(target),)), project_review=True)
                    if accepted is None:
                        buttons = QtWidgets.QMessageBox
                        accepted = buttons.question(owner.window, tr('Replace Project File'),
                                                    tr(question) + '\n' + str(target),
                                                    buttons.Yes | buttons.No, buttons.No) == buttons.Yes
                    if not accepted:
                        return False
                write_local_project(review, owner.write_document_snapshot, current)
        except (OSError, ValueError, RuntimeError) as exc:
            owner.report_status(tr(str(exc)))
            return False
        self.current.path = path
        self.current.file_revision = _tracked_revision(path)
        self.current.shared_source = None
        self.current.shared_output = path if shared_target else None
        self.current.offline_copy_workspace = None
        self.current.resident_bundle_workspace = (
            offline_workspace if offline_workspace is not None and Path(path).parent.parent == offline_workspace.path
            else None)
        self.current.linked_recovery_source = None
        self.current.title = Path(path).stem
        owner.set_document_path(path)
        self.current.baseline = owner.document_fingerprint()
        owner.recovery.saved()
        self.remember(path)
        self.refresh()
        owner.report_status(f'Saved {Path(path).name}')
        return True
