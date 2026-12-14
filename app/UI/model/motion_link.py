"""One reviewed bidirectional relationship between a Revolute and a Slider."""

from dataclasses import dataclass, replace
from math import isclose

from UI.model.rigid_joint import (
    MOTION_LINK_KIND, REVOLUTE_DRIVE_ANGLE, REVOLUTE_JOINT_KIND, REVOLUTE_LIMITS, SLIDER_DRIVE_DISTANCE,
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


def read_motion_link(args):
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
    kinds = {item.kind: item for item in prefix if item.id in (link.revolute, link.slider)}
    rev, slide = kinds.get(REVOLUTE_JOINT_KIND), kinds.get(SLIDER_JOINT_KIND)
    if rev is None or slide is None or rev.id != link.revolute or slide.id != link.slider:
        raise ValueError('Motion Link needs one preceding Revolute and one preceding Slider.')
    if rev.id not in results or slide.id not in results:
        return None, 'A Motion Link endpoint is suppressed or unavailable.'
    angle = rev.parameters[REVOLUTE_DRIVE_ANGLE]
    distance = slide.parameters[SLIDER_DRIVE_DISTANCE]
    if not (isclose(link.distance_at(angle), distance, abs_tol=1.e-8, rel_tol=1.e-12)
            and isclose(link.angle_at(distance), angle, abs_tol=1.e-7, rel_tol=1.e-12)):
        raise ValueError('The current joint positions do not agree with the saved Motion Link.')
    return link, None


def prepare_motion_link(graph, revolute, slider, angular_unit, travel_unit, reverse=False, *, editing=None):
    if graph is None:
        raise ValueError('Open an assembly with a solved Revolute and Slider.')
    rev, slide = graph.feature_step(revolute), graph.feature_step(slider)
    if (rev is None or slide is None or rev.kind != REVOLUTE_JOINT_KIND or slide.kind != SLIDER_JOINT_KIND
            or rev.id not in graph.results or slide.id not in graph.results):
        raise ValueError('Select a solved Revolute and an independent solved Slider.')
    if any(item.id != editing for item in graph.steps_of_kind(MOTION_LINK_KIND)):
        raise ValueError('Only one Motion Link is supported in this assembly.')
    return read_motion_link({'revolute': rev.id, 'slider': slide.id,
                             'angle_origin': rev.parameters[REVOLUTE_DRIVE_ANGLE],
                             'distance_origin': slide.parameters[SLIDER_DRIVE_DISTANCE],
                             'angle_unit': angular_unit, 'travel_unit': travel_unit, 'reverse': reverse})


def active_endpoint_link(graph, identity):
    for step in graph.steps_of_kind(MOTION_LINK_KIND):
        if not step.suppressed and identity in (
                step.parameters.get('revolute'), step.parameters.get('slider')):
            if not isinstance(result := graph.results.get(step.id), MotionLink):
                raise ValueError('Restore both Motion Link endpoints or suppress the link before driving a joint.')
            return result
    return None


def linked_changes(graph, feature, args):
    link = active_endpoint_link(graph, feature.id)
    if link is None:
        return {}
    if feature.kind == REVOLUTE_JOINT_KIND:
        other = graph.feature_step(link.slider)
        params = dict(other.parameters)
        limits = validate_slider_limits(params.get(SLIDER_LIMITS))
        try:
            params[SLIDER_DRIVE_DISTANCE] = _limited_slider_distance(link.distance_at(args[REVOLUTE_DRIVE_ANGLE]), limits)
        except ValueError as exc:
            raise ValueError(f'The linked Slider cannot reach the requested position: {exc}') from exc
    else:
        other = graph.feature_step(link.revolute)
        params = dict(other.parameters)
        limits = validate_revolute_limits(params.get(REVOLUTE_LIMITS))
        target = link.angle_at(args[SLIDER_DRIVE_DISTANCE])
        try:
            value = _limited_revolute_angle(target, limits)
            if not isclose(value, target, rel_tol=0., abs_tol=1.e-10):
                raise ValueError('Set signed Revolute motion limits for this unwrapped target.')
            params[REVOLUTE_DRIVE_ANGLE] = value
        except ValueError as exc:
            raise ValueError(f'The linked Revolute cannot reach the requested angle: {exc}') from exc
    return {other.id: replace(other, parameters=params)} if params != other.parameters else {}
