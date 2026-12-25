"""Convert interactive sketch tools into serializable parametric geometry."""
import math
import numpy as np
from UI.model.parametric_sketch import circle_radius_name
from UI.model.sketch_conic import conic_weight_value
from UI.model.sketch_constraints import arc_placement_constraints, line_placement_constraints
from UI.model.sketch_line_snap import line_point_name
from UI.model.sketch_pointer_input import POLYGON_DIAMETER_FIELDS
from UI.model.sketch_tangent_snap import arc_point_names, circle_center_name


RECTANGLES = frozenset({'rectangle', 'center_rectangle', 'three_point_rectangle'})
POLYGONS = frozenset({'polygon', 'circumscribed_polygon', 'edge_polygon'})
BUILTIN_LOOPS = RECTANGLES | POLYGONS


def _precision_constraints(tool, entity, entity_index, points):
    entered = getattr(tool, 'placed_precision', {}) or {}
    kind = getattr(tool, 'kind', None)
    if kind in POLYGONS and entity['type'] == 'line':
        from UI.model.sketch_polygon_constraint import polygon_constraint
        names = entity['points']
        result = [polygon_constraint(zip(names, names[1:]), points)]
        if kind == 'edge_polygon':
            # These are the two authored edge endpoints, not the solver's
            # canonical first side (which can change with point names).
            station = entered.get(1, {})
            edge = names[:2]
            if 'Length' in station:
                result.append({'kind': 'distance', 'entities': edge, 'value': station['Length']})
            if 'Angle' in station:
                result.append({'kind': 'line_angle', 'entities': [edge], 'value': station['Angle']})
            return result
        label = POLYGON_DIAMETER_FIELDS.get(kind)
        station = entered.get(1, {})
        count = len(names) - 1
        if label not in station:
            return result
        if count % 2:
            dimension = 'polygon_circumdiameter' if kind == 'polygon' else 'polygon_inscribed_diameter'
            return [*result, {'kind': dimension, 'entities': [names[:-1]], 'value': station[label]}]
        opposite = count // 2
        if kind == 'polygon':
            diameter = {'kind': 'distance', 'entities': [names[0], names[opposite]]}
        else:
            first, last = names[:2], names[opposite:opposite + 2]
            origin, side = map(lambda name: np.asarray(points[name]), first)
            ray = side - origin
            end = (np.asarray(points[last[0]]) + np.asarray(points[last[1]])) / 2
            if np.dot(end - origin, [-ray[1], ray[0]]) < 0:
                first = first[::-1]
            # One genuine distance equation across the parallel opposite
            # faces. Regularity supplies parallelism; this doesn't lock pose.
            diameter = {'kind': 'parallel_line_distance', 'entities': [first, last]}
        result.append({**diameter, 'value': station[label]})
        return result
    if not entered and kind not in RECTANGLES:
        return []
    if entity['type'] == 'circle':
        values = entered.get(1, {})
        return [{'kind': label.lower(), 'entities': [[entity['center'], circle_radius_name(entity_index)]],
                 'value': values[label]} for label in ('Radius', 'Diameter') if label in values]
    if entity['type'] == 'ellipse':
        axes, transverse = entered.get(1, {}), entered.get(2, {})
        for field, stage, label in (('radius_x', axes, 'Major radius'), ('rotation', axes, 'Angle'),
                                    ('radius_y', transverse, 'Minor radius')):
            if label in stage:
                entity[field] = stage[label]
        return []
    names = entity['points']
    if entity['type'] == 'arc':
        radius = entered.get(2, {}).get('Radius', entered.get(1, {}).get('Radius'))
        constraints = [{'kind': 'arc_radius', 'entities': [names], 'value': radius}] if radius is not None else []
        if 'Angle' in entered.get(2, {}):
            constraints.append({'kind': 'arc_sweep', 'entities': [names], 'value': entered[2]['Angle']})
        return constraints
    if entity['type'] == 'slot':
        axis = names[:2]
        width = entered.get(2, {}).get('Slot width')
        length = entered.get(1, {}).get('Length')
        angle = entered.get(1, {}).get('Angle')
        constraints = []
        if width is not None:
            constraints.append({'kind': 'slot_width', 'entities': names, 'value': width})
        if length is not None:
            constraints.append({'kind': 'slot_length', 'entities': names, 'value': length} if tool.mode == 'overall'
                               else {'kind': 'distance', 'entities': axis, 'value': length})
        if angle is not None:
            constraints.append({'kind': 'line_angle', 'entities': [axis], 'value': angle})
        return constraints
    if kind in RECTANGLES:
        width, height = names[:2], names[1:3]
        if kind == 'three_point_rectangle':
            constraints = [
                {'kind': 'perpendicular', 'entities': [width, height]},
                {'kind': 'parallel', 'entities': [width, names[2:4]]},
                {'kind': 'parallel', 'entities': [height, [names[3], names[0]]]},
            ]
            dimensions = (('Width', entered.get(1, {}), width), ('Height', entered.get(2, {}), height))
        else:
            edges = [[names[i], names[(i + 1) % 4]] for i in range(4)]
            orientation = ['horizontal' if abs(points[a][0] - points[b][0]) > abs(points[a][1] - points[b][1])
                           else 'vertical' for a, b in edges]
            constraints = [{'kind': axis, 'entities': [edge]} for axis, edge in zip(orientation, edges)]
            width, height = (edges[orientation.index(kind)] for kind in ('horizontal', 'vertical'))
            dimensions = (('Width', entered.get(1, {}), width), ('Height', entered.get(1, {}), height))
        for axis, (label, values, refs) in enumerate(dimensions):
            if label not in values:
                continue
            dimension = 'distance'
            if kind != 'three_point_rectangle':
                dimension = ('horizontal_distance', 'vertical_distance')[axis]
                if points[refs[1]][axis] < points[refs[0]][axis]:
                    refs = refs[::-1]
            constraints.append({'kind': dimension, 'entities': refs, 'value': values[label]})
        return constraints
    constraints = []
    for index, values in entered.items():
        segment = names[index - 1:index + 1]
        if 'Length' in values:
            constraints.append({'kind': 'distance', 'entities': segment, 'value': values['Length']})
        if 'Angle' in values:
            constraints.append({'kind': 'line_angle', 'entities': [segment], 'value': values['Angle']})
    return constraints


def capture_sketch(sketch, origin, x_axis, y_axis, *, point_aliases=None):
    origin, x_axis, y_axis = map(lambda v: np.asarray(v, dtype=float), (origin, x_axis, y_axis))
    points, entities, dimensions, aliases = {}, [], [], {}
    def local(point):
        delta = np.asarray(point, dtype=float) - origin
        return [float(np.dot(delta, x_axis)), float(np.dot(delta, y_axis))]
    for index, tool in enumerate(sketch.get('sketch_func', []), 1):
        if not getattr(tool, 'geometry_ready', True):
            continue
        kind = tool.type
        coords = list(getattr(tool, 'points', []))
        construction = bool(getattr(tool, 'is_construction', False))
        if kind == 'line':
            if len(coords) < 2: continue
            names = [line_point_name(index - 1, i) for i in range(len(coords))]
            if getattr(tool, 'kind', None) in BUILTIN_LOOPS and len(names) >= 4:
                # The closing segment shares the first corner. Closing the wire
                # does not create an extra, removable geometric restriction.
                aliases[names[-1]] = names[0]
                names[-1] = names[0]
            points.update({name: local(p) for name, p in zip(names, coords)})
            entity = {'type':'line', 'points':names}
        elif kind == 'circle':
            if getattr(tool, 'center', None) is None or getattr(tool, 'radius', None) is None: continue
            name = circle_center_name(index - 1)
            points[name] = local(tool.center)
            entity = {'type':'circle', 'center':name, 'radius':float(tool.radius)}
        elif kind == 'curve':
            if len(coords) < 3: continue
            names = list(arc_point_names(index - 1))
            points.update({name: local(p) for name,p in zip(names,coords[:3])})
            entity = {'type':'arc', 'points':names}
        elif kind == 'slot':
            if len(coords) < 3: continue
            names = [f'S{index}.P{i}' for i in range(1,4)]
            points.update({name: local(p) for name,p in zip(names,coords[:3])})
            entity = {'type':'slot', 'points':names}
        elif kind in ('spline','fit_spline','nurbs','periodic_nurbs'):
            if len(coords) < (4 if kind == 'spline' else 3): continue
            names = [f'SP{index}.P{i}' for i in range(1,len(coords)+1)]
            points.update({name:local(p) for name,p in zip(names,coords)})
            entity = {'type':kind, 'points':names}
            if kind == 'fit_spline' and getattr(tool, 'fit_closed', False):
                entity['fit_closed'] = True
            if kind in ('nurbs','periodic_nurbs'):
                entity.update(degree=tool.degree, weights=list(tool.weights))
                entity['knots' if kind == 'nurbs' else 'spans'] = list(tool.knots if kind == 'nurbs' else tool.spans)
                if getattr(tool, 'kind', None) == 'conic':
                    entity['conic'] = True
                    entity['weights'][1] = conic_weight_value(tool.rho, tool.rho_expression)
        elif kind == 'ellipse':
            if getattr(tool, 'center', None) is None: continue
            axis = np.asarray(tool.major_axis_vector, dtype=float)
            name = f'E{index}.center'; points[name] = local(tool.center)
            entity = {'type':'ellipse','center':name,'radius_x':float(tool.major_radius),
                      'radius_y':float(tool.minor_radius),
                      'rotation':math.degrees(math.atan2(np.dot(axis,y_axis),np.dot(axis,x_axis)))}
            if not getattr(tool, 'is_closed', False):
                if len(coords) < 5: continue
                entity.update(is_closed=False, start_angle=math.degrees(float(tool.start_angle)),
                              end_angle=math.degrees(float(tool.end_angle)))
        elif kind == 'point':
            for i, coord in enumerate(coords, 1): points[f'P{index}.{i}'] = local(coord)
            continue
        else:
            if coords: raise ValueError(f'Sketch element {kind} is not supported in parametric history.')
            continue
        entity['construction'] = construction
        if kind == 'line' and not construction and getattr(tool, 'is_centerline', False):
            entity['centerline'] = True
        entered = _precision_constraints(tool, entity, len(entities), points)
        # A Center Rectangle placed at the actual sketch origin must remain
        # centered there after editing either width or height. Keep the
        # center as a real named point and constrain it to the midpoint of
        # opposite corners; the four ordinary horizontal/vertical relations
        # ensure the second diagonal shares that same center.
        if getattr(tool,'kind',None)=='center_rectangle' and len(entity.get('points',()))==5:
            clicks=getattr(tool,'clicks',())
            if len(clicks)==2 and np.linalg.norm(np.asarray(local(clicks[0])))<=1.e-9:
                center_name=f'L{index}.Center'
                corners=entity['points']
                points[center_name]=[0.,0.]
                entered.extend((
                    {'kind':'coincident_origin','entities':[center_name]},
                    {'kind':'midpoint','entities':[center_name,[corners[0],corners[2]]]},
                ))
        if kind=='slot':
            # The width handle is a real perpendicular station on the
            # authored centerline, rather than a drifting projected point.
            a,b,w=entity['points']
            entered.append({'kind':'perpendicular','entities':[[a,b],[a,w]]})
        dimensions.extend(entered)
        entities.append(entity)
    from UI.model.sketch_slot_centerline import centerline_entities
    for index in range(len(entities)):
        if entities[index]['type']=='slot':
            centerline_entities(entities,index)
    constraints = []
    def serializable(value):
        if isinstance(value, (list, tuple, np.ndarray)):
            return [serializable(item) for item in value]
        if isinstance(value, np.generic):
            return value.item()
        return value
    def canonical(value):
        if isinstance(value, list):
            return [canonical(ref) for ref in value]
        return aliases.get(value, value) if isinstance(value, str) else value

    circle_radii = {entity['center']: circle_radius_name(index) for index, entity in enumerate(entities)
                    if entity['type'] == 'circle'}
    from UI.model.sketch_conic_snap import conic_placement_constraints
    for constraint in (*sketch.get('constraints', []), *line_placement_constraints(sketch),
                       *arc_placement_constraints(sketch), *conic_placement_constraints(sketch, entities=entities)):
        entry = {'kind':constraint.kind, 'entities':serializable(constraint.entities)}
        entry['entities'] = canonical(entry['entities'])
        if constraint.kind == 'coincident' and entry['entities'][0] == entry['entities'][1]:
            continue
        if constraint.kind == 'tangent_line_circle' and len(entry['entities'][1]) == 1:
            center = entry['entities'][1][0]
            entry['entities'][1].append(circle_radii[center])
        if constraint.value is not None: entry['value'] = serializable(constraint.value)
        if constraint.driven: entry['driven'] = True
        constraints.append(entry)
    if point_aliases is not None:
        point_aliases.update(aliases)
    constraints.extend(dimensions)
    return {'points':points, 'entities':entities, 'constraints':constraints}
