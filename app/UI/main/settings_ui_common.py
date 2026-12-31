"""Local presentation shared by Preferences and Export."""
from PySide6 import QtGui, QtWidgets


_RU = {
    'Categories': 'Разделы',
    'Interface': 'Интерфейс',
    'Toolbar and commands': 'Лента и команды',
    'Mouse and touchpad': 'Мышь и тачпад',
    'Rendering': 'Отрисовка',
    'Display and selection': 'Отображение и выделение',
    'New projects': 'Новые проекты',
    'Sketch and selection': 'Эскиз и выделение',
    'Startup': 'Запуск',
    'Recovery files': 'Копии для восстановления',
    'Reset': 'Сбросить',
    'System': 'Системная',
    'Light': 'Светлая',
    'Dark': 'Тёмная',
    'High contrast': 'Высокая контрастность',
    'Off': 'Выкл.',
    'm': 'м', 'in': 'дюйм', 'ft': 'фут',
    'Automatically project reference face edges': 'Автоматически проецировать рёбра опорной грани',
    'Automatically project geometry on the active sketch plane':
        'Автоматически проецировать геометрию в плоскости эскиза',
    'Adds linked boundaries when starting a sketch on a supported planar solid face.':
        'При создании эскиза на плоской грани тела добавляет связанные проекции её границ.',
    'Projects visible curves and supported face boundaries in the sketch plane.':
        'Проецирует видимые кривые и границы поддерживаемых граней в плоскости эскиза.',
    'Choose Custom to change the middle mouse button.':
        'Чтобы изменить действие средней кнопки мыши, выберите «Свой режим».',
    'Choose recovery folder': 'Выберите папку для копий восстановления',
    'Choose an absolute path for the recovery folder.': 'Укажите полный путь к папке для копий восстановления.',
    'Choose a folder instead of a file.': 'Укажите путь к папке. Выбранный путь ведёт к файлу.',
    'Search commands or shortcuts': 'Поиск по команде или сочетанию клавиш',
    'No matching commands': 'Команды не найдены',
    'Press shortcut': 'Нажмите клавиши',
    'Unassigned': 'Не назначено',
    'Repeat last command ({key})': 'Повторять последнюю команду ({key})',
    'Space': 'Пробел',
    '{key} is assigned to both {first} and {second}.':
        'Сочетание {key} назначено двум командам — «{first}» и «{second}».',
    'Confirm drawing (Return)': 'Подтвердить построение (Return)',
    'Confirm drawing (Enter)': 'Подтвердить построение (Enter)',
    'Sketch: Normal / Construction': 'Эскиз: основная / вспомогательная геометрия',
    'Sketch: Copy geometry': 'Эскиз: копировать геометрию',
    'Sketch: Paste geometry': 'Эскиз: вставить геометрию',
    'Sketch: Project': 'Эскиз: проецировать',
    'Component: Copy': 'Компонент: копировать',
    'Component: Paste': 'Компонент: вставить',
    'Top view': 'Вид сверху', 'Bottom view': 'Вид снизу', 'Front view': 'Вид спереди',
    'Back view': 'Вид сзади', 'Right view': 'Вид справа', 'Left view': 'Вид слева',
    'Open Project': 'Открыть проект',
    'Save Project': 'Сохранить проект',
    'Save Project As': 'Сохранить проект как',
    'Close document tab': 'Закрыть вкладку документа',
    'Previous document': 'Предыдущий документ',
    'Next document': 'Следующий документ',
    'Toggle browser': 'Показать или скрыть дерево проекта',
    'Toggle Data Panel': 'Показать или скрыть панель данных',
    'Toggle ViewCube': 'Показать или скрыть куб навигации',
    'Toggle navigation': 'Показать или скрыть панель навигации',
    'Toggle Visibility': 'Переключить видимость',
    'Delete selected faces or sketch items': 'Удалить выбранные грани или элементы эскиза',
    'Full Screen': 'Полноэкранный режим',
    'Reset layout': 'Сбросить расположение панелей',
    'Redo (alternate)': 'Вернуть (дополнительное сочетание)',
    'Freeform Selection': 'Выделение лассо',
    'Paint Selection': 'Выделение кистью',
    'Window Selection': 'Выделение рамкой',
    '2-point rectangle': 'Прямоугольник по двум точкам',
    'Destination': 'Место сохранения',
    'F3Z · Prepare a Fusion cloud job…': 'F3Z · Задание для облака Fusion…',
    'Unknown export format.': 'Неизвестный формат экспорта.',
    'A folder already has this name. Choose another file name.':
        'Папка с таким именем уже существует. Выберите другое имя файла.',
}


def dialog_text(owner, text):
    language = getattr(owner, 'shell_language', None)
    if getattr(language, 'locale', None) == 'Russian' and text in _RU:
        return _RU[text]
    return getattr(language, 'text', str)(text)


def dialog_style(window):
    # Qt has no semantic confirmation colour. Follow the active CAD theme.
    from UI.main.theme import DARK, LIGHT
    colors = DARK if window.palette().color(QtGui.QPalette.Window).lightness() < 128 else LIGHT
    # A styled, top-level QDialog does not propagate the main window's
    # preference for scaled text to its inputs or embedded panels.
    font = window.font()
    size, unit = (font.pointSizeF(), 'pt') if font.pointSizeF() > 0 else (font.pixelSize(), 'px')
    return """
        QDialog#preferencesDialog QWidget, QDialog#exportDialog QWidget {font-size: %(size)s;}
        QDialog#preferencesDialog QLabel#preferenceTitle {font-size: %(title_size)s; font-weight: bold;}
        QFrame#settingsFooter {background: palette(alternate-base); border-top: 1px solid palette(mid);}
        QFrame#settingsFooter QPushButton {min-width: 74px; min-height: 23px; border-radius: 3px;}
        QFrame#settingsFooter QPushButton:focus {border: 1px solid palette(link);}
        QFrame#settingsFooter QPushButton[confirm="true"]:enabled {
            background: %(finish_background)s; color: %(finish_text)s;
            border: 1px solid %(finish_background)s; font-weight: 600;
        }
        QFrame#settingsFooter QPushButton[confirm="true"]:focus {border: 1px solid palette(text);}
        QFrame#settingsFooter QPushButton[confirm="true"]:hover:enabled {background: %(finish_hover)s;}
        QCheckBox::indicator:unchecked, QRadioButton::indicator:unchecked {
            background: palette(base); border: 1px solid palette(placeholder-text);
        }
        QRadioButton::indicator:unchecked {border-radius: 7px;}
        QCheckBox::indicator:unchecked:hover, QRadioButton::indicator:unchecked:hover {
            border-color: palette(link);
        }
        QLabel#settingsSection {font-weight: bold; padding-bottom: 4px; color: palette(link);
                                border: none; border-bottom: 1px solid palette(mid);}
        QLineEdit[invalid="true"], QKeySequenceEdit[invalid="true"] QLineEdit {
            border: 1px solid %(error)s;
        }
    """ % {'finish_hover': colors['finish_background'], **colors,
           'size': f'{size:g}{unit}', 'title_size': f'{size * 1.25:g}{unit}'}


def footer(buttons, confirm, message):
    panel = QtWidgets.QFrame()
    panel.setObjectName('settingsFooter')
    layout = QtWidgets.QVBoxLayout(panel)
    layout.setContentsMargins(16, 11, 16, 11)
    message.setProperty('role', 'error')
    message.setWordWrap(True)
    message.hide()
    layout.addWidget(message)
    confirm.setProperty('confirm', True)
    confirm.setDefault(True)
    layout.addWidget(buttons)
    return panel


def mark_invalid(field, invalid):
    if bool(field.property('invalid')) == invalid:
        return
    field.setProperty('invalid', invalid)
    target = field.findChild(QtWidgets.QLineEdit) if isinstance(field, QtWidgets.QKeySequenceEdit) else field
    target.style().unpolish(target)
    target.style().polish(target)
    target.update()
