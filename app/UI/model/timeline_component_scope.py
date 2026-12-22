"""Conservative, read-only component participation for evaluated Timeline steps."""

from collections import Counter
from colorsys import hls_to_rgb
from dataclasses import dataclass
from functools import lru_cache
from hashlib import blake2s

from UI.model.component_graph import (
    ASSEMBLY_JOINT_KINDS, DETACHED_KIND, EXTERNAL_KIND, LINKED_KIND, REMOVE_KINDS, ComponentAssignment, ComponentCreation,
)
from UI.model.component_placement import PLACEMENT_KIND, POSITION_SET_KIND, RIGID_POSITION_SET_KIND, has_offset, rigid_position_set_arguments


@dataclass(frozen=True)
class Affiliation:
    occurrences: tuple = ()
    keep_visible: bool = True
    context: tuple = ()


@dataclass(frozen=True)
class TimelineComponents:
    affiliations: dict
    names: dict
    colors: dict

    def visible(self, active, *, protected=()):
        """Only hide steps positively proved to be exclusive to other components."""
        if active not in self.names:
            return set(self.affiliations)
        visible = set(protected)
        visible.update(key for key, scope in self.affiliations.items()
                       if scope.keep_visible or active in scope.occurrences)
        pending = list(visible)
        while pending:
            for dependency in self.affiliations.get(pending.pop(), Affiliation()).context:
                if dependency not in visible:
                    visible.add(dependency)
                    pending.append(dependency)
        return visible

    def swatches(self, feature_id):
        return tuple(self.colors[key] for key in self.affiliations.get(feature_id, Affiliation()).occurrences
                     if key in self.colors)


@lru_cache(maxsize=512)
def component_color(occurrence):
    """Stable across rename, visibility, undo, or inserting other components."""
    digest = blake2s(occurrence.encode('utf-8'), digest_size=6).digest()
    hue = int.from_bytes(digest[:2], 'big') / 65536.
    light = .53 + (digest[2] % 4) * .045
    sat = .59 + (digest[3] % 4) * .07
    channels = [round(channel * 255) for channel in hls_to_rgb(hue, light, sat)]
    return '#' + ''.join(f'{channel:02x}' for channel in channels)


def _body_state(result, labels):
    if not callable(getattr(result, 'solids', None)):
        return None
    bodies = tuple(result.solids())
    if not bodies:
        return None
    if len(bodies) != len(labels):
        return {}, True
    counts = Counter(labels)
    return ({name: body for name, body in zip(labels, bodies, strict=True)
             if name is not None and counts[name] == 1},
            any(name is None or count != 1 for name, count in counts.items()))


def _joint_participants(feature, results, occurrences, creation_ids):
    from UI.model.joint_origin import JointOrigin

    args = feature.parameters
    if feature.kind not in ASSEMBLY_JOINT_KINDS:
        return (), False
    if 'anchor' in args and 'movers' in args:
        endpoints = [entry.get('origin') for entry in (args['anchor'], *args['movers']) if isinstance(entry, dict)]
    else:
        endpoints = [args.get('moving'), args.get('stationary')]
    known, uncertain = set(), not endpoints
    for identity in endpoints:
        origin = results.get(identity)
        if not isinstance(origin, JointOrigin):
            uncertain = True
            continue
        for occurrence in (origin.occurrence, origin.opposite_occurrence) if origin.opposite else (origin.occurrence,):
            if occurrence in occurrences:
                known.add(occurrence)
            else:
                uncertain = True  # global/root endpoint must remain visible
    if creation := creation_ids.get(args.get('component')):
        known.add(creation)
    return tuple(sorted(known)), uncertain


def _semantic_context(feature, by_id, results):
    """Do not treat the whole earlier solid aggregate as an inactive component's explicit input."""
    from UI.model.feature_graph import feature_dependencies
    from UI.model.joint_origin import JointOrigin

    args = feature.parameters
    deps = feature_dependencies(feature)
    direct = {key for key in deps if key in by_id and (
        by_id[key].kind in ('datum_plane', 'datum_axis', 'datum_point', 'rectangle_sketch',
                           'planar_sketch', 'spatial_sketch', 'component_create')
        or isinstance(results.get(key), JointOrigin))}
    if feature.kind in ('material_mirror', 'feature_pattern'):
        selected = args.get('ordered_pattern', args).get('steps', ())
        if isinstance(selected, list):
            direct.update(item['step_id'] for item in selected
                          if isinstance(item, dict) and isinstance(item.get('step_id'), str) and item['step_id'] in by_id)
        if isinstance(args.get('seed_id'), str) and args['seed_id'] in by_id:
            direct.add(args['seed_id'])
    return tuple(sorted(direct - {feature.id}))


def timeline_components(graph, features=None):
    """Project successful assignments and native body deltas without a rebuild."""
    if graph is None:
        return TimelineComponents({}, {}, {})
    records = graph.features if features is None else features
    if not any(step.kind in ('component_create', EXTERNAL_KIND, DETACHED_KIND) for step in records):
        return TimelineComponents({}, {}, {})
    by_id = {step.id: step for step in records}
    results = graph.results
    definitions, names, creation_ids, owners = {}, {}, {}, {}
    scopes, before, previous_birth, previous_solid, birth_other = {}, ({}, False), set(), None, set()
    for feature in records:
        key = feature.id
        # Invalid or suppressed records remain visible without guessed ownership;
        # avoid asking their unavailable parameters for geometry evidence.
        if key in graph.blocked or key not in results:
            scopes[key] = Affiliation()
            previous_birth, birth_other = set(), set()
            continue
        result = results[key]
        context = _semantic_context(feature, by_id, results)
        if isinstance(result, ComponentCreation):
            occurrence = result.occurrence.identity
            definitions[result.definition.identity] = occurrence
            creation_ids[key] = occurrence
            names[occurrence] = result.definition.name
            scopes[key] = Affiliation((occurrence,), False, context)
            previous_birth, birth_other = set(), set()
            continue
        if isinstance(result, ComponentAssignment):
            destination = definitions.get(result.definition_id)
            source = {owners.get(identity) for identity in result.body_ids}
            assigned = set(result.body_ids)
            next_to_birth = previous_birth & assigned if feature.input_id == previous_solid else set()
            if destination is not None and next_to_birth:
                # A verified assignment adjacent to the creation of these exact
                # new names gives the creation an owner. Later transfers do
                # not relabel old steps or impersonate the active context.
                prior = scopes[previous_solid]
                at_birth = {destination, *birth_other}
                if previous_birth - next_to_birth:
                    at_birth.add(None)
                known = tuple(sorted(x for x in at_birth if x is not None))
                scopes[previous_solid] = Affiliation(known, None in at_birth, prior.context)
                source = {owners.get(identity) for identity in assigned - next_to_birth}
            for identity in assigned:
                if destination is None:
                    owners.pop(identity, None)
                else:
                    owners[identity] = destination
            all_owners = {destination, *source}
            scopes[key] = Affiliation(tuple(sorted(x for x in all_owners if x is not None)),
                                      None in all_owners, context)
            previous_birth, birth_other = set(), set()
            continue

        if feature.kind in (EXTERNAL_KIND, DETACHED_KIND):
            from UI.model.external_component import external_member_ids

            occurrence = feature.parameters['occurrence']
            names[occurrence] = (feature.parameters['basename'][:-5] if feature.kind == EXTERNAL_KIND
                                 else feature.parameters['name'])
            if feature.kind == DETACHED_KIND:
                definitions[feature.parameters['definition']] = occurrence
            creation_ids[key] = occurrence
            for identity in external_member_ids(feature):
                owners[identity] = occurrence
            scopes[key] = Affiliation((occurrence,), False, context)
            before = _body_state(result, graph.body_names.get(key, ())) or ({}, True)
            previous_solid = key
            previous_birth, birth_other = set(), set()
            continue

        if feature.kind == LINKED_KIND:
            from UI.model.linked_occurrence import member_name

            args = feature.parameters
            source, occurrence = args['original'], args['occurrence']
            names[occurrence] = names[source]
            creation_ids[key] = occurrence
            for identity in args['members']:
                owners[member_name(key, identity)] = occurrence
            scopes[key] = Affiliation((source, occurrence), False, context)
            before = _body_state(result, graph.body_names.get(key, ())) or ({}, True)
            previous_solid = key
            previous_birth, birth_other = set(), set()
            continue

        removal = feature.parameters if feature.kind in REMOVE_KINDS else None
        removed_occurrence = removal['occurrence'] if removal is not None else None
        if removal is not None and not removal['body_ids']:
            scopes[key] = Affiliation((removed_occurrence,), False, context)
            previous_birth, birth_other = set(), set()
            continue
        after = _body_state(result, graph.body_names.get(key, ()))
        if after is None and feature.kind != 'delete_body' and feature.kind not in REMOVE_KINDS:
            from UI.model.joint_origin import JointOrigin
            if isinstance(result, JointOrigin):
                attached = (result.occurrence, result.opposite_occurrence) if result.opposite else (result.occurrence,)
                scopes[key] = Affiliation(tuple(sorted(set(x for x in attached if x in names))),
                                          any(x not in names for x in attached), context)
            else:
                scopes[key] = Affiliation(context=context)
            previous_birth, birth_other = set(), set()
            continue

        prior_bodies, prior_ambiguous = before
        next_bodies, next_ambiguous = after or ({}, False)
        created = next_bodies.keys() - prior_bodies.keys()
        changed = (prior_bodies.keys() - next_bodies.keys()) | {
            name for name in prior_bodies.keys() & next_bodies.keys()
            if not prior_bodies[name].is_same(next_bodies[name])}
        tracked = {owners.get(identity) for identity in changed}
        if feature.kind == 'combine':
            from UI.model.component_combine_scope import consumed_component_combine_tools

            for identity in consumed_component_combine_tools(feature):
                owners.pop(identity, None)
        participants, unknown = _joint_participants(feature, results, names, creation_ids)
        tracked.update(participants)
        if removal is not None:
            if removed_occurrence is not None:
                tracked.add(removed_occurrence)
            for identity in removal['body_ids']:
                owners.pop(identity, None)
        if feature.kind == PLACEMENT_KIND and feature.parameters.get('occurrence') in names:
            tracked.add(feature.parameters['occurrence'])
        if feature.kind == POSITION_SET_KIND:
            tracked.update(row['occurrence'] for row in feature.parameters['placements']
                           if row['occurrence'] in names and has_offset(row['translation']))
        if feature.kind == RIGID_POSITION_SET_KIND:
            tracked.update(row[1] for row in rigid_position_set_arguments(feature.parameters)
                           if row[1] in names and not row[-1].is_stationary())
        complete = not (prior_ambiguous or next_ambiguous or unknown)
        if created:
            tracked.update(owners.get(identity) for identity in created)
        scopes[key] = Affiliation(tuple(sorted(x for x in tracked if x is not None)),
                                  not tracked or None in tracked or not complete, context)
        previous_birth = set(created) if complete else set()
        birth_other = {owners.get(identity) for identity in changed} | set(participants)
        previous_solid = key
        before = next_bodies, next_ambiguous

    return TimelineComponents(scopes, names, {key: component_color(key) for key in names})
