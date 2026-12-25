"""Review removal of named body appearance while retaining transparency."""

from collections import Counter
from dataclasses import dataclass
import json

from UI.model.body_appearance import edit_body_appearances, resolve_body_styles


@dataclass(frozen=True)
class BodyOverrideTarget:
    index: int
    body: str
    witness: str


def _valid_target(bodies, names, counts, index, hidden):
    return (type(index) is int and 0 <= index < len(bodies) and len(names) == len(bodies)
            and index not in hidden and bool(names[index]) and counts[names[index]] == 1)


def review_body_overrides(bodies, names, entries, targets, hidden_bodies=()):
    """Capture only selected, visible body-local paints owned by stable IDs."""
    counts, hidden = Counter(names), set(hidden_bodies)
    targets = set(targets)
    if any(not _valid_target(bodies, names, counts, index, hidden) for index in targets):
        raise ValueError('Select visible bodies with unique appearance references.')
    if not targets:
        return ()
    styles = resolve_body_styles(entries, bodies, names)
    return tuple(BodyOverrideTarget(index, names[index],
                                    json.dumps(styles[index], sort_keys=True, separators=(',', ':')))
                 for index in sorted(targets) if 'color' in styles.get(index, ()))


def remove_body_overrides(bodies, names, entries, review, hidden_bodies=()):
    """Only clear body color/asset/finish; leave body opacity and all faces alone."""
    review = tuple(review)
    if not review:
        raise ValueError('The selected bodies do not have local appearance overrides.')
    targets = {target.index for target in review}
    if review_body_overrides(bodies, names, entries, targets, hidden_bodies) != review:
        raise ValueError('The selected body overrides changed. Review the bodies again.')
    return edit_body_appearances(entries, bodies, names, targets, None)


def body_override_targets_current(bodies, names, review, hidden_bodies=()):
    counts, hidden = Counter(names), set(hidden_bodies)
    return all(_valid_target(bodies, names, counts, target.index, hidden)
               and names[target.index] == target.body for target in review)
