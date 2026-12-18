"""Independent fixture for component export and occurrence identity checks."""
from UI.model.component_graph import component_occurrence_projection, new_component_parameters
from UI.model.feature_graph import Feature, FeatureGraph


def design():
    features = []
    for x in (0., 12., 28.):
        features.append(Feature.create('Block', 'primitive', {'type': 'box', 'dimensions': [3., 4., 5.],
                                                              'position': [x, 0., 0.]},
                                       features[-1].id if features else None))
    base = FeatureGraph(features)
    solid = base.latest_solid_id
    names = base.body_names[solid]
    component = Feature.create('Two blocks', 'component_create', new_component_parameters('Two blocks'))
    transfer = Feature.create('Own two blocks', 'component_assign',
                              {'body_ids': [names[0], names[2]], 'destination': component.id}, solid)
    graph = base.inserting(len(base.features), [component, transfer])
    records, _, _ = component_occurrence_projection(graph)
    return graph, records[component.id].occurrence.identity, component.id
