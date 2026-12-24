"""Interior cutting arcs from an exact, boundary-clamped spherical projection."""
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.Standard import Standard_Failure

from UI.model.prismatic_face_offset import _solid_boolean
from UI.model.round_surface_thicken import round_wall
from UI.model.sketch_conic_sphere_band import closest_conic_on_sphere_band
from UI.model.sketch_conic_sphere_sector import closest_conic_on_sphere_sector
from UI.model.sketch_trimmed_round_closest import _curve_arc, _verify_face

TRIMMED_CONIC_SPHERE_SPLIT = 'split_sphere_trimmed_conics'
TRIMMED_CONIC_SPHERE_SPLIT_VERSION = 597


def _physical_rims(face, wall):
    # A full band can have a topological seam that appears in the outer
    # wire on both sides. A pole, likewise, is not a finite cutter rim.
    rims = tuple(edge for edge in face.edges()
                 if not BRep_Tool.Degenerated_s(edge.wrapped)
                 and not BRep_Tool.IsClosed_s(edge.wrapped, face.wrapped))
    if not wall.is_full:
        return rims
    # Some imported regular bands use two coincident half-edges rather
    # than a shared periodic seam. Neither is a physical latitude rim.
    return tuple(edge for edge in rims if edge.geom_type == cad.GeomType.CIRCLE
                 and cad.Vector(BRepAdaptor_Curve(edge.wrapped).Circle().Axis().Direction().Coord())
                 .cross(wall.axis).length <= 1.e-9)


def _verified_boundary_piece(edge, rims, tolerance):
    for rim in rims:
        try:
            common = _solid_boolean(BRepAlgoAPI_Common, edge, rim)
        except (ValueError, RuntimeError, Standard_Failure):
            continue
        length = sum(section.length for section in common.edges())
        if math.isclose(length, edge.length, rel_tol=5.e-8, abs_tol=tolerance):
            return True
    return False


def _join_periodic_interior(ending, beginning, face, wall, tolerance):
    if (ending.geom_type != cad.GeomType.CIRCLE or beginning.geom_type != cad.GeomType.CIRCLE
            or ending.is_closed or beginning.is_closed):
        raise ValueError('The split at the source seam is not one directed spherical arc.')
    a = BRepAdaptor_Curve(ending.wrapped).Circle()
    b = BRepAdaptor_Curve(beginning.wrapped).Circle()
    a_center, b_center = (cad.Vector(circle.Location().Coord()) for circle in (a, b))
    a_axis, b_axis = (cad.Vector(circle.Axis().Direction().Coord()) for circle in (a, b))
    if (max((a_center-wall.center).length, (b_center-wall.center).length) > tolerance
            or max(abs(a.Radius()-wall.radius), abs(b.Radius()-wall.radius)) > tolerance
            or a_axis.cross(b_axis).length > 1.e-9
            or (ending.position_at(1.)-beginning.position_at(0.)).length > tolerance
            or (ending.tangent_at(1.)-beginning.tangent_at(0.)).length > 1.e-8):
        raise ValueError('The two native pieces do not share the same directed great circle at the source seam.')
    length = ending.length+beginning.length
    sweep = length/wall.radius
    if not 1.e-8 < sweep < math.tau-1.e-8:
        raise ValueError('A wrapped spherical cut must have distinct finite boundary endpoints.')
    start = (ending.position_at(0.)-wall.center).normalized()
    tangent = ending.tangent_at(0.).normalized()
    joined = _curve_arc(wall.center, start, tangent, wall.radius, 0., sweep, tolerance)
    checks = ((ending, 0.), (beginning, ending.length))
    for original, offset in checks:
        for t in (0., .5, 1.):
            phase = (offset+t*original.length)/length
            if (joined.position_at(phase)-original.position_at(t)).length > tolerance:
                raise ValueError('The wrapped great-circle cut did not retain both exact original pieces.')
    return _verify_face(joined, face, tolerance)


def _trimmed_path(edge, face, wall, tolerance):
    if not edge.is_closed:
        try:
            pieces = closest_conic_on_sphere_sector(edge, face).pieces
        except ValueError:
            pieces = closest_conic_on_sphere_band(edge, face).pieces
        return tuple((piece.role, piece.edge) for piece in pieces)
    if not wall.is_full:
        raise ValueError('A closed conic cut needs a complete spherical latitude band.')
    rows = [(piece.role, piece.edge) for piece in closest_conic_on_sphere_band(edge, face).pieces]
    # The authored closed conic begins at an arbitrary point. If that
    # point is interior, restore the actual rim-to-rim cut before asking
    # the splitter to preserve it. Rim fragments remain separately checked.
    if len(rows) > 1 and rows[0][0] == rows[-1][0] == 'inside-middle':
        merged = _join_periodic_interior(rows[-1][1], rows[0][1], face, wall, tolerance)
        return tuple(rows[1:-1] + [('inside-middle', merged)])
    return tuple(rows)


def trimmed_spherical_conic_cutters(edge, face):
    """Retain only verified boundary-to-boundary interior arcs of a conic."""
    if face.geom_type != cad.GeomType.SPHERE:
        raise ValueError('Central conic cuts require Closest Point on a spherical face.')
    wall = round_wall(face)
    rims = _physical_rims(face, wall)
    tolerance = max(8.e-7, 3.e-9*face.bounding_box().size.length)
    interior = []
    clamped = 0
    radial_crosscuts = 0
    for role, curve in _trimmed_path(edge, face, wall, tolerance):
        if not curve.is_valid or curve.geom_type != cad.GeomType.CIRCLE or curve.length <= 8.*tolerance:
            raise ValueError('A reviewed spherical cut collapsed or changed its native arc type.')
        if role != 'inside-middle':
            if not _verified_boundary_piece(curve, rims, tolerance):
                raise ValueError('A clamped spherical projection piece was not on the original boundary.')
            clamped += 1
            continue
        supports = []
        for parameter in (0., 1.):
            endpoint = cad.Vertex(*curve.position_at(parameter))
            hits = {i for i, rim in enumerate(rims) if rim.distance_to(endpoint) <= tolerance}
            if not hits:
                raise ValueError('Each retained spherical cut must start and finish on an original boundary.')
            supports.append(hits)
        if wall.is_full and len(rims) == 2 and supports[0].isdisjoint(supports[1]):
            radial_crosscuts += 1
        interior.append(curve)
    if not clamped or not interior:
        raise ValueError('The trimmed conic must produce an internal cut as well as a clamped boundary segment.')
    if radial_crosscuts == 1:
        # A single arc across the two rims opens an annulus but does not
        # divide its physical surface, even if a kernel parameter seam
        # makes it look like two patches.
        raise ValueError('A single cut between the two rims does not divide a complete spherical band.')
    return tuple(interior)
