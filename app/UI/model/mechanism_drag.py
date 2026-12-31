"""Drive assembly coordinates from a picked body without translating its B-rep."""
from math import cos, radians, sin

import numpy as np

from UI.model.assembly_animation import AssemblyMotion
from UI.model.component_contact import active_contact_settings
from UI.model.component_graph import MOTION_JOINT_KINDS, SLIDER_JOINT_KIND
from UI.model.component_pin import guard_pinned_body_move
from UI.model.rigid_joint import SCALAR_MOTION_KINDS
from UI.model.serial_joint import SERIAL_PARENT
from UI.model.tangent_relationship import TANGENT_KIND


class JointChainDrag:
    """One coordinate per independent mechanism on the picked body's support path."""

    def __init__(self, graph, body_index):
        self.graph = graph
        self.motion = motion = AssemblyMotion(graph, scalar_only=True)
        self.groups = motion.groups
        self.target = next(i for i, group in enumerate(self.groups) if body_index in group)
        by_joint = {step.id: (i, j, step, endpoint)
                    for i, mech in enumerate(motion.mechanisms)
                    for j, (step, endpoint) in enumerate(zip(mech.features, mech.endpoints, strict=True))}
        # A child inherits its support transform. A link may drive two of
        # these joints, but it introduces only one independent coordinate.
        self.chain = []
        self.drivers = {}
        key = motion.pose_order[self.target]
        while key is not None:
            i, j, step, endpoint = by_joint[key]
            if j in motion.drivers(motion.mechanisms[i]):
                self.drivers.setdefault(i, j)
            frame = endpoint.stationary
            direction = np.array(tuple(frame.z_dir))
            x, y, z = direction
            cross = np.array([[0., -z, y], [z, 0., -x], [-y, x, 0.]])
            self.chain.append((i, j, endpoint, np.array(tuple(frame.origin)), direction, cross))
            key = step.parameters.get(SERIAL_PARENT)
        if not self.drivers:
            raise ValueError('No solved joint has a nonzero animation range.')
        self.initial = tuple(motion.initial[i][j] for i, j in self.drivers.items())
        self.bounds = tuple(motion.mechanisms[i].manual_range(j) for i, j in self.drivers.items())
        self.angular = tuple(not motion.mechanisms[i].endpoints[j].linear for i, j in self.drivers.items())
        self.periodic = tuple(angular and motion.mechanisms[i].link is None
                              and not any(motion.mechanisms[i].endpoints[j].has_limit(k) for k in (0, 1))
                              for angular, (i, j) in zip(self.angular, self.drivers.items(), strict=True))
        affected = {s.id for i in self.drivers for s in motion.mechanisms[i].features}
        for step in motion.timeline:
            if step.parameters.get(SERIAL_PARENT) in affected:
                affected.add(step.id)
        self.moving = tuple(i for i, identity in enumerate(motion.pose_order) if identity in affected)

    def pose(self, values):
        result = list(self.motion.initial)
        for (i, j), value in zip(self.drivers.items(), values, strict=True):
            result[i] = self.motion.mechanisms[i].manual_pose(j, float(value))
        return tuple(result)

    def point(self, values, anchor):
        # Cheap point-only evaluation for the screen-space solver. Apply the
        # innermost delta first. Rendering and commit use the native poses.
        poses = self.pose(values)
        point = anchor
        for i, j, endpoint, pivot, axis, cross in self.chain:
            delta = poses[i][j] - endpoint.initial
            if endpoint.linear:
                point = point + axis * delta
            else:
                theta = radians(delta)
                radial = point - pivot
                tangent = cross @ radial
                point = point + sin(theta) * tangent + (1. - cos(theta)) * (cross @ tangent)
        return point

    def coordinates(self, values):
        return self.motion.coordinates(self.pose(values))

    def capture(self, values):
        return self.motion.capture(self.graph, self.pose(values))


class ContactSliderDrag:
    """Solve the cursor along the travel axis, then apply the native contact stop."""

    def __init__(self, graph, feature):
        from UI.model.slider_contact_drive import SliderContactDrive
        self.graph = graph
        self.drive = drive = SliderContactDrive(graph, feature.id)
        self.initial = (drive.initial,)
        self.bounds = (drive.review_bounds,)
        self.angular = self.periodic = (False,)
        self.target = 0
        self.groups = (drive.indices,)
        self.axis = np.array(drive.axis)

    def point(self, values, anchor):
        return anchor + (values[0] - self.initial[0]) * self.axis

    def coordinates(self, values):
        return (self.drive.review(values[0]).location,)

    def capture(self, values):
        return self.drive.capture(self.graph, self.drive.review(values[0]))


def prepare_mechanism_drag(graph, body_index, *, allow_free=True):
    features = graph.features
    names = graph.body_names[graph.latest_solid_id]
    if not 0 <= body_index < len(names):
        return None
    member = names[body_index]
    joints = [step for step in features if not step.suppressed
              and step.kind in MOTION_JOINT_KINDS and member in step.parameters.get('members', ())]
    tangent = next((step for step in features if step.kind == TANGENT_KIND and not step.suppressed), None)
    if len(joints) > 1:
        return None
    if not joints:
        from UI.model.rigid_group_drag import build_plan
        plan = build_plan(graph, body_index)
        if plan is not None and not allow_free and not plan.constrained:
            return None
    elif joints[0].kind not in SCALAR_MOTION_KINDS:
        from UI.model.multiaxis_drag import build_plan
        plan = build_plan(graph, body_index)
    elif tangent is not None:
        from UI.model.tangent_canvas_drag import TangentDrag
        plan = TangentDrag(graph, tangent, body_index)
    elif active_contact_settings(features, graph.results)[1].mode != 'off':
        if joints[0].kind != SLIDER_JOINT_KIND:
            return None
        plan = ContactSliderDrag(graph, joints[0])
    else:
        plan = JointChainDrag(graph, body_index)
    if plan is not None:
        moving = getattr(plan, 'moving', range(len(plan.groups)))
        guard_pinned_body_move(features, graph.results, names,
                               [slot for i in moving for slot in plan.groups[i]])
    return plan
