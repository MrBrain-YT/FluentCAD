"""Rebuild lesson 06 with PYTHONPATH=app python scripts/lessons/lesson_motion.py."""

from math import cos, radians
from pathlib import Path

import build123d as cad

from UI.model.assembly_animation import AssemblyMotion
from UI.model.assembly_pose_preset import save_assembly_pose
from UI.model.component_graph import REVOLUTE_JOINT_KIND, SLIDER_JOINT_KIND, new_component_parameters
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.joint_origin import JOINT_CIRCLE_CENTER, prepare_joint_circle_center, prepare_joint_offset
from UI.model.mass_analysis import MassAnalysis, MassBook, MassTarget
from UI.model.motion_link import prepare_scalar_link
from UI.model.parameter_annotations import ParameterExpressions
from UI.model.rigid_joint import MOTION_LINK_KIND, prepare_revolute_joint, prepare_slider_joint
from UI.model.section_analysis import SectionBook, SectionEntry, SectionParameters, SectionPlane
from UI.model.snapshot import save_snapshot


OUTPUT = Path('example/Lessons/06-Motion-Analysis.fcad')
FRAME, SHOULDER, ELBOW, PROBE = 'Станина', 'Плечо', 'Предплечье', 'Измерительная головка'
ALUMINUM = ('Алюминий', 2700)
STEEL = ('Сталь', 7850)
POLYMER = ('Полимер', 1200)
NAVY, SLATE, SILVER = '#243653', '#465e78', '#bccfdf'
ORANGE, TEAL, MINT = '#f78930', '#009caa', '#52d9c0'


def append(graph, *features):
    result = graph.inserting(len(graph.features), features)
    if result.blocked:
        raise ValueError(result.blocked)
    return result


def hardware():
    """Build the neutral, straight arm in XY. Every pin axis points along +Z."""
    graph = FeatureGraph(parameters=ParameterExpressions(
        {'tipLength': '5 mm', 'tipRadius': '9 mm', 'targetRadius': '17 mm'},
        {'tipLength': {'favorite': True, 'comment': 'В положении A задайте 8 мм для проверки пересечения.'},
         'tipRadius': {'comment': 'Радиус основания щупа. Попробуйте 11 мм.'},
         'targetRadius': {'comment': 'Общий радиус двух мишеней. Попробуйте 20 мм.'}}))
    parts = {}

    def part(owner, name, kind, dimensions, center, color, material=ALUMINUM):
        nonlocal graph
        step = Feature.create(name, 'primitive', dict(type=kind, dimensions=list(dimensions),
                                                     position=list(center)), graph.latest_solid_id)
        graph = append(graph, step)
        key = graph.body_names[step.id][-1]
        parts[key] = owner, color, material
        return key

    def plate(owner, name, center, size, radius, color):
        nonlocal graph
        part(owner, name, 'box', size, center, color)
        source, shape = graph.latest_solid_id, graph.latest_solid
        vertical = [edge for edge in shape.solids()[-1].edges() if abs(edge.tangent_at().Z) > .99]
        refs = [make_reference(source, shape, 'edge', i, graph.body_names[source])
                for i, edge in enumerate(shape.edges()) if any(edge.is_same(item) for item in vertical)]
        graph = append(graph, Feature.create('Скругления • ' + name, 'fillet',
                                            dict(radius=radius, edges=refs, reviewed_edges=True), source))

    def disk(owner, name, x, bottom, top, radius, color, material=ALUMINUM, y=0):
        return part(owner, name, 'cylinder', (radius, top-bottom), (x, y, (bottom+top)/2), color, material)

    # Bore the sleeve and upper link together before inserting the steel rod.
    plate(ELBOW, 'Верхнее звено', (120, 0, 84), (104, 24, 12), 11, TEAL)
    guide = disk(ELBOW, 'Направляющая', 160, 90, 102, 9, NAVY, STEEL)
    graph = append(graph, Feature.create('Сквозной канал Ø10,4', 'primitive', dict(
        type='cylinder', dimensions=[5.2, 26], position=[160, 0, 90], operation='cut'), graph.latest_solid_id))
    plate(SHOULDER, 'Нижнее звено', (40, 0, 63), (108, 28, 14), 13, ORANGE)
    plate(FRAME, 'Плита', (66, 0, -4), (222, 84, 8), 11, SLATE)
    disk(FRAME, 'Фланец', 0, 0, 7, 29, NAVY)
    disk(FRAME, 'Стойка', 0, 7, 43, 21, SILVER)
    disk(FRAME, 'Поясок', 0, 43, 46, 22, TEAL)
    base = disk(FRAME, 'Опора плеча', 0, 46, 50, 20, NAVY, STEEL)
    hub = disk(SHOULDER, 'Поворотная втулка', 0, 50, 56, 13, SILVER, STEEL)
    disk(SHOULDER, 'Крышка плеча', 0, 70, 74, 11, NAVY)
    disk(SHOULDER, 'Ось плеча', 0, 74, 76, 6, SILVER, STEEL)
    bearing = disk(SHOULDER, 'Опора локтя', 80, 70, 74, 12, NAVY, STEEL)
    pin = disk(ELBOW, 'Втулка локтя', 80, 74, 78, 10, SILVER, STEEL)
    disk(ELBOW, 'Крышка локтя', 80, 90, 94, 10, NAVY)
    disk(ELBOW, 'Ось локтя', 80, 94, 96, 6, ORANGE, STEEL)
    rod = disk(PROBE, 'Шток Ø10', 160, 14, 102, 5, SILVER, STEEL)
    disk(PROBE, 'Ограничитель', 160, 102, 108, 8, ORANGE)
    disk(PROBE, 'Держатель', 160, 12, 14, 7, NAVY)
    # Keep the tip attached at z=12. At zero lift the nominal clearance is 12 - 5 - 5 = 2 mm.
    part(PROBE, 'Щуп', 'cone', ('tipRadius', 5, 'tipLength'),
         (160, 0, '12 mm - tipLength / 2'), ORANGE, POLYMER)
    for label, angle in (('A', 60), ('B', 15)):
        x = 160*cos(radians(angle))
        disk(FRAME, 'Мишень ' + label, x, 0, 3, 'targetRadius', NAVY)
        disk(FRAME, 'Кольцо ' + label, x, 3, 3.5, 'targetRadius - 2 mm', MINT, POLYMER)
        disk(FRAME, 'Центр ' + label, x, 3.5, 5, 10, NAVY, POLYMER)
    for x in (-34, 166):
        for y in (-31, 31):
            disk(FRAME, 'Крепёж плиты', x, 0, 2, 4, SILVER, STEEL, y)

    names = graph.body_names[graph.latest_solid_id]
    if len(names) != len(parts) or set(names) != set(parts):
        raise ValueError('Body lineage changed while building the mechanism.')
    components = []
    for owner in (FRAME, SHOULDER, ELBOW, PROBE):
        bodies = [key for key, entry in parts.items() if entry[0] == owner]
        node = Feature.create(owner, 'component_create', new_component_parameters(owner))
        components.extend((node, Feature.create('Состав • ' + owner, 'component_assign',
                           dict(body_ids=bodies, destination=node.id), graph.latest_solid_id)))
    graph = append(graph, *components)
    for i, key in enumerate(names):
        _, color, (material, density) = parts[key]
        graph = graph.edit_body_material([i], dict(name=material, density_kg_m3=density, base_color=color))
    return graph, ((base, hub, 50), (bearing, pin, 74), (guide, rod, 102))


def mechanism(graph, pairs):
    """Reference actual circular rims, including the two concentric Z guides."""
    names = graph.body_names[graph.latest_solid_id]
    solids, edges = graph.latest_solid.solids(), graph.latest_solid.edges()
    origins = []
    for axis, (support, mover, z) in zip(('J1', 'J2', 'Z'), pairs, strict=True):
        for title, key in (('опора', support), ('привод', mover)):
            body = solids[names.index(key)]
            rim = max((edge for edge in body.edges() if edge.geom_type == cad.GeomType.CIRCLE
                       and abs(edge.arc_center.Z-z) < 1.e-7), key=lambda edge: edge.radius)
            index = next(i for i, edge in enumerate(edges) if edge.is_same(rim))
            source, args = prepare_joint_circle_center(graph, index)
            origins.append(Feature.create(f'{axis} • {title}', JOINT_CIRCLE_CENTER, args, source))
    graph = append(graph, *origins)
    for origin in origins:
        graph = prepare_joint_offset(graph, origin.id, (0., 0., 0.), body_attached=True)

    joints = []
    specs = (('J1', 40., 15., 60.), ('J2', -80., -120., -30.), ('Z', 14., 0., 22.))
    for i, (name, value, low, high) in enumerate(specs):
        support, mover = origins[2*i:2*i+2]
        options = dict(limits=dict(minimum=low, maximum=high), follow_support=i > 0)
        if name == 'Z':
            kind = SLIDER_JOINT_KIND
            source, args = prepare_slider_joint(graph, mover.id, support.id, distance=value, **options)
        else:
            kind = REVOLUTE_JOINT_KIND
            source, args = prepare_revolute_joint(graph, mover.id, support.id, angle=value, **options)
        joint = Feature.create(name, kind, args, source)
        graph = append(graph, joint)
        joints.append(joint)
    link = prepare_scalar_link(graph, joints[0].id, joints[1].id, 1., 2., True)
    graph = append(graph, Feature.create('J2 = −2 × J1', MOTION_LINK_KIND, link.parameters()))
    for label, angle, lift in (('A • ближняя мишень', 60., 0.), ('B • дальняя мишень', 15., 0.),
                               ('Home • над плитой', 40., 14.)):
        plan = AssemblyMotion(graph)
        graph = plan.capture(graph, plan.manual_pose(plan.default_drivers, (angle, lift)))
        graph, _ = save_assembly_pose(graph, label)
    return graph


def view(graph):
    names = graph.body_names[graph.latest_solid_id]
    groups = AssemblyMotion(graph).groups

    def center(key, title, indices):
        targets = tuple(MassTarget(names[i], graph.body_material(i)['density_kg_m3']) for i in indices)
        return MassAnalysis(key, title, targets, visible=False)

    mass = MassBook((center('probe', 'Центр головки', groups[-1]),
                     center('arm', 'Центр подвижных деталей', sum(groups, ()))))
    section = SectionBook((SectionEntry('axis', 'Оси стойки и штока', SectionPlane.principal('XZ'),
                                        SectionParameters()),))
    camera = dict(position=[193., -325., 259.], focal=[66., 9., 45.], up=[0., 0., 1.],
                  parallel=True, scale=108., angle=30.)
    top = dict(camera, position=[66., 18., 445.], focal=[66., 18., 45.], up=[0., 1., 0.])
    front = dict(camera, position=[66., -390., 55.], focal=[66., 0., 55.])
    timeline = []
    start = 0
    for stop_kind, label in (('component_create', 'Детали'), (JOINT_CIRCLE_CENTER, 'Компоненты'),
                             (REVOLUTE_JOINT_KIND, 'Оси соединений')):
        stop = next(i for i, step in enumerate(graph.features) if step.kind == stop_kind)
        timeline.append(dict(name=label, features=[step.id for step in graph.features[start:stop]], collapsed=True))
        start = stop
    return dict(camera=camera, home=camera, named={'Траектория': top, 'Разрез XZ': front},
                display='edges', axes=False, grid=False, hidden_categories=['origin', 'joint_origin'],
                expanded=['Analysis'], timeline_groups=timeline,
                mass_analyses=mass.serialize(), section_analyses=section.serialize())


def build(path):
    path = Path(path)
    graph = mechanism(*hardware())
    path.parent.mkdir(parents=True, exist_ok=True)
    save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph, view=view(graph))


if __name__ == '__main__':
    build(OUTPUT)
