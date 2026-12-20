"""Read-only coloring of solid bodies with proven component membership."""

from collections import Counter

from UI.model.component_graph import component_occurrence_projection
from UI.model.timeline_component_scope import component_color


def component_display_colors(graph, body_names, body_count):
    """Use occurrence identity, not feature order, body labels or selected rows."""
    if graph is None or len(body_names) != body_count:
        return {}
    records, _, ownership = component_occurrence_projection(graph)
    allowed = {record.occurrence.identity for record in records.values()}
    counts = Counter(body_names)
    return {index: component_color(occurrence)
            for index, name in enumerate(body_names)
            if name is not None and counts[name] == 1
            and (occurrence := ownership.get(name)) in allowed}
