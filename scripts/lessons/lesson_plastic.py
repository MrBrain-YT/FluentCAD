"""Generate the Plastic lesson from the repository root with PYTHONPATH=app."""

from pathlib import Path

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.parameter_annotations import ParameterExpressions
from UI.model.section_analysis import SectionBook, SectionEntry, SectionParameters, SectionPlane
from UI.model.sketch_projection_curves import sketch_curve_name
from UI.model.snapshot import save_snapshot
from UI.model.surface_operations import hole_face_offsets


PARAMETERS = ParameterExpressions(
    {'wall': 2.4, 'bossHeight': 12., 'pilotDia': 3.2, 'ribWidth': 'wall * 0.6',
     'webHeight': 'bossHeight - 4', 'caseHeight': 18.},
    {'wall': {'comment': 'Толщина дна и стенок, мм', 'favorite': True},
     'bossHeight': {'comment': 'Высота четырёх стоек от дна, мм', 'favorite': True},
     'pilotDia': {'comment': 'Диаметр глухих отверстий, мм'},
     'ribWidth': {'comment': 'Общая толщина Web и Rib, мм'},
     'webHeight': {'comment': 'Перемычки на 4 мм ниже торцов стоек'},
     'caseHeight': {'comment': 'Высота корпуса от наружной базы, мм'}},
)


def _reference(graph, kind, index):
    source = graph.latest_solid_id
    return make_reference(source, graph.latest_solid, kind, index, graph.body_names[source])


def _target(graph):
    body, = graph.body_names[graph.latest_solid_id]
    return body


def _step(graph, name, kind, **settings):
    feature = Feature.create(name, kind, settings, graph.latest_solid_id)
    return graph.inserting(len(graph.features), [feature])


def _largest_up_face(graph):
    # After Shell, the rim and the ends of earlier bosses also face up.
    faces = graph.latest_solid.faces()
    return max((i for i, face in enumerate(faces) if face.normal_at().Z > .9999),
               key=lambda i: faces[i].area)


def _case(xy):
    outline = Feature.create('Контур дна 100 × 64', 'planar_sketch', {
        'points': {'A': [-50, -32], 'B': [50, -32], 'C': [50, 32], 'D': [-50, 32]},
        'entities': [{'type': 'line', 'points': ['A', 'B', 'C', 'D', 'A']}],
    }, xy.id)
    block = Feature.create('Extrude · заготовка', 'extrude', {
        'distance': 'caseHeight - wall', 'operation': 'new_body', 'along_sketch_normal': True,
    }, outline.id)
    graph = FeatureGraph([xy, outline, block], PARAMETERS)
    sides = [{'kind': 'face', 'reference': _reference(graph, 'face', i)}
             for i, face in enumerate(graph.latest_solid.faces()) if abs(face.normal_at().Z) < .001]
    graph = _step(graph, 'Draft · расширение к кромке', 'draft', draft_type='fixed',
                  pull={'kind': 'plane', 'feature_id': xy.id}, faces=sides,
                  sides='one', angle_mode='relative', angle=-1.5, flip=False)
    corners = [_reference(graph, 'edge', i) for i, edge in enumerate(graph.latest_solid.edges())
               if abs(edge.tangent_at(.5).Z) > .99]
    graph = _step(graph, 'Fillet · четыре угла', 'fillet', edges=corners, radius=9.)
    opening = _reference(graph, 'face', _largest_up_face(graph))
    # Offset outwards to keep both the PCB mounting pitch and the floor at Z=0.
    return _step(graph, 'Shell · открытый корпус', 'shell', thickness='wall', outside=0.,
                 join='rounded', target=_target(graph), faces=[opening])


def _line_sketch(name, plane, segments):
    points, entities = {}, []
    for i, (start, end) in enumerate(segments, 1):
        a, b = f'A{i}', f'B{i}'
        points[a], points[b] = start, end
        entities.append({'type': 'line', 'points': [a, b]})
    return Feature.create(name, 'planar_sketch', {'points': points, 'entities': entities}, plane.id)


def _curve(sketch, index):
    return [sketch.id, sketch_curve_name(sketch.parameters['entities'][index], 0)]


def _mounts(graph, floor):
    segments = []
    for x, y, label in ((-39, -21, 'передняя левая'), (39, 21, 'задняя правая'),
                        (-39, 21, 'задняя левая'), (39, -21, 'передняя правая')):
        # Each post changes the centroid of the remaining support. Use the
        # same local U,V frame as a click at the desired centre in Screw Boss.
        index = _largest_up_face(graph)
        face = graph.latest_solid.faces()[index]
        u, v = hole_face_offsets(face, (x, y, face.center().Z))
        graph = _step(graph, f'Screw Boss · {label}', 'plastic_screw_boss',
                      face={'kind': 'face', 'reference': _reference(graph, 'face', index)},
                      target=_target(graph), offset_u=u, offset_v=v, outer_diameter=9.,
                      height='bossHeight', bore_mode='blind', bore_diameter='pilotDia',
                      bore_depth='bossHeight - 2')
        sx, sy = (1 if x > 0 else -1), (1 if y > 0 else -1)
        segments.extend([([sx * 42.5, y], [sx * 51, y]), ([x, sy * 24.5], [x, sy * 33])])
    links = _line_sketch('Связи стоек со стенками', floor, segments)
    graph = graph.inserting(len(graph.features), [links])
    return _step(graph, 'Web · восемь перемычек', 'web',
                 curves=[_curve(links, i) for i in range(len(segments))],
                 thickness='ribWidth', depth='webHeight', operation='join', flip=False, to_next=False,
                 reinforcement={'wall': 'center', 'target': _target(graph), 'root_radius': 0.})


def _gussets(graph):
    xz = Feature.create('Сечение корпуса · XZ', 'datum_plane',
                        {'normal': [0, -1, 0], 'x_dir': [1, 0, 0]})
    slopes = _line_sketch('Скосы боковых рёбер', xz, [
        ([s * 32, 0], [s * 47, 9]) for s in (-1, 1)
    ])
    graph = graph.inserting(len(graph.features), [xz, slopes])
    for index, name in enumerate(('левое', 'правое')):
        graph = _step(graph, f'Rib · {name} ребро до стенки', 'rib',
                      curves=[_curve(slopes, index)], thickness='ribWidth', angle=0.,
                      operation='join', flip=index == 0, to_next=True,
                      reinforcement={'wall': 'center', 'target': _target(graph), 'root_radius': .4})
    return graph


def _vents(graph, floor):
    slot = Feature.create('Slot · первая прорезь', 'planar_sketch', {
        'points': {'A': [-21, -12], 'B': [-21, 12], 'W': [-19.5, -12]},
        'entities': [{'type': 'slot', 'points': ['A', 'B', 'W']}],
    }, floor.id)
    cut = Feature.create('Extrude · прорезь в дне', 'extrude', {
        'base_id': graph.latest_solid_id, 'operation': 'cut', 'distance': '-wall',
        'along_sketch_normal': True,
    }, slot.id)
    pattern = Feature.create('Feature Pattern · вентиляция', 'feature_pattern', {
        'seed_id': cut.id, 'before_id': graph.latest_solid_id, 'layout': 'rectangular',
        'count_x': 8, 'count_y': 1, 'spacing_x': 6., 'spacing_y': 0.,
    }, cut.id)
    return graph.inserting(len(graph.features), [slot, cut, pattern])


def _view(body, groups):
    home = dict(position=[82, -165, 255], focal=[0, 0, 7], up=[0, 0, 1],
                parallel=True, scale=60., angle=30.)
    top = dict(home, position=[0, 0, 220], up=[0, 1, 0], scale=44.)
    detail = dict(home, position=[-39, -190, 6], focal=[-39, -21, 6], scale=13.5)
    section = SectionEntry('front-posts', 'Глухие отверстия', SectionPlane.principal('XZ'),
                           SectionParameters(offset=21., color_mode='custom', color='#ffac55'))
    return {'camera': home, 'home': home, 'grid': False, 'axes': False, 'display': 'edges',
            'expanded': ['Named Views', 'Bodies', 'Analysis'], 'timeline_groups': groups,
            'named': {'Корпус': home, 'Вид сверху': top, 'Разрез крупно': detail},
            'body_appearances': [{'body': body, 'color': '#78c9e6',
                                  'finish': {'roughness': 54, 'metalness': 0}}],
            'section_analyses': SectionBook((section,)).serialize()}


def build(path):
    """Write one editable, single-body snapshot and return its native feature graph."""
    floor = Feature.create('Внутреннее дно · XY', 'datum_plane', {})
    shell = _case(floor)
    mounts = _mounts(shell, floor)
    ribs = _gussets(mounts)
    graph = _vents(ribs, floor)
    groups = []
    start = 0
    for label, stage in [('Оболочка', shell), ('Стойки и перемычки', mounts),
                         ('Боковые рёбра', ribs), ('Вентиляция', graph)]:
        groups.append({'name': label, 'features': [f.id for f in stage.features[start:]], 'collapsed': False})
        start = len(stage.features)
    body = _target(graph)
    visibility = {'visible_planes': [], 'visible_sketch': None, 'hidden_bodies': [],
                  'body_labels': [{'id': body, 'name': 'Корпус датчика'}]}
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph,
                  visibility=visibility, view=_view(body, groups))
    return graph


if __name__ == '__main__':
    build('example/Lessons/05-Plastic.fcad')
