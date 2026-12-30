"""Serializable 2-D geometry for parametric feature sketches."""
from dataclasses import dataclass, field, replace
from functools import cached_property
from types import SimpleNamespace
import math
import numpy as np
from UI.model.sketch_fit_geometry import has_edited_fit_geometry
from UI.model.profiles import build_profiles
from UI.model.constraints import (Constraint, DRIVING_DIMENSIONS, SketchConstraintConflict,
                                  TANGENT_DIMENSIONS, solve_constraints)
from UI.model.sketch_projection_curves import named_sketch_curves
from UI.model.sketch_line_snap import PROJECTED_ORIGIN_COINCIDENT


@dataclass(frozen=True)
class ParametricSketch:
    plane: object
    profiles: tuple
    constraint_status: object = None
    profile_keys: tuple = ()
    tools: tuple = ()
    axis_segments: tuple = ()
    linked_edges: tuple = ()
    linked_points: tuple = ()
    detached_edges: tuple = ()
    detached_points: tuple = ()
    entities: tuple = ()
    spatial_edges: tuple = ()
    off_plane_edge_names: frozenset = frozenset()
    offset_edges: tuple = ()
    corner_edges: tuple = ()
    mirror_edges: tuple = ()
    mirror_points: tuple = ()
    mirror_construction_edges: frozenset = frozenset()
    pattern_edges: tuple = ()
    pattern_points: tuple = ()
    pattern_construction_edges: frozenset = frozenset()
    inline_spatial_edges: tuple = ()
    inline_spatial_points: tuple = ()
    suppressed_pattern_instances: frozenset = frozenset()
    blend_projected_edges: dict = field(default_factory=dict)
    live_blend_projections: frozenset = frozenset()
    unresolved_section_curves: frozenset = frozenset()
    reference_section_curves: frozenset = frozenset()
    origin_snap_points: tuple = ()
    live_cylinder_spline_rims: tuple = ()
    live_planar_spline_boundaries: frozenset = frozenset()
    unresolved_planar_spline_boundaries: frozenset = frozenset()
    live_closed_revolution_sections: frozenset = frozenset()
    interior_reference_sections: frozenset = frozenset()

    @cached_property
    def whole_sketch_extrude_indices(self):
        from UI.model.extrude_browser_profiles import whole_sketch_extrude_indices

        return whole_sketch_extrude_indices(self)

    @cached_property
    def projectable_curves(self):
        return named_sketch_curves(self.entities, self.tools, np.asarray(tuple(self.plane.z_dir)))

    @cached_property
    def line_snaps(self):
        from UI.model.sketch_line_snap import LinePlacement, collect_line_snaps

        segments = ((start, end, reference['points']) for reference, (start, end) in self.axis_segments)
        targets, references = collect_line_snaps(segments, history=True)
        origins = tuple(LinePlacement(np.asarray(point), PROJECTED_ORIGIN_COINCIDENT, identifier, True)
                        for identifier, point in self.origin_snap_points)
        return targets + origins, references

    @cached_property
    def line_tangent_curves(self):
        from UI.model.sketch_tangent_snap import TangentCurve

        curves = []
        for index, (entity, tool) in enumerate(zip(self.entities, self.tools)):
            if entity['type'] == 'circle':
                names = (entity['center'], circle_radius_name(index))
            elif entity['type'] == 'arc':
                names = entity['points']
            else:
                continue
            if all(isinstance(name, str) for name in names):
                curve = TangentCurve.from_tool(tool, names, history=True)
                if curve is not None:
                    curves.append(curve)
        return tuple(curves)

    @cached_property
    def arc_start_supports(self):
        from UI.model.sketch_arc_snap import arc_start_supports

        normal = np.asarray(tuple(self.plane.z_dir))
        return tuple(arc_start_supports(self.line_snaps[1], self.line_tangent_curves, normal))


def circle_radius_name(index):
    return f'@circle:{index}'


ELLIPSE_AXES = ('x', 'y')


def ellipse_radius_name(index, axis):
    return f'@ellipse:{axis}:{index}'


def has_named_ellipse_axes(entity):
    return (entity.get('type') == 'ellipse' and entity.get('is_closed', True)
            and isinstance(entity.get('center'), str) and 'curve_spans' not in entity)


def bake_released_ellipse_axes(params, state, released):
    """Freeze the last solved size when a driving semi-axis is released."""
    if state is None:
        return
    names = {entry['entities'][0][1] for entry in released
             if entry['kind'] == 'ellipse_axis_radius' and not entry.get('driven')}
    if not names:
        return
    for index, entity in enumerate(params['entities']):
        if not has_named_ellipse_axes(entity):
            continue
        for axis in ELLIPSE_AXES:
            name = ellipse_radius_name(index, axis)
            if name in names:
                entity[f'radius_{axis}'] = float(state.radii[name])


def build_sketch(plane, entities, number, points=None, constraints=None, linked_geometry=(), detached_geometry=(),
                 offsets=None, corners=None, mirrors=None, patterns=None, *, text_parameters=None, origins=None):
    if not isinstance(entities, list) or len(entities) > 1000:
        raise ValueError('Sketch entities must be a list with at most 1000 items.')
    solved = None
    named_points = {}
    origins = origins or {}
    origin_positions = {}
    origin_targets = []
    for identifier, (point, live) in origins.items():
        local = tuple(plane.to_local_coords(point))
        if not all(map(math.isfinite, local)) or abs(local[2]) > 1e-7:
            raise ValueError('The projected component origin is not a finite point in this sketch.')
        origin_positions[identifier] = local[:2]
        if live:
            origin_targets.append((identifier, tuple(point)))
    if points or constraints:
        if not isinstance(points, dict) or not points or len(points) > 1000:
            raise ValueError('Constrained sketches require named points.')
        for name, coordinates in points.items():
            if not isinstance(name, str) or not isinstance(coordinates, (list, tuple)) or len(coordinates) != 2:
                raise ValueError('Invalid named point.')
            named_points[name] = [number(value) for value in coordinates]
        if not isinstance(constraints, (list, type(None))) or len(constraints or []) > 1000:
            raise ValueError('Invalid constraint list.')
        eligible_axes, active_axes = {}, {}
        axis_direction = {}
        for index, entity in enumerate(entities):
            if not isinstance(entity, dict) or not has_named_ellipse_axes(entity):
                continue
            angle = math.radians(number(entity.get('rotation', 0)))
            for axis, unit in zip(ELLIPSE_AXES, ((math.cos(angle), math.sin(angle)), (-math.sin(angle), math.cos(angle)))):
                axis_name = ellipse_radius_name(index, axis)
                eligible_axes[axis_name] = entity['center'], number(entity[f'radius_{axis}'])
                axis_direction[axis_name] = unit
        for entry in constraints or []:
            if not isinstance(entry, dict) or entry.get('kind') != 'ellipse_axis_radius':
                continue
            refs = entry.get('entities')
            if (not isinstance(refs, list) or len(refs) != 1 or not isinstance(refs[0], list)
                    or len(refs[0]) != 2 or not all(isinstance(ref, str) for ref in refs[0])
                    or refs[0][1] not in eligible_axes or eligible_axes[refs[0][1]][0] != refs[0][0]):
                raise ValueError('Select a named semi-axis of a full ellipse.')
            side = entry.get('axis_side', 1)
            if type(side) is not int or side not in (-1, 1):
                raise ValueError('Ellipse semi-axis side must be +1 or −1.')
            if not entry.get('driven'):
                name = refs[0][1]
                if name in active_axes:
                    raise ValueError('This ellipse semi-axis already has a driving dimension.')
                active_axes[name] = eligible_axes[name][1]

        def ellipse_descriptor(index):
            entity = entities[index]
            axes = [ellipse_radius_name(index, axis) if ellipse_radius_name(index, axis) in active_axes
                    else number(entity[f'radius_{axis}']) for axis in ELLIPSE_AXES]
            return ['ellipse', entity['center'], *axes, number(entity.get('rotation', 0))]

        def tuples(value):
            return tuple(tuples(item) for item in value) if isinstance(value, (list, tuple)) else value
        def path_descriptors(indices):
            if not isinstance(indices, list) or not 1 <= len(indices) <= 30:
                raise ValueError('Composite slot requires 1 to 30 path segments.')
            result = []
            for index in indices:
                if type(index) is not int or not 0 <= index < len(entities): raise ValueError('Missing path segment.')
                source = entities[index]
                if has_edited_fit_geometry(source):
                    raise ValueError('This path operation does not support this edited fit spline.')
                kind, names = source.get('type'), source.get('points')
                if kind not in ('line', 'arc', 'spline', 'fit_spline', 'nurbs') or not isinstance(names, list):
                    raise ValueError('Unsupported composite path segment.')
                if (kind == 'line' and len(names) != 2) or not all(isinstance(name, str) for name in names):
                    raise ValueError('Path segments require named points; lines require exactly two.')
                result.append([kind, names, source.get('degree', 0),
                               [number(x) for x in source.get('knots', [])],
                               [number(x) for x in source.get('weights', [])]])
            return result
        def expand_nurbs(value):
            if isinstance(value, list) and len(value) == 2 and value[0] == '@curve':
                index = value[1]
                if type(index) is not int or not 0 <= index < len(entities): raise ValueError('Missing curve.')
                item = entities[index]
                kind = item.get('type')
                if kind == 'circle': return ['circle', item['center'], circle_radius_name(index)]
                if kind == 'ellipse':
                    if not item.get('is_closed', True): raise ValueError('General curvature constraints on elliptical arcs are not yet supported.')
                    return ellipse_descriptor(index)
                if kind in ('line','arc','spline','fit_spline','nurbs','periodic_nurbs'):
                    names = item.get('points')
                    if not isinstance(names, list) or not all(isinstance(name, str) for name in names): raise ValueError('Curve requires named points.')
                    if kind == 'line' and len(names) != 2: raise ValueError('Select an individual line segment.')
                    return [kind, names, item.get('degree', 0),
                            [number(x) for x in item.get('knots', [])],
                            [number(x) for x in item.get('weights', [])],
                            [number(x) for x in item.get('spans', [1]*len(names))]]
                raise ValueError('Unsupported curve type for curvature continuity.')
            if isinstance(value, list) and len(value) == 2 and value[0] == '@composite_path_slot':
                index = value[1]
                if type(index) is not int or not 0 <= index < len(entities) or entities[index].get('type') != 'composite_path_slot':
                    raise ValueError('Constraint references a missing composite path slot.')
                item = entities[index]
                return ['@composite_path_slot', number(item['radius']), path_descriptors(item.get('curves'))]
            if isinstance(value, list) and len(value) == 2 and value[0] == '@spline_slot':
                index = value[1]
                if type(index) is not int or not 0 <= index < len(entities) or entities[index].get('type') != 'spline_slot':
                    raise ValueError('Constraint references a missing spline slot.')
                slot = entities[index]
                curve = slot.get('curve')
                if type(curve) is not int or not 0 <= curve < len(entities) or entities[curve].get('type') not in ('spline', 'fit_spline', 'nurbs'):
                    raise ValueError('Spline slot requires a supported open spline path.')
                source = entities[curve]
                if has_edited_fit_geometry(source):
                    raise ValueError('Spline Slot does not support this edited fit spline.')
                names = source['points']
                if not all(isinstance(point, str) for point in names):
                    raise ValueError('Constrained spline slot requires named points.')
                return ['@spline_slot', number(slot['radius']), source['type'], source.get('degree', 0),
                        [number(x) for x in source.get('knots', [])], [number(x) for x in source.get('weights', [])], *names]
            if isinstance(value, list) and len(value) == 2 and value[0] == '@periodic_nurbs':
                index = value[1]
                if type(index) is not int or not 0 <= index < len(entities) or entities[index].get('type') != 'periodic_nurbs':
                    raise ValueError('Constraint references a missing periodic NURBS.')
                item = entities[index]
                return ['@periodic_nurbs', item['degree'], [number(x) for x in item['weights']],
                        [number(x) for x in item.get('spans', [1] * len(item['points']))], *item['points']]
            if isinstance(value, list) and len(value) == 2 and value[0] == '@arc_slot':
                index = value[1]
                if type(index) is not int or not 0 <= index < len(entities) or entities[index].get('type') != 'arc_slot':
                    raise ValueError('Constraint references a missing arc slot.')
                item = entities[index]
                if not all(isinstance(point, str) for point in item['points']):
                    raise ValueError('Constrained arc slot requires named points.')
                return ['@arc_slot', number(item['radius']), *item['points']]
            if isinstance(value, list) and len(value) == 2 and value[0] == '@polyline_slot':
                index = value[1]
                if type(index) is not int or not 0 <= index < len(entities) or entities[index].get('type') != 'polyline_slot':
                    raise ValueError('Constraint references a missing composite slot.')
                item = entities[index]
                if not all(isinstance(point, str) for point in item['points']):
                    raise ValueError('Constrained composite slot requires named points.')
                return ['@polyline_slot', number(item['radius']), *item['points']]
            if isinstance(value, list) and len(value) == 2 and value[0] == '@nurbs':
                index = value[1]
                if type(index) is not int or not 0 <= index < len(entities) or entities[index].get('type') != 'nurbs':
                    raise ValueError('Constraint references a missing NURBS.')
                item = entities[index]
                return ['@nurbs', item['degree'], [number(x) for x in item['knots']],
                        [number(x) for x in item['weights']], *item['points']]
            return [expand_nurbs(item) for item in value] if isinstance(value, list) else value
        radii = active_axes.copy()
        parsed = []
        for index, entity in enumerate(entities):
            if isinstance(entity, dict) and entity.get('type') == 'circle':
                name = circle_radius_name(index)
                radii[name] = number(entity['radius'])
                if isinstance(entity['radius'], str):
                    parsed.append(Constraint('radius', ((entity.get('center'), name),), radii[name]))
            elif isinstance(entity, dict) and entity.get('type') == 'composite_path_slot':
                descriptors = path_descriptors(entity.get('curves'))
                parsed.extend(Constraint('composite_path_joint', tuples([a, b])) for a, b in zip(descriptors, descriptors[1:]))
        arc_centers = None
        tangent_sources = None
        from UI.model.sketch_fit_insert import fit_curve_dependency
        fitted_sources = [(index, item['points']) for index, item in enumerate(entities)
                          if isinstance(item, dict) and item.get('type') == 'fit_spline'
                          and has_edited_fit_geometry(item)]
        from UI.model.sketch_dimensions import validate_angular_label_placement, validate_radial_reference_display

        bound_origin_endpoints = set()
        line_endpoints = {name for item in entities if isinstance(item, dict) and item.get('type') == 'line'
                          and isinstance(item.get('points'), list) and len(item['points']) >= 2
                          for name in item['points'] if isinstance(name, str)}
        for entry in constraints or []:
            if not isinstance(entry, dict) or not isinstance(entry.get('kind'), str) or not isinstance(entry.get('entities'), list):
                raise ValueError('Invalid sketch constraint.')
            validate_radial_reference_display(entry)
            validate_angular_label_placement(entry)
            driven = entry.get('driven', False)
            if not isinstance(driven, bool) or driven and entry['kind'] not in DRIVING_DIMENSIONS:
                raise ValueError('Only sketch dimensions can be reference measurements.')
            value = entry.get('value')
            constraint_entities = entry['entities']
            if entry['kind'] == PROJECTED_ORIGIN_COINCIDENT:
                if (len(constraint_entities) != 2 or not all(isinstance(ref, str) for ref in constraint_entities)
                        or value is not None):
                    raise ValueError('A projected origin constraint needs a line endpoint and an origin link.')
                endpoint, identifier = constraint_entities
                if endpoint not in line_endpoints or endpoint not in named_points or endpoint in bound_origin_endpoints:
                    raise ValueError('Choose an unbound named line endpoint for the projected origin.')
                if identifier not in origin_positions:
                    raise ValueError('The line endpoint still requires its linked component origin.')
                parsed.append(Constraint('fixed', (endpoint,), origin_positions[identifier]))
                bound_origin_endpoints.add(endpoint)
                continue
            fit_geometry_relations = ('point_sliding_spline', 'tangent_spline_line', 'curvature_spline_line')
            if (entry['kind'] not in fit_geometry_relations and fitted_sources
                    and any(fit_curve_dependency(constraint_entities, index, names) for index, names in fitted_sources)):
                raise ValueError('This relation does not support this edited fit spline.')
            if entry['kind'] in ('tangent_spline_line', 'curvature_spline_line'):
                from UI.model.sketch_point_curve import supports_sliding_spline
                if len(constraint_entities) != 4:
                    raise ValueError('Choose one spline endpoint and one line endpoint.')
                spline_ref, spline_end, line_ref, line_end = constraint_entities
                def matches_segment(item):
                    names = item.get('points', ())
                    return item.get('type') == 'line' and any(
                        set(line_ref) == set(pair) for pair in zip(names, names[1:]))
                if (not isinstance(line_ref, list) or len(line_ref) != 2 or not all(isinstance(name, str) for name in line_ref)
                        or line_end not in line_ref or not any(matches_segment(item) for item in entities)):
                    raise ValueError('Choose a finite native straight segment and its endpoint.')
                if isinstance(spline_ref, list) and len(spline_ref) == 2 and spline_ref[0] == '@nurbs':
                    idx = spline_ref[1]
                    candidates = [entities[idx]] if type(idx) is int and 0 <= idx < len(entities) else []
                    candidates = [item for item in candidates if item.get('type') == 'nurbs']
                elif isinstance(spline_ref, list):
                    fit = spline_ref and spline_ref[0] == '@fit'
                    refs = spline_ref[1:] if fit else spline_ref
                    candidates = [item for item in entities if item.get('type') == ('fit_spline' if fit else 'spline')
                                  and item.get('points') == refs]
                else:
                    candidates = []
                if (len(candidates) != 1 or not supports_sliding_spline(candidates[0]) or candidates[0].get('fit_closed')
                        or spline_end not in (candidates[0]['points'][0], candidates[0]['points'][-1])
                        or entry['kind'] == 'curvature_spline_line' and candidates[0].get('conic')):
                    raise ValueError('Select an untrimmed native spline endpoint with compatible curvature.')
                if has_edited_fit_geometry(candidates[0]):
                    constraint_entities = [['@fit_edited', candidates[0]], spline_end, line_ref, line_end]
            if entry['kind'] == 'point_sliding_spline':
                from UI.model.sketch_point_curve import supports_sliding_spline
                if (len(constraint_entities) != 2 or not isinstance(constraint_entities[0], str)
                        or constraint_entities[0] not in named_points
                        or not isinstance(constraint_entities[1], list) or len(constraint_entities[1]) != 2
                        or constraint_entities[1][0] != '@curve' or type(constraint_entities[1][1]) is not int):
                    raise ValueError('A sliding attachment needs a named point and a native open spline.')
                index = constraint_entities[1][1]
                if (not 0 <= index < len(entities) or not supports_sliding_spline(entities[index])
                        or constraint_entities[0] in entities[index]['points']):
                    raise ValueError('Choose a distinct point and an untrimmed native spline.')
                if has_edited_fit_geometry(entities[index]):
                    constraint_entities = [constraint_entities[0], ['edited_fit', entities[index]]]
            if entry['kind'] == 'point_sliding_ellipse':
                if (len(constraint_entities) != 2 or not isinstance(constraint_entities[0], str)
                        or constraint_entities[0] not in named_points
                        or not isinstance(constraint_entities[1], list) or len(constraint_entities[1]) != 2
                        or constraint_entities[1][0] != '@curve' or type(constraint_entities[1][1]) is not int):
                    raise ValueError('A sliding attachment needs a named point and a native ellipse.')
                index = constraint_entities[1][1]
                if not 0 <= index < len(entities):
                    raise ValueError('The selected ellipse is missing.')
                item = entities[index]
                if (item.get('type') != 'ellipse' or item.get('center') not in named_points
                        or item.get('curve_spans') or item.get('center') == constraint_entities[0]):
                    raise ValueError('Choose a distinct point and an untrimmed native ellipse.')
                bounds = (0., 360.) if item.get('is_closed', True) else (
                    number(item.get('start_angle', 0.)), number(item.get('end_angle', 360.)))
                constraint_entities = [constraint_entities[0], [*ellipse_descriptor(index), *bounds]]
            if entry['kind'] in TANGENT_DIMENSIONS:
                if tangent_sources is None:
                    segments, circles, arcs = set(), set(), set()
                    for index, item in enumerate(entities):
                        if not isinstance(item, dict):
                            continue
                        points = item.get('points')
                        if item.get('type') == 'line' and isinstance(points, list):
                            segments.update(frozenset((a, b)) for a, b in zip(points, points[1:])
                                            if isinstance(a, str) and isinstance(b, str))
                        elif item.get('type') == 'circle' and isinstance(item.get('center'), str):
                            circles.add((item['center'], circle_radius_name(index)))
                        elif (item.get('type') == 'arc' and isinstance(points, list) and len(points) == 3
                              and all(isinstance(name, str) for name in points)):
                            arcs.add(tuple(points))
                    tangent_sources = segments, circles, arcs
                arc_dimension = entry['kind'].startswith('arc_')
                if (len(constraint_entities) != 2
                        or any(not isinstance(ref, list) or not all(isinstance(name, str) for name in ref)
                               for ref in constraint_entities)
                        or len(constraint_entities[0]) != 2
                        or frozenset(constraint_entities[0]) not in tangent_sources[0]
                        or tuple(constraint_entities[1]) not in tangent_sources[2 if arc_dimension else 1]):
                    raise ValueError('Tangent distance requires a native straight segment and circle or arc.')
            if entry['kind'] == 'center_distance':
                if arc_centers is None:
                    native = [item['points'] for item in entities if isinstance(item, dict)
                              and item.get('type') == 'arc' and isinstance(item.get('points'), list)
                              and len(item['points']) == 3 and all(isinstance(ref, str) for ref in item['points'])]
                    arc_centers = {tuple(ref) for ref in native} | {(b, a, m) for a, b, m in native}
                def valid_center(operand):
                    if isinstance(operand, str):
                        return operand in named_points
                    return (isinstance(operand, list) and len(operand) == 3
                            and all(isinstance(name, str) for name in operand)
                            and tuple(operand) in arc_centers)
                if len(constraint_entities) != 2 or not all(map(valid_center, constraint_entities)):
                    raise ValueError('Center distance requires a named point or a native arc center on each end.')
            if entry['kind'] in ('tangent_arc_ellipse', 'curvature_arc_ellipse',
                                  'tangent_spline_ellipse', 'curvature_spline_ellipse'):
                if len(constraint_entities) != 3 or type(constraint_entities[2]) is not int:
                    raise ValueError('Arc / ellipse constraint requires an ellipse index.')
                index = constraint_entities[2]
                if not 0 <= index < len(entities) or entities[index].get('type') != 'ellipse':
                    raise ValueError('Arc / ellipse constraint references a missing ellipse.')
                ellipse = entities[index]
                if not ellipse.get('is_closed', True):
                    raise ValueError('This constraint requires a closed ellipse.')
                if not isinstance(ellipse.get('center'), str):
                    raise ValueError('Constrained ellipse requires a named center.')
                constraint_entities = [constraint_entities[0], constraint_entities[1], ellipse_descriptor(index)]
            if entry['kind'] == 'fixed_curve':
                if not isinstance(value, list):
                    raise ValueError('A fixed curve requires explicit coordinates.')
                value = tuple(tuple(number(coord) for coord in item) if isinstance(item, list) else number(item)
                              for item in value)
            elif isinstance(value, list):
                value = tuple(number(item) for item in value)
            elif value is not None:
                value = number(value)
            parsed.append(Constraint(entry['kind'], tuples(expand_nurbs(constraint_entities)), value, driven))
        solved = solve_constraints(named_points, radii, parsed)
        from UI.model.sketch_polygon_constraint import POLYGON_DIAMETERS, validate_polygon_diameter_entities
        if any(entry.kind in POLYGON_DIAMETERS for entry in parsed):
            validate_polygon_diameter_entities(parsed, entities)
        if axis_direction:
            passive_axes = {name: value for name, (_, value) in eligible_axes.items() if name not in active_axes}
            solved = replace(solved, radii={**passive_axes, **solved.radii}, ellipse_axes=axis_direction)
        if solved.status == 'conflict':
            def describe(constraint):
                names = []
                def collect(ref):
                    if isinstance(ref, str) and ref in named_points:
                        names.append(ref)
                    elif isinstance(ref, (list, tuple)):
                        for item in ref:
                            collect(item)
                collect(constraint.entities)
                label = constraint.kind.replace('_', ' ').capitalize()
                if constraint.kind in DRIVING_DIMENSIONS:
                    label += f' {constraint.value:g}'
                return label + (' · ' + '–'.join(dict.fromkeys(names)) if names else '')

            details = '\n'.join(describe(constraint) for constraint in solved.conflicts)
            raise SketchConstraintConflict(f'Sketch constraints conflict (residual {solved.residual:.3g}).'
                             + (f'\n{details}' if details else ''))
        for entry in constraints or []:
            if entry.get('driven', False):
                from UI.model.sketch_dimensions import measure_dimension
                try:
                    measure_dimension(entry, solved)
                except (KeyError, IndexError, TypeError, ValueError) as exc:
                    raise ValueError('A reference dimension needs valid sketch geometry.') from exc
        named_points = solved.points
        # Capsule components hidden by the union are not valid boundary targets.
        from UI.model.constraints import composite_slot_contact
        from UI.model.tools.Slot import polyline_slot_edges
        import build123d as cad
        for constraint in parsed:
            entity = constraint.entities[2] if constraint.kind in ('tangent_arc_slot', 'curvature_arc_slot', 'tangent_spline_slot', 'curvature_spline_slot') else (constraint.entities[1] if constraint.kind == 'point_on_slot' else ())
            if entity and entity[0] == '@polyline_slot':
                radius, names = entity[1], entity[2:]
                component = constraint.entities[2] if constraint.kind == 'point_on_slot' else constraint.entities[3]
                contact, _, _ = composite_slot_contact([named_points[name] for name in names], radius, component, constraint.value)
                edges = polyline_slot_edges([(named_points[name][0], named_points[name][1], 0) for name in names], (0, 0, 1), radius)
                vertex = cad.Vertex(float(contact[0]), float(contact[1]), 0)
                if not edges or min(vertex.distance_to(edge) for edge in edges) > 1e-6:
                    raise ValueError('Selected composite slot contact is hidden inside the slot.')

    def point(value):
        if isinstance(value, str):
            if value not in named_points:
                raise ValueError(f'Unknown sketch point: {value}')
            value = named_points[value].tolist() if hasattr(named_points[value], 'tolist') else named_points[value]
        if not isinstance(value, (tuple, list)) or len(value) != 2:
            raise ValueError('Sketch point must contain two coordinates.')
        return np.asarray(tuple(plane.from_local_coords((number(value[0]), number(value[1]), 0))), dtype=float)
    tools, axis_segments = [], []
    blend_sources = set()
    blend_projections, live_blend_projections = {}, set()
    for geometry in linked_geometry:
        if geometry.spatial:
            continue
        edges = dict(geometry.edges)
        for name, anchors in geometry.endpoint_anchors:
            if name in edges:
                blend_projections[name] = edges[name], anchors
                if geometry.live:
                    live_blend_projections.add(name)
    for index, entity in enumerate(entities):
        if not isinstance(entity, dict):
            raise ValueError('Invalid sketch entity.')
        kind = entity.get('type')
        construction = entity.get('construction', False)
        if type(construction) is not bool:
            raise ValueError('Construction flag must be true or false.')
        if kind == 'line':
            values = entity.get('points')
            if not isinstance(values, list) or len(values) < 2:
                raise ValueError('Line requires at least two points.')
            tool = SimpleNamespace(type='line', points=[point(value) for value in values])
            for i, (start, end) in enumerate(zip(tool.points, tool.points[1:])):
                if np.linalg.norm(end - start) < 1e-9:
                    continue
                reference = {'kind': 'sketch_line', 'points': values[i:i + 2]}
                axis_segments.append((reference, (start, end)))
        elif kind == 'line_blend':
            from UI.model.sketch_blend import blend_controls, blend_support_indices
            supports = entity.get('supports')
            blend_sources.update(blend_support_indices(entities[:len(tools)], supports))
            tool = SimpleNamespace(type='spline', points=blend_controls(supports, point))
        elif kind == 'curve_blend':
            from UI.model.sketch_curve_blend import geometry_for_curve_blend

            source_indices, controls = geometry_for_curve_blend(
                entities[:index], tools, entity.get('supports'), entity.get('continuity'), point,
                np.asarray(tuple(plane.z_dir)), projected=blend_projections)
            blend_sources.update(source for source in source_indices if type(source) is int)
            tool = SimpleNamespace(type='curve_blend', points=controls)
        elif kind == 'spline':
            values = entity.get('points')
            if not isinstance(values, list) or len(values) != 4:
                raise ValueError('Cubic spline requires four control points.')
            control = [point(value) for value in values]
            if np.linalg.norm(control[1] - control[0]) < 1e-9 or np.linalg.norm(control[3] - control[2]) < 1e-9:
                raise ValueError('Spline endpoint tangent must be non-zero.')
            tool = SimpleNamespace(type='spline', points=control)
        elif kind == 'fit_spline':
            from UI.model.constraints import fit_spline, fit_spline_endpoint
            values = entity.get('points')
            if not isinstance(values, list) or not 3 <= len(values) <= 100:
                raise ValueError('Fit spline requires between 3 and 100 points.')
            control = [point(value) for value in values]
            fit_parameters = entity.get('fit_parameters')
            end_tangents = entity.get('fit_end_tangents')
            closed_fit = entity.get('fit_closed', False)
            if 'fit_closed' in entity and closed_fit is not True:
                raise ValueError('Invalid periodic fit spline data.')
            if end_tangents is not None:
                local = [named_points[value] if isinstance(value, str) else [number(v) for v in value]
                         for value in values]
                fit_spline(local, fit_parameters, end_tangents)  # Validate local directions before mapping.
                x_axis, y_axis = np.asarray(tuple(plane.x_dir)), np.asarray(tuple(plane.y_dir))
                end_tangents = [None if vector is None else vector[0]*x_axis + vector[1]*y_axis
                                for vector in end_tangents]
            interior = entity.get('fit_interior_tangents')
            if 'fit_interior_tangents' in entity:
                if closed_fit:
                    raise ValueError('Interior tangent handles require an open spline.')
                from UI.model.sketch_fit_interior import fitted_tangent_slots
                x_axis, y_axis = np.asarray(tuple(plane.x_dir)), np.asarray(tuple(plane.y_dir))
                interior = [(station, vector[0]*x_axis + vector[1]*y_axis)
                            for station, vector in fitted_tangent_slots(interior, len(control), 2)]
            periodic_tangents = None
            if 'fit_periodic_tangents' in entity:
                if not closed_fit or any(key in entity for key in ('fit_end_tangents', 'fit_interior_tangents', 'fit_curvatures')):
                    raise ValueError('Periodic tangent handles require a closed fit spline without open handles.')
                from UI.model.sketch_fit_periodic_tangent import periodic_tangent_slots

                x_axis, y_axis = np.asarray(tuple(plane.x_dir)), np.asarray(tuple(plane.y_dir))
                periodic_tangents = tuple((station, vector[0]*x_axis + vector[1]*y_axis)
                                          for station, vector in periodic_tangent_slots(
                                              entity['fit_periodic_tangents'], len(control), 2))
            periodic_curvature = None
            if 'fit_periodic_curvatures' in entity:
                from UI.model.sketch_fit_periodic_curvature import periodic_curvature_slots

                if not closed_fit or 'fit_curvatures' in entity:
                    raise ValueError('Periodic curvature targets require a closed fit spline without open targets.')
                periodic_curvature = periodic_curvature_slots(entity['fit_periodic_curvatures'], len(control))
            curvature = None
            if 'fit_curvatures' in entity:
                if closed_fit:
                    raise ValueError('Curvature targets require an open spline.')
                from UI.model.sketch_fit_curvature import fitted_curvature_slots
                curvature = fitted_curvature_slots(entity['fit_curvatures'], len(control))
            period = entity.get('fit_period')
            if 'fit_period' in entity and period is None:
                raise ValueError('Invalid explicit fit spline period.')
            fit_spline_endpoint(control, 0, fit_parameters, end_tangents, closed=closed_fit, period=period)
            if not closed_fit:
                fit_spline_endpoint(control, 1, fit_parameters, end_tangents)
            tool = SimpleNamespace(type='fit_spline', points=control, fit_parameters=fit_parameters,
                                   fit_end_tangents=end_tangents, fit_closed=closed_fit,
                                   fit_interior_tangents=interior, fit_curvatures=curvature,
                                   fit_periodic_tangents=periodic_tangents, fit_periodic_curvatures=periodic_curvature, fit_period=period)
        elif kind == 'nurbs':
            from UI.model.nurbs import nurbs_data, nurbs_contact
            values = entity.get('points')
            if not isinstance(values, list): raise ValueError('NURBS requires control points.')
            control = [point(value) for value in values]
            knots = [number(x) for x in entity['knots']]
            weights = [number(x) for x in entity['weights']]
            control, degree, knots, weights = nurbs_data(control, entity['degree'], knots, weights)
            nurbs_contact(control, degree, knots, weights, 0)
            nurbs_contact(control, degree, knots, weights, 1)
            tool = SimpleNamespace(type='nurbs', points=control, degree=degree, knots=knots, weights=weights)
        elif kind == 'periodic_nurbs':
            from UI.model.nurbs import periodic_nurbs_data, periodic_nurbs_contact
            values = entity.get('points')
            if not isinstance(values, list): raise ValueError('Periodic NURBS requires control points.')
            control = [point(value) for value in values]
            weights = [number(x) for x in entity['weights']]
            spans = [number(x) for x in entity.get('spans', [1] * len(values))]
            periodic_nurbs_data(control, entity['degree'], weights, spans)
            periodic_nurbs_contact(control, entity['degree'], weights, 0, spans)
            tool = SimpleNamespace(type='periodic_nurbs', points=control, degree=entity['degree'], weights=weights, spans=spans)
        elif kind == 'circle':
            center = point(entity['center'])
            radius = solved.radii[circle_radius_name(index)] if solved is not None else number(entity['radius'])
            if radius <= 1e-6: raise ValueError('Circle radius must be positive.')
            tool = SimpleNamespace(type='circle', points=[], center=center, radius=radius)
        elif kind == 'arc':
            values = entity.get('points')
            if not isinstance(values, list) or len(values) != 3:
                raise ValueError('Arc requires start, end and intermediate points.')
            tool = SimpleNamespace(type='curve', points=[point(value) for value in values])
        elif kind == 'ellipse':
            center = point(entity['center'])
            a, b = (solved.radii[ellipse_radius_name(index, axis)] if has_named_ellipse_axes(entity) and solved is not None
                    else number(entity[f'radius_{axis}']) for axis in ELLIPSE_AXES)
            if min(a, b) <= 1e-6: raise ValueError('Ellipse radii must be positive.')
            angle = math.radians(number(entity.get('rotation', 0)))
            x, y = np.asarray(tuple(plane.x_dir)), np.asarray(tuple(plane.y_dir))
            axis = np.cos(angle) * x + np.sin(angle) * y
            closed = entity.get('is_closed', True)
            if type(closed) is not bool: raise ValueError('Ellipse closure flag must be boolean.')
            start = math.radians(number(entity.get('start_angle', 0)))
            end = math.radians(number(entity.get('end_angle', 360)))
            if not closed and (end <= start or end-start >= 2*math.pi-1e-9):
                raise ValueError('Elliptical arc sweep must be between 0 and 360 degrees.')
            tool = SimpleNamespace(type='ellipse', points=[] if closed else [center]*5, center=center, major_radius=a,
                                   minor_radius=b, major_axis_vector=axis, is_closed=closed, start_angle=start, end_angle=end)
        elif kind == 'text':
            import build123d as cad
            from UI.model.profiles import indexed_sketch_edges

            content, font = entity.get('text'), entity.get('font', 'Arial')
            size = number(entity.get('size', 5))
            if not isinstance(content, str) or not content.strip() or len(content) > 256 or size <= 1e-6:
                raise ValueError('Enter sketch text of at most 256 characters and a positive height.')
            if not isinstance(font, str) or not font or len(font) > 128:
                raise ValueError('Choose a system font.')
            if 'text_layout' in entity:
                from UI.model.sketch_text_parameters import resolve_sketch_text
                content = resolve_sketch_text(content, entity['text_layout'], number, text_parameters=text_parameters)
            path = None
            position = number(entity.get('path_position', 0))
            if not 0 <= position <= 1:
                raise ValueError('The position on the text path must be between 0 and 1.')
            if 'curve' in entity:
                path_index, segment = entity['curve'], entity.get('segment', 0)
                if type(path_index) is not int or not 0 <= path_index < len(tools):
                    raise ValueError('The sketch text path must be an earlier curve in the same sketch.')
                edge = dict(indexed_sketch_edges(tools[path_index], tuple(plane.z_dir))).get(segment)
                if edge is None:
                    raise ValueError('The sketch text path segment is missing.')
                path = plane.to_local_coords(edge)
            frame = None
            advanced = 'text_layout' in entity
            if 'frame_alignment' in entity and 'frame' not in entity:
                raise ValueError('Text alignment requires a Text Frame.')
            if 'frame' in entity:
                from UI.model.sketch_text_frame import place_text_in_frame, text_frame_alignment, text_frame_size
                if path is not None or not advanced and ('\n' in content or '\r' in content):
                    raise ValueError('A Text Frame supports one line without a text path.')
                frame = text_frame_size(entity['frame'], number)
                alignment = text_frame_alignment(entity.get('frame_alignment', {}))
            center = point(entity['center'])
            if advanced:
                from UI.model.sketch_text_layout import build_advanced_sketch_text
                text = build_advanced_sketch_text(entity, number, path, content=content)
            else:
                text = cad.Text(content, size, font=font, rotation=number(entity.get('rotation', 0)),
                                path=path, position_on_path=position)
            if frame is not None:
                text = place_text_in_frame(text, frame, alignment)
            shape = plane.from_local_coords(text)
            if path is None:
                shape = shape.translate(cad.Vector(center) - plane.origin)
            tool = SimpleNamespace(type='text', points=[], shape=shape, text_content=content)
        elif kind == 'slot':
            values = entity.get('points')
            if not isinstance(values, list) or len(values) != 3:
                raise ValueError('Slot requires two centers and a width point.')
            tool = SimpleNamespace(type='slot', points=[point(value) for value in values])
        elif kind == 'polyline_slot':
            from UI.model.tools.Slot import polyline_slot_edges
            values = entity.get('points')
            if not isinstance(values, list) or not 2 <= len(values) <= 100:
                raise ValueError('Polyline slot requires 2 to 100 path points.')
            radius = number(entity['radius'])
            control = [point(value) for value in values]
            polyline_slot_edges(control, np.asarray(tuple(plane.z_dir)), radius)
            tool = SimpleNamespace(type='polyline_slot', points=control, radius=radius)
        elif kind == 'arc_slot':
            from UI.model.arc_slot import arc_slot_edges
            values = entity.get('points')
            if not isinstance(values, list) or len(values) != 3:
                raise ValueError('Arc slot requires start, end and intermediate path points.')
            radius = number(entity['radius'])
            control = [point(value) for value in values]
            arc_slot_edges(control, np.asarray(tuple(plane.z_dir)), radius)
            tool = SimpleNamespace(type='arc_slot', points=control, radius=radius)
        elif kind == 'spline_slot':
            from UI.model.spline_slot import spline_slot_edges, spline_slot_contact
            index = entity.get('curve')
            if type(index) is not int or not 0 <= index < len(entities) or entities[index].get('type') not in ('spline', 'fit_spline', 'nurbs'):
                raise ValueError('Spline slot requires a supported open spline path.')
            source = entities[index]
            if has_edited_fit_geometry(source):
                raise ValueError('Spline Slot does not support this edited fit spline.')
            values = source['points']
            radius = number(entity['radius'])
            path_kind, degree = source['type'], source.get('degree')
            knots = [number(x) for x in source.get('knots', [])]
            weights = [number(x) for x in source.get('weights', [])]
            local = [named_points[v] if isinstance(v, str) else [number(q) for q in v] for v in values]
            for t in np.linspace(0, 1, 129):
                spline_slot_contact(local, radius, 'left', float(t), path_kind, degree, knots, weights)
                spline_slot_contact(local, radius, 'right', float(t), path_kind, degree, knots, weights)
            control = [point(value) for value in values]
            spline_slot_edges(control, radius, path_kind, degree, knots, weights)
            tool = SimpleNamespace(type='spline_slot', points=control, radius=radius, path_kind=path_kind, degree=degree, knots=knots, weights=weights)
        elif kind == 'composite_path_slot':
            from UI.model.composite_slot import composite_slot_edges
            descriptors = path_descriptors(entity.get('curves'))
            segments = [(kind, [named_points[name] for name in names], degree, knots, weights)
                        for kind, names, degree, knots, weights in descriptors]
            radius = number(entity['radius'])
            composite_slot_edges(segments, plane, radius)
            tool = SimpleNamespace(type='composite_path_slot', points=[], segments=segments, plane=plane, radius=radius)
        else:
            raise ValueError(f'Unsupported sketch entity: {kind}')
        if 'curve_spans' in entity:
            from UI.model.curve_spans import CURVE_TYPES, validate_curve_spans
            if kind not in CURVE_TYPES:
                raise ValueError('Edited curve ranges require an ellipse or a spline.')
            tool.curve_spans = validate_curve_spans(entity['curve_spans'])
        tool.is_construction = construction
        tool.is_centerline = kind == 'line' and not construction and bool(entity.get('centerline', False))
        tools.append(tool)
    links = tuple((name, edge) for result in linked_geometry for name, edge in result.edges)
    linked_points = tuple(point for result in linked_geometry for point in result.points)
    detached = tuple((name, edge) for result in detached_geometry for name, edge in result.edges)
    detached_points = tuple(point for result in detached_geometry for point in result.points)
    spatial_edges = tuple((name, edge) for result in (*linked_geometry, *detached_geometry)
                          if result.spatial for name, edge in result.edges)
    from UI.model.sketch_intersection_groups import has_group_section_name
    sections = frozenset(name for name, _ in spatial_edges if has_group_section_name(name))
    stale_sections = frozenset(name for result in linked_geometry if result.spatial and not result.live
                               for name, _ in result.edges if name in sections)
    off_plane = set()
    for name, edge in spatial_edges:
        bounds = plane.to_local_coords(edge).bounding_box()
        if max(abs(bounds.min.Z), abs(bounds.max.Z)) > 1e-6:
            off_plane.add(name)
    rim_witnesses = tuple((name, result.cylinder_spline_rim)
                          for result in linked_geometry if result.live and result.spatial and result.cylinder_spline_rim
                          for name, _ in result.edges if name in off_plane)
    planar_spline_boundaries = frozenset(name for result in linked_geometry
                                         if result.live and result.spatial and result.planar_spline_boundary
                                         for name,edge in result.edges
                                         if name.endswith(':curve') and edge.geom_type.name=='BEZIER'
                                         and edge.is_valid and not edge.is_closed)
    unavailable_planar_spline_boundaries = frozenset(
        name for result in linked_geometry if not result.live and result.spatial and result.planar_spline_boundary
        for name,edge in result.edges if name.endswith(':curve') and edge.geom_type.name=='BEZIER')
    closed_revolutions=frozenset(name for result in linked_geometry
                                 if result.live and result.spatial and result.closed_revolution_section
                                 for name,edge in result.edges if name in sections and edge.is_valid
                                 and edge.geom_type.name=='BSPLINE' and edge.is_closed)
    interior_references=frozenset(name for result in linked_geometry if result.interior_reference_section
                                  for name,edge in result.edges if name in sections)
    normal = np.asarray(tuple(plane.z_dir))
    corner_edges, corner_sources = (), {}
    if corners is not None:
        from UI.model.sketch_corners import rebuild_sketch_corners
        corner_edges, corner_sources = rebuild_sketch_corners(corners, plane, entities, tools, normal, number)
        if any(getattr(tools[index], 'corner_limits', {}) for index in blend_sources):
            raise ValueError('A Blend source cannot be trimmed by a sketch corner.')
        if any(entry['kind'] in ('point_sliding_spline', 'point_sliding_ellipse')
               and getattr(tools[entry['entities'][1][1]], 'corner_limits', {})
               for entry in constraints or []):
            raise ValueError('A sliding spline attachment cannot refer to a trimmed source.')
        for entry in constraints or ():
            if entry['kind'] not in ('tangent_spline_line', 'curvature_spline_line'):
                continue
            spline_ref, _, line_ref, _ = entry['entities']
            for i, entity in enumerate(entities):
                refs = entity.get('points', ())
                if entity['type'] == 'line':
                    affected = any(set(pair) == set(line_ref) for pair in zip(refs, refs[1:]))
                elif spline_ref[0] == '@nurbs':
                    affected = spline_ref[1] == i
                else:
                    affected = entity['type'] in ('spline', 'fit_spline') and refs == (
                        spline_ref[1:] if spline_ref[0] == '@fit' else spline_ref)
                if affected and getattr(tools[i], 'corner_limits', {}):
                    raise ValueError('A spline-to-line relation cannot use a corner-trimmed endpoint.')
    offset_edges = ()
    if offsets is not None:
        from UI.model.sketch_offset import rebuild_sketch_offsets
        offset_edges = rebuild_sketch_offsets(offsets, plane, entities, tools, normal, number, corner_edges)
    from UI.model.sketch_generic_trimmed_closest import is_generic_approximate_curve_name
    boundary_edges = tuple((name, edge) for name, edge in (*links, *detached, *offset_edges)
                           if name not in off_plane and name not in sections and not is_generic_approximate_curve_name(name))
    mirror_edges, mirror_points, mirror_construction = (), (), frozenset()
    if mirrors is not None:
        from UI.model.sketch_mirror import rebuild_sketch_mirrors
        reflected = rebuild_sketch_mirrors(mirrors, plane, entities, tools, normal,
                                           (*boundary_edges, *corner_edges), named_points)
        mirror_edges, mirror_points, mirror_construction = reflected.edges, reflected.points, reflected.construction
        boundary_edges += tuple((name, edge) for name, edge in mirror_edges if name not in mirror_construction)
    pattern_edges, pattern_points, pattern_construction = (), (), frozenset()
    suppressed_pattern_instances = frozenset()
    if patterns is not None:
        from UI.model.sketch_pattern import rebuild_sketch_patterns
        derived = {name: (edge, name in mirror_construction) for name, edge in
                   (*boundary_edges, *corner_edges, *mirror_edges)}
        points = {name: plane.from_local_coords((*point, 0)) for name, point in named_points.items()}
        points.update(mirror_points)
        pattern = rebuild_sketch_patterns(patterns, plane, entities, tools, normal, derived, points, number)
        pattern_edges, pattern_points, pattern_construction = pattern.edges, pattern.points, pattern.construction
        suppressed_pattern_instances = frozenset(
            f"pattern:{entry['id']}:{address}" for entry in patterns for address in entry.get('suppressed_instances', ()))
        boundary_edges += tuple((name, edge) for name, edge in pattern_edges if name not in pattern_construction)
    profiles = build_profiles(tools, normal, linked_edges=(edge for _, edge in (*boundary_edges, *corner_edges)))
    from UI.model.profile_identity import profile_keys
    keys = profile_keys(profiles, entities, tools, normal, boundary_edges, corner_edges, corner_sources)
    return ParametricSketch(plane, tuple(profiles), solved, tuple(keys), tuple(tools), tuple(axis_segments),
                            links, linked_points, detached, detached_points, tuple(entities),
                            spatial_edges, frozenset(off_plane), offset_edges, corner_edges,
                            mirror_edges, mirror_points, mirror_construction,
                            pattern_edges, pattern_points, pattern_construction,
                            suppressed_pattern_instances=suppressed_pattern_instances,
                            blend_projected_edges=blend_projections,
                            live_blend_projections=frozenset(live_blend_projections),
                            unresolved_section_curves=stale_sections, reference_section_curves=sections,
                            origin_snap_points=tuple(origin_targets), live_cylinder_spline_rims=rim_witnesses,
                            live_planar_spline_boundaries=planar_spline_boundaries,
                            unresolved_planar_spline_boundaries=unavailable_planar_spline_boundaries,
                            live_closed_revolution_sections=closed_revolutions,interior_reference_sections=interior_references)
