"""Build lesson 04 from the repository root with PYTHONPATH=app."""

from pathlib import Path

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.parameter_annotations import ParameterExpressions
from UI.model.sheet_base_flange import BASE_FLANGE_KIND, flange_parameters
from UI.model.sheet_flat_pattern import SHEET_FLAT_PATTERN_KIND, flat_pattern_input, flat_pattern_parameters
from UI.model.sheet_parallel_bends import BEND_POSITIONS, PARALLEL_BEND_KIND, capture_strip_punch, strip_fold_frame
from UI.model.sheet_unfold import REFOLD_KIND, UNFOLD_HOLE_KIND, UNFOLD_KIND
from UI.model.snapshot import save_snapshot


def _blank():
    points = {"a": [-110, -52], "b": [110, -52], "c": [110, 52], "d": [-110, 52]}
    entities = [{"type": "line", "points": ["a", "b", "c", "d", "a"]}]
    for i, x in enumerate((-100, 100)):
        for j, y in enumerate((-38, 38)):
            center = f"hole{i}{j}"
            points[center] = [x, y]
            entities.append({"type": "circle", "center": center, "radius": "mountDia / 2"})

    # Each straight slot is defined by the two arc centers and a point on the rim.
    for i, length in enumerate((28, 48, 62, 70, 72, 70, 62, 48, 28)):
        x, y = (length - 6) / 2, (i - 4) * 10
        left, right, rim = f"left{i}", f"right{i}", f"rim{i}"
        points[left], points[right], points[rim] = [-x, y], [x, y], [-x, y + 3]
        entities.append({"type": "slot", "points": [left, right, rim]})
    return {"points": points, "entities": entities}


def _view(body):
    def pose(position, scale, up=(0, 0, 1)):
        return dict(position=position, focal=[0, 0, -18], up=list(up),
                    parallel=True, scale=scale, angle=30)

    camera = pose([245, -365, 258], 93)
    return {
        "camera": camera, "home": camera, "environment": "photo_booth",
        "display": "edges", "grid": False, "axes": False,
        "named": {
            "Профиль четырёх гибов": pose([0, -440, -18], 79),
            "Вид сверху": pose([0, 0, 420], 87, (0, 1, 0)),
        },
        "body_appearances": [{"body": body, "color": "#3895A5",
                              "finish": {"roughness": 34, "metalness": 48}}],
    }


def build(path):
    """Save a native sheet-metal feature history and its folded solid."""
    parameters = ParameterExpressions(
        {"wallAngle": 75., "bendR": 4., "gauge": 2., "mountDia": 7.},
        {"wallAngle": {"comment": "Общий угол четырёх гибов, °", "favorite": True},
         "bendR": {"comment": "Внутренний радиус всех гибов, мм"},
         "gauge": {"comment": "Толщина листа, мм"},
         "mountDia": {"comment": "Диаметр четырёх крепёжных отверстий, мм"}},
    )
    plane = Feature.create("Плоскость листа XY", "datum_plane",
                           {"origin": [0, 0, 0], "normal": [0, 0, 1], "x_dir": [1, 0, 0]})
    sketch = Feature.create("Контур, решётка и крепёж", "planar_sketch", _blank(), plane.id)
    graph = FeatureGraph([plane, sketch], parameters)
    stock = graph.results[sketch.id]
    index = max(range(len(stock.profiles)), key=lambda i: stock.profiles[i].area)
    rule = {"name": "Кожух · учебный лист", "thickness": "gauge", "bend_radius": "bendR", "k_factor": .5}
    base = Feature.create("Base Flange · лист 220 × 104", BASE_FLANGE_KIND,
                          flange_parameters(stock.profile_keys[index], None, rule, "center"), sketch.id)
    rows = [{"distance": x, "direction": direction, "radius": "bendR", "angle": "wallAngle"}
            for x, direction in ((22, "positive"), (62, "negative"), (158, "negative"), (198, "positive"))]
    bend = Feature.create("Parallel Bends · стенки и лапки", PARALLEL_BEND_KIND,
                          {BEND_POSITIONS: rows, "axis": 0, "origin_side": "min", "stationary": 2}, base.id)
    graph = graph.inserting(len(graph.features), [base, bend])
    if graph.blocked:
        raise ValueError(graph.blocked)

    options = {"k": .5, "stationary": 2, "selected_bends": [0, 1, 2, 3]}
    opened = Feature.create("Unfold · раскрыть все гибы", UNFOLD_KIND, options, bend.id)
    frame = strip_fold_frame(flat_pattern_input(graph, bend.id), options)
    steps = [opened]
    for x, label in ((42, "левое окно"), (178, "правое окно")):
        window = capture_strip_punch(dict(x=x, y=52., slot_length=56., slot_width=14., angle=90.), frame)
        steps.append(Feature.create(f"Cut Unfolded Sheet · {label}", UNFOLD_HOLE_KIND, window, steps[-1].id))
    closed = Feature.create("Refold · кожух с окнами", REFOLD_KIND, {}, steps[-1].id)
    pattern = Feature.create("Flat Pattern · линии гибов", SHEET_FLAT_PATTERN_KIND,
                             flat_pattern_parameters(.5, True, True), closed.id)
    graph = graph.inserting(len(graph.features), [*steps, closed, pattern])
    if graph.blocked or graph.latest_solid_id != closed.id or pattern.id not in graph.results:
        raise ValueError(graph.blocked)
    body, = graph.body_names[closed.id]
    visibility = {"hidden_bodies": [], "visible_planes": [], "visible_sketch": None,
                  "body_labels": [{"id": body, "name": "Вентиляционный кожух"}]}
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph,
                  visibility=visibility, view=_view(body), units="mm")


if __name__ == "__main__":
    build("example/Lessons/04-Sheet-Metal.fcad")
