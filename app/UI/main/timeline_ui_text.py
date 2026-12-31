"""Timeline captions and hover text. Model names are always literal."""
from html import escape

from PySide6 import QtCore, QtGui, QtWidgets


_RU = {
    'Model timeline': 'История модели',
    'First timeline entry': 'В начало истории',
    'Previous timeline entry': 'Предыдущий шаг',
    'Next timeline entry': 'Следующий шаг',
    'Last timeline entry': 'В конец истории',
    'Play history preview': 'Воспроизвести историю',
    'Pause history preview': 'Приостановить просмотр истории',
    'Timeline settings': 'Настройки истории',
    'History playback speed': 'Скорость воспроизведения истории',
    'Drag to preview a timeline step.': 'Перетащите ползунок для просмотра шага истории.',
    'Show the selected timeline step. Esc returns to the current model.':
        'Показать выбранный шаг истории. Esc возвращает к текущей модели.',
    'Start of history': 'Начало истории',
    'History marker': 'Маркер истории',
    'Drag to a step, then select geometry or start a command to edit.':
        'Перетащите маркер к нужному шагу. Для правки выберите геометрию или запустите команду.',
    'After the history marker': 'После маркера истории',
    'Expand group': 'Развернуть группу',
    'Collapse group': 'Свернуть группу',
    'Some features are suppressed.': 'Часть операций подавлена.',
    'All features are suppressed.': 'Все операции подавлены.',
    'Double-click to edit Loft': 'Дважды щёлкните для изменения перехода по сечениям',
    'Double-click to edit Split Face': 'Дважды щёлкните для изменения разделения грани',
    'Double-click to edit Thread': 'Дважды щёлкните для изменения резьбы',
    'Double-click to inspect parameters': 'Дважды щёлкните для просмотра параметров',
    'Right-click for feature actions': 'Щёлкните правой кнопкой для выбора действия',
}
_EN = {translation: source for source, translation in _RU.items()}


def tooltip(title, *details):
    """Escape feature names and diagnostics before handing rich text to Qt."""
    lines = [f'<b>{escape(title)}</b>', *(escape(line) for line in details if line)]
    return '<br>'.join(lines).replace('\n', '<br>')


class TimelineLanguage(QtCore.QObject):
    """The main window installs its language controller after the timeline."""

    def __init__(self, view):
        super().__init__(view)
        self.shell = None

    def bind(self):
        from UI.main.shell_language import ShellLanguage

        if self.shell is not None:
            return
        self.shell = self.parent().window().findChild(ShellLanguage)
        if self.shell is not None:
            self.shell.changed.connect(self.refresh)
            self.refresh()

    def text(self, source):
        if self.shell is None:
            return source
        if self.shell.locale == 'Russian' and source in _RU:
            return _RU[source]
        return self.shell.text(source)

    def refresh(self):
        view = self.parent()
        strip = view.parentWidget()
        if strip is None or strip.objectName() != 'timelineBar':
            return
        view.setAccessibleName(self.text('Model timeline'))
        for control in (*strip.findChildren(QtWidgets.QWidget), *strip.findChildren(QtGui.QAction)):
            tip = _EN.get(control.toolTip(), control.toolTip())
            if tip not in _RU:
                continue
            if isinstance(control, QtWidgets.QToolButton) and tip in ('Play history preview', 'Pause history preview'):
                control.installEventFilter(self)
                control.setAccessibleName(self.text(tip.split()[0]))
            control.setToolTip(self.text(tip))
            if not isinstance(control, QtWidgets.QWidget):
                continue
            name = _EN.get(control.accessibleName(), control.accessibleName())
            if name in _RU:
                control.setAccessibleName(self.text(name))

    def eventFilter(self, watched, event):
        # Playback switches the button caption and tooltip while running.
        if event.type() == QtCore.QEvent.ToolTipChange:
            tip = watched.toolTip()
            if tip in ('Play history preview', 'Pause history preview') and self.text(tip) != tip:
                watched.setAccessibleName(self.text(tip.split()[0]))
                watched.setToolTip(self.text(tip))
        return False
