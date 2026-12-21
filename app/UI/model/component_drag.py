"""Plan a free viewport drag using ordinary, replayable component placement."""

from dataclasses import dataclass

from UI.model.component_contact import contact_plan
from UI.model.component_graph import ASSEMBLY_JOINT_KINDS
from UI.model.component_placement import (
    PLACEMENT_KIND, _offset_vector, has_offset, prepare_placement, prepare_position_set,
)
from UI.model.feature_graph import Feature


@dataclass(frozen=True)
class ComponentDragPlan:
    graph: object
    creation_id: str
    occurrence: str
    indices: tuple[int, ...]
    contact: object

    def displayed_offset(self, requested):
        requested = _offset_vector(requested)
        if not has_offset(requested):
            return (0., 0., 0.)
        return requested if self.contact is None else self.contact.resolve(requested).displacement

    def candidate(self, requested):
        if not has_offset(requested):
            return None
        source, arguments = prepare_placement(self.graph, self.creation_id, requested)
        step = Feature.create('Capture Position', PLACEMENT_KIND, arguments, source)
        candidate = self.graph.inserting(len(self.graph.features), (step,))
        if step.id not in candidate.results:
            raise ValueError(candidate.blocked.get(step.id, 'The component placement is unavailable.'))
        return candidate


def prepare_component_drag(graph, occurrence):
    features = graph.features
    # Free translation is not a joint solver. A seemingly independent body
    # may be a participant via a group or linkage, so do not break relations.
    if any(step.kind in ASSEMBLY_JOINT_KINDS and not step.suppressed for step in features):
        raise ValueError('Free drag is unavailable in designs with active assembly relationships.')
    prepared = prepare_position_set(graph, (occurrence,), allow_single=True)
    member, = prepared.members
    contact = contact_plan(features, graph.results, graph.latest_solid,
                           graph.body_names[prepared.source], member.creation_id)
    return ComponentDragPlan(graph, member.creation_id, occurrence, member.indices, contact)
