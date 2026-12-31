"""Build the open, revolved ventilation adapter with PYTHONPATH=app."""
from pathlib import Path

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import save_snapshot
from UI.model.surface_body import REVOLVE_SURFACE_KIND


def build(path):
    plane = Feature.create('Плоскость профиля XZ', 'datum_plane', {'normal': [0, -1, 0], 'x_dir': [1, 0, 0]})
    axis = Feature.create('Вертикальная ось', 'datum_axis', {'method': 'two_points', 'references': [
        {'kind': 'coordinates', 'point': [0, 0, 0]}, {'kind': 'coordinates', 'point': [0, 0, 1]}]})
    stations = [[44, 0], [36, 0], [36, 9], ['neck', 'height'], ['neck', 'height + 14'],
                ['neck + 3', 'height + 17'], ['neck + 3', 'height + 20']]
    points = {f'P{i}': point for i, point in enumerate(stations)}
    profile = Feature.create('Образующая переходника', 'planar_sketch', {
        'points': points, 'entities': [{'type': 'line', 'points': [a, b]} for a, b in zip(points, list(points)[1:])],
    }, plane.id)
    graph = FeatureGraph([plane, axis, profile], {'neck': 18., 'height': 40., 'sweep': 280.})
    names = ['Фланец', 'Нижний пояс', 'Переходный конус', 'Горловина', 'Отбортовка', 'Верхняя кромка']
    curves = graph.results[profile.id].projectable_curves
    faces = [Feature.create(name, REVOLVE_SURFACE_KIND, {
        'segment_key': key, 'axis_selection': {'kind': 'datum_axis', 'feature_id': axis.id},
        'angle': 'sweep',
    }, profile.id) for name, (key, _) in zip(names, curves, strict=True)]
    graph = graph.inserting(len(graph.features), faces)
    home = dict(position=[100, -190, 132], focal=[0, 0, 23], up=[0, 0, 1], parallel=True, scale=57., angle=30.)
    top = dict(home, position=[0, 0, 220], up=[0, 1, 0])
    view = {'camera': home, 'home': home, 'grid': False, 'axes': False, 'display': 'edges',
            'expanded': ['Named Views', 'Surface Bodies'], 'named': {'Переходник': home, 'Сектор': top}}
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    save_snapshot(path, None, [], [], feature_graph=graph, view=view,
                  visibility={'visible_planes': [], 'visible_sketch': None, 'hidden_bodies': []})
    return graph


if __name__ == '__main__':
    build('example/Lessons/02-Surface.fcad')
