"""Match a Loft's solved section boundaries to persistent native wall tokens."""

from copy import deepcopy
from math import isclose

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.TopTools import TopTools_ListOfShape

from UI.model.f3d_desktop import _SKETCH as _SKETCH_FEATURE
from UI.model.f3d_profiles import _placement
from UI.model.f3d_profiles_regions import Group, Use, selected_groups
from UI.model.f3d_records import ref, string
from UI.model.f3d_sketch import _CIRCLE, _ELLIPSE, _LINE, _SPLINE
from UI.model.f3d_steps import _source_indices
from UI.model.f3d_timeline import _Reader, _SKETCH, _SKETCH_DATA, _TIMELINE, _data
from UI.model.f3d_topology import Tag, _faces
from UI.model.fusion_history_profiles import sketch_curves
from UI.model.loft_section_sources import resolve_loft_section
from UI.model.profiles import native_sketch_edges


_TYPES = {'line': _LINE, 'circle': _CIRCLE, 'arc': _CIRCLE, 'ellipse': _ELLIPSE, 'spline': _SPLINE}


def _cap(faces, section):
    candidates = [face for face in faces if face.geom_type == cad.GeomType.PLANE
                  and isclose(face.area, section.area, rel_tol=1.e-7, abs_tol=1.e-7)
                  and (face.center() - section.center()).length < 2.e-6
                  and abs(face.normal_at().dot(section.normal_at())) > 1.-1.e-9]
    if len(candidates) != 1:
        raise ValueError('Cannot identify the planar Loft cap.')
    return candidates[0]


def _rim_walls(edge, walls, cap):
    """Find every piece of a curve after the Loft subdivides an end rim."""
    rim = set(cap.edges())
    hits = []
    length = 0.
    for i, face in enumerate(walls):
        for piece in face.edges():
            if piece not in rim:
                continue
            if all(edge.distance_to(piece.position_at(t)) < 3.e-6 for t in (0., .23, .6, .84, 1.)):
                hits.append(i)
                length += piece.length
    if not hits or not isclose(edge.length, length, abs_tol=3.e-6, rel_tol=1.e-7):
        raise ValueError('Incomplete Loft section boundary on the solid.')
    return set(hits)


def _interior_walls(edge, walls):
    """An intermediate section crosses the walls without leaving BREP edges.

    Intersect its curve with the trimmed faces to find the full spans, even
    when the corner of another profile falls in the middle of this curve.
    """
    source = TopTools_ListOfShape()
    source.Append(edge.wrapped)
    hits = []
    length = 0.
    for i, face in enumerate(walls):
        target = TopTools_ListOfShape()
        target.Append(face.wrapped)
        common = BRepAlgoAPI_Common()
        common.SetNonDestructive(True)
        common.SetArguments(source)
        common.SetTools(target)
        common.Build()
        if not common.IsDone():
            raise ValueError('Cannot intersect the interior Loft section with its walls.')
        pieces = cad.Compound.cast(common.Shape()).edges()
        if pieces:
            length += sum(piece.length for piece in pieces)
            hits.append(i)
    if not hits or not isclose(edge.length, length, abs_tol=3.e-6, rel_tol=1.e-7):
        raise ValueError('Incomplete or ambiguous intermediate Loft section curve.')
    return hits


def _station(solved, selection, curves, walls, cap):
    axes = solved.plane.x_dir, solved.plane.y_dir, solved.plane.z_dir
    edges = native_sketch_edges(solved.tools, tuple(axes[2]))
    group, = selected_groups(solved, {'curves': curves}, selection, range(len(curves)), axes)
    if len(group.loops) != 1 or group.atomic:
        raise ValueError('A solid Loft section must be a single profile without holes.')
    uses = []
    carriers = [[] for _ in walls]
    for use in group.loops[0]:
        if use.count != 1:
            raise ValueError('Loft does not yet support split sketch curves.')
        # Match the actual faces, not the sequence of OCCT edges. Two sketches
        # can start at different corners or traverse the boundary oppositely.
        edge = edges[use.tag]
        candidates = _rim_walls(edge, walls, cap) if cap is not None else _interior_walls(edge, walls)
        for i in candidates:
            carriers[i].append(len(uses))
        uses.append((use.tag, use.reverse))
    if not all(carriers):
        raise ValueError('Missing generating curve of a Loft wall.')
    frame = dict(origin=list(solved.plane.origin), u=list(axes[0]), v=list(axes[1]), normal=list(axes[2]))
    return dict(uses=uses, carriers=carriers, types=[c['type'] for c in curves], frame=frame)


def plan_step(graph, feature, step=None, length=None):
    """Plan a new-body, open sequence of solid sketch profiles with free ends.

    Accept either a Feature or a DesignStep. Store only JSON-compatible
    indices, so a later copy of the native document needs no OCCT objects.
    """
    from UI.model.fusion_history import _length, _signature

    spec = feature.parameters
    if (feature.kind != 'loft' or spec.get('operation', 'new_body') != 'new_body'
            or spec.get('guide_mode', 'rails') != 'rails'
            or spec.get('loft_tangent_edges') not in (None, 'merge', 'keep')
            or any(spec.get(k) for k in ('closed', 'guides', 'ends', 'rim_ends', 'hole_matches'))
            or set(spec) - {'operation', 'sections', 'base_id', 'guide_mode', 'closed', 'guides',
                            'ends', 'rim_ends', 'hole_matches', 'loft_tangent_edges'}):
        raise ValueError(f'Unsupported native Loft options: {feature.name}')
    selections = spec.get('sections', [])
    if len(selections) < 2 or any('sketch_id' not in s or 'face_reference' in s for s in selections):
        raise ValueError('Loft needs at least two planar sketch profiles.')
    sketches = [f for f in graph.features if f.kind in ('planar_sketch', 'rectangle_sketch') and not f.suppressed]
    indices = {f.id: i for i, f in enumerate(sketches) if f.kind == 'planar_sketch'}
    ids = [s['sketch_id'] for s in selections]
    if len(set(ids)) != len(ids) or set(ids) - indices.keys():
        raise ValueError('Loft requires distinct active planar sketches.')
    if length is None:
        variables = graph.values_for()

        def length(value):
            return _length(value, variables)

    bodies = tuple(graph.results[feature.id].solids())
    base = graph.results.get(spec.get('base_id'))
    old = tuple(base.solids()) if base is not None else ()
    sources = _source_indices(old, bodies)
    if len(bodies) != len(old)+1 or sources.count(None) != 1:
        raise ValueError('Expected exactly one new Loft body.')
    faces = _faces(bodies[sources.index(None)])
    profiles = [resolve_loft_section(s, graph.results[key])[1]
                for s, key in zip(selections, ids, strict=True)]
    caps = [_cap(faces, section) for section in (profiles[0], profiles[-1])]
    walls = [f for f in faces if f not in caps]
    if not walls or len(walls)+2 != len(faces):
        raise ValueError('Missing Loft walls or caps.')
    stations = []
    ends = {ids[0]: caps[0], ids[-1]: caps[1]}
    for selection, key in zip(selections, ids, strict=True):
        i = indices[key]
        solved = graph.results[key]
        _, curves = sketch_curves(sketches[i].parameters, solved, length)
        station = _station(solved, selection, curves, walls, ends.get(key))
        stations.append(dict(index=i, sketch_id=key, **station))
    # A periodic seam can split one wall into two OCCT faces with the same
    # generating curves. They have one persistent name in the result table.
    recipes = {}
    tokens = {caps[0]: 1, caps[1]: 2}
    for i, wall in enumerate(walls):
        key = tuple(tuple(s['carriers'][i]) for s in stations)
        tokens[wall] = recipes.setdefault(key, len(recipes)+3)
    for j, station in enumerate(stations):
        station['carriers'] = [recipe[j] for recipe in recipes]
    return dict(kind='loft', id=feature.id, name=feature.name, source=ids[0], op='new_body',
                sections=deepcopy(selections), stations=stations, wall_count=len(recipes),
                face_tokens=[tokens[f] for f in faces],
                merge=spec.get('loft_tangent_edges') != 'keep', expected=[_signature(b) for b in bodies])


def loft_faces(step, owner, solid):
    """Return persistent face names for the same solid used to plan this Loft."""
    faces = _faces(solid)
    if (len(step['face_tokens']) != len(faces)
            or set(step['face_tokens']) != set(range(1, step['wall_count']+3))):
        raise ValueError('The evaluated Loft topology changed.')
    return {f: Tag(owner, token) for f, token in zip(faces, step['face_tokens'], strict=True)}


def _native_sketch(doc, scope, station):
    r = _Reader(_data(doc.rows, scope, _SKETCH_FEATURE), 7)
    r.refs()
    if r.uint() != 1 or r.uint(1):
        raise ValueError('Invalid native Loft sketch.')
    owner = r.ref()
    if _data(doc.rows, owner, _SKETCH)[-15:-4] != ref(scope):
        raise ValueError('Invalid native Loft sketch owner.')
    r = _Reader(_data(doc.rows, owner, _SKETCH_DATA, extra=True), 4)
    matrix = r.ref()
    r.take(17)
    r.text(True)
    r.take(1)
    marker = string('crv_primary_id') + string('IntrinsicMetaTypeuint64')
    curves = []
    for key in r.refs():
        guid, data = doc.rows[key, False]
        if guid not in _TYPES.values():
            continue
        if not doc.get(key, guid == _SPLINE).endswith(ref(owner)):
            raise ValueError('Loft curve belongs to another sketch.')
        tag = _Reader(data, data.index(marker)+len(marker)).uint(8)
        curves.append((tag, guid))
    curves.sort()
    if ([g for _, g in curves] != [_TYPES[k] for k in station['types']]
            or len(set(t for t, _ in curves)) != len(curves)):
        raise ValueError('Loft sketch geometry differs from the planned section.')
    axes, _ = _placement(doc, matrix, station['frame'])
    flipped = axes[2].dot(cad.Vector(station['frame']['normal'])) < 0
    uses = []
    for index, reverse in station['uses']:
        tag, kind = curves[index]
        # MSketch conics always follow the native plane, even if the
        # original sketch was reflected when it was placed in that frame.
        use = Use(tag, 1, 1, reverse != (flipped and kind not in (_CIRCLE, _ELLIPSE)))
        uses.append(use)
    walls = [tuple(uses[k] for k in group) for group in station['carriers']]
    if flipped:
        uses.reverse()
    return owner, Group((tuple(uses),)), walls


def resolve_sections(doc, feature, step, labels=None, plan=None):
    """Resolve graph sketch IDs to earlier, linked MSketch scopes and entities."""
    timeline, = [b for (i, extra), (g, b) in doc.rows.items() if not extra and g == _TIMELINE]
    scopes = _Reader(timeline, 17).refs()
    before = [i for i in scopes[:scopes.index(feature)] if doc.rows[i, False][0] == _SKETCH_FEATURE]
    if labels is None and plan is not None:
        keys = [s['id'] for s in plan['steps'] if s['kind'] == 'planar_sketch']
        labels = dict(zip(keys, [i for i in scopes if doc.rows[i, False][0] == _SKETCH_FEATURE], strict=True))
    ids = [s['sketch_id'] for s in step['sections']]
    if (len(ids) < 2 or ids != [s['sketch_id'] for s in step['stations']]
            or len(ids) != len(set(ids)) or step['source'] != ids[0]):
        raise ValueError('Incomplete or reordered Loft sections.')
    resolved = []
    for station in step['stations']:
        if labels is None and not 0 <= station['index'] < len(before):
            raise ValueError('Missing native Loft sketch.')
        scope = labels.get(station['sketch_id']) if labels is not None else before[station['index']]
        if scope not in before:
            raise ValueError('Loft section must precede the feature.')
        owner, group, walls = _native_sketch(doc, scope, station)
        if (len(walls) != step['wall_count'] or not all(walls)
                or set().union(*walls) != set(group.loops[0])):
            raise ValueError('Incomplete Loft wall correspondence.')
        resolved.append((scope, owner, group, walls))
    if len(set(r[1] for r in resolved)) != len(ids):
        raise ValueError('Duplicate native Loft section.')
    return resolved
