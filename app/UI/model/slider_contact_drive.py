"""Review one independent slider along its native axis against active contact sets."""

from dataclasses import dataclass
from math import dist

import build123d as cad

from UI.model.component_contact import active_contact_settings, contact_plan
from UI.model.component_graph import SLIDER_JOINT_KIND
from UI.model.linked_joint_animation import _Endpoint
from UI.model.motion_link import active_endpoint_link
from UI.model.rigid_joint import drive_slider_joint
from UI.model.serial_joint import parent_id, serial_roles

UNSUPPORTED = 'Contact drive requires one independent Slider without Motion Links, following joints, or Slider Tangency.'
MAX_REVIEW_TRAVEL = 1.e6
POSE_MISMATCH = 'The rebuilt Slider did not match the reviewed contact position.'


def offers_slider_contact_drive(graph, feature):
    # Keep menu creation cheap. The command certifies the BRep on open.
    if graph is None or feature is None or feature.kind != SLIDER_JOINT_KIND or feature.id not in graph.results:
        return False
    try:
        _, policy = active_contact_settings(graph.features, graph.results)
    except ValueError:
        return False
    return policy.mode == 'all' or (policy.mode == 'sets' and any(
        feature.parameters.get('component') in row.components for row in policy.sets))


@dataclass(frozen=True)
class SliderContactPosition:
    requested: float
    reached: float
    displacement: tuple[float, float, float]
    blocker: str | None

    @property
    def location(self):
        return cad.Pos(*self.displacement)


class SliderContactDrive:
    """Sweep certified solids from the current committed pose, not their authored zero pose."""

    def __init__(self, graph, identity):
        feature = graph.feature_step(identity)
        if feature is None or feature.kind != SLIDER_JOINT_KIND or identity not in graph.results:
            raise ValueError('Select one active solved Slider.')
        if (parent_id(feature.parameters) is not None or identity in serial_roles(graph.features) or active_endpoint_link(graph, identity) is not None
                or any(step.kind == 'tangent_slider_relationship' and not step.suppressed
                       for step in graph.features)):
            raise ValueError(UNSUPPORTED)
        self.graph = graph
        self.revision = graph.to_data()
        self.identity = identity
        endpoint = _Endpoint(graph, feature, 'travel')
        self.initial, self.bounds, self.indices = endpoint.initial, endpoint.bounds(), endpoint.indices
        low, high = self.bounds
        self.review_bounds = (max(low, self.initial - MAX_REVIEW_TRAVEL),
                              min(high, self.initial + MAX_REVIEW_TRAVEL))
        self.axis = tuple(endpoint.stationary.z_dir)
        self.names = graph.body_names[graph.latest_solid_id]
        self.contact = contact_plan(graph.features, graph.results, graph.latest_solid,
                                    self.names, feature.parameters['component'])
        if self.contact is None or not self.contact.obstacles:
            raise ValueError('Enable a contact set with this Slider’s component and at least one obstacle.')

    def review(self, request):
        low, high = self.bounds
        if type(request) not in (int, float) or not low <= request <= high:
            raise ValueError('Enter a Slider position within its saved limits.')
        delta = float(request) - self.initial
        if not self.review_bounds[0] <= request <= self.review_bounds[1]:
            raise ValueError('Contact drive can review at most 1,000,000 mm of travel at a time.')
        motion = self.contact.resolve(tuple(value * delta for value in self.axis))
        if motion.blocker is None:
            reached = float(request)
        else:
            projected = sum(a * b for a, b in zip(motion.displacement, self.axis, strict=True))
            delta = max(min(delta, 0.), min(max(delta, 0.), projected))
            reached = min(high, max(low, self.initial + delta))
        displacement = tuple(value * (reached - self.initial) for value in self.axis)
        if dist(displacement, motion.displacement) > 1.e-7:
            raise ValueError(POSE_MISMATCH)
        return SliderContactPosition(float(request), reached, displacement, motion.blocker)

    def range_review(self):
        # Independent sweeps from the committed position, never a round trip.
        return tuple(self.review(target) for target in self.review_bounds)

    def capture(self, graph, review):
        if graph is not self.graph or graph.to_data() != self.revision:
            raise ValueError('The assembly changed. Reopen Contact Drive.')
        if not isinstance(review, SliderContactPosition) or self.review(review.requested) != review:
            raise ValueError(POSE_MISMATCH)
        if abs(review.reached - self.initial) <= 1.e-10:
            return graph
        candidate = drive_slider_joint(graph, self.identity, review.reached)
        if (candidate.latest_solid is None or candidate.body_names.get(candidate.latest_solid_id) != self.names
                or any(identity not in candidate.results for identity in graph.results)):
            raise ValueError(POSE_MISMATCH)
        before, after = graph.latest_solid.solids(), candidate.latest_solid.solids()
        if len(before) != len(after):
            raise ValueError(POSE_MISMATCH)
        for index, (old, new) in enumerate(zip(before, after, strict=True)):
            expected = old.moved(review.location) if index in self.indices else old
            a, b = cad.Plane(expected.location), cad.Plane(new.location)
            if (not old.wrapped.IsPartner(new.wrapped) or (a.origin - b.origin).length > 1.e-7
                    or (a.x_dir - b.x_dir).length > 1.e-8 or (a.z_dir - b.z_dir).length > 1.e-8):
                raise ValueError(POSE_MISMATCH)
        return candidate
