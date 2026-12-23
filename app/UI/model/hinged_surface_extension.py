"""Extend a reviewed two-rectangle sheet on its unchanged planar supports."""

from dataclasses import dataclass, replace
import math

import build123d as cad

from UI.model.hinged_split_tool import _hinge
from UI.model.surface_body import EXTEND_HINGED_SURFACE_KIND, SewnSurfaceBody, SurfaceBody, sew_open_shell


HINGED_SURFACE_ARCHIVE = 427
_TOL = 1.e-7


@dataclass(frozen=True)
class PatchFrame:
    identity: str
    face: cad.Face
    origin: cad.Vector
    along: cad.Vector
    outward: cad.Vector
    normal: cad.Vector
    bounds: tuple

    def coordinates(self, point):
        relative = point - self.origin
        return relative.dot(self.along), relative.dot(self.outward)

    def rectangle(self, low, high, inner, outer):
        corners = [(low, inner), (high, inner), (high, outer), (low, outer)]
        points = [self.origin + self.along * u + self.outward * v for u, v in corners]
        face = cad.Face(cad.Wire.make_polygon(points, close=True))
        if face.normal_at().dot(self.normal) < 0.:
            face = -face
        if not face.is_valid or face.normal_at().dot(self.normal) < 1. - 1.e-9:
            raise ValueError('The extension did not preserve the oriented planar support.')
        return face

    def edges_at(self, coordinate, *stations):
        return tuple(edge for edge in self.face.edges()
                     if any(all(abs(self.coordinates(edge.position_at(t))[coordinate] - at) <= _TOL
                                for t in (0., 1.)) for at in stations))


def _rectangle_pair(source):
    message = 'Choose a sewn hinged sheet with two reviewed rectangular faces.'
    if (not isinstance(source, SewnSurfaceBody) or len(source.source_ids) != 2 or len(source.source_faces) != 2
            or source.seam_gap_mm is not None or any(not isinstance(key, str) or not key for key in source.source_ids)
            or len(set(source.source_ids)) != 2):
        raise ValueError(message)
    hinge = _hinge(source.shell)
    frames = []
    for identity, face in zip(source.source_ids, source.source_faces, strict=True):
        matches = [i for i, patch in enumerate(source.shell.faces()) if patch.is_same(face)]
        if len(matches) != 1 or len(face.edges()) != 4 or len(face.vertices()) != 4:
            raise ValueError(message)
        normal, outward, vertices = hinge.sides[matches[0]]
        uv = tuple(((p - hinge.origin).dot(hinge.direction), (p - hinge.origin).dot(outward)) for p in vertices)
        low, high = min(x for x, _ in uv), max(x for x, _ in uv)
        width = max(y for _, y in uv)
        corners = [(low, 0.), (high, 0.), (high, width), (low, width)]
        if any(sum(max(abs(u - x), abs(v - y)) <= _TOL for x, y in uv) != 1 for u, v in corners):
            raise ValueError(message)
        frames.append(PatchFrame(identity, face, hinge.origin, hinge.direction, outward, normal, (low, high, width)))
    if any(abs(a - b) > _TOL for a, b in zip(frames[0].bounds[:2], frames[1].bounds[:2], strict=True)):
        raise ValueError(message)
    return tuple(frames)


def hinged_surface_choices(source):
    frames = _rectangle_pair(source)
    choices = []
    for item in frames:
        edges = item.edges_at(1, item.bounds[2])
        if len(edges) != 1:
            raise ValueError('The far edge of a reviewed hinge face is ambiguous.')
        choices.append((edges, {'side': 'outer', 'panel': item.identity}))
    ends = tuple(edge for item in frames for edge in item.edges_at(0, *item.bounds[:2]))
    if len(ends) != 4:
        raise ValueError('The ends of the reviewed hinge are ambiguous.')
    choices.append((ends, {'side': 'both_ends'}))
    return tuple(choices)


def extend_hinged_surface(source, selection, distance):
    """Extend a named far edge, or both hinge ends symmetrically."""
    if type(distance) not in (int, float) or not math.isfinite(distance) or not 1.e-6 <= distance <= 1.e6:
        raise ValueError('Enter an extension distance between 0.000001 and 1000000 mm.')
    if not isinstance(selection, dict) or not any(data == selection for _, data in hinged_surface_choices(source)):
        raise ValueError('The selected hinged sheet edge is no longer available.')
    patches, bands = [], []
    for frame in _rectangle_pair(source):
        low, high, width = frame.bounds
        if selection['side'] == 'both_ends':
            patches.append(SurfaceBody(frame.rectangle(low - distance, high + distance, 0., width)))
            bands.extend((frame.rectangle(low - distance, low, 0., width),
                          frame.rectangle(high, high + distance, 0., width)))
        elif selection['panel'] == frame.identity:
            patches.append(SurfaceBody(frame.rectangle(low, high, 0., width + distance)))
            bands.append(frame.rectangle(low, high, width, width + distance))
        else:
            patches.append(SurfaceBody(frame.face))
    stitched = sew_open_shell(*patches, source_ids=source.source_ids)
    if any(a.normal_at().dot(b.normal_at()) < 1. - 1.e-9
           for a, b in zip(stitched.source_faces, source.source_faces, strict=True)):
        raise ValueError('The extended hinge did not retain the reviewed sheet normals.')
    source_area = sum(face.area for face in source.source_faces)
    grown_area = sum(face.area for face in stitched.source_faces)
    if not math.isclose(grown_area - source_area, sum(band.area for band in bands), rel_tol=5.e-8, abs_tol=1.e-7):
        raise ValueError('The added hinge strips do not match the surface extension.')
    return replace(stitched, operation=EXTEND_HINGED_SURFACE_KIND), tuple(bands)


def rebuild_hinged_surface(source, arguments, number):
    if set(arguments) != {'edge', 'distance'}:
        raise ValueError('Select one reviewed hinged sheet extension edge and a distance.')
    return extend_hinged_surface(source, arguments['edge'], number(arguments['distance']))[0]
