"""Readable curve inspection columns and selection details in a narrow tool dock."""
from html import escape

from PySide6 import QtCore, QtWidgets


_DETAIL_ROLE = QtCore.Qt.UserRole + 1


class SectionReviewTable(QtWidgets.QTreeWidget):
    """The length column takes only its required space, even with an empty list."""

    def __init__(self, translate, *, projected=False):
        super().__init__()
        self.translate = translate
        self.setObjectName('sketchIntersectionCurves')
        self.setAccessibleName(translate('Projected curves' if projected else 'Intersection curves'))
        self.setHeaderLabels([translate('Curve'), translate('Length (mm)')])
        self.headerItem().setToolTip(1, translate('Length (mm)'))
        self.headerItem().setData(1, QtCore.Qt.AccessibleTextRole, translate('Length (mm)'))
        self.setRootIsDecorated(False)
        self.setItemsExpandable(False)
        self.setUniformRowHeights(True)
        self.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.setSizeAdjustPolicy(QtWidgets.QAbstractScrollArea.AdjustIgnored)
        header = self.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        header.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeToContents)
        self.setMinimumHeight(78)
        self.setMaximumHeight(160)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Preferred)

    def review_item(self, *, title, detail, length, key, tooltip_lines=()):
        """Display a short label without losing the full accessible path."""
        units = self.translate('{length} mm').format(length=length)
        item = QtWidgets.QTreeWidgetItem([title, length])
        item.setData(0, QtCore.Qt.UserRole, key)
        item.setData(0, _DETAIL_ROLE, detail)
        item.setData(0, QtCore.Qt.AccessibleTextRole, detail)
        item.setData(1, QtCore.Qt.AccessibleTextRole, units)
        item.setTextAlignment(1, QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        # Plain text even when a feature name contains angle brackets.
        lines = '<br>'.join(escape(line) for line in (detail, *tooltip_lines))
        item.setToolTip(0, f'<p>{lines}</p>')
        item.setToolTip(1, units)
        return item

    def selected_details(self):
        items = self.selectedItems()
        if not items:
            return None
        item = items[0]
        return item.data(0, _DETAIL_ROLE), item.data(1, QtCore.Qt.AccessibleTextRole)
