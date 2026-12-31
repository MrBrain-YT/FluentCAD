"""Handle an unclaimed Delete when the ribbon still has keyboard focus."""
from PySide6 import QtCore, QtGui, QtWidgets


class CanvasDelete(QtCore.QObject):
    """Keep the viewport shortcut local to support custom bindings and editors.

    The window receives a KeyPress only if neither Qt shortcuts nor the
    focused control handled it. A face selection can outlive a toolbar click.
    """

    def __init__(self, owner, shortcut):
        window = getattr(owner, 'window', None) or owner.plotter.window()
        super().__init__(window)
        self.owner = owner
        self.shortcut = shortcut
        window.installEventFilter(self)

    def eventFilter(self, watched, event):
        if (event.type() != QtCore.QEvent.KeyPress or event.key() != QtCore.Qt.Key_Delete
                or event.isAutoRepeat() or event.modifiers() & ~QtCore.Qt.KeypadModifier):
            return False
        owner = self.owner
        app = QtWidgets.QApplication
        if (not self.shortcut.isEnabled() or self.shortcut.key() != QtGui.QKeySequence(QtCore.Qt.Key_Delete)
                or app.activeWindow() is not watched or app.activePopupWidget() or app.activeModalWidget()
                or not owner.plotter.isVisibleTo(watched) or not owner.plotter.isEnabled()):
            return False
        focus = app.focusWidget()
        if focus not in (None, watched, owner.plotter):
            if not isinstance(focus, (QtWidgets.QToolButton, QtWidgets.QTabBar)):
                return False
            # A tool button inside a browser/field belongs to that editor.
            parent = focus.parentWidget()
            while parent is not None and parent is not watched:
                if isinstance(parent, (QtWidgets.QAbstractItemView, QtWidgets.QAbstractSpinBox,
                                       QtWidgets.QLineEdit, QtWidgets.QComboBox, QtWidgets.QDialog)):
                    return False
                parent = parent.parentWidget()
            if parent is None:
                return False
        manager = owner.action_manager
        if (manager.interaction_locked or getattr(owner, 'active_operation_dialog', None)
                or getattr(getattr(owner, 'panel_inputs', None), 'active_dialog', None)):
            return False
        if manager.sketch_editing:
            if not any(kind == 'constraint' for kind, _ in manager.history_selection_items):
                return False
        elif manager.pending_sketch or not manager.selected_face_ids:
            return False
        event.accept()
        owner.delete_canvas_selection()
        return True
