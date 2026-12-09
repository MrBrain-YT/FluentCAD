"""Local project access next to the Design workspace, not a document tree."""
from pathlib import Path

from PySide6 import QtCore, QtWidgets

from UI.main.icons import tool_icon
from UI.main.workspace_controls import chrome_button


class ProjectDataPanel(QtWidgets.QFrame):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setObjectName('projectDataPanel')
        self.setAccessibleName('Data Panel')
        self.setFixedWidth(256)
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

        self.actions = QtWidgets.QWidget()
        actions = QtWidgets.QHBoxLayout(self.actions)
        actions.setContentsMargins(0, 0, 0, 0)
        for key, title, callback in (
                ('parametric_new', 'New Project', lambda: owner.documents.new()),
                ('document', 'Open Project…', lambda: owner.documents.open_file())):
            button = QtWidgets.QPushButton(tool_icon(key), title)
            button.clicked.connect(callback)
            actions.addWidget(button)
        layout.addWidget(self.actions)

        recent = QtWidgets.QLabel('Recent Projects')
        recent.setObjectName('projectDataSubheading')
        layout.addWidget(recent)
        self.search = QtWidgets.QLineEdit()
        self.search.setObjectName('projectDataSearch')
        self.search.setPlaceholderText('Find a local project')
        self.search.setAccessibleName('Find a local project')
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.refresh)
        self.search.returnPressed.connect(self.open_selected)
        layout.addWidget(self.search)

        self.projects = QtWidgets.QListWidget()
        self.projects.setObjectName('projectDataList')
        self.projects.setAccessibleName('Recent local projects')
        self.projects.setIconSize(QtCore.QSize(24, 24))
        self.projects.setTextElideMode(QtCore.Qt.ElideMiddle)
        self.projects.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.projects.itemActivated.connect(self.open_item)
        self.projects.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.projects.customContextMenuRequested.connect(self.project_menu)
        layout.addWidget(self.projects, 1)

        self.empty = QtWidgets.QLabel('No recent projects')
        self.empty.setObjectName('projectDataEmpty')
        self.empty.setWordWrap(True)
        self.empty.setAlignment(QtCore.Qt.AlignTop | QtCore.Qt.AlignLeft)
        layout.addWidget(self.empty, 1)
        self.hide()

    def refresh(self):
        documents = getattr(self.owner, 'documents', None)
        if documents is None:
            return
        selected = self.projects.currentItem()
        previous = selected.data(QtCore.Qt.UserRole) if selected else None
        self.projects.clear()
        pinned = documents.read_paths('pinned')
        paths = dict.fromkeys([*pinned, *documents.read_paths('recent')])
        query = self.search.text().casefold().split()
        for path in paths:
            if not all(word in path.casefold() for word in query):
                continue
            project = Path(path)
            title = ('★  ' if path in pinned else '') + project.stem
            item = QtWidgets.QListWidgetItem(tool_icon('document'), f'{title}\n{project.parent}')
            item.setData(QtCore.Qt.UserRole, path)
            item.setToolTip(path)
            self.projects.addItem(item)
            if path == previous:
                self.projects.setCurrentItem(item)
        have_results = bool(self.projects.count())
        self.projects.setVisible(have_results)
        self.empty.setVisible(not have_results)
        self.empty.setText('No matching projects' if query else 'No recent projects')
        if have_results and self.projects.currentRow() < 0:
            self.projects.setCurrentRow(0)
        language = getattr(self.owner, 'shell_language', None)
        if language is not None:
            language.translate(self.empty)

    def open_selected(self):
        if (item := self.projects.currentItem()) is not None:
            self.open_item(item)

    def open_item(self, item):
        self.owner.documents.open_file(path=item.data(QtCore.Qt.UserRole))

    def project_menu(self, point):
        item = self.projects.itemAt(point)
        if item is None:
            return
        path = item.data(QtCore.Qt.UserRole)
        documents = self.owner.documents
        pinned = path in documents.read_paths('pinned')
        menu = QtWidgets.QMenu(self.projects)
        menu.addAction('Open Project…', lambda: documents.open_file(path=path))
        menu.addAction('Unpin project' if pinned else 'Pin project', lambda: documents.pin(path, not pinned))
        menu.addAction('Remove from recent projects', lambda: documents.remove_recent(path))
        menu.exec(self.projects.viewport().mapToGlobal(point))
        menu.deleteLater()
