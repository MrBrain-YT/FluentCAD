"""A persisted Slider follower that resolves a selected exact tangent contact."""

from dataclasses import dataclass, replace
from math import isfinite

import build123d as cad

from UI.model.component_contact import active_contact_settings
from UI.model.component_graph import MOTION_JOINT_KINDS, REVOLUTE_JOINT_KIND, SLIDER_JOINT_KIND
from UI.model.component_placement import _preceding_solid
from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.joint_origin import JointOrigin, resolve_origin_frame
from UI.model.rigid_joint import (MOTION_LINK_KIND, SLIDER_DRIVE_DISTANCE, SLIDER_LIMITS,
                                validate_slider_limits)
from UI.model.serial_joint import parent_id, serial_roles
from UI.model.tangent_contact_geometry import (CONTACT_TOLERANCE, MAX_CONTACT_TRAVEL, MODES, PAIR_ERROR, ROUND_MODES,
                                               TangentContact, assert_no_pair_penetration, default_round_branch,
                                               face_kind, solve_contact, tangent_fit)
from UI.model.transforms import place_bodies

TANGENT_KIND = 'tangent_slider_relationship'
UNAVAILABLE = 'Select one active independent Slider as the tangent follower.'
CONFLICT = 'Slider Tangency cannot be combined with Contact Sets, Motion Links or serial joints.'
STALE = 'The saved tangent faces no longer belong to the reviewed assembly bodies.'
_LIMITS = 'The tangent position lies outside the saved Slider limits.'
_KEYS = frozenset(('follower', 'driver', 'moving_face', 'support_face', 'branch', 'fit'))


def _identity(value, cap=128):
    return isinstance(value, str) and 1 <= len(value) <= cap and value.isprintable() and bool(value.strip())


def tangent_relationship_dependencies(args):
    """Dependency discovery stays safe even for an unavailable restored step."""
    if not isinstance(args, dict):
        return set()
    refs = (args.get(key) for key in ('moving_face', 'support_face'))
    targets = [ref.get('feature_id') for ref in refs if isinstance(ref, dict)]
    return {value for value in (args.get('follower'), args.get('driver'), *targets) if _identity(value)}



@dataclass(frozen=True)
class TangencyRecipe:
    follower: str
    driver: str | None
    moving_face: dict
    support_face: dict
    branch: str | None = None
    fit: str = 'external'

    def to_data(self):
        return {key: getattr(self, key) for key in _KEYS}

    @property
    def moving_body(self):
        return self.moving_face['body_id']

    @property
    def support_body(self):
        return self.support_face['body_id']


def _validate_reference(ref):
    if (not isinstance(ref, dict) or type(ref.get('version')) is not int or ref['version'] != 3
            or ref.get('kind') != 'face' or ref.get('body_frame') is not True
            or not _identity(ref.get('feature_id')) or not _identity(ref.get('body_id'), 4096)):
        raise ValueError('Slider Tangency requires exact body-local face references.')
    return ref


def read_tangent_relationship(args):
    if (not isinstance(args, dict) or args.keys() != _KEYS or not _identity(args['follower'])
            or args['driver'] is not None and not _identity(args['driver'])
            or args['follower'] == args['driver'] or args['branch'] not in (None, 'positive', 'negative')
            or args['fit'] not in ('external', 'internal')):
        raise ValueError('Invalid Slider Tangency relationship.')
    moving, support = (_validate_reference(args[key]) for key in ('moving_face', 'support_face'))
    if moving['body_id'] == support['body_id'] or moving['feature_id'] != support['feature_id']:
        raise ValueError('The tangent faces must lie on different bodies in one assembly state.')
    return TangencyRecipe(args['follower'], args['driver'], moving, support, args['branch'], args['fit'])


def active_tangent_relationship(graph, joint_id=None):
    """Return the one authored active relation, even if it is currently blocked."""
    steps = [step for step in graph.features if step.kind == TANGENT_KIND and not step.suppressed
             and (joint_id is None or step.parameters.get('follower') == joint_id)]
    if not steps:
        return None
    if len(steps) != 1:
        raise ValueError('Only one active Slider Tangency is supported per assembly.')
    return steps[0]


def _check_environment(prefix, results):
    _, contact = active_contact_settings(prefix, results)
    if (contact.mode != 'off' or serial_roles(prefix)
            or any(step.kind == MOTION_LINK_KIND and not step.suppressed for step in prefix)):
        raise ValueError(CONFLICT)
    if any(step.kind == TANGENT_KIND and not step.suppressed for step in prefix):
        raise ValueError('Only one active Slider Tangency is supported per assembly.')


def _joint_owner(step, name):
    return name in step.parameters.get('members', {})


def _active_joints(prefix, results):
    return {step.id: step for step in prefix if not step.suppressed and step.kind in MOTION_JOINT_KINDS
            and step.id in results}


def _driver(prefix, results, recipe, *, infer=False):
    drivers = [step for step in _active_joints(prefix, results).values() if _joint_owner(step, recipe.support_body)]
    if len(drivers) > 1:
        raise ValueError('The support has ambiguous driving joints.')
    driver = drivers[0] if drivers else None
    if driver is not None and (driver.kind not in (SLIDER_JOINT_KIND, REVOLUTE_JOINT_KIND)
                               or parent_id(driver.parameters) is not None or driver.id == recipe.follower):
        raise ValueError('The supporting face needs a stationary body or a separate Slider or Revolute driver.')
    identity = driver.id if driver else None
    if not infer and identity != recipe.driver:
        raise ValueError('The support joint changed or is no longer solved.')
    return identity


def _axis(prefix, results, names, base_id, follower):
    stationary = results.get(follower.parameters.get('stationary'))
    if not isinstance(stationary, JointOrigin):
        raise ValueError('The follower lost its stationary Joint Origin.')
    frame = resolve_origin_frame(stationary, base_id, prefix, results, names)
    return frame.z_dir.normalized()


def _face(source, source_id, names, reference):
    index = resolve_reference(reference, source, source_id, body_names=names)
    return source.faces()[index]


@dataclass(frozen=True)
class TangentPosition:
    recipe: TangencyRecipe
    base_id: str
    follower: str
    driver: str | None
    initial: float
    travel: float
    axis: cad.Vector
    contact: TangentContact
    indices: tuple[int, ...]
    support_index: int

    @property
    def translation(self):
        return self.contact.displacement(self.axis)


def evaluate_tangent_relationship(feature, prefix, results, body_names):
    recipe = read_tangent_relationship(feature.parameters)
    _check_environment(prefix, results)
    base_id = feature.input_id
    if base_id is None or base_id != _preceding_solid(prefix, results):
        raise ValueError('Slider Tangency needs the current solid state after its joints.')
    source = results[base_id]
    names = tuple(body_names.get(base_id, ()))
    solids = tuple(source.solids())
    active = _active_joints(prefix, results)
    follower = active.get(recipe.follower)
    if follower is None or follower.kind != SLIDER_JOINT_KIND or parent_id(follower.parameters) is not None:
        raise ValueError(UNAVAILABLE)
    members = follower.parameters.get('members', {})
    if (recipe.moving_body not in members or recipe.support_body in members or not 1 <= len(members) <= 16
            or recipe.moving_face['feature_id'] != base_id or recipe.support_face['feature_id'] != base_id
            or len(solids) != len(names)
            or any(names.count(name) != 1 for name in (*members, recipe.support_body))):
        raise ValueError(STALE)
    driver = _driver(prefix, results, recipe)
    # The follower's intended geometry at the relation input must still be
    # exactly the rigid group solved by that Slider, not a later remapping.
    authored = tuple(results[recipe.follower].solids())
    authored_names = tuple(body_names.get(recipe.follower, ()))
    if (len(authored) != len(authored_names)
            or any(authored_names.count(name) != 1 or not
                   solids[names.index(name)].is_same(authored[authored_names.index(name)]) for name in members)):
        raise ValueError('Later operations changed the Slider bodies, so their tangent travel is unavailable.')
    axis = _axis(prefix, results, body_names, base_id, follower)
    moving, support = (_face(source, base_id, names, ref) for ref in (recipe.moving_face, recipe.support_face))
    contact = solve_contact(moving, support, axis, recipe.branch, fit=recipe.fit)
    initial = follower.parameters[SLIDER_DRIVE_DISTANCE]
    travel = initial + contact.delta
    limits = validate_slider_limits(follower.parameters.get(SLIDER_LIMITS))
    low = limits.get('minimum', -MAX_CONTACT_TRAVEL)
    high = limits.get('maximum', MAX_CONTACT_TRAVEL)
    if not isfinite(travel) or not low - 1.e-9 <= travel <= high + 1.e-9:
        raise ValueError(_LIMITS)
    return TangentPosition(recipe, base_id, follower.id, driver, initial, min(high, max(low, travel)),
                           axis, contact, tuple(i for i, key in enumerate(names) if key in members),
                           names.index(recipe.support_body))


def make_tangent_face_reference(graph, index, *, source_id=None):
    source_id = source_id if source_id is not None else graph.latest_solid_id
    shape = graph.results.get(source_id)
    if (shape is None or not hasattr(shape, 'solids') or type(index) is not int
            or not 0 <= index < len(faces := shape.faces()) or face_kind(faces[index]) is None):
        raise ValueError('Select a native planar, spherical, cylindrical or conical face.')
    return _validate_reference(make_reference(source_id, shape, 'face', index,
                                              graph.body_names.get(source_id), body_frame=True))


def prepare_tangent_relationship(graph, follower_id, moving_face, support_face, branch=None, *, editing=None):
    """Review body-local face selections; support's independent driver is inferred once."""
    if graph is None:
        raise ValueError('Open a parametric assembly before creating a tangent relationship.')
    if editing is not None:
        if editing.kind != TANGENT_KIND or not any(step.id == editing.id for step in graph.features):
            raise ValueError('Choose a Slider Tangency relationship in the Timeline.')
        prefix = graph.before(editing.id)
    else:
        prefix = graph
    _check_environment(prefix.features, prefix.results)
    base_id = prefix.latest_solid_id
    if base_id is None:
        raise ValueError('Create the assembly joints before choosing tangent faces.')
    moving, support = (_validate_reference(ref) for ref in (moving_face, support_face))
    provisional = read_tangent_relationship(TangencyRecipe(follower_id, None, moving, support, branch).to_data())
    selected = prefix.feature_step(follower_id)
    if selected is None or selected.kind != SLIDER_JOINT_KIND or selected.id not in prefix.results:
        raise ValueError(UNAVAILABLE)
    source = prefix.latest_solid
    names = prefix.body_names[base_id]
    curve, target = (_face(source, base_id, names, ref) for ref in (moving, support))
    mode = face_kind(curve), face_kind(target)
    if mode not in MODES:
        raise ValueError(PAIR_ERROR)
    if mode in ROUND_MODES and branch is None:
        branch = default_round_branch(curve, target, _axis(prefix.features, prefix.results,
                                                              prefix.body_names, base_id, selected))
    driver = _driver(prefix.features, prefix.results, provisional, infer=True)
    return base_id, replace(provisional, driver=driver, branch=branch, fit=tangent_fit(curve, target)).to_data()


def build_tangent_relationship(feature, prefix, results, body_names):
    position = evaluate_tangent_relationship(feature, prefix, results, body_names)
    original = results[position.base_id]
    before = tuple(original.solids())
    movement = position.translation
    solved = original if movement.length <= 1.e-10 else place_bodies(original, position.indices, cad.Pos(*movement))
    after = tuple(solved.solids())
    if (len(before) != len(after) or any(
            not old.is_same(new) for i, (old, new) in enumerate(zip(before, after, strict=True))
            if i not in position.indices)):
        raise ValueError('The tangent pose could not retain the stationary assembly bodies.')
    for index in position.indices:
        expected = before[index].moved(cad.Pos(*tuple(movement))) if movement.length > 1.e-10 else before[index]
        if not expected.is_same(after[index]):
            # Different TopLoc hierarchy can represent the same parent and
            # transform. Check the partner and all 12 matrix coefficients.
            a, b = (part.location.wrapped.Transformation() for part in (expected, after[index]))
            if (not expected.wrapped.IsPartner(after[index].wrapped)
                    or any(abs(a.Value(row, col) - b.Value(row, col)) > (1.e-8 if col == 4 else 1.e-12)
                           for row in (1, 2, 3) for col in (1, 2, 3, 4))):
                raise ValueError('The rebuilt follower did not use the exact axial movement.')
    if abs(position.initial + position.contact.delta - position.travel) > CONTACT_TOLERANCE:
        raise ValueError(_LIMITS)
    assert_no_pair_penetration(tuple(after[index] for index in position.indices), after[position.support_index])
    return solved


def live_tangent_position(graph, identity):
    step = graph.feature_step(identity)
    if step is None or step.kind != TANGENT_KIND or step.id not in graph.results:
        raise ValueError('Choose an active solved Slider Tangency.')
    # The candidate already replays the rigid placement and common-solid
    # verification. Use its pre-relation state to read the reviewed contact.
    index = next(i for i, feature in enumerate(graph.features) if feature.id == step.id)
    return evaluate_tangent_relationship(step, graph.features[:index], graph.results, graph.body_names)
