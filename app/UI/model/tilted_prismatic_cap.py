"""Replace a uniform pierced prism end with one independently tilted plane."""

import math

import build123d as cad
from OCP.BRepBndLib import BRepBndLib
from OCP.Bnd import Bnd_Box
from OCP.Standard import Standard_Failure

from UI.model.heal_prismatic_openings import verified_uniform_prism
from UI.model.prismatic_face_offset import _area_and_topology, _proved_side, _whole_face_area


TILTED_CAP_REPLACEMENT = 'tilted_prismatic_cap'
TILTED_CAP_REPLACEMENT_VERSION = 287
_MAX_HEIGHT = 1.e6
_AREA_RTOL = 5.e-8


def _plane_and_coverage(target, extend):
    if type(extend) is not bool:
        raise ValueError('Choose whether to use the whole replacement plane.')
    if isinstance(target, cad.Plane):
        return target, None
    if isinstance(target, cad.Face) and target.is_valid and target.geom_type == cad.GeomType.PLANE:
        return cad.Plane(target), None if extend else target
    raise ValueError('The tilted replacement must be a planar face or work plane.')


def _height_interval(base, direction, plane, tolerance):
    normal = plane.z_dir
    dot = normal.dot(direction)
    # Work in the one profile direction where the height varies. Unlike a
    # 3D bounding-box corner test, native profile extrema do not overstate
    # the range for a circular or notched part.
    gradient = normal - dot * direction
    magnitude = gradient.length
    if not 1.e-3 <= dot <= 1.+1.e-9 or magnitude <= 1.e-8:
        raise ValueError('Use a genuinely inclined replacement that is not nearly parallel to the prism walls.')
    anchor = base.center()
    frame = cad.Plane(anchor, x_dir=gradient / magnitude, z_dir=direction)
    bounds = Bnd_Box()
    BRepBndLib.AddOptimal_s(frame.to_local_coords(base).wrapped, bounds, False, False)
    if bounds.IsVoid() or bounds.IsOpen():
        raise ValueError('The fixed cap has no finite exact bounds.')
    lo, _, _, hi, _, _ = bounds.Get()
    height = (plane.origin - anchor).dot(normal) / dot
    result = (height - magnitude * hi / dot, height - magnitude * lo / dot)
    if not all(math.isfinite(z) and tolerance < z <= _MAX_HEIGHT for z in result):
        raise ValueError('The tilted replacement crosses the fixed cap or exceeds the supported height.')
    return result


def replace_tilted_prismatic_cap(body, cap, target, *, extend=False):
    """Keep the opposite cap and every through opening of a proved prism.

    The operation re-extrudes the unchanged cross-section past the entire
    replacement and sections it once. It rejects a target that reaches the
    fixed end, an incomplete finite tool, or changed wall/hole topology.
    """
    plane, coverage = _plane_and_coverage(target, extend)
    proof, selected = verified_uniform_prism(body, (cap,))
    if len(selected) != 1 or not selected <= set(proof.cap_indices):
        raise ValueError('Choose one of the two pierced end faces of the prismatic solid.')
    fixed, = set(proof.cap_indices) - selected
    base = proof.faces[fixed]
    direction = -base.normal_at().normalized()
    if plane.z_dir.dot(direction) < 0.:
        plane = cad.Plane(plane.origin, x_dir=plane.x_dir, z_dir=-plane.z_dir)
    tolerance = proof.tolerance
    _, maximum = _height_interval(base, direction, plane, tolerance)
    expected_volume = base.area * (plane.origin-base.center(cad.CenterOf.MASS)).dot(plane.z_dir) / plane.z_dir.dot(direction)
    if not math.isfinite(expected_volume) or expected_volume <= tolerance**3:
        raise ValueError('The new cap does not enclose a positive material volume.')
    try:
        blank = cad.Solid.extrude(base, direction*(maximum + max(20.*tolerance, 1.e-5)))
        cut = blank.split(plane, keep=cad.Keep.BOTTOM)
        solids = tuple(cut.solids()) if cut is not None else ()
        if len(solids) != 1 or not solids[0].is_valid:
            raise ValueError('The replacement did not leave exactly one closed solid.')
        result, = solids
        faces = tuple(result.faces())
        if (len(faces) != len(proof.faces) or len(result.shells()) != 1
                or not math.isclose(result.volume, expected_volume, rel_tol=_AREA_RTOL, abs_tol=1.e-7)):
            raise ValueError('The tilted replacement changed the reviewed prismatic topology or volume.')
        unchanged = [f for f in faces if f.geom_type == cad.GeomType.PLANE
                     and f.normal_at().dot(base.normal_at()) > 1.-1.e-9 and _area_and_topology(f, base, tolerance)]
        tilted = [f for f in faces if f.geom_type == cad.GeomType.PLANE
                  and f.normal_at().dot(plane.z_dir) > 1.-1.e-9
                  and abs((f.center()-plane.origin).dot(plane.z_dir)) <= tolerance]
        if len(unchanged) != 1 or len(tilted) != 1:
            raise ValueError('The original and replacement caps could not be verified uniquely.')
        fixed_face, = unchanged
        moved_face, = tilted
        if (len(moved_face.inner_wires()) != len(base.inner_wires())
                or not math.isclose(moved_face.area*plane.z_dir.dot(direction), base.area,
                                    rel_tol=_AREA_RTOL, abs_tol=tolerance**2)
                or any(not _proved_side(face, direction) for face in faces
                       if not face.is_same(fixed_face) and not face.is_same(moved_face))):
            raise ValueError('A reviewed opening or prismatic wall did not survive the replacement.')
        if coverage is not None and not _whole_face_area(moved_face, coverage, tolerance):
            raise ValueError('The finite replacement face does not cover the complete new cap.')
        return result
    except (RuntimeError, Standard_Failure) as exc:
        raise ValueError('OpenCascade could not rebuild the inclined prismatic cap.') from exc
