"""Navigate dependencies and conversion blockers without rolling back history."""
from PySide6 import QtCore, QtWidgets


class TimelineDependenciesDialog(QtWidgets.QDialog):
    feature_requested = QtCore.Signal(str)

    def __init__(self, report, parent=None, *, blockers=(), translate=None):
        super().__init__(parent)
        self.translate = translate or (lambda text: text)
        self.setWindowTitle(self.translate('Timeline Dependencies'))
        self.setMinimumSize(420, 290)
        self.resize(490, 355)
        layout = QtWidgets.QVBoxLayout(self)
        heading = QtWidgets.QLabel(report.feature.name)
        heading.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(heading)
        if blockers:
            note = QtWidgets.QLabel(self.translate(
                'Conversion cancelled: later timeline steps still reference geometry that would be replaced.'))
            note.setWordWrap(True)
            layout.addWidget(note)
        self.tree = tree = QtWidgets.QTreeWidget()
        tree.setHeaderLabels([self.translate('Timeline Feature'), self.translate('Relation')])
        tree.setRootIsDecorated(True)
        tree.setUniformRowHeights(True)
        tree.header().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        if blockers:
            group = self._group('Conversion blockers')
            for blocker in blockers:
                self._item(group, blocker.owner_name, 'Later step', blocker.owner_id)
        for label, rows in (('Uses', report.inputs), ('Used By', report.consumers)):
            group = self._group(label)
            for row in rows:
                relation = 'Direct' if row.distance == 1 else 'Indirect'
                self._item(group, f'{row.row}. {row.name}', relation, row.identity)
            if not rows:
                self._item(group, self.translate('None'), '', None)
        tree.expandAll()
        tree.itemDoubleClicked.connect(lambda _item, _column: self.reveal_selected())
        layout.addWidget(tree)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close, parent=self)
        self.show_button = buttons.addButton(self.translate('Show in Timeline'), QtWidgets.QDialogButtonBox.ActionRole)
        self.show_button.clicked.connect(self.reveal_selected)
        buttons.rejected.connect(self.reject)
        tree.currentItemChanged.connect(self._selection_changed)
        layout.addWidget(buttons)
        self._selection_changed()

    def _group(self, label):
        return QtWidgets.QTreeWidgetItem(self.tree, [self.translate(label)])

    def _item(self, group, title, relation, identity):
        item = QtWidgets.QTreeWidgetItem(group, [title, self.translate(relation)])
        item.setData(0, QtCore.Qt.UserRole, identity)

    def _selection_changed(self, *_):
        item = self.tree.currentItem()
        self.show_button.setEnabled(bool(item is not None and item.data(0, QtCore.Qt.UserRole)))

    def reveal_selected(self):
        item = self.tree.currentItem()
        if item is not None and (identity := item.data(0, QtCore.Qt.UserRole)):
            self.feature_requested.emit(identity)
            self.accept()
