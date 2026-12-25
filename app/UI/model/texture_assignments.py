"""Review and move drafted appearance textures without changing colors or faces."""

from dataclasses import dataclass

from UI.model.coplanar_texture_transfer import aligned_coplanar_texture
from UI.model.fold_texture_transfer import texture_across_straight_fold
from UI.model.face_appearance import validate_face_appearances


@dataclass(frozen=True)
class TextureAssignment:
    body: str
    witness: str
    face: int | None
    mapping: str | None
    kind: str
    pattern: dict

    @property
    def key(self):
        return self.body, self.witness

    @property
    def lost(self):
        return self.face is None


def texture_assignments(index, entries):
    """Include unresolved styles instead of silently omitting their assets."""
    entries = validate_face_appearances(entries)
    live = {(style['body'], style['face']): face
             for face, style in index.resolve_styles(entries).items() if 'pattern' in style}
    return tuple(TextureAssignment(style['body'], style['face'], live.get((style['body'], style['face'])),
                                   style['pattern'].get('mapping'), style['pattern']['kind'], style['pattern'])
                 for style in entries if 'pattern' in style)


def drop_texture_assignments(entries, selected):
    """Drop image/procedural material only, preserving color and finish."""
    selected = frozenset(selected)
    records = validate_face_appearances(entries)
    wanted = {(row['body'], row['face']) for row in records if 'pattern' in row} & selected
    if wanted != selected or not selected:
        raise ValueError('The selected texture assignment is no longer in this design.')
    result = []
    for record in records:
        if (record['body'], record['face']) not in wanted:
            result.append(record)
        elif 'color' in record:
            result.append({key: value for key, value in record.items() if key != 'pattern'})
    return validate_face_appearances(result)


def _reviewed_pair(index, source, target, hidden_bodies):
    hidden = set(hidden_bodies)
    target_key = index.key(target)
    if (source.face is None or index.key(source.face) != source.key or target_key is None
            or source.key == target_key or index.owners[source.face] in hidden or index.owners[target] in hidden):
        raise ValueError('Choose two visible, different faces for aligned texture copying.')
    return target_key


def aligned_texture_recipe(index, source, target, hidden_bodies=()):
    """Rebind an exact known source while keeping world origin and direction."""
    _reviewed_pair(index, source, target, hidden_bodies)
    return aligned_coplanar_texture(index.pattern_frame(source.face, source.pattern),
                                    index.pattern_frame(target), source.pattern)


def folded_texture_recipe(index, source, target, hidden_bodies=()):
    """Preserve texture continuity around the one straight edge shared by both faces."""
    target_key = _reviewed_pair(index, source, target, hidden_bodies)
    source_ref = index.resolve_face_reference(*source.key)
    target_ref = index.resolve_face_reference(*target_key)
    if source_ref is None or target_ref is None:
        raise ValueError('The exact faces of the texture fold are no longer available.')
    return texture_across_straight_fold(
        source_ref[1], target_ref[1], index.pattern_frame(source.face, source.pattern),
        index.pattern_frame(target), source.pattern,
    )


def transfer_texture_assignment(index, entries, source, target, *, move=False, replace_existing=False,
                                keep_alignment=False, across_fold=False, hidden_bodies=()):
    """Prepare a detached edit; the owning Appearance flow preflights it."""
    if (any(type(value) is not bool for value in (move, replace_existing, keep_alignment, across_fold))
            or sum((move, keep_alignment, across_fold)) > 1):
        raise ValueError('Invalid texture assignment transfer.')
    records = validate_face_appearances(entries)
    live = texture_assignments(index, records)
    assignment = next((row for row in live if row.key == source), None)
    if assignment is None:
        raise ValueError('The selected texture assignment is no longer in this design.')
    target_key = index.key(target)
    if target_key is None:
        raise ValueError('Select an unambiguous flat or regular round face on a modeled solid.')
    if target_key == source:
        raise ValueError('Select a different target face.')
    if any(row.key == target_key for row in live) and not replace_existing:
        raise ValueError('The target face already has an image or pattern.')
    if move:
        records = drop_texture_assignments(records, (source,))
    # A permitted target gets its own support and current native dimensions.
    # The recipe is validated against the new chart. Seamless options are
    # never silently discarded when they do not apply to the target.
    if keep_alignment:
        recipe = aligned_texture_recipe(index, assignment, target, hidden_bodies)
    elif across_fold:
        recipe = folded_texture_recipe(index, assignment, target, hidden_bodies)
    else:
        recipe = assignment.pattern
    return index.edit_pattern(records, [target], recipe)
