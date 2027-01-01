"""Compact information about the current viewport selection."""
import math

from PySide6 import QtCore, QtWidgets

from UI.main.workspace_controls import ViewportNavigation, chrome_button
from UI.model.document_units import LENGTH_UNITS


class SelectionSummary(QtWidgets.QFrame):
    def __init__(self, parent, manager, filters):
        super().__init__(parent)
        self.manager = manager
        self.decimals = 3
        self.setObjectName('selectionSummary')
        self.setAccessibleName('Scene selection')
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(6, 2, 4, 2)
        self.label = QtWidgets.QLabel()
        layout.addWidget(self.label)
        layout.addWidget(chrome_button('selection_filters', 'Selection filters', filters))
        layout.addWidget(chrome_button('clear_selection', 'Clear selection', self.clear_selection))
        parent.installEventFilter(self)
        self.hide()

    def eventFilter(self, watched, event):
        if watched is self.parentWidget() and event.type() in (QtCore.QEvent.Resize, QtCore.QEvent.Show):
            self.reposition()
        return super().eventFilter(watched, event)

    def reposition(self):
        self.adjustSize()
        viewport = self.parentWidget()
        margin = 12
        x = viewport.width() - self.width() - margin
        y = viewport.height() - self.height() - margin
        # On narrow canvases keep the centered navigation controls accessible.
        bar = viewport.findChild(ViewportNavigation, 'viewportNavigation', QtCore.Qt.FindDirectChildrenOnly)
        if bar is not None and not bar.isHidden() and x < (viewport.width() + bar.width()) // 2 + 6:
            y -= bar.height()
        self.move(max(0, x), max(0, y))

    def clear_selection(self):
        if self.manager.sketch_editing and self.manager.history_edit_id is not None:
            self.manager.set_history_selection([])
        else:
            self.manager.clear_scene_selection()

    def refresh(self):
        manager = self.manager
        if manager.interaction_locked:
            self.hide()
            return
        units = manager.document_units
        scale = LENGTH_UNITS[units]
        if manager.sketch_editing:
            groups = [(kind, sum(1 for item in manager.history_selection_items if item[0] == kind))
                      for kind in ('point', 'entity', 'link', 'constraint')]
            measurement = ''
        else:
            groups = [('face', len(manager.selected_face_ids)), ('edge', len(manager.selected_edge_indices)),
                      ('vertex', len(manager.selected_vertices)), ('profile', len(manager.selected_profile_indices)),
                      ('object', len(manager.selected_scene_actors))]
            measurement = self.measurement(units, scale)
        labels = [f'{count} {kind if count == 1 else "vertices" if kind == "vertex" else "entities" if kind == "entity" else kind + "s"}'
                  for kind, count in groups if count]
        if not labels:
            outlines = len(manager.project_selection.outlines)
            if outlines:
                labels.append(f'{outlines} selected')
        self.setVisible(bool(labels))
        if labels:
            self.label.setText('  ·  '.join([*labels, *([measurement] if measurement else [])]))
            self.reposition()
            self.raise_()

    def measurement(self, units, scale):
        manager = self.manager
        if len(manager.selected_vertices) == 2:
            distance = math.dist(*manager.selected_vertices)
            return f'{distance / scale:.{self.decimals}f} {units}'
        if manager.current_part is None:
            return ''
        if len(manager.selected_face_ids) == 1:
            face = manager.current_part.faces()[next(iter(manager.selected_face_ids))]
            return f'{face.area / scale**2:.{self.decimals}f} {units}²'
        if len(manager.selected_edge_indices) == 1:
            edge = manager.current_part.edges()[next(iter(manager.selected_edge_indices))]
            return f'{edge.length / scale:.{self.decimals}f} {units}'
        return ''


class WorkGeometryFilterCheckBox(QtWidgets.QCheckBox):
    """Show migrated partial settings without adding a third user choice."""

    def nextCheckState(self):
        if self.checkState() == QtCore.Qt.PartiallyChecked:
            self.setTristate(False)
            self.setChecked(True)
        else:
            super().nextCheckState()
