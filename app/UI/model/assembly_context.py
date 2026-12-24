"""Local, offline datums driven by explicitly reviewed assembly references."""

from dataclasses import dataclass, replace
from math import isclose
import json
from pathlib import Path
from typing import TYPE_CHECKING

import build123d as cad

if TYPE_CHECKING:
    from UI.model.external_component import ExternalRevision
    from UI.model.feature_graph import Feature, FeatureGraph

CONTEXT_POINT_METHOD = 'assembly_context_point'
CONTEXT_PLANE_METHOD = 'assembly_context_plane'
CONTEXT_PLANE_ARCHIVE = 206
CONTEXT_AXIS_METHOD = 'assembly_context_axis'
CONTEXT_AXIS_ARCHIVE = 207
CONTEXT_SEGMENT_METHOD = 'assembly_context_segment'
CONTEXT_SEGMENT_ARCHIVE = 572
CONTEXT_ARC_METHOD = 'assembly_context_arc'
CONTEXT_ARC_ARCHIVE = 573
CONTEXT_CIRCLE_METHOD = 'assembly_context_circle'
CONTEXT_CIRCLE_ARCHIVE = 574
MAX_CONTEXT_POINTS = 8
MULTI_CONTEXT_ARCHIVE = 184
_COMMON = frozenset({'method', 'occurrence', 'definition', 'source', 'basename', 'anchor', 'offset', 'angles'})
_FIELDS = _COMMON | {'assembly_point', 'local_point'}
_PLANE_FIELDS = _COMMON | {'assembly_plane', 'local_plane'}
_AXIS_FIELDS = _COMMON | {'assembly_axis', 'local_axis'}
_SEGMENT_FIELDS = _COMMON | {'assembly_segment', 'local_segment'}
_ARC_FIELDS = _COMMON | {'assembly_arc', 'local_arc'}
_CIRCLE_FIELDS = _COMMON | {'assembly_circle', 'local_circle'}
CONTEXT_CURVE_METHODS = (CONTEXT_SEGMENT_METHOD, CONTEXT_ARC_METHOD, CONTEXT_CIRCLE_METHOD)
_CONTEXT_KIND_METHODS = {'datum_point': (CONTEXT_POINT_METHOD,), 'datum_plane': (CONTEXT_PLANE_METHOD,),
                         'datum_axis': (CONTEXT_AXIS_METHOD,), 'spatial_sketch': CONTEXT_CURVE_METHODS}


def is_context_feature(feature):
    return feature.parameters.get('method') in _CONTEXT_KIND_METHODS.get(feature.kind,())


def _source_local(point, offset, angles):
    target = cad.Vertex(*point)
    return tuple(target.moved((cad.Pos(*offset) * cad.Rotation(*angles)).inverse()).center())


def _valid_context_header(feature, fields, method):
    from UI.model.component_graph import valid_component_identity
    from UI.model.external_component import _SHA, _finite_vector, _is_name

    args = feature.parameters
    return (feature.input_id is None and set(args) == fields and args['method'] == method
            and _is_name(args['basename'])
            and isinstance(args['source'], str) and _SHA.fullmatch(args['source']) is not None
            and valid_component_identity(args['definition']) and valid_component_identity(args['occurrence'])
            and args['occurrence'] != args['definition']
            and isinstance(args['anchor'], str) and 1 <= len(args['anchor']) <= 128 and args['anchor'].isprintable()
            and _finite_vector(args['offset'], 1.e6) and _finite_vector(args['angles'], 360.))


def replay_context_point(feature):
    """Validate the typed cache and return a native vector; never consult a file."""
    from UI.model.external_component import _finite_vector

    args = feature.parameters
    if (not _valid_context_header(feature, _FIELDS, CONTEXT_POINT_METHOD)
            or not _finite_vector(args['assembly_point'], 1.e6)
            or not _finite_vector(args['local_point'], 4.e6)):
        raise ValueError('Invalid saved assembly context point.')
    expected = _source_local(args['assembly_point'], args['offset'], args['angles'])
    if not all(isclose(a, b, rel_tol=0., abs_tol=1.e-8)
               for a, b in zip(expected, args['local_point'], strict=True)):
        raise ValueError('The saved assembly context point does not match its occurrence frame.')
    return cad.Vector(args['local_point'])


def _plane_data(plane):
    return [list(plane.origin), list(plane.x_dir), list(plane.z_dir)]


def _valid_plane_data(frame, limit):
    from UI.model.external_component import _finite_vector

    if (not isinstance(frame, list) or len(frame) != 3 or not _finite_vector(frame[0], limit)
            or any(not _finite_vector(axis, 1.00000001) for axis in frame[1:])):
        return False
    x, z = (cad.Vector(values) for values in frame[1:])
    return abs(x.length - 1.) <= 1.e-9 and abs(z.length - 1.) <= 1.e-9 and abs(x.dot(z)) <= 1.e-9


def _local_frame_data(frame, offset, angles):
    inverse = cad.Rotation(*angles).inverse()
    return [list(_source_local(frame[0], offset, angles)),
            *(list(cad.Vertex(*direction).moved(inverse).center()) for direction in frame[1:])]


def replay_context_plane(feature):
    args = feature.parameters
    if (not _valid_context_header(feature, _PLANE_FIELDS, CONTEXT_PLANE_METHOD)
            or not _valid_plane_data(args['assembly_plane'], 1.e6)
            or not _valid_plane_data(args['local_plane'], 4.e6)):
        raise ValueError('Invalid saved assembly context plane.')
    expected = _local_frame_data(args['assembly_plane'], args['offset'], args['angles'])
    if not all(isclose(a, b, rel_tol=0., abs_tol=1.e-8)
               for saved, evaluated in zip(args['local_plane'], expected, strict=True)
               for a, b in zip(saved, evaluated, strict=True)):
        raise ValueError('The saved assembly context plane does not match its occurrence frame.')
    origin, x, z = args['local_plane']
    return cad.Plane(origin, x_dir=x, z_dir=z)


def _valid_axis_data(frame, limit):
    from UI.model.external_component import _finite_vector

    return (isinstance(frame, list) and len(frame) == 2 and _finite_vector(frame[0], limit)
            and _finite_vector(frame[1], 1.00000001) and abs(cad.Vector(frame[1]).length - 1.) <= 1.e-9)


def replay_context_axis(feature):
    args = feature.parameters
    if (not _valid_context_header(feature, _AXIS_FIELDS, CONTEXT_AXIS_METHOD)
            or not _valid_axis_data(args['assembly_axis'], 1.e6) or not _valid_axis_data(args['local_axis'], 4.e6)):
        raise ValueError('Invalid saved assembly context axis.')
    expected = _local_frame_data(args['assembly_axis'], args['offset'], args['angles'])
    if not all(isclose(a, b, rel_tol=0., abs_tol=1.e-8)
               for saved, evaluated in zip(args['local_axis'], expected, strict=True)
               for a, b in zip(saved, evaluated, strict=True)):
        raise ValueError('The saved assembly context axis does not match its occurrence frame.')
    return cad.Axis(*args['local_axis'])


def _valid_segment_data(segment, limit):
    from UI.model.external_component import _finite_vector

    return (isinstance(segment,list) and len(segment) == 2
            and all(_finite_vector(point,limit) for point in segment)
            and (cad.Vector(segment[1])-cad.Vector(segment[0])).length > 1.e-6)


def replay_context_segment(feature):
    """A bounded frozen 3D reference, not an infinite axis or solved sketch."""
    from UI.model.spatial_sketch import build_spatial_sketch

    args = feature.parameters
    if (not _valid_context_header(feature,_SEGMENT_FIELDS,CONTEXT_SEGMENT_METHOD)
            or not _valid_segment_data(args['assembly_segment'],1.e6)
            or not _valid_segment_data(args['local_segment'],4.e6)):
        raise ValueError('Invalid saved assembly context segment.')
    expected = [_source_local(point,args['offset'],args['angles']) for point in args['assembly_segment']]
    if not all(isclose(a,b,rel_tol=0.,abs_tol=1.e-8) for one,two in zip(expected,args['local_segment'],strict=True)
               for a,b in zip(one,two,strict=True)):
        raise ValueError('The saved assembly context segment does not match its occurrence frame.')
    groups = [{'id':'context','curve':'line','points':args['local_segment'],'point_ids':['Start','End']}]
    return build_spatial_sketch({'groups':groups},float,{},{})


def _valid_arc_data(points, limit):
    from UI.model.external_component import _finite_vector

    if not isinstance(points,list) or len(points) != 3 or any(not _finite_vector(point,limit) for point in points):
        return False
    a,b,c = (cad.Vector(point) for point in points)
    sides = ((b-a).length,(c-b).length,(c-a).length)
    return min(sides) > 1.e-6 and (b-a).cross(c-a).length > 1.e-9*max(sides)**2


def replay_context_arc(feature):
    from UI.model.spatial_sketch import build_spatial_sketch

    args = feature.parameters
    if (not _valid_context_header(feature,_ARC_FIELDS,CONTEXT_ARC_METHOD)
            or not _valid_arc_data(args['assembly_arc'],1.e6) or not _valid_arc_data(args['local_arc'],4.e6)):
        raise ValueError('Invalid saved assembly context arc.')
    expected = [_source_local(point,args['offset'],args['angles']) for point in args['assembly_arc']]
    if not all(isclose(a,b,rel_tol=0.,abs_tol=1.e-8) for one,two in zip(expected,args['local_arc'],strict=True)
               for a,b in zip(one,two,strict=True)):
        raise ValueError('The saved assembly context arc does not match its occurrence frame.')
    groups = [{'id':'context','curve':'arc','points':args['local_arc'],'point_ids':['Start','Through','End']}]
    return build_spatial_sketch({'groups':groups},float,{},{})


def _circle_data(edge):
    center = edge.arc_center
    radial = (edge.position_at(0.) - center).normalized()
    normal = radial.cross(edge.tangent_at(0.)).normalized()
    return [list(center), list(radial), list(normal), edge.radius]


def _valid_circle_data(value, limit):
    return (isinstance(value, list) and len(value) == 4 and _valid_plane_data(value[:3], limit)
            and type(value[3]) in (int,float) and 1.e-6 < value[3] <= 1.e6)


def _circle_in_source(value, offset, angles):
    return [*_local_frame_data(value[:3], offset, angles), value[3]]


def replay_context_circle(feature):
    from UI.model.spatial_sketch import SpatialSketch

    args = feature.parameters
    if (not _valid_context_header(feature, _CIRCLE_FIELDS, CONTEXT_CIRCLE_METHOD)
            or not _valid_circle_data(args['assembly_circle'], 1.e6)
            or not _valid_circle_data(args['local_circle'], 4.e6)):
        raise ValueError('Invalid saved assembly context circle.')
    saved = args['local_circle']
    expected = _circle_in_source(args['assembly_circle'], args['offset'], args['angles'])
    if (saved[3] != expected[3]
            or any(not isclose(a, b, rel_tol=0., abs_tol=1.e-8)
                   for pair in zip(saved[:3], expected[:3], strict=True)
                   for a, b in zip(*pair, strict=True))):
        raise ValueError('The saved assembly context circle does not match its occurrence frame.')
    center, radial, normal, radius = saved
    circle = cad.Edge.make_circle(radius, cad.Plane(center, x_dir=radial, z_dir=normal))
    if not circle.is_closed or not circle.is_valid:
        raise ValueError('Invalid saved assembly context circle.')
    return SpatialSketch(cad.Plane.XY, (), inline_spatial_edges=(('context-circle',circle),))


def _literal_primitive(step):
    from UI.model.external_component import _finite_vector
    from UI.model.external_edit_in_place import DIMENSIONS, _valid_dimension

    args = step.parameters
    kind, values = args.get('type'), args.get('dimensions')
    return (step.kind == 'primitive' and step.input_id is None
            and set(args) <= {'type', 'dimensions', 'position', 'operation'}
            and isinstance(kind, str) and kind in DIMENSIONS and isinstance(values, list)
            and len(values) == len(DIMENSIONS[kind]) and all(map(_valid_dimension, values))
            and _finite_vector(args.get('position', [0, 0, 0]), 1.e6)
            and args.get('operation', 'new_body') == 'new_body')


def _literal_prism(graph, step):
    if step.kind != 'extrude':
        return False
    from UI.model.external_edit_in_place import reviewed_native_prism

    try:
        reviewed_native_prism(graph, step)
    except (ValueError, RuntimeError):
        return False
    return True


def eligible_assembly_points(graph, key):
    """Only literal points or exact vertices of a reviewed previous native solid."""
    from UI.model.external_component import _finite_vector

    proven_bodies = {}
    points = {}
    for step in graph.features:
        if step.id == key:
            return points
        if step.suppressed or step.id not in graph.results:
            continue
        args = step.parameters
        if _literal_primitive(step):
            proven_bodies[step.id] = 'primitive'
            continue
        if _literal_prism(graph, step):
            proven_bodies[step.id] = 'prism'
            continue
        if (step.kind != 'datum_point' or step.input_id is not None or args.get('method') != 'point'
                or set(args) != {'method', 'references'}):
            continue
        refs = args['references']
        if not isinstance(refs, list) or len(refs) != 1 or not isinstance(ref := refs[0], dict):
            continue
        if ref.get('kind') == 'coordinates':
            if set(ref) != {'kind', 'point'} or not _finite_vector(ref['point'], 1.e6):
                continue
        elif (ref.get('kind') != 'vertex' or not isinstance(ref.get('feature_id'), str)
              or ref['feature_id'] not in proven_bodies
              or proven_bodies[ref['feature_id']] == 'prism'
              and (ref.get('version') != 3 or ref.get('body_frame') is not True)):
            continue
        point = graph.results[step.id]
        if isinstance(point, cad.Vector) and _finite_vector(list(point), 1.e6):
            points[step.id] = (step.name, tuple(point))
    return {}


def eligible_assembly_frames(graph, key):
    """Literal planes/axes, or an exact planar face or straight edge of a reviewed solid."""
    from UI.model.external_component import _finite_vector

    bodies, frames = set(), {}
    for step in graph.features:
        if step.id == key:
            return frames
        if step.suppressed or step.id not in graph.results:
            continue
        if _literal_primitive(step) or _literal_prism(graph, step):
            bodies.add(step.id)
            continue
        args, geometry = step.parameters, graph.results[step.id]
        if step.kind == 'datum_plane' and isinstance(geometry, cad.Plane):
            face = args.get('face')
            if face is not None:
                if (set(args) - {'origin', 'normal', 'x_dir', 'display_extent', 'face'}
                        or not isinstance(face, dict) or face.get('kind') != 'face'
                        or face.get('version') != 3 or face.get('body_frame') is not True
                        or step.input_id not in bodies or face.get('feature_id') != step.input_id):
                    continue
            elif (step.input_id is not None or not {'origin', 'normal'} <= args.keys()
                  or set(args) - {'origin', 'normal', 'x_dir', 'display_extent'}):
                continue
            if (any(field in args and not _finite_vector(args[field], 1.e6) for field in ('origin', 'normal', 'x_dir'))
                    or not _valid_plane_data(_plane_data(geometry), 1.e6)):
                continue
        elif step.kind == 'datum_axis' and isinstance(geometry, cad.Axis):
            if step.input_id is not None or set(args) - {'method', 'references', 'display_extent'}:
                continue
            refs = args.get('references')
            if not isinstance(refs, list) or any(not isinstance(ref, dict) for ref in refs):
                continue
            if args.get('method') == 'two_points':
                if (len(refs) != 2 or any(set(ref) != {'kind', 'point'} or ref['kind'] != 'coordinates'
                                         or not _finite_vector(ref['point'], 1.e6) for ref in refs)):
                    continue
            elif args.get('method') == 'axis_from_geometry':
                if len(refs) != 1:
                    continue
                selected = refs[0]
                ref = selected.get('reference', selected)
                local = ref.get('local') if isinstance(ref, dict) else None
                if (selected.get('kind') != 'edge' or not isinstance(ref, dict)
                        or ref.get('kind') != 'edge' or ref.get('feature_id') not in bodies
                        or not isinstance(local, dict) or local.get('geometry') != 'LINE' or ref.get('version') != 3
                        or ref.get('body_frame') is not True):
                    continue
            else:
                continue
            if not _valid_axis_data([list(geometry.position), list(geometry.direction)], 1.e6):
                continue
        else:
            continue
        frames[step.id] = (step.name, geometry)
    return {}


def eligible_assembly_planes(graph, key):
    return {identity: (name, value) for identity, (name, value) in eligible_assembly_frames(graph, key).items()
            if isinstance(value, cad.Plane)}


def _authored_context_points(points, count, quantities, measured_names, *, coordinate_count=3,
                             expected='length'):
    """Resolve document lengths only, never geometry picks or measured values."""
    from UI.model.expressions import evaluate_expression, expression_dependencies, model_expression

    if not isinstance(points,list) or len(points) != count:
        return None
    resolved = []
    for point in points:
        if not isinstance(point,list) or len(point) != coordinate_count:
            return None
        row = []
        for value in point:
            if type(value) in (int,float):
                row.append(value)
                continue
            if not isinstance(value,str):
                return None
            try:
                names = expression_dependencies(value)
                if not names <= quantities.keys() or names & measured_names or not model_expression(value):
                    return None
                row.append(evaluate_expression(value,quantities,expected=expected))
            except ValueError:
                return None
        resolved.append(row)
    return resolved


def _curve_group_anchor(feature_id, group_id):
    """Key a curve to its authored group, never to its current row."""
    if not isinstance(group_id,str) or not group_id or not group_id.isprintable():
        return None
    token = 'spatial-context:' + json.dumps((feature_id,group_id),ensure_ascii=True,separators=(',',':'))
    return token if len(token) <= 128 else None


def _authored_spatial_edge(group, result, quantities, measured_names, family, *, multiple):
    if (not isinstance(group,dict) or set(group)-{'id','curve','points','point_ids'}
            or group.get('curve','line') != family):
        return None
    count = 3 if family == 'arc' else 2
    points = _authored_context_points(group.get('points'),count,quantities,measured_names)
    valid = _valid_arc_data if family == 'arc' else _valid_segment_data
    if not valid(points,1.e6):
        return None
    if multiple:
        group_id = group.get('id','')
        names = group.get('point_ids',[f'{group_id}P{i+1}' for i in range(count)])
        if (not isinstance(names,list) or len(names) != count
                or any(not isinstance(name,str) or name not in result.point_positions for name in names)):
            return None
        native = tuple(result.point_positions[name] for name in names)
    else:
        native = result.spatial_points
    if len(native) != count or any(not isclose(value,actual,rel_tol=0.,abs_tol=1.e-9)
                                   for desired,solved in zip(points,native,strict=True)
                                   for value,actual in zip(desired,solved,strict=True)):
        return None
    shape = cad.Edge.make_three_point_arc(*points) if family == 'arc' else cad.Edge.make_line(*points)
    return shape if shape.is_valid and not shape.is_closed else None


def _eligible_assembly_curve(graph, key, family):
    """Only earlier free-standing open lines or arcs with stable source IDs."""
    from UI.model.feature_graph import resolve_parameters
    from UI.model.spatial_sketch import SpatialSketch

    quantities = resolve_parameters(graph.parameters,quantities=True)
    reserved = {step.id for step in graph.features}
    segments, measured_names = {}, set()
    for step in graph.features:
        if step.id == key:
            return segments
        measured_names.update(graph.measurements.get(step.id,{}))
        if (step.kind != 'spatial_sketch' or step.input_id is not None or step.suppressed
                or not isinstance(result := graph.results.get(step.id),SpatialSketch)):
            continue
        args = step.parameters
        if 'groups' in args:
            if (set(args)-{'groups','constraints'} or args.get('constraints',[]) != []
                    or not isinstance(groups := args['groups'],list) or not 1 <= len(groups) <= 16):
                continue
        elif not set(args)-{'curve','points'}:
            groups = (args,)
        else:
            continue
        multiple = len(groups) > 1
        for index,group in enumerate(groups,1):
            if not isinstance(group,dict):
                continue
            anchor = _curve_group_anchor(step.id,group.get('id')) if multiple else step.id
            if anchor is None or multiple and anchor in reserved or anchor in segments:
                continue
            shape = _authored_spatial_edge(group,result,quantities,measured_names,family,multiple=multiple)
            if shape is not None:
                label = f'{step.name} / {index}' if multiple else step.name
                segments[anchor] = label,shape
    return {}


def _verified_root_plane(feature, geometry, quantities, measured_names):
    from UI.model.external_component import _finite_vector
    from UI.model.user_coordinate_system import USER_FRAME, coordinate_frame

    if (feature.kind != 'datum_plane' or feature.input_id is not None
            or not isinstance(geometry,cad.Plane) or not _valid_plane_data(_plane_data(geometry),1.e6)):
        return False
    args = feature.parameters
    if args.get('method') == USER_FRAME:
        # Only a document-root frame: no body vertex, context datum or
        # moving edge for its origin or alignments.
        if (set(args)-{'method','references','angles','offsets'}
                or args.get('references') != [{'kind':'coordinates','point':[0.,0.,0.]}]):
            return False
        angles = _authored_context_points([args.get('angles',[0.,0.,0.])],1,quantities,measured_names,expected='angle')
        offsets = _authored_context_points([args.get('offsets',[0.,0.,0.])],1,quantities,measured_names)
        if (angles is None or offsets is None or not _finite_vector(angles[0],360.)
                or not _finite_vector(offsets[0],1.e6)):
            return False
        verified = coordinate_frame((0.,0.,0.),angles=angles[0],offsets=offsets[0])
    else:
        if (set(args)-{'origin','normal','x_dir','display_extent'}
                or any(not _finite_vector(args[name],1.e6) for name in ('normal','x_dir') if name in args)):
            return False
        origin = _authored_context_points([args.get('origin',[0.,0.,0.])],1,quantities,measured_names)
        if origin is None or not _finite_vector(origin[0],1.e6):
            return False
        verified = cad.Plane(origin[0],x_dir=args.get('x_dir'),z_dir=args.get('normal',[0.,0.,1.]))
    return all(isclose(expected,actual,rel_tol=0.,abs_tol=1.e-9)
               for one,two in zip(_plane_data(verified),_plane_data(geometry),strict=True)
               for expected,actual in zip(one,two,strict=True))


def _authored_planar_edge(step, sketch, plane, quantities, measured_names, family):
    from UI.model.sketch_projection_curves import projectable_sketch_curves

    if family == 'circle':
        return _authored_planar_circle(step, sketch, plane, quantities, measured_names)
    args = step.parameters
    if (set(args)-{'points','entities','constraints'} or args.get('constraints',[]) != []
            or not isinstance(entities := args.get('entities'),list) or len(entities) != 1
            or not isinstance(entity := entities[0],dict) or set(entity) != {'type','points'}
            or entity['type'] != family or not isinstance(labels := entity['points'],list)
            or not all(isinstance(label,str) for label in labels)
            or len(set(labels)) != len(labels) or len(labels) != (3 if family == 'arc' else 2)
            or not isinstance(table := args.get('points'),dict) or set(table) != set(labels)):
        return None
    raw = _authored_context_points([table[label] for label in labels],len(labels),quantities,
                                   measured_names,coordinate_count=2)
    if raw is None or any(abs(coordinate) > 1.e6 for point in raw for coordinate in point):
        return None
    if (not hasattr(sketch,'constraint_status') or sketch.constraint_status is None
            or not all(isclose(value,actual,rel_tol=0.,abs_tol=1.e-9)
                       for label,row in zip(labels,raw,strict=True)
                       for value,actual in zip(row,sketch.constraint_status.points[label],strict=True))):
        return None
    # The native sketch uses a plane but the receiving context stores
    # the bounded, directed edge in assembly coordinates. Verify the
    # exact authored segment/arc, including the authored arc branch.
    world = [list(plane.from_local_coords((*point,0.))) for point in raw]
    valid = _valid_arc_data if family == 'arc' else _valid_segment_data
    if not valid(world,1.e6):
        return None
    if family == 'arc':
        start,end,through = world
        expected = cad.Edge.make_three_point_arc(start,through,end)
        kind = cad.GeomType.CIRCLE
    else:
        expected = cad.Edge.make_line(*world)
        kind = cad.GeomType.LINE
    candidates = projectable_sketch_curves(sketch)
    if len(candidates) != 1:
        return None
    _, native = candidates[0]
    if (not native.is_valid or native.is_closed or native.geom_type != kind
            or not isclose(native.length,expected.length,rel_tol=0.,abs_tol=1.e-8)
            or any((native.position_at(t)-expected.position_at(t)).length > 1.e-8 for t in (0.,1.))):
        return None
    if kind == cad.GeomType.CIRCLE and (not isclose(native.radius,expected.radius,rel_tol=0.,abs_tol=1.e-8)
            or (native.arc_center-expected.arc_center).length > 1.e-8
            or (native.position_at(.5)-expected.position_at(.5)).length > 1.e-8):
        return None
    return native


def _authored_planar_circle(step, sketch, plane, quantities, measured_names):
    from UI.model.external_component import _finite_vector
    from UI.model.sketch_projection_curves import projectable_sketch_curves

    args = step.parameters
    if (set(args) - {'points','entities','constraints'} or args.get('constraints',[]) != []
            or not isinstance(entities := args.get('entities'),list) or len(entities) != 1
            or not isinstance(entity := entities[0],dict) or set(entity) != {'type','center','radius'}
            or entity['type'] != 'circle' or not isinstance(label := entity['center'],str)
            or not isinstance(table := args.get('points'),dict) or set(table) != {label}):
        return None
    rows = _authored_context_points([table[label]], 1, quantities, measured_names, coordinate_count=2)
    radii = _authored_context_points([[entity['radius']]], 1, quantities, measured_names, coordinate_count=1)
    if rows is None or not _finite_vector([*rows[0], 0.], 1.e6) or radii is None:
        return None
    radius = radii[0][0]
    if not 1.e-6 < radius <= 1.e6:
        return None
    center = plane.from_local_coords((*rows[0], 0.))
    candidates = projectable_sketch_curves(sketch)
    if len(candidates) != 1:
        return None
    _, native = candidates[0]
    if (not native.is_valid or not native.is_closed or native.geom_type != cad.GeomType.CIRCLE
            or not isclose(native.radius, radius, rel_tol=0., abs_tol=1.e-8)
            or (native.arc_center - center).length > 1.e-8):
        return None
    frame = _circle_data(native)
    if (not _valid_circle_data(frame, 1.e6)
            or cad.Vector(frame[2]).cross(plane.z_dir).length > 1.e-9):
        return None
    return native


def eligible_assembly_planar_curves(graph, key, family):
    """A single authored line, arc or circle on an earlier document-owned frame."""
    from UI.model.feature_graph import resolve_parameters

    if family not in ('line','arc','circle'):
        return {}
    quantities = resolve_parameters(graph.parameters,quantities=True)
    eligible, planes, measured_names = {}, {}, set()
    for step in graph.features:
        if step.id == key:
            return eligible
        measured_names.update(graph.measurements.get(step.id,{}))
        geometry = graph.results.get(step.id)
        if step.suppressed or geometry is None:
            continue
        if _verified_root_plane(step,geometry,quantities,measured_names):
            planes[step.id] = geometry
            continue
        if step.kind != 'planar_sketch' or step.input_id not in planes:
            continue
        native = _authored_planar_edge(step,geometry,planes[step.input_id],quantities,measured_names,family)
        if native is not None:
            eligible[step.id] = step.name,native
    return {}


def eligible_assembly_segments(graph,key):
    return {**_eligible_assembly_curve(graph,key,'line'),**eligible_assembly_planar_curves(graph,key,'line')}


def eligible_assembly_arcs(graph,key):
    return {**_eligible_assembly_curve(graph,key,'arc'),**eligible_assembly_planar_curves(graph,key,'arc')}


def eligible_assembly_references(graph, key):
    return {**eligible_assembly_points(graph,key), **eligible_assembly_frames(graph,key),
            **eligible_assembly_segments(graph,key), **eligible_assembly_arcs(graph,key),
            **eligible_assembly_planar_curves(graph,key,'circle')}


@dataclass(frozen=True)
class ContextSession:
    path: Path
    stamp: tuple
    source_data: bytes
    parent: 'FeatureGraph'
    key: str
    source: 'FeatureGraph'
    units: str
    saved: 'Feature'
    existing_points: tuple = ()

    @property
    def existing(self):
        return self.existing_points[0] if self.existing_points else None

    def stage(self, anchor):
        return self.stage_many((anchor,))

    def stage_many(self, anchors):
        return self._stage_revision(anchors, self.source)

    def _stage_revision(self, anchors, source):
        from UI.model.external_component import prepare_external_update, revision_from_graph
        from UI.model.external_edit_in_place import repack_editable_snapshot
        from UI.model.feature_graph import Feature

        if (not isinstance(anchors, (list, tuple)) or not 1 <= len(anchors) <= MAX_CONTEXT_POINTS
                or any(not isinstance(anchor, str) for anchor in anchors) or len(set(anchors)) != len(anchors)):
            raise ValueError('Choose between one and eight distinct assembly references.')
        points = eligible_assembly_references(self.parent, self.key)
        previous = {step.parameters['anchor']: step for step in self.existing_points}
        if any(anchor not in points for anchor in anchors) or previous and set(anchors) != previous.keys():
            raise ValueError('The original assembly reference is missing or unsupported.')
        if previous:
            anchors = tuple(previous)  # Keep the existing source Timeline order.
        args = self.saved.parameters
        changes, ordered_steps, local_geometry = [], [], []
        for anchor in anchors:
            name, geometry = points[anchor]
            payload = {key: args[key] for key in ('occurrence', 'definition', 'source', 'basename', 'offset', 'angles')}
            if isinstance(geometry, cad.Plane):
                kind, method = 'datum_plane', CONTEXT_PLANE_METHOD
                world = _plane_data(geometry)
                local = _local_frame_data(world, args['offset'], args['angles'])
                payload.update(assembly_plane=world, local_plane=local)
                label = 'Assembly Context Plane' if len(anchors) == 1 else f'Context Plane · {name}'[:128]
            elif isinstance(geometry, cad.Axis):
                kind, method = 'datum_axis', CONTEXT_AXIS_METHOD
                world = [list(geometry.position), list(geometry.direction)]
                local = _local_frame_data(world, args['offset'], args['angles'])
                payload.update(assembly_axis=world, local_axis=local)
                label = 'Assembly Context Axis' if len(anchors) == 1 else f'Context Axis · {name}'[:128]
            elif isinstance(geometry,cad.Edge) and geometry.geom_type == cad.GeomType.CIRCLE and geometry.is_closed:
                kind, method = 'spatial_sketch', CONTEXT_CIRCLE_METHOD
                world = _circle_data(geometry)
                local = _circle_in_source(world, args['offset'], args['angles'])
                payload.update(assembly_circle=world, local_circle=local)
                label = 'Assembly Context Circle' if len(anchors) == 1 else f'Context Circle · {name}'[:128]
            elif isinstance(geometry,cad.Edge) and geometry.geom_type == cad.GeomType.CIRCLE:
                kind, method = 'spatial_sketch', CONTEXT_ARC_METHOD
                world = [list(geometry.position_at(parameter)) for parameter in (0.,.5,1.)]
                local = [list(_source_local(point,args['offset'],args['angles'])) for point in world]
                payload.update(assembly_arc=world,local_arc=local)
                label = 'Assembly Context Arc' if len(anchors) == 1 else f'Context Arc · {name}'[:128]
            elif isinstance(geometry,cad.Edge) and geometry.geom_type == cad.GeomType.LINE:
                kind, method = 'spatial_sketch', CONTEXT_SEGMENT_METHOD
                world = [list(geometry.position_at(parameter)) for parameter in (0.,1.)]
                local = [list(_source_local(point,args['offset'],args['angles'])) for point in world]
                payload.update(assembly_segment=world,local_segment=local)
                label = 'Assembly Context Segment' if len(anchors) == 1 else f'Context Segment · {name}'[:128]
            else:
                kind, method = 'datum_point', CONTEXT_POINT_METHOD
                local = _source_local(geometry, args['offset'], args['angles'])
                payload.update(assembly_point=list(geometry), local_point=list(local))
                label = 'Assembly Context Point' if len(anchors) == 1 else f'Context Point · {name}'[:128]
            payload.update(method=method, anchor=anchor)
            if anchor not in previous:
                step = Feature.create(label, kind, payload)
                changes.append(step)
            else:
                step = previous[anchor]
                if step.kind != kind or step.parameters['method'] != method:
                    raise ValueError('The original assembly reference changed its geometry type.')
                if payload != step.parameters:
                    step = replace(step, parameters=payload)
                    changes.append(step)
            ordered_steps.append(step)
            local_geometry.append(local)
        if not changes:
            return None
        updated = (source.replacing_many({step.id: step for step in changes}) if previous
                   else source.inserting(len(source.features), changes))
        ids = source.body_names[source.latest_solid_id]
        count = len(ids)
        if (any(step.id not in updated.results for step in ordered_steps)
                or set(updated.blocked) - set(source.blocked)
                or updated.latest_solid_id != source.latest_solid_id
                or updated.latest_solid is not source.latest_solid
                or updated.body_names[updated.latest_solid_id] != ids
                or any(updated.body_material(i) != source.body_material(i) for i in range(count))):
            raise ValueError('The updated context would break source geometry or change a source body identity.')
        has_plane = any(step.kind == 'datum_plane' for step in ordered_steps)
        has_axis = any(step.kind == 'datum_axis' for step in ordered_steps)
        has_segment = any(step.parameters['method'] == CONTEXT_SEGMENT_METHOD for step in ordered_steps)
        has_arc = any(step.parameters['method'] == CONTEXT_ARC_METHOD for step in ordered_steps)
        has_circle = any(step.parameters['method'] == CONTEXT_CIRCLE_METHOD for step in ordered_steps)
        version = (CONTEXT_CIRCLE_ARCHIVE if has_circle else CONTEXT_ARC_ARCHIVE if has_arc else
                   CONTEXT_SEGMENT_ARCHIVE if has_segment else
                   CONTEXT_AXIS_ARCHIVE if has_axis else CONTEXT_PLANE_ARCHIVE if has_plane
                   else MULTI_CONTEXT_ARCHIVE if len(ordered_steps) > 1 else 69)
        data = repack_editable_snapshot(self.source_data, self.source, updated, version=version)
        revision = revision_from_graph(self.path.name, data, updated)
        candidate = prepare_external_update(self.parent, self.key, revision)
        before = self.parent.latest_solid.solids()
        after = candidate.latest_solid.solids()
        if (candidate.body_names[self.key] != self.parent.body_names[self.key] or len(before) != len(after)
                or not all(a.is_same(b) for a, b in zip(before[:-count], after[:-count], strict=True))):
            raise ValueError('The context update could not preserve the other assembly bodies.')
        return ContextCandidate(revision, data, candidate, tuple(step.id for step in ordered_steps),
                                tuple(local_geometry), tuple(step.kind for step in ordered_steps))


@dataclass(frozen=True)
class ContextCandidate:
    revision: 'ExternalRevision'
    data: bytes
    graph: 'FeatureGraph'
    reference_ids: tuple
    local_geometry: tuple
    kinds: tuple

    @property
    def point_ids(self):
        return tuple(identity for identity, kind in zip(self.reference_ids, self.kinds, strict=True)
                     if kind == 'datum_point')

    @property
    def local_points(self):
        return tuple(value for value, kind in zip(self.local_geometry, self.kinds, strict=True) if kind == 'datum_point')

    @property
    def point_id(self):
        return self.point_ids[0]

    @property
    def local_point(self):
        return self.local_points[0]


def begin_context(parent, key, selected, assembly_path=None, *, refresh=False):
    from UI.model.external_component import _active_external
    from UI.model.external_edit_in_place import read_pinned_source

    saved = _active_external(parent, key)
    path, stamp, _, graph, units, data = read_pinned_source(parent, key, selected, assembly_path)
    existing = [item for item in graph.features if is_context_feature(item)]
    if existing:
        if (not 1 <= len(existing) <= MAX_CONTEXT_POINTS
                or len({step.parameters['anchor'] for step in existing}) != len(existing)
                or any(step.parameters.get(field) != saved.parameters[field]
                       for step in existing for field in ('definition', 'occurrence', 'source', 'basename'))):
            raise ValueError('This source has a context for a different assembly occurrence.')
        if not refresh:
            raise ValueError('This source already has a context. Use Refresh Assembly Context.')
        if any(step.id not in graph.results for step in existing):
            raise ValueError('Unsuppress the assembly context references in the source before refreshing them.')
    elif refresh:
        raise ValueError('This source does not contain an assembly context reference.')
    return ContextSession(path, stamp, data, parent, key, graph, units, saved, tuple(existing))
