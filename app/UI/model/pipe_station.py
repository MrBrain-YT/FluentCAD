"""Model-space station mapping for the interactive Pipe distance handle."""
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.GCPnts import GCPnts_AbscissaPoint
from OCP.GeomAPI import GeomAPI_ProjectPointOnCurve
from OCP.gp import gp_Pnt

from UI.model.plane_along_path import _native_path_sample, native_path_length


class PipeStations:
    def __init__(self, edges):
        self.edges = tuple(edges)
        self.lengths = tuple(native_path_length(edge) for edge in self.edges)
        self.total = math.fsum(self.lengths)
        if not math.isfinite(self.total) or self.total <= 1e-7:
            raise ValueError('The selected path has no usable length.')

    def point(self, percent):
        station = self.total * min(100., max(0., percent)) / 100
        for edge, length in zip(self.edges, self.lengths, strict=True):
            if station <= length:
                adaptor, parameter = _native_path_sample(edge, station)
                return cad.Vector(adaptor.Value(parameter).Coord())
            station -= length
        return self.edges[-1].position_at(1)

    def closest_percent(self, point, previous_percent):
        if not all(math.isfinite(value) for value in point):
            raise ValueError('Cannot project onto the pipe path.')
        query = gp_Pnt(*point)
        previous = self.total * previous_percent / 100
        offset, candidates = 0., []
        for edge, length in zip(self.edges, self.lengths, strict=True):
            adaptor = edge.geom_adaptor()
            first, last = adaptor.FirstParameter(), adaptor.LastParameter()
            curve = BRep_Tool.Curve_s(edge.wrapped, first, last)
            projection = GeomAPI_ProjectPointOnCurve(query, curve, first, last)
            stations = [(query.Distance(adaptor.Value(first)), 0.),
                        (query.Distance(adaptor.Value(last)), length)]
            for index in range(1, projection.NbPoints() + 1):
                parameter = projection.Parameter(index)
                arc = GCPnts_AbscissaPoint.Length_s(adaptor, first, parameter, 1.e-10)
                stations.append((projection.Distance(index), arc))
            candidates.extend((distance, offset + (arc if edge.is_forward else length - arc))
                              for distance, arc in stations if math.isfinite(distance))
            offset += length
        distance = min(item[0] for item in candidates)
        # Exact competing projections can occur on a returning path. Keep the
        # closest unambiguous station to the previous drag position at a tie.
        tolerance = max(1.e-7, self.total * 1.e-9)
        station = min((arc for gap, arc in candidates if gap <= distance + tolerance),
                      key=lambda arc: (abs(arc - previous), arc))
        return 100 * station / self.total
