"""A point defined by an explicit extension of selected finite straight edges."""

from dataclasses import dataclass
import math

import build123d as cad
import numpy as np

from UI.model.geometry_references import resolve_reference


POINT_EXTENDED_LINES = 'point_extended_straight_edges'
EXTENDED_LINE_POINT_ARCHIVE = 602
MAX_EXTENSION = 1.e6


@dataclass(frozen=True)
class StraightExtension:
    start: cad.Vector
    end: cad.Vector
    travel: float

    @property
    def from_endpoint(self):
        return self.start if self.travel < 0. else self.end


@dataclass(frozen=True)
class ExtendedLineReview:
    point: cad.Vector
    edges: tuple
    finite_only: tuple = ()

    @property
    def arc_endpoint(self):
        return next((edge.endpoint for edge in self.edges if hasattr(edge, 'endpoint')), None)

    def authorize(self, flags):
        if not isinstance(flags, (list, tuple)) or len(flags) != 2 or any(type(flag) is not bool for flag in flags):
            raise ValueError('Specify independently which straight edges may be extended.')
        if any(flags[index] for index in self.finite_only):
            raise ValueError('The straight edge must remain on its selected finite length.' if self.arc_endpoint else
                             'The conic must remain on its selected finite edge.')
        if not any(edge.travel for edge in self.edges):
            raise ValueError('Both finite edges already meet. Use Point Through Two Edges.')
        if any(edge.travel and not flag for edge, flag in zip(self.edges, flags, strict=True)):
            raise ValueError('Allow the extension of every edge that stops before the intersection.')
        return self.point


def review_extended_lines(first, second):
    if any(not isinstance(edge, cad.Edge) or edge.geom_type != cad.GeomType.LINE or not edge.is_valid
           or len(edge.vertices()) != 2 for edge in (first, second)):
        raise ValueError('Select two distinct finite straight model edges.')
    if first.is_same(second):
        raise ValueError('Select two distinct finite straight model edges.')
    endpoints = tuple((edge.position_at(0.), edge.position_at(1.)) for edge in (first, second))
    coordinates = np.array([[tuple(point) for point in edge] for edge in endpoints])
    if not np.isfinite(coordinates).all():
        raise ValueError('Select two distinct finite straight model edges.')
    tolerance = max(1.e-7, 48. * math.ulp(float(np.max(np.abs(coordinates)))))
    if tolerance > 1.e-4:
        raise ValueError('The selected edges are outside the stable extension range.')
    a, b = coordinates[:, 0]
    vectors = coordinates[:, 1] - coordinates[:, 0]
    lengths = np.linalg.norm(vectors, axis=1)
    if not np.isfinite(lengths).all() or min(lengths) <= tolerance:
        raise ValueError('Select two distinct finite straight model edges.')
    u, v = vectors / lengths[:, None]
    normal = np.cross(u, v)
    sine_squared = float(normal @ normal)
    if sine_squared <= 1.e-10:
        raise ValueError('Not enough angle between the selected straight edges to extend them reliably.')
    offset = b - a
    if abs(float(offset @ normal)) > tolerance * math.sqrt(sine_squared):
        raise ValueError('The edges are skew and do not meet.')
    stations = (float(np.cross(offset, v) @ normal / sine_squared),
                float(np.cross(offset, u) @ normal / sine_squared))
    # One physical runout per reviewed finite edge. Zero means the true
    # intersection lies within its authored length, including endpoints.
    travels = tuple(station if station < -tolerance else station - length if station > length + tolerance else 0.
                    for station, length in zip(stations, lengths, strict=True))
    if not np.isfinite(stations).all() or max(map(abs, travels)) > MAX_EXTENSION:
        raise ValueError('The required edge extension is outside the supported range.')
    # Compare in the local frame before adding large world coordinates.
    first_local, second_local = u * stations[0], offset + v * stations[1]
    if np.linalg.norm(first_local - second_local) > tolerance:
        raise ValueError('Could not verify the extended intersection on both straight supports.')
    point = cad.Vector(tuple(a + (first_local + second_local) * .5))
    witness = cad.Vertex(point)
    for travel, edge in zip(travels, (first, second), strict=True):
        if not travel and edge.distance_to(witness) > tolerance:
            raise ValueError('The unextended edge does not contain the verified intersection.')
    return ExtendedLineReview(point, tuple(StraightExtension(*ends, travel)
                                          for ends, travel in zip(endpoints, travels, strict=True)))


def pinned_extension_edges(references, results, names):
    if (not isinstance(references, (list, tuple)) or len(references) != 2
            or any(not isinstance(ref, dict) or ref.get('kind') != 'edge' or ref.get('version') != 3
                   or ref.get('body_frame') is not True or ref.get('track_survivors') is not False
                   for ref in references)):
        raise ValueError('Extended intersections require two pinned finite edge references.')
    edges = []
    for ref in references:
        source = ref.get('feature_id')
        shape = results.get(source)
        if shape is None or not hasattr(shape, 'edges'):
            raise ValueError('A selected edge is unavailable.')
        index = resolve_reference(ref, shape, source, body_names=names.get(source))
        edges.append(shape.edges()[index])
    return tuple(edges)


def build_extended_line_point(kind, params, results, names):
    if kind != 'datum_point' or set(params) != {'method', 'references', 'extend_edges'}:
        raise ValueError('Invalid extended-edge point recipe.')
    edges = pinned_extension_edges(params['references'], results, names)
    return review_extended_lines(*edges).authorize(params['extend_edges'])
