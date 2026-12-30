"""Translate FluentCAD edge fillets to the desktop Fillet writer's plan.

Use step.update(plan_step(graph, feature, step, length)) for a DesignStep.
The result includes flat 'edges' and 'references' in the same order, suitable
for matching the input solid and calling f3d_round.append_fillet. The two
vertices of a variable fillet run in the ASM edge direction. If that is
opposite the author's direction, radii and positions are reversed together.

A single set has 'radius' and optionally 'end_radius' and 'radius_points'.
Each point is {'position': fraction, 'radius': [mm, expression]} with an
optional dimensionless 'expression' for the position. All lengths use the
same [mm, expression] convention. For multiple sets, 'sets' holds these
fields per set plus 'count' consecutive edges, and step['radius'] remains
the first starting radius. sets_for(step) also accepts B80 constant plans.

An open elliptic arc, Bezier or B-spline carries edge['spline'] with exact
clamped NURBS data. In f3d_topology.fillet_edges these operands need only
the same two incident faces and endpoint fans as a line. Keep the spline
unchanged when resolving the reference. The ASM carrier remains native.
"""

from math import dist, isclose, tau

from build123d import GeomType, Vector
from OCP.BRep import BRep_Tool
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
from OCP.Geom import Geom_TrimmedCurve
from OCP.GeomConvert import GeomConvert
from OCP.TopExp import TopExp

from UI.model.curve_spans import native_curve
from UI.model.expressions import expression_dependencies
from UI.model.fillet_radius_law import (ARC_RADIUS_LAW, NATIVE_RADIUS_LAW, circular_endpoints,
                                        native_radius_endpoints, single_edge_contour,
                                        straight_fillet_endpoints, validated_radius_points)
from UI.model.geometry_references import resolve_reference


def sets_for(step):
    """Return one or more complete set specifications in edge order."""
    if 'sets' not in step:
        return [dict(step, count=len(step['edges']))]
    sets = step['sets']
    if (not sets or any(type(s['count']) is not int or s['count'] < 1 for s in sets)
            or sum(s['count'] for s in sets) != len(step['edges'])
            or step['radius'] != sets[0]['radius']
            or 'end_radius' in step or 'radius_points' in step):
        raise ValueError('Inconsistent fillet sets.')
    return sets


def _dimension(value, length):
    size = length(value)
    if isinstance(value, str) and not size[1] and expression_dependencies(value):
        raise ValueError('Cannot preserve a driving fillet expression.')
    return size


def _stations(group, length):
    stations = []
    for point in group.get('radius_points', ()):
        if set(point) != {'position_percent', 'radius'}:
            raise ValueError('Invalid fillet radius station.')
        percent = point['position_percent']
        value, expr = _dimension(percent, length)
        station = dict(position=value / 100, radius=_dimension(point['radius'], length))
        if isinstance(percent, str) and expression_dependencies(percent):
            # Named document parameters are lengths in the desktop design.
            station['expression'] = f'({expr} / 100 mm)'
        stations.append(station)
    validated_radius_points([(p['position'] * 100, p['radius'][0]) for p in stations])
    return sorted(stations, key=lambda p: p['position'])


def _reverse_law(spec):
    spec['radius'], spec['end_radius'] = spec['end_radius'], spec['radius']
    spec['radius_points'].reverse()
    for point in spec['radius_points']:
        point['position'] = 1. - point['position']
        if 'expression' in point:
            point['expression'] = f"(1 - {point['expression']})"


def _spline(edge):
    """Exact trimmed homogeneous curve, with the original OCC parameter sense."""
    curve, first, last = native_curve(edge)
    if edge.geom_type == GeomType.BSPLINE:
        spline = curve.Copy()
        spline.Segment(first, last)
    else:
        # A trimmed ellipse has an exact rational representation. The law
        # stays in normalized arc length, independent of the spline knots.
        spline = GeomConvert.CurveToBSplineCurve_s(Geom_TrimmedCurve(curve, first, last))
    knots = [spline.Knot(i) for i in range(1, spline.NbKnots()+1) for _ in range(spline.Multiplicity(i))]
    indices = range(1, spline.NbPoles()+1)
    weights = [spline.Weight(i) for i in indices] if spline.IsRational() else []
    return dict(degree=spline.Degree(), knots=knots, weights=weights,
                poles=[list(spline.Pole(i).Coord()) for i in indices])


def _edge(source, edge, variable, points, arc, mode):
    circular = edge.geom_type == GeomType.CIRCLE
    if circular and isclose(edge.length, tau * edge.radius, rel_tol=1.e-8):
        if variable:
            raise ValueError('A variable fillet needs an open edge with distinct ends.')
        return dict(circle=list(edge.arc_center), radius=edge.radius, length=edge.length,
                    normal=list(edge.normal())), False
    if edge.geom_type != GeomType.LINE and not circular and not mode:
        raise ValueError('No native F3D fillet witness for this edge type.')
    ends = [tuple(vertex) for vertex in edge.vertices()]
    if len(ends) != 2:
        raise ValueError('Missing fillet edge endpoints.')
    reverse = False
    if variable:
        builder = BRepFilletAPI_MakeFillet(source.wrapped)
        contour = single_edge_contour(builder, edge)
        if mode:
            ends = list(native_radius_endpoints(source, edge, mode))
        elif points or arc:
            # add_point_radius_law assigns the stations against this frame,
            # including on a reversed edge or a moved circular arc.
            ends = list(circular_endpoints(source, edge) if arc else straight_fillet_endpoints(edge))
        else:
            # Legacy builder.Add(r1, r2, edge) uses the contour's own start.
            first = BRep_Tool.Pnt_s(builder.FirstVertex(contour)).Coord()
            if dist(first, ends[0]) > dist(first, ends[1]):
                ends.reverse()
        # The F3D law has no flip flag. f3d_kernel._edge_rows writes the
        # underlying edge start independently of the OCCT coedge orientation.
        native = BRep_Tool.Pnt_s(TopExp.FirstVertex_s(edge.wrapped)).Coord()
        reverse = dist(native, ends[0]) > dist(native, ends[1])
        if reverse:
            ends.reverse()
    result = dict(vertices=list(map(list, ends)), length=edge.length)
    if mode:
        result['spline'] = _spline(edge)
    elif circular:
        start, end = map(Vector, ends)
        middle = edge.position_at(.5)
        axis = (middle - start).cross(end - middle).normalized()
        result.update(arc_center=list(edge.arc_center), radius=edge.radius, normal=list(axis))
    return result, reverse


def plan_step(graph, feature, step, length) -> dict:
    """Resolve the same edge references and stations used by the evaluated graph."""
    args = feature.parameters
    if (feature.kind != 'fillet' or feature.input_id != step['source']
            or args.get('corner_type', 'default') != 'default'):
        raise ValueError('Expected a regular fillet on the current solid.')
    grouped = 'edge_groups' in args
    if grouped and set(args) - {'edge_groups', 'corner_type'}:
        raise ValueError('Unsupported options on grouped fillet.')
    groups = args['edge_groups'] if grouped else [args]
    source = graph.results[feature.input_id]
    edges = source.edges()
    seen, sets, references, operands = set(), [], [], []
    for group in groups:
        allowed = {'edges', 'radius', 'end_radius', 'reviewed_edges'}
        allowed.update({'radius_points', ARC_RADIUS_LAW, NATIVE_RADIUS_LAW} if grouped else {'corner_type'})
        if set(group) - allowed or not group.get('edges') or 'radius' not in group:
            raise ValueError(f'Unsupported fillet selection set: {feature.name}')
        spec = dict(count=len(group['edges']), radius=_dimension(group['radius'], length))
        variable = group.get('end_radius') is not None
        points = _stations(group, length)
        arc = group.get(ARC_RADIUS_LAW, False)
        mode = group.get(NATIVE_RADIUS_LAW)
        if (points or arc or mode) and (not variable or spec['count'] != 1 or arc and mode):
            raise ValueError('Radius stations require one open edge and an end radius.')
        if variable:
            spec.update(end_radius=_dimension(group['end_radius'], length), radius_points=points)
        directions = set()
        for reference in group['edges']:
            index = resolve_reference(reference, source, feature.input_id,
                                      body_names=graph.body_names.get(feature.input_id))
            if index in seen:
                raise ValueError('Repeated edge in fillet selection.')
            seen.add(index)
            references.append(reference)
            operand, reverse = _edge(source, edges[index], variable, points, arc, mode)
            operands.append(operand)
            directions.add(reverse)
        if len(directions) != 1:
            raise ValueError('The selected edges require opposite fillet law directions.')
        if True in directions:
            _reverse_law(spec)
        sets.append(spec)
    if not sets:
        raise ValueError('Empty fillet selection.')
    result = dict(edges=operands, references=references, radius=sets[0]['radius'])
    if len(sets) > 1:
        result['sets'] = sets
    elif 'end_radius' in sets[0]:
        result.update(end_radius=sets[0]['end_radius'], radius_points=sets[0]['radius_points'])
    return result
