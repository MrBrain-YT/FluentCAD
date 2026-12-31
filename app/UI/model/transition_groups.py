"""Delete independently picked freeform strips on one piece of stock."""
from build123d import GeomType

from UI.model.freeform_skin import SKINS
from UI.model.freeform_transition import transition_targets, try_remove_transition
from UI.model.repair_review import matches_repair, remember_repair


_KINDS = SKINS | {GeomType.EXTRUSION, GeomType.REVOLUTION}


def transition_groups(body, selected):
    """Partition picks by their actual trim boundaries, including split strips."""
    if len(selected) < 2 or any(f.geom_type not in _KINDS for f in selected):
        return ()
    groups, covered = [], set()
    for seed in selected:
        if seed in covered:
            continue
        group = transition_targets(body, (seed,))
        if seed not in group or not covered.isdisjoint(group):
            return ()
        groups.append(group)
        covered.update(group)
    return tuple(groups) if len(groups) > 1 else ()


def remove_transitions(body, selected):
    """Every remaining strip must survive by native identity on each pass."""
    groups = transition_groups(body, selected)
    if not groups or sum(map(len, groups)) != len(selected):
        return None
    current = body
    checked = True
    for group in groups:
        # A previous operation may have changed the stock. Re-evaluate the
        # plan on that stock, never apply a face number from a previous step.
        if not set(group).issubset(current.faces()):
            raise ValueError('Another selected transition changed during repair.')
        result = try_remove_transition(current, group)
        if result is None:
            raise ValueError('Could not restore each selected transition independently.')
        checked = checked and matches_repair(current, group, result)
        current = result
    if checked:
        remember_repair(body, selected, current)
    return current
