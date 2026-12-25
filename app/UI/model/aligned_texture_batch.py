"""Plan a world-aligned texture copy to an exact selection before publishing it."""

from UI.model.face_appearance import validate_face_appearances
from UI.model.texture_assignments import aligned_texture_recipe, texture_assignments


MAX_ALIGNED_TARGETS = 16


def plan_aligned_texture_batch(index, entries, source_key, targets, *, hidden_bodies=(), replace_existing=False):
    if type(replace_existing) is not bool:
        raise ValueError('Invalid texture replacement choice.')
    targets = tuple(targets)
    if (not 2 <= len(targets) <= MAX_ALIGNED_TARGETS or any(type(face) is not int for face in targets)
            or len(set(targets)) != len(targets)):
        raise ValueError('Select from two to sixteen different target faces for aligned texture copying.')
    records = validate_face_appearances(entries)
    assignments = texture_assignments(index, records)
    assignment = next((row for row in assignments if row.key == source_key), None)
    if assignment is None:
        raise ValueError('The selected texture assignment is no longer in this design.')
    occupied = {item.face for item in assignments if item.face is not None}
    if not replace_existing and occupied.intersection(targets):
        raise ValueError('At least one target face already has an image or pattern.')
    # Resolve every member before preparing any change; neither a hidden face
    # nor an unsupported chart silently disappears from the selected batch.
    planned = tuple((face, aligned_texture_recipe(index, assignment, face, hidden_bodies)) for face in sorted(targets))
    return records, assignment.face, planned


def prepare_aligned_texture_batch(index, entries, source_key, targets, *, hidden_bodies=(), replace_existing=False):
    records, source, planned = plan_aligned_texture_batch(
        index, entries, source_key, targets, hidden_bodies=hidden_bodies, replace_existing=replace_existing,
    )
    for face, recipe in planned:
        records = index.edit_pattern(records, (face,), recipe)
    return records, (source, *(face for face, _ in planned))
