"""Simultaneous end-plane moves on different proven stock families."""
import build123d as cad

from UI.model.move_prismatic_ends import MOVE_PRISMATIC_ENDS, _move_ends_on_prism, review_end_motions
from UI.model.move_round_ends import MOVE_ROUND_ENDS, _move_round_ends

MOVE_MIXED_ENDS = 'move_mixed_end_planes'
MOVE_MIXED_ENDS_ARCHIVE = 595
END_PLANE_MOVE_MODES = (MOVE_PRISMATIC_ENDS, MOVE_ROUND_ENDS, MOVE_MIXED_ENDS)
_NONPRISMATIC_ROUND_WALLS = frozenset((cad.GeomType.CONE, cad.GeomType.SPHERE))


def end_plane_stock_mode(body):
    """Choose one solver by native support family, never by trial and fallback."""
    # Cylindrical walls also support the prismatic route (including holes
    # not centered on an outside cylinder). A cone or sphere cannot be
    # extended as a uniform extrusion, even if its caps are parallel.
    if any(face.geom_type in _NONPRISMATIC_ROUND_WALLS for face in body.faces()):
        return MOVE_ROUND_ENDS
    return MOVE_PRISMATIC_ENDS


def _move_end_planes(body, jobs):
    solver = _move_round_ends if end_plane_stock_mode(body) == MOVE_ROUND_ENDS else _move_ends_on_prism
    return solver(body, jobs)


def review_mixed_end_motions(source, motions):
    """Solve each touched owner exactly once, against the original compound."""
    return review_end_motions(source, motions, _move_end_planes)
