"""Project solved assembly relationships onto their actual participant bodies."""

from collections import Counter, defaultdict
from dataclasses import dataclass

import build123d as cad

from UI.model.component_graph import ASSEMBLY_JOINT_KINDS, RIGID_GROUP_KIND, component_occurrence_projection
from UI.model.joint_origin import JointOrigin, live_joint_frame
from UI.model.rigid_joint import _pose_owner


@dataclass(frozen=True)
class JointEndpoint:
    origin: str
    label: str
    occurrence: str | None
    bodies: tuple[int, ...]
    frame: cad.Plane


@dataclass(frozen=True)
class JointRelationship:
    identity: str
    kind: str
    name: str
    state: str
    error: str
    endpoints: tuple[JointEndpoint, ...]

    @property
    def bodies(self):
        return tuple(sorted({body for endpoint in self.endpoints for body in endpoint.bodies}))


def describe_joint_relationships(graph):
    if graph is None:
        return {}
    features = graph.features
    joints = tuple(step for step in features if step.kind in ASSEMBLY_JOINT_KINDS)
    if not joints:
        return {}
    by_id = {step.id: step for step in features}
    names = graph.body_names.get(graph.latest_solid_id, ())
    counts = Counter(names)
    complete = graph.latest_solid is not None and len(names) == len(graph.latest_solid.solids())
    indices = ({name: index for index, name in enumerate(names) if name is not None and counts[name] == 1}
               if complete else {})
    creations, _, owners = component_occurrence_projection(graph)
    labels = {item.occurrence.identity: item.definition.name for item in creations.values()}
    members = defaultdict(set)
    for name in names:
        owner = owners.get(name)
        if owner in labels:
            members[owner].add(name)

    def endpoint(origin_id, reviewed=None):
        origin = graph.results.get(origin_id)
        if not isinstance(origin, JointOrigin):
            raise ValueError('A joint endpoint no longer has a native origin.')
        occurrence, related = _pose_owner(origin)
        body_ids = members[occurrence] if occurrence is not None else related
        if occurrence is not None and occurrence not in labels:
            raise ValueError('A joint participant is no longer available in this assembly.')
        if reviewed is not None and (reviewed['occurrence'] != occurrence or set(reviewed['members']) != body_ids):
            raise ValueError('A joint participant no longer has exactly the reviewed bodies.')
        if (not related <= body_ids or not body_ids or not body_ids <= indices.keys()
                or any(owners.get(body) != occurrence for body in body_ids)):
            raise ValueError('A joint participant does not have unambiguous active bodies.')
        frame = live_joint_frame(graph, origin_id)
        if frame is None:
            raise ValueError('A joint origin cannot be placed in the latest result.')
        return JointEndpoint(origin_id, labels.get(occurrence, by_id[origin_id].name), occurrence,
                             tuple(sorted(indices[body] for body in body_ids)), frame)

    rows = {}
    for step in joints:
        state = 'suppressed' if step.suppressed else 'solved' if step.id in graph.results else 'blocked'
        error, endpoints = str(graph.blocked.get(step.id, '')), ()
        if state == 'solved':
            try:
                args = step.parameters
                if step.kind == RIGID_GROUP_KIND:
                    endpoints = tuple(endpoint(entry['origin'], entry) for entry in (args['anchor'], *args['movers']))
                else:
                    endpoints = (endpoint(args['stationary']), endpoint(args['moving'], args))
            except (ValueError, RuntimeError, KeyError) as exc:
                # Keep the authored row but never guess a frame or unrelated body.
                error = str(exc)
        rows[step.id] = JointRelationship(step.id, step.kind, step.name, state, error, endpoints)
    return rows
