"""Read-only native motion for the two endpoints of a solved Motion Link."""

from math import isfinite, nextafter

from UI.model.joint_animation import MotionAxis
from UI.model.motion_link import MotionLink, ParallelMotionLink, scalar_coordinate, valid_link_pose
from UI.model.rigid_joint import (
    MAX_JOINT_GAP_MM, MOTION_LINK_KIND, REVOLUTE_DRIVE_ANGLE, REVOLUTE_LIMITS, SLIDER_LIMITS,
    isolated_motion_witness, native_joint_motion, validate_revolute_limits, validate_slider_limits,
)


class _Endpoint:
    def __init__(self, graph, feature, key):
        self.mode, self.moving, self.stationary, self.indices = isolated_motion_witness(graph, feature)
        self.parameters = dict(feature.parameters)
        self.coordinate = scalar_coordinate(feature.kind)
        self.key = key
        self.linear = self.coordinate != REVOLUTE_DRIVE_ANGLE
        self.label = 'Axial travel' if self.linear else 'Twist'
        self.initial = self.parameters[self.coordinate]
        self.start_inverse = self.location(self.initial).inverse()

    def location(self, value):
        return native_joint_motion(self.mode, {**self.parameters, self.coordinate: value},
                                   self.moving, self.stationary)[0]

    def relative_location(self, value):
        return self.location(value) * self.start_inverse

    def bounds(self):
        if self.linear:
            limits = validate_slider_limits(self.parameters.get(SLIDER_LIMITS))
            lower, upper = -MAX_JOINT_GAP_MM, MAX_JOINT_GAP_MM
        else:
            limits = validate_revolute_limits(self.parameters.get(REVOLUTE_LIMITS))
            # An unrestricted hinge wraps exactly -180 to +180.
            lower, upper = (-360., 360.) if limits else (nextafter(-180., 0.), 180.)
        return limits.get('minimum', lower), limits.get('maximum', upper)

    def has_limit(self, end):
        key = SLIDER_LIMITS if self.linear else REVOLUTE_LIMITS
        return ('minimum', 'maximum')[end] in self.parameters.get(key, {})


class LinkedJointMotion:
    """Keep both true coordinates on one affine line and never clamp a follower independently."""

    def __init__(self, graph, identity, *, allow_hold=False):
        step = graph.feature_step(identity)
        link = graph.results.get(identity)
        if (step is None or step.kind != MOTION_LINK_KIND or step.suppressed
                or not isinstance(link, (MotionLink, ParallelMotionLink))):
            raise ValueError('Select an active solved Motion Link for animation.')
        self.link = link
        self.step_id = identity
        self.keys = ('angle', 'travel') if isinstance(link, MotionLink) else ('first', 'second')
        self.features = tuple(graph.feature_step(key) for key in link.endpoints)
        self.endpoints = tuple(_Endpoint(graph, feature, key)
                               for feature, key in zip(self.features, self.keys, strict=True))
        self.groups = tuple(endpoint.indices for endpoint in self.endpoints)
        if not all(self.groups) or set(self.groups[0]) & set(self.groups[1]):
            raise ValueError('Linked animation requires two independent moving body groups.')
        self.initial = tuple(endpoint.initial for endpoint in self.endpoints)
        if not valid_link_pose(link, self.initial):
            raise ValueError('The current joint positions do not agree with the saved Motion Link.')
        self.shared = tuple(self._find_range(index, allow_hold) for index in range(2))
        self.feasible = self.shared[0]  # The first endpoint's native units.

    def _find_range(self, index, allow_hold):
        driver, other = self.endpoints[index], self.endpoints[1 - index]
        dlo, dhi = driver.bounds()
        mapped = sorted(self.link.map_from(1 - index, value) for value in other.bounds())
        lower, upper = max(dlo, mapped[0]), min(dhi, mapped[1])
        if (not lower - 1.e-8 <= driver.initial <= upper + 1.e-8 or upper < lower - 1.e-8
                or (not allow_hold and upper - lower <= 1.e-8)):
            raise ValueError('The linked joints have no shared motion range.')
        return min(lower, driver.initial), max(upper, driver.initial)

    def axis(self, driver):
        if driver not in self.keys:
            raise ValueError('Choose a linked joint as the preview driver.')
        index = self.keys.index(driver)
        endpoint, other = self.endpoints[index], self.endpoints[1 - index]
        margin = 12.5 if endpoint.linear else 30.
        lower, upper = self.shared[index]
        # With a negative ratio, a lower driver bound follows the upper follower bound.
        reversed_ = self.link.pitch < 0.
        if not endpoint.has_limit(0) and not other.has_limit(int(reversed_)):
            lower = max(lower, endpoint.initial - margin)
        if not endpoint.has_limit(1) and not other.has_limit(int(not reversed_)):
            upper = min(upper, endpoint.initial + margin)
        return MotionAxis(driver, endpoint.label, endpoint.linear, endpoint.initial, lower, upper)

    def pose_at(self, elapsed, driver=None):
        driver = self.keys[0] if driver is None else driver
        axis = self.axis(driver)
        if elapsed <= 0.:
            return self.initial
        index = self.keys.index(driver)
        value = axis.value_at(elapsed)
        follower = self.link.map_from(index, value)
        return (value, follower) if index == 0 else (follower, value)

    def relative_locations(self, pose):
        if (len(pose) != 2 or any(not isfinite(value) or not low - 1.e-8 <= value <= high + 1.e-8
                                  for value, (low, high) in zip(pose, self.shared, strict=True))
                or not valid_link_pose(self.link, pose)):
            raise ValueError('The preview pose is outside the shared Motion Link range.')
        return tuple(endpoint.relative_location(value) for endpoint, value in zip(self.endpoints, pose, strict=True))
