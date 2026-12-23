"""Finite line source nearest path around native circular planar apertures."""
import build123d as cad
import numpy as np

from UI.model.parallel_sweep_native import BezierSpan
from UI.model.sketch_eccentric_planar_region import EccentricDisk
from UI.model.sketch_spline_pierced_region import PiercedPolygon, PiercedSpan, pierced_section

PLANAR_SEGMENT_PIERCED_CLOSEST = 'closest_planar_pierced_segment'
PLANAR_SEGMENT_PIERCED_ARCHIVE = 559


class PiercedLinearSpan(PiercedSpan):
    def _projected_piece(self, lo, hi):
        # The degree-one span is only an event chart. Retain the straight
        # nearest stretch as a native line, never a degree-one spline.
        return cad.Edge.make_line(self.region.point(self.xy(lo)), self.region.point(self.xy(hi)))


def nearest_segment_on_pierced_polygon(source, face, *, eccentric=False):
    if (not isinstance(source, cad.Edge) or source.geom_type != cad.GeomType.LINE
            or source.length <= 1.e-7 or not source.is_valid):
        raise ValueError('Choose a nonzero straight sketch segment.')
    frame = (EccentricDisk if eccentric else PiercedPolygon).from_face(face)
    first, last = (source.position_at(t) for t in (0., 1.))
    if np.linalg.norm(frame.base.coordinates(last) - frame.base.coordinates(first)) <= 1.e-7:
        raise ValueError('The segment projects to a point, not a curve.')
    native = BezierSpan((first, last), (1., 1.))
    span = PiercedLinearSpan(native, frame)
    return pierced_section(source, face, span.pieces(face))
