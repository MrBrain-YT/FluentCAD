"""Body-scoped normal offsets for verified planar and analytic round supports."""

from dataclasses import replace
import math

import build123d as cad

from UI.model.offset_face_chain import TangentFaceGraph
from UI.model.operation_geometry import resolve_operation_geometry
from UI.model.prismatic_face_offset import offset_prismatic_cap
from UI.model.replace_cylindrical_face import replace_cylindrical_faces
from UI.model.replace_face import MAX_REPLACE_FACES, replace_planar_support_sets
from UI.model.replace_round_support import replace_round_band
from UI.model.round_surface_support import ROUND_SUPPORT_TYPES, band_face, round_band, support_of

EXACT_OFFSET_FLAG = 'exact_face_offset'


def _round_offset(body, face, distance):
    support = support_of(face)
    point = face.position_at(.43, .52)
    radial = point - (support.center if support.kind == cad.GeomType.SPHERE
                      else support.point(support.station(point)))
    if radial.length <= support.tolerance:
        raise ValueError('The selected round face has no stable direction.')
    orientation = 1. if radial.dot(face.normal_at(point)) > 0. else -1.
    delta = distance * orientation * math.hypot(1., support.slope)
    changed = replace(support, base_radius=support.base_radius + delta)
    low, high = support.start, support.end
    if support.kind == cad.GeomType.SPHERE:
        if changed.base_radius <= support.tolerance:
            raise ValueError('The offset would collapse the spherical support.')
        if len(body.faces()) == 1:
            low, high = -changed.base_radius, changed.base_radius
    elif min(changed.radius(low), changed.radius(high)) <= support.tolerance:
        raise ValueError('The offset would collapse or cross the cylindrical or conical support.')
    replacement = band_face(round_band(changed, low, high), support.kind)
    if support.kind == cad.GeomType.CYLINDER:
        local = [i for i, patch in enumerate(body.faces()) if patch.is_same(face)]
        return replace_cylindrical_faces(body, local, replacement, extend=True).solids()[0]
    return replace_round_band(body, face, replacement, extend=True)


def _planar_offset(body, chosen, distance):
    # All selected support planes are moved together, not a series of
    # winner-dependent face changes. Tiled coplanar faces count as one set.
    jobs = []
    by_plane = []
    for index, face in enumerate(body.faces()):
        if not any(face.is_same(old) for old in chosen):
            continue
        normal = face.normal_at()
        for packet in by_plane:
            _, origin, axis = packet
            if (axis.dot(normal) >= 1.-1.e-9 and abs((face.center()-origin).dot(axis)) <= 1.e-7):
                packet[0].append(index)
                break
        else:
            by_plane.append(([index], face.center(), normal))
    for indices, origin, axis in by_plane:
        jobs.append((indices, cad.Plane(origin + axis*distance, z_dir=axis), True))
    try:
        return replace_planar_support_sets(body, jobs).solids()[0]
    except ValueError:
        if len(chosen) != 1:
            raise
        return offset_prismatic_cap(body, chosen[0], distance)


def exact_face_offset(shape, seeds, distance, *, tangent_chain=False):
    if (type(tangent_chain) is not bool or not math.isfinite(distance)
            or not 1.e-6 < abs(distance) <= 1.e6 or not shape.is_valid):
        raise ValueError('Enter a finite nonzero exact offset distance.')
    topology = TangentFaceGraph(shape)
    seeds = tuple(seeds)
    if (not 1 <= len(seeds) <= MAX_REPLACE_FACES or len(set(seeds)) != len(seeds)
            or any(type(i) is not int or not 0 <= i < len(topology.faces) for i in seeds)):
        raise ValueError('Select distinct solid faces for the exact offset.')
    indices = topology.chain(seeds) if tangent_chain else seeds
    if len(indices) > MAX_REPLACE_FACES:
        raise ValueError('The tangent chain exceeds the exact support selection limit.')
    try:
        members = topology.by_body(indices)
    except KeyError as exc:
        raise ValueError('Every offset face must belong to one solid.') from exc
    output = []
    for i, body in enumerate(topology.bodies):
        chosen = members.get(i, [])
        if not chosen:
            output.append(body)
            continue
        kinds = {face.geom_type for face in chosen}
        if kinds == {cad.GeomType.PLANE}:
            result = _planar_offset(body, chosen, distance)
        elif len(chosen) == 1 and kinds <= ROUND_SUPPORT_TYPES:
            result = _round_offset(body, chosen[0], distance)
        else:
            raise ValueError('Use planar faces together, or one complete round support per body.')
        if (result.volume-body.volume)*distance <= 1.e-10:
            raise ValueError('The resulting material change does not match the signed normal offset.')
        output.append(result)
    value = cad.Part(output)
    if not value.is_valid or len(value.solids()) != len(topology.bodies):
        raise ValueError('The exact offset did not preserve the reviewed bodies.')
    return value, tuple(sorted(members))


def rebuild_exact_offset(shape, args, source_id, names, number):
    if (set(args) - {EXACT_OFFSET_FLAG, 'faces', 'distance', 'tangent_chain'} or
            args.get(EXACT_OFFSET_FLAG) is not True or 'distance' not in args or type(args['distance']) is bool):
        raise ValueError('Invalid native exact face offset settings.')
    refs = args.get('faces')
    if not isinstance(refs, list) or not refs or any(not isinstance(ref, dict) or ref.get('kind') != 'face' for ref in refs):
        raise ValueError('Select stable face references for exact offset.')
    indices = [resolve_operation_geometry(ref, shape, source_id, names)[0] for ref in refs]
    return exact_face_offset(shape, indices, number(args['distance']), tangent_chain=args.get('tangent_chain', False))
