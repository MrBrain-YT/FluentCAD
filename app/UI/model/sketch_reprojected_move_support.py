"""Independent placement recipes for stable construction supports."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf

from UI.model.expressions import evaluate_expression
from UI.model.user_coordinate_system import USER_FRAME

_WORLD = {'X': (1., 0., 0.), 'Y': (0., 1., 0.), 'Z': (0., 0., 1.)}
_ZERO = (0., 0., 0.)


@dataclass(frozen=True)
class SupportedMotion:
    support: str
    components: tuple[float, float, float]
    displacement: tuple[float, float, float]
    origin: tuple[float, float, float]
    direction: tuple[float, float, float]
    angle: float | None = None
    basis: tuple[tuple[float, float, float], ...] = ()

    def placement(self):
        if self.angle is None:
            return cad.Pos(*self.displacement)
        rotation = gp_Trsf()
        axis = gp_Ax1(gp_Pnt(*self.origin), gp_Dir(*self.direction))
        rotation.SetRotation(axis, math.radians(math.remainder(self.angle, 360.)))
        return cad.Location(rotation)


def construction_move_dependencies(recipe):
    if not isinstance(recipe, dict):
        return None
    if (set(recipe) == {'mode', 'frame', 'values'} and recipe['mode'] == 'translate'
            and isinstance(recipe['frame'], str)):
        return {recipe['frame']}
    if (set(recipe) != {'mode', 'axis', 'angle', 'reverse'} or recipe['mode'] != 'axis'
            or type(recipe['reverse']) is not bool or not isinstance(axis := recipe['axis'], dict)):
        return None
    if axis.get('kind') == 'world' and set(axis) == {'kind', 'axis'} and axis['axis'] in _WORLD:
        return set()
    if not isinstance(source := axis.get('source'), str):
        return None
    if axis.get('kind') == 'datum' and set(axis) == {'kind', 'source'}:
        return {source}
    if axis.get('kind') == 'frame' and set(axis) == {'kind', 'source', 'axis'} and axis['axis'] in _WORLD:
        return {source}
    return None


def _fixed_frame(graph, identifier):
    frame = graph.results.get(identifier)
    step = graph.feature_step(identifier)
    if (not isinstance(frame, cad.Plane) or step is None
            or step.kind != 'datum_plane' or step.parameters.get('method') != USER_FRAME):
        raise ValueError('The downstream Move needs an unchanged named coordinate system.')
    return frame, step.name


def _measure(raw, values, field, limit):
    value = evaluate_expression(raw, values, expected=field) if isinstance(raw, str) else raw
    if type(value) not in (int, float) or not math.isfinite(value) or abs(value) > limit:
        raise ValueError('The downstream Move value is outside the reviewed range.')
    return float(value)


def construction_motion(graph, identifier, recipe):
    values = graph.values_for(identifier, typed=True)
    if recipe['mode'] == 'translate':
        frame, label = _fixed_frame(graph, recipe['frame'])
        raw = recipe['values']
        if not isinstance(raw, (tuple, list)) or len(raw) != 3:
            raise ValueError('A reviewed placement requires three finite coordinates.')
        distance = tuple(_measure(dim, values, 'length', 1.e6) for dim in raw)
        axes = frame.x_dir, frame.y_dir, frame.z_dir
        world = sum((axis * amount for axis, amount in zip(axes, distance, strict=True)), cad.Vector(0, 0, 0))
        return SupportedMotion(label, distance, tuple(world), tuple(frame.origin), tuple(frame.z_dir),
                               basis=tuple(tuple(a) for a in axes))
    axis = recipe['axis']
    axis_kind = axis['kind']
    support_axes = ()
    if axis_kind == 'world':
        origin, direction, label = _ZERO, _WORLD[axis['axis']], axis['axis']
    elif axis_kind == 'datum':
        datum = graph.results.get(axis['source'])
        step = graph.feature_step(axis['source'])
        if step is None or step.kind != 'datum_axis' or not isinstance(datum, cad.Axis):
            raise ValueError('The downstream Move needs an unchanged construction axis.')
        origin, direction, label = tuple(datum.position), tuple(datum.direction), step.name
    else:
        frame, label = _fixed_frame(graph, axis['source'])
        support_axes = tuple(tuple(item) for item in (frame.x_dir, frame.y_dir, frame.z_dir))
        directions = dict(zip(_WORLD, support_axes, strict=True))
        origin, direction, label = tuple(frame.origin), directions[axis['axis']], f"{label} / {axis['axis']}"
    angle = _measure(recipe['angle'], values, 'angle', 360.)
    return SupportedMotion(label, _ZERO, _ZERO, origin, direction, -angle if recipe['reverse'] else angle,
                           basis=support_axes)
