"""Use the dialog action's role, independently of its Enter-key default."""
from PySide6 import QtCore, QtWidgets


def _role(button):
    box = button.parentWidget()
    roles = QtWidgets.QDialogButtonBox
    if isinstance(box, roles):
        role = box.buttonRole(button)
        if role == roles.DestructiveRole or button.property('destructiveAction'):
            return 'delete'
        if role in (roles.AcceptRole, roles.ApplyRole, roles.YesRole) or button.property('confirm'):
            return 'accept'
        return 'action'
    if isinstance(box, QtWidgets.QProgressDialog):
        return 'action'
    return button.property('dialogAction')


def _style(colors, role):
    normal, hover, pressed = {
        'accept': (colors['finish_background'], colors['finish_hover'], '#094632'),
        'action': (colors['selection'], '#085088', '#073e69'),
        'delete': ('#aa3835', '#932e2b', '#752622'),
    }[role]
    return f"""
        QPushButton:enabled {{
            background: {normal}; color: #ffffff; border: 1px solid {normal}; border-radius: 3px;
        }}
        QPushButton:enabled:hover {{ background: {hover}; border-color: {hover}; }}
        QPushButton:enabled:pressed, QPushButton:enabled:checked {{ background: {pressed}; }}
        QPushButton:enabled:focus {{ border-color: #ffffff; }}
        QPushButton:disabled {{
            background: {colors['well']}; color: {colors['muted']}; border: 1px solid {colors['border']};
            border-radius: 3px;
        }}
    """


class DialogActions(QtCore.QObject):
    """Include standalone dialogs, reparented footers and actions added after Show."""

    def update_button(self, button):
        role = _role(button)
        style = self.styles.get(role)
        if style and button.styleSheet() != style:
            button.setStyleSheet(style)

    def eventFilter(self, watched, event):
        if event.type() == QtCore.QEvent.Show and isinstance(watched, QtWidgets.QPushButton):
            self.update_button(watched)
        return False

    @classmethod
    def install(cls, colors):
        app = QtWidgets.QApplication.instance()
        actions = getattr(app, '_cad_dialog_actions', None)
        if actions is None:
            actions = app._cad_dialog_actions = cls(app)
            app.installEventFilter(actions)
        actions.styles = {role: _style(colors, role) for role in ('accept', 'action', 'delete')}
        for widget in app.allWidgets():
            if isinstance(widget, QtWidgets.QPushButton) and widget.isVisible():
                actions.update_button(widget)
