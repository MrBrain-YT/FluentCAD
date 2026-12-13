"""Display finite sketch edges without using render geometry as CAD input."""
import numpy as np
import pyvista as pv
import build123d as cad


def edge_overlay_mesh(edges, sample_budget=18_000):
    if not edges:
        return None
    samples = max(4, min(48, sample_budget // max(1, len(edges))))
    points, lines = [], []
    for edge in edges:
        count = 2 if edge.geom_type == cad.GeomType.LINE else samples
        adaptor = edge.geom_adaptor()
        first, last = adaptor.FirstParameter(), adaptor.LastParameter()
        begin = len(points)
        points.extend(adaptor.Value(float(t)).Coord() for t in np.linspace(first, last, count))
        lines.extend((count, *range(begin, len(points))))
    return pv.PolyData(np.asarray(points), lines=np.asarray(lines))
