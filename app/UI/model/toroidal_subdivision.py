"""Subdivide one toroidal trim into exact, separate rectangular sectors."""

from dataclasses import dataclass
import math

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.surface_body import SurfaceBody, TORUS_SECTOR_KIND
from UI.model.toroidal_surface_tools import toroidal_trim


MAX_TOROIDAL_SECTORS = 16
MAX_SECTORS_PER_DIRECTION = 8


@dataclass(frozen=True)
class ToroidalSubdivision:
    graph: FeatureGraph
    features: tuple
    sectors: tuple


def _divisions(count, width):
    step = width / count
    for number in range(count):
        start = width * number / count
        end = width if number == count - 1 else width * (number + 1) / count
        yield start, end - start


def subdivide_toroidal_surface(graph, identity, ring, tube, *, label=lambda u, v: f'Toroidal sector {u}.{v}'):
    """Tile the complete source; return all independently editable steps."""
    if (type(ring) is not int or type(tube) is not int or
            any(not 1 <= divisions <= MAX_SECTORS_PER_DIRECTION for divisions in (ring, tube))):
        raise ValueError('Choose 1–8 sectors in each toroidal direction.')
    if not 2 <= ring * tube <= MAX_TOROIDAL_SECTORS:
        raise ValueError('Choose between 2 and 16 toroidal sectors in total.')
    source = graph.results.get(identity)
    if not isinstance(source, SurfaceBody):
        raise ValueError('Select one toroidal surface body in the Browser.')
    trim = toroidal_trim(source.face)
    u = 360. if trim.full_u else math.degrees(trim.u_span)
    v = 360. if trim.full_v else math.degrees(trim.v_span)
    steps = tuple(Feature.create(label(ring_id, tube_id), TORUS_SECTOR_KIND,
                                 {'u_start': u0, 'u_sweep': du, 'v_start': v0, 'v_sweep': dv},
                                 identity)
                  for ring_id, (u0, du) in enumerate(_divisions(ring, u), 1)
                  for tube_id, (v0, dv) in enumerate(_divisions(tube, v), 1))
    result = graph.inserting(len(graph.features), steps)
    patches = []
    for step in steps:
        patch = result.results.get(step.id)
        if not isinstance(patch, SurfaceBody):
            raise ValueError(result.blocked.get(step.id, 'A reviewed toroidal tile could not be rebuilt.'))
        patches.append(patch)
    if (result.latest_solid is not graph.latest_solid
            or result.results.get(identity) is not source
            or not math.isclose(math.fsum(patch.face.area for patch in patches), source.face.area,
                                rel_tol=1.e-9, abs_tol=1.e-8)):
        raise ValueError('The reviewed sectors did not preserve the original toroidal area.')
    return ToroidalSubdivision(result, steps, tuple(patches))
