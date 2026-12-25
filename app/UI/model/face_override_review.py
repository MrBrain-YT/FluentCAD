"""Review complete local face appearance removal without altering inherited style."""

from dataclasses import dataclass
import json

from UI.model.face_appearance import validate_face_appearances


@dataclass(frozen=True)
class FaceOverrideTarget:
    index: int
    body: str
    face: str
    style_witness: str


def review_face_overrides(index, entries, faces, hidden_bodies=()):
    """Return only exact, currently applied override rows on the selected faces."""
    hidden = set(hidden_bodies)
    keys = {}
    for face in faces:
        key = index.key(face)
        if key is None or index.owners[face] in hidden:
            raise ValueError('Select visible faces with unambiguous appearance references.')
        keys[face] = key
    if not keys:
        return ()
    wanted = set(keys.values())
    rows = index.resolve_styles(row for row in entries if (row['body'], row['face']) in wanted)
    return tuple(FaceOverrideTarget(face, *keys[face], json.dumps(rows[face], sort_keys=True, separators=(',', ':')))
                 for face in sorted(keys) if face in rows)


def remove_face_overrides(index, entries, review, hidden_bodies=()):
    """Clear the reviewed rows in one update; preserve other rows and assets."""
    review = tuple(review)
    if not review:
        raise ValueError('The selected faces do not have local appearance overrides.')
    if review_face_overrides(index, entries, [target.index for target in review], hidden_bodies) != review:
        raise ValueError('The selected face overrides changed. Review the faces again.')
    keys = {(target.body, target.face) for target in review}
    return validate_face_appearances([row for row in entries if (row['body'], row['face']) not in keys])


def face_override_targets_current(index, review, hidden_bodies=()):
    """After deletion the target row is gone, but its reference must still be visible."""
    hidden = set(hidden_bodies)
    return all(index.key(target.index) == (target.body, target.face)
               and index.owners[target.index] not in hidden for target in review)
