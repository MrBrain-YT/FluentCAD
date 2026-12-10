"""Find a named feature or a problem in a long, compact timeline."""

from dataclasses import dataclass
from PySide6 import QtCore, QtWidgets


@dataclass(frozen=True)
class TimelineSearchRow:
    number: int
    identity: str
    name: str
    kind: str
    state: str
    detail: str = ''

    def matches(self, query, localized_state=''):
        searchable = (f'{self.number} {self.name} {self.kind.replace("_", " ")} '
                      f'{self.state} {localized_state} {self.detail}').casefold()
        return all(token in searchable for token in query.casefold().split())


def timeline_search_rows(graph):
    rows = []
    for index, feature in enumerate(graph.features, 1):
        detail = graph.blocked.get(feature.id, '')
        links = graph.link_issues.get(feature.id)
        state = ('Suppressed' if feature.suppressed else 'Blocked' if detail else 'Link warning' if links else 'Active')
        if links and not detail:
            detail = '; '.join(str(value) for value in links.values())
        rows.append(TimelineSearchRow(index, feature.id, feature.name, feature.kind, state, detail))
    return rows


class TimelineFindDialog(QtWidgets.QDialog):
    def __init__(self, rows, parent=None, translate=None):
        super().__init__(parent)
        self._text = translate or (lambda value: value)
        self.rows = tuple(rows)
        self.feature_id = None
        self.setWindowTitle(self._text('Find Feature in Timeline'))
        self.setMinimumSize(420, 290)
        self.resize(480, 340)
        layout = QtWidgets.QVBoxLayout(self)
        self.search = QtWidgets.QLineEdit()
        self.search.setAccessibleName(self._text('Find Feature in Timeline'))
        self.search.setPlaceholderText(self._text('Search by name, operation or step number'))
        self.search.setClearButtonEnabled(True)
        self.search.installEventFilter(self)
        layout.addWidget(self.search)
        self.problems = QtWidgets.QCheckBox(self._text('Problems only'))
        layout.addWidget(self.problems)
        self.results = QtWidgets.QListWidget()
        self.results.setAccessibleName(self._text('Matching timeline features'))
        self.results.setAlternatingRowColors(True)
        layout.addWidget(self.results)
        self.summary = QtWidgets.QLabel()
        layout.addWidget(self.summary)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel,
                                             parent=self)
        self.show_button = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.show_button.setText(self._text('Show in Timeline'))
        buttons.accepted.connect(self.accept_selected)
        buttons.rejected.connect(self.reject)
        self.results.itemDoubleClicked.connect(lambda _item: self.accept_selected())
        layout.addWidget(buttons)
        self.search.textChanged.connect(self.refresh)
        self.problems.toggled.connect(self.refresh)
        self.refresh()
        self.search.setFocus()

    def refresh(self):
        previous = self.results.currentItem()
        identity = previous.data(QtCore.Qt.UserRole) if previous is not None else None
        query = self.search.text()
        self.results.clear()
        selected = None
        for row in self.rows:
            if ((not row.matches(query, self._text(row.state)))
                    or self.problems.isChecked() and row.state not in ('Blocked', 'Link warning')):
                continue
            label = f'{row.number}. {row.name}   ·   {self._text(row.state)}'
            item = QtWidgets.QListWidgetItem(label)
            item.setData(QtCore.Qt.UserRole, row.identity)
            item.setToolTip(row.detail or row.kind.replace('_', ' '))
            self.results.addItem(item)
            if identity == row.identity:
                selected = item
        count = self.results.count()
        self.summary.setText(self._text('Matching steps: {count}').format(count=count))
        self.show_button.setEnabled(bool(count))
        if count:
            self.results.setCurrentItem(selected or self.results.item(0))

    def eventFilter(self, watched, event):
        if watched is getattr(self, 'search', None) and event.type() == QtCore.QEvent.KeyPress:
            key = event.key()
            if key in (QtCore.Qt.Key_Down, QtCore.Qt.Key_Up):
                direction = 1 if key == QtCore.Qt.Key_Down else -1
                row = self.results.currentRow() + direction
                self.results.setCurrentRow(max(0, min(self.results.count() - 1, row)))
                return True
            if key in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter):
                self.accept_selected()
                return True
        return False

    def accept_selected(self):
        item = self.results.currentItem()
        if item is not None:
            self.feature_id = item.data(QtCore.Qt.UserRole)
            self.accept()
