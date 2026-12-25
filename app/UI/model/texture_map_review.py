"""A context edit review binds one visible native textured face and its recipe."""

from dataclasses import dataclass
import json


@dataclass(frozen=True)
class TextureMapTarget:
    face: int
    body: str
    token: str
    kind: str
    recipe: str


def review_texture_map(index, entries, faces, hidden_bodies=()):
    faces = tuple(faces)
    if len(faces) != 1:
        return None
    face = faces[0]
    key = index.key(face)
    if key is None or index.owners[face] in set(hidden_bodies):
        return None
    styles = index.resolve_styles(row for row in entries if (row['body'], row['face']) == key)
    recipe = styles.get(face, {}).get('pattern')
    if recipe is None:
        return None
    return TextureMapTarget(face, *key, recipe['kind'], json.dumps(recipe, sort_keys=True, separators=(',', ':')))


def texture_map_editor(index, entries, review, hidden_bodies=()):
    """Return the actual editor type, never new blank defaults for a stale action."""
    if review is None or review_texture_map(index, entries, (review.face,), hidden_bodies) != review:
        raise ValueError('The selected texture changed. Reopen Texture Map Controls.')
    row = index.resolve_styles(row for row in entries if (row['body'], row['face']) == (review.body, review.token))
    index.pattern_frame(review.face, row[review.face]['pattern'])
    return 'image' if review.kind == 'image' else 'procedural'


def texture_map_targets_current(index, reviews, hidden_bodies=()):
    hidden = set(hidden_bodies)
    return all(index.key(review.face) == (review.body, review.token)
               and index.owners[review.face] not in hidden for review in reviews)
