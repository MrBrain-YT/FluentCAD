"""Section boundaries in the existing command order, shared by both popups."""

# Each entry starts a contiguous section. The action and pin order, including
# families registered in the workspace builder, remain authoritative.
_SECTIONS = {
    'solid/create': {
        'sketch': ('Setup', 'Подготовка'),
        'extrude': ('Solid features', 'Операции с телами'),
        'hole': ('Details', 'Элементы'),
        'box': ('Primitives', 'Примитивы'),
        'spatial_sketch': ('3D sketch', '3D-эскиз'),
        'rectangular_pattern': ('Patterns', 'Массивы'),
    },
    'solid/modify': {
        'press_pull': ('Shape', 'Форма'),
        'move': ('Position', 'Положение'),
        'draft': ('Faces', 'Грани'),
        'split_face': ('Split and repair', 'Разделение и ремонт'),
        'scale': ('Scale', 'Масштаб'),
        'appearance': ('Materials', 'Материалы'),
        'mirror': ('Mirror', 'Симметрия'),
        'fillet_all': ('All edges and faces', 'Все рёбра и грани'),
        'thread': ('Details and removal', 'Элементы и удаление'),
    },
    'solid/assemble': {
        'joint_origin': ('Joint origins', 'Начала соединений'),
        'rigid_joint_aligned': ('Joints', 'Соединения'),
        'rigid_group_native': ('Relationships', 'Связи'),
        'animate_model': ('Motion', 'Движение'),
    },
    'solid/construct': {
        'plane': ('Planes and frames', 'Плоскости и системы координат'),
        'axis_two_points': ('Axes', 'Оси'),
        'datum_point': ('Points', 'Точки'),
        'plane_visibility': ('Visibility', 'Видимость'),
    },
    'solid/inspect': {
        'inspect': ('Measurements', 'Измерения'),
        'interference': ('Bodies', 'Тела'),
        'draft_analysis': ('Surface analysis', 'Анализ поверхностей'),
    },
    'surface/create': {
        'sketch': ('Sketch and patch', 'Эскиз и заплатка'),
        'extrude_surface': ('Profiles', 'Профили'),
        'create_form': ('Forms', 'Формы'),
        'surface_bezier': ('Control points', 'Управляющие точки'),
    },
    'surface/modify': {
        'split_body': ('Split', 'Разделение'),
        'surface_stitch_shell': ('Stitch', 'Сшивка'),
        'surface_copy_form_charts': ('Copy and separate', 'Копирование и разделение'),
        'surface_trim': ('Trim', 'Обрезка'),
        'surface_untrim': ('Restore', 'Восстановление'),
        'surface_extend': ('Extend', 'Продление'),
        'offset_surface': ('Offset', 'Смещение'),
        'surface_thicken': ('Thicken', 'Утолщение'),
    },
    'mesh/modify': {
        'mesh_boolean': ('Operations', 'Операции'),
        'mesh_move_ribbon': ('Position and groups', 'Положение и группы'),
        'mesh_reduce_ribbon': ('Topology', 'Топология'),
        'mesh_fill_planar_hole': ('Fill and cut', 'Заполнение и разрез'),
        'mesh_convert_faceted': ('Conversion', 'Преобразование'),
    },
    'mesh/prepare': {
        'mesh_properties_ribbon': ('Analysis and repair', 'Анализ и ремонт'),
        'mesh_generate_face_groups': ('Face groups', 'Группы граней'),
    },
    'sketch/create': {
        'line': ('Lines', 'Отрезки'),
        'rectangle': ('Rectangles', 'Прямоугольники'),
        'circle': ('Circles and arcs', 'Окружности и дуги'),
        'polygon': ('Polygons', 'Многоугольники'),
        'spline': ('Curves and points', 'Кривые и точки'),
        'slot': ('Slots', 'Пазы'),
        'sketch_text': ('Text', 'Текст'),
        'dimension': ('Dimensions', 'Размеры'),
        'project': ('Projection', 'Проецирование'),
    },
    'sketch/modify': {
        'trim': ('Curves', 'Кривые'),
        'offset': ('Offset and corners', 'Смещение и углы'),
        'mirror': ('Transform', 'Преобразование'),
        'rectangular_pattern': ('Patterns', 'Массивы'),
    },
    'form/modify': {
        'form_edit': ('Edits', 'Правка'),
        'form_local_lattice': ('Local edits', 'Локальная правка'),
        'form_bridge_chain': ('Connections', 'Соединения'),
        'form_box_solid_finish': ('Finish', 'Завершение'),
    },
}


def command_sections(group):
    starts = _SECTIONS.get((group.settings_key or '').removeprefix('toolbar/'), {})
    section = None
    result = {}
    for key in group.commands:
        if key in starts:
            section = starts[key][group.locale == 'Russian']
        if section:
            result[key] = section
    if 'point_along_path' in result and 'datum_point' in result:
        result['point_along_path'] = result['datum_point']
    return result
