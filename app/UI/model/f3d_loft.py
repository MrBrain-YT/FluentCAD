"""Native solid Loft on the B80 single-component desktop Design skeleton.

f3d_timeline maps B6678572-C095-4DD1-9348-614677DD0B4A to ('loft', 9).
plan_step(graph, feature[, step, length]) returns an ordinary dict with
kind, id, name, op, source (first sketch ID), sections (ordered selections),
merge and the resolved curve-to-wall mapping. The serialized feature is
a new solid with free ends. Each selection names one profile on a distinct
planar sketch via sketch_id and profile_key or profile_index. The planner
rejects rails, end constraints, holes and split sketch curves.

Use a constant-distance Extrude on source in the temporary graph. Populate
the sketches with replace_profile, then call
replace_loft(doc, feature, step, labels=labels).
feature is the numeric Extrude scope. The labels dict maps graph IDs to
native scope IDs, needed if the skeleton contains extra inserted sketches.
The return value exposes feature, design_id, body_key, sketches and sections.
loft_faces(step, owner, solid) supplies the face tags for tagged_solid.
Finish body edits that read fixed Extrude offsets before changing its type.
The caller writes the ASM state, snapshot and body bounds.

v9 stores a counted list of 2F3200BA v1 sections. Each section is immediately
followed by its group, with a 0x41 sketch-region pick. B0387387 v0 evaluates
the groups. Each tracked wall C6ACC94D v0 contains its section carriers.
The body follows the walls. Tokens 1 and 2 are the implicit caps.
"""

from copy import copy
from itertools import accumulate
from struct import pack
from typing import NamedTuple

from UI.model.f3d_desktop import (_BINDING, _COLLECTION, _EXTRUDE, _IDENTITY, _PARAMETER, _PROFILE,
                                  _SELECTION, _TRACKING, _registry)
from UI.model.f3d_edits import _DEPENDENCIES, _RECIPE, _find, _read, _recipe, _refs, _stamp, feature_tags
from UI.model.f3d_loft_sections import loft_faces, plan_step, resolve_sections
from UI.model.f3d_profiles import _BODY, _CARRIER, _SIDE, _TRACKED, _entry, _regions
from UI.model.f3d_records import ref, refs, string, wide
from UI.model.f3d_timeline import (_GRAPH, _MANAGER, _NULL_GUID, _Reader, _SUPPORT, _data,
                                   _feature_name, _owner)


__all__ = ['Loft', 'loft_faces', 'plan_step', 'replace_loft']

_LOFT = 'B6678572-C095-4DD1-9348-614677DD0B4A'
_SECTION = '2F3200BA-FDFB-48C6-97D4-71A4A0D86190'
_EVALUATION = 'B0387387-0FAA-4928-B189-FEB34071D524'
_TRACKED_WALL = 'C6ACC94D-2248-421C-BFC3-885A5026559F'
_RESULT = '5C069ACB-169F-4555-9792-815B4671DDA0'
_GROUP = '2CA5A1CD-C99B-4C9B-91AF-57989148E841'
_FLAG = '2DF7DA30-A4E4-4260-AFD1-D9C7154CB44B'
_COUNTER = 'DcLoftFeatureMetaType'


class Loft(NamedTuple):
    feature: int
    design_id: int
    body_key: int
    sketches: tuple[int, ...]
    sections: tuple[int, ...]


def _require(ok):
    if not ok:
        raise ValueError('Inconsistent native Loft skeleton.')


def _classes(doc):
    doc.add_class(_LOFT, '2EDC2536-D95B-4469-8ACA-DC07124D9C43', 9, 'Fusion')
    doc.add_class(_SECTION, '98542EB9-A4F2-4137-A808-DBB5B3CD6159', 1, 'Fusion')
    doc.add_class(_EVALUATION, '60F291CB-499B-4AB1-B0E5-340368671724', 0, 'Fusion')
    doc.add_class(_TRACKED_WALL, _RESULT, 0, 'Fusion')


def _remove_bindings(doc, distance, taper):
    """Free Loft ends have neither a distance nor a taper parameter."""
    root = _find(doc, _COLLECTION)
    row = doc.get(root)
    reader = _Reader(row, 11)
    count, registry = reader.uint(), reader.ref()
    reader.take(1)
    members = reader.refs()
    _require(count == len(members))
    entries = []
    removed = set()
    for member in members:
        data = _data(doc.rows, member, _PARAMETER)
        r = _Reader(data, 12)
        r.text(True)
        r.uint()
        binding = r.ref() if data[r.pos] else r.uint(1)
        expr = r.text(True)
        r.take(9)
        role, _, unit, name = (r.text(True) for _ in range(4))
        entries.append((name, member))
        if binding not in (distance, taper):
            continue
        owner = _data(doc.rows, binding, _BINDING)
        _require(_read(owner, 33) == member)
        if binding == taper:
            _require((role, unit) == ('TaperAngle', 'deg') and data[-20:-12] == bytes(8))
        else:
            _require((role, unit) == ('AlongDistance', 'mm'))
            # A caller accidentally using an authored extent must not lose
            # its expression when removing the disposable skeleton.
            float(expr.removesuffix(' mm'))
        removed.add(member)
        del doc.rows[_read(owner, len(owner)-23), False]
        del doc.rows[binding, False], doc.rows[binding, True], doc.rows[member, False]
    header = doc.get(registry)[:5]
    _require(len(removed) == 2 and doc.get(registry) == _registry(header, root, entries))
    entries = [(name, key) for name, key in entries if key not in removed]
    doc.set(root, row[:11] + pack('<I', len(entries)) + row[15:27]
            + refs([key for _, key in entries]) + row[reader.pos:])
    doc.set(registry, _registry(header, root, entries))


def _serial(doc, feature):
    manager = _find(doc, _MANAGER)
    row = doc.get(manager)
    reader = _Reader(row, 6)
    reader.refs()
    start = reader.pos
    counts = {reader.text(): reader.uint(8) for _ in range(reader.uint())}
    serial = counts[_COUNTER] = counts.get(_COUNTER, 0)+1
    key = 'DcExtrudeFeatureMetaType'
    counts.pop(key, None)
    for (obj, extra), (guid, data) in doc.rows.items():
        if not extra and obj != feature and guid == _EXTRUDE:
            fields = _Reader(data, data.index(_NULL_GUID)+len(_NULL_GUID)+3)
            fields.refs()
            fields.uint()
            fields.text(True)
            counts[key] = max(counts.get(key, 0), fields.uint(8))
    counters = b''.join(string(k) + pack('<Q', v) for k, v in sorted(counts.items()))
    doc.set(manager, row[:start] + pack('<I', len(counts)) + counters + row[reader.pos:])
    return serial


def _dependencies(doc, old, updated):
    """Replace both directions without changing links between unrelated rows."""
    table = _find(doc, _DEPENDENCIES)
    data = doc.get(table)
    r = _Reader(data, 7)
    out = bytearray(data[:7])
    for inverse in (False, True):
        if inverse:
            out.extend(ref(r.ref()))
        groups = {}
        for _ in range(r.uint()):
            owner = r.ref()
            links = [(r.ref(), r.uint()) for _ in range(r.uint())]
            if inverse:
                links = [(k, flag) for k, flag in links if k not in old]
            elif owner in old:
                continue
            if links:
                groups[owner] = links
        for src, links in updated.items():
            for dst, flag in links:
                owner, target = (dst, src) if inverse else (src, dst)
                groups.setdefault(owner, []).append((target, flag))
        out.extend(pack('<I', len(groups)))
        for owner, links in groups.items():
            _require((owner, False) in doc.rows)
            out.extend(ref(owner) + pack('<I', len(links)))
            for key, flag in links:
                _require((key, False) in doc.rows)
                out.extend(ref(key) + pack('<I', flag))
    r.end()
    doc.set(table, bytes(out))


def _picks(doc, feature, evaluation, source_group, resolved):
    """Build consecutive section/group records and individual profile picks."""
    group_data = _data(doc.rows, source_group, _GROUP)
    member = _read(group_data, 10)
    pick_data = _data(doc.rows, member, _SELECTION)
    _require(group_data.endswith(ref(feature)) and pick_data.endswith(ref(feature)))
    flag = _data(doc.rows, _read(group_data, 27), _FLAG)
    path = _data(doc.rows, _read(pick_data, len(pick_data)-82), _IDENTITY)
    identity = max(_Reader(b, 6).uint(8) for g, b in doc.rows.values() if g == _IDENTITY)
    scope = doc.get(feature)
    revision = doc.get(_read(scope, len(scope)-13))[-16:-8]
    sections, groups, picks = [], [], []
    links = {}
    for i, (sketch, owner, region, _) in enumerate(resolved):
        # A construction group closes through its next two indexed records.
        section, group, gs, gc = (doc.allocate() for _ in range(4))
        doc.rows[gc, False] = doc.rows[_read(group_data, 72), False]
        # The first pick retains the original identity, profile and revisions.
        if not i:
            attr = _read(group_data, 27)
            ps, pc, profile, route = (_read(pick_data, off) for off in
                                      (len(pick_data)-23, len(pick_data)-37, 6, len(pick_data)-82))
            pick = member
            _data(doc.rows, profile, _PROFILE)
        else:
            pick, ps, pc, profile, route, attr = (doc.allocate() for _ in range(6))
            doc.rows[pc, False] = doc.rows[_read(pick_data, len(pick_data)-37), False]
            doc.rows[attr, False] = _FLAG, flag
            doc.rows[route, False] = _IDENTITY, path[:6] + pack('<Q', identity+i) + path[14:]
        sections.append(section)
        groups.append(group)
        picks.append(pick)
        doc.rows[section, False] = _SECTION, bytes(14) + ref(feature) + ref(group) + pack('<I', 2)
        doc.rows[group, True] = doc.rows[pick, True] = doc.rows[feature, True]
        doc.rows[profile, False] = _PROFILE, bytes(6) + ref(pick) + _regions([region])
        doc.rows[profile, True] = _TRACKING, bytes(4)
        # Keep the asset GUID and evaluated status, change the MSketch ID.
        selected = (bytes(6) + ref(profile) + pick_data[17:97] + wide(str(owner))
                    + pack('<Q', 1) + refs([route]) + pick_data[-71:-37]
                    + ref(pc) + b'\1\0\0' + ref(ps) + b'\0' + ref(feature))
        grouped = (bytes(6) + refs([pick]) + bytes(2) + refs([attr]) + group_data[38:-37]
                   + ref(gc) + b'\1\0\0' + ref(gs) + b'\0' + ref(feature))
        doc.rows[pick, False] = _SELECTION, selected
        doc.rows[group, False] = _GROUP, grouped
        row = doc.get(sketch)
        version = doc.get(_read(row, len(row)-13))[-27:-8]
        _require(version.startswith(ref(sketch)))
        doc.rows[ps, False] = _SUPPORT[13], _stamp(ref(pick) + revision, [version])
        doc.rows[gs, False] = _SUPPORT[13], _stamp(ref(group) + revision, [ref(pick) + revision])
        links[group] = [(pick, 1)]
        links[pick] = [(sketch, 4)]
    del doc.rows[source_group, False], doc.rows[source_group, True]
    del doc.rows[_read(group_data, 86), False], doc.rows[_read(group_data, 72), False]
    ev = doc.get(evaluation)
    _require(ev[6:17] == ev[-11:] == ref(feature))
    doc.rows[evaluation, False] = _EVALUATION, ev
    stamp = _read(ev, len(ev)-23)
    doc.set(stamp, _stamp(doc.get(stamp)[-27:-8], [ref(g) + revision for g in groups]))
    links[evaluation] = [(g, 1) for g in groups]
    return sections, groups, picks, links


def _track(doc, data, resolved, count, design_id):
    """Replace temporary extrusion carriers but keep the result body identity."""
    tracked = _read(data, len(data)-59)
    r = _Reader(_data(doc.rows, tracked, _TRACKED), 6)
    *sides, (body, old_key) = [(r.ref(), r.uint(8)) for _ in range(r.uint())]
    _require(r.uint(8) == old_key+1)
    r.end()
    for side, _ in sides:
        carrier = _read(_data(doc.rows, side, _SIDE), 10)
        _data(doc.rows, carrier, _CARRIER)
        del doc.rows[side, False], doc.rows[carrier, False]
    results = []
    for wall in range(count):
        children = []
        for _, _, _, walls in resolved:
            for use in walls[wall]:
                side, carrier = doc.allocate(), doc.allocate()
                # Each Loft carrier has one curve and empty neighbour lists.
                payload = bytes(6) + pack('<III', 1, 0, 1) + _entry(use, 1) + bytes(8)
                doc.rows[carrier, False] = _CARRIER, payload
                doc.rows[side, False] = _SIDE, bytes(5) + b'\1' + bytes(4) + ref(carrier) + b'\0'
                children.append(side)
        result = doc.allocate()
        doc.rows[result, False] = _TRACKED_WALL, bytes(6) + refs(children)
        doc.rows[result, True] = _RESULT, bytes(5)
        results.append(result)
    results.append(body)
    body_key = count+3
    # A subsequent boolean may already select this body. Its recipe stores
    # the creator's result ordinal, which changes when the wall count changes.
    if body_key != old_key and _RECIPE in doc.classes:
        old_recipe = _recipe(doc, design_id, next_tag=old_key)
        new_recipe = _recipe(doc, design_id, next_tag=body_key)
        for key, record in doc.rows.items():
            if record == old_recipe:
                doc.rows[key] = new_recipe
    table = b''.join(ref(k) + pack('<Q', i) for i, k in enumerate(results, 3))
    doc.set(tracked, bytes(6) + pack('<I', len(results)) + table + pack('<Q', body_key+1))
    row = _data(doc.rows, body, _BODY)
    r = _Reader(row, 7)
    r.text(True)
    r.take(8)
    start = r.pos
    r.text()
    r.take(4*r.uint())
    tokens = sorted(map(str, range(1, body_key)))
    offsets = list(accumulate(map(len, tokens), initial=0))
    table = string(''.join(tokens)) + pack(f'<I{len(offsets)}I', len(offsets), *offsets)
    doc.set(body, row[:start] + table + row[r.pos:])
    return body_key


def replace_loft(doc, feature, step, *, labels=None, plan=None, name=None, **kwargs) -> Loft:
    """Atomically convert a labeled B80 new-body Extrude into a solid Loft.

    The default name, body link, ASM state, persistent feature ID, timeline
    position and evaluation timestamp come from the supplied scope.
    """
    target, doc = doc, copy(doc)
    doc.rows, doc.classes = doc.rows.copy(), doc.classes.copy()
    data = _data(doc.rows, feature, _EXTRUDE)
    _require(step['kind'] == 'loft' and step['op'] == 'new_body' and step['wall_count'] > 0
             and _Reader(data, 13).uint() == 4 and data.index(_NULL_GUID) == 174)
    resolved = resolve_sections(doc, feature, step, labels, plan)
    _classes(doc)
    distance, evaluation, taper, group = (_read(data, off) for off in (57, 68, 80, 136))
    fields = _Reader(data, 253)
    old = fields.refs()
    _require(old == [group, _read(doc.get(group), 10), distance, taper, evaluation])
    state = fields.uint()
    _require(fields.text(True) == 'Extrude')
    fields.uint(8)
    previous_name = fields.text(True)
    name = previous_name if name is None else name
    _require(fields.pos == len(data)-66 and name and '\0' not in name)
    _remove_bindings(doc, distance, taper)
    sections, groups, picks, links = _picks(doc, feature, evaluation, group, resolved)
    children = [k for pair in zip(groups, picks, strict=True) for k in pair] + [evaluation]
    order = [k for pair in zip(picks, groups, strict=True) for k in pair] + [evaluation]

    def replace_members(nodes, new):
        _require(all(nodes.count(obj) == 1 for obj in old))
        remaining = [obj for obj in nodes if obj not in old]
        start = remaining.index(feature)
        return remaining[:start] + new + remaining[start:]

    _refs(doc, _find(doc, _GRAPH), 18, lambda nodes: replace_members(nodes, order))
    _refs(doc, _owner(doc.rows, feature), 4, lambda nodes: replace_members(nodes, children), True)
    _dependencies(doc, old, links)
    design_id = feature_tags(doc)[feature][0]
    body_key = _track(doc, data, resolved, step['wall_count'], design_id)
    # v9 standard prefix, no centerline, free ends, no rails, open solid.
    end = pack('<i', -1) + bytes(14)
    prefix = (data[:10] + b'\1\1\1' + pack('<BIB', step['merge'], 4, 0)
              + end + refs([]) + pack('<BBI', 0, 1, 0) + ref(evaluation) + refs(sections) + end)
    row = (prefix + data[147:253] + refs(children) + pack('<I', state) + wide('Loft')
           + pack('<Q', _serial(doc, feature)) + wide(name) + data[-66:])
    doc.rows[feature, False] = _LOFT, row
    _require(_feature_name(doc.rows, feature, 'loft', set(children)) == name)
    result = Loft(feature, design_id, body_key,
                  tuple(owner for _, owner, _, _ in resolved), tuple(sections))
    target.rows, target.classes, target.next_id = doc.rows, doc.classes, doc.next_id
    return result
