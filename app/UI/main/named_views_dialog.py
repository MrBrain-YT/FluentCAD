"""Manage a set of named views without committing interim changes."""
from PySide6 import QtCore, QtWidgets

from UI.model.named_views import NamedViewDraft


class NamedViewsDialog(QtWidgets.QDialog):
    def __init__(self, owner, views, camera, *, view_state=None, current=lambda: True):
        super().__init__(owner.window)
        self.owner = owner
        self.camera = camera
        self.before = camera.snapshot()
        self.before_display = view_state
        self.current = current
        self.translate = getattr(getattr(owner, 'shell_language', None), 'text', str)
        self.draft = NamedViewDraft(views)
        self.previews = False
        self.setWindowTitle(self.translate('Manage Named Views'))
        self.setProperty('anchorUnderCube', True)
        self.resize(460, 310)
        layout = QtWidgets.QVBoxLayout(self)
        self.query = QtWidgets.QLineEdit()
        self.query.setPlaceholderText('Find a named view')
        self.query.setAccessibleName('Find a named view')
        layout.addWidget(self.query)
        self.views = QtWidgets.QListWidget()
        self.views.setAccessibleName('Named Views')
        self.views.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        layout.addWidget(self.views, 1)
        buttons = QtWidgets.QGridLayout()
        layout.addLayout(buttons)
        commands = [('Preview', self.preview), ('Rename…', self.rename),
                    ('Duplicate…', self.duplicate), ('Update from Current View', self.update),
                    ('New Named View…', self.add), ('Remove selected', self.remove)]
        self.controls = {}
        for index, (label, run) in enumerate(commands):
            button = QtWidgets.QPushButton(label)
            button.setAutoDefault(False)
            button.clicked.connect(run)
            buttons.addWidget(button, index // 3, index % 3)
            self.controls[label] = button
        self.controls['Update from Current View'].setToolTip('Use the camera position from before this dialog opened.')
        self.controls['Preview'].setToolTip(self.translate('Preview the camera without switching display settings.'))
        self.with_display = QtWidgets.QCheckBox(self.translate('Save visual style and grid'))
        self.with_display.setObjectName('namedViewCaptureDisplay')
        self.with_display.setVisible(self.before_display is not None)
        layout.addWidget(self.with_display)
        self.notice = QtWidgets.QLabel()
        self.notice.setWordWrap(True)
        self.notice.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.notice)
        footer = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        footer.accepted.connect(self.accept)
        footer.rejected.connect(self.reject)
        layout.addWidget(footer)
        self.query.textChanged.connect(self.filter)
        self.views.itemSelectionChanged.connect(self.update_buttons)
        self.views.itemDoubleClicked.connect(lambda _item: self.preview())
        self.finished.connect(self.restore_camera)
        self.reload()

    def selection(self):
        return [item.text() for item in self.views.selectedItems() if not item.isHidden()]

    def reload(self, current=None):
        self.views.clear()
        for name in self.draft.names:
            item = QtWidgets.QListWidgetItem(name)
            if self.draft.view_state(name) is not None:
                item.setToolTip(self.translate('Restores the camera, visual style and document grid.'))
            self.views.addItem(item)
        self.filter()
        if current is not None:
            matches = self.views.findItems(current, QtCore.Qt.MatchExactly)
            if matches and not matches[0].isHidden():
                self.views.setCurrentItem(matches[0], QtCore.QItemSelectionModel.ClearAndSelect)
        if not self.selection():
            for index in range(self.views.count()):
                item = self.views.item(index)
                if not item.isHidden():
                    self.views.setCurrentItem(item, QtCore.QItemSelectionModel.ClearAndSelect)
                    break
        self.update_buttons()

    def filter(self):
        words = self.query.text().casefold().split()
        with QtCore.QSignalBlocker(self.views):
            for index in range(self.views.count()):
                item = self.views.item(index)
                hidden = not all(word in item.text().casefold() for word in words)
                item.setHidden(hidden)
                if hidden:
                    item.setSelected(False)
        self.update_buttons()

    def update_buttons(self):
        selected = self.selection()
        for key in ('Preview', 'Rename…', 'Update from Current View', 'Duplicate…'):
            self.controls[key].setEnabled(len(selected) == 1)
        room = len(self.draft.names) < self.draft.LIMIT
        self.controls['New Named View…'].setEnabled(room)
        self.controls['Duplicate…'].setEnabled(room and len(selected) == 1)
        self.controls['Remove selected'].setEnabled(bool(selected))

    def prompt(self, title, initial, apply):
        name, accepted = self.owner.panel_inputs.getText(self, title, 'View name', text=initial)
        if not accepted or not self.current():
            return
        try:
            name = apply(name)
        except ValueError as exc:
            self.notice.setText(str(exc))
            return
        self.notice.clear()
        self.reload(name)

    def add(self):
        view_state = self.before_display if self.with_display.isChecked() else None
        self.prompt('New Named View', '', lambda name: self.draft.add(name, self.before, view_state=view_state))

    def rename(self):
        if len(selected := self.selection()) == 1:
            source = selected[0]
            self.prompt('Rename view', source, lambda name: self.draft.rename(source, name))

    def duplicate(self):
        if len(selected := self.selection()) == 1:
            source = selected[0]
            self.prompt('Duplicate view', '', lambda name: self.draft.duplicate(source, name))

    def update(self):
        if len(selected := self.selection()) == 1 and self.current():
            if self.with_display.isChecked() and self.before_display is not None:
                self.draft.update(selected[0], self.before, view_state=self.before_display)
                self.reload(selected[0])
            else:
                self.draft.update(selected[0], self.before)
            self.notice.setText('Updated from the camera before this dialog opened.')

    def remove(self):
        self.draft.remove(self.selection())
        self.notice.clear()
        self.reload()

    def preview(self):
        if self.current() and len(selected := self.selection()) == 1:
            self.previews = True
            self.camera.restore(self.draft.pose(selected[0]))

    def restore_camera(self, _result):
        if self.previews and self.current():
            self.camera.restore(self.before)
