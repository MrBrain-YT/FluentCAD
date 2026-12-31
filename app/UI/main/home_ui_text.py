"""Home and document strip vocabulary outside the shared shell catalogue."""

_RU = {
    'Home': 'Главная',
    'Start working': 'Начало работы',
    'Close Home': 'Закрыть главную',
    'New Design': 'Новый проект',
    'Recent projects': 'Недавние проекты',
    'Search': 'Поиск',
    'Filter by name or folder': 'Поиск по имени или папке',
    'Recovery snapshots are available.': 'Есть копии для восстановления.',
    'Open a project to see it here.': 'Откройте проект, и он появится здесь.',
    'Recent projects are hidden in offline mode.': 'В офлайн-режиме недавние проекты скрыты.',
    'Close design tab': 'Закрыть вкладку проекта',
    'Close Tab': 'Закрыть вкладку',
    'Close Project': 'Закрыть проект',
    'Save changes to {project}?': 'Сохранить изменения в проекте «{project}»?',
    'Close Other Tabs': 'Закрыть остальные вкладки',
    'Close Tabs to the Right': 'Закрыть вкладки справа',
    'Move Tab Left': 'Переместить вкладку влево',
    'Move Tab Right': 'Переместить вкладку вправо',
    'Recover Project': 'Восстановить проект',
    'Saved recovery snapshot': 'Копия для восстановления',
    'Open Project': 'Открыть проект',
    'Opened {name}': 'Открыт проект «{name}»',
    'Unfinished sketch recovered.': 'Незавершённый эскиз восстановлен.',
    'Finish or cancel the open operation before opening Home.':
        'Завершите или отмените операцию перед переходом на главную.',
    'Finish or cancel the open operation to switch documents.':
        'Завершите или отмените операцию для переключения между документами.',
    'Finish or cancel the open operation first.': 'Сначала завершите или отмените операцию.',
}


def home_translator(owner):
    language = getattr(owner, 'shell_language', None)
    translate = getattr(language, 'text', str)

    def text(message):
        if getattr(language, 'locale', '') == 'Russian' and message in _RU:
            return _RU[message]
        return translate(message)

    return text
