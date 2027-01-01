"""A tab-local, read-only view of the original Fusion archive timeline."""

from PySide6 import QtCore, QtWidgets as W


_KINDS = {
    'datum_plane': ('Construction plane', 'Рабочая плоскость'),
    'planar_sketch': ('Sketch', 'Эскиз'),
    'extrude': ('Extrude', 'Выдавливание'),
    'revolve': ('Revolve', 'Вращение'),
    'loft': ('Loft', 'По сечениям'),
    'rectangular_pattern': ('Rectangular pattern', 'Прямоугольный массив'),
    'circular_pattern': ('Circular pattern', 'Круговой массив'),
    'fillet': ('Fillet', 'Скругление'),
}


def _russian(owner):
    return getattr(getattr(owner, 'shell_language', None), 'locale', '') == 'Russian'


def _title(owner):
    return 'История построения Fusion' if _russian(owner) else 'Fusion design history'


class FusionSourceHistory(W.QDialog):
    def __init__(self, owner, document):
        super().__init__(owner.window)
        self.setObjectName('fusionSourceHistory')
        self.setAttribute(QtCore.Qt.WA_DeleteOnClose)
        self.setWindowTitle(f'{_title(owner)} · {document.title}')
        self.resize(540, 420)
        self.history = document.fusion_history
        self.ru = _russian(owner)
        layout = W.QVBoxLayout(self)
        note = W.QLabel('Исходные операции из архива F3D. Список доступен только для чтения. '
                        'Изменения модели в FluentCAD здесь не отображаются.' if self.ru else
                        'Original operations from the F3D archive. This read-only list does not reflect '
                        'changes made in FluentCAD.')
        note.setWordWrap(True)
        layout.addWidget(note)
        if self.history[0].component:
            components = W.QComboBox()
            components.setAccessibleName('Компонент' if self.ru else 'Component')
            components.addItems([group.component for group in self.history])
            components.currentIndexChanged.connect(self.show_component)
            layout.addWidget(components)
        self.search = W.QLineEdit()
        self.search.setPlaceholderText('Поиск по названию, типу или номеру' if self.ru else
                                       'Search by name, operation or step number')
        self.search.setAccessibleName(self.search.placeholderText())
        self.search.setClearButtonEnabled(True)
        layout.addWidget(self.search)
        self.table = W.QTableWidget(0, 3)
        self.table.setAccessibleName(_title(owner))
        self.table.setHorizontalHeaderLabels(['№', 'Название', 'Операция'] if self.ru else
                                             ['#', 'Name', 'Operation'])
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(W.QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, W.QHeaderView.Stretch)
        self.table.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(W.QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        layout.addWidget(self.table, 1)
        buttons = W.QDialogButtonBox(W.QDialogButtonBox.Close)
        buttons.button(W.QDialogButtonBox.Close).setText('Закрыть' if self.ru else 'Close')
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.search.textChanged.connect(self.filter_rows)
        self.show_component(0)
        self.search.setFocus()

    def show_component(self, index):
        steps = self.history[index].steps
        self.table.setRowCount(len(steps))
        for row, step in enumerate(steps):
            operation = _KINDS[step.kind][self.ru]
            for col, value in enumerate((str(row + 1), step.name, operation)):
                item = W.QTableWidgetItem(value)
                item.setFlags(QtCore.Qt.ItemIsEnabled | QtCore.Qt.ItemIsSelectable)
                self.table.setItem(row, col, item)
        self.filter_rows(self.search.text())
        self.table.scrollToTop()

    def filter_rows(self, text):
        query = text.casefold().strip()
        for row in range(self.table.rowCount()):
            match = any(query in self.table.item(row, col).text().casefold() for col in range(3))
            self.table.setRowHidden(row, not match)


class _HistoryButton(W.QToolButton):
    def __init__(self, owner):
        super().__init__(owner.window.statusBar())
        self.owner = owner
        self.setObjectName('fusionSourceHistoryButton')
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.clicked.connect(self.open_history)
        tabs = owner.documents.tabs
        tabs.currentChanged.connect(self.refresh)
        if hasattr(tabs, 'gesture_finished'):
            tabs.gesture_finished.connect(self.refresh)
        # Closing the last tab replaces its document without changing index.
        if hasattr(owner, 'timeline_widget'):
            owner.timeline_widget.model().modelReset.connect(self.refresh)
        if changed := getattr(getattr(owner, 'shell_language', None), 'changed', None):
            changed.connect(self.refresh)
        owner.window.statusBar().addPermanentWidget(self)

    def refresh(self):
        self.setText(_title(self.owner))
        self.setAccessibleName(self.text())
        self.setVisible(bool(getattr(self.owner.documents.current, 'fusion_history', ())))

    def open_history(self):
        document = self.owner.documents.current
        if getattr(document, 'fusion_history', ()):
            FusionSourceHistory(self.owner, document).open()
        else:
            self.hide()


def attach_source_history(owner, document, history):
    """Keep the original labels in memory only, independent of edits and undo."""
    if not history:
        return
    document.fusion_history = history
    if not hasattr(owner, 'fusion_history_button'):
        owner.fusion_history_button = _HistoryButton(owner)
    owner.fusion_history_button.refresh()


def recovery_notice(owner):
    return ('Модель открыта как геометрия. Проверенные шаги доступны по кнопке «История построения Fusion».'
            if _russian(owner) else
            'Geometry imported. See Fusion design history for the verified, read-only steps.')
