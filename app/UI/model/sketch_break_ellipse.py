"""Finite elliptical Break: cut the native conic before converting exact pieces."""
from dataclasses import replace
from uuid import uuid4

import build123d as cad
import numpy as np
from OCP.GCPnts import GCPnts_AbscissaPoint
from OCP.Geom import Geom_TrimmedCurve
from OCP.GeomConvert import GeomConvert

from UI.model.curve_spans import curve_fraction_at_point, curve_interval, native_curve
from UI.model.nurbs import nurbs_data
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_break_spline import _named_piece
from UI.model.sketch_projection_curves import sketch_curve_name


def supports_ellipse_break(sketch, index, segment):
    if type(index) is not int or not 0 <= index < len(sketch.entities) or type(segment) is not int or segment != 0:
        return False
    entity = sketch.entities[index]
    return (entity['type'] == 'ellipse' and entity.get('is_closed') is False
            and not entity.get('curve_spans') and not getattr(sketch.tools[index], 'corner_limits', {}))


def _ellipse_edge(sketch, index):
    edges = indexed_sketch_edges(sketch.tools[index], tuple(sketch.plane.z_dir))
    if len(edges) != 1 or edges[0][1].geom_type != cad.GeomType.ELLIPSE or edges[0][1].is_closed:
        raise ValueError('Break requires one native open elliptical arc.')
    return edges[0][1]


def ellipse_break_parameter(sketch, index, segment, point, edge=None):
    if not supports_ellipse_break(sketch, index, segment):
        raise ValueError('Break requires an untrimmed open elliptical arc.')
    edge = _ellipse_edge(sketch, index) if edge is None else edge
    if edge.geom_type != cad.GeomType.ELLIPSE or edge.is_closed:
        raise ValueError('Break requires one native open elliptical arc.')
    station = curve_fraction_at_point(edge, sketch.plane.from_local_coords((*point, 0.)),
                                      require_unique=True)
    if not 1e-8 < station < 1. - 1e-8:
        raise ValueError('Click between the endpoints to split the elliptical arc.')
    curve, first, last = native_curve(edge)
    t = station if edge.is_forward else 1. - station
    local = sketch.plane.to_local_coords(tuple(curve.Value(first + t * (last - first)).Coord()))
    return station, np.asarray([local.X, local.Y])


def _finite_controls(sketch, piece):
    # Convert the already bounded interval. A NURBS parameter does not advance
    # at constant angular speed, so converting the uncut ellipse would put the
    # joint at the wrong position for a given original parameter.
    local = sketch.plane.to_local_coords(piece)
    source, first, last = native_curve(local)
    curve = GeomConvert.CurveToBSplineCurve_s(Geom_TrimmedCurve(source, first, last))
    if not local.is_forward:
        curve.Reverse()
    if curve.IsPeriodic() or curve.IsClosed() or not curve.IsRational():
        raise ValueError('Break could not keep the finite elliptical arc as an exact rational spline.')
    poles = np.array([curve.Pole(i).Coord() for i in range(1, curve.NbPoles() + 1)])
    weights = [curve.Weight(i) for i in range(1, curve.NbPoles() + 1)]
    knots = np.array([curve.Knot(i) for i in range(1, curve.NbKnots() + 1) for _ in range(curve.Multiplicity(i))])
    if not np.all(np.abs(poles[:, 2]) <= 1e-7) or not np.isfinite(knots).all() or not knots[-1] > knots[0]:
        raise ValueError('Break could not keep the finite elliptical arc in the sketch plane.')
    return nurbs_data(poles[:, :2], curve.Degree(), (knots - knots[0]) / (knots[-1] - knots[0]), weights)


def break_ellipse_at_points(graph, sketch_id, index, targets):
    from UI.model.sketch_break import _finalize_break, _uses

    before = graph.results[sketch_id]
    if not 1 <= len(targets) <= 2 or not supports_ellipse_break(before, index, 0):
        raise ValueError('Choose an open elliptical arc and one or two split points.')
    edge = _ellipse_edge(before, index)
    stations = sorted((ellipse_break_parameter(before, index, token, hit, edge) for token, hit in targets),
                      key=lambda pair: pair[0])
    cuts = [0., *(s for s, _ in stations), 1.]
    if any(b - a <= 1e-8 for a, b in zip(cuts, cuts[1:])):
        raise ValueError('Choose distinct elliptical split points.')
    features = list(graph.features)
    step = next(i for i, feature in enumerate(features) if feature.id == sketch_id)
    feature = features[step]
    params = feature.parameters
    entities, points = params['entities'], params['points']
    entity = entities[index]
    center = entity.get('center')
    if (not isinstance(center, str) or any(isinstance(v, str) for v in points[center])
            or any(isinstance(entity.get(k), str) for k in ('radius_x', 'radius_y', 'rotation', 'start_angle', 'end_angle'))):
        raise ValueError('Break cannot replace an elliptical arc driven by an expression.')
    mentions = [center, ['@curve', index], *(f'@ellipse:{axis}:{index}' for axis in ('x', 'y')),
                sketch_curve_name(entity, 0)]
    if (any(_uses(c, mentions) for c in params.get('constraints', ()))
            or any(_uses(item, mentions) or item.get('curve') == index or index in item.get('curves', ())
                   for i, item in enumerate(entities) if i != index)
            or any(_uses(params.get(k, ()), mentions) for k in ('offsets', 'corners', 'mirrors', 'patterns'))):
        raise ValueError('Break cannot sever a constraint or derived elliptical-arc reference.')
    parts = [curve_interval(edge, a, b) for a, b in zip(cuts, cuts[1:])]
    if any(part.length <= 1e-6 for part in parts):
        raise ValueError('Break must leave nonzero elliptical-arc pieces.')
    controls = [_finite_controls(before, part) for part in parts]
    for i, (_, target) in enumerate(stations):
        if (np.linalg.norm(controls[i][0][-1] - target) > 1e-7
                or np.linalg.norm(controls[i + 1][0][0] - target) > 1e-7):
            raise ValueError('Exact rational pieces do not share the selected elliptical split point.')
    endpoints = [f'break:{uuid4().hex}' for _ in cuts]
    positions = [controls[0][0][0], *(target for _, target in stations), controls[-1][0][-1]]
    points.update((name, position.tolist()) for name, position in zip(endpoints, positions))
    slots = [index, *range(len(entities), len(entities) + len(parts) - 1)]
    for slot, data, a, b in zip(slots, controls, endpoints, endpoints[1:]):
        item = _named_piece(points, entity, data, a, b)
        if slot == index:
            entities[index] = item
        else:
            entities.append(item)
    features[step] = replace(feature, parameters=params)

    def verify(after):
        for slot, original in zip(slots, parts):
            ((_, part),) = indexed_sketch_edges(after.tools[slot], tuple(after.plane.z_dir))
            length = GCPnts_AbscissaPoint.Length_s
            if abs(length(part.geom_adaptor(), 1e-10) - length(original.geom_adaptor(), 1e-10)) > 1e-7:
                raise ValueError('Break could not preserve the elliptical arc length.')
            for t in (0., .125, .375, .625, .875, 1.):
                if part.distance_to(cad.Vertex(*original.position_at(t))) > 1e-7:
                    raise ValueError('Break could not preserve the finite elliptical curve.')

    candidate, _ = _finalize_break(graph, sketch_id, features, step, before, endpoints[1], positions[1], verify=verify)
    return candidate, tuple(endpoints[1:-1])
