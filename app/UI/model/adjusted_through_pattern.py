"""One-sided Through All pattern tooling clipped exactly to the reviewed stock."""
from itertools import product
from math import isclose

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common

from UI.model.native_face_pattern import _FaceCoverage, _boolean, _pieces, _volume


def through_all_region(profile, axis, stock):
    """Use a native prism only as a tool and keep its contiguous in-stock region."""
    bounds = stock.bounding_box()
    corner_axes = zip(bounds.min, bounds.max, strict=True)
    origin = profile.center()
    farthest = max((cad.Vector(*point) - origin).dot(axis) for point in product(*corner_axes))
    if farthest <= 1.e-7:
        raise ValueError('The destination stock is not ahead of the adjusted opening.')
    margin = max(1.e-4, bounds.diagonal * 1.e-7)
    prism = cad.Solid.extrude(profile, axis * (farthest + margin))
    regions = _pieces(_boolean(BRepAlgoAPI_Common, stock, prism))
    if (len(regions) != 1 or not regions[0].is_valid or regions[0].volume <= 1.e-8
            or not _FaceCoverage(regions[0].faces()).covers(profile)):
        raise ValueError('Adjusted Through All needs one continuous cut starting at the entire opening.')
    return regions[0]


def validate_adjusted_material(actual, expected, label):
    """Compare exact volume intersections, not a few stations or a volume alone."""
    if not actual or not expected:
        raise ValueError(f'The original {label} has no supported Adjust material.')
    tool = actual[0] if len(actual) == 1 else cad.Part(actual)
    source = expected[0] if len(expected) == 1 else cad.Part(expected)
    common = _volume(_boolean(BRepAlgoAPI_Common, tool, source))
    if (not isclose(common, sum(tool.volume for tool in actual), rel_tol=1.e-7, abs_tol=1.e-8)
            or not isclose(common, sum(tool.volume for tool in expected), rel_tol=1.e-7, abs_tol=1.e-8)):
        raise ValueError(f'The original {label} does not exactly match the supported Adjust recipe.')
