"""Whole-sketch extrusion keeps glyph ink, not the holes inside letters."""
import json


def _text_anchors_only(key):
    try:
        labels, _ = json.loads(key)
        labels = [json.loads(token) for token in labels]
        if labels and all(isinstance(item, list) and len(item) == 4 and item[0] == 'text' for item in labels):
            return frozenset(item[1] for item in labels if isinstance(item[1], str))
    except (TypeError, ValueError):
        pass
    return frozenset()


def _bounds_intersect(a, b):
    return all(min(high_a, high_b) >= max(low_a, low_b) - 1e-6
               for high_a, high_b, low_a, low_b in zip(a.max, b.max, a.min, b.min, strict=True))


def whole_sketch_extrude_indices(sketch):
    """Classify text-only regions by exact overlap with the actual glyph faces.

    A profile bounded by text and authored geometry remains user geometry.
    Separately picked counters remain available on the canvas. No outline
    orientation, tessellation or bounding box alone can prove this decision.
    """
    ink, known_anchors = [], set()
    for entity, tool in zip(sketch.entities, sketch.tools):
        if entity.get('type') != 'text' or getattr(tool, 'is_construction', False):
            continue
        anchor = entity.get('center')
        shape = getattr(tool, 'shape', None)
        if isinstance(anchor, str) and shape is not None and (faces := tuple(shape.faces())):
            known_anchors.add(anchor)
            ink.extend((face.bounding_box(), face) for face in faces)
    if not ink:
        return tuple(range(len(sketch.profiles)))
    selected = []
    for index, profile in enumerate(sketch.profiles):
        key = sketch.profile_keys[index] if index < len(sketch.profile_keys) else None
        anchors = _text_anchors_only(key)
        if not anchors or not anchors.issubset(known_anchors):
            selected.append(index)
            continue
        bounds = profile.bounding_box()
        tolerance = max(1e-8, profile.area * 1e-7)
        for other_bounds, face in ink:
            if not _bounds_intersect(bounds, other_bounds):
                continue
            common = profile.intersect(face)
            if common is not None and sum(part.area for part in common.faces()) > tolerance:
                selected.append(index)
                break
    return tuple(selected)
