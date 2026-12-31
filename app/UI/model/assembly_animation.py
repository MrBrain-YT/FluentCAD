"""Display-only scalar assembly playback with explicit support inheritance."""

from dataclasses import dataclass, replace
from math import isfinite

import build123d as cad

from UI.model.component_contact import active_contact_settings
from UI.model.component_graph import MOTION_JOINT_KINDS
from UI.model.joint_animation import MotionAxis
from UI.model.linked_joint_animation import LinkedJointMotion, _Endpoint
from UI.model.rigid_joint import (
    MOTION_LINK_KIND, SCALAR_MOTION_KINDS, revolute_arguments, slider_arguments,
)
from UI.model.serial_joint import SERIAL_PARENT, composed_locations


@dataclass(frozen=True)
class AssemblyMechanism:
    name: str
    features: tuple
    endpoints: tuple
    link: LinkedJointMotion | None = None

    @property
    def initial(self):
        return tuple(endpoint.initial for endpoint in self.endpoints)

    def axis(self, driver):
        if self.link is not None:
            return self.link.axis(self.link.keys[driver])
        endpoint = self.endpoints[0]
        low, high = endpoint.bounds()
        margin = 12.5 if endpoint.linear else 30.
        if not endpoint.has_limit(0):
            low = max(low, endpoint.initial - margin)
        if not endpoint.has_limit(1):
            high = min(high, endpoint.initial + margin)
        return MotionAxis(endpoint.key, endpoint.label, endpoint.linear, endpoint.initial, low, high)

    def manual_pose(self, driver, value):
        if driver is None and value is None:
            return self.initial
        if type(driver) is not int or not 0 <= driver < len(self.endpoints) or type(value) not in (int, float):
            raise ValueError('Choose an active drive and a finite assembly coordinate.')
        if not isfinite(value):
            raise ValueError('Choose an active drive and a finite assembly coordinate.')
        if self.link is None:
            return (float(value),)
        follower = self.link.link.map_from(driver, value)
        return (float(value), follower) if driver == 0 else (follower, float(value))

    def manual_range(self, driver):
        if type(driver) is not int or not 0 <= driver < len(self.endpoints):
            raise ValueError('Choose an active drive and a finite assembly coordinate.')
        return self.link.shared[driver] if self.link is not None else self.endpoints[driver].bounds()

    def pose_at(self, elapsed, driver):
        if driver is None:
            return self.initial
        if self.link is not None:
            return self.link.pose_at(elapsed, self.link.keys[driver])
        return (self.axis(driver).value_at(elapsed),)

    def transforms(self, pose):
        if self.link is not None:
            return self.link.relative_locations(pose)
        return (self.endpoints[0].relative_location(pose[0]),)


class AssemblyMotion:
    """Animate pairs and unlinked joints on the same clock, without re-solving per frame."""

    def __init__(self, graph, *, allow_stationary=False, scalar_only=False):
        self.graph = graph
        self.revision = graph.to_data()
        self.timeline = tuple(graph.features)
        _, contact = active_contact_settings(self.timeline, graph.results)
        if contact.mode != 'off' or any(step.kind == 'tangent_slider_relationship' and not step.suppressed
                                       for step in self.timeline):
            raise ValueError('Animate Model does not simulate contacts or Slider Tangency.')
        mechanisms, covered = [], set()
        for step in graph.steps_of_kind(MOTION_LINK_KIND):
            if step.suppressed:
                continue
            plan = LinkedJointMotion(graph, step.id, allow_hold=True)
            if covered.intersection(plan.link.endpoints):
                raise ValueError('Two Motion Links cannot share a driver in Animate Model.')
            covered.update(plan.link.endpoints)
            mechanisms.append(AssemblyMechanism(step.name, plan.features, plan.endpoints, plan))
        for step in self.timeline:
            if step.suppressed or step.id in covered or step.kind not in MOTION_JOINT_KINDS:
                continue
            if step.kind not in SCALAR_MOTION_KINDS:
                # Direct manipulation can leave independent multi-axis joints
                # untouched. Capture verifies every stationary body as well.
                if scalar_only:
                    continue
                raise ValueError('Animate Model supports Revolute and Slider joints. Use Animate Joint for other types.')
            if step.id not in graph.results:
                raise ValueError('Resolve or suppress the unavailable joints before animating the model.')
            endpoint = _Endpoint(graph, step, 'move')
            mechanisms.append(AssemblyMechanism(step.name, (step,), (endpoint,)))
        self.mechanisms = tuple(mechanisms)
        self.pose_order = tuple(feature.id for mech in self.mechanisms for feature in mech.features)
        self.serial = any(feature.parameters.get(SERIAL_PARENT) for mech in self.mechanisms for feature in mech.features)
        self.groups = tuple(endpoint.indices for mech in self.mechanisms for endpoint in mech.endpoints)
        flat = tuple(index for group in self.groups for index in group)
        if not self.groups or not all(self.groups) or len(flat) != len(set(flat)):
            raise ValueError('Animate Model needs solved joints with distinct moving body groups.')
        self.initial = tuple(mech.initial for mech in self.mechanisms)
        choices = tuple(self.drivers(mechanism) for mechanism in self.mechanisms)
        self.default_drivers = tuple(items[0] if items else None for items in choices)
        if not allow_stationary and not any(driver is not None for driver in self.default_drivers):
            raise ValueError('No solved joint has a nonzero animation range.')

    @staticmethod
    def drivers(mechanism):
        result = []
        for driver in range(len(mechanism.endpoints)):
            axis = mechanism.axis(driver)
            if axis.maximum - axis.minimum > 1.e-8:
                result.append(driver)
        return tuple(result)

    def _checked_poses(self, poses):
        if not isinstance(poses, (tuple, list)) or len(poses) != len(self.mechanisms):
            raise ValueError('The assembly preview pose does not match the reviewed mechanisms.')
        checked = []
        for mechanism, pose in zip(self.mechanisms, poses, strict=True):
            if (not isinstance(pose, (tuple, list)) or len(pose) != len(mechanism.endpoints)
                    or any(type(value) not in (int, float) or not isfinite(value) for value in pose)):
                raise ValueError('The assembly preview pose does not match the reviewed mechanisms.')
            for endpoint, value in zip(mechanism.endpoints, pose, strict=True):
                low, high = endpoint.bounds()
                if not low - 1.e-9 <= value <= high + 1.e-9:
                    raise ValueError('A reviewed assembly coordinate is outside its joint limits.')
            checked.append(tuple(float(value) for value in pose))
        return tuple(checked)

    def coordinates(self, poses):
        """Return world transforms from the committed pose for every group."""
        poses = self._checked_poses(poses)
        transforms = tuple(transform for mechanism, pose in zip(self.mechanisms, poses, strict=True)
                           for transform in mechanism.transforms(pose))
        if self.serial:
            world = composed_locations(self.timeline, dict(zip(self.pose_order, transforms, strict=True)))
            transforms = tuple(world[identity] for identity in self.pose_order)
        return transforms

    def frame(self, elapsed, drivers):
        poses = tuple(mechanism.pose_at(elapsed, driver)
                      for mechanism, driver in zip(self.mechanisms, drivers, strict=True))
        return self.coordinates(poses), poses

    def manual_pose(self, drivers, values):
        result = tuple(mechanism.manual_pose(driver, value)
                       for mechanism, driver, value in zip(self.mechanisms, drivers, values, strict=True))
        self.coordinates(result)
        return result

    def capture(self, graph, poses):
        """Rebuild the reviewed frame once as one undoable motion change."""
        if graph is not self.graph or graph.to_data() != self.revision:
            raise ValueError('The model changed. Reopen Animate Model.')
        poses = self._checked_poses(poses)
        transforms = self.coordinates(poses)
        changes = {}
        for mechanism, pose in zip(self.mechanisms, poses, strict=True):
            for feature, endpoint, value in zip(mechanism.features, mechanism.endpoints, pose, strict=True):
                low, high = endpoint.bounds()
                # Suppress only float roundoff at an inclusive limit already
                # certified by the preview; never clip an out-of-range pose.
                value = min(high, max(low, value))
                if abs(value - endpoint.initial) <= 1.e-10:
                    continue
                args = {**feature.parameters, endpoint.coordinate: value}
                (slider_arguments if endpoint.linear else revolute_arguments)(args)
                changes[feature.id] = replace(feature, parameters=args)
        if not changes:
            return graph
        candidate = graph.replacing_many(changes)
        for step in self.timeline:
            if step.id in graph.results and step.id not in candidate.results:
                raise ValueError(f'{step.name} would become unavailable: {candidate.blocked.get(step.id, "rebuild failed")}')
        names = graph.body_names[graph.latest_solid_id]
        if candidate.latest_solid is None or names != candidate.body_names[candidate.latest_solid_id]:
            raise ValueError('Capture Position could not preserve the assembly bodies.')
        old, new = graph.latest_solid.solids(), candidate.latest_solid.solids()
        by_index = {i: transform for members, transform in zip(self.groups, transforms, strict=True) for i in members}
        if len(old) != len(new):
            raise ValueError('Capture Position could not preserve the assembly bodies.')
        for i, (body, rebuilt) in enumerate(zip(old, new, strict=True)):
            if i not in by_index:
                verified = body.is_same(rebuilt)
            else:
                expected = body.moved(by_index[i])
                a, b = cad.Plane(expected.location), cad.Plane(rebuilt.location)
                verified = (body.wrapped.IsPartner(rebuilt.wrapped)
                            and (a.origin - b.origin).length <= 1.e-7
                            and (a.x_dir - b.x_dir).length <= 1.e-8 and (a.z_dir - b.z_dir).length <= 1.e-8)
            if not verified:
                raise ValueError('The captured CAD pose did not match the reviewed animation frame.')
        return candidate

    def focused_drivers(self, *, joint=None, link=None):
        """Hold every unrelated coordinate, not the world positions of descendants."""
        chosen = []
        for mechanism in self.mechanisms:
            driver = None
            if joint is not None:
                driver = next((i for i in self.drivers(mechanism)
                               if mechanism.features[i].id == joint), None)
            elif link is not None and mechanism.link is not None and mechanism.link.step_id == link:
                driver = next(iter(self.drivers(mechanism)), None)
            chosen.append(driver)
        if all(value is None for value in chosen):
            raise ValueError('The selected assembly mechanism has no nonzero preview range.')
        return tuple(chosen)
