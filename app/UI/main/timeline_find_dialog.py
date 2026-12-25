"""Find a named feature or a problem in a long, compact timeline."""

from dataclasses import dataclass
from PySide6 import QtCore, QtWidgets


# Stable feature kinds mapped to actual ribbon command labels, not guessed
# from saved names or mechanically title-cased engine keys.
_OPERATION_LABELS = {
    'planar_sketch': ('Sketch',), 'rectangle_sketch': ('Sketch',),
    'extrude': ('Extrude',), 'revolve': ('Revolve',), 'sweep': ('Sweep',), 'loft': ('Loft',),
    'pipe': ('Pipe',), 'press_pull': ('Press Pull',), 'hole': ('Hole',), 'thread': ('Thread',),
    'fillet': ('Fillet',), 'chamfer': ('Chamfer',), 'shell': ('Shell',), 'draft': ('Draft',),
    'move': ('Move / Copy',), 'scale': ('Scale',), 'mirror': ('Mirror',),
    'combine': ('Combine',), 'split_face': ('Split Face',), 'split_body': ('Split Body',),
    'replace_face': ('Replace Face',), 'delete_face': ('Delete Face',),
    'extrude_surface': ('Extrude Surface',), 'revolve_surface': ('Revolve Surface',),
    'sweep_surface': ('Sweep Surface',), 'loft_surface': ('Loft Surface',),
    'offset_surface': ('Offset Surface',), 'thicken_surface': ('Thicken Surface',),
    'placed_primitive': ('Placed Primitive',),
}


@dataclass(frozen=True)
class TimelineSearchRow:
    number: int
    identity: str
    name: str
    kind: str
    state: str
    detail: str = ''
    components: tuple = ()
    filtered: bool = False
    variant_labels: tuple[str, ...] = ()

    @property
    def operation_labels(self):
        return (*_OPERATION_LABELS.get(self.kind, ()), *self.variant_labels)

    def matches(self, query, localized_state='', localized_operations=()):
        labels = ' '.join((*self.operation_labels, *localized_operations))
        searchable = (f'{self.number} {self.name} {self.kind.replace("_", " ")} '
                      f'{self.state} {localized_state} {self.detail} {" ".join(self.components)} {labels}').casefold()
        return all(token in searchable for token in query.casefold().split())


def _variant_labels(feature):
    if feature.kind not in ('primitive', 'placed_primitive'):
        return ()
    from UI.model.placed_primitive import PRIMITIVE_NAMES

    primitive = feature.parameters.get('type')
    label = PRIMITIVE_NAMES.get(primitive) if isinstance(primitive, str) else None
    return (label,) if label is not None else ()


def timeline_search_rows(graph, component_scope=None, filtered=()):
    rows = []
    for index, feature in enumerate(graph.features, 1):
        detail = graph.blocked.get(feature.id, '')
        links = graph.link_issues.get(feature.id)
        state = ('Suppressed' if feature.suppressed else 'Blocked' if detail else 'Link warning' if links else 'Active')
        if links and not detail:
            detail = '; '.join(str(value) for value in links.values())
        components = ()
        if component_scope is not None and (scope := component_scope.affiliations.get(feature.id)) is not None:
            components = tuple(component_scope.names[key] for key in scope.occurrences if key in component_scope.names)
        rows.append(TimelineSearchRow(index, feature.id, feature.name, feature.kind, state, detail,
                                      components, feature.id in filtered, _variant_labels(feature)))
    return rows


class TimelineFindDialog(QtWidgets.QDialog):
    def __init__(self, rows, parent=None, translate=None):
        super().__init__(parent)
        self._text = translate or (lambda value: value)
        self.rows = tuple(rows)
        self._localized_operations = {label: self._text(label) for label in
                                      {label for row in self.rows for label in row.operation_labels}}
        self.feature_id = None
        self.setWindowTitle(self._text('Find Feature in Timeline'))
        self.setMinimumSize(420, 290)
        self.resize(480, 340)
        layout = QtWidgets.QVBoxLayout(self)
        self.search = QtWidgets.QLineEdit()
        self.search.setAccessibleName(self._text('Find Feature in Timeline'))
        placeholder = ('Search by name, operation, component or step number'
                       if any(row.components for row in self.rows) else 'Search by name, operation or step number')
        self.search.setPlaceholderText(self._text(placeholder))
        self.search.setClearButtonEnabled(True)
        self.search.installEventFilter(self)
        layout.addWidget(self.search)
        self.problems = QtWidgets.QCheckBox(self._text('Problems only'))
        filters = QtWidgets.QHBoxLayout()
        filters.addWidget(self.problems)
        self.only_visible = QtWidgets.QCheckBox(self._text('Exclude filtered components'))
        self.only_visible.setVisible(any(row.filtered for row in self.rows))
        filters.addWidget(self.only_visible)
        filters.addStretch()
        layout.addLayout(filters)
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
        self.only_visible.toggled.connect(self.refresh)
        self.refresh()
        self.search.setFocus()

    def refresh(self):
        previous = self.results.currentItem()
        identity = previous.data(QtCore.Qt.UserRole) if previous is not None else None
        query = self.search.text()
        self.results.clear()
        selected = None
        for row in self.rows:
            localized = (self._localized_operations[label] for label in row.operation_labels)
            if (not row.matches(query, self._text(row.state), localized)
                    or self.problems.isChecked() and row.state not in ('Blocked', 'Link warning')
                    or self.only_visible.isChecked() and row.filtered):
                continue
            label = f'{row.number}. {row.name}   ·   {self._text(row.state)}'
            if row.components:
                label += '   ·   ' + ', '.join(dict.fromkeys(row.components))
            item = QtWidgets.QListWidgetItem(label)
            item.setData(QtCore.Qt.UserRole, row.identity)
            tooltip = row.detail or row.kind.replace('_', ' ')
            if row.filtered:
                tooltip += '\n' + self._text('Hidden by the active component filter. Show in Timeline will reveal this step.')
            item.setToolTip(tooltip)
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
