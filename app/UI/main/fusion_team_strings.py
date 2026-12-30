"""Additional Fusion Team strings, using the current shell language."""

_RU = {
    'Project details': 'Сведения о проекте',
    'Project ID': 'ID проекта',
    'Team ID': 'ID команды',
    'Root folder ID': 'ID корневой папки',
    'Project type': 'Тип проекта',
    'Extension type': 'Тип расширения',
    'Project scopes': 'Области проекта',
    'Project URL': 'Адрес проекта',
    'View selection on the web': 'Открыть выбранное в браузере',
    'Both copies changed': 'Обе копии изменены',
    'Saved on disk': 'Сохранено на диске',
    'Last synchronization': 'Последняя синхронизация',
    '{size} bytes': '{size} байт',
    'Choose how to resolve the conflict.': 'Выберите способ разрешения конфликта.',
    'Download a separate copy': 'Скачать отдельную копию',
    'Choose a new path. Both originals and the current link stay unchanged.':
        'Укажите новый путь. Обе исходные копии и текущая привязка сохранятся.',
    'Use the Fusion Team version': 'Принять версию из Fusion Team',
    'Save a backup next to the local file, then replace the local file.':
        'Сохранить резервную копию рядом с локальным файлом, затем заменить локальный файл.',
    'Publish the saved local file': 'Опубликовать сохранённый локальный файл',
    'Back up the cloud file next to the local file, then publish a new version.':
        'Сохранить облачную копию рядом с локальным файлом, затем опубликовать новую версию.',
    'Could not verify the backup. Synchronization stopped.':
        'Не удалось проверить резервную копию. Синхронизация остановлена.',
    'The synchronization record changed. Review the file again.':
        'Привязка файла изменилась. Проверьте файл ещё раз.',
    'Could not save the synchronization record.':
        'Не удалось сохранить сведения о синхронизации.',
}


def translator(language):
    translate = getattr(language, 'text', str)

    def text(message):
        if getattr(language, 'locale', '') == 'Russian' and message in _RU:
            return _RU[message]
        return translate(message)

    return text
