"""Choose faces on several timeline features without replacing earlier picks."""
from PySide6 import QtCore, QtWidgets


class SketchProjectionTargets(QtWidgets.QWidget):
    def __init__(self, catalog, initial, translate=str, focus_scene=None):
        super().__init__()
        self.translate, self.focus_scene = translate, focus_scene
        self.catalog = dict(catalog)
        self.session = None
        tr = translate
        self.setObjectName('sketchProjectionTargetFeatures')
        self.active = QtWidgets.QComboBox()
        self.active.setAccessibleName(tr('Feature for face picking'))
        for i, (identifier, name) in enumerate(self.catalog.items(), 1):
            self.active.addItem(f'{i}. {name}', identifier)
        self.active.setCurrentIndex(self.active.findData(initial))
        self.faces = QtWidgets.QTreeWidget()
        self.faces.setHeaderLabels([tr('Target feature'), tr('Face')])
        self.faces.setAccessibleName(tr('Selected target faces'))
        self.faces.setRootIsDecorated(False)
        self.faces.setUniformRowHeights(True)
        self.faces.setMinimumHeight(56)
        self.faces.setMaximumHeight(113)
        self.faces.header().setStretchLastSection(False)
        self.faces.header().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        self.faces.header().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeToContents)
        self.outlines = QtWidgets.QCheckBox(tr('Show Target Face Outlines'))
        self.outlines.setChecked(True)
        self.outlines.setToolTip(tr('Show the boundaries of selected faces even when choosing another target feature.'))
        self.outlines.toggled.connect(self._outlines)
        self.remove = QtWidgets.QPushButton(tr('Remove Selected Face'))
        self.clear = QtWidgets.QPushButton(tr('Clear Target Faces'))
        self.remove.clicked.connect(self._remove_current)
        self.clear.clicked.connect(self._clear_all)
        buttons = QtWidgets.QHBoxLayout()
        buttons.addWidget(self.remove)
        buttons.addWidget(self.clear)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(QtWidgets.QLabel(tr('Feature for face picking')))
        layout.addWidget(self.active)
        layout.addWidget(self.outlines)
        layout.addWidget(self.faces)
        layout.addLayout(buttons)
        self.active.currentIndexChanged.connect(self._switch_feature)
        self.faces.currentItemChanged.connect(self._face_changed)
        self._set_buttons()
        self.hide()

    def attach(self, session):
        self.session = session
        session.set_target_review_callback(self.set_faces)

    def _switch_feature(self, *_):
        if self.session is None:
            return
        if self.session.set_target_feature(self.active.currentData()):
            if self.focus_scene is not None:
                self.focus_scene()
        else:
            with QtCore.QSignalBlocker(self.active):
                self.active.setCurrentIndex(self.active.findData(self.session.target_id))

    def _selected(self):
        row = self.faces.currentItem()
        if row is None:
            return None
        return tuple(row.data(0, QtCore.Qt.UserRole))

    def _face_changed(self, *_):
        if self.session is not None:
            self.session.focus_target_face(self._selected())
        self._set_buttons()

    def _outlines(self, enabled):
        if self.session is not None:
            self.session.set_target_outlines(enabled)

    def _set_buttons(self, *_):
        self.remove.setEnabled(self._selected() is not None)
        self.clear.setEnabled(self.faces.topLevelItemCount() > 0)

    def _remove_current(self):
        if self.session is not None and (choice := self._selected()) is not None:
            self.session.remove_target_face(choice)

    def _clear_all(self):
        if self.session is not None:
            self.session.clear_target_faces()

    def set_faces(self, choices):
        selected = self._selected()
        with QtCore.QSignalBlocker(self.faces):
            self.faces.clear()
            for identifier, face in choices:
                row = QtWidgets.QTreeWidgetItem([self.catalog[identifier], str(face + 1)])
                row.setData(0, QtCore.Qt.UserRole, (identifier, face))
                self.faces.addTopLevelItem(row)
                if (identifier, face) == selected:
                    self.faces.setCurrentItem(row)
        self._set_buttons()
