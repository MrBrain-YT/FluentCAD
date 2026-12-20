"""Local project access next to the Design workspace, not a document tree."""
from pathlib import Path
from stat import S_ISREG
from unicodedata import normalize

from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.icons import tool_icon
from UI.main.model_change_review import review_hosted_model_change
from UI.main.panel_inputs import PanelInputs, run_viewport_tool
from UI.main.project_drag_preview import ProjectDragCard, ProjectThumbnails
from UI.main.workspace_controls import chrome_button
from UI.main.project_workspaces import ExampleWorkspace, new_project_file, project_filename, rename_project_file, trash_project_file
from UI.model.shared_project_folder import SharedProjectFolder, publish_shared_copy, review_shared_import


_PROJECT_SEARCH_FIELDS = (('Name or path', 'path'), ('Project name only', 'name'), ('Folder only', 'folder'))


def _project_search_text(value):
    # Compare canonically equivalent names, but retain the original filepath
    # for opening; normalize separators so pasted paths work on either OS.
    return normalize('NFC', value).casefold().replace(chr(92), '/')


class ProjectFileList(QtWidgets.QListWidget):
    project_drag_started = QtCore.Signal()
    project_drag_finished = QtCore.Signal()

    internal_drag_finished = QtCore.Signal()
    internal_paths_dropped = QtCore.Signal(object, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.internal_drop_available = None
        self.internal_drop_target = None
        self._internal_drag_paths = ()
        self._internal_drag_accepted = None
        self.drag_card = None
        self.thumbnails = ProjectThumbnails(self)
        self.thumbnails.ready.connect(self._set_preview)
        self.currentItemChanged.connect(self._warm_preview)
        QtWidgets.QApplication.instance().applicationStateChanged.connect(self._stop_inactive_drag)

    def _warm_preview(self, current, _previous):
        if current is not None and (path := current.data(QtCore.Qt.UserRole)):
            self._set_preview(path, self.thumbnails.request(path, priority=True))

    def queue_preview(self, item):
        if path := item.data(QtCore.Qt.UserRole):
            image = self.thumbnails.request(path)
            if not image.isNull():
                item.setIcon(QtGui.QIcon(QtGui.QPixmap.fromImage(image)))

    def _set_preview(self, path, image):
        if self.drag_card is not None:
            self.drag_card.set_preview(path, image)
        if image.isNull():
            return
        pixmap = QtGui.QPixmap.fromImage(image)
        for row in range(self.count()):
            item = self.item(row)
            if item.data(QtCore.Qt.UserRole) == path:
                item.setIcon(QtGui.QIcon(pixmap))

    def _start_card(self, paths, *, poll_cursor):
        if self.drag_card is None:
            self.drag_card = ProjectDragCard(self.window())
            self.destroyed.connect(self.drag_card.deleteLater)
        self.drag_card.begin(paths, self.thumbnails.request(paths[0], priority=True), tool_icon('document'),
                             QtGui.QCursor.pos(), poll_cursor=poll_cursor)

    def _stop_card(self):
        if self.drag_card is not None:
            self.drag_card.stop()

    def _stop_inactive_drag(self, state):
        if state != QtCore.Qt.ApplicationActive:
            self._finish_internal_drag()
            self._stop_card()

    def _try_internal_drag(self, paths):
        if (not self.internal_drop_available or not self.internal_drop_target
                or not self.internal_drop_available()):
            return False
        # The press began in this list inside FluentCAD. Native mouse capture
        # keeps receiving pointer events over the foreign HWND until release,
        # without an OLE drag operation or a translucent GPU overlay.
        viewport = self.viewport()
        viewport.grabMouse()
        if QtWidgets.QWidget.mouseGrabber() is not viewport:
            return False
        self._internal_drag_paths = tuple(paths)
        self._start_card(self._internal_drag_paths, poll_cursor=False)
        self._update_internal_drag(QtGui.QCursor.pos())
        return True

    def _update_internal_drag(self, point):
        if self.drag_card is not None:
            self.drag_card.set_pointer(point)
        accepted = bool(self.internal_drop_target(point))
        if accepted != self._internal_drag_accepted:
            self._internal_drag_accepted = accepted
            self.viewport().setCursor(QtCore.Qt.DragCopyCursor if accepted else QtCore.Qt.ForbiddenCursor)

    def _finish_internal_drag(self, point=None):
        if not getattr(self, "_internal_drag_paths", ()):
            return
        paths, self._internal_drag_paths = self._internal_drag_paths, ()
        self._internal_drag_accepted = None
        self._stop_card()
        viewport = self.viewport()
        viewport.unsetCursor()
        if QtWidgets.QWidget.mouseGrabber() is viewport:
            viewport.releaseMouse()
        self.setState(QtWidgets.QAbstractItemView.State.NoState)
        if point is not None and self.internal_drop_target(point):
            self.internal_paths_dropped.emit(paths, point)
        self.internal_drag_finished.emit()

    def mouseMoveEvent(self, event):
        if not getattr(self, "_internal_drag_paths", ()):
            super().mouseMoveEvent(event)
            return
        if not event.buttons() & QtCore.Qt.LeftButton:
            self._finish_internal_drag()
        else:
            self._update_internal_drag(event.globalPosition().toPoint())
        event.accept()

    def mouseReleaseEvent(self, event):
        if not getattr(self, "_internal_drag_paths", ()):
            super().mouseReleaseEvent(event)
            return
        if event.button() == QtCore.Qt.LeftButton:
            self._finish_internal_drag(event.globalPosition().toPoint())
        event.accept()

    def event(self, event):
        if (event.type() == QtCore.QEvent.ShortcutOverride and getattr(self, '_internal_drag_paths', ())
                and event.key() == QtCore.Qt.Key_Escape):
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        if self._internal_drag_paths and event.key() == QtCore.Qt.Key_Escape:
            self._finish_internal_drag()
            event.accept()
        else:
            super().keyPressEvent(event)

    def viewportEvent(self, event):
        if event.type() in (QtCore.QEvent.UngrabMouse, QtCore.QEvent.Hide):
            self._finish_internal_drag()
        if event.type() == QtCore.QEvent.Hide and hasattr(self, 'drag_card'):
            self._stop_card()
        return super().viewportEvent(event)

    def startDrag(self, supported_actions):
        urls = []
        for item in self.selectedItems():
            value = item.data(QtCore.Qt.UserRole)
            if value and Path(value).is_file() and Path(value).suffix.casefold() == '.fcad':
                urls.append(QtCore.QUrl.fromLocalFile(value))
        if urls:
            if self._try_internal_drag(url.toLocalFile() for url in urls):
                return
            mime = QtCore.QMimeData()
            mime.setUrls(urls)
            drag = QtGui.QDrag(self)
            drag.setMimeData(mime)
            self._start_card(tuple(url.toLocalFile() for url in urls), poll_cursor=True)
            self.project_drag_started.emit()
            try:
                drag.exec(QtCore.Qt.CopyAction)
            finally:
                self._stop_card()
                self.project_drag_finished.emit()


class ProjectDataPanel(QtWidgets.QFrame):
    VISIBLE_SETTING = 'layout/data_panel_visible'
    WIDTH_SETTING = 'layout/data_panel_width'
    DEFAULT_WIDTH = 256
    MIN_WIDTH = 210
    MAX_WIDTH = 560
    MIN_WORKSPACE_WIDTH = 380

    def __init__(self, owner):
        super().__init__(getattr(owner, 'central_widget', None))
        self.owner = owner
        self.settings = getattr(owner, 'settings', None)
        self.preferred_width = self.DEFAULT_WIDTH
        if self.settings is not None:
            try:
                self.preferred_width = self.clamp_width(
                    self.settings.value(self.WIDTH_SETTING, self.DEFAULT_WIDTH, type=int))
            except (TypeError, ValueError):
                pass
        self.resize_origin = None
        self.workspace_parent = None
        self.startup_refresh = False
        self.examples = None
        self.setObjectName('projectDataPanel')
        self.setAccessibleName('Data Panel')
        self.setFixedWidth(self.preferred_width)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(10, 7, 10, 8)
        layout.setSpacing(6)
        header = QtWidgets.QHBoxLayout()
        label = QtWidgets.QLabel('Local Projects')
        label.setObjectName('projectDataHeading')
        header.addWidget(label, 1)
        close = chrome_button('close_panel', 'Hide Data Panel', lambda: owner.data_panel_toggle.setChecked(False))
        close.setObjectName('projectDataClose')
        header.addWidget(close)
        layout.addLayout(header)

        self.workspace = QtWidgets.QComboBox()
        self.workspace.setObjectName('projectWorkspace')
        self.workspace.setAccessibleName('Project workspace')
        self.workspace.addItem('Local Projects', 'local')
        self.workspace.addItem('Example', 'example')
        self.workspace.addItem('Shared Folder', 'shared')
        self.workspace.addItem('Project Folder', 'folder')
        workspace_row = QtWidgets.QHBoxLayout()
        workspace_label = QtWidgets.QLabel('Workspace')
        workspace_label.setBuddy(self.workspace)
        workspace_row.addWidget(workspace_label)
        workspace_row.addWidget(self.workspace, 1)
        layout.addLayout(workspace_row)
        self.folder = QtWidgets.QLabel()
        self.folder.setObjectName('projectDataLocation')
        layout.addWidget(self.folder)
        self.folder.hide()

        self.actions = QtWidgets.QWidget()
        actions = QtWidgets.QHBoxLayout(self.actions)
        actions.setContentsMargins(0, 0, 0, 0)
        for key, title, callback in (
                ('parametric_new', 'New Project…', self.new_project),
                ('document', 'Open Project…', self.open_project)):
            button = QtWidgets.QPushButton(tool_icon(key), title)
            button.clicked.connect(callback)
            actions.addWidget(button)
        layout.addWidget(self.actions)

        self.shared_actions = QtWidgets.QWidget()
        shared_controls = QtWidgets.QHBoxLayout(self.shared_actions)
        shared_controls.setContentsMargins(0, 0, 0, 0)
        self.shared_select = QtWidgets.QPushButton('Choose Folder…')
        self.shared_select.setObjectName('chooseSharedProjectFolder')
        self.shared_select.clicked.connect(self.choose_shared_folder)
        self.shared_import = QtWidgets.QPushButton('Import Copy…')
        self.shared_import.setObjectName('importSharedProjectCopy')
        self.shared_import.clicked.connect(self.import_shared_copy)
        shared_controls.addWidget(self.shared_select)
        shared_controls.addWidget(self.shared_import)
        layout.addWidget(self.shared_actions)
        self.shared_actions.hide()
        self.local_folder_button = QtWidgets.QPushButton('Choose Folder…')
        self.local_folder_button.setObjectName('chooseLocalProjectFolder')
        self.local_folder_button.clicked.connect(self.choose_local_folder)
        layout.addWidget(self.local_folder_button)
        self.local_folder_button.hide()
        self.local_path = self.settings.value('data_panel/local_folder', '', type=str) if self.settings is not None else ''
        self.shared_path = self.settings.value('data_panel/shared_folder', '', type=str) if self.settings is not None else ''
        self.shared_watcher = QtCore.QFileSystemWatcher(self)
        self.shared_watcher.directoryChanged.connect(self._shared_directory_changed)
        self.shared_refresh = QtCore.QTimer(self, singleShot=True, interval=250)
        self.shared_refresh.timeout.connect(self.refresh)
        self.shared_retry = QtCore.QTimer(self, interval=3500)
        self.shared_retry.timeout.connect(self._retry_shared_folder)
        self.shared_retry.start()

        self.subheading = QtWidgets.QLabel('Recent Projects')
        self.subheading.setObjectName('projectDataSubheading')
        layout.addWidget(self.subheading)
        self.search = QtWidgets.QLineEdit()
        self.search.setObjectName('projectDataSearch')
        self.search.setPlaceholderText('Find a local project')
        self.search.setAccessibleName('Find a local project')
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.refresh)
        self.search.returnPressed.connect(self.open_selected)
        layout.addWidget(self.search)
        options = QtWidgets.QHBoxLayout()
        self.search_field = QtWidgets.QComboBox()
        self.search_field.setObjectName('projectDataSearchField')
        self.search_field.setAccessibleName('Project search field')
        for label, identity in _PROJECT_SEARCH_FIELDS:
            self.search_field.addItem(label, identity)
        self.search_field.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        options.addWidget(self.search_field, 1)
        self.pinned_only = QtWidgets.QCheckBox('Pinned only')
        self.pinned_only.setObjectName('projectDataPinnedOnly')
        options.addWidget(self.pinned_only)
        layout.addLayout(options)

        self.projects = ProjectFileList()
        self.projects.setDragEnabled(True)
        self.projects.setDragDropMode(QtWidgets.QAbstractItemView.DragOnly)
        self.projects.setObjectName('projectDataList')
        self.projects.setAccessibleName('Projects in the selected workspace')
        self.projects.setIconSize(QtCore.QSize(24, 24))
        self.projects.setTextElideMode(QtCore.Qt.ElideMiddle)
        self.projects.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.projects.itemActivated.connect(self.open_item)
        self.projects.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.projects.customContextMenuRequested.connect(self.project_menu)
        self.rename_shortcut = QtGui.QShortcut(QtGui.QKeySequence('F2'), self.projects)
        self.rename_shortcut.setContext(QtCore.Qt.WidgetShortcut)
        self.rename_shortcut.activated.connect(lambda: self.for_current_project(self.rename_project))
        self.trash_shortcut = QtGui.QShortcut(QtGui.QKeySequence('Delete'), self.projects)
        self.trash_shortcut.setContext(QtCore.Qt.WidgetShortcut)
        self.trash_shortcut.activated.connect(lambda: self.for_current_project(self.delete_project))
        layout.addWidget(self.projects, 1)

        self.empty = QtWidgets.QLabel('No recent projects')
        self.empty.setObjectName('projectDataEmpty')
        self.empty.setWordWrap(True)
        self.empty.setAlignment(QtCore.Qt.AlignTop | QtCore.Qt.AlignLeft)
        layout.addWidget(self.empty, 1)
        self.workspace.currentIndexChanged.connect(self.refresh)
        self.search_field.currentIndexChanged.connect(self.refresh)
        self.pinned_only.toggled.connect(self.refresh)
        self.resize_grip = QtWidgets.QFrame(self)
        self.resize_grip.setObjectName('projectDataResizeGrip')
        self.resize_grip.setCursor(QtCore.Qt.SizeHorCursor)
        self.resize_grip.setToolTip('Drag to resize the project panel')
        self.resize_grip.setAccessibleName('Resize project panel')
        self.resize_grip.installEventFilter(self)
        self.resize_grip.raise_()

        visible = self.settings is not None and self.settings.value(self.VISIBLE_SETTING, False, type=bool)
        self.startup_refresh = visible
        toggle = owner.data_panel_toggle
        with QtCore.QSignalBlocker(toggle):
            toggle.setChecked(visible)
        toggle.toggled.connect(self.persist_visibility)
        self.setVisible(visible)

    @classmethod
    def clamp_width(cls, width):
        return min(cls.MAX_WIDTH, max(cls.MIN_WIDTH, width))

    def width_limit(self):
        parent = self.parentWidget()
        if parent is None:
            return self.MAX_WIDTH
        return self.clamp_width(parent.width() - self.MIN_WORKSPACE_WIDTH)

    def apply_width(self):
        width = min(self.preferred_width, self.width_limit())
        if self.minimumWidth() != width or self.maximumWidth() != width:
            self.setFixedWidth(width)

    def persist_visibility(self, visible):
        if self.settings is not None:
            self.settings.setValue(self.VISIBLE_SETTING, visible)

    def persist_width(self):
        if self.settings is not None:
            self.settings.setValue(self.WIDTH_SETTING, self.preferred_width)

    def showEvent(self, event):
        super().showEvent(event)
        parent = self.parentWidget()
        if parent is not None and parent is not self.workspace_parent:
            if self.workspace_parent is not None:
                self.workspace_parent.removeEventFilter(self)
            self.workspace_parent = parent
            parent.installEventFilter(self)
        self.apply_width()
        if self.startup_refresh and getattr(self.owner, 'documents', None) is not None:
            self.startup_refresh = False
            self.refresh()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'resize_grip'):
            self.resize_grip.setGeometry(self.width() - 7, 0, 7, self.height())
        if hasattr(self, 'actions'):
            controls = self.actions.layout()
            natural = sum(controls.itemAt(i).widget().sizeHint().width() for i in range(controls.count()))
            margins = self.layout().contentsMargins()
            compact = self.width() - margins.left() - margins.right() < natural + max(0, controls.spacing())
            direction = QtWidgets.QBoxLayout.TopToBottom if compact else QtWidgets.QBoxLayout.LeftToRight
            if controls.direction() != direction:
                controls.setDirection(direction)
        if hasattr(self, 'folder') and self.folder.toolTip():
            self.folder.setText(self.folder.fontMetrics().elidedText(
                self.folder.toolTip(), QtCore.Qt.ElideMiddle, max(1, self.width() - 23)))

    def eventFilter(self, watched, event):
        if watched is self.workspace_parent and event.type() == QtCore.QEvent.Resize:
            self.apply_width()
        if watched is getattr(self, 'resize_grip', None):
            kind = event.type()
            if kind == QtCore.QEvent.MouseButtonDblClick and event.button() == QtCore.Qt.LeftButton:
                self.resize_origin = None
                self.preferred_width = self.DEFAULT_WIDTH
                self.apply_width()
                self.persist_width()
                return True
            if kind == QtCore.QEvent.MouseButtonPress and event.button() == QtCore.Qt.LeftButton:
                self.resize_origin = (event.globalPosition().x(), self.width())
                return True
            if kind == QtCore.QEvent.MouseMove and self.resize_origin is not None:
                x, width = self.resize_origin
                new_width = min(self.width_limit(), self.clamp_width(round(width + event.globalPosition().x() - x)))
                self.preferred_width = new_width
                self.apply_width()
                return True
            if (self.resize_origin is not None
                    and (kind in (QtCore.QEvent.UngrabMouse, QtCore.QEvent.Hide)
                         or kind == QtCore.QEvent.MouseButtonRelease and event.button() == QtCore.Qt.LeftButton)):
                self.resize_origin = None
                self.persist_width()
                return True
        return super().eventFilter(watched, event)

    def showing_examples(self):
        return self.workspace.currentData() == 'example'

    def showing_shared_folder(self):
        return self.workspace.currentData() == 'shared'

    def shared_folder(self):
        if not self.shared_path:
            raise ValueError('Choose a shared project folder. A sync app can manage that folder separately.')
        return SharedProjectFolder.from_path(self.shared_path)

    def showing_local_folder(self):
        return self.workspace.currentData() == 'folder'

    def local_folder(self):
        if not self.local_path:
            raise ValueError('Choose a local project folder.')
        return SharedProjectFolder.from_path(self.local_path)

    def _watched_folder(self):
        if self.showing_shared_folder():
            return self.shared_path
        if self.showing_local_folder():
            return self.local_path
        return ''

    def _shared_directory_changed(self, path):
        if self.isVisible() and self._watched_folder() == path:
            self.shared_refresh.start()

    def _retry_shared_folder(self):
        path = self._watched_folder()
        if path and self.isVisible() and path not in self.shared_watcher.directories():
            self.refresh()

    def _choose_workspace_folder(self, mode, attribute, setting, title):
        if self.workspace.currentData() != mode or not self.can_manage():
            return False
        owner = self.owner
        documents, initial = owner.documents, getattr(self, attribute)
        active = documents.current
        tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
        folder = QtWidgets.QFileDialog.getExistingDirectory(owner.window, tr(title), initial)
        if not folder:
            return False
        if (self.workspace.currentData() != mode or owner.documents is not documents
                or documents.current is not active or not documents.can_switch()
                or getattr(self, attribute) != initial):
            owner.report_status(tr('The selected project changed. Select it again.'))
            return False
        try:
            reviewed = SharedProjectFolder.from_path(Path(folder).resolve(strict=True))
        except (ValueError, OSError, RuntimeError) as exc:
            self.warn(tr(title), tr(str(exc)))
            return False
        setattr(self, attribute, str(reviewed.path))
        if self.settings is not None:
            self.settings.setValue(setting, str(reviewed.path))
        self.refresh()
        return True

    def choose_shared_folder(self):
        return self._choose_workspace_folder('shared', 'shared_path', 'data_panel/shared_folder',
                                             'Choose Shared Project Folder')

    def choose_local_folder(self):
        return self._choose_workspace_folder('folder', 'local_path', 'data_panel/local_folder',
                                             'Choose Local Project Folder')

    def is_shared_original(self, path):
        if not self.shared_path:
            return False
        candidate, folder = Path(path), Path(self.shared_path)
        return candidate.parent.resolve() == folder or candidate.resolve().parent == folder

    def import_shared_copy(self):
        if not self.showing_shared_folder() or not self.can_manage():
            return False
        owner = self.owner
        documents = owner.documents
        document = documents.current
        baseline = owner.document_fingerprint()
        tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
        try:
            folder = self.shared_folder()
            filename, _ = QtWidgets.QFileDialog.getOpenFileName(owner.window, tr('Import Project Copy'), '',
                                                               tr('FluentCAD model (*.fcad)'))
            if not filename:
                return False
            review = review_shared_import(Path(filename), folder)
            name, ok = owner.panel_inputs.getText(owner.window, tr('Import Project Copy'), tr('Name the shared copy:'),
                                                  text=review.source.stem)
            if not ok:
                return False
            target = project_filename(name)

            def current():
                return (self.showing_shared_folder() and self.shared_path == str(folder.path)
                        and owner.documents is documents and documents.current is document and documents.can_switch()
                        and owner.document_fingerprint() == baseline)

            if not current():
                raise ValueError('The shared folder or selected project changed. Review the copy again.')
            approved = review_hosted_model_change(
                owner, identity='importSharedProjectReview', title='Import Project Copy',
                prompt='Publish a separate copy to the chosen shared folder?',
                explanation='The source file and existing shared projects will not be changed.',
                action='Publish Copy',
                details=('Source and destination:', (str(review.source), str(folder.path / target))),
                project_review=True)
            if approved is not True:
                return False
            result = publish_shared_copy(review, target, current)
            self.refresh()
            for row in range(self.projects.count()):
                if self.projects.item(row).data(QtCore.Qt.UserRole) == str(result):
                    self.projects.setCurrentRow(row)
                    break
            owner.report_status(tr('Copied to shared folder: {name}').format(name=result.name))
            return True
        except (ValueError, OSError, RuntimeError) as exc:
            self.warn(tr('Import Project Copy'), tr(str(exc)))
            return False

    def open_listed_project(self, path):
        if not self.showing_shared_folder():
            return self.owner.documents.open_file(path=path)
        if not self.can_manage():
            return False
        owner = self.owner
        tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
        try:
            folder = self.shared_folder()
            data = folder.open_copy(path)
            return owner.documents.add_shared_project_copy(data, Path(path))
        except (ValueError, OSError, RuntimeError) as exc:
            self.warn(tr('Open Shared Project Copy'), tr(str(exc)))
            return False

    def example_workspace(self):
        if self.examples is None:
            self.examples = ExampleWorkspace.from_application()
        return self.examples

    def refresh(self):
        documents = getattr(self.owner, 'documents', None)
        if documents is None:
            return
        selected = self.projects.currentItem()
        previous = selected.data(QtCore.Qt.UserRole) if selected else None
        self.projects.clear()
        pinned = documents.read_paths('pinned')
        examples = self.showing_examples()
        shared = self.showing_shared_folder()
        local = self.showing_local_folder()
        can_pin = not shared and not examples
        self.pinned_only.setVisible(can_pin)
        restrict_pins = can_pin and self.pinned_only.isChecked()
        self.folder.setVisible(False)
        self.actions.setVisible(not shared)
        self.shared_actions.setVisible(shared)
        self.local_folder_button.setVisible(local)
        self.shared_import.setEnabled(False)
        self.subheading.setText('Shared Projects' if shared else 'Example Projects' if examples else
                                'Project Folder' if local else 'Recent Projects')
        error = None
        old_watch = self.shared_watcher.directories()
        if old_watch and old_watch != [self._watched_folder()]:
            self.shared_watcher.removePaths(old_watch)
        if shared or local:
            try:
                workspace = self.shared_folder() if shared else self.local_folder()
                paths = [str(path) for path in workspace.projects()]
                folder = str(workspace.path)
                self.folder.setToolTip(folder)
                self.folder.setText(self.folder.fontMetrics().elidedText(folder, QtCore.Qt.ElideMiddle, self.width() - 23))
                self.folder.show()
                self.shared_import.setEnabled(shared)
                if folder not in self.shared_watcher.directories():
                    self.shared_watcher.addPath(folder)
            except (OSError, ValueError) as exc:
                paths, error = (), str(exc)
        elif examples:
            try:
                workspace = self.example_workspace()
                paths = [str(path) for path in workspace.projects()]
                folder = str(workspace.directory)
                self.folder.setToolTip(folder)
                self.folder.setText(self.folder.fontMetrics().elidedText(folder, QtCore.Qt.ElideMiddle, self.width() - 23))
                self.folder.show()
            except (OSError, ValueError) as exc:
                paths, error = (), str(exc)
        else:
            paths = dict.fromkeys([*pinned, *documents.read_paths('recent')])
        query = _project_search_text(self.search.text()).split()
        field = self.search_field.currentData()
        pinned_paths = set(pinned)
        for path in paths:
            if restrict_pins and path not in pinned_paths:
                continue
            project = Path(path)
            candidate = project.stem if field == 'name' else str(project.parent) if field == 'folder' else path
            if query and not all(word in _project_search_text(candidate) for word in query):
                continue
            title = ('★  ' if path in pinned else '') + project.stem
            item = QtWidgets.QListWidgetItem(tool_icon('document'), title if examples or shared or local else f'{title}\n{project.parent}')
            item.setData(QtCore.Qt.UserRole, path)
            item.setToolTip(path)
            self.projects.addItem(item)
            self.projects.queue_preview(item)
            if path == previous:
                self.projects.setCurrentItem(item)
        have_results = bool(self.projects.count())
        self.projects.setVisible(have_results)
        self.empty.setVisible(not have_results)
        self.empty.setText(error or ('No matching projects' if query else
                                     'No projects in the shared folder' if shared else
                                     'No projects in Example' if examples else
                                     'No pinned projects' if restrict_pins else
                                     'No projects in this folder' if local else 'No recent projects'))
        if have_results and self.projects.currentRow() < 0:
            self.projects.setCurrentRow(0)
        language = getattr(self.owner, 'shell_language', None)
        if language is not None:
            language.translate(self.subheading)
            language.translate(self.empty)
            language.translate(self.pinned_only)
            language.translate(self.local_folder_button)
            language.translate(self.shared_select)
            language.translate(self.shared_import)
            for identity, label in (('local', 'Local Projects'), ('example', 'Example'),
                                    ('shared', 'Shared Folder'), ('folder', 'Project Folder')):
                self.workspace.setItemText(self.workspace.findData(identity), language.text(label))
            self.search_field.setAccessibleName(language.text('Project search field'))
            for index, (label, _) in enumerate(_PROJECT_SEARCH_FIELDS):
                self.search_field.setItemText(index, language.text(label))

    def can_manage(self):
        if not self.owner.documents.can_switch():
            self.owner.report_status('Finish or cancel the open operation first.')
            return False
        return True

    def choose_directory(self):
        if self.showing_examples():
            return str(self.example_workspace().ensure())
        if self.showing_local_folder():
            return str(self.local_folder().path)
        return QtCore.QStandardPaths.writableLocation(QtCore.QStandardPaths.StandardLocation.DocumentsLocation)

    def warn(self, title, error):
        QtWidgets.QMessageBox.warning(self.owner.window, title, str(error))

    def new_project(self):
        if not self.can_manage():
            return False
        try:
            path, _ = QtWidgets.QFileDialog.getSaveFileName(
                self.owner.window, 'New Project', self.choose_directory(), 'FluentCAD model (*.fcad)',
                options=QtWidgets.QFileDialog.Option.DontConfirmOverwrite)
            if not path:
                return False
            if self.is_shared_original(path):
                raise ValueError('Choose a new filename; existing shared project copies are not replaced.')
            units = getattr(self.owner, 'default_document_units', 'mm')
            project = new_project_file(path, units=units)
        except (OSError, ValueError, RuntimeError) as exc:
            self.warn('New Project', exc)
            return False
        return self.owner.documents.open_file(path=str(project))

    def open_project(self):
        if not (self.showing_examples() or self.showing_local_folder()):
            return self.owner.documents.open_file()
        if not self.can_manage():
            return False
        try:
            path, _ = QtWidgets.QFileDialog.getOpenFileName(
                self.owner.window, 'Open Project…', self.choose_directory(), 'FluentCAD model (*.fcad)')
        except (OSError, ValueError) as exc:
            self.warn('Open Project…', exc)
            return False
        return bool(path) and self.owner.documents.open_file(path=path)

    def open_selected(self):
        if (item := self.projects.currentItem()) is not None:
            self.open_item(item)

    def open_item(self, item):
        return self.open_listed_project(item.data(QtCore.Qt.UserRole))

    def for_current_project(self, action):
        item = self.projects.currentItem()
        if item is not None:
            action(item.data(QtCore.Qt.UserRole))

    @staticmethod
    def _project_stamp(source):
        parent, item = source.parent.stat(), source.lstat()
        if not S_ISREG(item.st_mode):
            raise ValueError('Select a regular project file.')
        return (parent.st_dev, parent.st_ino, item.st_dev, item.st_ino,
                item.st_size, item.st_mtime_ns, item.st_ctime_ns)

    def _project_still_selected(self, source, stamp, documents, opened):
        try:
            same_file = not self.is_shared_original(source) and self._project_stamp(source) == stamp
        except (OSError, ValueError, RuntimeError):
            same_file = False
        if (self.owner.documents is not documents or not self.can_manage()
                or documents.document_at_path(source) is not opened or not same_file):
            self.owner.report_status('The selected project changed. Select it again.')
            return False
        return True

    def rename_project(self, path):
        if not self.can_manage():
            return False
        try:
            if self.is_shared_original(path):
                tr = getattr(getattr(self.owner, 'shell_language', None), 'text', str)
                self.owner.report_status(tr('Shared originals cannot be renamed or moved to the trash here.'))
                return False
        except (OSError, RuntimeError):
            return False
        source = Path(path).absolute()
        documents = self.owner.documents
        try:
            stamp = self._project_stamp(source)
            document = documents.document_at_path(source)
        except (OSError, ValueError) as exc:
            self.warn('Rename Project', exc)
            return False
        inputs = getattr(self.owner, 'panel_inputs', None)
        if isinstance(inputs, PanelInputs):
            tr = getattr(getattr(self.owner, 'shell_language', None), 'text', str)
            dialog = QtWidgets.QInputDialog(self.owner.window)
            dialog.setObjectName('rename-local-project')
            dialog.setProperty('anchorUnderCube', True)
            dialog.setWindowTitle(tr('Rename Project…'))
            dialog.setLabelText(tr('Project name:') + '\n\n' + tr(
                'Existing local named versions stay under the old project name. Rename the project back in this folder to open them.'))
            label = dialog.findChild(QtWidgets.QLabel)
            if label is not None:
                label.setTextFormat(QtCore.Qt.PlainText)
                label.setWordWrap(True)
            dialog.setTextValue(source.stem)
            manager = self.owner.action_manager
            locked = manager.interaction_locked
            manager.interaction_locked = True
            try:
                accepted = run_viewport_tool(self.owner, dialog) == QtWidgets.QDialog.Accepted
                name = dialog.textValue()
            finally:
                manager.interaction_locked = locked
                dialog.deleteLater()
        else:
            name, accepted = QtWidgets.QInputDialog.getText(self.owner.window, 'Rename Project', 'Project name:',
                                                            text=source.stem)
        if not accepted or not self._project_still_selected(source, stamp, documents, document):
            return False
        try:
            target = rename_project_file(source, name)
            documents.project_renamed(source, target, document)
        except (OSError, ValueError) as exc:
            self.warn('Rename Project', exc)
            return False
        for row in range(self.projects.count()):
            if self.projects.item(row).data(QtCore.Qt.UserRole) == str(target):
                self.projects.setCurrentRow(row)
                break
        return True

    def delete_project(self, path):
        if not self.can_manage():
            return False
        try:
            if self.is_shared_original(path):
                tr = getattr(getattr(self.owner, 'shell_language', None), 'text', str)
                self.owner.report_status(tr('Shared originals cannot be renamed or moved to the trash here.'))
                return False
        except (OSError, RuntimeError):
            return False
        documents = self.owner.documents
        if documents.document_at_path(path) is not None:
            self.owner.report_status('Close the project before deleting it.')
            return False
        source = Path(path).absolute()
        try:
            stamp = self._project_stamp(source)
        except (OSError, ValueError) as exc:
            self.warn('Delete Project', exc)
            return False
        confirmed = review_hosted_model_change(
            self.owner, identity='trash-local-project', title='Delete Project',
            prompt='Move this project to the trash?', action='Move to Trash',
            details=('Selected project:', (str(source),)), project_review=True)
        if confirmed is None:
            confirmed = QtWidgets.QMessageBox.question(
                self.owner.window, 'Delete Project', f'Move this project to the trash?\n{source}',
                QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
                QtWidgets.QMessageBox.StandardButton.No) == QtWidgets.QMessageBox.StandardButton.Yes
        if not confirmed or not self._project_still_selected(source, stamp, documents, None):
            return False
        try:
            trash_project_file(source)
        except OSError as exc:
            self.warn('Delete Project', exc)
            return False
        documents.remove_recent(path)
        self.refresh()
        return True

    def show_file_details(self, path, *, shared=False):
        from UI.main.project_file_details_dialog import show_project_file_details

        return show_project_file_details(self.owner, path, shared=shared)

    def menu_for(self, path):
        documents = self.owner.documents
        pinned = path in documents.read_paths('pinned')
        menu = QtWidgets.QMenu(self.projects)
        try:
            published = self.is_shared_original(path)
        except (OSError, RuntimeError):
            published = True
        if self.showing_shared_folder() or published:
            tr = getattr(getattr(self.owner, 'shell_language', None), 'text', str)
            menu.addAction(tr('Open Shared Project Copy'), lambda: self.open_listed_project(path))
            menu.addAction(tr('Project File Details…'), lambda: self.show_file_details(path, shared=True))
            return menu
        menu.addAction('Open Project…', lambda: documents.open_file(path=path))
        menu.addAction('Rename Project…', lambda: self.rename_project(path))
        menu.addAction('Delete Project…', lambda: self.delete_project(path))
        menu.addAction('Project File Details…', lambda: self.show_file_details(path))
        menu.addSeparator()
        if send := getattr(self.owner, 'send_project_to_printing_workspace', None):
            menu.addAction('Send to 3D Printing', lambda: send(path))
        menu.addAction('Unpin project' if pinned else 'Pin project', lambda: documents.pin(path, not pinned))
        if not self.showing_examples() and not self.showing_local_folder():
            menu.addAction('Remove from recent projects', lambda: documents.remove_recent(path))
        return menu

    def project_menu(self, point):
        item = self.projects.itemAt(point)
        if item is not None:
            menu = self.menu_for(item.data(QtCore.Qt.UserRole))
            menu.exec(self.projects.viewport().mapToGlobal(point))
            menu.deleteLater()
