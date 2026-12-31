"""Short prompts for the next pick in the planar constraint tool."""

from UI.model.scene_constraint_rules import SCENE_CONSTRAINTS


_TITLES_RU = {
    'coincident': 'Совпадение', 'horizontal_vertical': 'Горизонталь / вертикаль',
    'horizontal': 'Горизонтальность', 'vertical': 'Вертикальность',
    'parallel': 'Параллельность', 'perpendicular': 'Перпендикулярность',
    'collinear': 'Коллинеарность', 'equal': 'Равенство', 'concentric': 'Концентричность',
    'midpoint': 'Середина', 'symmetric': 'Симметрия', 'fixed': 'Фиксация',
    'tangent': 'Касание', 'tangent_internal': 'Внутреннее касание', 'curvature': 'Кривизна',
    'polygon': 'Многоугольник',
}

_FIRST_PICK = {
    'coincident': ('Select two points, or a point and a curve or the origin.',
                   'Выберите две точки либо точку и кривую или начало координат.'),
    'horizontal_vertical': ('Select a segment or two points.', 'Выберите отрезок или две точки.'),
    'parallel': ('Select two line segments.', 'Выберите два отрезка.'),
    'perpendicular': ('Select a segment and another segment, circle or arc.',
                      'Выберите отрезок и ещё один отрезок, окружность или дугу.'),
    'equal': ('Select two segments or two circular curves.', 'Выберите два отрезка либо две окружности или дуги.'),
    'concentric': ('Select two circles, arcs or ellipses.', 'Выберите две кривые из окружностей, дуг и эллипсов.'),
    'midpoint': ('Select a point and a segment.', 'Выберите точку и отрезок.'),
    'symmetric': ('Select two points, two segments or two circles, then the axis.',
                  'Выберите две точки, два отрезка или две окружности, затем ось.'),
    'fixed': ('Select a point, segment, arc or circle to fix or release.',
              'Выберите точку, отрезок, дугу или окружность для фиксации или освобождения.'),
    'tangent': ('Select two curves near the contact.', 'Выберите две кривые рядом с местом касания.'),
    'tangent_internal': ('Select two circles.', 'Выберите две окружности.'),
    'curvature': ('Select the curves near the ends to join.', 'Выберите кривые рядом с соединяемыми концами.'),
}
_FIRST_PICK['horizontal'] = _FIRST_PICK['vertical'] = _FIRST_PICK['horizontal_vertical']
_FIRST_PICK['collinear'] = _FIRST_PICK['parallel']
_OBJECTS = {
    'point': ('point', 'точку'), 'line': ('segment', 'отрезок'), 'arc': ('arc', 'дугу'),
    'circle': ('circle', 'окружность'), 'spline': ('open spline', 'открытый сплайн'),
    'ellipse': ('ellipse', 'эллипс'), 'origin': ('sketch origin', 'начало координат'),
}


def constraint_title(mode, russian):
    return (_TITLES_RU if russian else SCENE_CONSTRAINTS)[mode]


def selection_prompt(mode, count, allowed, russian):
    title = constraint_title(mode, russian)
    if not count:
        return f'{title} · {_FIRST_PICK[mode][russian]}'
    if not allowed:
        return (f'{title} · Щёлкните или нажмите Enter для применения.' if russian else
                f'{title} · Click or press Enter to apply.')
    if mode == 'symmetric' and count == 2 and allowed == ('line',):
        options = 'отрезок для оси симметрии' if russian else 'the symmetry axis'
    elif mode == 'coincident' and 'point' in allowed and 'line' in allowed:
        options = 'другую точку, кривую или начало координат' if russian else 'another point, curve or origin'
    else:
        options = (' или ' if russian else ' or ').join(_OBJECTS[kind][russian] for kind in allowed)
    total = 3 if mode == 'symmetric' else 2
    step = f'{title} · {count}/{total}'
    return f'{step} · Выберите {options}.' if russian else f'{step} · Select {options}.'
