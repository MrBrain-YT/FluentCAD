"""Finite surface tools must each contribute a complete native dividing section."""
from dataclasses import dataclass
import math

import build123d as cad

from UI.model.split_face_tool_options import _native_section, _shared_length

COMPLETE_SURFACE_SPLIT = 'split_complete_surface_sections'
COMPLETE_SURFACE_SPLIT_VERSION = 599
COMPLETE_SURFACE_TOOLS = frozenset(('plane', 'face', 'surface'))
_NATIVE_SECTION_KINDS = (cad.GeomType.LINE, cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE)
_MAX_SECTIONS = 64
_MAX_INTERNAL_EDGES = 192


@dataclass(frozen=True)
class SurfaceToolReview:
    target_index: int
    tool_index: int
    seams: tuple[cad.Edge, ...]
    group_index: int = 0

    @property
    def length(self):
        return math.fsum(edge.length for edge in self.seams)


def _same_size(actual, expected, tolerance):
    return math.isclose(actual, expected, rel_tol=5.e-8, abs_tol=tolerance)


def verify_complete_surface_sections(original, tools, internals):
    """Match actual new seam edges to entire independently intersected tools.

    A tool can create several finite analytic sections. A tool cannot
    disappear behind another cut, or use a pre-existing perimeter or
    parameter seam as proof of splitting. True crossing seams can be split
    at their new vertices without losing ownership or curve length.
    """
    rim = tuple(original.edges())
    tolerance = max(2.e-6, 1.e-9*original.bounding_box().size.length)
    if len(internals) > _MAX_INTERNAL_EDGES:
        raise ValueError('Too many internal edges for complete surface section review.')
    native = []
    section_count = 0
    for group in tools:
        curves = tuple(edge for cutter in group for edge in _native_section(original, cutter))
        if not curves:
            raise ValueError('Every surface tool must make a non-tangent cut on the selected face.')
        if (len(curves) > _MAX_SECTIONS
                or any(edge.geom_type not in _NATIVE_SECTION_KINDS or not edge.is_valid or edge.length <= tolerance
                       for edge in curves)):
            raise ValueError('Complete surface cuts require native lines, circles or ellipses.')
        native.append(curves)
        section_count += len(curves)
        if section_count > _MAX_SECTIONS:
            raise ValueError('Too many finite sections for complete surface cut review.')

    fresh = tuple(edge for edge in internals if not any(
        _shared_length(edge, boundary) > tolerance for boundary in rim))
    claimed = set()
    grouped = []
    for curves in native:
        fragments = []
        for witness in curves:
            if any(_shared_length(witness, boundary) > tolerance for boundary in rim):
                raise ValueError('An original boundary or seam cannot count as a new surface cut.')
            indices = []
            for i, edge in enumerate(fresh):
                if edge.geom_type != witness.geom_type:
                    continue
                overlap = _shared_length(witness, edge)
                if overlap <= tolerance:
                    continue
                if not _same_size(overlap, edge.length, tolerance):
                    raise ValueError('A surface cut only partly matches an internal seam.')
                if i in claimed:
                    raise ValueError('Two surface sections overlap on the same internal seam.')
                indices.append(i)
            if not indices or not _same_size(math.fsum(fresh[i].length for i in indices), witness.length, tolerance):
                raise ValueError('Each complete surface section must become a new internal seam.')
            claimed.update(indices)
            fragments.extend(fresh[i] for i in indices)
        grouped.append(tuple(fragments))
    if claimed != set(range(len(fresh))):
        raise ValueError('The split contains an internal seam not traced to a selected surface.')
    return fresh, tuple(grouped)
