"""List of actual unresolved projections in the sketch being edited."""
from PySide6 import QtCore, QtWidgets


class LostProjectionDialog(QtWidgets.QDialog):
    def __init__(self, rows, parent, select_preview):
        super().__init__(parent)
        self.setWindowTitle('Manage Lost Projections')
        self.setMinimumWidth(455)
        self.action = self.identifier = None
        self._rows = {item.identifier: item for item in rows}
        self._select_preview = select_preview
        layout = QtWidgets.QVBoxLayout(self)
        table = self.table = QtWidgets.QTreeWidget()
        table.setRootIsDecorated(False)
        table.setHeaderLabels(['Lost projection', 'Previous source'])
        table.setAccessibleName('Unresolved sketch projections')
        for i, row in enumerate(rows, 1):
            kinds = {'edge': 'Edge', 'vertex': 'Vertex', 'sketch_curve': 'Sketch curve',
                     'face': 'Face', 'body': 'Body silhouette'}
            item = QtWidgets.QTreeWidgetItem([f'{i}. {kinds.get(row.kind, row.kind)}', row.source_name])
            item.setData(0, QtCore.Qt.UserRole, row.identifier)
            table.addTopLevelItem(item)
        table.header().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeToContents)
        layout.addWidget(table)
        self.reason = QtWidgets.QLabel()
        self.reason.setWordWrap(True)
        self.reason.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.reason)
        layout.addWidget(QtWidgets.QLabel('Highlight shows the last saved geometry, not a current projection.'))
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel)
        self.relink = buttons.addButton('Relink…', QtWidgets.QDialogButtonBox.ActionRole)
        self.break_link = buttons.addButton('Break Link…', QtWidgets.QDialogButtonBox.ActionRole)
        self.break_link.setToolTip('Keep the last saved geometry without its source.')
        self.remove = buttons.addButton('Remove Projection…', QtWidgets.QDialogButtonBox.ActionRole)
        self.relink.clicked.connect(lambda: self._choose('relink'))
        self.break_link.clicked.connect(lambda: self._choose('break'))
        self.remove.clicked.connect(lambda: self._choose('remove'))
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        table.currentItemChanged.connect(self._selection_changed)
        table.setCurrentItem(table.topLevelItem(0))

    def _selection_changed(self, current, previous=None):
        identifier = current.data(0, QtCore.Qt.UserRole) if current is not None else None
        row = self._rows.get(identifier)
        self.remove.setEnabled(row is not None)
        self.relink.setEnabled(row is not None and row.can_relink)
        self.break_link.setEnabled(row is not None and row.can_break)
        message = row.issue if row else ''
        if row and not row.can_relink:
            message += '\nRelink here supports single edges, vertices, sketch curves, and compatible rectangular faces.'
        if row and not row.can_break:
            message += '\nBreak Link here requires one saved planar line, circular curve or point.'
        self.reason.setText(message)
        self._select_preview(identifier)

    def _choose(self, action):
        item = self.table.currentItem()
        identifier = item.data(0, QtCore.Qt.UserRole) if item else None
        row = self._rows.get(identifier)
        if (row is not None and (action != 'relink' or row.can_relink)
                and (action != 'break' or row.can_break)):
            self.action, self.identifier = action, identifier
            self.accept()
