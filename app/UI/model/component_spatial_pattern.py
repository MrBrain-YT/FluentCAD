"""Linked component pattern layouts using stable model geometry and exact poses."""
from collections import Counter
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf

from UI.model.component_graph import valid_component_identity
from UI.model.component_path_pattern import pose_values
from UI.model.geometry_references import make_reference, resolve_reference

SPATIAL_PATTERN = 'component_spatial_pattern'
_MAX_EDGES = 32
_MAX_DISTANCE = 1.e6
_MAX_INSTANCES = 24
_ZERO = cad.Vector(0, 0, 0)
_WORLD = dict(zip('XYZ', (cad.Vector(1, 0, 0), cad.Vector(0, 1, 0), cad.Vector(0, 0, 1)), strict=True))


def record_spatial_pattern_pose(result, pose):
    # Component projection may have only the prefix results, not the
    # body-name table. Reuse exactly the pose verified during this rebuild.
    result._fcad_spatial_pattern_pose = tuple(pose)


def reviewed_spatial_pattern_pose(result):
    pose = getattr(result, '_fcad_spatial_pattern_pose', None)
    if not isinstance(pose, tuple) or len(pose) != 12:
        raise ValueError('A spatial pattern member has no reviewed native placement.')
    return pose


def _token(value, limit=128):
    return isinstance(value, str) and 0 < len(value) <= limit


def _reference(value, kind):
    if (not isinstance(value, dict) or type(value.get('version')) is not int or value['version'] != 3
            or value.get('kind') != kind or value.get('body_frame') is not True
            or not _token(value.get('feature_id')) or not _token(value.get('body_id'), 4096)
            or not isinstance(local := value.get('local'), dict) or local.get('kind') != kind
            or type(local.get('version')) is not int or local['version'] != 2
            or local.get('feature_id') != value['feature_id']):
        raise ValueError('The selected component pattern geometry needs a stable body-local reference.')
    return value['feature_id'], value['body_id']


def _model_path_refs(refs, *, single=False):
    if not isinstance(refs, list) or not 2 <= len(refs) <= (_MAX_EDGES + 1 if not single else 2):
        raise ValueError('Select a finite model edge or an open chain with a saved start vertex.')
    source = _reference(refs[0], 'edge')
    if (any(_reference(ref, 'edge') != source for ref in refs[1:-1])
            or _reference(refs[-1], 'vertex') != source):
        raise ValueError('All path segments and their start vertex must belong to one body.')
    return source[0]


def spatial_axis_sources(choice, *, grid=False):
    if not isinstance(choice, dict):
        raise ValueError('Select a world axis, construction axis or native axis support.')
    kind = choice.get('kind')
    if kind == 'world' and set(choice) == {'kind', 'axis'} and choice['axis'] in tuple(_WORLD):
        return set()
    if kind == 'datum' and set(choice) == {'kind', 'source'} and _token(choice['source']):
        return {choice['source']}
    if (kind == 'frame' and set(choice) == {'kind', 'source', 'axis'} and _token(choice['source'])
            and choice['axis'] in tuple(_WORLD)):
        return {choice['source']}
    if kind == 'line' and set(choice) == {'kind', 'refs'}:
        return {_model_path_refs(choice['refs'], single=True)}
    if not grid and kind in ('circle', 'cylinder') and set(choice) == {'kind', 'reference'}:
        return {_reference(choice['reference'], 'edge' if kind == 'circle' else 'face')[0]}
    raise ValueError('Select an available axis support for this pattern type.')


def _sketch_path_source(path):
    if (not isinstance(path, list) or not 1 <= len(path) <= 128
            or any(not isinstance(ref, list) or len(ref) != 2 or not _token(ref[0]) or not _token(ref[1], 4096)
                   for ref in path)
            or len({tuple(ref) for ref in path}) != len(path) or len({ref[0] for ref in path}) != 1):
        raise ValueError('Choose an available path from one earlier sketch.')
    return path[0][0]


def _grid_steps(row):
    if (not isinstance(row, dict) or set(row) != {'axis', 'count', 'distance', 'distribution', 'symmetric', 'reverse'}
            or type(row['count']) is not int or not 2 <= row['count'] <= _MAX_INSTANCES
            or type(row['reverse']) is not bool or type(row['symmetric']) is not bool
            or row['symmetric'] and row['count'] % 2 == 0
            or row['distribution'] not in ('spacing', 'extent')
            or type(row['distance']) not in (int, float) or not 1.e-6 < row['distance'] <= _MAX_DISTANCE):
        raise ValueError('Enter a nonzero grid distance and 2–24 positions. Symmetric requires an odd count.')
    size = row['count']
    step = row['distance'] / (size - 1) if row['distribution'] == 'extent' else row['distance']
    if step <= 1.e-6:
        raise ValueError('Component pattern positions are too close together.')
    if row['reverse']:
        step = -step
    start = -(size // 2) if row['symmetric'] else 0
    return tuple(i * step for i in range(start, start + size))


def spatial_pattern_dependencies(spec, *, indexed=True):
    """Validate all authored inputs before a model or UI consumes the record."""
    if (not isinstance(spec, dict) or type(spec.get('count')) is not int
            or not 2 <= spec['count'] <= _MAX_INSTANCES):
        raise ValueError('Choose 2–24 linked component positions including the original.')
    fields = {'layout', 'count'} | ({'index', 'group'} if indexed else set())
    if indexed and (not valid_component_identity(spec.get('group')) or type(spec.get('index')) is not int
                    or not 1 <= spec['index'] < spec['count']):
        raise ValueError('Invalid linked spatial pattern member identity.')
    layout = spec.get('layout')
    if layout == 'grid' and set(spec) == fields | {'directions'}:
        rows = spec['directions']
        if not isinstance(rows, list) or not 1 <= len(rows) <= 2:
            raise ValueError('Choose one or two directions for a rectangular component pattern.')
        sizes, sources = [], set()
        for row in rows:
            sizes.append(len(_grid_steps(row)))
            sources.update(spatial_axis_sources(row['axis'], grid=True))
        if math.prod(sizes) != spec['count']:
            raise ValueError('The reviewed component grid count does not match its saved slots.')
        return sources
    if layout == 'circular' and set(spec) == fields | {'axis', 'angle', 'mode', 'reverse'}:
        from UI.model.component_pattern import circular_angles

        if (type(spec['reverse']) is not bool or type(spec['angle']) not in (int, float)
                or not math.isfinite(spec['angle']) or not 0 <= spec['angle'] <= 360.):
            raise ValueError('Enter a finite angular extent for the component pattern.')
        circular_angles('Z', spec['count'], spec['angle'], spec['mode'])
        return spatial_axis_sources(spec['axis'])
    if layout == 'path' and set(spec) == fields | {'path', 'distribution', 'distance', 'start',
                                                    'reverse', 'follow', 'symmetric', 'closed'}:
        if (spec['distribution'] not in ('full_path', 'spacing', 'extent')
                or type(spec['distance']) not in (int, float) or not 0 <= spec['distance'] <= _MAX_DISTANCE
                or type(spec['start']) not in (int, float) or not 0 <= spec['start'] <= 1.
                or any(type(spec[key]) is not bool for key in ('reverse', 'follow', 'symmetric', 'closed'))
                or spec['symmetric'] and spec['count'] % 2 == 0):
            raise ValueError('Choose valid component path settings. Symmetric requires an odd count.')
        path = spec['path']
        if isinstance(path, dict) and set(path) == {'model'} and not spec['closed']:
            return {_model_path_refs(path['model'])}
        if isinstance(path, dict) and set(path) == {'circle'} and spec['closed'] and not spec['symmetric']:
            return {_model_path_refs(path['circle'], single=True)}
        if isinstance(path, dict) and set(path) == {'sketch'}:
            source = _sketch_path_source(path['sketch'])
            if spec['closed'] and (len(path['sketch']) != 1 or spec['symmetric']):
                raise ValueError('Closed component patterns need one complete circle and no Symmetric mode.')
            return {source}
    raise ValueError('Invalid component spatial pattern layout or source.')


def _oriented_model_path(refs, results, names, *, frame_needed=False):
    from UI.model.plane_along_path import _solid_chain_frame, resolve_path_chain, resolve_path_frame

    if len(refs) == 2:
        edge, start, placement = resolve_path_frame(refs, results, names, extended=True)
        if (edge.position_at(0.) - start).length > 1.e-7:
            edge = edge.reversed()
        if (edge.position_at(0.) - start).length > 1.e-7:
            raise ValueError('The saved model path endpoint no longer matches.')
        frame = _solid_chain_frame((edge,), placement) if frame_needed else None
        return (edge,), frame
    return resolve_path_chain(refs, results, names)


def resolve_spatial_axis(choice, results, names):
    kind = choice['kind']
    if kind == 'world':
        return cad.Axis(_ZERO, _WORLD[choice['axis']])
    if kind == 'datum':
        axis = results.get(choice['source'])
        if isinstance(axis, cad.Axis):
            return axis
        raise ValueError('The selected construction axis is unavailable.')
    if kind == 'frame':
        frame = results.get(choice['source'])
        if isinstance(frame, cad.Plane):
            direction = dict(zip('XYZ', (frame.x_dir, frame.y_dir, frame.z_dir), strict=True))[choice['axis']]
            return cad.Axis(frame.origin, direction)
        raise ValueError('The selected named coordinate system is unavailable.')
    if kind == 'line':
        (edge,), _ = _oriented_model_path(choice['refs'], results, names)
        if edge.geom_type != cad.GeomType.LINE:
            raise ValueError('The selected component pattern edge is no longer straight.')
        return cad.Axis(edge.position_at(0.), edge.position_at(1.) - edge.position_at(0.))
    ref = choice['reference']
    identity = ref['feature_id']
    shape = results.get(identity)
    if shape is None or not hasattr(shape, 'solids') or not shape.solids():
        raise ValueError('The selected component pattern model is unavailable.')
    index = resolve_reference(ref, shape, identity, body_names=names.get(identity, ()))
    if kind == 'circle':
        edge = shape.edges()[index]
        if edge.geom_type != cad.GeomType.CIRCLE:
            raise ValueError('The model edge no longer defines a circular axis.')
        geometry = BRepAdaptor_Curve(edge.wrapped).Circle()
        return cad.Axis(geometry.Location().Coord(), geometry.Axis().Direction().Coord())
    face = shape.faces()[index]
    if face.geom_type != cad.GeomType.CYLINDER or face.axis_of_rotation is None:
        raise ValueError('The selected face no longer defines a cylindrical axis.')
    return face.axis_of_rotation


def spatial_axis_reference(shape, identity, names, kind, index):
    from UI.model.plane_along_path import path_plane_references

    if kind == 'line':
        choice = {'kind': kind, 'refs': path_plane_references(shape, identity, names, index)}
    elif kind in ('circle', 'cylinder'):
        ref = make_reference(identity, shape, 'edge' if kind == 'circle' else 'face', index, names, body_frame=True)
        # Circle/cylinder topology may not silently change its source region.
        ref['track_survivors'] = False
        choice = {'kind': kind, 'reference': ref}
    else:
        raise ValueError('Select an available axis support for this pattern type.')
    spatial_axis_sources(choice)
    resolve_spatial_axis(choice, {identity: shape}, {identity: names})
    return choice


def _circle_edge_vertex(shape, identity, names, index):
    edge = shape.edges()[index]
    point = edge.position_at(0.)
    seam = [vertex for vertex in edge.vertices() if (vertex.center() - point).length <= 1.e-7]
    indices = [i for i, vertex in enumerate(shape.vertices()) if any(v.is_same(vertex) for v in seam)]
    if len(indices) != 1:
        raise ValueError('A closed circular pattern path needs one identifiable seam vertex.')
    refs = [make_reference(identity, shape, 'edge', index, names, body_frame=True),
            make_reference(identity, shape, 'vertex', indices[0], names, body_frame=True)]
    _model_path_refs(refs, single=True)
    return refs


def _native_closed_wire(refs, results, names, reverse):
    source = _model_path_refs(refs, single=True)
    shape = results.get(source)
    if shape is None or not hasattr(shape, 'edges'):
        raise ValueError('The saved circular model path is unavailable.')
    local = names.get(source, ())
    edge = shape.edges()[resolve_reference(refs[0], shape, source, body_names=local)]
    vertex = shape.vertices()[resolve_reference(refs[1], shape, source, body_names=local)]
    if (edge.geom_type != cad.GeomType.CIRCLE or not edge.is_closed
            or not any(vertex.is_same(current) for current in edge.vertices())):
        raise ValueError('The saved model path is no longer a complete circle with the same seam.')
    seam = vertex.center()
    desired = edge.tangent_at(1. if reverse else 0.) * (-1. if reverse else 1.)
    wire = cad.Wire([edge.reversed() if reverse else edge])
    if wire.tangent_at(0.).dot(desired) < 0:
        wire = wire.reversed()
    if (not wire.is_valid or not wire.is_closed or len(wire.edges()) != 1
            or abs(wire.length - math.tau * edge.radius) > 1.e-7 * max(1., wire.length)
            or (wire.tangent_at(0.) - desired).length > 1.e-7 or (wire.position_at(0.) - seam).length > 1.e-7):
        raise ValueError('Could not orient the saved circular model path.')
    return wire


def spatial_path_reference(shape, identity, names, indices):
    from UI.model.plane_along_path import path_plane_references, solid_chain_references

    indices = tuple(indices)
    if not indices:
        raise ValueError('Choose at least one open model edge for the pattern path.')
    if any(type(index) is not int or not 0 <= index < len(shape.edges()) for index in indices):
        raise ValueError('Choose valid model edges for the component path.')
    if len(indices) == 1:
        edge = shape.edges()[indices[0]]
        if edge.is_closed and edge.geom_type == cad.GeomType.CIRCLE:
            refs = _circle_edge_vertex(shape, identity, names, indices[0])
            _native_closed_wire(refs, {identity: shape}, {identity: names}, False)
            return {'circle': refs}
    refs = (path_plane_references(shape, identity, names, indices[0], extended=True) if len(indices) == 1
            else solid_chain_references(shape, identity, names, indices))
    _model_path_refs(refs)
    return {'model': refs}


def _grid_locations(spec, results, names):
    axes = [resolve_spatial_axis(row['axis'], results, names).direction for row in spec['directions']]
    sizes = [_grid_steps(row) for row in spec['directions']]
    if len(axes) == 1:
        return tuple(cad.Pos(*(axes[0] * a)) for a in sizes[0] if a)
    if abs(axes[0].dot(axes[1])) > 1. - 1.e-8:
        raise ValueError('Choose two nonparallel directions for the component grid.')
    return tuple(cad.Pos(*(axes[0]*a + axes[1]*b)) for a in sizes[0] for b in sizes[1] if a or b)


def _circle_locations(spec, results, names):
    from UI.model.component_pattern import circular_angles

    axis = resolve_spatial_axis(spec['axis'], results, names)
    origin = axis.position
    if any(not math.isfinite(c) or abs(c) > _MAX_DISTANCE for c in origin):
        raise ValueError('The component pattern axis is outside the supported range.')
    pivot = gp_Ax1(gp_Pnt(*origin), gp_Dir(*axis.direction))
    sense = -1. if spec['reverse'] else 1.
    output = []
    for _, angle in circular_angles('Z', spec['count'], spec['angle'], spec['mode']):
        transform = gp_Trsf()
        transform.SetRotation(pivot, math.radians(sense * angle))
        output.append(cad.Location(transform))
    return tuple(output)


def _planar_follow(wire, edges, frame, args, options):
    from UI.model.path_pattern import _path_pattern_stations
    from UI.model.plane_along_path import path_chain_station

    origin, stations = _path_pattern_stations(wire, *args, **options)
    anchor = options['start_fraction'] * wire.length
    first = path_chain_station(edges, frame, 'distance', anchor, plane=True)
    if (first.origin - origin).length > 1.e-6:
        raise ValueError('The path start could not be verified against its native curve.')
    places = []
    for station, offset in stations:
        target = path_chain_station(edges, frame, 'distance', station, plane=True)
        if (target.origin - (origin + offset)).length > 1.e-6:
            raise ValueError('A component station could not be verified against its native curve.')
        places.append(target.location * first.location.inverse())
    return places


def native_pattern_wire(choice, reverse, results, names, *, follow=False):
    from UI.model.plane_along_path import native_path_length

    if 'circle' in choice:
        return _native_closed_wire(choice['circle'], results, names, reverse), (), None
    refs = choice['model']
    _model_path_refs(refs)
    edges, frame = _oriented_model_path(refs, results, names, frame_needed=follow)
    if reverse:
        edges = tuple(edge.reversed() for edge in reversed(edges))
    wire = cad.Wire(edges)
    if (not wire.is_valid or wire.is_closed or len(wire.edges()) != len(edges)
            or abs(wire.length - math.fsum(native_path_length(edge) for edge in edges)) > 1.e-7 * max(1., wire.length)):
        raise ValueError('The saved model path no longer forms one open chain.')
    start = edges[0].position_at(0.)
    if (wire.position_at(0.) - start).length > 1.e-7:
        wire = wire.reversed()
    if (wire.position_at(0.) - start).length > 1.e-7:
        raise ValueError('Could not orient the model pattern path.')
    return wire, edges, frame


def spatial_path_positions(spec, results, names):
    # The component and solid-body consumers enforce their own slot limits.
    from UI.model.path_pattern import open_path, path_instance_locations
    from UI.model.sketch_sweep import sweep_chain

    args = spec['count'], spec['distribution'], spec['distance']
    options = {'start_fraction': spec['start'], 'symmetric': spec['symmetric']}
    if 'sketch' in spec['path']:
        refs = spec['path']['sketch']
        wire = open_path(refs, results, spec['reverse'], closed_circle=spec['closed'])
        single_arc = len(wire.edges()) == 1 and wire.edges()[0].geom_type in (cad.GeomType.LINE, cad.GeomType.CIRCLE)
        if spec['follow'] and not single_arc:
            edges = tuple(sweep_chain(refs, results))
            if spec['reverse']:
                edges = tuple(edge.reversed() for edge in reversed(edges))
            frame = results[refs[0][0]].plane
            return _planar_follow(wire, edges, frame, args, options)
        return path_instance_locations(wire, *args, **options, follow=spec['follow'])
    if 'circle' in spec['path']:
        wire = native_pattern_wire(spec['path'], spec['reverse'], results, names)[0]
        return path_instance_locations(wire, *args, **options, follow=spec['follow'])
    wire, edges, frame = native_pattern_wire(spec['path'], spec['reverse'], results, names,
                                                   follow=spec['follow'])
    if not spec['follow']:
        return path_instance_locations(wire, *args, **options)
    return _planar_follow(wire, edges, frame, args, options)


def spatial_pattern_locations(spec, results, names, *, indexed=False):
    needed = spatial_pattern_dependencies(spec, indexed=indexed)
    if needed - results.keys():
        raise ValueError('A component pattern support is suppressed or missing.')
    builder = {'grid': _grid_locations, 'circular': _circle_locations, 'path': spatial_path_positions}[spec['layout']]
    locations = tuple(builder(spec, results, names))
    if len(locations) != spec['count'] - 1:
        raise ValueError('The component pattern changed its reviewed number of slots.')
    seen = [pose_values(cad.Location())]
    for pose in map(pose_values, locations):
        if any(not math.isfinite(value) or abs(value) > _MAX_DISTANCE for value in pose):
            raise ValueError('A component pattern placement exceeds the supported range.')
        if any(max(abs(a - b) for a, b in zip(previous, pose, strict=True)) <= 1.e-7 for previous in seen):
            raise ValueError('Two component pattern positions coincide.')
        seen.append(pose)
    return locations


def spatial_reviewed_sources(graph, *, hidden=(), preferred_edges=(), preferred_faces=()):
    """Bounded selection list for earlier topology, pinned to feature and body ID."""
    shape, identity = graph.latest_solid, graph.latest_solid_id
    if shape is None:
        return (), ()
    names = graph.body_names[identity]
    hidden = set(hidden)
    owners = Counter(names)
    bodies = tuple(shape.solids())
    omit_edges = {hash(edge.wrapped) for name, body in zip(names, bodies, strict=True)
                  if name in hidden or owners[name] != 1 for edge in body.edges()}
    omit_faces = {hash(face.wrapped) for name, body in zip(names, bodies, strict=True)
                  if name in hidden or owners[name] != 1 for face in body.faces()}

    def review(items, preferred, omitted, accepts):
        selected = tuple(dict.fromkeys(i for i in preferred if type(i) is int and 0 <= i < len(items)))
        ordered = (*selected, *(i for i in range(len(items)) if i not in selected))
        return tuple(i for i in ordered if hash(items[i].wrapped) not in omitted and accepts(items[i]))[:96]

    from UI.model.plane_along_path import NATIVE_PATH_TYPES
    return (review(shape.edges(), preferred_edges, omit_edges, lambda edge: edge.geom_type in NATIVE_PATH_TYPES),
            review(shape.faces(), preferred_faces, omit_faces, lambda face: face.geom_type == cad.GeomType.CYLINDER))
