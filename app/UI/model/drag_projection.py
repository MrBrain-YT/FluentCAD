"""Bounded inverse motion of a picked point in the active viewport."""
import numpy as np
from OCP.gp import gp_Pnt


class ProjectedDrag:
    """Track the original material point even when the camera is oblique.

    A trial pose never touches scene actors or the document. For redundant
    mechanisms take the smallest local coordinate step that follows the mouse.
    """

    _pixel_tolerance = 1.e-4

    def __init__(self, plan, anchor, pixel, project):
        self.plan = plan
        self.anchor = np.asarray(anchor, dtype=float)
        self.press = np.asarray(pixel, dtype=float)
        self.project = project
        self.origin = np.asarray(project(self.anchor), dtype=float)
        self.low, self.high = np.array(plan.bounds, dtype=float).T
        self.angular = np.asarray(plan.angular, dtype=bool)
        self.periodic = np.asarray(plan.periodic, dtype=bool)
        self.pose = np.array(plan.initial, dtype=float)
        self._point = getattr(plan, 'point', None)

    def _clamp(self, pose):
        values = np.clip(pose, self.low, self.high)
        if self.periodic.any():
            wrap = self.periodic & ((pose < self.low) | (pose > self.high))
            values[wrap] = 180. - (180. - pose[wrap]) % 360.
        return values

    def _screen(self, pose):
        values = tuple(map(float, pose))
        if self._point is not None:
            point = self._point(values, self.anchor)
        else:
            location = self.plan.coordinates(values)[self.plan.target]
            transform = location.wrapped.Transformation()
            point = gp_Pnt(*self.anchor).Transformed(transform).Coord()
        screen = np.asarray(self.project(point), dtype=float)
        if not np.all(np.isfinite(screen)):
            raise ValueError('The drag point is outside the available geometry range.')
        return screen

    def _jacobian(self, pose, current):
        # Use a one-sided difference into the allowed interval at a stop.
        jac = np.zeros((2, len(pose)))
        for i, value in enumerate(pose):
            for step in (min(1.e-3, self.high[i] - value), -min(1.e-3, value - self.low[i])):
                if abs(step) < 1.e-8:
                    continue
                probe = pose.copy()
                probe[i] += step
                try:
                    jac[:, i] = (self._screen(probe) - current) / step
                except ValueError:
                    # Tangency can reach the end of a face before a joint limit.
                    continue
                break
        return jac

    def _step(self, pose, jac, residual):
        # Remove axes pushing into their limits and retry with the other
        # active axes. This also handles a fixed or end-on slider.
        free = np.linalg.norm(jac, axis=0) > 1.e-6
        step = np.zeros_like(pose)
        while free.any():
            step[free] = np.linalg.lstsq(jac[:, free], residual, rcond=1.e-3)[0]
            blocked = ~self.periodic & (((pose <= self.low + 1.e-9) & (step < 0))
                                        | ((pose >= self.high - 1.e-9) & (step > 0)))
            if not blocked.any():
                break
            step[blocked] = 0.
            free[blocked] = False
        turn = max(abs(step[self.angular]), default=0.)
        if turn > 24.:
            step *= 24. / turn
        return step

    def solve(self, pixel):
        delta = np.asarray(pixel, dtype=float) - self.press
        if not np.any(delta):
            self.pose = np.array(self.plan.initial, dtype=float)
            return self.plan.initial
        target = self.origin + delta
        pose = self.pose.copy()
        point = self._screen(pose)
        for _ in range(12):
            residual = target - point
            error = residual @ residual
            if error < self._pixel_tolerance ** 2:
                break
            jac = self._jacobian(pose, point)
            step = self._step(pose, jac, residual)
            if np.linalg.norm(jac @ step) < self._pixel_tolerance:
                break
            for _ in range(6):
                trial = self._clamp(pose + step)
                try:
                    moved = self._screen(trial)
                except ValueError:
                    step *= .5
                    continue
                diff = target - moved
                if diff @ diff < error:
                    pose, point = trial, moved
                    break
                step *= .5
            else:
                break
        self.pose = pose
        return tuple(map(float, pose))
