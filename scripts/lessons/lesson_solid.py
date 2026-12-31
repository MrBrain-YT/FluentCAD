"""Build the editable mounting flange lesson with PYTHONPATH=app."""
from pathlib import Path

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.snapshot import save_snapshot


def build(path):
    xy = Feature.create('Базовая плоскость XY', 'datum_plane', {})
    base = Feature.create('Плита 108 × 72', 'planar_sketch', {
        'points': {'A': [-54, -36], 'B': [54, -36], 'C': [54, 36], 'D': [-54, 36]},
        'entities': [{'type': 'line', 'points': ['A', 'B', 'C', 'D', 'A']}],
    }, xy.id)
    pad = Feature.create('Толщина плиты', 'extrude', {
        'distance': 'plate', 'operation': 'new_body', 'along_sketch_normal': True,
    }, base.id)
    graph = FeatureGraph([xy, base, pad], {'plate': 8., 'rise': 12., 'bore': 28., 'fastener': 9.})
    corners = [make_reference(pad.id, graph.latest_solid, 'edge', i, graph.body_names[pad.id])
               for i, edge in enumerate(graph.latest_solid.edges()) if abs(edge.tangent_at(.5).Z) > .99]
    rounded = Feature.create('Скругление четырёх углов', 'fillet', {'edges': corners, 'radius': 12.}, pad.id)
    hub = Feature.create('Ступица Ø48', 'planar_sketch', {
        'points': {'O': [0, 0]}, 'entities': [{'type': 'circle', 'center': 'O', 'radius': 24.}],
    }, xy.id)
    boss = Feature.create('Объединение ступицы с плитой', 'extrude', {
        'distance': 'plate + rise', 'operation': 'join', 'base_id': rounded.id, 'along_sketch_normal': True,
    }, hub.id)
    points = {'O': [0, 0], 'A': [-41, -23], 'B': [41, -23], 'C': [41, 23], 'D': [-41, 23]}
    holes = Feature.create('Посадка и крепёж', 'planar_sketch', {
        'points': points, 'entities': [
            {'type': 'circle', 'center': key, 'radius': 'bore / 2' if key == 'O' else 'fastener / 2'}
            for key in points],
    }, xy.id)
    graph = graph.inserting(len(graph.features), [rounded, hub, boss, holes])
    source = graph.results[holes.id]
    drill = Feature.create('Пять сквозных отверстий', 'extrude', {
        'operation': 'cut', 'base_id': boss.id, 'distance': 'plate + rise + 1', 'along_sketch_normal': True,
        'profiles': [{'profile_key': key, 'profile_index': i, 'profile_count': len(source.profiles)}
                     for i, key in enumerate(source.profile_keys)],
    }, holes.id)
    graph = graph.inserting(len(graph.features), [drill])
    body, = graph.body_names[drill.id]
    home = dict(position=[100, -190, 160], focal=[0, 0, 6], up=[0, 0, 1], parallel=True, scale=65., angle=30.)
    top = dict(home, position=[0, 0, 200], up=[0, 1, 0], scale=50.)
    view = {'camera': home, 'home': home, 'grid': False, 'axes': False, 'display': 'edges',
            'expanded': ['Named Views', 'Bodies'], 'named': {'Фланец': home, 'Сверление': top},
            'body_appearances': [{'body': body, 'color': '#73a6bc', 'finish': {'roughness': 45, 'metalness': 35}}]}
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph, view=view,
                  visibility={'visible_planes': [], 'visible_sketch': None, 'hidden_bodies': [],
                              'body_labels': [{'id': body, 'name': 'Опорный фланец'}]})
    return graph


if __name__ == '__main__':
    build('example/Lessons/01-Solid.fcad')
