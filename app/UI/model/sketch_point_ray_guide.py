"""Point-ray directions witnessed by earlier native geometry, not screen vectors."""
from collections.abc import Mapping
from dataclasses import dataclass

from UI.model.sketch_projection_direction import resolve_projection_direction,validate_projection_direction


POINT_RAY_GEOMETRY_GUIDE_ARCHIVE = 811


def validate_point_geometry_guide(reference):
    validate_projection_direction(reference)
    if 'axis' in reference:
        raise ValueError('Choose an earlier straight segment, straight edge or planar face normal.')


@dataclass(frozen=True)
class PointRayGeometryGuide:
    reference: dict
    results: Mapping
    body_names: Mapping

    def resolve(self):
        validate_point_geometry_guide(self.reference)
        return resolve_projection_direction(self.reference,self.results,self.body_names)
