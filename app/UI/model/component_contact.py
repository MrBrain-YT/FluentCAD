"""Persistent contact-set definition and bounded straight-motion solver.

Participants are independent root occurrences with one native world-axis
rectangular box each in legacy policies. Explicit oriented policies also
accept rotated rectangular boxes. Modern policies group up to four boxes,
spheres (sphere policy), or full cylinders (cylinder policy) per component.
Contacts concern fixed orientations and one shared translation of the
moving components. A drag plan captures the already assembled world pose.
"""

from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from itertools import product
from math import hypot, nextafter
from types import SimpleNamespace

from UI.model.box_translation_contact import _contact_for_slabs, exact_box_bounds
from UI.model.component_graph import component_projection
from UI.model.cylinder_translation_contact import ContactCylinder, certified_cylinder, cylinder_contact_entry
from UI.model.group_translation_contact import PreparedPair, first_contact, oriented_slabs, prepare_pairs
from UI.model.oriented_box_contact import OrientedBox, oriented_box
from UI.model.sphere_translation_contact import ContactSphere, sphere_contact_entry

CONTACT_SETTINGS_KIND = 'component_contact_settings'
ORIENTED_SOLVER = 'oriented_boxes'
BOX_GROUP_SOLVER = 'box_groups'
PRIMITIVE_GROUP_SOLVER = 'primitive_groups'
AXIAL_CYLINDER_SOLVER = 'axial_cylinders'
MAX_BOX_BODIES = 4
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
    supported = (ORIENTED_SOLVER, BOX_GROUP_SOLVER, PRIMITIVE_GROUP_SOLVER, AXIAL_CYLINDER_SOLVER)
    if (not isinstance(args, dict) or set(args) not in ({'mode', 'sets'}, {'mode', 'sets', 'solver'})
            or ('solver' in args and args['solver'] not in supported)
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
class BoxGroup:
    boxes: tuple[OrientedBox, ...]

    def __post_init__(self):
        if not 1 <= len(self.boxes) <= MAX_BOX_BODIES or not all(isinstance(box, OrientedBox) for box in self.boxes):
            raise ValueError('A contact component needs one to four rectangular box bodies.')


@dataclass(frozen=True)
class PrimitiveGroup:
    solids: tuple[OrientedBox | ContactSphere | ContactCylinder, ...]

    def __post_init__(self):
        if not 1 <= len(self.solids) <= MAX_BOX_BODIES or not all(
                isinstance(body, (OrientedBox, ContactSphere, ContactCylinder)) for body in self.solids):
            raise ValueError('Contact needs one to four supported primitive solids.')


def _contact_primitive(solid, solver):
    if solver == AXIAL_CYLINDER_SOLVER:
        return certified_cylinder(solid) or oriented_box(solid)
    from UI.model.sphere_translation_contact import certified_sphere

    sphere = certified_sphere(solid)
    if sphere is not None:
        center, radius = sphere
        return ContactSphere(tuple(center), radius)
    return oriented_box(solid)


@dataclass(frozen=True)
class _CarriedBodies:
    """Certified members of a root and any independently carried child components."""
    solids: tuple


@dataclass(frozen=True)
class Participant:
    creation: str
    occurrence: str
    name: str
    bounds: tuple | OrientedBox | BoxGroup | PrimitiveGroup | _CarriedBodies


def _contact_bounds(bodies, solver):
    if solver in (PRIMITIVE_GROUP_SOLVER, AXIAL_CYLINDER_SOLVER, BOX_GROUP_SOLVER):
        if not 1 <= len(bodies) <= MAX_BOX_BODIES:
            raise ValueError('Contact needs one to four supported primitive solids.')
        if solver == BOX_GROUP_SOLVER:
            return BoxGroup(tuple(oriented_box(solid) for solid in bodies))
        return PrimitiveGroup(tuple(_contact_primitive(solid, solver) for solid in bodies))
    if len(bodies) != 1:
        raise ValueError('Contact needs a single rectangular box.')
    return oriented_box(bodies[0]) if solver == ORIENTED_SOLVER else exact_box_bounds(bodies[0])


def _participants(features, results, part, names, *, solver=None, selected=None, moving=None):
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
        if selected is not None and identity not in selected:
            continue
        occurrence, definition = entry.occurrence, entry.definition
        if identity not in originals or occurrence.owner_definition_id is not None or active[definition.identity] != 1:
            continue
        try:
            if moving is not None and identity in moving:
                # Apply the policy's body limit to each independent placement,
                # then let explicitly carried children share the root's sets.
                groups = (_contact_bounds(tuple(solids[i] for i in indices), solver)
                          for indices in moving[identity].values())
                bounds = _CarriedBodies(tuple(body for group in groups for body in _bounds_members(group)))
            else:
                owned = _members(features, results, definition.identity, names, records=records)
                bodies = tuple(solid for name, solid in zip(names, solids, strict=True) if name in owned)
                bounds = _contact_bounds(bodies, solver)
        except ValueError:
            continue
        eligible[identity] = Participant(identity, occurrence.identity, definition.name, bounds)
    return eligible


def eligible_for_contact(graph, *, include_spheres=False, include_cylinders=False):
    if include_cylinders and include_spheres:
        raise ValueError('Choose either spheres or cylinders for contact.')
    solver = (AXIAL_CYLINDER_SOLVER if include_cylinders
              else PRIMITIVE_GROUP_SOLVER if include_spheres else BOX_GROUP_SOLVER)
    return _participants(graph.features, graph.results, graph.latest_solid,
                         graph.body_names.get(graph.latest_solid_id, ()),
                         solver=solver)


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


def _bounds_members(bounds):
    if isinstance(bounds, (PrimitiveGroup, _CarriedBodies)):
        return bounds.solids
    return bounds.boxes if isinstance(bounds, BoxGroup) else (bounds,)


def _translation_slabs(moving, obstacle, offset):
    if isinstance(moving, OrientedBox) and isinstance(obstacle, OrientedBox):
        return oriented_slabs(moving, obstacle, offset)
    if isinstance(moving, OrientedBox) or isinstance(obstacle, OrientedBox):
        raise ValueError('Contact participants must use the same box solver.')
    lows, highs = moving
    fixed_lows, fixed_highs = obstacle
    return ((Fraction(f0) - Fraction(a1), Fraction(f1) - Fraction(a0), speed)
            for a0, a1, f0, f1, speed in zip(lows, highs, fixed_lows, fixed_highs, offset, strict=True))


def _contact_offset(displacement):
    if (not isinstance(displacement, (tuple, list)) or len(displacement) != 3
            or any(type(v) not in (int, float) or not -1.e6 <= v <= 1.e6 for v in displacement)):
        raise ValueError('Enter a finite translation in the supported range.')
    return tuple(float(v) for v in displacement)


def _stopped_motion(offset, length, nearest, blocker):
    if nearest is None:
        return ContactMotion(offset)
    scale = max(0., nextafter(float(nearest), 0.) - CLEARANCE_MM / length)
    return ContactMotion(tuple(v * scale for v in offset), blocker)


def solve_contact_motion(moving, stationary, displacement):
    offset = _contact_offset(displacement)
    length = hypot(*offset)
    if not length:
        return ContactMotion(offset)
    active_motion = tuple(map(Fraction, offset))
    nearest = None
    blocked_by = None
    for obstacle in stationary:
        if obstacle.creation == moving.creation:
            raise ValueError('A contact pair needs two distinct components.')
        # Sweeping the union of each participant's actual boxes preserves
        # empty gaps. An enclosing box would stop valid passes through gaps.
        for first, second in product(_bounds_members(moving.bounds), _bounds_members(obstacle.bounds)):
            if isinstance(first, ContactCylinder) or isinstance(second, ContactCylinder):
                entry, initially_overlapping = cylinder_contact_entry(first, second, active_motion)
            elif isinstance(first, ContactSphere) or isinstance(second, ContactSphere):
                entry, initially_overlapping = sphere_contact_entry(first, second, active_motion)
            else:
                overlap = _contact_for_slabs(_translation_slabs(first, second, active_motion)).overlap
                entry = overlap.start if overlap is not None else None
                initially_overlapping = bool(overlap is not None and overlap.start == 0 and overlap.includes_start)
            if initially_overlapping:
                raise ValueError('Contact motion is unavailable because the components already overlap.')
            if entry is not None and (nearest is None or (entry, obstacle.creation) < (nearest, blocked_by.creation)):
                nearest, blocked_by = entry, obstacle
    return _stopped_motion(offset, length, nearest, blocked_by.name if blocked_by else None)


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
    cylinders = settings.solver == AXIAL_CYLINDER_SOLVER
    primitives = settings.solver == PRIMITIVE_GROUP_SOLVER
    grouped = settings.solver == BOX_GROUP_SOLVER
    oriented = settings.solver == ORIENTED_SOLVER
    participants = _participants(features, results, part, names, solver=settings.solver)
    moving = participants.get(creation_id)
    if settings.mode == 'all':
        if moving is None:
            raise ValueError('All Eligible Contacts needs one to four rectangular bodies in the moving component.'
                             if grouped else 'All Eligible Contacts needs one to four boxes or cylinders in the moving component.'
                             if cylinders else 'All Eligible Contacts needs one to four boxes or spheres in the moving component.'
                             if primitives else 'All Eligible Contacts only supports translating components with one rectangular box.'
                             if oriented else 'All Eligible Contacts only supports translating single world-axis box components.')
        if len(participants) > MAX_ALL_MEMBERS:
            raise ValueError('All Eligible Contacts is limited to 24 certified components.'
                             if primitives or cylinders else 'All Eligible Contacts is limited to 24 certified box components.')
        others = sorted(set(participants) - {creation_id})
        if not others:
            return None
    if moving is None or any(key not in participants for key in others):
        raise ValueError('A contact-set component is missing or no longer has one to four rectangular bodies.'
                         if grouped else 'A contact-set component is missing or no longer has one to four boxes or cylinders.'
                         if cylinders else 'A contact-set component is missing or no longer has one to four boxes or spheres.'
                         if primitives else 'A contact-set component is missing or is no longer a single rectangular box.'
                         if oriented else 'A contact-set component is missing or is no longer a single world-axis box.')
    return ContactPlan(witness, moving, tuple(participants[key] for key in others))


@dataclass(frozen=True)
class GroupContactPlan:
    witness: str
    pairs: tuple[PreparedPair, ...]

    def resolve(self, offset):
        offset = _contact_offset(offset)
        length = hypot(*offset)
        if not length:
            return ContactMotion(offset)
        nearest, blocker = first_contact(self.pairs, offset)
        return _stopped_motion(offset, length, nearest, blocker)


def _moving_roots(features, results, names, indices):
    from UI.model.component_ground import active_grounds

    # Contact sets name root creations. A Rigid Group may explicitly carry
    # ungrounded descendants, so the drag's actual body indices decide which
    # bodies to sweep, even when an intermediate component is empty.
    records, owners = component_projection(SimpleNamespace(features=features, results=results))
    grounds = active_grounds(features, results)
    roots, carriers = {}, {}
    for key, record in records.items():
        parent = record.occurrence.owner_definition_id
        definition = record.definition.identity
        roots[definition] = key if parent is None else roots.get(parent)
        carriers[definition] = carriers.get(parent, key) if key in grounds else key
    moving = {}
    for index in indices:
        definition = owners.get(names[index])
        root = roots.get(definition)
        if root is None:
            raise ValueError('A moving contact body has no active root component.')
        moving.setdefault(root, {}).setdefault(carriers[definition], []).append(index)
    return moving


def group_contact_plan(features, results, part, names, moving_indices) -> GroupContactPlan | None:
    """Prepare external swept pairs from the current, already assembled pose."""
    witness, settings = active_contact_settings(features, results)
    if settings.mode == 'off':
        return None
    indices = tuple(moving_indices)
    if not indices:
        return None
    if (any(type(i) is not int or not 0 <= i < len(names) for i in indices)
            or len(set(indices)) != len(indices) or not all(names) or len(set(names)) != len(names)):
        raise ValueError('Contact needs distinct moving bodies with unique identities.')
    moving = _moving_roots(features, results, names, sorted(indices))
    selected = None
    if settings.mode == 'sets':
        # Membership is pairwise. A set for one member must never make
        # another member of the rigid group collide with the same obstacle.
        pairs = {(a, b) for row in settings.sets for a in row.components if a in moving
                 for b in row.components if b not in moving}
        if not pairs:
            return None
        selected = {key for pair in pairs for key in pair}
    participants = _participants(features, results, part, names, solver=settings.solver,
                                 selected=selected, moving=moving)
    if settings.mode == 'all':
        if moving.keys() - participants.keys():
            raise ValueError('All Eligible Contacts needs supported bodies in each moving component.')
        if len(participants) > MAX_ALL_MEMBERS:
            raise ValueError('All Eligible Contacts is limited to 24 certified components.')
        pairs = product(moving, participants.keys() - moving.keys())
    elif selected - participants.keys():
        raise ValueError('A contact-set component is missing or no longer supports this contact policy.')
    prepared = prepare_pairs((first, second, b, participants[b].name)
                             for a, b in sorted(pairs)
                             for first, second in product(_bounds_members(participants[a].bounds),
                                                          _bounds_members(participants[b].bounds)))
    return GroupContactPlan(witness, prepared) if prepared else None
