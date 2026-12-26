"""Exact finite circular trimming on a regular torus and a planar face."""
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.TopAbs import TopAbs_IN, TopAbs_ON

from UI.model.exact_coaxial_round_section import _arc_angle_windows, _clip_circle, _interior_on_both
from UI.model.exact_split_circle import join_periodic_circle_windows


_LIMIT = 16


def _inside_torus_or_periodic_seam(face, edge, support, tolerance, seam_offsets):
    if _interior_on_both((face,), edge, tolerance):
        return True
    seams = [rim for rim in face.edges()
             if rim.geom_type == cad.GeomType.CIRCLE and BRep_Tool.IsClosed_s(rim.wrapped, face.wrapped)]
    if not seams:
        return False

    def state(point):
        return BRepClass_FaceClassifier(face.wrapped, point.to_pnt(), tolerance).State()

    turn = math.degrees(max(1.e-5, 8. * tolerance / (support.major - support.minor)))
    if turn >= .25:
        return False
    for t in (.23, .53, .79):
        vertex = cad.Vertex(*edge.position_at(t))
        if (state(vertex.center()) != TopAbs_ON
                or sum(vertex.distance_to(seam) <= tolerance for seam in seams) != 1
                or any(state(p) != TopAbs_IN for p in seam_offsets(support, vertex.center(), math.radians(turn)))):
            return False
    return True


def trim_torus_section_arcs(torus, plate, frame, support, radius, tolerance, seam_offsets, *, max_arcs):
    whole = cad.Edge.make_circle(radius, plane=frame)
    pieces = tuple(edge for part in _clip_circle(whole, plate, tolerance)
                   for edge in _clip_circle(part, torus, tolerance))
    if len(pieces) > _LIMIT:
        raise ValueError('Too many clipped pieces in a circular torus section.')
    intervals = _arc_angle_windows(pieces, whole, frame, radius, tolerance)
    if max_arcs > 1:
        intervals = join_periodic_circle_windows(intervals, whole, plate, torus, radius, tolerance)

    if len(intervals) > max_arcs:
        if max_arcs == 1:
            raise ValueError('A torus section branch must retain one unambiguous circle or arc.')
        raise ValueError('The torus branch has too many separate exact arcs.')
    result = []
    for lo, hi in intervals:
        edge = (whole if math.isclose(hi - lo, math.tau, abs_tol=tolerance / radius) else
                cad.Edge.make_circle(radius, frame, start_angle=math.degrees(lo), end_angle=math.degrees(hi)))
        if (not edge.is_valid or edge.length <= tolerance
                or not math.isclose(edge.length, (hi - lo) * radius, abs_tol=tolerance, rel_tol=1.e-8)
                or not _interior_on_both((plate,), edge, tolerance)
                or not _inside_torus_or_periodic_seam(torus, edge, support, tolerance, seam_offsets)):
            raise ValueError('The exact torus section leaves one of the selected face trims.')
        result.append((lo, hi, edge))
    if not math.isclose(sum(edge.length for _, _, edge in result),
                        sum(piece.length for piece in pieces), abs_tol=tolerance, rel_tol=1.e-8):
        raise ValueError('The reconstructed torus arcs do not retain the exact clipped length.')
    return whole, tuple(result)


def trim_torus_section_circle(torus, plate, frame, support, radius, tolerance, seam_offsets):
    _, arcs = trim_torus_section_arcs(torus, plate, frame, support, radius, tolerance, seam_offsets, max_arcs=1)
    return arcs[0][2] if arcs else None
