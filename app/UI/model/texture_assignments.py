"""Review and move drafted appearance textures without changing colors or faces."""

from dataclasses import dataclass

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


def transfer_texture_assignment(index, entries, source, target, *, move=False, replace_existing=False):
    """Prepare a detached edit; the owning Appearance flow preflights it."""
    if type(move) is not bool or type(replace_existing) is not bool:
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
    return index.edit_pattern(records, [target], assignment.pattern)
