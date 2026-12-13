"""Read-only curvature samples of the exact visible spans of a planar spline."""
import numpy as np

from UI.model.cad_curvature import edge_comb
from UI.model.parametric_sketch import ParametricSketch
from UI.model.profiles import indexed_sketch_edges


SPLINE_COMB_TYPES = frozenset({'spline', 'fit_spline', 'nurbs', 'periodic_nurbs', 'line_blend', 'curve_blend'})
MAX_COMB_SAMPLES = 3000


def sketch_spline_edges(sketch, index):
    """Resolve one authored entity by identity, not by display tessellation."""
    if (not isinstance(sketch, ParametricSketch) or type(index) is not int
            or not 0 <= index < min(len(sketch.entities), len(sketch.tools))
            or sketch.entities[index].get('type') not in SPLINE_COMB_TYPES):
        raise ValueError('Select a planar spline in the active sketch.')
    normal = np.asarray(tuple(sketch.plane.z_dir), dtype=float)
    edges = tuple(indexed_sketch_edges(sketch.tools[index], normal))
    if not edges:
        raise ValueError('The selected spline has no visible span.')
    return edges


def sketch_spline_comb(sketch, index, count):
    if type(count) is not int or not 2 <= count <= 250:
        raise ValueError('Choose between 2 and 250 curvature samples per span.')
    edges = sketch_spline_edges(sketch, index)
    if count * len(edges) > MAX_COMB_SAMPLES:
        raise ValueError('Lower the sample density for this many visible spans.')
    # Keep one group per visible span, so separate trims never acquire a
    # misleading connection along the tips of the comb.
    return tuple(edge_comb(edge, count) for _, edge in edges)
