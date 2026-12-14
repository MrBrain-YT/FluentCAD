"""Bounded isolated playback, using the same world transforms as joint replay."""

from dataclasses import dataclass

from UI.model.rigid_joint import (
    BALL_DRIVE_XYZ, CYLINDRICAL_LIMITS, EXTENDED_MOTION_LIMITS, MAX_JOINT_GAP_MM, PLANAR_DRIVE_XY,
    REVOLUTE_DRIVE_ANGLE, SLIDER_DRIVE_DISTANCE, SLIDER_LIMITS, isolated_motion_witness, native_joint_motion,
)


@dataclass(frozen=True)
class MotionAxis:
    key: str
    label: str
    linear: bool
    initial: float
    minimum: float
    maximum: float

    def value_at(self, elapsed):
        span = self.maximum - self.minimum
        if span <= 0. or elapsed <= 0.:
            return self.initial
        speed = 12.5 if self.linear else 45.
        # A generous user-specified range should still be possible to review.
        period_half = max(1., min(12., span / speed))
        travel = (self.initial - self.minimum + max(elapsed, 0.) * span / period_half) % (2. * span)
        return max(self.minimum, min(self.maximum, self.minimum + min(travel, 2. * span - travel)))


def _axis(key, label, linear, value, limits):
    # Use a finite window when one or both limits are missing. A one-sided
    # range starts/stops at its actual configured endpoint.
    ceiling = MAX_JOINT_GAP_MM if linear else 360.
    margin = 12.5 if linear else 30.
    lower = limits.get('minimum', max(-ceiling, value - margin))
    upper = limits.get('maximum', min(ceiling, value + margin))
    if not lower <= value <= upper:
        raise ValueError('The saved motion coordinate is outside its playback limits.')
    return MotionAxis(key, label, linear, value, lower, upper)


def motion_axes(mode, args):
    travel = ('travel', 'Axial travel', True, args.get(SLIDER_DRIVE_DISTANCE))
    twist = ('twist', 'Twist', False, args.get(REVOLUTE_DRIVE_ANGLE))
    if mode == 'slider':
        return (_axis(*travel, args.get(SLIDER_LIMITS, {})),)
    if mode == 'cylindrical':
        choices, limits = (travel, twist), args.get(CYLINDRICAL_LIMITS, {})
    elif mode == 'pin_slot':
        choices = (('travel', 'Slot travel', True, travel[-1]), ('twist', 'Pin rotation', False, twist[-1]))
        limits = args.get(EXTENDED_MOTION_LIMITS, {})
    elif mode == 'planar':
        x, y = args[PLANAR_DRIVE_XY]
        choices = (('x', 'X travel', True, x), ('y', 'Y travel', True, y), twist)
        limits = args.get(EXTENDED_MOTION_LIMITS, {})
    elif mode == 'ball':
        choices = tuple((f'r{axis.lower()}', f'{axis} rotation', False, value)
                        for axis, value in zip('XYZ', args[BALL_DRIVE_XYZ], strict=True))
        limits = args.get(EXTENDED_MOTION_LIMITS, {})
    else:
        raise ValueError('Choose a supported movable joint for animation.')
    return tuple(_axis(*choice, limits.get(choice[0], {})) for choice in choices)


class IsolatedMotion:
    """Read-only model plan. No file reads, meshing or graph evaluation per frame."""
    def __init__(self, graph, step):
        self.mode, self._moving, self._stationary, self.indices = isolated_motion_witness(graph, step)
        self.parameters = step.parameters
        self.axes = motion_axes(self.mode, self.parameters)
        self._start_inverse = native_joint_motion(self.mode, self.parameters,
                                                  self._moving, self._stationary)[0].inverse()

    def pose_at(self, elapsed, selected=None):
        return {axis.key: (axis.value_at(elapsed) if selected is None or selected == axis.key else axis.initial)
                for axis in self.axes}

    def relative_location(self, pose):
        args = dict(self.parameters)
        if 'travel' in pose:
            args[SLIDER_DRIVE_DISTANCE] = pose['travel']
        if 'twist' in pose:
            args[REVOLUTE_DRIVE_ANGLE] = pose['twist']
        if self.mode == 'planar':
            args[PLANAR_DRIVE_XY] = (pose['x'], pose['y'])
        if self.mode == 'ball':
            args[BALL_DRIVE_XYZ] = tuple(pose[key] for key in ('rx', 'ry', 'rz'))
        transform = native_joint_motion(self.mode, args, self._moving, self._stationary)[0]
        return transform * self._start_inverse
