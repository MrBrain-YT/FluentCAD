"""Recompute active linked drawing projections without rebuilding the model."""
from UI.model.drawing_base_view import rebuild_drawing_base_view
from UI.model.drawing_projected_view import rebuild_projected_view
from UI.model.drawing_section_view import rebuild_section_view
from UI.model.drawing_detail_view import rebuild_detail_view
from UI.model.drawing_dimensions import DRAWING_DIMENSIONS_KIND, rebuild_overall_dimensions


_CHILDREN = {
    'drawing_projected_view': rebuild_projected_view,
    'drawing_section_view': rebuild_section_view,
    'drawing_detail_view': rebuild_detail_view,
}


def refreshed_drawing_results(graph):
    """Build every active view against its exact saved source, as one transaction."""
    replacements = {}
    bases = {}
    for feature in graph.features:
        if feature.suppressed or feature.id not in graph.results:
            continue
        if feature.kind == 'drawing_base_view':
            source = graph.results.get(feature.input_id)
            if source is None:
                raise ValueError(f'{feature.name}: the source body is unavailable.')
            replacements[feature.id] = rebuild_drawing_base_view(
                source, graph.body_names.get(feature.input_id, ()), feature.parameters)
            bases[feature.id] = feature
        elif feature.kind == DRAWING_DIMENSIONS_KIND:
            replacements[feature.id] = rebuild_overall_dimensions(replacements.get(feature.input_id), feature.parameters)
        elif (build := _CHILDREN.get(feature.kind)) is not None:
            parent = bases.get(feature.input_id)
            if parent is None:
                raise ValueError(f'{feature.name}: the base drawing view is unavailable.')
            replacements[feature.id] = build(
                replacements[parent.id], graph.results.get(parent.input_id),
                graph.body_names.get(parent.input_id, ()), feature.parameters)
    return replacements
