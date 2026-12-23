"""Stable exact per-set face offsets committed as one solid operation."""
import math

import build123d as cad

from UI.model.exact_face_offset import _planar_offset, _round_offset
from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.offset_face_chain import TangentFaceGraph
from UI.model.offset_round_stock import offset_round_stock
from UI.model.prismatic_face_offset import offset_prismatic_caps
from UI.model.replace_face import MAX_REPLACE_FACES, replace_planar_support_sets
from UI.model.round_surface_support import ROUND_SUPPORT_TYPES
from UI.model.advanced_solid_offsets import (
    ADVANCED_SOLID_OFFSETS,PRISMATIC_OFFSET_PROFILE,offset_closed_torus,offset_prismatic_side_and_cap_sets,
)


from UI.model.offset_cylindrical_passages import (
    CYLINDRICAL_BORE_CAP_OFFSET, CYLINDRICAL_PASSAGE_OFFSET,
    offset_cylindrical_bores_and_caps, offset_cylindrical_passages,
)
from UI.model.offset_tapered_passages import TAPERED_PASSAGE_OFFSET, TAPERED_PASSAGE_WALL_OFFSET, offset_caps_with_tapered_passages
from UI.model.stepped_round_offsets import STEPPED_ROUND_PROFILE,offset_stepped_round_stock

OFFSET_FACE_SETS = 'offset_face_sets'
MAX_OFFSET_SETS = 12
_TOLERANCE = 1.e-7


def _face_ids(values, size):
    values = tuple(values)
    if (not values or any(type(i) is not int or not 0 <= i < size for i in values)
            or len(set(values)) != len(values)):
        raise ValueError('Each offset set needs distinct faces from the solid.')
    return values


def _validate_distances(rows):
    if not 1 <= len(rows) <= MAX_OFFSET_SETS:
        raise ValueError(f'Use between one and {MAX_OFFSET_SETS} independent offset sets.')
    return rows


def set_members(topology, seeds, chain):
    if type(chain) is not bool:
        raise ValueError('Tangent Chain must be on or off.')
    seeds = _face_ids(seeds, len(topology.faces))
    return topology.chain(seeds) if chain else tuple(sorted(seeds))


def _planar_sets(body, moves):
    supports = []
    for i, face in enumerate(body.faces()):
        distances = [distance for chosen, distance in moves if face.is_same(chosen)]
        if not distances:
            continue
        distance, normal, origin = distances[0], face.normal_at(), face.center()
        for row in supports:
            if row[2].dot(normal) >= 1. - 1.e-9 and abs((origin - row[1]).dot(normal)) <= _TOLERANCE:
                if abs(distance - row[3]) > _TOLERANCE:
                    raise ValueError('Coplanar patches of one support need the same offset distance.')
                row[0].append(i)
                break
        else:
            supports.append(([i], origin, normal, distance))
    jobs = [(indices, cad.Plane(origin + normal * distance, z_dir=normal), True)
            for indices, origin, normal, distance in supports]
    return replace_planar_support_sets(body, jobs).solids()[0]


def offset_face_sets(shape, rows, *, advanced=False, prismatic=False, stepped_round=False, tapered_passages=False, tapered_walls=False, cylindrical_passages=False, bore_caps=False):
    """Resolve all reviewed supports against the same original solid state."""
    if shape is None or not hasattr(shape, 'solids') or not shape.is_valid:
        raise ValueError('Offsets need valid solid bodies.')
    if sum(bool(mode) for mode in (stepped_round, prismatic, tapered_passages, tapered_walls, cylindrical_passages, bore_caps)) > 1:
        raise ValueError('Choose only one exact face offset preservation mode.')
    topology = TangentFaceGraph(shape)
    assignments = {}
    for indices, distance in _validate_distances(tuple(rows)):
        if type(distance) not in (int, float) or not math.isfinite(distance) or not 1.e-6 < abs(distance) <= 1.e6:
            raise ValueError('Every offset set needs a finite nonzero signed distance.')
        for i in _face_ids(indices, len(topology.faces)):
            if i in assignments:
                raise ValueError('A face is already included in another offset set.')
            assignments[i] = distance
    if len(assignments) > MAX_REPLACE_FACES:
        raise ValueError(f'Select at most {MAX_REPLACE_FACES} faces across all offset sets.')
    jobs = [[] for _ in topology.bodies]
    for index, distance in assignments.items():
        face = topology.faces[index]
        owners = [i for i, body in enumerate(topology.bodies) if any(f.is_same(face) for f in body.faces())]
        if len(owners) != 1:
            raise ValueError('Every offset face must have one unambiguous solid owner.')
        jobs[owners[0]].append((face, distance))
    if bore_caps and not any(face.geom_type==cad.GeomType.PLANE for group in jobs for face,_ in group):
        raise ValueError('Choose cylindrical bore walls and one or both stock end caps.')
    output, touched = [], []
    for i, (body, moves) in enumerate(zip(topology.bodies, jobs, strict=True)):
        if not moves:
            output.append(body)
            continue
        face, value = moves[0]
        if bore_caps:
            result = (offset_cylindrical_bores_and_caps(body,moves)
                      if any(selected.geom_type==cad.GeomType.PLANE for selected,_ in moves)
                      else offset_cylindrical_passages(body,moves))
        elif cylindrical_passages:
            result = offset_cylindrical_passages(body, moves)
        elif tapered_passages or tapered_walls:
            result = offset_caps_with_tapered_passages(body, moves, walls=tapered_walls)
        elif stepped_round:
            result=offset_stepped_round_stock(body,moves)
        elif advanced and len(moves)==1 and face.geom_type==cad.GeomType.TORUS:
            result = offset_closed_torus(body,face,value)
        elif prismatic and all(selected.geom_type==cad.GeomType.PLANE for selected,_ in moves):
            try:
                result = offset_prismatic_side_and_cap_sets(body,moves)
            except ValueError as exc:
                # The explicit mode promises exact profile preservation;
                # do not silently fall back to convex reconstruction.
                raise ValueError(f'Body {i+1}: {exc}') from exc
        elif len(moves) == 1 and face.geom_type == cad.GeomType.PLANE:
            try:
                result = _planar_offset(body, [face], value)
            except ValueError:
                result = offset_round_stock(body, moves)
        elif len(moves) == 1 and face.geom_type in ROUND_SUPPORT_TYPES:
            try:
                result = _round_offset(body, face, value)
            except ValueError:
                result = offset_round_stock(body, moves)
        elif all(f.geom_type == cad.GeomType.PLANE for f in body.faces()):
            try:
                result = _planar_sets(body, moves)
            except ValueError:
                if len(moves) != 2:
                    raise
                result = offset_prismatic_caps(body, moves)
        elif len(moves) == 2 and all(face.geom_type == cad.GeomType.PLANE for face, _ in moves):
            try:
                result = offset_prismatic_caps(body, moves)
            except ValueError:
                result = offset_round_stock(body, moves)
        else:
            result = offset_round_stock(body, moves)
        if not result.is_valid or len(result.solids()) != 1:
            raise ValueError('Each offset must leave its reviewed body as one valid solid.')
        output.append(result)
        touched.append(i)
    result = cad.Part(output)
    if not touched or not result.is_valid or len(result.solids()) != len(topology.bodies):
        raise ValueError('Independent offsets did not preserve the reviewed bodies.')
    return result, tuple(touched)


def pack_offset_sets(shape, source_id, names, rows, *, advanced=False, prismatic=False, stepped_round=False, tapered_passages=False, tapered_walls=False, cylindrical_passages=False, bore_caps=False):
    """Record both seeds and included faces: a later chain cannot alter ownership."""
    topology = TangentFaceGraph(shape)
    cache = {}

    def reference(index):
        if index not in cache:
            cache[index] = make_reference(source_id, shape, 'face', index, names, body_frame=True)
            cache[index]['track_survivors'] = False
        return cache[index]

    result, occupied = [], set()
    for seeds, distance, chain in _validate_distances(tuple(rows)):
        seeds = _face_ids(seeds, len(topology.faces))
        members = set_members(topology, seeds, chain)
        if occupied.intersection(members):
            raise ValueError('A tangent chain overlaps another offset set.')
        occupied.update(members)
        if len(occupied) > MAX_REPLACE_FACES:
            raise ValueError(f'Select at most {MAX_REPLACE_FACES} faces across all offset sets.')
        result.append({'seeds': [reference(i) for i in seeds], 'members': [reference(i) for i in members],
                       'distance': distance, 'chain': chain})
    return {OFFSET_FACE_SETS:result,**({ADVANCED_SOLID_OFFSETS:True} if advanced or prismatic or stepped_round or tapered_passages or tapered_walls or cylindrical_passages or bore_caps else {}),
            **({PRISMATIC_OFFSET_PROFILE:True} if prismatic else {}),
            **({STEPPED_ROUND_PROFILE:True} if stepped_round else {}),
            **({TAPERED_PASSAGE_OFFSET: True} if tapered_passages else {}),
            **({TAPERED_PASSAGE_WALL_OFFSET: True} if tapered_walls else {}),
            **({CYLINDRICAL_PASSAGE_OFFSET: True} if cylindrical_passages else {}),
            **({CYLINDRICAL_BORE_CAP_OFFSET: True} if bore_caps else {})}


def _resolve(reference, shape, source_id, names):
    if (not isinstance(reference, dict) or reference.get('kind') != 'face'
            or reference.get('version') != 3 or reference.get('body_frame') is not True
            or reference.get('track_survivors') is not False or reference.get('feature_id') != source_id):
        raise ValueError('Independent offsets require pinned body-local face references.')
    return resolve_reference(reference, shape, source_id, body_names=names)


def load_offset_sets(args, shape, source_id, names):
    modes = {PRISMATIC_OFFSET_PROFILE, STEPPED_ROUND_PROFILE, TAPERED_PASSAGE_OFFSET,
             TAPERED_PASSAGE_WALL_OFFSET, CYLINDRICAL_PASSAGE_OFFSET, CYLINDRICAL_BORE_CAP_OFFSET}
    allowed = {OFFSET_FACE_SETS, ADVANCED_SOLID_OFFSETS, *modes}
    if (OFFSET_FACE_SETS not in args or args.keys() - allowed
            or any(args[flag] is not True for flag in (allowed - {OFFSET_FACE_SETS}) & args.keys())
            or (modes & args.keys() and ADVANCED_SOLID_OFFSETS not in args)
            or len(modes & args.keys()) > 1
            or not isinstance(args[OFFSET_FACE_SETS],list)):
        raise ValueError('Invalid independent face offset settings.')
    topology = TangentFaceGraph(shape)
    rows, occupied = [], set()
    for row in _validate_distances(args[OFFSET_FACE_SETS]):
        if (not isinstance(row, dict) or set(row) != {'seeds', 'members', 'distance', 'chain'}
                or type(row['distance']) not in (int, float, str)
                or any(not isinstance(row[key], list) or not 1 <= len(row[key]) <= MAX_REPLACE_FACES
                       for key in ('seeds', 'members'))):
            raise ValueError('Invalid reviewed face offset set.')
        seeds, members = (tuple(_resolve(item, shape, source_id, names) for item in row[key])
                          for key in ('seeds', 'members'))
        _face_ids(members, len(topology.faces))
        if set(members) != set(set_members(topology, seeds, row['chain'])):
            raise ValueError('An offset tangent chain changed. Review the faces in this set.')
        if occupied.intersection(members):
            raise ValueError('Two independent offset sets overlap.')
        occupied.update(members)
        if len(occupied) > MAX_REPLACE_FACES:
            raise ValueError(f'Select at most {MAX_REPLACE_FACES} faces across all offset sets.')
        rows.append((seeds, members, row['distance'], row['chain']))
    return rows


def rebuild_offset_sets(shape, args, source_id, names, number):
    rows = load_offset_sets(args, shape, source_id, names)
    return offset_face_sets(shape, [(members, number(distance, 'length')) for _, members, distance, _ in rows],
                            advanced=ADVANCED_SOLID_OFFSETS in args, prismatic=PRISMATIC_OFFSET_PROFILE in args,
                            stepped_round=STEPPED_ROUND_PROFILE in args, tapered_passages=TAPERED_PASSAGE_OFFSET in args, tapered_walls=TAPERED_PASSAGE_WALL_OFFSET in args,
                            cylindrical_passages=CYLINDRICAL_PASSAGE_OFFSET in args,
                            bore_caps=CYLINDRICAL_BORE_CAP_OFFSET in args)
