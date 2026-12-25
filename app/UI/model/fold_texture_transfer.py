"""Continue a planar texture over one unambiguous straight native fold."""

import math

import build123d as cad
import numpy as np

from UI.model.coplanar_texture_transfer import aligned_coplanar_texture
from UI.model.planar_appearance_pattern import PlanarPatternFrame


_TOLERANCE = 2.e-6
_MAX_EDGES = 128


def _line_segments(face):
    edges = tuple(face.edges())
    if len(edges) > _MAX_EDGES:
        raise ValueError('The face boundary is too complex to review a texture fold.')
    result = []
    for edge in edges:
        if edge.geom_type == cad.GeomType.LINE:
            ends = np.array([tuple(vertex.center()) for vertex in edge.vertices()], dtype=float)
            if ends.shape == (2, 3) and np.isfinite(ends).all() and np.linalg.norm(ends[1] - ends[0]) > _TOLERANCE:
                result.append(ends)
    return result


def matching_fold_edge(sources, targets):
    """Distinguish no contact from an ambiguous set of full edges."""
    matches = []
    for source in sources:
        for target in targets:
            if any(np.max(np.linalg.norm(source - pair, axis=1)) <= _TOLERANCE for pair in (target, target[::-1])):
                matches.append(source)
    if len(matches) > 1:
        raise ValueError('Two faces in the selection share multiple possible texture folds.')
    return matches[0] if matches else None


def straight_fold_edge(source_face, target_face):
    hinge = matching_fold_edge(_line_segments(source_face), _line_segments(target_face))
    if hinge is None:
        raise ValueError('Choose flat faces with exactly one shared full straight edge.')
    return hinge


def unfold_target_texture_chart(source, target, line):
    if not isinstance(source, PlanarPatternFrame) or not isinstance(target, PlanarPatternFrame):
        raise ValueError('Texture folding requires two planar faces.')
    line = np.asarray(line, dtype=float)
    if line.shape != (2, 3) or not np.isfinite(line).all():
        raise ValueError('The common texture fold is not finite.')
    pivot, endpoint = line
    axis = endpoint - pivot
    length = np.linalg.norm(axis)
    if length <= _TOLERANCE:
        raise ValueError('The common texture fold is not long enough.')
    axis /= length
    n_source, n_target = (np.cross(frame.across, frame.along) for frame in (source, target))
    for chart, normal in ((source, n_source), (target, n_target)):
        if (abs(normal @ axis) > 1.e-8
                or abs(normal @ (pivot - np.asarray(chart.origin))) > _TOLERANCE):
            raise ValueError('The straight fold does not belong to both native face planes.')
    sin = float(axis @ np.cross(n_target, n_source))
    cos = float(n_target @ n_source)
    angle = math.atan2(sin, cos)
    if not 1.e-6 < abs(angle) < math.pi - 1.e-6:
        raise ValueError('A texture fold needs two non-parallel planar faces.')

    def rotate(vector):
        v = np.asarray(vector, dtype=float)
        return v * math.cos(angle) + np.cross(axis, v) * math.sin(angle) + axis * (axis @ v) * (1 - math.cos(angle))

    return PlanarPatternFrame(tuple(pivot + rotate(np.asarray(target.origin) - pivot)),
                              tuple(rotate(target.across)), tuple(rotate(target.along)))


def texture_across_straight_fold(source_face, target_face, source, target, recipe):
    if source_face.geom_type != cad.GeomType.PLANE or target_face.geom_type != cad.GeomType.PLANE:
        raise ValueError('Texture folding requires two planar faces.')
    line = straight_fold_edge(source_face, target_face)
    return aligned_coplanar_texture(source, unfold_target_texture_chart(source, target, line), recipe)
