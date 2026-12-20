"""Explicit hierarchy metadata for an open native Revolute/Slider mechanism."""

from collections import defaultdict

from UI.model.component_graph import REVOLUTE_JOINT_KIND, SLIDER_JOINT_KIND

SERIAL_PARENT = 'serial_parent_joint'
SERIAL_JOINT_KINDS = frozenset((REVOLUTE_JOINT_KIND, SLIDER_JOINT_KIND))
MAX_SERIAL_DEPTH = 8
INVALID_PARENT = 'A following joint needs one earlier active Revolute or Slider as its exact support.'


def parent_id(args):
    value = args.get(SERIAL_PARENT)
    if SERIAL_PARENT in args and (not isinstance(value, str) or not 1 <= len(value) <= 128):
        raise ValueError(INVALID_PARENT)
    return value


def validate_serial_order(feature, earlier, depths):
    """Check declared edges even in suppressed or forged archive records."""
    identity = parent_id(feature.parameters)
    if identity is None:
        depths[feature.id] = 0
        return None
    parent = earlier.get(identity)
    if (feature.kind not in SERIAL_JOINT_KINDS or parent is None or parent.kind not in SERIAL_JOINT_KINDS
            or parent.id == feature.id or feature.input_id != parent.input_id):
        raise ValueError(INVALID_PARENT)
    depth = depths[parent.id] + 1
    if depth > MAX_SERIAL_DEPTH:
        raise ValueError('At most eight successive following joints are supported on one path.')
    depths[feature.id] = depth
    return parent


def find_support_joint(previous, results, stationary_occ, stationary_bodies):
    """Choose one authored motion owner, never a similar geometric result."""
    if stationary_occ is None or not stationary_bodies:
        raise ValueError(INVALID_PARENT)
    matches = [peer for peer in previous if peer.parameters.get('occurrence') == stationary_occ]
    if (len(matches) != 1 or matches[0].kind not in SERIAL_JOINT_KINDS
            or matches[0].suppressed or matches[0].id not in results
            or not stationary_bodies <= matches[0].parameters.get('members', {}).keys()):
        raise ValueError(INVALID_PARENT)
    return matches[0]


def serial_descendants(features, roots, *, solved=None):
    """Return all child feature IDs in authored order, excluding input roots."""
    roots = set(roots)
    active = set(roots)
    result = []
    for step in features:
        if (step.kind in SERIAL_JOINT_KINDS and step.id not in roots
                and step.parameters.get(SERIAL_PARENT) in active
                and (solved is None or step.id in solved)):
            active.add(step.id)
            result.append(step.id)
    return tuple(result)


def composed_locations(features, relative):
    """Compose committed-frame deltas in timeline order, not picker order.

    Each relative delta is expressed in the committed world frame while
    ancestors remain at the start pose. Applying the ancestor delta last
    carries the child's own moving axis, translation, and all its bodies.
    """
    result = {}
    waiting = set(relative)
    for step in features:
        if step.id not in relative:
            continue
        own = relative[step.id]
        parent = step.parameters.get(SERIAL_PARENT)
        if parent is not None:
            if parent not in result:
                raise ValueError(INVALID_PARENT)
            own = result[parent] * own
        result[step.id] = own
        waiting.remove(step.id)
    if waiting:
        raise ValueError(INVALID_PARENT)
    return result


def serial_roles(features):
    """Count active authored direct followers for assembly preview labels."""
    result = defaultdict(list)
    for step in features:
        if step.kind in SERIAL_JOINT_KINDS and not step.suppressed:
            if identity := step.parameters.get(SERIAL_PARENT):
                result[identity].append(step.id)
    return {key: tuple(value) for key, value in result.items()}
