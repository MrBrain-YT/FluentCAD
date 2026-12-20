"""One display-only playback plan for disjoint scalar assembly mechanisms."""

from dataclasses import dataclass

from UI.model.component_contact import active_contact_settings
from UI.model.component_graph import MOTION_JOINT_KINDS
from UI.model.joint_animation import MotionAxis
from UI.model.linked_joint_animation import LinkedJointMotion, _Endpoint
from UI.model.rigid_joint import MOTION_LINK_KIND, SCALAR_MOTION_KINDS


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

    def __init__(self, graph):
        _, contact = active_contact_settings(graph.features, graph.results)
        if contact.mode != 'off' or any(step.kind == 'tangent_slider_relationship' and not step.suppressed
                                       for step in graph.features):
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
        for step in graph.features:
            if step.suppressed or step.id in covered or step.kind not in MOTION_JOINT_KINDS:
                continue
            if step.kind not in SCALAR_MOTION_KINDS:
                raise ValueError('Animate Model supports Revolute and Slider joints. Use Animate Joint for other types.')
            if step.id not in graph.results:
                raise ValueError('Resolve or suppress the unavailable joints before animating the model.')
            endpoint = _Endpoint(graph, step, 'move')
            mechanisms.append(AssemblyMechanism(step.name, (step,), (endpoint,)))
        self.mechanisms = tuple(mechanisms)
        self.groups = tuple(endpoint.indices for mech in self.mechanisms for endpoint in mech.endpoints)
        flat = tuple(index for group in self.groups for index in group)
        if not self.groups or not all(self.groups) or len(flat) != len(set(flat)):
            raise ValueError('Animate Model needs solved joints with distinct moving body groups.')
        self.initial = tuple(mech.initial for mech in self.mechanisms)
        choices = tuple(self.drivers(mechanism) for mechanism in self.mechanisms)
        self.default_drivers = tuple(items[0] if items else None for items in choices)
        if not any(driver is not None for driver in self.default_drivers):
            raise ValueError('No solved joint has a nonzero animation range.')

    @staticmethod
    def drivers(mechanism):
        result = []
        for driver in range(len(mechanism.endpoints)):
            axis = mechanism.axis(driver)
            if axis.maximum - axis.minimum > 1.e-8:
                result.append(driver)
        return tuple(result)

    def frame(self, elapsed, drivers):
        poses, transforms = [], []
        for mechanism, driver in zip(self.mechanisms, drivers, strict=True):
            pose = mechanism.pose_at(elapsed, driver)
            poses.append(pose)
            transforms.extend(mechanism.transforms(pose))
        return tuple(transforms), tuple(poses)
