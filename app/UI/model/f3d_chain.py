"""Compile successive solid edits from the evaluated feature graph."""

from struct import pack

from UI.model.f3d_edits import attach_face, drive_offset, select_body, feature_tags, fold_bodies
from UI.model.f3d_profiles import replace_profile
from UI.model.f3d_round import append_fillet
from UI.model.f3d_asm import _integer
from UI.model.f3d_steps import _source_indices
from UI.model.f3d_timeline import _Reader, _NULL_GUID, _timeline
from UI.model.f3d_topology import extruded_faces, rounded_faces, support_face, fillet_edges, tagged_solid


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
    previous, stock, changes = (), [], {}
    for step in steps:
        if step['kind'] not in ('extrude', 'fillet'):
            continue
        solids = tuple(graph.results[step['id']].solids())
        links = _source_indices(previous, solids)
        gone = set(range(len(previous))) - set(links)
        added = step.get('op') == 'new_body'
        if links.count(None) != 1 or len(gone) != int(not added):
            raise ValueError(f'Expected one created or modified body: {step["name"]}')
        creator = step['id'] if added else stock[gone.pop()]
        stock = [creator if i is None else stock[i] for i in links]
        changes[step['id']] = creator, solids[links.index(None)]
        previous = solids
    return changes, stock, previous


def assemble(doc, graph, plan, names, dimensioned=()):
    steps = plan['steps']
    timeline = iter(_timeline(doc.rows, doc.roots))
    labels, profiles = {}, {}
    sketch_index = 0
    removed = []
    changes, stock, solids = _updates(graph, steps)
    tags = feature_tags(doc)
    for step in steps:
        kind = step['kind']
        if kind == 'fillet':
            continue
        key, actual, _ = next(timeline, (None, None, None))
        if actual != kind:
            raise ValueError('Mismatched extrusion frame.')
        labels[step['id']] = key
        if kind == 'planar_sketch':
            profiles.update(replace_profile(doc, graph, plan, sketch_index, dimensioned=step['id'] in dimensioned))
            sketch_index += 1
        elif kind == 'extrude':
            if step['op'] != 'new_body':
                removed.append(_Reader(doc.get(key), 155).ref())
    if not stock or next(timeline, None):
        raise ValueError('Incomplete extrusion history.')
    fold_bodies(doc, [labels[k] for k in stock], removed, solids)
    states, radii = [], {}
    previous = None
    latest, owners, body_keys = {}, {}, {}
    for step, name in zip(steps, names, strict=True):
        kind = step['kind']
        key = labels.get(step['id'])
        if kind == 'datum_plane' and step['height'][1]:
            drive_offset(doc, key, step['height'][1])
        if kind == 'datum_plane' and 'face' in step['frame']:
            source, _ = changes[step['source']]
            origin = support_face(graph, step, latest[source])
            attach_face(doc, key, labels[source], owners[origin.owner], origin.token)
        if kind not in ('extrude', 'fillet'):
            continue
        source, solid = changes[step['id']]
        slot = stock.index(source)
        creator = labels[source]
        faces = latest.get(source, {})
        state = 3 + len(states)
        if kind == 'extrude':
            _state(doc, key, state)
            if step['op'] == 'new_body':
                body_keys[source] = profiles[step['id']].body_key
            else:
                select_body(doc, key, creator, previous, step['op'])
                _trim_tracker(doc, key)
            owner = tags[key][0]
            faces = extruded_faces(doc, graph, plan, step, profiles[step['id']], owner, solid, faces)
        else:
            step = dict(step, edges=[dict(edge) for edge in step['edges']])
            edges, operands = fillet_edges(graph, step, faces)
            fillet = append_fillet(doc, step, name, state, operands, after=previous, creator=creator)
            key, owner = fillet.feature, fillet.design_id
            radii[fillet.radius_name] = step['radius'][0]
            faces = rounded_faces(solid, owner, edges, faces)
        owners[owner] = key
        latest[source] = faces
        rows = tagged_solid(solid, faces, tags[creator][0], body_keys[source])
        rows[1][1][1] = _integer(slot)
        states.append((slot, rows))
        previous = key
    return states, radii
