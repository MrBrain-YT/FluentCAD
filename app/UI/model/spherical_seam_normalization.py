"""Certify a finite raw sphere/plane section without treating a seam as a cut."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRep import BRep_Tool

from UI.model.exact_sphere_plane_section import exact_sphere_plane_arcs
from UI.model.sketch_links import LinkedSketchGeometry
from UI.model.tracked_generic_spherical_arcs import same_native_arc_circle, valid_tracked_spherical_order

SPHERICAL_SEAM_NORMALIZED_ARCS = 'section_face_pair_normalized_spherical_seam'
SPHERICAL_SEAM_NORMALIZED_ARCHIVE = 769

_TOL = 2.e-6
_LIMIT = 12
_MISMATCH = 'The native spherical fragments do not cover the original arcs across a verified seam.'


@dataclass(frozen=True)
class VerifiedSphericalBranch:
    role: str
    arc: cad.Edge
    fragments: tuple
    seam_points: tuple


@dataclass(frozen=True)
class _ArcChart:
    edge: cad.Edge
    center: cad.Vector
    x_axis: cad.Vector
    y_axis: cad.Vector
    radius: float
    sweep: float

    @classmethod
    def from_edge(cls, edge):
        center, radius = edge.arc_center, edge.radius
        x_axis = (edge.position_at(0.)-center).normalized()
        y_axis = edge.tangent_at(0.).normalized()
        sweep = edge.length/radius
        margin = 4.*_TOL/radius
        if not margin < sweep < math.tau-margin or abs(x_axis.dot(y_axis)) > 1.e-10:
            raise ValueError(_MISMATCH)
        return cls(edge, center, x_axis, y_axis, radius, sweep)

    def phase(self, point):
        relative = point-self.center
        angle = math.atan2(relative.dot(self.y_axis), relative.dot(self.x_axis)) % math.tau
        epsilon = _TOL/self.radius
        if angle >= math.tau-epsilon:
            angle = 0.
        return angle

    def point(self, phase):
        return self.center + self.radius*(self.x_axis*math.cos(phase) + self.y_axis*math.sin(phase))

    def interval(self, edge):
        if not same_native_arc_circle(edge, self.edge, tolerance=_TOL):
            return None
        ends = tuple(self.phase(edge.position_at(t)) for t in (0., 1.))
        lo, hi = sorted(ends)
        length = (hi-lo)*self.radius
        if (hi > self.sweep + _TOL/self.radius or length <= 4.*_TOL
                or abs(edge.length-length) > _TOL):
            return None
        for t in (0., .29, .61, 1.):
            phase = ends[0]+(ends[1]-ends[0])*t
            if (self.point(phase)-edge.position_at(t)).length > _TOL:
                return None
        return lo, hi


def _seams(face):
    return tuple(edge for edge in face.edges()
                 if not BRep_Tool.Degenerated_s(edge.wrapped)
                 and BRep_Tool.IsClosed_s(edge.wrapped, face.wrapped)
                 and edge.is_valid)


def certify_spherical_seam_coverage(raw_pieces, first, second):
    """Prove exact coverage before a caller chooses to normalize an artificial seam.

    The output arc is the independent analytic witness, never a fit of sampled
    fragments. All pieces must be distinct intervals on that same native circle
    covering it end-to-end. Every interior join must lie on an actual sphere seam.
    This function does not modify existing generic links or their policies.
    """
    raw = tuple(raw_pieces)
    if (not 2 <= len(raw) <= _LIMIT or any(not isinstance(edge, cad.Edge)
            or edge.geom_type != cad.GeomType.CIRCLE or not edge.is_valid or edge.is_closed for edge in raw)):
        raise ValueError(_MISMATCH)
    witness = exact_sphere_plane_arcs(first, second)
    atlas = {item.role: _ArcChart.from_edge(item.edge) for item in witness}
    sphere = first if first.geom_type == cad.GeomType.SPHERE else second
    seams = _seams(sphere)
    intervals = {role: [] for role in atlas}
    for piece in raw:
        candidates = [(role, interval) for role, chart in atlas.items()
                      if (interval := chart.interval(piece)) is not None]
        if len(candidates) != 1:
            raise ValueError(_MISMATCH)
        role, (lo, hi) = candidates[0]
        intervals[role].append((lo, hi, piece))

    branches = []
    for role, chart in atlas.items():
        rows = sorted(intervals[role], key=lambda item: item[0])
        if (not rows or rows[0][0]*chart.radius > _TOL
                or abs(rows[-1][1]-chart.sweep)*chart.radius > _TOL
                or abs(sum(edge.length for _, _, edge in rows)-chart.edge.length) > _TOL):
            raise ValueError(_MISMATCH)
        seam_points = []
        for (_, end, _), (begin, _, _) in zip(rows, rows[1:]):
            if abs(end-begin)*chart.radius > _TOL:
                raise ValueError(_MISMATCH)
            point = chart.point((end+begin)/2.)
            vertex = cad.Vertex(*point)
            # Refuse artificial subdivision at any interior point other
            # than an actual seam. A shared endpoint alone proves too little.
            if not any(vertex.distance_to(seam) <= _TOL for seam in seams):
                raise ValueError(_MISMATCH)
            seam_points.append(point)
        branches.append(VerifiedSphericalBranch(role, chart.edge, tuple(edge for _, _, edge in rows),
                                                tuple(seam_points)))
    return tuple(branches)


def normalized_spherical_arc_geometry(identifier, raw_pieces, first, second, *, roles=None):
    """Build the exact normalized result for an explicitly selected policy."""
    proof = certify_spherical_seam_coverage(raw_pieces, first, second)
    by_sector = {item.role: item for item in proof}
    if roles is None:
        roles = [f'{item.role}|forward' for item in proof]
    if (not valid_tracked_spherical_order(roles) or len(roles) != len(proof)
            or set(by_sector) != {role.partition('|')[0] for role in roles}):
        raise ValueError('Normalization would change the identified spherical arc sectors.')
    edges = []
    for index, role in enumerate(roles, 1):
        sector, _, orientation = role.partition('|')
        arc = by_sector[sector].arc
        edges.append((f'{identifier}:section:{index}:1', arc if orientation == 'forward' else arc.reversed()))
    return roles, LinkedSketchGeometry(tuple(edges), (), spatial=True), proof
