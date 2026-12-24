"""Measure exact native Split Face regions and shared new seam curves."""
from collections import Counter
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps


@dataclass(frozen=True)
class PatchReview:
    owner: int
    original: cad.Face
    patches: tuple[cad.Face,...]
    areas: tuple[float,...]
    seams: tuple[cad.Edge,...]

    @property
    def seam_length(self):
        return math.fsum(edge.length for edge in self.seams)


def native_face_area(face):
    props = GProp_GProps()
    estimated = BRepGProp.SurfaceProperties_s(face.wrapped,props,1.e-10,False)
    area = props.Mass()
    if not math.isfinite(estimated) or estimated>1.e-6 or not math.isfinite(area) or area<=0.:
        raise ValueError('Could not measure the reviewed native face area.')
    return area


def patch_reviews(replacements):
    for owner,rows in sorted(replacements.items()):
        for original, patches in rows.items():
            patches = tuple(patches)
            repeated = Counter(edge for patch in patches for edge in set(patch.edges()))
            # The stock may already contain a periodic seam or intentionally
            # authored edge. Only material interfaces new in the partition
            # count, once each, even if the kernel subdivided them.
            seams = tuple(edge for edge,count in repeated.items()
                          if count==2 and edge.length>1.e-8 and edge not in original.edges())
            areas = tuple(native_face_area(patch) for patch in patches)
            if not math.isclose(math.fsum(areas),native_face_area(original),rel_tol=4.e-7,abs_tol=1.e-7):
                raise ValueError('The split regions no longer cover the original native face area.')
            yield PatchReview(owner,original,patches,areas,seams)


def _match_bounds(before, after, tolerance):
    a, b = before.bounding_box(), after.bounding_box()
    coords_a = tuple(a.min) + tuple(a.max)
    coords_b = tuple(b.min) + tuple(b.max)
    return all(abs(left-right) <= tolerance for left, right in zip(coords_a, coords_b, strict=True))


def same_patch_locus(before, after):
    """Use actual native face coincidence, not area or tree position alone."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
    from OCP.Standard import Standard_Failure
    from UI.model.prismatic_face_offset import _solid_boolean

    if before.is_same(after):
        return True
    tolerance = max(2.e-6, 1.e-9*before.bounding_box().size.length)
    if (before.geom_type != after.geom_type or len(before.edges()) != len(after.edges())
            or len(before.inner_wires()) != len(after.inner_wires())
            or not _match_bounds(before, after, tolerance)):
        return False
    try:
        target = native_face_area(before)
        if not math.isclose(native_face_area(after), target, rel_tol=5.e-8, abs_tol=tolerance**2):
            return False
        common = _solid_boolean(BRepAlgoAPI_Common, before, after)
        overlap = math.fsum(native_face_area(face) for face in common.faces())
        return math.isclose(overlap, target, rel_tol=5.e-8, abs_tol=tolerance**2)
    except (ValueError, RuntimeError, Standard_Failure):
        return False


def same_seam_locus(before, after):
    """Require one matching native edge for every reviewed edge."""
    from OCP.Standard import Standard_Failure
    from UI.model.split_face_tool_options import _shared_length

    if len(before) != len(after):
        return False
    remaining = list(after)
    for old in before:
        tolerance = max(2.e-6, 1.e-9*old.length)
        matches = []
        for i, current in enumerate(remaining):
            if (old.geom_type != current.geom_type or not _match_bounds(old, current, tolerance)
                    or not math.isclose(old.length, current.length, rel_tol=5.e-8, abs_tol=tolerance)):
                continue
            try:
                if old.is_same(current) or math.isclose(_shared_length(old, current), old.length,
                                                         rel_tol=5.e-8, abs_tol=tolerance):
                    matches.append(i)
            except (ValueError, RuntimeError, Standard_Failure):
                return False
        if len(matches) != 1:
            return False
        del remaining[matches[0]]
    return not remaining
