"""Presentation shared by the viewport's display and navigation menus."""

_RU = {
    'ViewCube commands': 'Команды куба навигации',
    'Home': 'Исходный вид',
    'Set Current View as Home': 'Сделать текущий вид исходным',
    'Reset Home View': 'Сбросить исходный вид',
    'Current camera saved as Home.': 'Текущий вид сохранён как исходный.',
    'Show origin axes': 'Показывать оси координат',
    'Orbit around selection': 'Вращать вокруг выделения',
    'Orbit center set. Hold Shift and drag with the middle button.':
        'Центр вращения задан. Удерживайте Shift и перемещайте мышь с нажатой средней кнопкой.',
    'Select a vertex or face to set the orbit center.': 'Выберите вершину или грань для центра вращения.',
    'Finish the active operation before switching projection.':
        'Завершите текущую операцию перед сменой проекции.',
    'Orthographic view': 'Ортографический вид',
    'Perspective view': 'Перспективный вид',
    'Applies to this view': 'Применяется к текущему виду',
    'Applies to all views': 'Применяется ко всем видам',
    'Applies to the active view: {view}': 'Применяется к активному виду «{view}»',
    'Model': 'Модель',
    'Show a display-only floor in the shaded Design viewport':
        'Показать плоскость земли под моделью в режиме с заливкой',
    'Cast a directional shadow from visible solid bodies onto the ground':
        'Показать тени видимых твёрдых тел на плоскости земли',
    'Show a neutral mirror of visible solid bodies in the ground':
        'Показать отражения видимых твёрдых тел в плоскости земли',
    'Show names of visible parametric construction planes': 'Показывать названия видимых вспомогательных плоскостей',
    'Smooth jagged edges and outlines.': 'Сглаживает края и контуры объектов.',
    'Blend intersecting transparent surfaces accurately. Uses more graphics resources.':
        'Точнее отображает пересечения прозрачных поверхностей. Повышает нагрузку на видеокарту.',
    'New Named View': 'Создать именованный вид',
    'Rename view': 'Переименовать вид',
    'View name': 'Имя вида',
    'Replace view': 'Заменить вид',
    'Replace {name}?': 'Заменить вид «{name}»?',
    'Delete Named View': 'Удалить именованный вид',
    'Delete {name}?': 'Удалить вид «{name}»?',
}


def navigation_text(owner, source):
    # ViewControls is built before ShellLanguage during application startup.
    language = getattr(owner, 'shell_language', None)
    if getattr(language, 'locale', None) == 'Russian' and source in _RU:
        return _RU[source]
    return getattr(language, 'text', str)(source)


def bind_navigation_text(owner, menu):
    """Translate local captions at popup time, before Qt sizes the menu."""
    labels = [(a, a.text()) for a in menu.actions() if a.text() in _RU]
    tips = [(a, a.toolTip()) for a in menu.actions() if a.toolTip() in _RU and a.toolTip() != a.text()]

    def translate():
        for action, source in labels:
            action.setText(navigation_text(owner, source))
        for action, source in tips:
            action.setToolTip(navigation_text(owner, source))

    menu.aboutToShow.connect(translate)


def show_current_icon(menu, actions):
    # Qt uses the same slot for the icon and the native check mark. Move
    # the current preview to the parent row, keeping the QAction icon intact.
    for action in actions:
        action.setIconVisibleInMenu(not action.isChecked())
        if action.isChecked() and menu.icon().cacheKey() != action.icon().cacheKey():
            menu.setIcon(action.icon())
