"""Small inspection list for the spatial section preview, docked below ViewCube."""

from PySide6 import QtCore, QtWidgets

from UI.model.sketch_surface_projection_session import ordered_opening_roles


_SIDE_LABELS = {
    'start': 'Start side boundary', 'end': 'End side boundary',
}
_END_LABELS = {
    'bottom': 'Lower boundary', 'top': 'Upper boundary',
}
_TYPE_LABELS = {
    'LINE': 'Line', 'CIRCLE': 'Circular arc', 'ELLIPSE': 'Ellipse', 'BEZIER': 'Bézier curve', 'BSPLINE': 'Spline',
}


def _piece_label(translate, index, piece, openings):
    if piece.role in openings:
        where = translate('Circular opening {index}').format(index=openings[piece.role])
    elif piece.role == 'outer':
        where = translate('Outer circular boundary')
    elif piece.role == 'polygon':
        where = translate('Straight boundary')
    elif piece.role == 'projected':
        where = translate('Projected source curve')
    else:
        side, _, end = piece.role.partition('-')
        restrictions = [translate(label) for label in (_SIDE_LABELS.get(side), _END_LABELS.get(end)) if label]
        where = ' / '.join(restrictions) if restrictions else translate('Face interior')
    native = translate(_TYPE_LABELS.get(piece.native_type, piece.native_type))
    return translate('Piece {index}: {type} · {where}').format(index=index, type=native, where=where)


def _reviewed_openings(rows):
    # The same arc can read as two pieces at an authored seam; identifiers
    # are face-local, so equivalent stations on different supports differ.
    keys = {(row.support, piece.role) for row in rows for piece in row.details
            if piece.role.startswith('opening:')}
    return len(keys)


def _has_circular_boundary(row):
    return any(piece.role == 'outer' or piece.role.startswith('opening:') for piece in row.details)


class SketchIntersectionReview(QtWidgets.QWidget):
    """Selecting a row only highlights the existing preview; it never edits a sketch."""

    def __init__(self, translate, parent=None, *, projected=False):
        super().__init__(parent)
        self.translate = translate
        self.setObjectName('sketchIntersectionReview')
        self.rows = QtWidgets.QTreeWidget()
        self.rows.setObjectName('sketchIntersectionCurves')
        self.rows.setAccessibleName(translate('Projected curves' if projected else 'Intersection curves'))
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

        self.base_note = translate('Choose a row to highlight a curve. Apply keeps every listed curve.')
        self.details_note = translate('Expand a path to highlight individual pieces. Apply keeps the whole path.')
        self.circle_note = translate('Circular openings used: {count}. Select a piece to highlight its edge.')
        self.outer_note = translate('Outer circular boundary used. Select a piece to highlight its edge.')
        self.note = QtWidgets.QLabel(self.base_note)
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
        expansion = {item.data(0, QtCore.Qt.UserRole): item.isExpanded()
                     for i in range(self.rows.topLevelItemCount())
                     if (item := self.rows.topLevelItem(i)) is not None}
        self._data = rows
        details_visible = any(row.details for row in rows)
        with QtCore.QSignalBlocker(self.rows):
            self.rows.setRootIsDecorated(details_visible)
            self.rows.setItemsExpandable(details_visible)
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
                opening_roles = ordered_opening_roles(piece.role for piece in row.details)
                openings = {role: i for i, role in enumerate(opening_roles, 1)}
                for i, piece in enumerate(row.details, 1):
                    text = _piece_label(tr, i, piece, openings)
                    child = QtWidgets.QTreeWidgetItem([text, locale.toString(piece.length, 'f', 3)])
                    child.setData(0, QtCore.Qt.UserRole, piece.key)
                    child.setTextAlignment(1, QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
                    child.setToolTip(0, text)
                    item.addChild(child)
                if row.details and expansion.get(row.key, len(rows) == 1 and _has_circular_boundary(row)):
                    item.setExpanded(True)
        count = _reviewed_openings(rows)
        if count:
            self.note.setText(self.circle_note.format(count=count))
        elif any(_has_circular_boundary(row) for row in rows):
            self.note.setText(self.outer_note)
        else:
            self.note.setText(self.details_note if details_visible else self.base_note)
        self.clear.setEnabled(False)
        self.setVisible(bool(rows))

    def _selection_changed(self):
        items = self.rows.selectedItems()
        self.clear.setEnabled(bool(items))
        if self.session is not None:
            self.session.highlight_section(items[0].data(0, QtCore.Qt.UserRole) if items else None)
