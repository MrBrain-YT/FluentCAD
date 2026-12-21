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
