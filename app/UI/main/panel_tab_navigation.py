"""Keyboard traversal within an operation panel and its reparented footer.

Qt's window focus chain also contains the Browser and ribbon. A hosted
operation is not a native modal dialog, and button reparenting can move its
OK/Cancel controls out of that chain. Resolve the visible layout order on
each Tab so conditional fields and nested hosted dialogs are handled without
rebuilding the model or sending keyboard events to unrelated widgets.
"""
from PySide6 import QtCore,QtWidgets
from shiboken6 import isValid


_ATOMIC=(
    QtWidgets.QAbstractSpinBox,QtWidgets.QComboBox,QtWidgets.QLineEdit,
    QtWidgets.QAbstractButton,QtWidgets.QAbstractItemView,QtWidgets.QTextEdit,
    QtWidgets.QPlainTextEdit,QtWidgets.QAbstractSlider,
)


def _contains(parent,widget):
    return parent is not None and widget is not None and (widget is parent or parent.isAncestorOf(widget))


def _layout_items(layout):
    if isinstance(layout,QtWidgets.QGridLayout):
        positions=[(layout.getItemPosition(i)[:2],layout.itemAt(i)) for i in range(layout.count())]
        return [item for _,item in sorted(positions,key=lambda row:row[0])]
    if isinstance(layout,QtWidgets.QFormLayout):
        return [layout.itemAt(row,role) for row in range(layout.rowCount())
                for role in (QtWidgets.QFormLayout.LabelRole,QtWidgets.QFormLayout.FieldRole,QtWidgets.QFormLayout.SpanningRole)]
    return [layout.itemAt(i) for i in range(layout.count())]


def panel_focus_fields(dialog,footer=None):
    """Actual current controls in visual form order, with child proxies collapsed."""
    output=[]
    visited=set()
    def eligible(widget):
        return bool(widget.focusPolicy()&QtCore.Qt.TabFocus) and widget.isEnabled() and widget.isVisible()
    def add(widget):
        if eligible(widget) and widget not in output:
            output.append(widget)
    def walk_layout(layout):
        for item in _layout_items(layout):
            if item is None:
                continue
            if (widget:=item.widget()) is not None:
                walk(widget)
            elif (nested:=item.layout()) is not None:
                walk_layout(nested)
    def walk(widget):
        if widget in visited or not widget.isVisible() or not widget.isEnabled():
            return
        visited.add(widget)
        if isinstance(widget,_ATOMIC):
            add(widget)
            return
        if isinstance(widget,QtWidgets.QTabWidget):
            add(widget.tabBar())
            if widget.currentWidget() is not None:
                walk(widget.currentWidget())
            return
        if isinstance(widget,QtWidgets.QStackedWidget):
            if widget.currentWidget() is not None:
                walk(widget.currentWidget())
            return
        if isinstance(widget,QtWidgets.QScrollArea):
            if widget.widget() is not None:
                walk(widget.widget())
            return
        if isinstance(widget,QtWidgets.QGroupBox) and widget.isCheckable():
            add(widget)
        layout=widget.layout()
        if layout is not None:
            walk_layout(layout)
        else:
            for child in widget.findChildren(QtWidgets.QWidget,options=QtCore.Qt.FindDirectChildrenOnly):
                walk(child)
            if not isinstance(widget,(QtWidgets.QDialog,QtWidgets.QFrame,QtWidgets.QLabel)):
                add(widget)
    walk(dialog)
    if footer is not None:
        walk(footer)
    return tuple(output)


class PanelTabNavigation(QtCore.QObject):
    def __init__(self,parent):
        super().__init__(parent)
        self.dialog=None
        self.footer=None
        self.scroll=None
        self.app=None

    def start(self,dialog,footer=None,scroll=None):
        self.stop()
        self.dialog,self.footer,self.scroll=dialog,footer,scroll
        self.app=QtWidgets.QApplication.instance()
        if self.app is not None:
            self.app.installEventFilter(self)

    def stop(self):
        if self.app is not None and isValid(self.app):
            self.app.removeEventFilter(self)
        self.dialog=self.footer=self.scroll=self.app=None

    def eventFilter(self,watched,event):
        if (event.type()!=QtCore.QEvent.KeyPress
                or event.key() not in (QtCore.Qt.Key_Tab,QtCore.Qt.Key_Backtab)
                or event.modifiers()&~QtCore.Qt.ShiftModifier
                or self.dialog is None or not isValid(self.dialog)
                or QtWidgets.QApplication.activePopupWidget() is not None):
            return False
        title = getattr(self.parent(), 'title', None)
        collapsed = title is not None and title.isVisible() and not title.isChecked()
        if not collapsed and not self.dialog.isVisible():
            return False
        focus=QtWidgets.QApplication.focusWidget()
        if not (_contains(self.dialog,focus) or _contains(self.footer,focus) or focus is title):
            return False
        if isinstance(focus,(QtWidgets.QTextEdit,QtWidgets.QPlainTextEdit)) and not focus.tabChangesFocus():
            return False  # preserve literal tab input in multiline text editors
        # A collapsed card still owns its disclosure and pinned actions.
        fields = panel_focus_fields(title if collapsed else self.dialog, self.footer)
        if not fields:
            return False
        current=next((i for i,widget in enumerate(fields) if _contains(widget,focus)),None)
        backward=event.key()==QtCore.Qt.Key_Backtab or bool(event.modifiers()&QtCore.Qt.ShiftModifier)
        if current is None and focus is title:
            current = 0 if backward else -1
        if current is None:
            # Unknown custom focus widget: let Qt handle its own editing.
            return False
        target=fields[(current+(-1 if backward else 1))%len(fields)]
        target.setFocus(QtCore.Qt.BacktabFocusReason if backward else QtCore.Qt.TabFocusReason)
        # Reveal inner editors first, then the part of the outer form that
        # contains the newly focused control. Leave the fixed actions in place.
        ancestor = target.parentWidget()
        while ancestor is not None and ancestor is not self.parent():
            if isinstance(ancestor, QtWidgets.QScrollArea):
                ancestor.ensureWidgetVisible(target, 8, 8)
            ancestor = ancestor.parentWidget()
        return True
