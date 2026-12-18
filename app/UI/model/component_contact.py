"""Persistent contact-set definition and bounded straight-motion solver.

Participants are independent root occurrences with one native world-axis
rectangular box each in legacy policies. Explicit oriented policies also
accept rotated rectangular boxes. Contacts concern fixed orientations and a single
moving component; this is not a physics, rotational, or general joint solver.
"""

from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from math import hypot, nextafter
from types import SimpleNamespace

from UI.model.box_translation_contact import _contact_for_slabs, exact_box_bounds
from UI.model.component_graph import component_projection
from UI.model.oriented_box_contact import OrientedBox, oriented_box

CONTACT_SETTINGS_KIND = 'component_contact_settings'
ORIENTED_SOLVER = 'oriented_boxes'
MAX_SETS = 16
MAX_SET_MEMBERS = 12
MAX_ALL_MEMBERS = 24
CLEARANCE_MM = 1.e-6


@dataclass(frozen=True)
class ContactSet:
    name: str
    components: tuple[str, ...]


@dataclass(frozen=True)
class ContactSettings:
    mode: str
    sets: tuple[ContactSet, ...]
    solver: str | None = None

    def data(self):
        data = {'mode': self.mode, 'sets': [{'name': row.name, 'components': list(row.components)}
                                          for row in self.sets]}
        if self.solver is not None:
            data['solver'] = self.solver
        return data


def _id(value):
    return isinstance(value, str) and 1 <= len(value) <= 128


def contact_settings(args):
    if (not isinstance(args, dict) or set(args) not in ({'mode', 'sets'}, {'mode', 'sets', 'solver'})
            or ('solver' in args and args['solver'] != ORIENTED_SOLVER)
            or args['mode'] not in ('off', 'sets', 'all')
            or not isinstance(args['sets'], list) or len(args['sets']) > MAX_SETS):
        raise ValueError('Choose Off, Contact Sets or All Eligible Contacts.')
    result, labels = [], set()
    for row in args['sets']:
        if not isinstance(row, dict) or set(row) != {'name', 'components'}:
            raise ValueError('A contact set needs a name and a list of independent components.')
        name, members = row['name'], row['components']
        if (not _id(name) or name != name.strip() or any(ord(char) < 32 for char in name)
                or name.casefold() in labels):
            raise ValueError('Enter distinct contact-set names.')
        if (not isinstance(members, list) or not 2 <= len(members) <= MAX_SET_MEMBERS
                or any(not _id(member) for member in members) or len(set(members)) != len(members)):
            raise ValueError('Select 2 to 12 distinct independent components in each contact set.')
        labels.add(name.casefold())
        result.append(ContactSet(name, tuple(members)))
    return ContactSettings(args['mode'], tuple(result), args.get('solver'))


@dataclass(frozen=True)
class Participant:
    creation: str
    occurrence: str
    name: str
    bounds: tuple | OrientedBox


def _participants(features, results, part, names, *, oriented=False):
    from UI.model.component_placement import _members

    if part is None or not callable(getattr(part, 'solids', None)):
        return {}
    records, _ = component_projection(SimpleNamespace(features=features, results=results))
    originals = {feature.id for feature in features if feature.kind == 'component_create'}
    active = Counter(entry.definition.identity for entry in records.values())
    solids = tuple(part.solids())
    eligible = {}
    if len(names) != len(solids):
        return eligible
    for identity, entry in records.items():
        occurrence, definition = entry.occurrence, entry.definition
        if identity not in originals or occurrence.owner_definition_id is not None or active[definition.identity] != 1:
            continue
        try:
            owned = _members(features, results, definition.identity, names)
            if len(owned) != 1:
                continue
            body_index = names.index(next(iter(owned)))
            bounds = oriented_box(solids[body_index]) if oriented else exact_box_bounds(solids[body_index])
        except ValueError:
            continue
        eligible[identity] = Participant(identity, occurrence.identity, definition.name, bounds)
    return eligible


def eligible_for_contact(graph):
    return _participants(graph.features, graph.results, graph.latest_solid,
                         graph.body_names.get(graph.latest_solid_id, ()), oriented=True)


def active_contact_settings(features, results):
    for feature in reversed(features):
        if feature.kind != CONTACT_SETTINGS_KIND or feature.suppressed:
            continue
        result = results.get(feature.id)
        if not isinstance(result, ContactSettings):
            raise ValueError('Active contact settings could not be rebuilt.')
        return feature.id, result
    return None, ContactSettings('off', ())


@dataclass(frozen=True)
class ContactMotion:
    displacement: tuple
    blocker: str | None = None


def _dot(u, v):
    return sum(a*b for a, b in zip(u, v, strict=True))


def _cross(u, v):
    return (u[1]*v[2] - u[2]*v[1], u[2]*v[0] - u[0]*v[2], u[0]*v[1] - u[1]*v[0])


def _oriented_slabs(first, second, offset):
    # Fixed orientations reduce continuous separating-axis checks to open
    # intervals in time. Evaluate on the certified box frame, never its AABB.
    # Use all six face normals and nine edge cross products. Scaling a
    # nonzero axis is unnecessary; rational arithmetic handles tiny crosses.
    first_axes, second_axes = (tuple(tuple(map(Fraction, axis)) for axis in box.axes)
                               for box in (first, second))
    normals = tuple(_cross(frame[(i + 1) % 3], frame[(i + 2) % 3])
                    for frame in (first_axes, second_axes) for i in range(3))
    axes = (*normals, *(_cross(a, b) for a in first_axes for b in second_axes))
    center_delta = tuple(Fraction(b) - Fraction(a)
                         for a, b in zip(first.center, second.center, strict=True))
    spans = (*map(Fraction, first.half_lengths), *map(Fraction, second.half_lengths))
    supports = first_axes + second_axes
    for axis in axes:
        if not any(axis):
            continue
        radius = sum(span * abs(_dot(axis, support)) for support, span in zip(supports, spans, strict=True))
        center = _dot(axis, center_delta)
        yield center - radius, center + radius, _dot(axis, offset)


def _translation_slabs(moving, obstacle, offset):
    if isinstance(moving.bounds, OrientedBox) and isinstance(obstacle.bounds, OrientedBox):
        return _oriented_slabs(moving.bounds, obstacle.bounds, offset)
    if isinstance(moving.bounds, OrientedBox) or isinstance(obstacle.bounds, OrientedBox):
        raise ValueError('Contact participants must use the same box solver.')
    lows, highs = moving.bounds
    fixed_lows, fixed_highs = obstacle.bounds
    return ((Fraction(f0) - Fraction(a1), Fraction(f1) - Fraction(a0), speed)
            for a0, a1, f0, f1, speed in zip(lows, highs, fixed_lows, fixed_highs, offset, strict=True))


def solve_contact_motion(moving, stationary, displacement):
    if (not isinstance(displacement, (tuple, list)) or len(displacement) != 3
            or any(type(v) not in (int, float) or not -1.e6 <= v <= 1.e6 for v in displacement)):
        raise ValueError('Enter a finite translation in the supported range.')
    offset = tuple(float(v) for v in displacement)
    length = hypot(*offset)
    if not length:
        return ContactMotion(offset)
    active_motion = tuple(map(Fraction, offset))
    nearest = None
    blocked_by = None
    for obstacle in stationary:
        if obstacle.creation == moving.creation:
            raise ValueError('A contact pair needs two distinct components.')
        overlap = _contact_for_slabs(_translation_slabs(moving, obstacle, active_motion)).overlap
        if overlap is None:
            continue  # Retreating, grazing or sliding within the face plane is allowed.
        if overlap.start == 0 and overlap.includes_start:
            raise ValueError('Contact motion is unavailable because the components already overlap.')
        if nearest is None or (overlap.start, obstacle.creation) < (nearest, blocked_by.creation):
            nearest, blocked_by = overlap.start, obstacle
    if nearest is None:
        return ContactMotion(offset)
    scale = max(0., nextafter(float(nearest), 0.) - CLEARANCE_MM / length)
    return ContactMotion(tuple(v * scale for v in offset), blocked_by.name)


@dataclass(frozen=True)
class ContactPlan:
    witness: str
    moving: Participant
    obstacles: tuple[Participant, ...]

    def resolve(self, offset):
        return solve_contact_motion(self.moving, self.obstacles, offset)


def contact_plan(features, results, part, names, creation_id):
    witness, settings = active_contact_settings(features, results)
    if settings.mode == 'off':
        return None
    if settings.mode == 'sets':
        others = sorted({key for row in settings.sets if creation_id in row.components
                         for key in row.components if key != creation_id})
        if not others:
            return None
    oriented = settings.solver == ORIENTED_SOLVER
    participants = _participants(features, results, part, names, oriented=oriented)
    moving = participants.get(creation_id)
    if settings.mode == 'all':
        if moving is None:
            raise ValueError('All Eligible Contacts only supports translating components with one rectangular box.'
                             if oriented else 'All Eligible Contacts only supports translating single world-axis box components.')
        if len(participants) > MAX_ALL_MEMBERS:
            raise ValueError('All Eligible Contacts is limited to 24 certified box components.')
        others = sorted(set(participants) - {creation_id})
        if not others:
            return None
    if moving is None or any(key not in participants for key in others):
        raise ValueError('A contact-set component is missing or is no longer a single rectangular box.'
                         if oriented else 'A contact-set component is missing or is no longer a single world-axis box.')
    return ContactPlan(witness, moving, tuple(participants[key] for key in others))
