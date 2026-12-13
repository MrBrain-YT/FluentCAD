"""Finite line/circle profile boundaries anchored to authored intersections."""
import json

import build123d as cad

from UI.model.curve_spans import curve_fraction_at_point, curve_interval
from UI.model.sketch_corner_intersection import support_intersection


def _is_native_boundary(name, edge):
    try:
        key = json.loads(name)
    except (TypeError, ValueError):
        return False
    if not isinstance(key, list) or not key:
        return False
    return ((key[0] == 'line' and edge.geom_type == cad.GeomType.LINE)
            or (key[0] in ('arc', 'circle') and edge.geom_type == cad.GeomType.CIRCLE))


def _line_fraction(edge, point, tolerance):
    a, b = edge.position_at(0), edge.position_at(1)
    axis = b - a
    distance = axis.length
    if distance <= tolerance:
        return None
    t = (point - a).dot(axis) / axis.dot(axis)
    slack = tolerance / distance
    if -slack <= t <= 1. + slack and (a + axis * t - point).length <= tolerance:
        return min(1., max(0., t))
    return None


def _fraction(edge, point, tolerance):
    if edge.geom_type == cad.GeomType.LINE:
        return _line_fraction(edge, point, tolerance)
    if edge.distance_to(point) > tolerance:
        return None
    return curve_fraction_at_point(edge, point)


def _valid_name(name):
    return isinstance(name, str) and 1 <= len(name) <= 4096


def _native_source(edges, name):
    if not _valid_name(name) or name not in edges or not _is_native_boundary(name, edges[name]):
        raise ValueError('A profile subspan source is missing or is no longer an authored straight or circular segment.')
    return edges[name]


def _crossings(plane, source, other, tolerance):
    if source.geom_type == other.geom_type == cad.GeomType.LINE:
        try:
            point = support_intersection(plane, [source, other], tolerance)
        except ValueError:
            return []
        return [point] if all(_line_fraction(edge, point, tolerance) is not None
                              for edge in (source, other)) else []
    # Order curved intersections along the *straight* support. On a closed
    # circle the native angular seam can move past a hit during a normal edit.
    line, circle = (source, other) if source.geom_type == cad.GeomType.LINE else (other, source)
    if line.geom_type != cad.GeomType.LINE or circle.geom_type != cad.GeomType.CIRCLE:
        return []
    hits = []
    for result in line.intersect(circle) or ():
        if not isinstance(result, cad.Vertex):
            return []
        point = result.center()
        t = _line_fraction(line, point, tolerance)
        v = _fraction(circle, point, tolerance)
        if t is None or v is None:
            continue
        if abs(line.tangent_at(t).dot(circle.tangent_at(v))) >= 1. - 1e-8:
            return []  # a tangent may appear or disappear; no persistent branch can be chosen
        if not any((old - point).length <= tolerance for _, old in hits):
            hits.append((t, point))
    return [point for _, point in sorted(hits, key=lambda hit: hit[0])]


def _part_domain(part, source, tolerance):
    if part.geom_type != source.geom_type:
        return None
    if part.geom_type == cad.GeomType.CIRCLE and (
            abs(part.radius - source.radius) > tolerance or (part.arc_center - source.arc_center).length > tolerance):
        return None
    positions = [part.position_at(t) for t in (0., .5, 1.)]
    values = [_fraction(source, point, tolerance) for point in positions]
    if any(value is None for value in values):
        return None
    a, midpoint, b = values
    start, stop = sorted((a, b))
    if source.is_closed:
        if not start < midpoint < stop:
            start, stop = stop, start + 1.
    span = (stop - start) * source.length
    if span <= tolerance or abs(span - part.length) > 2 * tolerance:
        return None
    return start, stop


class ProfileSpanBinder:
    def __init__(self, plane, edges, tolerance):
        self.plane = plane
        self.tolerance = tolerance
        self.edges = {name: edge for name, edge in edges.items() if _is_native_boundary(name, edge)}
        self.spans = {}
        self.parts = {}

    def coalesce_seam(self, boundary):
        # OCCT may split a closed circle's face edge at its artificial 2π seam.
        # This is not a sketch intersection. Recover one native interval before
        # naming the subspan so moving the cut past that seam does not rename it.
        parts = list(boundary)
        for source in self.edges.values():
            if source.geom_type != cad.GeomType.CIRCLE or not source.is_closed:
                continue
            seam = source.position_at(0.)
            before, after = [], []
            for index, part in enumerate(parts):
                if part.is_closed:
                    continue
                domain = _part_domain(part, source, self.tolerance)
                if domain is None:
                    continue
                start, end = domain
                if (1. - end) * source.length <= self.tolerance and end <= 1.:
                    before.append((index, start))
                elif start * source.length <= self.tolerance:
                    after.append((index, end))
            if len(before) != 1 or len(after) != 1:
                continue
            (i, start), (j, end) = before[0], after[0]
            incident = [k for k, part in enumerate(parts)
                        if any((part.position_at(t) - seam).length <= self.tolerance for t in (0., 1.))]
            if set(incident) != {i, j} or (start - end) * source.length <= self.tolerance:
                continue
            joined = curve_interval(source, start, end + 1.)
            if abs(joined.length - parts[i].length - parts[j].length) > 2 * self.tolerance:
                raise ValueError('Could not retain the exact circular profile across its seam.')
            parts[min(i, j)] = joined
            del parts[max(i, j)]
        return parts

    def add(self, part):
        if part.geom_type not in (cad.GeomType.LINE, cad.GeomType.CIRCLE) or len(self.spans) >= 128:
            raise ValueError('Only finite straight or circular split profile edges can reconnect to authored sources.')
        matches = [(name, source, domain) for name, source in self.edges.items()
                   if (domain := _part_domain(part, source, self.tolerance)) is not None]
        if len(matches) != 1:
            raise ValueError('A split profile edge has a missing or ambiguous authored support.')
        name, source, (start, end) = matches[0]
        bounds = [self._anchor(name, source, station) for station in (start, end)]
        signature = json.dumps([name, bounds], sort_keys=True, separators=(',', ':'))
        if signature in self.spans:
            raise ValueError('Two profile boundaries reuse the same finite source interval.')
        key = '@profile:' + signature
        self.spans[signature] = {'key': key, 'source': name, 'bounds': bounds}
        self.parts[key] = curve_interval(source, start, end)
        return key, self.parts[key]

    def _anchor(self, name, edge, station):
        if edge.is_closed:
            station %= 1.
        else:
            if station * edge.length <= self.tolerance:
                return {'end': 0}
            if (1. - station) * edge.length <= self.tolerance:
                return {'end': 1}
        point = edge.position_at(station)
        crossings = []
        for other_name, other in self.edges.items():
            if other_name == name or _fraction(other, point, self.tolerance) is None:
                continue
            hits = _crossings(self.plane, edge, other, self.tolerance)
            for index, meet in enumerate(hits):
                if (meet - point).length <= self.tolerance:
                    if edge.geom_type == other.geom_type == cad.GeomType.LINE:
                        crossings.append({'cross': other_name})
                    else:
                        crossings.append({'cross': other_name, 'index': index, 'count': len(hits)})
        if len(crossings) != 1:
            raise ValueError('A split profile endpoint needs one unambiguous finite intersection.')
        return crossings[0]


def _resolve_anchor(plane, edges, edge, name, anchor, tolerance):
    if not isinstance(anchor, dict):
        raise ValueError('Invalid split profile offset anchor.')
    fields = set(anchor)
    if fields == {'end'} and not edge.is_closed and type(anchor['end']) is int and anchor['end'] in (0, 1):
        return float(anchor['end'])
    if fields not in ({'cross'}, {'cross', 'index', 'count'}) or anchor['cross'] == name:
        raise ValueError('Invalid split profile offset anchor.')
    other = _native_source(edges, anchor['cross'])
    hits = _crossings(plane, edge, other, tolerance)
    index, count = anchor.get('index', 0), anchor.get('count', 1)
    line_pair = edge.geom_type == other.geom_type == cad.GeomType.LINE
    if (line_pair != (fields == {'cross'})
            or type(index) is not int or type(count) is not int or not 0 <= index < count <= 2):
        raise ValueError('Invalid split profile intersection branch.')
    if len(hits) != count:
        raise ValueError('A split profile intersection left its finite source or changed branch count.')
    return _fraction(edge, hits[index], tolerance)


def rebuild_offset_spans(plane, edges, spans, tolerance):
    if not isinstance(spans, list) or not 1 <= len(spans) <= 128:
        raise ValueError('Invalid split profile offset source intervals.')
    parts = {}
    seen = set()
    for entry in spans:
        if not isinstance(entry, dict) or set(entry) != {'key', 'source', 'bounds'}:
            raise ValueError('Invalid split profile offset source interval.')
        name, key, bounds = entry['source'], entry['key'], entry['bounds']
        edge = _native_source(edges, name)
        if (not isinstance(key, str) or not key.startswith('@profile:') or len(key) > 16000
                or key in parts or key in edges or not isinstance(bounds, list) or len(bounds) != 2):
            raise ValueError('Invalid or duplicate split profile interval key.')
        signature = json.dumps([name, bounds], sort_keys=True, separators=(',', ':'))
        if key != '@profile:' + signature or signature in seen:
            raise ValueError('A split profile offset interval key no longer matches its anchors.')
        seen.add(signature)
        low, high = (_resolve_anchor(plane, edges, edge, name, anchor, tolerance) for anchor in bounds)
        if low is None or high is None or abs(high - low) * edge.length <= tolerance:
            raise ValueError('The split profile interval collapsed.')
        if edge.is_closed and high < low:
            high += 1.
        if (high - low) * edge.length <= tolerance:
            raise ValueError('The split profile anchors changed order.')
        parts[key] = curve_interval(edge, low, high)
    return parts
