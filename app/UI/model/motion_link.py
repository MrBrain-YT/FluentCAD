"""One reviewed bidirectional relationship between two independent scalar joints."""

from dataclasses import dataclass, replace
from math import isclose

from UI.model.rigid_joint import (
    MOTION_LINK_KIND, SCALAR_MOTION_KINDS, REVOLUTE_DRIVE_ANGLE, REVOLUTE_JOINT_KIND, REVOLUTE_LIMITS, SLIDER_DRIVE_DISTANCE,
    SLIDER_JOINT_KIND, SLIDER_LIMITS, _limited_revolute_angle, _limited_slider_distance,
    _raw_revolute_angle, validate_revolute_limits, validate_slider_distance, validate_slider_limits,
)


@dataclass(frozen=True)
class MotionLink:
    revolute: str
    slider: str
    angle_origin: float
    distance_origin: float
    angle_unit: float
    travel_unit: float
    reverse: bool

    @property
    def endpoints(self):
        return self.revolute, self.slider

    @property
    def kinds(self):
        return REVOLUTE_JOINT_KIND, SLIDER_JOINT_KIND

    @property
    def baselines(self):
        return self.angle_origin, self.distance_origin

    @property
    def ratio_units(self):
        return self.angle_unit, self.travel_unit

    def map_from(self, index, value):
        return self.distance_at(value) if index == 0 else self.angle_at(value)

    @property
    def pitch(self):
        return (-1. if self.reverse else 1.) * self.travel_unit / self.angle_unit

    def distance_at(self, angle):
        return self.distance_origin + (angle - self.angle_origin) * self.pitch

    def angle_at(self, distance):
        return self.angle_origin + (distance - self.distance_origin) / self.pitch

    def parameters(self):
        return {'revolute': self.revolute, 'slider': self.slider, 'angle_origin': self.angle_origin,
                'distance_origin': self.distance_origin, 'angle_unit': self.angle_unit,
                'travel_unit': self.travel_unit, 'reverse': self.reverse}


def scalar_coordinate(kind):
    if kind == REVOLUTE_JOINT_KIND:
        return REVOLUTE_DRIVE_ANGLE
    if kind == SLIDER_JOINT_KIND:
        return SLIDER_DRIVE_DISTANCE
    raise ValueError('Motion Link only supports Revolute and Slider joints.')


@dataclass(frozen=True)
class ParallelMotionLink:
    endpoints: tuple[str, str]
    kind: str
    baselines: tuple[float, float]
    ratio_units: tuple[float, float]
    reverse: bool

    @property
    def kinds(self):
        return self.kind, self.kind

    @property
    def pitch(self):
        first, second = self.ratio_units
        return (-1. if self.reverse else 1.) * second / first

    def map_from(self, index, value):
        a, b = self.baselines
        return b + (value - a) * self.pitch if index == 0 else a + (value - b) / self.pitch

    def parameters(self):
        return dict(first=self.endpoints[0], second=self.endpoints[1], joint_kind=self.kind,
                    baselines=list(self.baselines), ratio_units=list(self.ratio_units), reverse=self.reverse)


_PARALLEL_KEYS = {'first', 'second', 'joint_kind', 'baselines', 'ratio_units', 'reverse'}


def motion_link_endpoint_ids(args):
    return tuple(value for key in ('first', 'second', 'revolute', 'slider')
                 if isinstance(value := args.get(key), str))


def _read_parallel(args):
    if set(args) != _PARALLEL_KEYS or type(args['reverse']) is not bool:
        raise ValueError('Invalid same-type Motion Link parameters.')
    endpoints = args['first'], args['second']
    if (any(not isinstance(value, str) or not 1 <= len(value) <= 128 for value in endpoints)
            or endpoints[0] == endpoints[1]):
        raise ValueError('Invalid Motion Link endpoints or orientation.')
    kind = args['joint_kind']
    coord = scalar_coordinate(kind)
    if any(not isinstance(args[key], list) or len(args[key]) != 2 for key in ('baselines', 'ratio_units')):
        raise ValueError('A Motion Link needs two reference positions and two ratio values.')
    if coord == REVOLUTE_DRIVE_ANGLE:
        parse = lambda value: _raw_revolute_angle(value, 'ratio or reference angle', joint_name='Motion Link')
        minimum = .001
    else:
        parse = lambda value: validate_slider_distance(value, joint_name='Motion Link')
        minimum = .000001
    baselines = tuple(map(parse, args['baselines']))
    ratio = tuple(map(parse, args['ratio_units']))
    if min(ratio) < minimum:
        raise ValueError('Enter positive nonzero Motion Link ratio values.')
    if not 1.e-6 <= ratio[1] / ratio[0] <= 1.e6:
        raise ValueError('The same-type Motion Link ratio is outside the supported range.')
    return ParallelMotionLink(endpoints, kind, baselines, ratio, args['reverse'])


def read_motion_link(args):
    if isinstance(args, dict) and args.keys() & (_PARALLEL_KEYS - {'reverse'}):
        return _read_parallel(args)
    keys = {'revolute', 'slider', 'angle_origin', 'distance_origin', 'angle_unit', 'travel_unit', 'reverse'}
    if (not isinstance(args, dict) or set(args) != keys or type(args['reverse']) is not bool
            or any(not isinstance(args[key], str) or not 1 <= len(args[key]) <= 128 for key in ('revolute', 'slider'))
            or args['revolute'] == args['slider']):
        raise ValueError('Invalid Motion Link endpoints or orientation.')
    angle = _raw_revolute_angle(args['angle_origin'], 'reference angle', joint_name='Motion Link')
    distance = validate_slider_distance(args['distance_origin'], joint_name='Motion Link')
    angular_unit = _raw_revolute_angle(args['angle_unit'], 'ratio angle', joint_name='Motion Link')
    travel_unit = validate_slider_distance(args['travel_unit'], joint_name='Motion Link ratio')
    if angular_unit < .001 or travel_unit < .000001:
        raise ValueError('Enter positive nonzero angular and linear Motion Link ratio values.')
    if not 1.e-6 <= travel_unit / angular_unit <= 1.e4:
        raise ValueError('The Motion Link travel per degree is outside the supported range.')
    return MotionLink(args['revolute'], args['slider'], angle, distance, angular_unit, travel_unit, args['reverse'])


def evaluate_motion_link(feature, prefix, results):
    if feature.input_id is not None:
        raise ValueError('A Motion Link is a relationship, not a solid input.')
    link = read_motion_link(feature.parameters)
    features = {item.id: item for item in prefix}
    endpoints = tuple(features.get(identity) for identity in link.endpoints)
    if any(step is None or step.kind != kind for step, kind in zip(endpoints, link.kinds, strict=True)):
        raise ValueError('Motion Link needs two preceding joints of the saved types.')
    if any(step.id not in results for step in endpoints):
        return None, 'A Motion Link endpoint is suppressed or unavailable.'
    first, second = (step.parameters[scalar_coordinate(step.kind)] for step in endpoints)
    if not valid_link_pose(link, (first, second)):
        raise ValueError('The current joint positions do not agree with the saved Motion Link.')
    return link, None


def valid_link_pose(link, pose):
    for index, value in enumerate(pose):
        angular = link.kinds[1 - index] == REVOLUTE_JOINT_KIND
        if not isclose(link.map_from(index, value), pose[1 - index],
                       abs_tol=1.e-7 if angular else 1.e-8, rel_tol=1.e-12):
            return False
    return True


def unavailable_endpoints(graph, editing=None):
    """Suppression frees motion, not the authored slot of either endpoint."""
    return frozenset(identity for item in graph.steps_of_kind(MOTION_LINK_KIND) if item.id != editing
                     for identity in motion_link_endpoint_ids(item.parameters))


def prepare_scalar_link(graph, first, second, first_unit, second_unit, reverse=False, *, editing=None):
    if graph is None:
        raise ValueError('Open an assembly with two solved scalar joints.')
    a, b = graph.feature_step(first), graph.feature_step(second)
    if (a is None or b is None or a.id == b.id or a.kind not in SCALAR_MOTION_KINDS
            or b.kind not in SCALAR_MOTION_KINDS or a.id not in graph.results or b.id not in graph.results):
        raise ValueError('Select two distinct solved Revolute or Slider joints.')
    if unavailable_endpoints(graph, editing).intersection((a.id, b.id)):
        raise ValueError('A joint can belong to only one Motion Link, even if the link is suppressed.')
    if a.kind == b.kind:
        coordinate = scalar_coordinate(a.kind)
        return read_motion_link(dict(first=a.id, second=b.id, joint_kind=a.kind,
                                     baselines=[a.parameters[coordinate], b.parameters[coordinate]],
                                     ratio_units=[first_unit, second_unit], reverse=reverse))
    if a.kind != REVOLUTE_JOINT_KIND:
        a, b = b, a
        first_unit, second_unit = second_unit, first_unit
    return read_motion_link({'revolute': a.id, 'slider': b.id,
                             'angle_origin': a.parameters[REVOLUTE_DRIVE_ANGLE],
                             'distance_origin': b.parameters[SLIDER_DRIVE_DISTANCE],
                             'angle_unit': first_unit, 'travel_unit': second_unit, 'reverse': reverse})


def prepare_motion_link(graph, revolute, slider, angular_unit, travel_unit, reverse=False, *, editing=None):
    return prepare_scalar_link(graph, revolute, slider, angular_unit, travel_unit, reverse, editing=editing)


def active_endpoint_link(graph, identity):
    for step in graph.steps_of_kind(MOTION_LINK_KIND):
        if not step.suppressed and identity in motion_link_endpoint_ids(step.parameters):
            if not isinstance(result := graph.results.get(step.id), (MotionLink, ParallelMotionLink)):
                raise ValueError('Restore both Motion Link endpoints or suppress the link before driving a joint.')
            return result
    return None


def linked_changes(graph, feature, args):
    link = active_endpoint_link(graph, feature.id)
    if link is None:
        return {}
    index = link.endpoints.index(feature.id)
    other = graph.feature_step(link.endpoints[1 - index])
    params = dict(other.parameters)
    coordinate = scalar_coordinate(other.kind)
    target = link.map_from(index, args[scalar_coordinate(feature.kind)])
    label = 'Revolute' if other.kind == REVOLUTE_JOINT_KIND else 'Slider'
    try:
        if other.kind == REVOLUTE_JOINT_KIND:
            value = _limited_revolute_angle(target, validate_revolute_limits(params.get(REVOLUTE_LIMITS)))
            if not isclose(value, target, rel_tol=0., abs_tol=1.e-10):
                raise ValueError('Set signed Revolute motion limits for this unwrapped target.')
        else:
            value = _limited_slider_distance(target, validate_slider_limits(params.get(SLIDER_LIMITS)))
        params[coordinate] = value
    except ValueError as exc:
        raise ValueError(f'The linked {label} cannot reach the requested position: {exc}') from exc
    return {other.id: replace(other, parameters=params)} if params != other.parameters else {}
