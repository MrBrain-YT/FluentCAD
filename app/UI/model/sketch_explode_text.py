"""Bake exact font outlines into editable sketch entities in one transaction."""
import math
from types import SimpleNamespace
from uuid import uuid4

import build123d as cad
import numpy as np
from OCP.Geom import Geom_TrimmedCurve
from OCP.GeomConvert import GeomConvert

from UI.model.curve_spans import curve_interval, native_curve
from UI.model.feature_graph import FeatureGraph
from UI.model.nurbs import nurbs_data
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_association_edit import dependent_profile_selections
from UI.model.sketch_break import _profile_selector_rewrite, _verified_area
from UI.model.sketch_projection_curves import sketch_curve_name


_TOL = 1.e-6
_MAX_PROFILES = 350
_CURVED = {cad.GeomType.BEZIER, cad.GeomType.BSPLINE, cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE}


def _contains(value, strings, curve_index=None):
    if isinstance(value, str):
        return value in strings
    if isinstance(value, dict):
        return any(_contains(item, strings, curve_index) for item in value.values())
    if isinstance(value, list):
        if (curve_index is not None and len(value) == 2 and isinstance(value[0], str)
                and value[0].startswith('@') and type(value[1]) is int and value[1] == curve_index):
            return True
        return any(_contains(item, strings, curve_index) for item in value)
    return False


def _uses_text_path(entity, index):
    if type(entity.get('curve')) is int and entity['curve'] == index:
        return True
    for value in entity.get('curves', ()):
        if (type(value) is int and value == index or isinstance(value, list) and value
                and type(value[0]) is int and value[0] == index):
            return True
    return False


def _require_independent_outline(features, position, sketch_id, params, index, sources):
    for i, entity in enumerate(params['entities']):
        if i != index and _uses_text_path(entity, index):
            raise ValueError('Another sketch object still uses this text as a path.')
    for field in ('constraints', 'corners', 'offsets', 'mirrors', 'patterns'):
        if _contains(params.get(field), sources, index):
            raise ValueError('Another sketch relation still uses one of these text outlines.')
    # The source type of an explicitly projected edge is part of its verified
    # identity. Keep it unchanged rather than using a nearby replacement.
    exposed = sources | {f'derived:{source}' for source in sources}
    for dependent in features[position + 1:]:
        for link in dependent.parameters.get('links', ()):
            if (isinstance(link, dict) and link.get('source_id') == sketch_id
                    and link.get('kind') == 'sketch_curve' and link.get('curve') in exposed):
                raise ValueError(f'Break the projected text reference in “{dependent.name}” before exploding.')


class OutlineWriter:
    def __init__(self, points, construction):
        self.points = points
        self.construction = construction
        self.prefix = f'Outline.{uuid4().hex[:12]}'
        self.count = 0
        self.endpoints = {}

    def add_point(self, xy):
        if len(xy) != 2 or not all(math.isfinite(value) for value in xy):
            raise ValueError('The text outline contains an invalid control point.')
        self.count += 1
        identifier = f'{self.prefix}.{self.count}'
        self.points[identifier] = [float(value) for value in xy]
        return identifier

    def endpoint(self, xy):
        key = tuple(round(value, 9) for value in xy)
        if key not in self.endpoints:
            self.endpoints[key] = self.add_point(xy)
        return self.endpoints[key]

    def edge(self, edge):
        first, last = (tuple(edge.position_at(t))[:2] for t in (0., 1.))
        if edge.length <= _TOL or edge.is_closed:
            raise ValueError('This text outline has a degenerate or unsupported closed edge.')
        a, b = self.endpoint(first), self.endpoint(last)
        if a == b:
            raise ValueError('This text outline is too small to explode exactly.')
        data = {'construction': self.construction}
        if edge.geom_type == cad.GeomType.LINE:
            return dict(data, type='line', points=[a, b])
        if edge.geom_type not in _CURVED:
            raise ValueError('This font contains an unsupported curve type.')
        curve, start, end = native_curve(edge)
        spline = GeomConvert.CurveToBSplineCurve_s(Geom_TrimmedCurve(curve, start, end))
        if not edge.is_forward:
            spline.Reverse()
        if spline.IsPeriodic():
            raise ValueError('This font contains a periodic edge that cannot be preserved.')
        poles = [spline.Pole(i).Coord()[:2] for i in range(1, spline.NbPoles() + 1)]
        weights = [spline.Weight(i) for i in range(1, spline.NbPoles() + 1)]
        knots = [spline.Knot(i) for i in range(1, spline.NbKnots() + 1) for _ in range(spline.Multiplicity(i))]
        if not 3 <= len(poles) <= 100:
            raise ValueError('This glyph curve has too many or too few editable controls.')
        if max(math.dist(first, poles[0]), math.dist(last, poles[-1])) > _TOL:
            raise ValueError('Could not retain the exact glyph edge direction.')
        degree = spline.Degree()
        _, _, knots, weights = nurbs_data(poles, degree, knots, weights)
        names = [a, *(self.add_point(point) for point in poles[1:-1]), b]
        return dict(data, type='nurbs', points=names, degree=degree,
                    knots=((knots - knots[0]) / (knots[-1] - knots[0])).tolist(), weights=weights.tolist())


def _exact_outline_edge(before, after):
    if abs(before.length - after.length) > _TOL:
        return False
    return all((before.position_at(t) - after.position_at(t)).length <= _TOL
               for t in (0., .08, .17, .24, .38, .56, .71, .89, 1.))


def _exact_face_mapping(old, new):
    if len(old) != len(new) or len(old) > _MAX_PROFILES:
        raise ValueError('Exploding the text would change the sketch profiles or exceed the review limit.')
    bounds = [face.bounding_box() for face in new]
    areas = [_verified_area(face) for face in new]
    mapping = {}
    seen = set()
    for i, face in enumerate(old):
        box, area = face.bounding_box(), _verified_area(face)
        tolerance = max(1.e-8, area * 1.e-8)
        matching = []
        for j, (other, candidate) in enumerate(zip(bounds, new)):
            if (abs(areas[j] - area) > tolerance
                    or max((other.min - box.min).length, (other.max - box.max).length) > _TOL):
                continue
            overlap = face.intersect(candidate)
            faces = overlap if isinstance(overlap, list) else overlap.faces() if overlap else ()
            if abs(sum(_verified_area(piece) for piece in faces) - area) <= tolerance:
                matching.append(j)
        if len(matching) != 1 or matching[0] in seen:
            raise ValueError('Explode Text cannot keep an exact one-to-one mapping for the existing sketch profiles.')
        mapping[i] = matching[0]
        seen.add(matching[0])
    return mapping


def explode_sketch_text(graph, sketch_id, index):
    """Return a checked candidate and the native entity indices replacing text."""
    features = graph.features
    step = next((i for i, feature in enumerate(features) if feature.id == sketch_id), None)
    if step is None or features[step].kind != 'planar_sketch' or sketch_id not in graph.results:
        raise ValueError('Select editable text in a planar sketch.')
    feature = features[step]
    params = feature.parameters
    entities = params['entities']
    if type(index) is not int or not 0 <= index < len(entities) or entities[index].get('type') != 'text':
        raise ValueError('Select the editable text object to explode.')
    before = graph.results[sketch_id]
    normal = tuple(before.plane.z_dir)
    text = entities[index]
    outlines = indexed_sketch_edges(before.tools[index], normal)
    if not outlines:
        raise ValueError('This text has no sketch outlines to explode.')
    names = {sketch_curve_name(text, token) for token, _ in outlines}
    _require_independent_outline(features, step, sketch_id, params, index, names)
    edges = [part for _, edge in outlines for part in
             ((curve_interval(edge, 0., .5), curve_interval(edge, .5, 1.)) if edge.is_closed else (edge,))]
    if len(entities) + len(edges) - 1 > 1000:
        raise ValueError('Explode Text would exceed the 1,000-curve limit for a sketch.')
    points = params.setdefault('points', {})
    writer = OutlineWriter(points, bool(text.get('construction', False)))
    new = [writer.edge(before.plane.to_local_coords(edge)) for edge in edges]
    indices = [index, *range(len(entities), len(entities) + len(new) - 1)]
    entities[index] = new[0]
    entities.extend(new[1:])
    center = text.get('center')
    removed = (isinstance(center, str) and center.startswith('Text.') and center in points
               and not _contains(entities, {center}) and not _contains(params.get('constraints', ()), {center}))
    if removed:
        points.pop(center)
    local = FeatureGraph(features[:step + 1], graph.parameters, previous=graph)
    after = local.results[sketch_id]
    for i, original in zip(indices, edges):
        generated = indexed_sketch_edges(after.tools[i], normal)
        if len(generated) != 1 or not _exact_outline_edge(original, generated[0][1]):
            raise ValueError('An exploded glyph could not retain its exact native curve.')
    if before.constraint_status is not None:
        solved = after.constraint_status
        if any(name not in solved.points or np.linalg.norm(point - solved.points[name]) > _TOL
               for name, point in before.constraint_status.points.items() if not (removed and name == center)):
            raise ValueError('Exploding the text would move existing sketch geometry.')
    mapping = _exact_face_mapping(before.profiles, after.profiles)
    for _, selector in dependent_profile_selections(SimpleNamespace(features=features), sketch_id):
        _profile_selector_rewrite(before, after, selector, mapping)
    candidate = FeatureGraph(features, graph.parameters, previous=graph)
    if (candidate.blocked.keys() - graph.blocked.keys()
            or any(issues.keys() - graph.link_issues.get(name, {}).keys()
                   for name, issues in candidate.link_issues.items())):
        raise ValueError('Exploding the text would break a dependent feature or projected link.')
    return candidate, tuple(indices)
