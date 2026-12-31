"""Browser-only translations. Document and feature names remain literal."""


_RU = {
    'Expand All': 'Развернуть всё',
    'Collapse All': 'Свернуть всё',
    'No matches': 'Ничего не найдено',
    'Clear search': 'Очистить поиск',
    'Design type: {type}': 'Тип: {type}',
    'Toggle projection': 'Сменить проекцию',
    'Named parameters…': 'Именованные параметры…',
    'Bottom': 'Снизу',
    'Back': 'Сзади',
    'Left': 'Слева',
    'Sketch {index}': 'Эскиз {index}',
    'Offset plane {index}': 'Смещённая плоскость {index}',
    '{name} · Pinned': '{name} · Закреплён',
    '{count} face groups': 'Групп граней: {count}',
    'Show': 'Показать',
    'Hide': 'Скрыть',
    'Isolate': 'Изолировать',
    'Visibility is unavailable during this operation.': 'Во время этой операции видимость изменить нельзя.',
    'Appearance {color}': 'Оформление {color}',
    '{value}% opacity': 'Непрозрачность {value}%',
    'Edit…': 'Изменить…',
    'Rename…': 'Переименовать…',
    'Default': 'По умолчанию',
    'Save As DXF…': 'Сохранить как DXF…',
    'Select Set': 'Выделить набор',
    'Update with Current Selection': 'Обновить по текущему выделению',
    'Find in Timeline': 'Найти в истории',
    'New Section Analysis…': 'Новый анализ сечения…',
    'Fix': 'Фиксация',
    'Symmetry': 'Симметрия',
    'Fully constrained': 'Полностью определён',
    'Edit Form Plane…': 'Изменить плоскость формы…',
    'Edit Form Bridge…': 'Изменить переход формы…',
    'Edit Bézier Surface…': 'Изменить поверхность Безье…',
    'Edit Rail Patch…': 'Изменить заплатку по направляющей…',
    'Rename Mesh…': 'Переименовать сетку…',
    'Remove Mesh…': 'Убрать сетку…',
    'Edit Joint Origin Frame…': 'Изменить систему координат соединения…',
    'Reorient X from Edge…': 'Направить ось X вдоль ребра…',
    'Create Construction Plane…': 'Создать вспомогательную плоскость…',
    'Between two opposing planar faces': 'Между двумя противоположными плоскими гранями',
    'Intersection of two straight edges': 'Пересечение двух прямолинейных рёбер',
    'Circular edge center': 'Центр круглого ребра',
    'Root XYZ orientation': 'Ориентация XYZ корневого компонента',
    'Planar face centroid': 'Центр тяжести плоской грани',
    'X is based on a projected straight edge': 'Ось X задана проекцией прямолинейного ребра',
    'X follows the owning body': 'Ось X следует за телом',
    'Joint origin is suppressed or no longer attached to its original body and occurrence.':
        'Начало соединения подавлено или потеряло связь с исходным телом и вхождением.',
    'Component selection': 'Выбор в сборке',
    'Component placement': 'Положение компонента',
    'Copy and pattern': 'Копирование и массив',
    'Appearance and material': 'Оформление и материал',
    'External reference': 'Внешняя ссылка',
    'Assembly references': 'Ссылки в сборке',
    'Component ownership': 'Принадлежность компоненту',
    'Derived geometry': 'Производная геометрия',
    'Surface boundaries': 'Границы поверхности',
    'Patch and stitch': 'Заплатки и сшивка',
    'Offset and extend': 'Смещение и удлинение',
}


def browser_translator(translate):
    language = getattr(translate, '__self__', None)
    if getattr(language, 'locale', None) != 'Russian':
        return translate

    def text(message):
        return _RU[message] if message in _RU else translate(message)

    return text
