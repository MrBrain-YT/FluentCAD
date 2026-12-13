"""Resolve a viewport pick to an earlier construction point identity."""
import build123d as cad

from UI.model.geometry_references import make_reference


def pick_reference_actor(manager, candidates):
    picker = manager._pick_actor(list(candidates.values()), tolerance=.006)
    if picker is None:
        return None
    hit = picker.GetActor()
    return next((key for key, actor in candidates.items() if actor == hit), None)


def viewport_datum_actors(manager):
    return {key: actor for key, name in manager.project_plane_names().items()
            if (actor := manager.plotter.actors.get(name)) is not None and actor.GetVisibility()}


def pick_construction_point(manager, graph, eligible):
    candidates = {key[1]: actor for key, actor in viewport_datum_actors(manager).items()
                  if key[0] == 'datum' and key[1] in eligible and isinstance(graph.results.get(key[1]), cad.Vector)}
    if (feature := pick_reference_actor(manager, candidates)) is not None:
        return {'kind': 'datum_point', 'feature_id': feature}
    points = {(fid, i): actor for fid, actors in manager.sketch_spatial_by_feature.items() if fid in eligible
              for i, actor in enumerate(actors) if actor in manager.sketch_point_actors and actor.GetVisibility()}
    if (key := pick_reference_actor(manager, points)) is not None:
        feature, _ = key
        coordinate = cad.Vector(tuple(points[key].mapper.dataset.points[0]))
        sketch = graph.results[feature]
        solved = getattr(sketch, 'constraint_status', None)
        if solved is not None:
            local = sketch.plane.to_local_coords(coordinate)
            names = [name for name, position in solved.points.items()
                     if (local - cad.Vector(*position)).length <= 1e-7]
            if len(names) == 1:
                return {'kind': 'sketch_point', 'feature_id': feature, 'name': names[0]}
        elif hasattr(sketch, 'spatial_points'):
            from UI.model.construction_geometry import _spatial_points
            names = [name for name, position in _spatial_points(sketch).items()
                     if (coordinate - cad.Vector(position)).length <= 1e-7]
            if len(names) == 1:
                return {'kind': 'spatial_point', 'feature_id': feature, 'name': names[0]}
        raise ValueError('That displayed point has no unique editable sketch identity.')
    shape, source = graph.latest_solid, graph.latest_solid_id
    if shape is None or shape is not manager.current_part or source not in eligible:
        raise ValueError('Select an earlier named sketch point, construction point or model vertex.')
    _, index = manager.pick_revolution_vertex()
    return make_reference(source, shape, 'vertex', index, graph.body_names.get(source), body_frame=True)


def choose_reference(combo, ref, label):
    index = next((i for i in range(combo.count()) if combo.itemData(i) == ref), None)
    if index is None:
        combo.addItem(label, ref)
        index = combo.count() - 1
    combo.setCurrentIndex(index)
