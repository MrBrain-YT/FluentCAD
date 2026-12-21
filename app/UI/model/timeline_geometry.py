"""Find visible faces produced by selected Timeline steps.

Use OCC topological identity, not volume, index equality, or approximate
geometry. When a later operation replaces a face, an earlier step must not
claim the replacement unless an ancestry system explicitly proves it.
"""

from OCP.TopTools import TopTools_IndexedMapOfShape


def timeline_face_ids(graph, feature_ids):
    """Return canonical face indices into the current aggregate's CAD mesh.

    A selected result can be an aggregate containing many older bodies.
    Subtract the preceding solid's faces before intersecting with the current
    solid. Union the surviving faces for multiple selected operations.
    """
    identities = frozenset(feature_ids)
    if not identities:
        return frozenset()
    current_id = graph.latest_solid_id
    if current_id is None:
        return frozenset()
    claimed = TopTools_IndexedMapOfShape()
    features = graph.features
    for row, feature in enumerate(features, 1):
        if feature.id not in identities or feature.suppressed or feature.id in graph.blocked:
            continue
        if graph.solid_id_at(row) != feature.id:
            continue
        result = graph.results[feature.id]
        previous_id = graph.solid_id_at(row - 1)
        prior = TopTools_IndexedMapOfShape()
        if previous_id is not None:
            for face in graph.results[previous_id].faces():
                prior.Add(face.wrapped)
        for face in result.faces():
            if not prior.Contains(face.wrapped):
                claimed.Add(face.wrapped)
    if claimed.IsEmpty():
        return frozenset()
    return frozenset(index for index, face in enumerate(graph.results[current_id].faces())
                     if claimed.Contains(face.wrapped))
