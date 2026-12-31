"""Local menu captions and bilingual lookup without changing global actions."""
from functools import lru_cache
import re

_LOCAL_RU = {
    'Form Shortcuts': 'Команды формы',
    'Pinned': 'Закреплённые',
    'Recent': 'Недавние',
    'Pin': 'Закрепить',
    'Unpin': 'Открепить',
    'Close': 'Закрыть',
    'Search in English or Russian': 'Поиск на русском и английском',
    'Viewport marking menu': 'Радиальное меню',
    'Additional viewport commands': 'Дополнительные команды',
    'Dismiss marking menu': 'Закрыть радиальное меню',
    'Back to primary commands': 'К основным командам',
    'Sketch commands': 'Команды эскиза',
    'Repeat {command}': 'Повторить «{command}»',
    'Shortcuts…': 'Поиск команд…',
    'Set Orbit Center': 'Задать центр вращения',
    'Reset Orbit Center': 'Сбросить центр вращения',
    'Find in Timeline': 'Найти на шкале времени',
    'Zoom to body': 'Приблизить тело',
    'Sketch profile {index}': 'Профиль эскиза {index}',
    'Face {index}': 'Грань {index}',
    'Edge {index}': 'Ребро {index}',
    'Look at face': 'Взгляд на грань',
    'Extrude selected face': 'Выдавить выбранную грань',
    'Fillet face edges': 'Скруглить рёбра грани',
    'Chamfer face edges': 'Снять фаску на рёбрах грани',
    'Fillet selected edges': 'Скруглить выбранные рёбра',
    'Chamfer selected edges': 'Снять фаску на выбранных рёбрах',
    'Measure selected edges': 'Измерить выбранные рёбра',
    'Measure selected face or profile': 'Измерить выбранную грань или профиль',
    'Measure model': 'Измерить модель',
    'Copy sketch geometry': 'Копировать геометрию эскиза',
    'Paste sketch geometry here': 'Вставить геометрию эскиза сюда',
    'Edit Rectangular Pattern…': 'Изменить прямоугольный массив…',
    'Break offset link': 'Разорвать связь смещения',
    'Edit dimension': 'Изменить размер',
    'Name reference parameter': 'Назвать справочный параметр',
    'Delete selected constraints': 'Удалить выбранные зависимости',
    'Manage Lost Projections…': 'Управление потерянными проекциями…',
    'Activate Tangent Handle': 'Включить маркер касательной',
    'Edit Tangent Handle': 'Изменить маркер касательной',
    'Set Tangent Direction and Length…': 'Задать направление и длину касательной…',
    'Fix point': 'Зафиксировать точку',
    'Unfix point': 'Снять фиксацию точки',
    'Set point coordinates': 'Задать координаты точки',
    'Toggle construction geometry': 'Переключить вспомогательную геометрию',
    'Length dimension': 'Размер длины',
    'Radius dimension': 'Размер радиуса',
    'Diameter dimension': 'Размер диаметра',
    'NURBS weights and knots': 'Веса и узлы NURBS',
    'Insert Spline Fit Point': 'Вставить точку сплайна',
    'Tangent to curve': 'Касание с кривой',
    'Curvature to curve': 'Сопряжение по кривизне',
    'Curvature between curves': 'Кривизна между кривыми',
    'Edit geometry parameters': 'Изменить параметры геометрии',
    'Edit Text': 'Изменить текст',
    'Add constraint…': 'Добавить зависимость…',
    'Delete element': 'Удалить элемент',
    '2-point rectangle': 'Прямоугольник по двум точкам',
    'Center rectangle': 'Прямоугольник по центру',
    'Center Diameter Circle': 'Окружность по центру и диаметру',
    'Center circle': 'Окружность по центру',
    'Midpoint line': 'Отрезок от середины',
    'Point': 'Точка',
    'Text': 'Текст',
    'Text Frame': 'Рамка текста',
    'Text on Path': 'Текст по траектории',
    'Project Entities': 'Проецировать объекты',
    'Project faces': 'Проецировать грани',
    'Project vertices': 'Проецировать вершины',
    'Project body silhouette': 'Проецировать силуэт тела',
    'Project curves from another sketch': 'Проецировать кривые из другого эскиза',
    'Offset copy': 'Смещённая копия',
    'Break': 'Разорвать',
    'Bezier spline': 'Сплайн Безье',
    'Elliptical arc': 'Эллиптическая дуга',
    'Conic Curve': 'Коническая кривая',
    'Blend Curve': 'Переходная кривая',
    'Inscribed polygon': 'Вписанный многоугольник',
    'Circumscribed polygon': 'Описанный многоугольник',
    'Edge polygon': 'Многоугольник по стороне',
    'Center-point slot': 'Паз по центру',
    'Center-to-center slot': 'Паз по двум центрам',
    'Overall slot': 'Паз по общей длине',
    'Arc slot': 'Дуговой паз',
    'Spline slot': 'Паз по сплайну',
    'Polyline slot': 'Паз по ломаной',
    'Composite curve slot': 'Паз по составной кривой',
    'Periodic NURBS': 'Периодический NURBS',
    'Centerline Diameter': 'Диаметр от осевой линии',
    'Circle / Arc Center Distance': 'Расстояние между центрами окружностей или дуг',
    'Ellipse Semi-axis': 'Полуось эллипса',
    'Include 3D Geometry — Edges': 'Добавить 3D-геометрию рёбер',
    'Include 3D Geometry — Sketch curves': 'Добавить 3D-кривые эскиза',
    'Intersect bodies': 'Пересечение тел',
    'Intersect edges': 'Пересечение рёбер',
    'Intersect faces': 'Пересечение граней',
    'More constraints…': 'Другие зависимости…',
    'Remove constraint…': 'Удалить зависимость…',
    'Fillet all edges': 'Скруглить все рёбра',
    'Chamfer all edges': 'Снять фаску на всех рёбрах',
    'Scale bodies': 'Масштабировать тела',
    'Mirror bodies': 'Зеркальное отражение тел',
    'Offset solid': 'Смещение тела',
    'Boundary Fill': 'Заполнение границ',
    'Rib': 'Ребро жёсткости',
    'Web': 'Перемычка',
    'Rectangular Pattern': 'Прямоугольный массив',
    'Circular Pattern': 'Круговой массив',
    'Construction Axis': 'Вспомогательная ось',
    'Construction Point': 'Вспомогательная точка',
    'Axis Through Two Points': 'Ось через две точки',
    'Offset plane': 'Смещённая плоскость',
    'Midplane': 'Средняя плоскость',
    'Plane at Angle': 'Плоскость под углом',
    'Plane Through Three Points': 'Плоскость через три точки',
    'Show / hide construction planes': 'Показать или скрыть вспомогательные плоскости',
    'Slider Joint…': 'Ползун…',
    'Rigid Joint…': 'Жёсткое соединение…',
    'Revolute Joint…': 'Вращательное соединение…',
    'Cylindrical Joint…': 'Цилиндрическое соединение…',
    'Planar Joint…': 'Плоское соединение…',
    'Ball Joint…': 'Шаровое соединение…',
    'Pin-Slot Joint…': 'Соединение «палец в пазу»…',
    'As-Built Rigid Joint…': 'Жёсткое соединение на месте…',
    'Joint Origin Between Faces…': 'Начало соединения между гранями…',
    'Joint Origin at Circular Center…': 'Начало соединения в центре окружности…',
    'Joint Origin at Edge Intersection (Root XYZ)…': 'Начало соединения на пересечении рёбер (XYZ корня)…',
    'Joint Origin at Planar Face Center…': 'Начало соединения в центре плоской грани…',
    'Insert Canvas…': 'Вставить изображение…',
    'Fit Canvas': 'Вписать изображение',
    'Canvas Settings…': 'Настройки изображения…',
    'Insert SVG as Sketch…': 'Вставить SVG как эскиз…',
    'Add parametric feature': 'Добавить параметрическую операцию',
    'Edit named parameters': 'Изменить именованные параметры',
    'New parametric model': 'Новая параметрическая модель',
    'Convert legacy model to parametric': 'Преобразовать старую модель в параметрическую',
    'Document Units': 'Единицы документа',
    'Import STEP or IGES as new body': 'Импортировать STEP или IGES как новое тело',
    'Save Selection Set…': 'Сохранить набор выделения…',
    'Manage Selection Sets…': 'Управление наборами выделения…',
    'Look at selected face': 'Взгляд на выбранную грань',
    'Zoom to selected body': 'Приблизить выбранное тело',
    'Zoom to selection': 'Приблизить выделение',
    'Reset workspace layout': 'Сбросить расположение панелей',
    'Theme: Dark': 'Тёмная тема',
    'Theme: Light': 'Светлая тема',
    'Theme: System': 'Системная тема',
}


def menu_translator(translate):
    """Prefer the host's vocabulary. Only fill missing Russian strings here."""
    if translate('Search commands') != 'Поиск команд':
        return translate

    def text(source):
        result = translate(source)
        return _LOCAL_RU.get(source, source) if result == source else result

    return text


@lru_cache(maxsize=1)
def _dictionaries():
    # ShellLanguage imports the ribbon, which uses command_palette.ALIASES.
    from UI.main.shell_language import _RU

    # A translated action from outside the ribbon may have no shellOriginal.
    titles = {}
    for dictionary in (_RU, _LOCAL_RU):
        for english, russian in dictionary.items():
            titles.setdefault(russian, []).append(english)
    return _RU, titles


def normalize(text):
    return ' '.join(re.findall(r'[^\W_]+', text.casefold().replace('ё', 'е')))


def search_titles(action):
    russian, english = _dictionaries()
    title = action.text().replace('&', '')
    original = action.property('shellOriginal')
    names = {title}
    if original and action.property('shellDisplay') == action.text():
        names.add(original.replace('&', ''))
    else:
        names.update(english.get(title, ()))
    names.add(russian.get(title, _LOCAL_RU.get(title, title)))
    return tuple(filter(None, map(normalize, names)))
