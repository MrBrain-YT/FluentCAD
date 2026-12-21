"""Plan assignment of named B-rep bodies without moving their geometry."""

from collections import Counter
from dataclasses import dataclass

from UI.model.component_graph import EXTERNAL_KIND, component_projection
from UI.model.component_ground import guard_grounded_assignment
from UI.model.component_pin import guard_pinned_assignment
from UI.model.feature_graph import Feature


@dataclass(frozen=True)
class OwnershipDestination:
    creation: str | None
    occurrence: str | None
    definition: str | None
    label: str


@dataclass(frozen=True)
class BodyOwnershipTransfer:
    graph: object
    solid: object
    results: object
    source: str
    bodies: tuple[str, ...]
    owners: tuple[str | None, ...]
    destinations: tuple[OwnershipDestination, ...]

    def current(self, graph, solid):
        return graph is self.graph and solid is self.solid and graph.results is self.results

    def destination(self, occurrence):
        return next((row for row in self.destinations if row.occurrence == occurrence), None)

    def changes(self, destination):
        return destination in self.destinations and any(owner != destination.definition for owner in self.owners)

    def candidate(self, destination):
        if not self.current(self.graph, self.graph.latest_solid):
            raise ValueError('The design changed. Start the body transfer again.')
        if not self.changes(destination):
            return None
        feature = Feature.create('Move to Component', 'component_assign', {
            'body_ids': list(self.bodies), 'destination': destination.creation,
        }, self.source)
        candidate = self.graph.inserting(len(self.graph.features), (feature,))
        if feature.id not in candidate.results or candidate.latest_solid is not self.solid:
            raise ValueError(candidate.blocked.get(feature.id, 'Component assignment is unavailable.'))
        return candidate


def prepare_body_ownership_transfer(graph, solid, indices):
    if graph is None or solid is None or graph.latest_solid is not solid:
        raise ValueError('Select a parametric solid body first.')
    if not indices:
        raise ValueError('Select bodies with unique parametric identities. Ambiguous bodies cannot be transferred.')
    source = graph.latest_solid_id
    names = graph.body_names.get(source, ())
    name_counts = Counter(names)
    if (len(names) != len(solid.solids()) or len(set(indices)) != len(indices)
            or any(type(index) is not int or not 0 <= index < len(names)
                   or names[index] is None or name_counts[names[index]] != 1 for index in indices)):
        raise ValueError('Select bodies with unique parametric identities. Ambiguous bodies cannot be transferred.')
    records, owners = component_projection(graph)
    if not records:
        raise ValueError('Create a component first.')
    bodies = tuple(names[index] for index in sorted(indices))
    owned = tuple(owners.get(body) for body in bodies)
    features = graph.features
    by_id = {feature.id: feature for feature in features}
    counts = Counter(record.definition.identity for record in records.values())
    external = {record.definition.identity for key, record in records.items()
                if by_id[key].kind == EXTERNAL_KIND}
    if any(counts[owner] > 1 or owner in external for owner in owned):
        raise ValueError('Linked components cannot transfer individual bodies in this Timeline position.')
    guard_grounded_assignment(features, graph.results, bodies, None)
    guard_pinned_assignment(features, graph.results, bodies, None)
    destinations = [OwnershipDestination(None, None, None, 'Root (unassigned bodies)')]
    for index, (identity, record) in enumerate(records.items(), 1):
        definition, occurrence = record.definition, record.occurrence
        if counts[definition.identity] != 1 or definition.identity in external:
            continue
        try:
            guard_grounded_assignment(features, graph.results, bodies, identity)
            guard_pinned_assignment(features, graph.results, bodies, identity)
        except ValueError:
            continue
        destinations.append(OwnershipDestination(identity, occurrence.identity, definition.identity,
                                                 f'{index}. {definition.name}'))
    return BodyOwnershipTransfer(graph, solid, graph.results, source, bodies, owned, tuple(destinations))
