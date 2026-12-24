"""Reviewed native closest traces for finite analytic Split Face supports."""
import build123d as cad

from UI.model.project_to_surface import (
    closest_projection_of_circle,closest_projection_on_cone,closest_projection_on_sphere,
    closest_projection_on_trimmed_cylinder,closest_projection_arc_on_sector,
)
from UI.model.sketch_central_conic_sphere import closest_central_conic_on_sphere
from UI.model.sketch_cylinder_closest import closest_projection_of_oblique_segment
from UI.model.sketch_ellipse_cylinder_closest import closest_ellipse_on_cylinder
from UI.model.sketch_round_vector import complete_sphere
from UI.model.sketch_spline_cylinder_closest import closest_spline_on_cylinder
from UI.model.sketch_spline_polygon_closest import SPLINE_KINDS
from UI.model.sketch_trimmed_round_closest import closest_circle_on_radial_patch,closest_on_sphere_patch,closest_on_torus

CLOSEST_ROUND_CURVES_SPLIT='split_closest_round_curves'
CLOSEST_ROUND_CURVES_SPLIT_VERSION=365
CENTRAL_CONIC_SPHERE_SPLIT = 'split_sphere_central_conics'
CENTRAL_CONIC_SPHERE_SPLIT_VERSION = 596
MERIDIAN_SPLINE_SPLIT = 'split_meridian_splines'
MERIDIAN_SPLINE_SPLIT_VERSION = 415
EQUATORIAL_SPLINE_SPLIT = 'split_equatorial_splines'
EQUATORIAL_SPLINE_SPLIT_VERSION = 417
ROUND_CURVE_TARGETS=(cad.GeomType.CYLINDER,cad.GeomType.CONE,cad.GeomType.SPHERE,cad.GeomType.TORUS)


def central_conic_sphere_cutter(edge, face):
    """Project the full source onto the sphere without inventing a boundary cut."""
    return closest_central_conic_on_sphere(edge, face)


def closest_round_split_curve(edge,face):
    """Keep the original nearest-point meaning, not a projected curtain.

    Finite-clamp pieces that lie on the target perimeter are deliberately
    not interpreted as cuts: the caller verifies every full authored edge
    survives as a new internal seam using the native splitter history.
    """
    kind=face.geom_type
    source=edge.geom_type
    if kind==cad.GeomType.CYLINDER:
        if source in SPLINE_KINDS:
            return closest_spline_on_cylinder(edge,face)
        if source in (cad.GeomType.CIRCLE,cad.GeomType.ELLIPSE):
            return closest_ellipse_on_cylinder(edge,face,circle=source==cad.GeomType.CIRCLE)
        if source==cad.GeomType.LINE:
            try:
                return closest_projection_on_trimmed_cylinder(edge,face)
            except ValueError:
                try:
                    return closest_projection_arc_on_sector(edge,face)
                except ValueError:
                    return closest_projection_of_oblique_segment(edge,face)
    elif kind==cad.GeomType.CONE:
        if source==cad.GeomType.CIRCLE:
            return closest_circle_on_radial_patch(edge,face)
        if source==cad.GeomType.LINE:
            return closest_projection_on_cone(edge,face)
    elif kind==cad.GeomType.SPHERE and source in (cad.GeomType.LINE,cad.GeomType.CIRCLE):
        try:
            complete_sphere(face)
        except ValueError:
            return closest_on_sphere_patch(edge,face,circle=source==cad.GeomType.CIRCLE)
        return closest_projection_of_circle(edge,face) if source==cad.GeomType.CIRCLE else closest_projection_on_sphere(edge,face)
    elif kind==cad.GeomType.TORUS and source in (cad.GeomType.LINE,cad.GeomType.CIRCLE):
        return closest_on_torus(edge,face,circle=source==cad.GeomType.CIRCLE)
    raise ValueError('Choose a supported native curve for the selected round Split Face target.')
