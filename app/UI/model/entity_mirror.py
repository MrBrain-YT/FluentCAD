"""Native reflection of reviewed datum frames and local material changes."""

from dataclasses import dataclass
from hashlib import blake2s
from math import isclose, isfinite

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Fuse

from UI.model.body_visibility import resolve_solid_body_reference
from UI.model.construction_pattern import DATUM_TYPES, child_id
from UI.model.mirror_plane import mirror_plane
from UI.model.surface_construction_axis import SURFACE_PLANE, resolve_planar_surface
from UI.model.native_face_pattern import (_FaceCoverage, _boolean, _near_box, _pieces, _touching, _volume,
                                          apply_face_pattern, face_pattern_seed_indices, prepare_face_pattern,
                                          FACE_MIXED_SEEDS,prepare_mixed_face_pattern,_validate_mixed_records)
from UI.model.ordered_feature_pattern import apply_ordered_changes, review_sequence, validate_material_records

CONSTRUCTION_MIRROR = 'construction_mirror'
MIRROR_CHILD = 'construction_mirror_instance'
MATERIAL_MIRROR = 'material_mirror'
MIXED_FACE_MIRROR_ARCHIVE=367
SURFACE_PLANE_MIRROR_ARCHIVE=629
MAX_DATUM_SEEDS = 48
MAX_BODY_MIRRORS = 24
VOLUME_TOLERANCE = 1.e-8
WORLD_PLANES = {'XY': cad.Plane.XY,
                'XZ': cad.Plane((0, 0, 0), x_dir=(1, 0, 0), z_dir=(0, 1, 0)),
                'YZ': cad.Plane.YZ}


@dataclass(frozen=True)
class MirroredDatums:
    datums: dict


def _is_identity(value):
    return isinstance(value, str) and 1 <= len(value) <= 128


def support_dependencies(support):
    if not isinstance(support, dict):
        raise ValueError('Choose a planar face, construction plane or origin plane.')
    kind = support.get('kind')
    if kind == 'world' and set(support) == {'kind', 'plane'} and isinstance(support['plane'], str) and support['plane'] in WORLD_PLANES:
        return set()
    if kind == 'plane' and set(support) == {'kind', 'feature_id'} and _is_identity(support.get('feature_id')):
        return {support['feature_id']}
    if kind == SURFACE_PLANE and set(support) == {'kind', 'reference'}:
        from UI.model.sketch_projection_support import valid_surface_support_reference

        ref = support['reference']
        if valid_surface_support_reference(ref) and ref.get('geometry') == 'PLANE' and 'member' not in ref:
            return {ref['feature_id']}
    if kind == 'face' and set(support) == {'kind', 'reference'} and isinstance(ref := support['reference'], dict):
        if (ref.get('kind') == 'face' and _is_identity(ref.get('feature_id')) and
                ref.get('version') == 3 and ref.get('body_frame') is True):
            return {ref['feature_id']}
    raise ValueError('Choose a valid, stable mirror plane reference.')


def validate_root_mirror_surface(args, features):
    from UI.model.split_body_planes import root_surface_plane_allowed

    support = args.get('support')
    if isinstance(support, dict) and support.get('kind') == SURFACE_PLANE:
        identity, = support_dependencies(support)
        if not root_surface_plane_allowed(features, identity):
            raise ValueError('The independent mirror plane must belong to the root model.')


def resolve_mirror_plane(support, offset, results, names, number):
    ids = support_dependencies(support)
    if support['kind'] == 'world':
        base = WORLD_PLANES[support['plane']]
    elif support['kind'] == SURFACE_PLANE:
        base = resolve_planar_surface(support, results)
    else:
        identity, = ids
        datum = results.get(identity)
        if support['kind'] == 'plane' and not isinstance(datum, cad.Plane):
            raise ValueError('The selected construction plane is unavailable.')
        # Use the saved support's exact revision, not the current solid's most similar face.
        base = mirror_plane(support, datum, identity, names.get(identity), results)
    distance = number(offset)
    if not isfinite(distance):
        raise ValueError('Choose a finite mirror plane offset.')
    return cad.Plane(base.origin + base.z_dir * distance, x_dir=base.x_dir, z_dir=base.z_dir)


def reflect_datum(datum, plane):
    normal = plane.z_dir

    def reflect_direction(vector):
        return vector - 2. * vector.dot(normal) * normal

    def reflect_point(point):
        return plane.origin + reflect_direction(point - plane.origin)

    if isinstance(datum, cad.Plane):
        # Reflection reverses handedness. Preserve the reflected normal and X,
        # and let OCC derive Y = normal × X for downstream oriented sketches.
        return cad.Plane(reflect_point(datum.origin), x_dir=reflect_direction(datum.x_dir),
                         z_dir=reflect_direction(datum.z_dir))
    if isinstance(datum, cad.Axis):
        return cad.Axis(reflect_point(datum.position), reflect_direction(datum.direction))
    if isinstance(datum, cad.Vector):
        return reflect_point(datum)
    raise ValueError('Mirror needs a construction plane, axis or point.')


def construction_dependencies(args):
    seeds = args.get('seeds')
    if (set(args) != {'seeds', 'support', 'offset'} or not isinstance(seeds, list)
            or not 1 <= len(seeds) <= MAX_DATUM_SEEDS or not all(_is_identity(key) for key in seeds)
            or len(set(seeds)) != len(seeds)):
        raise ValueError('Choose a distinct group of construction objects to mirror.')
    return set(seeds) | support_dependencies(args['support'])


def build_construction_mirror(args, kinds, results, names, number):
    construction_dependencies(args)
    plane = resolve_mirror_plane(args['support'], args['offset'], results, names, number)
    reflected = {}
    for key in args['seeds']:
        kind = kinds.get(key)
        datum = results.get(key)
        if kind not in DATUM_TYPES or not isinstance(datum, DATUM_TYPES[kind]):
            raise ValueError('The selected source must be a live construction plane, axis or point.')
        reflected[key] = reflect_datum(datum, plane)
    return MirroredDatums(reflected)


def mirror_child_id(parent, seed):
    return child_id(parent, seed, 'mirror', '1')


def rebuild_mirror_child(feature, args, parent):
    seed = args.get('seed')
    if (set(args) != {'method', 'seed'} or args.get('method') != MIRROR_CHILD or not _is_identity(seed)
            or not isinstance(parent, MirroredDatums) or mirror_child_id(feature.input_id, seed) != feature.id):
        raise ValueError('Invalid reflected construction identity.')
    geom = parent.datums.get(seed)
    if geom is not None and not isinstance(geom, DATUM_TYPES[feature.kind]):
        raise ValueError('The source no longer matches the saved reflected datum type.')
    return geom


def construction_mirror_graph(graph, feature):
    """Retain withdrawn child IDs so downstream uses stay explicitly blocked."""
    from UI.model.feature_graph import Feature, FeatureGraph

    if feature.kind != CONSTRUCTION_MIRROR or feature.input_id is not None or feature.suppressed:
        raise ValueError('Choose an active construction mirror.')
    old = graph.feature_step(feature.id)
    if old is not None and old.kind != CONSTRUCTION_MIRROR:
        raise ValueError('The saved step is not a construction mirror.')
    prefix = graph.before(feature.id) if old else graph
    step = len(prefix.features)
    draft = prefix.inserting(step, (feature,))
    result = draft.results.get(feature.id)
    if not isinstance(result, MirroredDatums):
        raise ValueError(draft.blocked.get(feature.id, 'Construction mirror could not rebuild.'))
    features = graph.features
    present = {item.id for item in features}
    children = []
    for key in result.datums:
        seed = prefix.feature_step(key)
        identity = mirror_child_id(feature.id, key)
        if identity not in present:
            suffix = ' [Mirror]'
            children.append(Feature(identity, seed.name[:128 - len(suffix)] + suffix, seed.kind,
                                    {'method': MIRROR_CHILD, 'seed': seed.id}, feature.id))
        elif not old or not isinstance((saved := graph.feature_step(identity)), Feature) or (
                saved.input_id != feature.id or saved.kind != seed.kind
                or saved.parameters.get('method') != MIRROR_CHILD or saved.parameters.get('seed') != key):
            raise ValueError('A reflected construction ID conflicts with existing history.')
    suffix = features[step + (1 if old else 0):]
    candidate = (*features[:step], feature, *children, *suffix)
    if len(candidate) > 1000:
        raise ValueError('The construction mirror would exceed the project history limit.')
    return FeatureGraph(candidate, graph.parameters, previous=graph)


def material_dependencies(args):
    selection = args.get('selection')
    fields = {'support', 'offset', 'selection', 'target'}
    if (isinstance(support := args.get('support'), dict)
            and support.get('kind') == SURFACE_PLANE and selection != 'bodies'):
        raise ValueError('Use an independent surface as a mirror plane for whole bodies or construction objects.')
    if selection == 'bodies' and set(args) == (fields - {'target'}) | {'bodies', 'operation'}:
        bodies = args.get('bodies')
        if (not isinstance(bodies, list) or not 1 <= len(bodies) <= MAX_BODY_MIRRORS
                or any(not isinstance(body, str) or not 1 <= len(body) <= 4096 for body in bodies)
                or len(bodies) != len(set(bodies)) or args['operation'] not in ('new_body', 'join')):
            raise ValueError('Choose distinct named mirror bodies and New Body or Join.')
        return support_dependencies(args['support'])
    if not isinstance(args.get('target'), str) or not args['target']:
        raise ValueError('Choose one reviewed target body.')
    if selection == 'features' and set(args) == fields | {'steps'}:
        items = validate_material_records(args['steps'])
        return support_dependencies(args['support']) | {entry[field] for entry in items
                                                        for field in ('step_id', 'before_id')}
    seed_fields=fields | {'seed_faces','seed_operation','seed_regions'}
    if selection=='faces' and set(args) in (seed_fields,seed_fields | {FACE_MIXED_SEEDS}):
        mixed=FACE_MIXED_SEEDS in args
        if (args['seed_operation'] not in (('mixed',) if mixed else ('join','cut'))
                or type(args['seed_regions']) is not int or not 1<=args['seed_regions']<=8):
            raise ValueError('Invalid reviewed local material selection.')
        return support_dependencies(args['support'])
    raise ValueError('Invalid material mirror settings.')


def reflect_region(region, plane):
    result = region.mirror(plane)
    if (not result.is_valid or (isinstance(region, cad.Solid) and
            not isclose(result.volume, region.volume, rel_tol=1.e-7, abs_tol=VOLUME_TOLERANCE))):
        raise ValueError('The reflected region could not retain its exact shape.')
    return result


def _overlap(first, second):
    if not _near_box(first.bounding_box(), second.bounding_box()):
        return 0.
    return _volume(_boolean(BRepAlgoAPI_Common, first, second))


def mirrored_body_name(feature_id, source_name):
    digest = blake2s(source_name.encode('utf-8'), digest_size=16).hexdigest()
    return f'body:{feature_id}:mirror:{digest}'


def mirror_bodies(feature_id, shape, names, targets, operation, plane):
    bodies = tuple(shape.solids())
    selected = sorted(resolve_solid_body_reference(name, bodies, names) for name in targets)
    copies = [(index, reflect_region(bodies[index], plane)) for index in selected]
    updated = list(bodies)
    if operation == 'new_body':
        for offset, (_index, mirrored) in enumerate(copies):
            if (any(_overlap(mirrored, body) > VOLUME_TOLERANCE for body in bodies)
                    or any(_overlap(mirrored, prior) > VOLUME_TOLERANCE for _, prior in copies[:offset])):
                raise ValueError('A reflected new body overlaps another body; choose a different mirror plane.')
            updated.append(mirrored)
        output_names = (*names, *(mirrored_body_name(feature_id, names[index]) for index in selected))
        touched = output_names[len(names):]
    else:
        for index, mirrored in copies:
            if (any(_touching(mirrored, body) for i, body in enumerate(bodies) if i != index)
                    or any(_touching(mirrored, other) for i, other in copies if i != index)):
                raise ValueError('A reflected Join would touch a different body.')
            stock = bodies[index]
            expected = stock.volume + mirrored.volume - _overlap(stock, mirrored)
            if expected - stock.volume <= VOLUME_TOLERANCE:
                raise ValueError('The reflected body adds no new material to join.')
            merged = _pieces(_boolean(BRepAlgoAPI_Fuse, stock, mirrored))
            if (len(merged) != 1 or not merged[0].is_valid
                    or not isclose(merged[0].volume, expected, rel_tol=1.e-7, abs_tol=VOLUME_TOLERANCE)):
                raise ValueError('Each reflected body must join only its source into one valid solid.')
            updated[index] = merged[0]
        output_names = tuple(names)
        touched = tuple(names[index] for index in selected)

    result = cad.Part(updated)
    if (not result.is_valid or any(output_names.count(name) != 1 for name in touched)
            or len(result.solids()) != len(updated)
            or any(not got.is_same(want) for got, want in zip(result.solids(), updated, strict=True))):
        raise ValueError('The body mirror did not preserve the reviewed solid identities.')
    return result, output_names, touched


def apply_material_mirror(feature_id, shape, source_id, args, features, results, all_names, number):
    material_dependencies(args)
    plane = resolve_mirror_plane(args['support'], args['offset'], results, all_names, number)

    names = all_names.get(source_id, ())
    if args['selection'] == 'bodies':
        return mirror_bodies(feature_id, shape, names, args['bodies'], args['operation'], plane)
    owner = resolve_solid_body_reference(args['target'], list(shape.solids()), names)
    if args['selection'] == 'features':
        records = args['steps']
        changes = review_sequence(features, [record['step_id'] for record in records], results, all_names)
        if [change.record() for change in changes] != records or changes[0].solid_name != args['target']:
            raise ValueError('The reviewed feature order, baseline or target changed.')
        def validate_support(change, mirror, stock):
            baseline = results[change.baseline_id]
            baseline_owner = resolve_solid_body_reference(change.solid_name, list(baseline.solids()),
                                                          all_names[change.baseline_id])
            before = _FaceCoverage(baseline.solids()[baseline_owner].faces())
            destination = _FaceCoverage(stock.faces())
            for region in change.regions:
                caps = [face for face in region.faces() if before.covers(face)]
                if not caps or not all(destination.covers(reflect_region(face, mirror)) for face in caps):
                    raise ValueError(f'{change.step_name}: the mirrored opening or contact is not completely supported.')

        result = apply_ordered_changes(shape, owner, changes, [('Mirror', plane)],
                                       transform=reflect_region, support_check=validate_support)
    else:
        indices = face_pattern_seed_indices(shape, source_id, names, args['seed_faces'])
        seed=(_validate_mixed_records(args[FACE_MIXED_SEEDS],indices,prepare_mixed_face_pattern(shape,indices))
              if FACE_MIXED_SEEDS in args else prepare_face_pattern(shape,indices))
        if (seed.owner != owner or seed.operation != args['seed_operation']
                or len(seed.material) != args['seed_regions']):
            raise ValueError('The reviewed faces changed material type, owner or region count.')
        result = apply_face_pattern(shape, seed, [('Mirror', plane)], transform=reflect_region)
        preserved = list(result.solids())
        if any(not body.is_same(preserved[index]) for index, body in enumerate(shape.solids()) if index != owner):
            raise ValueError('The mirror did not retain the unselected bodies.')
    return result, names, (names[owner],)
