"""Simultaneously replace both ends of a certified uniform pierced prism."""

from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepBndLib import BRepBndLib
from OCP.Bnd import Bnd_Box
from OCP.Standard import Standard_Failure

from UI.model.heal_prismatic_openings import verified_uniform_prism
from UI.model.prismatic_face_offset import _proved_side, _whole_face_area
from UI.model.tilted_prismatic_cap import _plane_and_coverage

DUAL_CAP_REPLACEMENT = 'dual_prismatic_caps'
DUAL_CAP_REPLACEMENT_VERSION = 294
_MAX_STATION = 1.e6
_RTOL = 5.e-8


@dataclass(frozen=True)
class HeightField:
    """Station relative to the cross-section mass centroid, plus in-plane slope."""
    center: float
    gradient: cad.Vector

    def minus(self, other):
        return HeightField(self.center-other.center, self.gradient-other.gradient)

    def range_over(self, profile, centroid, axis):
        length = self.gradient.length
        if length <= 1.e-12:
            return self.center, self.center
        frame = cad.Plane(centroid, x_dir=self.gradient/length, z_dir=axis)
        box = Bnd_Box()
        BRepBndLib.AddOptimal_s(frame.to_local_coords(profile).wrapped, box, False, False)
        if box.IsVoid() or box.IsOpen():
            raise ValueError('The reviewed prismatic section has no finite native extrema.')
        low, _, _, high, _, _ = box.Get()
        return self.center+length*low, self.center+length*high


def _axis_plane(plane, axis, centroid):
    normal = plane.z_dir.normalized()
    dot = normal.dot(axis)
    if abs(dot) < 1.e-3:
        raise ValueError('A replacement cap is nearly parallel to the preserved prismatic walls.')
    if dot < 0:
        normal, dot = -normal, -dot
    plane = cad.Plane(plane.origin, x_dir=plane.x_dir, z_dir=normal)
    height = HeightField((plane.origin-centroid).dot(normal)/dot, axis-normal/dot)
    return plane, height


def _one_solid(shape):
    solids = tuple(shape.solids()) if shape is not None else ()
    if len(solids) != 1 or not solids[0].is_valid:
        raise ValueError('The reviewed cap sections did not retain one valid solid.')
    return solids[0]


def _proved_cap(faces, plane, outward, section, axis, tolerance, coverage):
    normal = plane.z_dir*outward
    matches = [face for face in faces if face.geom_type == cad.GeomType.PLANE
               and face.normal_at().dot(normal) > 1.-1.e-9
               and abs((face.center()-plane.origin).dot(normal)) <= tolerance]
    if len(matches) != 1:
        raise ValueError('The reviewed replacement cap could not be located uniquely.')
    cap, = matches
    if (len(cap.inner_wires()) != len(section.inner_wires())
            or not math.isclose(cap.area*plane.z_dir.dot(axis), section.area, rel_tol=_RTOL, abs_tol=tolerance**2)):
        raise ValueError('A reviewed cap lost part of its original cross-section or an aperture.')
    if coverage is not None and not _whole_face_area(cap, coverage, tolerance):
        raise ValueError('A finite replacement face does not cover its complete new cap.')
    return cap


def replace_both_prismatic_caps(body, tasks):
    if len(tasks) != 2:
        raise ValueError('Choose both opposite prismatic caps.')
    proof, chosen = verified_uniform_prism(body, tuple(cap for cap, _, _ in tasks))
    if chosen != set(proof.cap_indices):
        raise ValueError('Choose both opposite prismatic caps, not their side walls.')
    source_faces = tuple(body.faces())
    ordered = []
    for index in proof.cap_indices:
        entries = [(target, extend) for original, target, extend in tasks if source_faces[index].is_same(original)]
        if len(entries) != 1:
            raise ValueError('Assign each replacement to a different prismatic cap.')
        ordered.append(_plane_and_coverage(*entries[0]))
    lo, hi = proof.cap_indices
    section = proof.faces[lo]
    axis = -section.normal_at().normalized()
    centroid = section.center(cad.CenterOf.MASS)
    tolerance = proof.tolerance
    (plane_low, field_low), (plane_high, field_high) = [_axis_plane(plane, axis, centroid) for plane, _ in ordered]
    low_min, low_max = field_low.range_over(section, centroid, axis)
    high_min, high_max = field_high.range_over(section, centroid, axis)
    if any(not math.isfinite(station) or abs(station) > _MAX_STATION
           for station in (low_min, low_max, high_min, high_max)):
        raise ValueError('A replacement cap exceeds the supported prismatic station bounds.')
    minimum_gap, maximum_gap = field_high.minus(field_low).range_over(section, centroid, axis)
    if minimum_gap <= tolerance or maximum_gap > _MAX_STATION:
        raise ValueError('The replacement caps intersect or leave insufficient thickness in the reviewed section.')
    if (_unchanged_plane(section, plane_low, tolerance)
            and _unchanged_plane(proof.faces[hi], plane_high, tolerance)):
        raise ValueError('At least one replacement must change a cap.')
    expected = section.area*(field_high.center-field_low.center)
    try:
        # Use the same exact cross-section for both sections. Neither cut
        # becomes the input geometry for resolving the other saved target.
        margin = max(1.e-5, tolerance*20.)
        start = low_min-margin
        blank = cad.Solid.extrude(section.moved(cad.Location(axis*start)), axis*(high_max+margin-start))
        bottom_cut = _one_solid(blank.split(plane_low, keep=cad.Keep.TOP))
        result = _one_solid(bottom_cut.split(plane_high, keep=cad.Keep.BOTTOM))
        faces = tuple(result.faces())
        if (len(faces) != len(proof.faces) or len(result.shells()) != 1
                or not math.isclose(result.volume, expected, rel_tol=_RTOL, abs_tol=1.e-7)):
            raise ValueError('The two cap sections did not enclose the exact reviewed volume.')
        bottom = _proved_cap(faces, plane_low, -1., section, axis, tolerance, ordered[0][1])
        top = _proved_cap(faces, plane_high, 1., section, axis, tolerance, ordered[1][1])
        if any(not _proved_side(face, axis) for face in faces
               if not face.is_same(bottom) and not face.is_same(top)):
            raise ValueError('The cap replacement changed an unselected native wall.')
        return result
    except (RuntimeError, Standard_Failure) as exc:
        raise ValueError('OpenCascade could not rebuild the two reviewed prismatic caps.') from exc


def _unchanged_plane(face, plane, tolerance):
    return (abs(face.normal_at().dot(plane.z_dir)) >= 1.-1.e-10
            and abs((face.center()-plane.origin).dot(plane.z_dir)) <= tolerance)
