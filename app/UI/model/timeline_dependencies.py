"""Read-only dependencies between explicit feature references in Timeline."""
from collections import deque
from dataclasses import dataclass

from UI.model.feature_graph import feature_dependencies


@dataclass(frozen=True)
class RelatedFeature:
    identity: str
    name: str
    kind: str
    row: int
    distance: int


@dataclass(frozen=True)
class TimelineDependencies:
    feature: RelatedFeature
    inputs: tuple[RelatedFeature, ...]
    consumers: tuple[RelatedFeature, ...]


def describe_timeline_dependencies(graph, feature_id):
    """Build the adjacency maps once; keep direct relations ahead of transitive ones."""
    features = graph.features
    by_id = {feature.id: (index, feature) for index, feature in enumerate(features, 1)}
    if feature_id not in by_id:
        raise ValueError('The selected timeline feature no longer exists.')
    inputs = {feature.id: feature_dependencies(feature) & by_id.keys() for feature in features}
    consumers = {feature.id: set() for feature in features}
    for owner, sources in inputs.items():
        for source in sources:
            consumers[source].add(owner)

    def related(identity, distance):
        index, item = by_id[identity]
        return RelatedFeature(identity, item.name, item.kind, index, distance)

    def walk(edges):
        distances = {feature_id: 0}
        queue = deque([feature_id])
        while queue:
            current = queue.popleft()
            for item in edges[current]:
                if item not in distances:
                    distances[item] = distances[current] + 1
                    queue.append(item)
        distances.pop(feature_id)
        return tuple(sorted((related(identity, distance) for identity, distance in distances.items()),
                            key=lambda related: (related.distance, related.row)))

    return TimelineDependencies(related(feature_id, 0), walk(inputs), walk(consumers))
