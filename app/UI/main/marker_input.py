"""Hand a stopped history preview over to the normal editing tools."""
from PySide6 import QtCore, QtGui, QtWidgets


class MarkerInput(QtCore.QObject):
    def __init__(self, owner):
        super().__init__(owner.plotter)
        self.owner = owner

    def eventFilter(self, watched, event):
        owner = self.owner
        if (owner.timeline_preview is None or owner.history_playback_timer.isActive()
                or owner.history_slider.isSliderDown() or owner.action_manager.operation_scene_click is not None
                or getattr(owner, '_history_move_open', False)):
            return False
        if event.type() == QtCore.QEvent.MouseButtonPress:
            if event.button() not in (QtCore.Qt.LeftButton, QtCore.Qt.RightButton):
                return False
        elif event.type() == QtCore.QEvent.ShortcutOverride:
            # Re-enable the actual shortcut before Qt resolves it. Never replay
            # key events or take keystrokes from a dialog or text editor.
            if event.key() in (QtCore.Qt.Key_Escape, QtCore.Qt.Key_unknown) or event.isAutoRepeat():
                return False
            sequence = QtGui.QKeySequence(event.keyCombination())
            if not any(s.parent() is watched and s.key() == sequence for s in owner.shortcuts
                       if isinstance(s, QtGui.QShortcut)):
                return False
        else:
            return False
        # The same click reaches the normal selection filter and VTK, now
        # picking the actual rolled-back shape instead of the preview mesh.
        return not owner.edit_at_history_marker()


def enable_marker_input(owner):
    if owner.timeline_preview is None:
        return
    owner.timeline_preview.editable = True
    owner.tool_tabs.setEnabled(True)
    if isinstance(getattr(owner, 'plotter', None), QtWidgets.QWidget):
        if not hasattr(owner, '_marker_input'):
            owner._marker_input = MarkerInput(owner)
        owner.plotter.installEventFilter(owner._marker_input)
