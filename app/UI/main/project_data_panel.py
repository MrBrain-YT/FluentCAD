"""Local and Fusion Team projects alongside the Design workspace."""
from pathlib import Path
from stat import S_ISREG
from unicodedata import normalize

from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.button_labels import PanelButton, wrapped_text
from UI.main.icons import tool_icon
from UI.main.linked_offline_copy_dialog import choose_linked_offline_copy
from UI.main.model_change_review import review_hosted_model_change
from UI.main.panel_inputs import PanelInputs, run_viewport_tool
from UI.main.portable_project_dialog import _review as review_portable_package
from UI.main.project_drag_preview import ProjectDragCard, ProjectThumbnails
from UI.main.project_panel_ui import (
    PANEL_STYLE, PINNED_ROLE, ConnectionButton, ProjectMark, ProjectRowDelegate, LessonsButton, rule,
    MODIFIED_ROLE, VERSION_ROLE, version_date,
)
from UI.model import local_versions
from UI.main.workspace_controls import chrome_button
from UI.main.project_workspaces import ExampleWorkspace, new_project_file, project_filename, rename_project_file, trash_project_file
from UI.model.offline_linked_copy import review_linked_offline_copy, write_linked_offline_copy
from UI.model.offline_project_copy import (
    LinkedOfflineCopyRequired, OfflineWorkspace, review_offline_project, write_offline_project,
)
from UI.model.offline_shared_revision import publish_offline_shared_revision, review_offline_shared_revision
from UI.model.offline_shared_package import publish_offline_shared_package, review_offline_shared_package
from UI.model.portable_project import PACKAGE_SUFFIX
from UI.model.shared_project_folder import SharedProjectFolder, publish_shared_copy, review_shared_import
from UI.model.shared_package_receive import receive_shared_package, review_shared_package_receipt
from UI.model.shared_step_import import publish_shared_step, review_shared_step
from UI.model.shared_mesh_import import SHARED_MESH_SUFFIXES, publish_shared_mesh, review_shared_mesh


_PROJECT_SEARCH_FIELDS = (('Name or path', 'path'), ('Project name only', 'name'), ('Folder only', 'folder'))


def _project_search_text(value):
    # Compare canonically equivalent names, but retain the original filepath
    # for opening; normalize separators so pasted paths work on either OS.
    return normalize('NFC', value).casefold().replace(chr(92), '/')


_GUIDE_ROLE = QtCore.Qt.UserRole + 2


def _lesson_guide(directory, project):
    """Read only the bundled notes, never Markdown from a user's project folder."""
    try:
        notes = (directory / project.with_suffix('.md').name).read_text(encoding='utf-8')
    except (OSError, UnicodeError):
        return '', ''
    return notes.partition('\n')[0].removeprefix('# ').partition('. ')[-1], notes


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
        self.preview_enabled = True
        self.thumbnails = ProjectThumbnails(self)
        self.thumbnails.ready.connect(self._set_preview)
        self.currentItemChanged.connect(self._warm_preview)
        QtWidgets.QApplication.instance().applicationStateChanged.connect(self._stop_inactive_drag)

    def _warm_preview(self, current, _previous):
        if (self.preview_enabled and current is not None and (path := current.data(QtCore.Qt.UserRole))
                and Path(path).suffix.casefold() == '.fcad'):
            self._set_preview(path, self.thumbnails.request(path, priority=True))

    def queue_preview(self, item):
        if (self.preview_enabled and (path := item.data(QtCore.Qt.UserRole))
                and Path(path).suffix.casefold() == '.fcad'):
            image = self.thumbnails.request(path)
            if not image.isNull():
                item.setIcon(QtGui.QIcon(QtGui.QPixmap.fromImage(image)))

    def _set_preview(self, path, image):
        if not self.preview_enabled:
            return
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
            if value and Path(value).suffix.casefold() == '.fcad' and Path(value).is_file():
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
    DEFAULT_WIDTH = 324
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
        self.project_offline = self.settings is not None and self.settings.value(
            'data_panel/project_offline', False, type=bool)
        self.online_workspace = self.settings.value(
            'data_panel/online_workspace', 'local', type=str) if self.settings is not None else 'local'
        self.workspace_epoch = 0
        self.examples = None
        self._lesson_return = None
        self._panel_language = None
        self.setObjectName('projectDataPanel')
        self.setStyleSheet(PANEL_STYLE)
        self.setAccessibleName('Data Panel')
        self.setFixedWidth(self.preferred_width)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(11, 7, 11, 8)
        layout.setSpacing(9)
        header = QtWidgets.QHBoxLayout()
        header.setSpacing(7)
        header.addWidget(ProjectMark())
        label = QtWidgets.QLabel('Projects')
        label.setObjectName('projectDataHeading')
        header.addWidget(label, 1)
        self.close_button = chrome_button('close_panel', 'Hide Data Panel',
                                          lambda: owner.data_panel_toggle.setChecked(False), neutral=True)
        self.close_button.setObjectName('projectDataClose')
        self.close_button.setIconSize(QtCore.QSize(14, 14))
        header.addWidget(self.close_button)
        layout.addLayout(header)
        layout.addWidget(rule())

        scroll = QtWidgets.QScrollArea(self)
        scroll.setObjectName('projectDataScroll')
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setFocusPolicy(QtCore.Qt.NoFocus)
        body = QtWidgets.QWidget()
        body.setObjectName('projectDataContent')
        scroll.setWidget(body)
        self.scroll = scroll
        self.history = None
        layout.addWidget(scroll, 1)
        layout = QtWidgets.QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self.workspace = QtWidgets.QComboBox()
        self.workspace.setObjectName('projectWorkspace')
        self.workspace.setAccessibleName('Project workspace')
        self.workspace.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToContents)
        self.workspace.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        self.workspace.addItem('Local Projects', 'local')
        self.workspace.addItem('Fusion Team', 'fusion')
        self.workspace.addItem('Example', 'example')
        self.workspace.addItem('Shared Folder', 'shared')
        self.workspace.addItem('Project Folder', 'folder')
        self.workspace.addItem('Offline Projects', 'offline')
        workspace_row = QtWidgets.QHBoxLayout()
        self.source_label = QtWidgets.QLabel('Source')
        self.source_label.setObjectName('projectSourceLabel')
        self.source_label.setBuddy(self.workspace)
        workspace_row.addWidget(self.source_label)
        workspace_row.addWidget(self.workspace, 1)
        layout.addLayout(workspace_row)
        if self.project_offline:
            self.workspace.setCurrentIndex(self.workspace.findData('offline'))
        self.folder = QtWidgets.QLabel()
        self.folder.setObjectName('projectDataLocation')
        self.folder.setTextFormat(QtCore.Qt.PlainText)
        self.folder.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        self.folder.hide()

        self.actions = QtWidgets.QWidget()
        actions = QtWidgets.QHBoxLayout(self.actions)
        actions.setContentsMargins(0, 0, 0, 0)
        for key, title, callback in (
                ('new', 'New Project…', self.new_project),
                ('open', 'Open Project…', self.open_project)):
            button = PanelButton(tool_icon(key), title)
            button.setObjectName(key + 'Project')
            button.setIconSize(QtCore.QSize(18, 18))
            button.clicked.connect(callback)
            actions.addWidget(button, 1)
        layout.addWidget(self.actions)

        self.shared_actions = QtWidgets.QWidget()
        shared_controls = QtWidgets.QHBoxLayout(self.shared_actions)
        shared_controls.setContentsMargins(0, 0, 0, 0)
        self.shared_select = PanelButton('Choose Folder…')
        self.shared_select.setObjectName('chooseSharedProjectFolder')
        self.shared_select.clicked.connect(self.choose_shared_folder)
        self.shared_import = PanelButton('Import Copy…')
        self.shared_import.setObjectName('importSharedProjectCopy')
        self.shared_import.clicked.connect(self.import_shared_copy)
        shared_controls.addWidget(self.shared_select, 1)
        shared_controls.addWidget(self.shared_import, 1)
        layout.addWidget(self.shared_actions)
        self.shared_actions.hide()
        self.fusion_page = None
        self.local_page = QtWidgets.QWidget()
        self.source_layout = layout
        layout.addWidget(self.local_page, 1)
        layout = QtWidgets.QVBoxLayout(self.local_page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(self.folder)
        self.local_folder_button = PanelButton('Choose Folder…')
        self.local_folder_button.setObjectName('chooseLocalProjectFolder')
        self.local_folder_button.clicked.connect(self.choose_local_folder)
        layout.addWidget(self.local_folder_button)
        self.local_folder_button.hide()
        self.offline_folder_button = PanelButton('Choose Offline Folder…')
        self.offline_folder_button.setObjectName('chooseOfflineProjectFolder')
        self.offline_folder_button.clicked.connect(self.choose_offline_folder)
        layout.addWidget(self.offline_folder_button)
        self.offline_folder_button.hide()
        self.offline_import = PanelButton('Import Offline Package…')
        self.offline_import.setObjectName('importOfflineProjectPackage')
        self.offline_import.clicked.connect(self.import_offline_package)
        layout.addWidget(self.offline_import)
        self.offline_import.hide()
        self._session_cloud_transports = {}
        self.reference_checkout = PanelButton('Keep Copy from Revision Service…')
        self.reference_checkout.setObjectName('keepReferenceProjectCopy')
        self.reference_checkout.clicked.connect(lambda: self.configure_reference_checkout())
        layout.addWidget(self.reference_checkout)
        self.reference_checkout.hide()
        self.reference_new_file = PanelButton('Upload as New File')
        self.reference_new_file.setObjectName('uploadReferenceProjectFile')
        self.reference_new_file.clicked.connect(self.upload_reference_new_file)
        layout.addWidget(self.reference_new_file)
        self.reference_new_file.hide()
        self.offline_path = self.settings.value('data_panel/offline_folder', '', type=str) if self.settings is not None else ''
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
        self.subheading.setWordWrap(True)
        self.result_count = QtWidgets.QLabel()
        self.result_count.setObjectName('projectDataCount')
        section = QtWidgets.QHBoxLayout()
        section.setContentsMargins(0, 5, 0, 0)
        section.addWidget(self.subheading)
        section.addWidget(rule(), 1)
        section.addWidget(self.result_count)
        layout.addLayout(section)
        self.search = QtWidgets.QLineEdit()
        self.search.setObjectName('projectDataSearch')
        self.search.setPlaceholderText('Find a project')
        self.search.setAccessibleName('Find a local project')
        self.search.addAction(tool_icon('ui_inspect'), QtWidgets.QLineEdit.LeadingPosition)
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
        self.search_field.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToContents)
        self.search_field.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        options.addWidget(self.search_field, 1)
        self.pinned_only = QtWidgets.QCheckBox('Pinned only')
        self.pinned_only.setObjectName('projectDataPinnedOnly')
        options.addWidget(self.pinned_only)
        layout.addLayout(options)

        self.projects = ProjectFileList()
        self.projects.setDragEnabled(True)
        self.projects.setDragDropMode(QtWidgets.QAbstractItemView.DragOnly)
        self.projects.setObjectName('projectDataList')
        self.projects.setMinimumHeight(116)
        self.projects.setAccessibleName('Projects in the selected workspace')
        self.projects.setItemDelegate(ProjectRowDelegate(self.projects))
        self.projects.itemDelegate().history.connect(self.show_history)
        self.projects.setUniformItemSizes(True)
        self.projects.setMouseTracking(True)
        self.projects.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        self.projects.setIconSize(QtCore.QSize(42, 42))
        self.projects.setTextElideMode(QtCore.Qt.ElideMiddle)
        self.projects.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.projects.itemActivated.connect(self.open_item)
        self.projects.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.projects.customContextMenuRequested.connect(self.project_menu)
        self.rename_shortcut = QtGui.QShortcut(QtGui.QKeySequence('F2'), self.projects)
        self.rename_shortcut.setContext(QtCore.Qt.WidgetShortcut)
        self.rename_shortcut.activated.connect(
            lambda: None if self.showing_offline_folder() else self.for_current_project(self.rename_project))
        self.trash_shortcut = QtGui.QShortcut(QtGui.QKeySequence('Delete'), self.projects)
        self.trash_shortcut.setContext(QtCore.Qt.WidgetShortcut)
        self.trash_shortcut.activated.connect(
            lambda: None if self.showing_offline_folder() else self.for_current_project(self.delete_project))
        layout.addWidget(self.projects, 1)

        self.empty = QtWidgets.QLabel('No recent projects')
        self.empty.setObjectName('projectDataEmpty')
        self.empty.setTextFormat(QtCore.Qt.PlainText)
        self.empty.setWordWrap(True)
        self.empty.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        self.empty.setAlignment(QtCore.Qt.AlignTop | QtCore.Qt.AlignHCenter)
        layout.addWidget(self.empty, 1)

        self.guide_button = QtWidgets.QToolButton()
        self.guide_button.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        self.guide_button.setCheckable(True)
        self.guide_button.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        self.guide_button.setMinimumHeight(28)
        self.guide_button.hide()
        layout.addWidget(self.guide_button)
        self.guide = QtWidgets.QTextBrowser()
        self.guide.setOpenLinks(False)
        self.guide.setMinimumHeight(124)
        self.guide.document().setDocumentMargin(9)
        self.guide.hide()
        layout.addWidget(self.guide, 2)
        self.guide_button.toggled.connect(self._show_guide)
        self.projects.currentItemChanged.connect(self._show_guide)
        self.guide.anchorClicked.connect(self._open_guide_project)

        self.lessons_button = LessonsButton()
        self.lessons_button.clicked.connect(self.toggle_lessons)
        layout.addWidget(self.lessons_button)
        layout = self.source_layout
        layout.addWidget(rule())
        self.offline_mode_button = ConnectionButton(cloud=False)
        self.offline_mode_button.setObjectName('projectOfflineMode')
        self.offline_mode_button.setCheckable(True)
        self.offline_mode_button.clicked.connect(self.set_project_offline)
        self.fusion_team_button = ConnectionButton(cloud=True)
        self.fusion_team_button.setObjectName('fusionTeamProjects')
        self.fusion_team_button.clicked.connect(self.open_fusion_team)
        connection_row = QtWidgets.QHBoxLayout()
        connection_row.setSpacing(4)
        connection_row.addWidget(self.offline_mode_button, 6)
        connection_row.addWidget(self.fusion_team_button, 5)
        layout.addLayout(connection_row)
        self._reflect_project_mode()
        self.control_rows = (connection_row, actions, shared_controls, options)
        scroll.viewport().installEventFilter(self)
        self.workspace.currentIndexChanged.connect(self._workspace_changed)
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

    def show_history(self, item, cloud=None):
        if self.history is None:
            from UI.main.project_history import ProjectHistory
            self.history = ProjectHistory(self)
            self.layout().addWidget(self.history, 1)
        self.history.inspect(item, cloud)

    def hideEvent(self, event):
        if self.history and not event.spontaneous():
            self.history.back()
        super().hideEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        parent = self.parentWidget()
        if parent is not None and parent is not self.workspace_parent:
            if self.workspace_parent is not None:
                self.workspace_parent.removeEventFilter(self)
            self.workspace_parent = parent
            parent.installEventFilter(self)
        self.apply_width()
        self._arrange_rows()
        if self.startup_refresh and getattr(self.owner, 'documents', None) is not None:
            self.startup_refresh = False
            self.refresh()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'resize_grip'):
            self.resize_grip.setGeometry(self.width() - 7, 0, 7, self.height())
        self._arrange_rows()

    def _arrange_rows(self):
        if not hasattr(self, 'control_rows'):
            return
        width = self.scroll.viewport().width()
        source_width = self.source_label.sizeHint().width() + self.workspace.sizeHint().width() + 8
        self.source_label.setVisible(width >= source_width)
        if not self.pinned_only.isHidden():
            tr = getattr(getattr(self.owner, 'shell_language', None), 'text', str)
            label = tr('Pinned only')
            self.pinned_only.setText(label)
            self.pinned_only.setAccessibleName(label)
            if self.pinned_only.sizeHint().width() > width:
                self.pinned_only.setText(wrapped_text(self.pinned_only, width))
        for field in (self.workspace, self.search_field):
            field.setToolTip(field.currentText() if field.sizeHint().width() > width else '')
        if not self.folder.isHidden():
            path = 'example/Lessons' if self._lesson_return is not None else self.folder.toolTip()
            self.folder.setText(self.folder.fontMetrics().elidedText(
                path, QtCore.Qt.ElideMiddle, max(1, width)))
        for controls in self.control_rows:
            widths = [controls.itemAt(i).widget().sizeHint().width() for i in range(controls.count())
                      if not controls.itemAt(i).widget().isHidden()]
            if len(widths) < 2:
                continue
            equal = all(controls.stretch(i) == 1 for i in range(controls.count()))
            natural = max(widths) * len(widths) if equal else sum(widths)
            compact = width < natural + max(0, controls.spacing())
            direction = QtWidgets.QBoxLayout.TopToBottom if compact else QtWidgets.QBoxLayout.LeftToRight
            if controls.direction() != direction:
                controls.setDirection(direction)

    def eventFilter(self, watched, event):
        if event.type() == QtCore.QEvent.Resize and watched is self.scroll.viewport():
            self._arrange_rows()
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

    def offline_context(self):
        if not self.project_offline:
            return None
        return self.workspace_epoch, self.offline_path, self.shared_path

    def _reflect_project_mode(self):
        tr = getattr(getattr(self.owner, 'shell_language', None), 'text', str)
        with QtCore.QSignalBlocker(self.offline_mode_button):
            self.offline_mode_button.setChecked(self.project_offline)
        self.offline_mode_button.setText(tr('Go Online' if self.project_offline else 'Work Offline'))
        self.offline_mode_button.setToolTip(tr('Keep project browsing and saves in the offline folder.'))
        self.workspace.setEnabled(not self.project_offline)
        self.fusion_team_button.setEnabled(not self.project_offline)
        cloud = self.workspace.currentData() == 'fusion'
        self.fusion_team_button.setText(tr('Local Projects') if cloud else 'Fusion Team')
        self.fusion_team_button.set_local_shortcut(cloud)

    def open_fusion_team(self):
        if self.project_offline or not self.can_manage():
            return
        target = 'local' if self.workspace.currentData() == 'fusion' else 'fusion'
        self.workspace.setCurrentIndex(self.workspace.findData(target))

    def _workspace_changed(self):
        if self.history:
            self.history.back()
        self.workspace_epoch += 1
        if self._lesson_return is not None:
            self._restore_project_search()
        if self.project_offline and self.workspace.currentData() != 'offline':
            with QtCore.QSignalBlocker(self.workspace):
                self.workspace.setCurrentIndex(self.workspace.findData('offline'))
        self.refresh()
        self.scroll.verticalScrollBar().setValue(0)

    def set_project_offline(self, enabled):
        enabled = bool(enabled)
        if enabled == self.project_offline:
            self._reflect_project_mode()
            return True
        if not self.can_manage():
            self._reflect_project_mode()
            return False
        if enabled:
            if self.fusion_page and self.fusion_page.job:
                self._reflect_project_mode()
                self.owner.report_status(self.fusion_page.tr_text(
                    'Finish or cancel the Fusion Team operation before going offline.'))
                return False
            thumbnails = self.projects.thumbnails
            thumbnails.pending.clear()
            if thumbnails.running is not None:
                self._reflect_project_mode()
                tr = getattr(getattr(self.owner, 'shell_language', None), 'text', str)
                self.owner.report_status(tr('Wait for the current project preview, then try Work Offline again.'))
                return False
            self.online_workspace = (self._restore_project_search() if self._lesson_return is not None
                                     else self.workspace.currentData())
            if self.fusion_page:
                self.fusion_page.disconnect_account()
        if self.history:
            self.history.back()
        self.project_offline = enabled
        self.workspace_epoch += 1
        self.shared_refresh.stop()
        with QtCore.QSignalBlocker(self.workspace):
            index = self.workspace.findData('offline' if enabled else self.online_workspace)
            self.workspace.setCurrentIndex(index if index >= 0 else self.workspace.findData('local'))
        if self.settings is not None:
            self.settings.setValue('data_panel/online_workspace', self.online_workspace)
            self.settings.setValue('data_panel/project_offline', enabled)
        self._reflect_project_mode()
        self.refresh()
        self.owner.documents.start.refresh()
        return True

    def showing_examples(self):
        return not self.project_offline and self.workspace.currentData() == 'example'

    def _restore_project_search(self):
        source, query, field = self._lesson_return
        self._lesson_return = None
        with QtCore.QSignalBlocker(self.search), QtCore.QSignalBlocker(self.search_field):
            self.search.setText(query)
            self.search_field.setCurrentIndex(field)
        return source

    def _open_guide_project(self, url):
        item = self.projects.currentItem()
        if (self._lesson_return is not None and item and item.data(_GUIDE_ROLE)
                and url.toString() == Path(item.data(QtCore.Qt.UserRole)).name):
            self.open_item(item)

    def _show_guide(self):
        item = self.projects.currentItem()
        notes = item.data(_GUIDE_ROLE) if item and self._lesson_return is not None else None
        expanded = bool(notes) and self.guide_button.isChecked()
        self.guide_button.setVisible(bool(notes))
        self.guide_button.setArrowType(QtCore.Qt.DownArrow if expanded else QtCore.Qt.RightArrow)
        self.guide.setVisible(expanded)
        if expanded:
            self.guide.setMarkdown(notes)
            self.guide.verticalScrollBar().setValue(0)

    def toggle_lessons(self):
        source = self.workspace.currentData()
        if self.project_offline or source not in ('local', 'example'):
            return
        if self._lesson_return is None:
            self._lesson_return = (source, self.search.text(), self.search_field.currentIndex())
            source = 'example'
            with QtCore.QSignalBlocker(self.search), QtCore.QSignalBlocker(self.search_field):
                self.search.clear()
                self.search_field.setCurrentIndex(0)
        else:
            source = self._restore_project_search()
        with QtCore.QSignalBlocker(self.workspace):
            self.workspace.setCurrentIndex(self.workspace.findData(source))
        self.workspace_epoch += 1
        self.refresh()
        self.scroll.verticalScrollBar().setValue(0)
        if not self.projects.isHidden():
            self.projects.setFocus()

    def showing_shared_folder(self):
        return not self.project_offline and self.workspace.currentData() == 'shared'

    def shared_folder(self):
        if self.project_offline:
            raise ValueError('Shared project actions are unavailable in Project Offline Mode.')
        if not self.shared_path:
            raise ValueError('Choose a shared project folder. A sync app can manage that folder separately.')
        return SharedProjectFolder.from_path(self.shared_path)

    def showing_local_folder(self):
        return not self.project_offline and self.workspace.currentData() == 'folder'

    def local_folder(self):
        if not self.local_path:
            raise ValueError('Choose a local project folder.')
        return SharedProjectFolder.from_path(self.local_path)

    def showing_offline_folder(self):
        return self.project_offline or self.workspace.currentData() == 'offline'

    def offline_folder(self):
        return OfflineWorkspace.from_path(self.offline_path, self.shared_path)

    def _watched_folder(self):
        if self.showing_shared_folder():
            return self.shared_path
        if self.showing_local_folder():
            return self.local_path
        if self.showing_offline_folder():
            return self.offline_path
        return ''

    def _shared_directory_changed(self, path):
        if self.isVisible() and self._watched_folder() == path:
            self.shared_refresh.start()

    def _retry_shared_folder(self):
        path = self._watched_folder()
        if path and self.isVisible() and path not in self.shared_watcher.directories():
            self.refresh()

    def _choose_workspace_folder(self, mode, attribute, setting, title, *, validate=None):
        if (self.project_offline and mode != 'offline') or self.workspace.currentData() != mode or not self.can_manage():
            return False
        owner = self.owner
        documents, initial = owner.documents, getattr(self, attribute)
        active = documents.current
        epoch = self.workspace_epoch
        tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
        folder = QtWidgets.QFileDialog.getExistingDirectory(owner.window, tr(title), initial)
        if not folder:
            return False
        if (epoch != self.workspace_epoch or self.workspace.currentData() != mode or owner.documents is not documents
                or documents.current is not active or not documents.can_switch()
                or getattr(self, attribute) != initial):
            owner.report_status(tr('The selected project changed. Select it again.'))
            return False
        try:
            chosen = Path(folder)
            reviewed = validate(chosen) if validate else SharedProjectFolder.from_path(chosen.resolve(strict=True))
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

    def choose_offline_folder(self):
        return self._choose_workspace_folder(
            'offline', 'offline_path', 'data_panel/offline_folder', 'Choose an Offline Copy Folder',
            validate=lambda path: OfflineWorkspace.from_path(path, self.shared_path))

    def import_offline_package(self):
        if not self.showing_offline_folder() or not self.can_manage():
            return False
        owner = self.owner
        documents = owner.documents
        document = documents.current
        baseline = owner.document_fingerprint()
        configuration = self.workspace_epoch, self.offline_path, self.shared_path
        tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
        title = tr('Import Offline Package…')

        def current():
            return (self.showing_offline_folder() and (self.workspace_epoch, self.offline_path, self.shared_path) == configuration
                    and owner.documents is documents and documents.current is document
                    and documents.can_switch() and owner.document_fingerprint() == baseline)

        try:
            workspace = self.offline_folder()
            filename, _ = QtWidgets.QFileDialog.getOpenFileName(
                owner.window, title, str(workspace.path), tr('FluentCAD package (*.fcadpack)'))
            if not filename:
                return False
            if not current():
                raise ValueError('The package, offline folder or active project changed. Review the import again.')
            if self.project_offline and Path(filename).parent != workspace.path:
                raise ValueError('Choose a package directly in the offline folder.')
            review = workspace.review_package(filename)
            rows = (
                tr('Archive: {path}').format(path=review.package),
                tr('Offline folder: {path}').format(path=workspace.path),
                tr('Project: {name}').format(name=review.project),
                *(f'{pin.name} · {pin.digest[:12]}' for pin in review.pins),
            )
            if not review_portable_package(
                    owner, tr, title=title, identity='importOfflinePackageReview',
                    prompt=tr('Extract this package into the selected offline folder?'),
                    explanation=tr('A new local folder is created. Existing projects are not replaced.'),
                    action=tr('Extract and Open Offline'), rows=rows):
                return False
            extracted = workspace.import_package(review, current)
            result = current() and documents.open_file(path=str(extracted), offline_workspace=workspace)
            self.refresh()
            if result:
                owner.report_status(tr('Opened offline package: {name}').format(name=extracted.name))
            else:
                owner.report_status(tr('Package extracted; the project could not be opened automatically.'))
            return bool(result)
        except (OSError, ValueError, RuntimeError) as exc:
            self.warn(title, tr(str(exc)))
            return False

    def export_offline_package(self, path):
        from UI.main.export_dialog import export_file
        return export_file(self.owner, 'fcadpack', offline_panel=self, offline_path=path)

    def offline_package_page(self, path):
        from UI.main.export_dialog import ExportPage
        if not self.showing_offline_folder() or not self.can_manage():
            raise ValueError('Finish the active operation first.')
        owner = self.owner
        documents = owner.documents
        documents.refresh()
        document = documents.current
        baseline = owner.document_fingerprint()
        configuration = self.workspace_epoch, self.offline_path, self.shared_path
        tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
        title = tr('Export Updated Offline Package…')
        if path is None or document.path is None or Path(document.path) != Path(path) or document.dirty:
            raise ValueError('Open and save this offline project before exporting its package.')
        source = Path(path)
        allow_standalone = self.project_offline

        def current():
            return (self.showing_offline_folder() and (self.workspace_epoch, self.offline_path, self.shared_path) == configuration
                    and owner.documents is documents and documents.current is document
                    and document.path is not None and Path(document.path) == source and not document.dirty
                    and documents.can_switch() and owner.document_fingerprint() == baseline)

        workspace = self.offline_folder()
        review = workspace.review_package_export(source, require_bundle=not allow_standalone)
        revision = review.revision
        if document.file_revision != revision.stamp:
            raise ValueError('This file changed on disk. Reopen it before exporting a package.')
        panel = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(panel)
        note = QtWidgets.QLabel(tr('This creates a new package without changing existing files.'))
        note.setWordWrap(True)
        layout.addWidget(note)

        def publish(target):
            if not current():
                raise ValueError('The offline project or its pinned revisions changed. Review the export again.')
            target = workspace.package_export_target(target)
            rows = (
                tr('Saved project: {path}').format(path=source),
                tr('New archive: {path}').format(path=target),
                *(f'{pin.name} · {pin.digest[:12]}' for pin in revision.pins),
            )
            if not review_portable_package(
                    owner, tr, title=title, identity='exportOfflinePackageReview',
                    prompt=tr('Export this saved offline project with its local pinned revisions?' if revision.pins
                              else 'Export this saved offline project?'),
                    explanation=tr('This creates a new package without changing existing files.'),
                    action=tr('Export Offline Package'), rows=rows):
                return False
            stored = workspace.export_reviewed_package(review, target, current)
            owner.report_status(tr('Offline package saved: {path}').format(path=stored))
            return True

        def save(target):
            try:
                return publish(target)
            except (OSError, ValueError, RuntimeError) as exc:
                self.warn(title, tr(str(exc)))
                return False

        return ExportPage(panel, save, suggested_name=source.stem + '-updated',
                          directory=workspace.path, restrict_directory=True)

    def _cloud_offline_model(self, path):
        from UI.main.cloud_offline_dialog import ERRORS
        from UI.model.cloud_offline_checkout import CloudOfflineCheckouts

        if not path or not self.offline_path or not self.showing_offline_folder():
            return None
        local = Path(path)
        if not local.is_absolute() or local.parent != Path(self.offline_path):
            return None
        try:
            model = CloudOfflineCheckouts(OfflineWorkspace.from_path(self.offline_path, self.shared_path))
            return model if model.status(local) is not None else None
        except ERRORS:
            return None

    def _transport_for_checkout(self, document):
        if self.project_offline:
            return None
        bound = self._session_cloud_transports.get(document)
        if bound is not None:
            return bound
        factory = getattr(self.owner, 'project_cloud_transport', None)
        return factory(document) if callable(factory) else None

    def upload_reference_new_file(self):
        from UI.main.reference_project_upload_dialog import ReferenceProjectUploadDialog

        if self.project_offline or not self.can_manage():
            return False
        initial = self.workspace_epoch, self.workspace.currentData()
        tr = getattr(getattr(self.owner, 'shell_language', None), 'text', str)

        def current():
            return (not self.project_offline and self.can_manage()
                    and (self.workspace_epoch, self.workspace.currentData()) == initial)

        dialog = ReferenceProjectUploadDialog(self, current=current, tr_text=tr)
        try:
            return dialog.exec() == QtWidgets.QDialog.Accepted
        finally:
            dialog.deleteLater()

    def configure_reference_checkout(self, path=None):
        from UI.main.cloud_offline_dialog import ERRORS
        from UI.main.reference_checkout_dialog import ReferenceCheckoutDialog
        from UI.model.cloud_offline_checkout import CloudOfflineCheckouts

        if self.project_offline or not self.offline_path or not self.showing_offline_folder() or not self.can_manage():
            return False
        configuration = self.workspace_epoch, self.offline_path, self.shared_path
        tr = getattr(getattr(self.owner, 'shell_language', None), 'text', str)
        source = Path(path) if path is not None else None
        try:
            model = CloudOfflineCheckouts(OfflineWorkspace.from_path(self.offline_path, self.shared_path))
            selected = model.checkout(source) if source is not None else None
        except ERRORS as error:
            self.warn(tr('Revision Service Checkout'), tr(str(error)))
            return False

        def current():
            if (self.project_offline or not self.showing_offline_folder() or not self.can_manage()
                    or (self.workspace_epoch, self.offline_path, self.shared_path) != configuration):
                return False
            try:
                return selected is None or model.checkout(source) == selected
            except ERRORS:
                return False

        def bind(transport):
            self._session_cloud_transports[transport.document] = transport

        dialog = ReferenceCheckoutDialog(self, model, current=current, bind=bind, tr_text=tr,
                                         fixed_document=selected.baseline.document if selected else None)
        try:
            accepted = dialog.exec() == QtWidgets.QDialog.Accepted
        finally:
            dialog.deleteLater()
        if accepted:
            self.refresh()
        return accepted

    def show_cloud_offline_revision(self, path):
        from UI.main.cloud_offline_dialog import CloudOfflineDialog, ERRORS

        model = self._cloud_offline_model(path)
        if model is None or not self.can_manage():
            return False
        documents = self.owner.documents
        document = documents.current
        source = Path(path)
        configuration = self.workspace_epoch, self.offline_path, self.shared_path
        revision = document.file_revision

        def current():
            return (self.showing_offline_folder() and self.can_manage()
                    and (self.workspace_epoch, self.offline_path, self.shared_path) == configuration
                    and self.owner.documents is documents and documents.current is document
                    and document.path is not None and Path(document.path) == source
                    and not document.dirty and document.file_revision == revision)

        if not current():
            return False
        tr = getattr(getattr(self.owner, 'shell_language', None), 'text', str)
        try:
            origin = model.checkout(source).baseline.document
        except ERRORS:
            return False
        has_factory = callable(getattr(self.owner, 'project_cloud_transport', None))
        transport_for = (self._transport_for_checkout if not self.project_offline
                         and (origin in self._session_cloud_transports or has_factory) else None)
        def reconnect_transport_for(cloud_document):
            if (self.project_offline or cloud_document != origin or not current()):
                return None
            # Reconnect never runs a factory again, which could choose a
            # different origin or credential after authorization.
            return self._session_cloud_transports.get(cloud_document)

        reconnect = reconnect_transport_for if reconnect_transport_for(origin) is not None else None
        dialog = CloudOfflineDialog(self, model, source, current=current, tr_text=tr, transport_for=transport_for,
                                    reconnect_transport_for=reconnect)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()
        return True

    def compare_offline_revision(self, path):
        from UI.main.offline_revision_review_dialog import OfflineRevisionReviewDialog
        from UI.model.named_project_versions import list_named_versions, project_revision
        from UI.model.offline_revision_comparison import review_offline_revision_comparison

        if (not path or not self.offline_path or not self.shared_path or self.project_offline
                or not self.showing_offline_folder() or not self.can_manage()):
            return False
        owner=self.owner
        documents=owner.documents
        documents.refresh()
        document=documents.current
        tr=getattr(getattr(owner,'shell_language',None),'text',str)
        title=tr('Compare Offline and Shared Edits')
        source=Path(path)
        fingerprint=owner.document_fingerprint()
        configuration=self.workspace_epoch,self.offline_path,self.shared_path
        revision=document.file_revision
        stale='The offline project, shared revision or workspace changed. Review the new copy again.'

        def current():
            return (not self.project_offline and self.showing_offline_folder()
                    and (self.workspace_epoch,self.offline_path,self.shared_path)==configuration
                    and owner.documents is documents and documents.current is document and not document.dirty
                    and document.path is not None and Path(document.path)==source and documents.can_switch()
                    and document.file_revision==revision and owner.document_fingerprint()==fingerprint)

        if (not current() or source.parent != Path(self.offline_path)
                and not OfflineWorkspace.package_candidate(self.offline_path, source)):
            owner.report_status(tr('Open and save an offline project or a verified offline package before comparing edits.'))
            return False
        try:
            workspace,folder=self.offline_folder(),self.shared_folder()
            selected,_=QtWidgets.QFileDialog.getOpenFileName(
                owner.window,tr('Choose the related shared project'),str(folder.path),tr('FluentCAD model (*.fcad)'))
            if not selected:
                return False
            shared=Path(selected)
            if not current() or not folder.unchanged():
                raise ValueError(stale)
            if shared.parent!=folder.path or shared.name.startswith('.') or shared.suffix.casefold()!='.fcad':
                raise ValueError('Choose a visible project directly in the shared folder.')
            shared_revision=project_revision(shared)
            versions=list_named_versions(shared)
            if not versions:
                raise ValueError('The selected shared project has no named starting version to compare.')
            name,ok=owner.panel_inputs.getItem(owner.window,title,tr('Choose the saved starting version:'),
                                                   [version.name for version in versions],0,False)
            if not ok:
                return False
            base=next((version for version in versions if version.name==name),None)
            if base is None or not current() or project_revision(shared)!=shared_revision:
                raise ValueError(stale)
            review=review_offline_revision_comparison(workspace,source,folder,shared,base,current=current)
            if review.offline_stamp!=revision or review.shared_stamp!=shared_revision:
                raise ValueError(stale)
            review.require_current(current)
            dialog=OfflineRevisionReviewDialog(owner.window,review,tr)
            try:
                run_viewport_tool(owner,dialog)
                review.require_current(current)
            finally:
                dialog.deleteLater()
            return True
        except (ValueError,OSError,RuntimeError) as error:
            self.warn(title,tr(str(error)))
            return False

    def publish_offline_revision(self, path):
        if not path or self.project_offline or not self.showing_offline_folder() or not self.can_manage():
            return False
        owner = self.owner
        documents = owner.documents
        documents.refresh()
        document = documents.current
        tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
        title = 'Publish Offline Revision…'
        source = Path(path)
        fingerprint = owner.document_fingerprint()
        configuration = self.workspace_epoch, self.offline_path, self.shared_path
        revision = document.file_revision

        def current():
            return (not self.project_offline and self.showing_offline_folder()
                    and (self.workspace_epoch, self.offline_path, self.shared_path) == configuration
                    and owner.documents is documents and documents.current is document and not document.dirty
                    and document.path is not None and Path(document.path) == source and documents.can_switch()
                    and document.file_revision == revision and owner.document_fingerprint() == fingerprint)

        if not current():
            owner.report_status(tr('Open and save this offline project before publishing a revision.'))
            return False
        try:
            workspace = self.offline_folder()
            shared = self.shared_folder()
            baseline, _ = QtWidgets.QFileDialog.getOpenFileName(
                owner.window, tr('Choose the related shared project'), str(shared.path), tr('FluentCAD model (*.fcad)'))
            if not baseline:
                return False
            if not current():
                raise ValueError('The offline project, shared revision or workspace changed. Review the new copy again.')
            linked = source.parent != workspace.path
            if linked:
                review = review_offline_shared_package(workspace, source, shared, baseline)
                published_stamp = review.export.revision.stamp
                compared = review.baseline
                pins = review.export.revision.pins
            else:
                review = review_offline_shared_revision(workspace, source, shared, baseline)
                published_stamp = review.upload.source_stamp
                compared = review.shared_baseline
                pins = ()
            if published_stamp != revision:
                raise ValueError('This file changed on disk. Reopen it before publishing a revision.')
            name, ok = owner.panel_inputs.getText(
                owner.window, tr(title), tr('Name the new shared revision:'), text=source.stem)
            if not ok:
                return False
            if linked and name.casefold().endswith(PACKAGE_SUFFIX):
                name = name[:-len(PACKAGE_SUFFIX)]
            target = project_filename(name)
            if linked:
                target = Path(target).with_suffix(PACKAGE_SUFFIX).name
            if not current():
                raise ValueError('The offline project, shared revision or workspace changed. Review the new copy again.')
            difference = review.difference
            approved = review_hosted_model_change(
                owner, identity='publishOfflineRevisionReview', title=title,
                prompt='Save the offline edits and linked files as a separate shared package?' if linked
                else 'Save the offline edits as a separate shared revision?',
                explanation='This does not merge edits or replace either project. Your sync app handles the shared folder.',
                action='Publish Separate Package' if linked else 'Publish Separate Revision',
                details=('Reviewed files:', (
                    tr('Saved offline project: {path}').format(path=source),
                    tr('Selected shared project: {path}').format(path=compared),
                    tr('New shared copy: {path}').format(path=shared.path / target),
                    tr('Compared features: {added} added, {changed} changed, {absent} not present.').format(
                        added=difference.added, changed=difference.changed, absent=difference.absent),
                    *(f'{pin.name} · {pin.digest[:12]}' for pin in pins),
                )),
                project_review=True)
            if approved is not True:
                return False
            stored = (publish_offline_shared_package if linked else publish_offline_shared_revision)(review, target, current)
            owner.report_status(tr('New shared revision saved: {path}').format(path=stored))
            return True
        except (ValueError, OSError, RuntimeError) as exc:
            self.warn(tr(title), tr(str(exc)))
            return False

    def is_shared_original(self, path):
        if not self.shared_path or self.project_offline:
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
        epoch = self.workspace_epoch
        tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
        try:
            folder = self.shared_folder()
            def current():
                return (self.showing_shared_folder() and self.workspace_epoch == epoch
                        and self.shared_path == str(folder.path)
                        and owner.documents is documents and documents.current is document and documents.can_switch()
                        and owner.document_fingerprint() == baseline)

            filename, _ = QtWidgets.QFileDialog.getOpenFileName(
                owner.window, tr('Import Project Copy'), str(folder.path),
                tr('FluentCAD projects, packages and geometry (*.fcad *.fcadpack *.step *.stp *.stl *.obj *.3mf)'))
            if not filename:
                return False
            if not current():
                raise ValueError('The shared folder or selected project changed. Review the copy again.')
            source = Path(filename)
            suffix = source.suffix.casefold()
            if suffix == PACKAGE_SUFFIX:
                return self.receive_reviewed_shared_package(source, folder, current, tr)
            facts = ()
            if suffix in ('.step', '.stp'):
                review = review_shared_step(source, folder)
                publish = publish_shared_step
                prompt = 'Convert the reviewed STEP into a new shared FluentCAD project?'
                explanation = 'The STEP geometry becomes a starting feature. The source and existing projects stay unchanged.'
                action = 'Import STEP Project'
                facts = (tr('Solid bodies found: {count}').format(count=review.body_count),)
            elif suffix in SHARED_MESH_SUFFIXES:
                embedded = suffix == '.3mf'
                units, unit_label = None, tr('From the 3MF file')
                if not embedded:
                    labels = {tr(label): key for key, label in (
                        ('mm','Millimeters (mm)'), ('cm','Centimeters (cm)'), ('m','Meters (m)'),
                        ('in','Inches (in)'), ('ft','Feet (ft)'))}
                    unit_label, ok = owner.panel_inputs.getItem(
                        owner.window, tr('Import Project Copy'), tr('Choose source mesh units:'),
                        list(labels), 0, False)
                    if not ok or unit_label not in labels:
                        return False
                    if not current():
                        raise ValueError('The shared folder or selected project changed. Review the copy again.')
                    units = labels[unit_label]
                review = review_shared_mesh(source, folder, units=units)
                publish = publish_shared_mesh
                prompt = 'Create a shared FluentCAD project with the reviewed mesh?'
                explanation = 'The geometry remains a triangle mesh, not a solid. The source and existing projects stay unchanged.'
                action = 'Import Mesh Project'
                facts = (tr('Mesh units: {unit}').format(unit=unit_label),
                         tr('Triangles found: {count}').format(count=review.mesh.geometry.triangle_count))
            else:
                review = review_shared_import(source, folder)
                publish = publish_shared_copy
                prompt = 'Publish a separate copy to the chosen shared folder?'
                explanation = 'The source file and existing shared projects will not be changed.'
                action = 'Publish Copy'
            name, ok = owner.panel_inputs.getText(owner.window, tr('Import Project Copy'), tr('Name the shared copy:'),
                                                  text=review.source.stem)
            if not ok:
                return False
            target = project_filename(name)

            if not current():
                raise ValueError('The shared folder or selected project changed. Review the copy again.')
            approved = review_hosted_model_change(
                owner, identity='importSharedProjectReview', title='Import Project Copy',
                prompt=prompt, explanation=explanation, action=action,
                details=('Source and destination:', (str(review.source), str(folder.path / target), *facts)),
                project_review=True)
            if approved is not True:
                return False
            result = publish(review, target, current)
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

    def receive_reviewed_shared_package(self, source, folder, current, tr):
        owner = self.owner
        configuration = self.workspace_epoch, self.offline_path, self.shared_path
        workspace = self.offline_folder()

        def unchanged():
            return (not self.project_offline and self.showing_shared_folder()
                    and (self.workspace_epoch, self.offline_path, self.shared_path) == configuration and current())

        if not unchanged():
            raise ValueError('The shared package or offline folder changed. Review the package again.')
        receipt = review_shared_package_receipt(folder, workspace, source)
        review = receipt.archive
        rows = (
            tr('Archive: {path}').format(path=review.package),
            tr('Offline folder: {path}').format(path=workspace.path),
            tr('Project: {name}').format(name=review.project),
            *(f'{pin.name} · {pin.digest[:12]}' for pin in review.pins),
        )
        if not review_portable_package(
                owner, tr, title=tr('Receive Shared Package…'), identity='receiveSharedPackageReview',
                prompt=tr('Save this reviewed shared package for local work?'),
                explanation=tr('A new local folder is created. Existing projects are not replaced.'),
                action=tr('Extract and Open Offline'), rows=rows):
            return False
        extracted = receive_shared_package(receipt, unchanged)
        opened = unchanged() and owner.documents.open_file(path=str(extracted), offline_workspace=workspace)
        self.refresh()
        owner.report_status(tr('Opened offline package: {name}').format(name=extracted.name) if opened
                            else tr('Package extracted; the project could not be opened automatically.'))
        return bool(opened)

    def keep_offline_copy(self, path):
        if self.project_offline or not self.can_manage():
            return False
        owner = self.owner
        documents, shared_path, local_path = owner.documents, self.shared_path, self.local_path
        offline_path = self.offline_path
        document, fingerprint = documents.current, owner.document_fingerprint()
        workspace, epoch = self.workspace.currentData(), self.workspace_epoch
        selected = self.projects.currentItem()
        selection = selected.data(QtCore.Qt.UserRole) if selected is not None else None
        tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
        title = 'Keep Local Copy for Offline Use'

        def current(review_dialog=None):
            item = self.projects.currentItem()
            now = item.data(QtCore.Qt.UserRole) if item is not None else None
            switching_safe = documents.can_switch() if review_dialog is None else (
                owner.panel_inputs.active_dialog in (None, review_dialog)
                and not owner.action_manager.interaction_locked)
            return (not self.project_offline and owner.documents is documents and documents.current is document
                    and switching_safe and owner.document_fingerprint() == fingerprint
                    and self.workspace.currentData() == workspace and self.workspace_epoch == epoch
                    and self.shared_path == shared_path and self.local_path == local_path
                    and self.offline_path == offline_path and now == selection)

        try:
            origin = self.shared_folder()
            source = Path(path)
            if source.parent != origin.path:
                raise ValueError('Choose a visible project directly in the shared folder.')
            stamp = self._project_stamp(source)
            if offline_path:
                destination = self.offline_folder().folder
            elif local_path:
                destination = self.local_folder()
            else:
                folder = QtWidgets.QFileDialog.getExistingDirectory(owner.window, tr('Choose an Offline Copy Folder'))
                if not folder:
                    return False
                destination = SharedProjectFolder.from_path(Path(folder).absolute())
            if not current() or self._project_stamp(source) != stamp:
                raise ValueError('The shared project or local folder changed. Review the offline copy again.')
            try:
                review = review_offline_project(source, origin, destination)
            except LinkedOfflineCopyRequired:
                return self._keep_linked_offline_copy(source, origin, destination, stamp, current, tr)
            name, ok = owner.panel_inputs.getText(
                owner.window, tr(title), tr('Name the local copy:'), text=source.stem)
            if not ok:
                return False
            target = project_filename(name)
            if not current():
                raise ValueError('The shared project or local folder changed. Review the offline copy again.')
            approved = review_hosted_model_change(
                owner, identity='keepOfflineProjectReview', title=title,
                prompt='Keep this shared revision as a separate editable local project?',
                explanation='The shared original stays unchanged. Local edits will not be synchronized.',
                action='Keep Local Copy',
                details=('Source and destination:', (str(source), str(destination.path / target))),
                project_review=True)
            if approved is not True:
                return False
            stored = write_offline_project(review, target, current)
            owner.report_status(tr('Offline copy saved: {path}').format(path=stored))
            return True
        except (ValueError, OSError, RuntimeError) as exc:
            self.warn(tr(title), tr(str(exc)))
            return False

    def _keep_linked_offline_copy(self, source, origin, destination, stamp, current, tr):
        workspace = OfflineWorkspace.from_path(destination.path, self.shared_path)

        def unchanged(review_dialog=None):
            try:
                return current(review_dialog) and self._project_stamp(source) == stamp and workspace.folder.unchanged()
            except (OSError, ValueError, RuntimeError):
                return False

        if not unchanged():
            raise ValueError('The shared project or local folder changed. Review the offline copy again.')
        review = review_linked_offline_copy(origin, workspace, source)
        choice = choose_linked_offline_copy(self.owner, review, unchanged)
        if choice is None:
            return False
        name, selections = choice
        result = write_linked_offline_copy(review, selections, name, unchanged)
        self.owner.report_status(tr('Offline copy saved: {path}').format(path=result))
        return True

    def open_listed_project(self, path):
        if self.showing_offline_folder():
            tr = getattr(getattr(self.owner, 'shell_language', None), 'text', str)
            try:
                workspace = self.offline_folder()
                return self.owner.documents.open_file(path=path, offline_workspace=workspace)
            except (OSError, ValueError, RuntimeError) as exc:
                self.warn(tr('Offline Projects'), tr(str(exc)))
                return False
        if not self.showing_shared_folder():
            return self.owner.documents.open_file(path=path)
        if not self.can_manage():
            return False
        owner = self.owner
        tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
        try:
            folder = self.shared_folder()
            if Path(path).suffix.casefold() == PACKAGE_SUFFIX:
                documents, active = owner.documents, owner.documents.current
                fingerprint, epoch = owner.document_fingerprint(), self.workspace_epoch

                def current():
                    return (self.showing_shared_folder() and self.shared_path == str(folder.path)
                            and self.workspace_epoch == epoch and owner.documents is documents
                            and documents.current is active and documents.can_switch()
                            and owner.document_fingerprint() == fingerprint)

                return self.receive_reviewed_shared_package(Path(path), folder, current, tr)
            data = folder.open_copy(path)
            return owner.documents.add_shared_project_copy(data, Path(path))
        except (ValueError, OSError, RuntimeError) as exc:
            self.warn(tr('Open Shared Project Copy'), tr(str(exc)))
            return False

    def example_workspace(self):
        if self.examples is None:
            self.examples = ExampleWorkspace.from_application()
        if self._lesson_return is not None:
            # Keep bundled files intact, including in a read-only installation.
            # The regular examples' seed marker does not cover subdirectories.
            return ExampleWorkspace(self.examples.directory / 'Lessons', self.examples.bundled / 'Lessons')
        return self.examples

    def _language_changed(self):
        if self.fusion_page:
            self.fusion_page.retranslate()
        if not self.isHidden():
            self.refresh()

    def _refresh_labels(self, language, lessons):
        russian = getattr(language, 'locale', '') == 'Russian'
        self.projects.itemDelegate().history_hint = 'История версий' if russian else 'Version history'
        title = 'Учебные проекты' if russian else 'Tutorial projects'
        self.guide_button.setText('Пошаговая инструкция' if russian else 'Step-by-step guide (RU)')
        button = self.lessons_button
        button.setProperty('back', lessons)
        if lessons:
            self.subheading.setText(title)
            button.setText('К проектам' if russian else 'Back to projects')
            button.setToolTip(button.text())
        else:
            button.setText(title)
            button.setToolTip('Открыть каталог учебных проектов' if russian else 'Browse tutorial projects')
        self.close_button.setToolTip('Скрыть панель проектов' if russian else 'Hide Data Panel')
        self.close_button.setAccessibleName(self.close_button.toolTip())
        self.search.setPlaceholderText('Поиск проектов' if russian else 'Find a project')
        self.workspace.setAccessibleName('Источник проектов' if russian else 'Project workspace')
        self.projects.setAccessibleName('Проекты выбранного источника' if russian else 'Projects in the selected workspace')
        self.resize_grip.setToolTip('Потяните, чтобы изменить ширину панели' if russian else
                                    'Drag to resize the project panel')
        self.resize_grip.setAccessibleName('Изменить ширину панели проектов' if russian else 'Resize project panel')
        if language is None:
            return
        # The shell creates its language service after the workspace.
        if self._panel_language is not language:
            self._panel_language = language
            if changed := getattr(language, 'changed', None):
                changed.connect(self._language_changed)
        for control in (self.subheading, self.empty, self.local_folder_button,
                        self.offline_folder_button, self.offline_import, self.reference_checkout,
                        self.reference_new_file, self.shared_select, self.shared_import):
            language.translate(control)
        for identity, label in (('local', 'Local Projects'), ('example', 'Example'),
                                ('shared', 'Shared Folder'), ('folder', 'Project Folder'),
                                ('offline', 'Offline Projects')):
            self.workspace.setItemText(self.workspace.findData(identity), language.text(label))
        self.search_field.setAccessibleName(language.text('Project search field'))
        for index, (label, _) in enumerate(_PROJECT_SEARCH_FIELDS):
            self.search_field.setItemText(index, language.text(label))

    def refresh(self):
        documents = getattr(self.owner, 'documents', None)
        if documents is None:
            return
        cloud = not self.project_offline and self.workspace.currentData() == 'fusion'
        self.local_page.setVisible(not cloud)
        self._reflect_project_mode()
        old_watch = self.shared_watcher.directories()
        if old_watch and old_watch != [self._watched_folder()]:
            self.shared_watcher.removePaths(old_watch)
        if cloud:
            self.actions.hide()
            self.shared_actions.hide()
            self.projects.thumbnails.pending.clear()
            self._refresh_labels(getattr(self.owner, 'shell_language', None), False)
            if self.fusion_page is None:
                from UI.main.fusion_team_dialog import FusionTeamPanel
                self.fusion_page = FusionTeamPanel(self)
                self.source_layout.insertWidget(self.source_layout.indexOf(self.local_page) + 1,
                                                self.fusion_page, 1)
            self.fusion_page.show()
            self._arrange_rows()
            return
        if self.fusion_page:
            self.fusion_page.hide()
        selected = self.projects.currentItem()
        previous = selected.data(QtCore.Qt.UserRole) if selected else None
        offline = self.showing_offline_folder()
        self.projects.preview_enabled = not offline
        self.projects.setDragEnabled(not offline)
        if offline:
            self.projects.thumbnails.pending.clear()
        self.projects.clear()
        pinned = () if offline else documents.read_paths('pinned')
        examples = self.showing_examples()
        lessons = examples and self._lesson_return is not None
        language = getattr(self.owner, 'shell_language', None)
        self.lessons_button.setVisible(not offline and self.workspace.currentData() in ('local', 'example'))
        shared = self.showing_shared_folder()
        local = self.showing_local_folder()
        can_pin = not shared and not examples and not offline
        self.pinned_only.setVisible(can_pin)
        restrict_pins = can_pin and self.pinned_only.isChecked()
        self.folder.setVisible(False)
        self.actions.setVisible(not shared)
        self.shared_actions.setVisible(shared)
        self.local_folder_button.setVisible(local)
        self.offline_folder_button.setVisible(offline)
        self.offline_import.setVisible(offline)
        self.reference_checkout.setVisible(offline and not self.project_offline)
        self.reference_new_file.setVisible(not self.project_offline and (offline or local))
        self.reference_new_file.setEnabled(not self.project_offline and (offline or local))
        self.reference_checkout.setEnabled(False)
        self.offline_import.setEnabled(False)
        self.shared_import.setEnabled(False)
        self.subheading.setText('Offline Projects' if offline else 'Shared Projects' if shared else 'Example Projects' if examples else
                                'Project Folder' if local else 'Recent Projects')
        error = None
        if shared or local or offline:
            try:
                workspace = self.offline_folder() if offline else self.shared_folder() if shared else self.local_folder()
                entries = workspace.projects(include_packages=True) if shared else workspace.projects()
                paths = [str(path) for path in entries]
                folder = str(workspace.path)
                self.folder.setToolTip(folder)
                self.folder.show()
                self.shared_import.setEnabled(shared)
                self.offline_import.setEnabled(offline)
                self.reference_checkout.setEnabled(offline and not self.project_offline)
                if folder not in self.shared_watcher.directories():
                    self.shared_watcher.addPath(folder)
            except (OSError, ValueError) as exc:
                paths, error = (), ('The offline project folder is no longer available.'
                                     if offline and isinstance(exc, OSError) else str(exc))
        elif examples:
            try:
                workspace = self.example_workspace()
                paths = [str(path) for path in workspace.projects()]
                folder = str(workspace.directory)
                self.folder.setToolTip(folder)
                self.folder.show()
            except (OSError, ValueError) as exc:
                paths, error = (), str(exc)
                if lessons:
                    location = 'example/Lessons'
                    error = (f'Не удалось открыть учебные проекты из {location}.'
                             if getattr(language, 'locale', '') == 'Russian' else
                             f'Could not open the tutorial projects in {location}.')
        else:
            paths = dict.fromkeys([*pinned, *documents.read_paths('recent')])
        query = _project_search_text(self.search.text()).split()
        field = self.search_field.currentData()
        pinned_paths = set(pinned)
        for path in paths:
            if restrict_pins and path not in pinned_paths:
                continue
            project = Path(path)
            subtitle, notes = _lesson_guide(workspace.bundled, project) if lessons else ('', '')
            candidate = project.stem if field == 'name' else str(project.parent) if field == 'folder' else path
            if subtitle and field != 'folder':
                candidate += ' ' + subtitle
            if query and not all(word in _project_search_text(candidate) for word in query):
                continue
            title = ('★  ' if path in pinned_paths else '') + project.stem
            if subtitle:
                title += '\n' + subtitle
            icon = tool_icon('document')
            if notes:
                # Show the bundled thumbnail immediately while the user's
                # current geometry is tessellated in the background.
                thumbnail = workspace.bundled / project.with_suffix('.png').name
                if thumbnail.is_file():
                    icon = QtGui.QIcon(str(thumbnail))
            item = QtWidgets.QListWidgetItem(icon, title if examples or shared or local or offline else f'{title}\n{project.parent}')
            if notes:
                item.setData(_GUIDE_ROLE, notes)
            item.setData(QtCore.Qt.UserRole, path)
            item.setData(PINNED_ROLE, path in pinned_paths)
            if can_pin and project.suffix.lower() == '.fcad':
                try:
                    modified = project.lstat().st_mtime
                except OSError:
                    pass
                else:
                    number = local_versions.current_number(project)
                    item.setData(VERSION_ROLE, number)
                    item.setData(MODIFIED_ROLE, version_date(modified))
                    item.setData(QtCore.Qt.AccessibleTextRole, f'{title} · V{number} · Alt+Enter')
                    if self.history and self.history.source == path and self.history.revisions:
                        self.history.saved(number)
            if shared and project.suffix.casefold() == PACKAGE_SUFFIX:
                tr = getattr(getattr(self.owner, 'shell_language', None), 'text', str)
                item.setText(f"{title} · {tr('Shared package')}")
                item.setToolTip(f"{path}\n{tr('Review and extract this copy to work locally.')}")
                item.setFlags(item.flags() & ~QtCore.Qt.ItemFlag.ItemIsDragEnabled)
            elif offline and project.parent != workspace.path:
                tr = getattr(getattr(self.owner, 'shell_language', None), 'text', str)
                item.setText(f"{title} · {tr('Local package')}")
                item.setToolTip(f"{path}\n{tr('Pinned revisions are checked when opening.')}")
            else:
                item.setToolTip(path)
            self.projects.addItem(item)
            self.projects.queue_preview(item)
            if path == previous:
                self.projects.setCurrentItem(item)
        have_results = bool(self.projects.count())
        self.result_count.setText(str(self.projects.count()))
        self.projects.setVisible(have_results)
        self.empty.setVisible(not have_results)
        self.empty.setText(error or ('No matching projects' if query else
                                     'No projects in the shared folder' if shared else
                                     'No projects in Example' if examples else
                                     'No pinned projects' if restrict_pins else
                                     'No resident projects in the offline folder' if offline else
                                     'No projects in this folder' if local else 'No recent projects'))
        if have_results and self.projects.currentRow() < 0:
            self.projects.setCurrentRow(0)
        self._refresh_labels(language, lessons)
        self._show_guide()
        self._arrange_rows()

    def can_manage(self):
        if not self.owner.documents.can_switch():
            self.owner.report_status('Finish or cancel the open operation first.')
            return False
        return True

    def choose_directory(self):
        if self.showing_offline_folder():
            return str(self.offline_folder().path)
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
            context = self.offline_context()
            offline = self.offline_folder() if self.showing_offline_folder() else None
            path, _ = QtWidgets.QFileDialog.getSaveFileName(
                self.owner.window, 'New Project', self.choose_directory(), 'FluentCAD model (*.fcad)',
                options=QtWidgets.QFileDialog.Option.DontConfirmOverwrite)
            if not path:
                return False
            if self.offline_context() != context or not self.can_manage():
                raise ValueError('The selected project changed. Select it again.')
            if offline is not None:
                destination = Path(path).absolute()
                path = offline.save_target(destination.with_name(project_filename(destination.name)))
            elif self.is_shared_original(path):
                raise ValueError('Choose a new filename; existing shared project copies are not replaced.')
            units = getattr(self.owner, 'default_document_units', 'mm')
            project = new_project_file(path, units=units)
        except (OSError, ValueError, RuntimeError) as exc:
            self.warn('New Project', exc)
            return False
        return (self.open_listed_project(str(project)) if self.showing_offline_folder()
                else self.owner.documents.open_file(path=str(project)))

    def open_project(self):
        if not (self.showing_examples() or self.showing_local_folder() or self.showing_offline_folder()):
            return self.owner.documents.open_file()
        if not self.can_manage():
            return False
        try:
            path, _ = QtWidgets.QFileDialog.getOpenFileName(
                self.owner.window, 'Open Project…', self.choose_directory(), 'FluentCAD model (*.fcad)')
        except (OSError, ValueError) as exc:
            self.warn('Open Project…', exc)
            return False
        return bool(path) and (self.open_listed_project(path) if self.showing_offline_folder()
                               else self.owner.documents.open_file(path=path))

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
        if self.project_offline:
            return False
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
        if self.project_offline:
            return False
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
        if self.project_offline:
            return False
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

    def show_shared_archive_details(self, path):
        if not self.showing_shared_folder() or not self.can_manage():
            return False
        from UI.main.shared_package_details_dialog import show_shared_package_details

        tr = getattr(getattr(self.owner, 'shell_language', None), 'text', str)
        try:
            folder = self.shared_folder()
        except (OSError, ValueError, RuntimeError) as error:
            self.warn(tr('Shared Package Details'), tr(str(error)))
            return False
        return show_shared_package_details(self.owner, path, folder)

    def menu_for(self, path):
        documents = self.owner.documents
        menu = QtWidgets.QMenu(self.projects)
        if self.showing_offline_folder():
            tr = getattr(getattr(self.owner, 'shell_language', None), 'text', str)
            menu.addAction(tr('Open Offline Project'), lambda: self.open_listed_project(path))
            if self.project_offline:
                menu.addAction(tr('Project File Details…'), lambda: self.show_file_details(path))
            if self.project_offline or (self.offline_path and Path(path).parent.parent == Path(self.offline_path)):
                action = menu.addAction(tr('Export Updated Offline Package…'),
                                        lambda: self.export_offline_package(path))
                active = documents.current
                action.setEnabled(bool(active.path and Path(active.path) == Path(path) and not active.dirty))
            local_path = Path(path)
            if self._cloud_offline_model(local_path) is not None:
                active = documents.current
                action = menu.addAction(tr('Offline Cloud Revision…'), lambda: self.show_cloud_offline_revision(path))
                action.setEnabled(bool(active.path and Path(active.path) == local_path and not active.dirty))
                if not self.project_offline:
                    menu.addAction(tr('Bind Revision Service…'), lambda: self.configure_reference_checkout(path))
            separately_publishable = self.offline_path and (
                local_path.parent == Path(self.offline_path)
                or OfflineWorkspace.package_candidate(self.offline_path, local_path))
            if not self.project_offline and self.shared_path and separately_publishable:
                active = documents.current
                compare = menu.addAction(tr('Compare Offline and Shared Edits…'),
                                         lambda: self.compare_offline_revision(path))
                compare.setEnabled(bool(active.path and Path(active.path) == local_path and not active.dirty))
                action = menu.addAction(tr('Publish Offline Revision…'),lambda: self.publish_offline_revision(path))
                action.setEnabled(bool(active.path and Path(active.path) == Path(path) and not active.dirty))
            return menu
        pinned = path in documents.read_paths('pinned')
        try:
            published = self.is_shared_original(path)
        except (OSError, RuntimeError):
            published = True
        if self.showing_shared_folder() or published:
            tr = getattr(getattr(self.owner, 'shell_language', None), 'text', str)
            if self.showing_shared_folder() and Path(path).suffix.casefold() == PACKAGE_SUFFIX:
                action = menu.addAction(tr('Receive Shared Package…'), lambda: self.open_listed_project(path))
                action.setEnabled(bool(self.offline_path))
                menu.addAction(tr('Shared Package Details…'), lambda: self.show_shared_archive_details(path))
                return menu
            menu.addAction(tr('Open Shared Project Copy'), lambda: self.open_listed_project(path))
            menu.addAction(tr('Keep Local Copy for Offline Use'), lambda: self.keep_offline_copy(path))
            menu.addAction(tr('Project File Details…'), lambda: self.show_file_details(path, shared=True))
            return menu
        tr = getattr(getattr(self.owner, 'shell_language', None), 'text', str)
        menu.addAction(tool_icon('open'), tr('Open Project…'), lambda: documents.open_file(path=path))
        rename = menu.addAction(tool_icon('save_as'), tr('Rename Project…'), lambda: self.rename_project(path))
        remove = menu.addAction(tool_icon('delete_body'), tr('Delete Project…'), lambda: self.delete_project(path))
        for action, sequence in ((rename, 'F2'), (remove, 'Delete')):
            action.setShortcutContext(QtCore.Qt.WidgetShortcut)
            action.setShortcut(QtGui.QKeySequence(sequence))
        menu.addAction(tool_icon('document'), tr('Project File Details…'), lambda: self.show_file_details(path))
        menu.addSeparator()
        if send := getattr(self.owner, 'send_project_to_printing_workspace', None):
            menu.addAction(tool_icon('utilities_printing'), tr('Send to 3D Printing'), lambda: send(path))
        menu.addAction(tool_icon('pin'), tr('Unpin project' if pinned else 'Pin project'),
                       lambda: documents.pin(path, not pinned))
        if not self.showing_examples() and not self.showing_local_folder():
            menu.addAction(tr('Remove from recent projects'), lambda: documents.remove_recent(path))
        return menu

    def project_menu(self, point):
        item = self.projects.itemAt(point)
        if item is not None:
            menu = self.menu_for(item.data(QtCore.Qt.UserRole))
            menu.exec(self.projects.viewport().mapToGlobal(point))
            menu.deleteLater()
