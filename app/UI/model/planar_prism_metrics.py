"""B-rep integration for planar extrusion with native spline-boundary faces."""

import math

from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps

from UI.model.planar_spline_patch import PATCH_SPLINE_EDGES

_MEASURE_TOLERANCE = 1.e-8


def native_face_area(face):
    props = GProp_GProps()
    error = BRepGProp.SurfaceProperties_s(face.wrapped, props, _MEASURE_TOLERANCE)
    if not math.isfinite(error) or not 0. <= error <= _MEASURE_TOLERANCE:
        return math.nan
    return props.Mass()


def native_closed_volume(solid):
    props = GProp_GProps()
    # Fixed quadrature can give different estimates for a spline rim in
    # different planar UV frames. Integrate the actual closed surface
    # using adaptive Gauss-Kronrod, not its triangulation.
    error = BRepGProp.VolumePropertiesGK_s(solid.wrapped, props, _MEASURE_TOLERANCE,
                                         True, False, False, False, False)
    if not math.isfinite(error) or not 0. <= error <= _MEASURE_TOLERANCE:
        return math.nan
    return props.Mass()


def spline_boundary_used(face):
    return any(edge.geom_type in PATCH_SPLINE_EDGES for edge in face.edges())


def planar_prism_matches(face, solid, distance):
    if spline_boundary_used(face):
        measured = native_closed_volume(solid)
        expected = native_face_area(face) * abs(distance)
    else:
        measured = solid.volume
        expected = face.area * abs(distance)
    return (math.isfinite(measured) and math.isfinite(expected) and min(measured,expected) > 0.
            and math.isclose(measured,expected,rel_tol=1.e-7,abs_tol=1.e-9))
