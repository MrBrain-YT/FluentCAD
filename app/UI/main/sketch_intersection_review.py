"""Small inspection list for the spatial section preview, docked below ViewCube."""

from PySide6 import QtCore, QtWidgets


class SketchIntersectionReview(QtWidgets.QWidget):
    """Selecting a row only highlights the existing preview; it never edits a sketch."""

    def __init__(self, translate, parent=None):
        super().__init__(parent)
        self.translate = translate
        self.setObjectName('sketchIntersectionReview')
        self.rows = QtWidgets.QTreeWidget()
        self.rows.setObjectName('sketchIntersectionCurves')
        self.rows.setAccessibleName(translate('Intersection curves'))
        self.rows.setHeaderLabels([translate('Curve'), translate('Length (mm)')])
        self.rows.setRootIsDecorated(False)
        self.rows.setItemsExpandable(False)
        self.rows.setUniformRowHeights(True)
        self.rows.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.rows.header().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        self.rows.header().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeToContents)
        self.rows.setMinimumHeight(78)
        self.rows.setMaximumHeight(160)
        self.rows.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Preferred)

        self.note = QtWidgets.QLabel(translate('Choose a row to highlight a curve. Apply keeps every listed curve.'))
        self.note.setWordWrap(True)
        self.note.setTextFormat(QtCore.Qt.PlainText)
        self.clear = QtWidgets.QPushButton(translate('Show All Curves'))
        self.clear.clicked.connect(self.rows.clearSelection)
        self.clear.setEnabled(False)
        self.rows.itemSelectionChanged.connect(self._selection_changed)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 3, 0, 0)
        layout.addWidget(self.rows)
        layout.addWidget(self.note)
        layout.addWidget(self.clear)
        self.session = None
        self._data = ()
        self.hide()

    def attach(self, session):
        self.session = session
        session.set_review_callback(self.set_rows)

    def set_rows(self, rows):
        rows = tuple(rows)
        if rows == self._data:
            return
        self._data = rows
        with QtCore.QSignalBlocker(self.rows):
            self.rows.clear()
            for row in rows:
                tr = self.translate
                if row.nesting_depth == 0:
                    label = tr('Outer section loop')
                elif row.nesting_depth is not None:
                    label = tr('Inner section loop {index}').format(index=row.nesting_depth)
                else:
                    state = tr('Closed curve') if row.closed else tr('Open curve')
                    label = tr('Curve {index}: {type}').format(index=row.branch, type=state)
                if any(record.support != row.support for record in rows):
                    label = tr('Face {face} · {curve}').format(face=row.support, curve=label)
                locale = self.locale()
                length = locale.toString(row.length, 'f', 3)
                item = QtWidgets.QTreeWidgetItem([label, length])
                item.setData(0, QtCore.Qt.UserRole, row.key)
                item.setTextAlignment(1, QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
                item.setToolTip(0, tr('Native edge count: {count}').format(count=row.pieces))
                item.setToolTip(1, tr('{length} mm').format(length=length))
                self.rows.addTopLevelItem(item)
        self.clear.setEnabled(False)
        self.setVisible(bool(rows))

    def _selection_changed(self):
        items = self.rows.selectedItems()
        self.clear.setEnabled(bool(items))
        if self.session is not None:
            self.session.highlight_section(items[0].data(0, QtCore.Qt.UserRole) if items else None)
