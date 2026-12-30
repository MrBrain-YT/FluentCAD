"""Compile successive solid edits from the evaluated feature graph."""

from struct import pack

from UI.model.f3d_edits import attach_face, drive_offset, select_body, feature_tags, fold_bodies
from UI.model.f3d_profiles import replace_profile
from UI.model.f3d_program import bindings, output_count, PATTERNS, PROFILE_SOLIDS, SOLID_STEPS
from UI.model.f3d_rotational_faces import copied_faces, repeated_faces, revolved_faces
from UI.model.f3d_round import append_fillet
from UI.model.f3d_asm import _integer
from UI.model.f3d_steps import _source_indices
from UI.model.f3d_timeline import _Reader, _NULL_GUID, _timeline
from UI.model.f3d_topology import extruded_faces, rounded_faces, support_face, fillet_edges, retained_faces, tagged_solid


def _state(doc, key, state):
    data = doc.get(key)
    fields = _Reader(data, data.index(_NULL_GUID) + len(_NULL_GUID) + 3)
    fields.refs()
    updated = data[:fields.pos] + pack('<I', state) + data[fields.pos+4:]
    doc.set(key, updated[:-47] + pack('<I', state-1) + updated[-43:])


def _trim_tracker(doc, key):
    """An update produces side faces; only a creation also produces a body."""
    row = doc.get(key)
    tracker = _Reader(row, len(row)-59).ref()
    data = doc.get(tracker)
    r = _Reader(data, 6)
    count = r.uint()
    r.take(19*(count-1))
    start = r.pos
    body = r.ref()
    serial = r.uint(8)
    if not doc.rows[body, False][0].startswith('ABA79B') or r.uint(8) != serial+1:
        raise ValueError('Unexpected extrusion body tracking record.')
    r.end()
    del doc.rows[body, False], doc.rows[body, True]
    doc.set(tracker, data[:6] + pack('<I', count-1) + data[10:start] + pack('<Q', serial))


def _updates(graph, steps):
    """Match unchanged occurrences before assigning an edit to a persistent slot."""
    previous, stock, changes, seeds, retained = (), [], {}, {}, {}
    for step in steps:
        kind, key = step['kind'], step['id']
        if kind not in SOLID_STEPS:
            continue
        solids = tuple(graph.results[key].solids())
        links = _source_indices(previous, solids)
        gone = set(range(len(previous))) - set(links)
        added = step.get('op') == 'new_body'
        copies = output_count(step)
        if links.count(None) != copies or len(gone) != int(not added):
            raise ValueError(f'Cannot map the bodies of {step["name"]} to the next state.')
        if kind in PATTERNS:
            seeds[key] = stock[step['seed_index']]
        updates, current = [], []
        for solid, old in zip(solids, links, strict=True):
            if old is not None:
                current.append(stock[old])
                # Legacy array creation can copy the seed's entire OCCT
                # topology. A boolean in contrast may split a coincident
                # face of an otherwise unaffected neighbouring body.
                if kind in PATTERNS and not solid.is_same(previous[old]):
                    retained.setdefault(key, []).append((stock[old], solid))
            else:
                if added:
                    creator = (key, len(updates)) if kind in PATTERNS else key
                else:
                    creator = stock[gone.pop()]
                current.append(creator)
                updates.append((creator, solid))
        changes[key] = updates
        previous, stock = solids, current
    return changes, seeds, stock, previous, retained


def _prepare(doc, graph, plan, dimensioned):
    steps = plan['steps']
    labels, copies, unused = bindings(_timeline(doc.rows, doc.roots), steps)
    unused.update(labels[s['id']] for s in steps if s['kind'] == 'loft')
    profiles = {}
    sketches = [s for s in steps if s['kind'] == 'planar_sketch']
    for index, step in enumerate(sketches):
        profiles.update(replace_profile(doc, graph, plan, index,
                                        dimensioned=step['id'] in dimensioned, skip=unused))
    return labels, copies, profiles


def _snapshot(slot, solid, faces, tag, body_key):
    rows = tagged_solid(solid, faces, tag, body_key)
    rows[1][1][1] = _integer(slot)
    return slot, rows


def _specialize(doc, steps, names, labels, body_keys):
    # All body references have now been selected. These scopes no longer
    # need the generic Extrude record layout used to allocate each result.
    for step, name in zip(steps, names, strict=True):
        if step['kind'] == 'revolve':
            from UI.model.f3d_revolve import replace_revolve

            replace_revolve(doc, labels[step['id']], step, name=name)
        elif step['kind'] == 'loft':
            from UI.model.f3d_loft import replace_loft

            result = replace_loft(doc, labels[step['id']], step, labels=labels, name=name)
            if result.body_key != body_keys[step['id']]:
                raise ValueError('Loft result lost its ASM body identity.')


def assemble(doc, graph, plan, names, dimensioned=()):
    steps = plan['steps']
    changes, seeds, stock, solids, retained = _updates(graph, steps)
    labels, copies, profiles = _prepare(doc, graph, plan, dimensioned)
    tags = feature_tags(doc)
    removed = [_Reader(doc.get(labels[s['id']]), 155).ref() for s in steps
               if s['kind'] in (*PROFILE_SOLIDS, *PATTERNS) and s['op'] != 'new_body']
    if not stock:
        raise ValueError('Incomplete solid history.')
    fold_bodies(doc, [labels[k] for k in stock], removed, solids)
    states, dimensions = [], {}
    previous = None
    latest, owners, body_keys = {}, {}, {}
    slots = {source: i for i, source in enumerate(stock)}
    for step, name in zip(steps, names, strict=True):
        kind, identity = step['kind'], step['id']
        key = labels.get(identity)
        if kind == 'datum_plane' and step['height'][1]:
            drive_offset(doc, key, step['height'][1])
        if kind == 'datum_plane' and 'face' in step['frame']:
            faces = {f: tag for body in latest.values() for f, tag in body.items()}
            origin = support_face(graph, step, faces)
            source, = [k for k, body in latest.items() if origin in body.values()]
            attach_face(doc, key, labels[source], owners[origin.owner], origin.token)
        if kind not in SOLID_STEPS:
            continue
        state = 3 + len(states)
        for source, unchanged in retained.get(identity, ()):
            latest[source] = retained_faces(unchanged, latest[source])
        if kind in PATTERNS:
            from UI.model.f3d_pattern import replace_pattern

            seed = seeds[identity]
            operand = labels[step['seed_id']] if step['op'] != 'new_body' else None
            pattern = replace_pattern(doc, copies[identity], step, creator=labels[seed], previous=previous,
                                      name=name, state=state, face_tags=latest[seed].values(),
                                      seed_feature=operand)
            if operand is not None:
                (source, solid), = changes[identity]
                if source != seed:
                    raise ValueError('Pattern modified a different participant.')
                faces = repeated_faces(solid, latest[seed], tags[operand][0], pattern, step)
                latest[seed] = faces
                states.append((_snapshot(slots[seed], solid, faces, tags[labels[seed]][0], body_keys[seed]),))
                previous = pattern.feature
                continue
            images = []
            for (source, solid), instance in zip(changes[identity], pattern.instance_ids, strict=True):
                faces = copied_faces(solid, latest[seed], pattern.design_id, instance)
                latest[source] = faces
                images.append(_snapshot(slots[source], solid, faces, pattern.design_id, len(images)+1))
            previous = pattern.feature
            states.append(tuple(images))
            continue
        (source, solid), = changes[identity]
        if source in copies or isinstance(source, tuple):
            raise ValueError('Selecting individual results of a pattern is not supported.')
        creator = labels[source]
        faces = latest.get(source, {})
        if kind in PROFILE_SOLIDS:
            _state(doc, key, state)
            owner = tags[key][0]
            if step['op'] != 'new_body':
                select_body(doc, key, creator, previous, step['op'])
                _trim_tracker(doc, key)
            elif kind == 'loft':
                body_keys[source] = step['wall_count']+3
            else:
                body_keys[source] = profiles[identity].body_key
            if kind == 'loft':
                from UI.model.f3d_loft import loft_faces

                faces = loft_faces(step, owner, solid)
            else:
                identify = revolved_faces if kind == 'revolve' else extruded_faces
                faces = identify(doc, graph, plan, step, profiles[identity], owner, solid, faces)
        else:
            step = dict(step, edges=[dict(edge) for edge in step['edges']])
            edges, operands = fillet_edges(graph, step, faces)
            fillet = append_fillet(doc, step, name, state, operands, after=previous, creator=creator)
            key, owner = fillet.feature, fillet.design_id
            dimensions[fillet.radius_name] = step['radius'][0]
            faces = rounded_faces(solid, owner, edges, faces)
        owners[owner] = key
        latest[source] = faces
        states.append((_snapshot(slots[source], solid, faces, tags[creator][0], body_keys[source]),))
        previous = key
    _specialize(doc, steps, names, labels, body_keys)
    return states, dimensions, {operation: slots[seed] for operation, seed in seeds.items()}
