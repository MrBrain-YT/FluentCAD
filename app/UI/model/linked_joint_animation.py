"""Read-only native motion for the two endpoints of a solved Motion Link."""

from math import isclose, isfinite, nextafter

from UI.model.joint_animation import MotionAxis
from UI.model.motion_link import MotionLink
from UI.model.rigid_joint import (
    MAX_JOINT_GAP_MM, MOTION_LINK_KIND, REVOLUTE_DRIVE_ANGLE, REVOLUTE_LIMITS, SLIDER_DRIVE_DISTANCE,
    SLIDER_LIMITS, isolated_motion_witness, native_joint_motion, validate_revolute_limits, validate_slider_limits,
)


def _intersect(first, second):
    return max(first[0], second[0]), min(first[1], second[1])


class _Endpoint:
    def __init__(self, graph, feature, coordinate):
        self.mode, self.moving, self.stationary, self.indices = isolated_motion_witness(graph, feature)
        self.parameters = dict(feature.parameters)
        self.coordinate = coordinate
        self.initial = self.parameters[coordinate]
        self.start_inverse = self.location(self.initial).inverse()

    def location(self, value):
        return native_joint_motion(self.mode, {**self.parameters, self.coordinate: value},
                                   self.moving, self.stationary)[0]

    def relative_location(self, value):
        return self.location(value) * self.start_inverse


class LinkedJointMotion:
    """Keep both true coordinates on one affine line and never clamp a follower independently."""

    def __init__(self, graph, identity):
        step = graph.feature_step(identity)
        result = graph.results.get(identity)
        if (step is None or step.kind != MOTION_LINK_KIND or step.suppressed
                or not isinstance(result, MotionLink)):
            raise ValueError('Select an active solved Motion Link for animation.')
        self.link = result
        hinge = graph.feature_step(result.revolute)
        slide = graph.feature_step(result.slider)
        self._hinge = _Endpoint(graph, hinge, REVOLUTE_DRIVE_ANGLE)
        self._slide = _Endpoint(graph, slide, SLIDER_DRIVE_DISTANCE)
        self.groups = self._hinge.indices, self._slide.indices
        if not all(self.groups) or set(self.groups[0]) & set(self.groups[1]):
            raise ValueError('Linked animation requires two independent moving body groups.')
        self.initial = self._hinge.initial, self._slide.initial
        if not isclose(result.distance_at(self.initial[0]), self.initial[1], abs_tol=1.e-8, rel_tol=1.e-12):
            raise ValueError('The current joint positions do not agree with the saved Motion Link.')

        h = validate_revolute_limits(hinge.parameters.get(REVOLUTE_LIMITS))
        s = validate_slider_limits(slide.parameters.get(SLIDER_LIMITS))
        # With no saved settings, Drive Joint normalizes the angle; do not
        # preview a linked coordinate outside the matching unwrapped branch.
        max_angle = 360. if h else 180.
        # Exactly -180 is normalized to +180 in an unrestricted joint. Exclude
        # that single ambiguous endpoint without wrapping the follower.
        lower = -max_angle if h else nextafter(-180., 0.)
        angle_hard = h.get('minimum', lower), h.get('maximum', max_angle)
        distance_hard = s.get('minimum', -MAX_JOINT_GAP_MM), s.get('maximum', MAX_JOINT_GAP_MM)
        mapped = tuple(sorted(result.angle_at(value) for value in distance_hard))
        self.feasible = _intersect(angle_hard, mapped)
        # A finite preview window is needed only on sides where neither
        # endpoint supplied a limit. Convert optional Slider limits according
        # to the sign of the link before deciding which side is unbounded.
        slide_ends = ('minimum', 'maximum') if result.pitch > 0 else ('maximum', 'minimum')
        self.configured = tuple(key in h or end in s
                                for key, end in zip(('minimum', 'maximum'), slide_ends, strict=True))
        if (not self.feasible[0] - 1.e-8 <= self.initial[0] <= self.feasible[1] + 1.e-8
                or self.feasible[1] - self.feasible[0] <= 1.e-8):
            raise ValueError('The linked joints have no shared motion range.')

    def axis(self, driver):
        if driver not in ('angle', 'travel'):
            raise ValueError('Choose the Revolute or Slider as the preview driver.')
        linear = driver == 'travel'
        margin_in_angle = 12.5 / abs(self.link.pitch) if linear else 30.
        init_angle, init_distance = self.initial
        lower, upper = self.feasible
        if not self.configured[0]:
            lower = max(lower, init_angle - margin_in_angle)
        if not self.configured[1]:
            upper = min(upper, init_angle + margin_in_angle)
        if linear:
            low, high = sorted((self.link.distance_at(lower), self.link.distance_at(upper)))
            return MotionAxis(driver, 'Axial travel', True, init_distance, low, high)
        return MotionAxis(driver, 'Twist', False, init_angle, lower, upper)

    def pose_at(self, elapsed, driver='angle'):
        axis = self.axis(driver)
        if elapsed <= 0.:
            return self.initial
        value = axis.value_at(elapsed)
        return (self.link.angle_at(value), value) if axis.linear else (value, self.link.distance_at(value))

    def relative_locations(self, pose):
        angle, distance = pose
        low, high = self.feasible
        if (not isfinite(angle) or not isfinite(distance) or not low - 1.e-8 <= angle <= high + 1.e-8
                or not isclose(self.link.distance_at(angle), distance, abs_tol=1.e-8, rel_tol=1.e-12)):
            raise ValueError('The preview pose is outside the shared Motion Link range.')
        return self._hinge.relative_location(angle), self._slide.relative_location(distance)
