"""Inspect a linked drawing revision inside the existing source update panel."""

from PySide6 import QtCore, QtWidgets
from PySide6.QtSvgWidgets import QSvgWidget


_REVISION_KINDS = {
    'base': 'Base view', 'projected': 'Projected view', 'section': 'Section view',
    'detail': 'Detail view', 'dimension': 'Dimension', 'centers': 'Center marks',
    'table': 'Circular table', 'title': 'Title block', 'note': 'Note',
}


class DrawingRevisionReview(QtWidgets.QWidget):
    def __init__(self, sheets, translate=str):
        super().__init__()
        self.setObjectName('drawingSourceRevisionReview')
        self.sheets = tuple(sheets)
        self.translate = translate
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.sheet = QtWidgets.QComboBox()
        self.sheet.setObjectName('drawingRevisionSheet')
        self.sheet.setAccessibleName(translate('Linked drawing sheet'))
        for index, sheet in enumerate(self.sheets, 1):
            self.sheet.addItem(f'{index}. {sheet.caption}', sheet.identity)
        layout.addWidget(self.sheet)
        self.version = QtWidgets.QComboBox()
        self.version.setObjectName('drawingRevisionVersion')
        self.version.setAccessibleName(translate('Drawing preview revision'))
        self.version.addItem(translate('Pinned drawing'), 'previous')
        self.version.addItem(translate('Reviewed drawing'), 'candidate')
        layout.addWidget(self.version)

        self.paper = QSvgWidget()
        self.paper.setObjectName('drawingSourceRevisionPaper')
        self.paper.setMinimumSize(40, 145)
        self.paper.setMaximumHeight(205)
        self.paper.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        self.paper.setStyleSheet('background: #f5f4ef')
        self.paper.renderer().setAspectRatioMode(QtCore.Qt.KeepAspectRatio)
        layout.addWidget(self.paper)
        self.unavailable = QtWidgets.QLabel(translate('Exact vector preview is unavailable for this sheet revision.'))
        self.unavailable.setWordWrap(True)
        layout.addWidget(self.unavailable)

        self.rows = QtWidgets.QTreeWidget()
        self.rows.setObjectName('drawingRevisionRows')
        self.rows.setRootIsDecorated(False)
        self.rows.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.rows.setHeaderLabels([translate(title) for title in ('Drawing element', 'Vector comparison')])
        self.rows.header().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        self.rows.header().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeToContents)
        self.rows.setMinimumHeight(140)
        layout.addWidget(self.rows)
        summary = QtWidgets.QLabel(translate('Comparison uses exported drawing vectors, not solid volume.'))
        summary.setWordWrap(True)
        layout.addWidget(summary)
        self.sheet.currentIndexChanged.connect(self._update_sheet)
        self.version.currentIndexChanged.connect(self._update_preview)
        self._update_sheet()

    def _active(self):
        return self.sheets[self.sheet.currentIndex()]

    def _update_sheet(self, *_):
        sheet = self._active()
        self.rows.clear()
        labels = {None: 'Not compared', False: 'Unchanged', True: 'Changed'}
        for row in sheet.rows:
            category = self.translate(_REVISION_KINDS[row.kind])
            suffix = f' · {row.before} → {row.after}' if row.before != row.after else ''
            item = QtWidgets.QTreeWidgetItem([f'{category}: {row.caption}{suffix}',
                                            self.translate(labels[row.changed])])
            item.setData(0, QtCore.Qt.UserRole, row.key)
            item.setToolTip(0, item.text(0))
            self.rows.addTopLevelItem(item)
        self._update_preview()

    def _update_preview(self, *_):
        data = getattr(self._active(), self.version.currentData())
        self.paper.load(QtCore.QByteArray(data or b''))
        self.paper.renderer().setAspectRatioMode(QtCore.Qt.KeepAspectRatio)
        valid = data is not None and self.paper.renderer().isValid()
        self.paper.setVisible(valid)
        self.unavailable.setVisible(not valid)
