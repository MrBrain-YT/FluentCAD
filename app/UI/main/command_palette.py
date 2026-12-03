"""Search and keep frequently used commands by workspace."""
from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.workspace_controls import chrome_button


ALIASES = {
    'sketch': 'эскиз чертить', 'extrude': 'вытянуть выдавить', 'revolve': 'вращение вращать',
    'sweep': 'вытянуть вдоль траектории', 'loft': 'лофт сечения', 'shell': 'оболочка',
    'hole': 'отверстие сверление', 'thread': 'резьба', 'fillet_all': 'скругление галтель',
    'chamfer_all': 'фаска', 'move': 'перемещение копировать', 'trim': 'обрезать',
    'extend': 'продлить', 'offset': 'смещение', 'scale': 'масштаб', 'mirror': 'отразить зеркало',
    'line': 'линия отрезок', 'rectangle': 'прямоугольник', 'circle': 'окружность круг',
    'dimension': 'размер', 'fit': 'вписать приблизить', 'selection_filters': 'выделение фильтр',
    'save': 'сохранить', 'open': 'открыть', 'parameters': 'параметры формулы', 'preferences': 'настройки',
}


class CommandPalette(QtWidgets.QDialog):
    def __init__(self, parent, entries, settings, workspace, available):
        super().__init__(parent)
        self.settings = settings
        self.workspace = f'commands/{workspace}'
        self.available = available
        self.entries = entries
        self.action = None
        self.pinned = self.read_order('pinned')
        self.recent = self.read_order('recent')
        self.setWindowTitle('Find a command')
        self.resize(490, 360)
        layout = QtWidgets.QVBoxLayout(self)
        self.query = QtWidgets.QLineEdit()
        self.query.setPlaceholderText('Search commands')
        self.query.setAccessibleName('Search commands')
        self.query.textChanged.connect(self.refresh)
        self.query.returnPressed.connect(self.confirm)
        layout.addWidget(self.query)
        self.results = QtWidgets.QListWidget()
        self.results.setAccessibleName('Matching commands')
        self.results.itemActivated.connect(lambda _item: self.confirm())
        self.results.currentItemChanged.connect(self.update_footer)
        layout.addWidget(self.results)
        row = QtWidgets.QHBoxLayout()
        self.details = QtWidgets.QLabel()
        self.details.setWordWrap(True)
        row.addWidget(self.details, 1)
        self.pin = chrome_button('pin', 'Pin or unpin command', self.toggle_pin)
        self.pin.setCheckable(True)
        row.addWidget(self.pin)
        layout.addLayout(row)
        for key, step in (('Up', -1), ('Down', 1)):
            shortcut = QtGui.QShortcut(QtGui.QKeySequence(key), self.query)
            shortcut.setContext(QtCore.Qt.WidgetShortcut)
            shortcut.activated.connect(lambda offset=step: self.move_selection(offset))
        self.refresh()
        self.query.setFocus()

    def read_order(self, key):
        saved = self.settings.value(f'{self.workspace}/{key}', [])
        return saved if isinstance(saved, list) else [saved] if isinstance(saved, str) else []

    def refresh(self):
        current = self.results.currentItem()
        prior = current.data(QtCore.Qt.UserRole) if current is not None else None
        self.results.clear()
        query = self.query.text().casefold().split()
        order = list(dict.fromkeys([*self.pinned, *self.recent, *self.entries]))
        for key in order:
            action = self.entries.get(key)
            if action is None:
                continue
            title = action.text().replace('&', '')
            terms = f'{title.casefold()} {key.replace("_", " ")} {ALIASES.get(key, "")}'
            if not all(word in terms for word in query):
                continue
            shortcut = action.property('shortcutLabel')
            label = title + (f'    {shortcut}' if shortcut else '')
            if key in self.pinned:
                label += '   ★'
            item = QtWidgets.QListWidgetItem(action.icon(), label)
            item.setData(QtCore.Qt.UserRole, key)
            if self.available(key, action):
                item.setToolTip(self.available(key, action))
                item.setForeground(self.palette().brush(QtGui.QPalette.PlaceholderText))
            self.results.addItem(item)
            if key == prior:
                self.results.setCurrentItem(item)
        if self.results.currentRow() < 0 and self.results.count():
            self.results.setCurrentRow(0)
        self.update_footer()

    def move_selection(self, step):
        if self.results.count():
            self.results.setCurrentRow(max(0, min(self.results.currentRow() + step, self.results.count() - 1)))

    def update_footer(self, *_):
        item = self.results.currentItem()
        key = item.data(QtCore.Qt.UserRole) if item is not None else None
        self.pin.setEnabled(key is not None)
        self.pin.setChecked(key in self.pinned)
        self.details.setText(item.toolTip() or 'Enter to run' if item is not None else 'No matching commands')

    def toggle_pin(self):
        if (item := self.results.currentItem()) is not None:
            key = item.data(QtCore.Qt.UserRole)
            if key in self.pinned:
                self.pinned.remove(key)
            else:
                self.pinned.insert(0, key)
            self.settings.setValue(f'{self.workspace}/pinned', self.pinned)
            self.refresh()

    def confirm(self):
        if (item := self.results.currentItem()) is None:
            return
        key = item.data(QtCore.Qt.UserRole)
        chosen = self.entries[key]
        if self.available(key, chosen):
            return
        self.recent = [key, *(entry for entry in self.recent if entry != key)][:12]
        self.settings.setValue(f'{self.workspace}/recent', self.recent)
        self.action = chosen
        self.accept()
