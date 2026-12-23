"""Native conic nearest path on polygonal material with circular apertures."""
import math

import build123d as cad
import numpy as np

from UI.model.sketch_eccentric_planar_region import EccentricDisk
from UI.model.sketch_conic_polygon_closest import ProjectedConic
from UI.model.sketch_conic_region_closest import ConicChart
from UI.model.sketch_intersection_groups import END_TOLERANCE, SectionGroup, _check_interior_contacts, _track_nodes
from UI.model.sketch_spline_pierced_region import PiercedPolygon, PiercedSpan
from UI.model.sketch_spline_polygon_closest import _merge_lines
from UI.model.sketch_trimmed_round_closest import _curve_arc

PLANAR_CONIC_PIERCED_CLOSEST = 'closest_planar_pierced_conic'
PLANAR_CONIC_PIERCED_ARCHIVE = 558
_TOL = 1.e-7


def _merged_runs(curve, frame):
    count = max(1, math.ceil((curve.high - curve.low) / (math.pi * .5)))
    angles = np.linspace(curve.low, curve.high, count + 1)
    runs = []

    for left, right in zip(angles, angles[1:]):
        chart = ConicChart.from_conic(curve, left, right,
                                     events_factory=lambda native, _: PiercedSpan(native, frame))
        for lo, hi, regime, sweep in chart.events.reviewed_runs():
            lower, upper = chart.angle(lo), chart.angle(hi)
            branch = ('conic',) if regime[0] == 'spline' else regime
            if runs and runs[-1][2] == branch and abs(runs[-1][1] - lower) <= 1.e-11:
                initial, _, _, angle = runs[-1]
                runs[-1] = initial, upper, branch, angle + sweep
            else:
                runs.append((lower, upper, branch, sweep))
    return runs


def nearest_conic_on_pierced_polygon(source, face, *, eccentric=False):
    frame = (EccentricDisk if eccentric else PiercedPolygon).from_face(face)
    base = frame.base
    curve = ProjectedConic.from_edge(source, base)

    def closest(t):
        return frame.nearest(curve.xy(t))

    pieces = []
    for lo, hi, regime, sweep in _merged_runs(curve, frame):
        a, b = closest(lo), closest(hi)
        branch, *args = regime
        if branch == 'vertex':
            if np.linalg.norm(a - b) > _TOL:
                raise ValueError('A vertex nearest region did not remain stationary.')
            continue
        if branch == 'conic':
            edge = curve.exact_arc(lo, hi)
        elif branch == 'rim':
            hole = frame.holes[args[0]]
            if abs(sweep) * hole.radius <= _TOL:
                if args[1]:
                    raise ValueError('The circular opening projection is too short to retain.')
                continue
            if abs(sweep) > math.tau + 1.e-9 or not args[1]:
                raise ValueError('The nearest circular opening traversal is ambiguous.')
            ray = a - hole.center
            edge = _curve_arc(base.point(hole.center), base.x_axis, base.y_axis, hole.radius,
                              math.atan2(float(ray[1]), float(ray[0])), sweep, _TOL)
        else:
            if np.linalg.norm(a - b) <= _TOL:
                if args[1]:
                    raise ValueError('The nearest conic edge projection is too short to retain.')
                continue
            edge = cad.Edge.make_line(base.point(a), base.point(b))
        if not edge.is_valid or edge.length <= _TOL:
            raise ValueError('The nearest conic path contains invalid native geometry.')
        for t in np.linspace(lo, hi, 7):
            point = cad.Vertex(*base.point(closest(float(t))))
            if max(edge.distance_to(point), face.distance_to(point)) > _TOL:
                raise ValueError('The finite conic nearest path failed its native geometry certificate.')
        pieces.append(edge)
    if curve.reversed:
        pieces = [edge.reversed() for edge in reversed(pieces)]
    pieces = _merge_lines(pieces)
    if not 1 <= len(pieces) <= 16:
        raise ValueError('The nearest conic path must have between one and sixteen native curve pieces.')
    for a, b in zip(pieces, pieces[1:]):
        if (a.position_at(1.) - b.position_at(0.)).length > END_TOLERANCE:
            raise ValueError('The nearest conic path does not form one connected chain.')
    closed = (pieces[-1].position_at(1.) - pieces[0].position_at(0.)).length <= END_TOLERANCE
    if closed != source.is_closed:
        raise ValueError('The nearest conic path changed its open or closed topology.')
    nodes, directed = _track_nodes(pieces)
    _check_interior_contacts(pieces, cad.Plane(face), directed, nodes)
    return SectionGroup(tuple((f'section:1:{i}', edge) for i, edge in enumerate(pieces, 1)),
                        ((closed, tuple(edge.geom_type.name for edge in pieces)),))
