"""Associative exact projection of named sketch geometry onto supported solid faces."""
from copy import deepcopy
import math
from uuid import uuid4

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common

from UI.model.conical_surface_offset import conical_sector
from UI.model.cylindrical_surface_offset import cylindrical_rectangle

from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.cone_window_section_links import (
    CONE_ENDPOINT_DONORS, CONE_WINDOW_SECTION, CONE_TWO_WINDOW_SECTION, CONE_WINDOW_LINK_MODES,
    CONE_CLIPPED_WINDOW_SECTION, CONE_CLIPPED_TWO_WINDOW_SECTION,
    cone_window_link_geometry, validate_cone_window_donors,
)
from UI.model.cylinder_two_window_section_links import (
    TWO_WINDOW_DONORS, TWO_WINDOW_PLATE_SECTION, TWO_WINDOW_SECTOR_SECTION, TWO_WINDOW_SECTION_MODES,
    two_window_link_geometry, validate_two_window_donors,
)
from UI.model.plate_clipped_section_links import (
    PLATE_CLIPPED_SECTOR_SECTION, PLATE_END_OWNERS, plate_clipped_link_geometry,
    validate_plate_end_owners,
)
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_projection_curves import sketch_curve_name
from UI.model.sketch_cylinder_closest import CLOSEST_SPATIAL_CYLINDER, closest_projection_of_oblique_segment
from UI.model.sketch_piecewise_cone_closest import (
    PIECEWISE_CONE_CLOSEST, PIECEWISE_CONE_MAX_PIECES, closest_piecewise_cone,
)
from UI.model.sketch_piecewise_sphere_closest import (
    PIECEWISE_SPHERE_CLOSEST, PIECEWISE_SPHERE_MAX_PIECES, closest_piecewise_sphere,
)
from UI.model.sketch_piecewise_torus_closest import (
    PIECEWISE_TORUS_ARC_CLOSEST, PIECEWISE_TORUS_CLOSEST, PIECEWISE_TORUS_MAX_PIECES,
    closest_piecewise_torus, closest_piecewise_torus_arc,
)
from UI.model.sketch_piecewise_cylinder_closest import (
    PIECEWISE_CYLINDER_CLOSEST, PIECEWISE_CYLINDER_ROLES, closest_piecewise_cylinder,
)
from UI.model.sketch_tilted_ellipse_cylinder import (
    TILTED_ELLIPSE_CYLINDER_CLOSEST, closest_tilted_ellipse_on_cylinder, qualifies_tilted_ellipse_cylinder,
    TILTED_ELLIPSE_CYLINDER_SECTOR_CLOSEST,
    TILTED_ELLIPSE_SECTOR_SIDE_CLOSEST, TILTED_ELLIPSE_SECTOR_SIDE_TYPES,
    closest_tilted_ellipse_sector_side, qualifies_tilted_ellipse_sector_side,
    TILTED_ELLIPSE_SECTOR_BOTH_SIDES_CLOSEST, TILTED_ELLIPSE_SECTOR_CLIPPED_MODES,
    closest_tilted_ellipse_sector_both_sides,
    TILTED_ELLIPSE_CYLINDER_RIMS_CLOSEST, TILTED_ELLIPSE_RIM_TYPES, TILTED_ELLIPSE_RIM_MAX_PIECES,
    closest_tilted_ellipse_cylinder_rims, qualifies_tilted_ellipse_cylinder_rims,
    TILTED_CLOSED_ELLIPSE_CYLINDER_RIMS_CLOSEST, TILTED_ELLIPSE_MIXED_CYLINDER_MODES,
    closest_tilted_closed_ellipse_cylinder_rims,
    TILTED_ELLIPSE_SECTOR_AXIAL_RIMS_CLOSEST, closest_tilted_ellipse_sector_axial_rims,
    TILTED_ELLIPSE_SECTOR_CORNERS_CLOSEST, TILTED_SECTOR_CORNER_ROLES, TILTED_SECTOR_COMBINED_TYPES,
    TILTED_SECTOR_COMBINED_MAX_PIECES, closest_tilted_ellipse_sector_corners, qualifies_tilted_ellipse_sector_corners,
    TILTED_ELLIPSE_SINGLE_RIM_MODES, closest_tilted_ellipse_single_rim, tilted_ellipse_single_rim_mode,
)
from UI.model.sketch_ellipse_cylinder_closest import (
    ECCENTRIC_CIRCLE_CYLINDER_CLOSEST, ELLIPTICAL_CYLINDER_CLOSEST, closest_ellipse_on_cylinder,
    ELLIPTICAL_CYLINDER_COVERAGE, CIRCULAR_CYLINDER_COVERAGE, CONIC_CYLINDER_COVERAGE_MODES,
    ELLIPTICAL_SECTOR_COVERAGE, CIRCULAR_SECTOR_COVERAGE, CONIC_SECTOR_COVERAGE_MODES,
    ConicAzimuthUncertain, closest_conic_coverage_on_cylinder,
)
from UI.model.sketch_round_vector import (
    VECTOR_CYLINDER_MODES, VECTOR_SPHERE_MODES as FULL_VECTOR_SPHERE_MODES, complete_sphere as _complete_sphere,
    project_line_along_vector_to_cylinder, project_line_along_vector_to_sphere,
)
from UI.model.cylinder_axial_projection_link import (
    CYLINDER_AXIAL_RIM_WITNESS, pin_cylinder_axial_rims, prove_cylinder_axial_rims, validate_axial_rim_witness,
)
from UI.model.cylinder_arc_clamp_link import (
    CYLINDER_ARC_CLAMP_MODE, CYLINDER_ARC_CLAMP_WITNESS, pin_cylinder_arc_clamp,
    replay_cylinder_arc_clamp, validate_cylinder_arc_clamp_witness,
)
from UI.model.sketch_trimmed_round_closest import (
    closest_angular_clamped_cylinder_arc,
    CONE_PATCH_CIRCLE_CLOSEST, CYLINDER_PATCH_CIRCLE_CLOSEST, SPHERE_PATCH_CIRCLE_CLOSEST, SPHERE_PATCH_LINE_CLOSEST,
    TORUS_CIRCLE_CLOSEST, TORUS_LINE_CLOSEST, VECTOR_PATCH_SPHERE_MODES, closest_circle_on_radial_patch,
    closest_on_sphere_patch, closest_on_torus, vector_on_sphere_patch,
)
from UI.model.sketch_surface_intersections import (
    CURTAIN_KINDS, FREEFORM_SECTION_KINDS, GENERATED_SECTION_KINDS, PLANAR_CURVE_KINDS, intersect_sketch_curtain, intersect_sketch_curtain_pieces,
    intersect_trimmed_faces, intersect_two_sketch_curves, project_curve_to_plane,
)
from UI.model.sketch_intersection_groups import (
    group_section_pieces, has_nested_section_topology, section_topology_record, validate_section_topology,
)

from UI.model.cone_line_projection import VECTOR_CONE_MODES, project_line_along_vector_to_cone
from UI.model.sketch_rectangle_closest import PLANAR_RECTANGLE_CLOSEST, nearest_segment_on_rectangle
from UI.model.sketch_disk_closest import PLANAR_DISK_CLOSEST, nearest_segment_on_disk
from UI.model.sketch_elliptic_disk_closest import (
    ELLIPTIC_CLOSEST_MODES, PLANAR_ELLIPTIC_DISK_CLOSEST, PLANAR_ELLIPTIC_OPENINGS_CLOSEST,
    PLANAR_ELLIPTIC_CONIC_OPENINGS_CLOSEST,
    ellipse_boundary_roles, nearest_segment_on_elliptic_disk, valid_elliptic_roles,
)
from UI.model.sketch_convex_closest import PLANAR_CONVEX_CLOSEST, nearest_segment_on_convex_polygon
from UI.model.sketch_conic_polygon_closest import PLANAR_CONIC_CONVEX_CLOSEST,nearest_conic_on_convex_polygon
from UI.model.sketch_conic_pierced_region import PLANAR_CONIC_PIERCED_CLOSEST, nearest_conic_on_pierced_polygon
from UI.model.sketch_conic_region_closest import PLANAR_CONIC_REGION_CLOSEST, nearest_conic_on_polygon_region
from UI.model.sketch_conic_round_closest import (PLANAR_CONIC_ROUND_MODES,PLANAR_CONIC_DISK_CLOSEST,PLANAR_CONIC_ANNULUS_CLOSEST,nearest_conic_on_round_face)
from UI.model.sketch_spline_elliptic_circular_rim import (
    PLANAR_SPLINE_ELLIPTIC_RIM_CLOSEST, elliptic_spline_circular_rim_projection, valid_elliptic_spline_rim_witness,
)
from UI.model.sketch_spline_elliptic_knot_rim import (
    PLANAR_SPLINE_ELLIPTIC_KNOT_RIM_CLOSEST, elliptic_spline_knot_rim_projection,
    valid_elliptic_spline_knot_rim_witness,
)
from UI.model.sketch_spline_elliptic_multi_rim import (
    PLANAR_SPLINE_ELLIPTIC_MULTI_RIM_CLOSEST, elliptic_spline_multiple_rims_projection,
    valid_elliptic_spline_multi_rim_witness,
)
from UI.model.sketch_spline_elliptic_two_endpoint_rims import (
    PLANAR_SPLINE_ELLIPTIC_TWO_ENDPOINT_RIMS_CLOSEST, elliptic_spline_two_endpoint_rims_projection,
    valid_elliptic_spline_two_endpoint_rims_witness,
    PLANAR_SPLINE_ELLIPTIC_SHARED_ENDPOINT_RIM_CLOSEST, elliptic_spline_shared_endpoint_rim_projection,
    valid_elliptic_spline_shared_endpoint_rim_witness,
)
from UI.model.sketch_spline_elliptic_endpoint_rim import (
    PLANAR_SPLINE_ELLIPTIC_ENDPOINT_RIM_CLOSEST, elliptic_spline_endpoint_rim_projection,
    valid_elliptic_spline_endpoint_rim_witness,
)
from UI.model.sketch_spline_elliptic_inside_rim import (
    PLANAR_SPLINE_ELLIPTIC_INSIDE_RIM_CLOSEST, elliptic_spline_inside_rim_projection,
    valid_elliptic_spline_inside_rim_witness,
)
from UI.model.sketch_spline_elliptic_closest import (
    ELLIPTIC_SPLINE_WITNESS, PLANAR_SPLINE_ELLIPTIC_CLOSEST, elliptic_spline_projection,
    is_elliptic_spline_support, valid_elliptic_spline_witness,
)
from UI.model.sketch_spline_polygon_closest import PLANAR_SPLINE_CONVEX_CLOSEST,SPLINE_KINDS,nearest_spline_on_convex_polygon
from UI.model.sketch_eccentric_planar_region import (
    ECCENTRIC_CONIC_CLOSEST, ECCENTRIC_PLANAR_MODES, ECCENTRIC_SEGMENT_CLOSEST,
    ECCENTRIC_SPLINE_CLOSEST, eccentric_boundary_roles, has_eccentric_planar_openings, validated_circular_roles,
)
from UI.model.sketch_segment_pierced_region import PLANAR_SEGMENT_PIERCED_CLOSEST, nearest_segment_on_pierced_polygon
from UI.model.sketch_spline_pierced_region import (
    PLANAR_SPLINE_PIERCED_CLOSEST, has_circular_opening, nearest_spline_on_pierced_polygon, polygonal_opening_roles,
)
from UI.model.sketch_spline_region_closest import PLANAR_SPLINE_REGION_CLOSEST, nearest_spline_on_polygon_region
from UI.model.sketch_spline_cylinder_closest import (
    SPLINE_CYLINDER_CLOSEST, SPLINE_CYLINDER_COVERAGE, SPLINE_SECTOR_COVERAGE, TRANSVERSE_SPLINE_CYLINDER_MODES,
    SplineAzimuthReversal, closest_spline_coverage_on_cylinder, closest_spline_on_cylinder,
)
from UI.model.sketch_cylinder_spatial_spline import (
    CYLINDER_SPATIAL_SPLINE_CLOSEST, CYLINDER_SPATIAL_SPLINE_CLAMP, CYLINDER_SPATIAL_SPLINE_CLAMP_TYPES,
    CYLINDER_SPATIAL_SPLINE_TWO_RIMS, CYLINDER_SPATIAL_SPLINE_MIXED_MODES,
    CYLINDER_SPATIAL_SPLINE_SIDE, CYLINDER_SPATIAL_SPLINE_TWO_SIDES, CYLINDER_SPATIAL_SPLINE_SIDE_TYPES, matches_cylinder_spatial_side,
    CYLINDER_SPATIAL_SPLINE_SIDE_RIM, matches_cylinder_spatial_side_rim,
    CYLINDER_SPATIAL_SPLINE_CORNER, matches_cylinder_spatial_corner, nearest_spatial_spline_with_corner,
    CYLINDER_SPATIAL_SPLINE_TWO_CORNERS, matches_cylinder_spatial_two_corners, nearest_spatial_spline_with_two_corners,
    CYLINDER_SPATIAL_SPLINE_CORNER_TWO_SIDES, matches_cylinder_spatial_corner_two_sides,
    nearest_spatial_spline_with_corner_two_sides,
    CYLINDER_SPATIAL_SPLINE_CORNER_TWO_RIMS, matches_cylinder_spatial_corner_two_rims,
    nearest_spatial_spline_with_corner_two_rims,
    CYLINDER_WEIGHTED_SPATIAL_SPLINE, CYLINDER_SPATIAL_SPLINE_INTERIOR_MODES,
    CYLINDER_WEIGHTED_SPATIAL_CLAMP, CYLINDER_WEIGHTED_SPATIAL_TWO_RIMS,
    CYLINDER_WEIGHTED_SPATIAL_SIDE, CYLINDER_WEIGHTED_SPATIAL_TWO_SIDES,
    matches_weighted_spatial_side, nearest_weighted_spatial_spline_with_side,
    CYLINDER_WEIGHTED_SPATIAL_SIDE_RIM, matches_weighted_spatial_side_rim,
    nearest_weighted_spatial_spline_with_side_rim,
    CYLINDER_WEIGHTED_SPATIAL_CORNER, matches_weighted_spatial_corner, nearest_weighted_spatial_spline_with_corner,
    CYLINDER_CORNER_MODES, CYLINDER_TWO_CORNER_MODES, CYLINDER_CORNER_OPPOSITE_SIDE_MODES,
    CYLINDER_CORNER_OPPOSITE_RIM_MODES, CYLINDER_WEIGHTED_EXTENDED_CORNER_MODES,
    weighted_extended_corner_mode, nearest_weighted_spatial_spline_with_extended_corner,
    matches_weighted_spatial_clamp, nearest_weighted_spatial_spline_with_rim,
    matches_weighted_spatial_spline, nearest_weighted_spatial_spline_on_cylinder,
    matches_cylinder_spatial_clamp, matches_cylinder_spatial_spline, nearest_spatial_spline_on_cylinder,
    nearest_spatial_spline_with_rim, nearest_spatial_spline_with_side, nearest_spatial_spline_with_side_rim,
)
from UI.model.sketch_spline_cylinder_side import (
    SPLINE_CYLINDER_GENERATOR_MODES, cylinder_spline_generator_mode, nearest_spline_on_cylinder_generator,
)
from UI.model.sketch_spline_cylinder_rim import (
    SPLINE_CYLINDER_RIM_MODES, cylinder_rim_spline_mode, nearest_spline_on_cylinder_rim,
)
from UI.model.sketch_spline_meridian_closest import (
    MERIDIAN_RIM_SPLINE_MODES_BY_KIND, MERIDIAN_RIM_SPLINE_ROLES, TORUS_MERIDIAN_CLAMP,
    closest_spline_on_sphere_latitude_rims, closest_spline_on_torus_minor_rims, meridian_rim_clamp_mode,
    EQUATORIAL_SECTOR_MODES, EQUATORIAL_SECTOR_MODES_BY_KIND, EQUATORIAL_SECTOR_ROLES,
    MERIDIAN_SPLINE_MODES_BY_KIND, PARALLEL_SPLINE_MODES, PARALLEL_SPLINE_MODES_BY_KIND, ROUND_SPLINE_MODES,
    SECTOR_SPLINE_MODES, SECTOR_SPLINE_MODES_BY_KIND, SECTOR_SPLINE_ROLES,
    TOROIDAL_EQUATORIAL_RINGS, TOROIDAL_EQUATORIAL_ROLES,
    closest_spline_on_round_meridian, closest_spline_on_round_parallel, equatorial_round_spline,
    closest_equatorial_spline_on_sector, equatorial_sector_spline_mode, closest_spline_on_sector_side,
    sector_spline_side_mode, transverse_cylinder_spline,
)
from UI.model.sketch_spline_round_closest import (PLANAR_SPLINE_ROUND_MODES,PLANAR_SPLINE_DISK_CLOSEST,PLANAR_SPLINE_ANNULUS_CLOSEST,nearest_spline_on_round_face)
from UI.model.sketch_planar_vertex_projection import (
    PLANAR_VERTEX_CLOSEST, pin_projection_vertex, resolve_projection_vertex, valid_projection_vertex,
)
from UI.model.sketch_rational_bspline_ray import RATIONAL_BSPLINE_RAY_OPENINGS,valid_ray_opening_count
from UI.model.sketch_rational_bspline_point_projection import (
    MULTI_RECTANGULAR_BSPLINE_OPENINGS, MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_MODES,
    multi_opened_rectangular_rational_bspline_point_domain,
)
from UI.model.sketch_chamfered_bspline_point_projection import (
    CHAMFERED_BSPLINE_POINT_TRIM, CHAMFERED_RATIONAL_BSPLINE_POINT_MODES,
    chamfered_rational_bspline_point_trim, validate_chamfered_bspline_point_trim,
    OPENED_CHAMFERED_BSPLINE_TRIM, OPENED_CHAMFERED_BSPLINE_POINT_MODES,
    opened_chamfered_bspline_trim, validate_opened_chamfered_bspline_trim,
)
from UI.model.sketch_chamfered_bspline_ray import CHAMFERED_BSPLINE_RAY_MODES, OPENED_CHAMFERED_BSPLINE_RAY_MODES
from UI.model.sketch_point_ray_guide import PointRayGeometryGuide, validate_point_geometry_guide
from UI.model.sketch_rational_ray_recipes import (
    BEZIER_RAY_RECIPE,BSPLINE_RAY_RECIPE,MULTI_RECTANGULAR_BSPLINE_RAY_RECIPE,CHAMFERED_BSPLINE_RAY_RECIPE,
    OPENED_CHAMFERED_BSPLINE_RAY_RECIPE, RATIONAL_SURFACE_RAY_AXIS_MODES,RATIONAL_SURFACE_RAY_MODES,RAY_RECIPE_BY_MODE,
    SPHERICAL_RAY_RECIPE,CYLINDRICAL_RAY_RECIPE,CYLINDRICAL_OPENING_RAY_RECIPE,
    CONICAL_RAY_RECIPE,CONICAL_OPENING_RAY_RECIPE,CONICAL_TWO_OPENING_RAY_RECIPE,TOROIDAL_RAY_RECIPE,
)
from UI.model.sketch_round_vertex_projection import (
    BEZIER_VERTEX_CLOSEST, CURVED_VERTEX_CLOSEST_MODES, ROUND_VERTEX_FAMILY, VERTEX_CLOSEST_MODES,
    RATIONAL_BEZIER_VERTEX_CLOSEST, RATIONAL_BSPLINE_VERTEX_CLOSEST, OPENED_RATIONAL_BSPLINE_VERTEX_CLOSEST,
    OPENED_RECTANGULAR_RATIONAL_BSPLINE_VERTEX_CLOSEST, MULTI_OPENED_RECTANGULAR_BSPLINE_VERTEX_CLOSEST,
    CHAMFERED_RATIONAL_BSPLINE_VERTEX_CLOSEST, OPENED_CHAMFERED_BSPLINE_VERTEX_CLOSEST,
    curved_vertex_link_family, round_vertex_family,
)
from UI.model.sketch_round_point_recipe import (
    CONICAL_OPENING_POINT_RECIPE, CONICAL_TWO_OPENING_POINT_RECIPE, CYLINDRICAL_OPENING_POINT_RECIPE,
    BEZIER_POINT_RECIPE, CONICAL_POINT_RECIPE, CYLINDRICAL_POINT_RECIPE, RECTANGULAR_BEZIER_POINT_RECIPE,
    RATIONAL_BEZIER_POINT_RECIPE, RECTANGULAR_RATIONAL_BEZIER_POINT_RECIPE, RATIONAL_BSPLINE_POINT_RECIPE,
    RECTANGULAR_RATIONAL_BSPLINE_POINT_RECIPE, OPENED_RATIONAL_BSPLINE_POINT_RECIPE,
    DOUBLE_OPENED_RATIONAL_BSPLINE_POINT_RECIPE, MULTI_OPENED_RATIONAL_BSPLINE_POINT_RECIPE,
    OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_RECIPE, MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_RECIPE,
    CHAMFERED_RATIONAL_BSPLINE_POINT_RECIPE, OPENED_CHAMFERED_BSPLINE_POINT_RECIPE,
    ROUND_POINT_MODES, ROUND_POINT_RECIPE_BY_MODE,
    SPHERICAL_PATCH_POINT_RECIPE, SPHERICAL_POINT_RECIPE, SPHERICAL_POLAR_PATCH_POINT_RECIPE,
    SPHERICAL_SECTOR_POINT_RECIPE, TOROIDAL_POINT_RECIPE,
)
from UI.model.sketch_planar_point_projection import (
    DATUM_POINT_KIND, PLANAR_DATUM_POINT_CLOSEST, PLANAR_POINT_CLOSEST, PLANAR_POINT_MODES,
    PLANAR_GEOMETRY_VECTOR_MODES, PLANAR_POINT_AXIS_VECTOR, PLANAR_POINT_GEOMETRY_VECTOR,
    PLANAR_POINT_VECTOR, PLANAR_POINT_VECTOR_MODES, PLANAR_VERTEX_GEOMETRY_VECTOR, POINT_KIND,
    PlanarPointConstructionDirection, PlanarPointRayMiss, closest_planar_point, directed_planar_point, named_planar_source_point,
    native_datum_source_point, valid_point_name, validate_planar_point_direction,
)
from UI.model.sketch_toroidal_point_projection import (
    TOROIDAL_POINT_REGION, TOROIDAL_POINT_REGIONS, toroidal_point_region,
)
from UI.model.sketch_planar_round_point import (
    PLANAR_ROUND_POINT_REGION, PLANAR_ROUND_POINT_REGIONS, closest_planar_round_point,
    directed_planar_round_point, planar_round_point_kind,
)
from UI.model.sketch_planar_spline_boundary_path import (
    PLANAR_SPLINE_BOUNDARY_WITNESS, native_spline_boundary_geometry, validate_planar_spline_boundary_witness,
)
from UI.model.sketch_planar_native_closest import (
    PLANAR_NATIVE_CLOSEST_REGION, closest_native_planar_point, has_native_planar_closest_trim,
    native_planar_closest_region, parse_native_planar_closest_region,
)
from UI.model.sketch_planar_native_ray import (
    PLANAR_NATIVE_RAY_REGION, directed_native_planar_point, has_native_planar_ray_trim,
    native_planar_ray_region, parse_native_planar_ray_region,
)
from UI.model.sketch_planar_elliptic_point import (
    PLANAR_ELLIPTIC_POINT_REGION, closest_planar_elliptic_point, directed_planar_elliptic_point,
    planar_elliptic_point_region, valid_elliptic_point_region,
)
from UI.model.sketch_polygon_closest import PLANAR_POLYGON_CLOSEST, nearest_segment_on_polygon_region
from UI.model.sketch_annulus_closest import PLANAR_ANNULUS_CLOSEST, nearest_segment_on_annulus
from UI.model.exact_spline_section import (
    EXACT_AFFINE_CURTAIN, EXACT_WEIGHTED_CURTAIN, EXACT_SPLINE_CURTAIN_MODES, exact_line_curtain_section,
    exact_opened_line_curtain_section,
)
from UI.model.exact_spline_plane_section import (
    EXACT_SPLINE_FACE_PAIR_MODES, EXACT_SPLINE_REGION_PAIR_MODES, EXACT_WEIGHTED_PAIR_MODES,
    exact_plane_spline_face_pair, exact_spline_pair_mode,
)
from UI.model.exact_spline_section_openings import (
    EXACT_OPENED_AFFINE_CURTAIN, EXACT_OPENED_WEIGHTED_CURTAIN, EXACT_OPENED_CURTAIN_MODES,
)
from UI.model.spline_iso_vector import (
    AFFINE_SPLINE_VECTOR_MODES, RATIONAL_SPLINE_VECTOR_ARCHIVE, RATIONAL_SPLINE_VECTOR_MODE,
    SPLINE_ISO_VECTOR_ARCHIVE, SPLINE_ISO_VECTOR_MODE, WEIGHTED_CHART_VECTOR_ARCHIVE, WEIGHTED_CHART_VECTOR_MODE,
    CONIC_AFFINE_VECTOR_MODE, CONIC_SPLINE_VECTOR_ARCHIVE, CONIC_SPLINE_VECTOR_MODES, CONIC_WEIGHTED_VECTOR_MODE,
    HOLED_AFFINE_SPLINE_MODE, HOLED_SPLINE_VECTOR_MODES, HOLED_WEIGHTED_SPLINE_MODE,
    RATIONAL_REPLAY_VECTOR_MODES, SPLINE_CONIC_KINDS, project_line_to_spline_iso, rational_spline_source,
    weighted_spline_target,
)
from UI.model.sketch_projection_support import (
    is_independent_surface_support, projection_support_faces, reference_support_identity,
    resolve_surface_support_reference, surface_support_reference, valid_surface_support_reference,
)

from UI.model.sketch_projection_direction import (
    PROJECTION_DIRECTION_REFERENCE, resolve_projection_direction, validate_projection_direction,
)


PROJECT_SURFACE = 'project_surface'
PARALLEL_CURVE_MODES = ('normal_curve', 'vector_curve')
ANALYTIC_INTERSECTION_MODES = ('intersection', 'intersection_cylinder', 'intersection_sphere', 'intersection_cone')
_CURTAIN_TARGET_MODES = {kind: 'curtain_' + kind.name.lower() for kind in CURTAIN_KINDS}
CURTAIN_MODES = tuple(_CURTAIN_TARGET_MODES.values())
from UI.model.exact_affine_sketch_section import (
    EXACT_AFFINE_SKETCH_SECTION, EXACT_COMPOSED_SKETCH_SECTION, EXACT_REDUCED_SKETCH_SECTION, EXACT_EXTRUDED_FACE_SECTION,
    EXACT_COMPOSED_EXTRUDED_SECTION, EXACT_NATIVE_CHART_EXTRUDED_SECTION, EXACT_REDUCED_EXTRUDED_SECTION,
    EXACT_ROUND_SLOT_EXTRUDED_SECTION, EXACT_STATION_EXTRUDED_MODES, SketchRoundSlotRequired,
    EXACT_STATION_SKETCH_MODES, SketchNativeChartRequired, SketchStationAdvanceError, SketchStationLawMismatch,
    exact_affine_sketch_intersection,
    exact_extruded_face_intersection,
)

from UI.model.spline_section_outer_chamfer import (
    SPLINE_SECTION_OUTER_CHAMFER, SPLINE_SECTION_OUTER_CHAMFER_LOST,
    spline_pair_outer_chamfers, validate_spline_pair_outer_chamfers,
)
from UI.model.spline_section_endpoint_owners import (
    SPLINE_SECTION_ENDPOINT_LOST, SPLINE_SECTION_ENDPOINT_OWNERS, directed_spline_endpoint_owners,
    validate_spline_section_endpoint_owners,
)
from UI.model.spline_section_boundary_identity import (
    SPLINE_SECTION_BOUNDARY_IDENTITY, SPLINE_SECTION_BOUNDARY_LOST, bounded_spline_pair_identity,
    validate_bounded_spline_pair_identity,
)
from UI.model.exact_spline_spline_section import (
    EXACT_SPLINE_SPLINE_SECTION, EXACT_SPLINE_SPLINE_V_SECTION,
    EXACT_SPLINE_SPLINE_U_SEAM, EXACT_SPLINE_SPLINE_V_SEAM, EXACT_SPLINE_SPLINE_MIXED, SPLINE_SPLINE_SEAM_MODES,
    EXACT_WEIGHTED_SPLINE_SPLINE_V, WEIGHTED_SPLINE_SPLINE_MODES,
    EXACT_DISTINCT_WEIGHT_SPLINE_V, DISTINCT_WEIGHT_SPLINE_MODES, MIXED_WEIGHT_SPLINE_RECIPES,
    WEIGHTED_SPLINE_AXIS_SWITCH, WEIGHTED_SPLINE_SEAM_MODES, WEIGHTED_SPLINE_U_SEAM, WEIGHTED_SPLINE_V_SEAM,
    SPLINE_SPLINE_SECTION_MODES, SplineSectionAxisError, SplineSectionSeamError, exact_spline_spline_sections,
)

from UI.model.exact_multi_reversing_sketch_section import (
    EXACT_MULTI_PROJECTIVE_SKETCH_SECTION, EXACT_MULTI_REVERSING_SKETCH_SECTION,
    exact_multi_projective_sketch_intersection, exact_multi_reversing_sketch_intersection, multi_reversing_sketch_witness,
    valid_multi_reversing_sketch_roles,
)
from UI.model.exact_paired_reversing_sketch_section import (
    AlignedReversingKnotRequired, EXACT_ALIGNED_REVERSING_SKETCH_SECTION, EXACT_ALIGNED_PROJECTIVE_SKETCH_SECTION,
    EXACT_PAIRED_REVERSING_SKETCH_SECTION, EXACT_PIECEWISE_PROJECTIVE_SKETCH_SECTION, REVERSING_SKETCH_MODES,
    exact_paired_reversing_sketch_intersection, paired_reversing_sketch_witness,
    reversing_sketch_mode, valid_paired_reversing_sketch_roles,
)
from UI.model.exact_piecewise_projective_sketch_section import (
    GUIDE_STATION_LAWS, exact_piecewise_projective_sketch_intersection, valid_piecewise_projective_witness,
)
from UI.model.exact_projective_reversing_sketch_section import (
    EXACT_PROJECTIVE_REVERSING_SKETCH_SECTION, exact_projective_reversing_sketch_intersection,
)
from UI.model.exact_reversing_sketch_section import (
    EXACT_REVERSING_SKETCH_SECTION, exact_reversing_sketch_intersection,
    reversing_sketch_witness, valid_reversing_sketch_roles,
)
from UI.model.tracked_two_sketch_sections import (
    TRACKED_TWO_SKETCH_SECTION, ordered_two_sketch_sections, valid_tracked_two_sketch_roles,
)
from UI.model.exact_matched_conic_sketch_section import (
    EXACT_MATCHED_CONIC_SKETCH_SECTION, exact_matched_conic_sketch_sections, is_open_conic_pair, valid_matched_conic_roles,
    EXACT_MATCHED_CLOSED_CONIC_SKETCH_SECTION, exact_matched_closed_conic_sketch_sections, is_closed_conic_pair,
    valid_matched_closed_conic_roles,
    EXACT_MATCHED_MIXED_CONIC_SKETCH_SECTION, exact_matched_mixed_conic_sketch_sections, is_mixed_periodic_conic_pair,
    valid_matched_mixed_conic_roles,
)
from UI.model.exact_open_conic_sketch_section import (
    EXACT_OPEN_CONIC_ARC_SECTION, EXACT_OPEN_CONIC_RAIL_SECTION, exact_open_conic_sketch_rails,
    is_open_conic_line_pair, open_conic_line_defines_rails, ordered_open_conic_sketch_arcs,
    valid_open_conic_arc_roles, valid_open_conic_rail_roles,
)
from UI.model.exact_closed_conic_sketch_section import (
    EXACT_CLOSED_CONIC_RAIL_SECTION, EXACT_CLOSED_CONIC_SKETCH_SECTION,
    exact_closed_conic_sketch_intersection, exact_closed_conic_sketch_mode, exact_closed_conic_sketch_rails,
)

from UI.model.exact_periodic_spline_line_section import (
    EXACT_PERIODIC_SPLINE_LINE_SECTION, EXACT_PERIODIC_SPLINE_RAIL_SECTION,
    exact_periodic_spline_line_mode, exact_periodic_spline_line_section, exact_periodic_spline_rail_section,
)
from UI.model.exact_spline_line_sketch_section import (
    EXACT_SPLINE_LINE_RAIL_SECTION, EXACT_SPLINE_LINE_SKETCH_SECTION, exact_spline_line_sketch_intersection,
    exact_spline_line_sketch_rails, is_open_spline_line_pair, spline_line_sketch_defines_rails,
)

SKETCH_PAIR = 'curtain_sketch'
SKETCH_PAIR_GROUP = 'curtain_sketch_group'
FACE_PAIR_GROUP = 'section_face_pair'
from UI.model.tracked_generic_cylinder_rails import (
    TRACKED_GENERIC_CYLINDER_RAILS, TOPOLOGY as TRACKED_GENERIC_CYLINDER_TOPOLOGY,
    tracked_generic_rail_geometry, valid_tracked_rail_order,
)
from UI.model.tracked_generic_spherical_arcs import (
    SPHERICAL_ARC_MISMATCH, TRACKED_GENERIC_SPHERICAL_ARCS, tracked_spherical_arc_geometry,
    tracked_spherical_topology, valid_tracked_spherical_order,
)
from UI.model.spherical_seam_normalization import SPHERICAL_SEAM_NORMALIZED_ARCS, normalized_spherical_arc_geometry

from UI.model.native_section_owner_references import reference_kind
from UI.model.tracked_generic_trim_sections import (
    GENERIC_TRIM_ENDPOINTS, GENERIC_TRIM_LOST, GENERIC_ROUND_OPENING_WITNESSES, GENERIC_TRIM_PLATE_ELLIPSE, TRACKED_GENERIC_TRIM,
    SectionOperand, tracked_trim_geometry, tracked_plate_ellipse_geometry, validate_round_opening_witnesses,
    tracked_trim_scope, valid_tracked_trim_layout, validate_generic_trim_endpoints,
)

from UI.model.tracked_physical_open_sections import (
    TRACKED_PHYSICAL_OPEN_SECTION, PHYSICAL_OPEN_LOST, open_section_scope,
    tracked_physical_open_geometry, validate_physical_open_link,
)

from UI.model.tracked_physical_seam_sections import (
    TRACKED_PHYSICAL_SEAM_SECTION, PHYSICAL_SEAM_LOST, PHYSICAL_SEAM_JOINS,
    tracked_physical_seam_geometry, validate_physical_seam_link,
)

from UI.model.exact_revolution_plane_section import (
    EXACT_REVOLUTION_PLANE_SECTION, REVOLUTION_SECTION_LOST,
    validate_revolution_section_link, exact_revolution_link_geometry,
)

from UI.model.tracked_closed_revolution_section import (
    TRACKED_CLOSED_REVOLUTION_SECTION,CLOSED_REVOLUTION_LOST,CLOSED_REVOLUTION_ANCHOR,
    closed_revolution_scope,tracked_closed_revolution_geometry,validate_closed_revolution_link,
)

from UI.model.tracked_convex_interior_section import (
    TRACKED_CONVEX_INTERIOR_SECTION, CONVEX_INTERIOR_LOST, CONVEX_OPERAND,
    convex_interior_scope, convex_interior_geometry, validate_convex_interior_link,
    TRACKED_CONVEX_GRAPH_SECTION, CONVEX_GRAPH_ALIGNMENT, CONVEX_GRAPH_LOST,
    convex_graph_scope, convex_graph_geometry, validate_convex_graph_link,
)

from UI.model.tracked_partitioned_interior_section import (
    TRACKED_PARTITIONED_INTERIOR_SECTION, PARTITIONED_CHART, PARTITIONED_INTERIOR_LOST,
    partitioned_scope, partitioned_geometry, validate_partitioned_link,
)

_GENERIC_FACE_PAIR_MODES = (EXACT_REVOLUTION_PLANE_SECTION, FACE_PAIR_GROUP, TRACKED_GENERIC_CYLINDER_RAILS, TRACKED_GENERIC_SPHERICAL_ARCS,
                            TRACKED_GENERIC_TRIM, TRACKED_PHYSICAL_OPEN_SECTION, TRACKED_PHYSICAL_SEAM_SECTION, TRACKED_CLOSED_REVOLUTION_SECTION, TRACKED_CONVEX_INTERIOR_SECTION, TRACKED_CONVEX_GRAPH_SECTION, TRACKED_PARTITIONED_INTERIOR_SECTION)
from UI.model.exact_cylinder_rail_section import CYLINDER_RAIL_SECTION, exact_cylinder_rails, valid_rail_roles
from UI.model.exact_coaxial_round_section import (
    COAXIAL_ROUND_SECTION, exact_coaxial_round_sections, valid_circular_section_roles,
)
from UI.model.exact_toroidal_round_section import (
    TOROIDAL_ROUND_SECTION, exact_toroidal_round_sections, valid_toroidal_section_roles,
)
from UI.model.exact_conic_rail_section import CONIC_RAIL_SECTION, exact_conic_rails, valid_conic_rail_roles
from UI.model.exact_cone_plane_ellipse import (
    CONE_PLANE_ELLIPSE_SECTION, exact_cone_plane_ellipses, valid_cone_plane_ellipse_roles,
)
from UI.model.exact_cylinder_opening_plane_section import (
    CYLINDER_OPENING_PLANE_SECTION, exact_cylinder_opening_plane_sections, valid_cylinder_opening_plane_roles,
    CYLINDER_SECTOR_OPENING_PLANE_SECTION, CylinderSectorPlateClearance, exact_cylinder_sector_opening_plane_sections,
    valid_cylinder_sector_opening_plane_roles,
)
from UI.model.exact_cylinder_plane_section import (
    CYLINDER_PLANE_SECTION, exact_cylinder_plane_sections, valid_cylinder_plane_roles,
)
from UI.model.exact_spherical_patch_pair_section import (
    SPHERICAL_PATCH_PAIR_SECTION, ordered_spherical_patch_pair_section, valid_spherical_patch_pair_roles,
)
from UI.model.exact_sphere_pair_section import (
    SPHERE_PAIR_ANCHOR, SPHERE_PAIR_SECTION, ordered_sphere_pair_section, valid_sphere_pair_anchor, valid_sphere_pair_roles,
)
from UI.model.exact_sphere_band_arcs import (
    SPHERE_BAND_ARCS_SECTION, exact_sphere_band_arcs, valid_sphere_band_arc_roles,
)
from UI.model.exact_sphere_sector_arcs import (
    SPHERE_SECTOR_ARCS_SECTION, exact_sphere_sector_arcs, valid_sphere_sector_arc_roles,
)
from UI.model.exact_sphere_plane_section import (
    SPHERE_PLANE_SECTION, SPHERE_PLANE_ARCS_SECTION, exact_sphere_plane_sections, exact_sphere_plane_arcs,
    valid_sphere_plane_roles, valid_sphere_plane_arc_roles,
)
from UI.model.exact_torus_axial_section import (
    TORUS_AXIAL_ARCS_SECTION, TORUS_AXIAL_SECTION, exact_torus_axial_arcs, exact_torus_axial_sections,
    valid_torus_axial_arc_roles, valid_torus_axial_roles,
)
from UI.model.exact_torus_meridian_section import (
    TORUS_MERIDIAN_SECTION, TORUS_MERIDIAN_ARCS_SECTION, exact_torus_meridian_sections,
    exact_torus_meridian_arcs, valid_torus_meridian_roles, valid_torus_meridian_arc_roles,
)
from UI.model.exact_inclined_torus_section import (
    INCLINED_TORUS_SECTION, INCLINED_TORUS_CROSSING, INCLINED_TORUS_ONE_CONTACT, INCLINED_TORUS_TWO_OPEN_CONTACTS, INCLINED_TORUS_MIXED_CONTACTS, INCLINED_TORUS_MODES,
    exact_inclined_torus_crossing, exact_inclined_torus_sections, valid_inclined_crossing_roles,
    exact_inclined_torus_one_contact, exact_inclined_torus_two_open_contacts, exact_inclined_torus_mixed_contacts,
    valid_inclined_mixed_contact_roles, valid_inclined_one_contact_roles, valid_inclined_torus_roles, valid_inclined_two_open_contact_roles,
)
from UI.model.exact_open_cone_section import OPEN_CONE_SECTION, exact_open_cone_sections, valid_open_cone_roles
from UI.model.exact_cross_cylinder_section import (
    CROSS_CYLINDER_MODES, CROSS_CYLINDER_SECTION, OBLIQUE_CROSS_CYLINDER_SECTION,
    exact_cross_cylinder_sections, exact_oblique_cross_cylinder_sections, valid_cross_cylinder_roles,
)

from UI.model.sketch_central_conic_sphere import CENTRAL_CONIC_SPHERE_CLOSEST, closest_central_conic_on_sphere
from UI.model.sketch_central_spline_sphere import (
    CENTRAL_SPLINE_SPHERE_CLOSEST, CENTRAL_SPLINE_SPHERE_TRIM_CLOSEST, CENTRAL_SPLINE_SPHERE_SECTION_MODES,
    CENTRAL_SPLINE_SPHERE_RIM_MODES, CENTRAL_SPLINE_SPHERE_MIXED, CENTRAL_SPLINE_SPHERE_MIXED_ROLES,
    CENTRAL_SPLINE_SPHERE_MIXED_MODES, CENTRAL_SPLINE_SPHERE_SECTOR_MIXED,
    CENTRAL_SPLINE_SPHERE_MIXED_MAX_PIECES, closest_central_spline_on_sphere,
    closest_central_spline_on_sphere_mixed,
    closest_central_spline_on_sphere_rim, oblique_central_spline_mode,
)
from UI.model.sketch_tilted_ellipse_cone import (
    TILTED_CLOSED_ELLIPSE_CONE_MIXED, TILTED_ELLIPSE_CONE_MIXED_MODES, TILTED_ELLIPSE_CONE_MIXED_TYPES,
    TILTED_ELLIPSE_CONE_MODES, TILTED_ELLIPSE_CONE_SECTOR_MIXED, closest_tilted_ellipse_on_cone,
    TILTED_ELLIPSE_CONE_SECTOR_SIDES, TILTED_CONE_SECTOR_SIDE_TYPES, TILTED_ELLIPSE_CONE_SECTOR_CORNERS,
    TILTED_CONE_SECTOR_COMBINED_TYPES, TILTED_CONE_SECTOR_COMBINED_LIMIT, TILTED_CONE_SECTOR_CORNER_ROLES,

    closest_tilted_ellipse_on_cone_sector_corners, TILTED_ELLIPSE_CONE_SINGLE_SIDE_MODES,
    TILTED_ELLIPSE_CONE_SINGLE_SIDE_CORNER_MODES, TILTED_ELLIPSE_CONE_START_SIDE_CORNERS,
    TILTED_ELLIPSE_CONE_SECTOR_CLIPPED,
    TILTED_CONE_CORNER_POINT_MODES, closest_tilted_ellipse_cone_corner_point,
    closest_tilted_ellipse_on_cone_single_side,
    closest_tilted_ellipse_on_cone_mixed, closest_tilted_ellipse_on_cone_sector_sides,
    tilted_ellipse_cone_mode,
)
from UI.model.sketch_conic_cone_rim import CONE_CONIC_RIM_MODES, CONE_SECTOR_RIM_MODES, closest_conic_on_cone_rim
from UI.model.sketch_conic_torus_rim import TORUS_CONIC_RIM_MODES, TORUS_SECTOR_RIM_MODES, closest_conic_on_torus_rim
from UI.model.sketch_conic_sphere_sector import (
    CONIC_SPHERE_SECTOR_CLOSEST, CONIC_SPHERE_SECTOR_MAX_PIECES, CONIC_SPHERE_SECTOR_ROLES,
    closest_conic_on_sphere_sector,
)

from UI.model.sketch_conic_sphere_band import (
    CONIC_SPHERE_BAND_CLOSEST, CONIC_SPHERE_BAND_MAX_PIECES, CONIC_SPHERE_BAND_ROLES,
    CONIC_SPHERE_LATITUDE_ROLES, CONIC_SPHERE_BAND_CLOSED_ROLES, closest_conic_on_sphere_band,
    SPHERE_CONIC_RIM_COVERAGE_MODES, SPHERE_SECTOR_RIM_COVERAGE_MODES, closest_conic_coverage_on_sphere_rim,
)


EXACT_ANALYTIC_FACE_PAIR_MODES = (
    SPHERE_PAIR_SECTION, SPHERICAL_PATCH_PAIR_SECTION,
    CYLINDER_RAIL_SECTION, COAXIAL_ROUND_SECTION, TOROIDAL_ROUND_SECTION, *CROSS_CYLINDER_MODES,
    CONIC_RAIL_SECTION, OPEN_CONE_SECTION, *INCLINED_TORUS_MODES, SPHERE_PLANE_SECTION, SPHERE_PLANE_ARCS_SECTION, SPHERE_SECTOR_ARCS_SECTION, SPHERE_BAND_ARCS_SECTION, CYLINDER_PLANE_SECTION, CYLINDER_OPENING_PLANE_SECTION, CYLINDER_SECTOR_OPENING_PLANE_SECTION, PLATE_CLIPPED_SECTOR_SECTION, *TWO_WINDOW_SECTION_MODES, *CONE_WINDOW_LINK_MODES, CONE_PLANE_ELLIPSE_SECTION, TORUS_MERIDIAN_SECTION, TORUS_AXIAL_SECTION, TORUS_AXIAL_ARCS_SECTION, TORUS_MERIDIAN_ARCS_SECTION,
)
FACE_PAIR_MODES = (*_GENERIC_FACE_PAIR_MODES, SPHERICAL_SEAM_NORMALIZED_ARCS, *EXACT_ANALYTIC_FACE_PAIR_MODES, *EXACT_SPLINE_FACE_PAIR_MODES,
                   *EXACT_STATION_EXTRUDED_MODES, *SPLINE_SPLINE_SECTION_MODES)
EXACT_SKETCH_PAIR_MODES = (*EXACT_STATION_SKETCH_MODES, EXACT_CLOSED_CONIC_SKETCH_SECTION,
                          EXACT_CLOSED_CONIC_RAIL_SECTION, EXACT_OPEN_CONIC_RAIL_SECTION, EXACT_OPEN_CONIC_ARC_SECTION,
                          EXACT_MATCHED_CONIC_SKETCH_SECTION, EXACT_MATCHED_CLOSED_CONIC_SKETCH_SECTION,
                          EXACT_MATCHED_MIXED_CONIC_SKETCH_SECTION, *REVERSING_SKETCH_MODES,
                          EXACT_SPLINE_LINE_SKETCH_SECTION,
                          EXACT_SPLINE_LINE_RAIL_SECTION, EXACT_PERIODIC_SPLINE_LINE_SECTION,
                          EXACT_PERIODIC_SPLINE_RAIL_SECTION)
SKETCH_PAIR_MODES = (SKETCH_PAIR, SKETCH_PAIR_GROUP, TRACKED_TWO_SKETCH_SECTION, *EXACT_SKETCH_PAIR_MODES)
_CURTAIN_GROUP_TARGET_MODES = {kind: mode + '_group' for kind, mode in _CURTAIN_TARGET_MODES.items()}
CURTAIN_GROUP_MODES = tuple(_CURTAIN_GROUP_TARGET_MODES.values())
FREEFORM_SECTION_MODES = tuple(_CURTAIN_TARGET_MODES[kind] for kind in FREEFORM_SECTION_KINDS) + tuple(
    _CURTAIN_GROUP_TARGET_MODES[kind] for kind in FREEFORM_SECTION_KINDS)
GENERATED_SECTION_MODES=tuple(_CURTAIN_TARGET_MODES[kind] for kind in GENERATED_SECTION_KINDS)+tuple(
    _CURTAIN_GROUP_TARGET_MODES[kind] for kind in GENERATED_SECTION_KINDS)

EXACT_SPLINE_SECTION_MODES = (*EXACT_SPLINE_CURTAIN_MODES, *EXACT_OPENED_CURTAIN_MODES)
PIECEWISE_ROUND_CLOSEST_MODES = (
    *TILTED_ELLIPSE_CONE_MIXED_MODES, TILTED_ELLIPSE_CONE_SECTOR_SIDES, TILTED_ELLIPSE_CONE_SECTOR_CORNERS,
    *TILTED_ELLIPSE_CONE_SINGLE_SIDE_CORNER_MODES, TILTED_ELLIPSE_CONE_SECTOR_CLIPPED,
    *TILTED_ELLIPSE_MIXED_CYLINDER_MODES, *TILTED_ELLIPSE_SECTOR_CLIPPED_MODES, TILTED_ELLIPSE_SECTOR_CORNERS_CLOSEST,
    PIECEWISE_CYLINDER_CLOSEST, PIECEWISE_CONE_CLOSEST, PIECEWISE_SPHERE_CLOSEST,
    PIECEWISE_TORUS_CLOSEST, PIECEWISE_TORUS_ARC_CLOSEST, CONIC_SPHERE_SECTOR_CLOSEST, CONIC_SPHERE_BAND_CLOSEST,
)
PIERCED_POLYGON_MODES = (PLANAR_SEGMENT_PIERCED_CLOSEST, PLANAR_SPLINE_PIERCED_CLOSEST, PLANAR_CONIC_PIERCED_CLOSEST)
CIRCULAR_BOUNDARY_ROLE_MODES = (*PIERCED_POLYGON_MODES, *ECCENTRIC_PLANAR_MODES)
ELLIPTIC_SPLINE_RIM_MODES = (PLANAR_SPLINE_ELLIPTIC_RIM_CLOSEST, PLANAR_SPLINE_ELLIPTIC_KNOT_RIM_CLOSEST,
                            PLANAR_SPLINE_ELLIPTIC_MULTI_RIM_CLOSEST, PLANAR_SPLINE_ELLIPTIC_INSIDE_RIM_CLOSEST,
                            PLANAR_SPLINE_ELLIPTIC_ENDPOINT_RIM_CLOSEST, PLANAR_SPLINE_ELLIPTIC_TWO_ENDPOINT_RIMS_CLOSEST,
                            PLANAR_SPLINE_ELLIPTIC_SHARED_ENDPOINT_RIM_CLOSEST)
ELLIPTIC_SPLINE_MODES = (PLANAR_SPLINE_ELLIPTIC_CLOSEST, *ELLIPTIC_SPLINE_RIM_MODES)
SECTION_GROUP_MODES = (CYLINDER_ARC_CLAMP_MODE, *CYLINDER_SPATIAL_SPLINE_MIXED_MODES, *CENTRAL_SPLINE_SPHERE_SECTION_MODES, *ECCENTRIC_PLANAR_MODES, *PIECEWISE_ROUND_CLOSEST_MODES, *EXACT_OPENED_CURTAIN_MODES, *ROUND_SPLINE_MODES, *PLANAR_SPLINE_ROUND_MODES,*PLANAR_CONIC_ROUND_MODES,*ELLIPTIC_SPLINE_MODES, PLANAR_SPLINE_CONVEX_CLOSEST,PLANAR_SPLINE_REGION_CLOSEST,PLANAR_SPLINE_PIERCED_CLOSEST,PLANAR_SEGMENT_PIERCED_CLOSEST,PLANAR_CONIC_CONVEX_CLOSEST,PLANAR_CONIC_REGION_CLOSEST,PLANAR_CONIC_PIERCED_CLOSEST,*CURTAIN_GROUP_MODES, SKETCH_PAIR_GROUP, TRACKED_TWO_SKETCH_SECTION, *EXACT_SKETCH_PAIR_MODES, *FACE_PAIR_MODES, PLANAR_RECTANGLE_CLOSEST, PLANAR_DISK_CLOSEST, *ELLIPTIC_CLOSEST_MODES, PLANAR_CONVEX_CLOSEST, PLANAR_POLYGON_CLOSEST, PLANAR_ANNULUS_CLOSEST)
INTERSECTION_MODES = (*ANALYTIC_INTERSECTION_MODES, *CURTAIN_MODES, *CURTAIN_GROUP_MODES,
                      *EXACT_SPLINE_SECTION_MODES, *SKETCH_PAIR_MODES, *FACE_PAIR_MODES)
SKEW_CURVE_MODES = ('normal_skew_curve', 'vector_skew_curve')
PLANAR_CLOSEST = 'closest_planar'
VECTOR_SPHERE_MODES = (*FULL_VECTOR_SPHERE_MODES, *VECTOR_PATCH_SPHERE_MODES)
GENERATED_AXIAL_VECTOR='vector_axial_extrusion'
GENERATED_AXIAL_CLOSEST='closest_axial_extrusion'
GENERATED_AXIAL_SKETCH_ARCHIVE=386
GENERATED_AXIAL_SKETCH_MODES=(GENERATED_AXIAL_VECTOR,GENERATED_AXIAL_CLOSEST)
VECTOR_ROUND_MODES = (*VECTOR_CYLINDER_MODES, *VECTOR_SPHERE_MODES, *VECTOR_CONE_MODES,GENERATED_AXIAL_VECTOR)
VECTOR_MODES = ('vector', 'vector_curve', 'vector_skew_curve', *VECTOR_ROUND_MODES, *AFFINE_SPLINE_VECTOR_MODES)
ADVANCED_SURFACE_SKETCH_MODES = (ECCENTRIC_SPLINE_CLOSEST, *CENTRAL_SPLINE_SPHERE_SECTION_MODES, *TRANSVERSE_SPLINE_CYLINDER_MODES, *SPLINE_CYLINDER_RIM_MODES, *SPLINE_CYLINDER_GENERATOR_MODES, *CYLINDER_SPATIAL_SPLINE_INTERIOR_MODES, *CYLINDER_SPATIAL_SPLINE_MIXED_MODES,*PLANAR_SPLINE_ROUND_MODES,*ELLIPTIC_SPLINE_MODES, PLANAR_SPLINE_CONVEX_CLOSEST,PLANAR_SPLINE_REGION_CLOSEST,PLANAR_SPLINE_PIERCED_CLOSEST,*CURTAIN_MODES, *SKEW_CURVE_MODES, PLANAR_CLOSEST, SKETCH_PAIR,
                                 *VECTOR_ROUND_MODES, CLOSEST_SPATIAL_CYLINDER)
_INTERSECTION_TARGET_MODES = {cad.GeomType.PLANE: 'intersection', cad.GeomType.CYLINDER: 'intersection_cylinder',
                              cad.GeomType.SPHERE: 'intersection_sphere', cad.GeomType.CONE: 'intersection_cone'}
_CIRCULAR_CLOSEST_TARGET_MODES = {
    cad.GeomType.CYLINDER: 'closest_circle_cylinder',
    cad.GeomType.SPHERE: 'closest_circle_sphere',
    cad.GeomType.CONE: 'closest_circle_cone',
    cad.GeomType.TORUS: TORUS_CIRCLE_CLOSEST,
}
CIRCULAR_CLOSEST_MODES = (*TILTED_ELLIPSE_CONE_MODES, TILTED_ELLIPSE_SECTOR_CORNERS_CLOSEST, TILTED_ELLIPSE_CYLINDER_CLOSEST, TILTED_ELLIPSE_CYLINDER_SECTOR_CLOSEST, *TILTED_ELLIPSE_SECTOR_CLIPPED_MODES, *TILTED_ELLIPSE_MIXED_CYLINDER_MODES, *TILTED_ELLIPSE_SINGLE_RIM_MODES, ECCENTRIC_CONIC_CLOSEST, PIECEWISE_TORUS_ARC_CLOSEST, *PLANAR_CONIC_ROUND_MODES,PLANAR_CONIC_CONVEX_CLOSEST,PLANAR_CONIC_REGION_CLOSEST,PLANAR_CONIC_PIERCED_CLOSEST,*_CIRCULAR_CLOSEST_TARGET_MODES.values(), SPHERE_PATCH_CIRCLE_CLOSEST,
                          CONE_PATCH_CIRCLE_CLOSEST, CYLINDER_PATCH_CIRCLE_CLOSEST, CYLINDER_ARC_CLAMP_MODE, ELLIPTICAL_CYLINDER_CLOSEST,
                          ECCENTRIC_CIRCLE_CYLINDER_CLOSEST, *CONIC_CYLINDER_COVERAGE_MODES, CENTRAL_CONIC_SPHERE_CLOSEST, CONIC_SPHERE_SECTOR_CLOSEST, CONIC_SPHERE_BAND_CLOSEST,
                          *SPHERE_CONIC_RIM_COVERAGE_MODES, *CONE_CONIC_RIM_MODES, *TORUS_CONIC_RIM_MODES)
_LINEAR_CLOSEST_TARGET_MODES = {
    cad.GeomType.CYLINDER: 'closest',
    cad.GeomType.SPHERE: 'closest_sphere',
    cad.GeomType.CONE: 'closest_cone',
    cad.GeomType.TORUS: TORUS_LINE_CLOSEST,
    cad.GeomType.EXTRUSION: GENERATED_AXIAL_CLOSEST,
}
CLOSEST_CYLINDER_TRIM = 'closest_trim_cylinder'
CLOSEST_CYLINDER_SECTOR_ARC = 'closest_sector_arc_cylinder'
LINEAR_CLOSEST_MODES = (ECCENTRIC_SEGMENT_CLOSEST, PLANAR_SEGMENT_PIERCED_CLOSEST, *_LINEAR_CLOSEST_TARGET_MODES.values(), CLOSEST_CYLINDER_TRIM,
                        CLOSEST_CYLINDER_SECTOR_ARC, CLOSEST_SPATIAL_CYLINDER,
                        *(mode for mode in PIECEWISE_ROUND_CLOSEST_MODES if mode not in (PIECEWISE_TORUS_ARC_CLOSEST, CONIC_SPHERE_SECTOR_CLOSEST, CONIC_SPHERE_BAND_CLOSEST, *TILTED_ELLIPSE_CONE_MIXED_MODES, TILTED_ELLIPSE_CONE_SECTOR_SIDES, TILTED_ELLIPSE_CONE_SECTOR_CORNERS, *TILTED_ELLIPSE_CONE_SINGLE_SIDE_CORNER_MODES, TILTED_ELLIPSE_CONE_SECTOR_CLIPPED, *TILTED_ELLIPSE_MIXED_CYLINDER_MODES, *TILTED_ELLIPSE_SECTOR_CLIPPED_MODES, TILTED_ELLIPSE_SECTOR_CORNERS_CLOSEST)),
                        SPHERE_PATCH_LINE_CLOSEST, PLANAR_RECTANGLE_CLOSEST, PLANAR_DISK_CLOSEST, *ELLIPTIC_CLOSEST_MODES, PLANAR_CONVEX_CLOSEST, PLANAR_POLYGON_CLOSEST, PLANAR_ANNULUS_CLOSEST)


def named_surface_projection_lines(sketch):
    edges = []
    for entity, tool in zip(getattr(sketch, 'entities', ()), getattr(sketch, 'tools', ())):
        names = entity.get('points', ())
        if (entity['type'] != 'line' or not isinstance(names, list) or not all(isinstance(name, str) for name in names)
                or getattr(tool, 'corner_limits', {})):
            continue
        for segment, edge in indexed_sketch_edges(tool, tuple(sketch.plane.z_dir)):
            if edge.geom_type == cad.GeomType.LINE:
                edges.append((sketch_curve_name(entity, segment), edge))
    counts = {}
    for key, _ in edges:
        counts[key] = counts.get(key, 0) + 1
    return [(key, edge) for key, edge in edges if counts[key] == 1]


def allowed_affine_spline_source(mode, edge):
    """Match the pinned directed recipe in both source chooser and picker."""
    if mode in CONIC_SPLINE_VECTOR_MODES:
        return edge.geom_type in SPLINE_CONIC_KINDS
    if mode == RATIONAL_SPLINE_VECTOR_MODE:
        return edge.geom_type in SPLINE_KINDS
    return edge.geom_type in (cad.GeomType.LINE, *SPLINE_KINDS) or (
        mode in HOLED_SPLINE_VECTOR_MODES and edge.geom_type in SPLINE_CONIC_KINDS)


def named_surface_projection_curves(sketch):
    edges = list(named_surface_projection_lines(sketch))
    for entity, tool in zip(getattr(sketch, 'entities', ()), getattr(sketch, 'tools', ())):
        if entity['type'] not in ('circle', 'arc', 'curve', 'ellipse', 'fit_spline', 'spline', 'nurbs', 'periodic_nurbs'):
            continue
        refs = entity.get('points', [entity.get('center')])
        if not isinstance(refs, list) or not refs or not all(isinstance(ref, str) and ref for ref in refs):
            continue
        for segment, edge in indexed_sketch_edges(tool, tuple(sketch.plane.z_dir)):
            if edge.geom_type in PLANAR_CURVE_KINDS:
                edges.append((sketch_curve_name(entity, segment), edge))
    counts = {}
    for key, _ in edges:
        counts[key] = counts.get(key, 0) + 1
    return [(key, edge) for key, edge in edges if counts[key] == 1]


def _direction(vector):
    if (not isinstance(vector, (list, tuple)) or len(vector) != 3
            or not all(type(value) in (float, int) and -1.e100 <= value <= 1.e100 for value in vector)):
        raise ValueError('Enter a finite world XYZ direction vector.')
    value = np.asarray(vector, dtype=float)
    length = np.linalg.norm(value)
    if not np.isfinite(length) or length <= 1e-10:
        raise ValueError('Enter a nonzero world XYZ direction vector.')
    return value / length


def _projected_segment(edge, face, vector, *, forward_only):
    if edge.geom_type != cad.GeomType.LINE:
        raise ValueError('Project to Surface currently supports named straight sketch segments only.')
    if face.geom_type != cad.GeomType.PLANE:
        raise ValueError('Project to Surface currently requires a planar solid face.')
    normal = np.asarray(tuple(face.normal_at()))
    origin = np.asarray(tuple(face.center()))
    direction = normal if vector is None else _direction(vector)
    denominator = float(np.dot(direction, normal))
    if abs(denominator) <= 1.e-9:
        raise ValueError('The projection vector is parallel to the selected face.')
    endpoints = [np.asarray(tuple(edge.position_at(u))) for u in (0., 1.)]
    distances = [float(np.dot(origin - point, normal)) / denominator for point in endpoints]
    if forward_only and min(distances) < -1e-8:
        raise ValueError('The selected face is behind an endpoint along that vector. Reverse the vector or choose another face.')
    projected = [tuple(point + distance * direction) for point, distance in zip(endpoints, distances)]
    if np.linalg.norm(np.subtract(*projected)) <= 1.e-6:
        raise ValueError('The segment projects to a point, not a straight segment.')
    return cad.Edge.make_line(*projected), projected


def _lines_inside_face(line, face):
    common = BRepAlgoAPI_Common(line.wrapped, face.wrapped)
    if not common.IsDone() or common.Shape().IsNull():
        raise ValueError('Could not verify containment on the trimmed face.')
    return cad.Compound(common.Shape()).edges()


def exact_projection_on_planar_face(edge, face, vector=None):
    """Transfer the whole exact line; reject clipping at outer wires or holes."""
    result, projected = _projected_segment(edge, face, vector, forward_only=vector is not None)
    contained = _lines_inside_face(result, face)
    # A sum of edge lengths alone could accept overlapping fragments, or a
    # clipped segment across a hole. Require one exact matching edge.
    tolerance = max(2.e-7, result.length * 1.e-9)
    if len(contained) == 1 and abs(contained[0].length - result.length) <= tolerance:
        a, b = [cad.Vector(point) for point in projected]
        hit_a, hit_b = contained[0].position_at(0.), contained[0].position_at(1.)
        if min(max((a - hit_a).length, (b - hit_b).length),
               max((a - hit_b).length, (b - hit_a).length)) <= tolerance:
            return result
    raise ValueError('The projection must stay entirely on the trimmed face, outside holes.')


def exact_curve_projection_on_parallel_face(edge, source_normal, face, vector=None):
    """Use a rigid native translation, so radii, poles and parameterization are retained."""
    if edge.geom_type not in PLANAR_CURVE_KINDS or face.geom_type != cad.GeomType.PLANE:
        raise ValueError('Select a named curved sketch edge and a planar target face.')
    normal = np.asarray(tuple(face.normal_at()))
    if np.linalg.norm(np.cross(_direction(source_normal), normal)) > 1.e-10:
        raise ValueError('Curved projection requires the target face to be parallel to the source sketch.')
    direction = normal if vector is None else _direction(vector)
    denominator = float(np.dot(direction, normal))
    if abs(denominator) <= 1.e-9:
        raise ValueError('The projection vector is parallel to the selected face.')
    a = np.asarray(tuple(edge.position_at(0.)))
    origin = np.asarray(tuple(face.center()))
    distance = float(np.dot(origin - a, normal) / denominator)
    if vector is not None and distance < -1.e-8:
        raise ValueError('The target face is behind the source curve along that vector.')
    result = edge.moved(cad.Pos(*tuple(direction * distance)))
    if not result.is_valid:
        raise ValueError('Could not translate the native source curve.')
    common = _lines_inside_face(result, face)
    # Common is a subset of the translated edge. Require a single connected
    # piece of the same length and closure, not a union of clipped fragments.
    if (len(common) != 1 or common[0].is_closed != result.is_closed
            or not math.isclose(common[0].length, result.length, rel_tol=1.e-9, abs_tol=2.e-7)):
        raise ValueError('The projection must stay entirely on the trimmed face, outside holes.')
    return result


def intersection_curve_on_planar_face(edge, source_normal, face):
    """Intersect the source segment's normal extrusion with a trimmed planar face."""
    infinite_strip_crossing, endpoints = _projected_segment(edge, face, source_normal, forward_only=False)
    clipped = _lines_inside_face(infinite_strip_crossing, face)
    if len(clipped) != 1 or clipped[0].geom_type != cad.GeomType.LINE or clipped[0].length <= 1.e-6:
        raise ValueError('Intersection Curve requires exactly one nondegenerate connected segment on the face.')
    start = cad.Vector(endpoints[0])
    a, b = [clipped[0].position_at(t) for t in (0., 1.)]
    if (b - start).length < (a - start).length:
        a, b = b, a
    return cad.Edge.make_line(a, b)


def intersection_curve_on_cylindrical_face(edge, source_normal, face):
    """Exact closed conic from a straight sketch strip across a complete cylinder."""
    if edge.geom_type != cad.GeomType.LINE:
        raise ValueError('Intersection Curve requires a straight source segment.')
    try:
        cylinder, _, full, _, _ = cylindrical_rectangle(face)
    except ValueError as exc:
        raise ValueError('Intersection Curve needs a complete cylindrical side without holes.') from exc
    if not full:
        raise ValueError('Intersection Curve needs a complete cylindrical side without holes.')
    a, b = [np.asarray(tuple(edge.position_at(t))) for t in (0., 1.)]
    span = b - a
    length = float(np.linalg.norm(span))
    if not math.isfinite(length) or length <= 1.e-6:
        raise ValueError('Intersection Curve requires a straight source segment.')
    along = span / length
    extrusion = _direction(source_normal)
    if abs(np.dot(along, extrusion)) > 1.e-9:
        raise ValueError('The source segment must lie in its sketch plane.')
    normal = np.cross(along, extrusion)
    normal /= np.linalg.norm(normal)
    axis = np.asarray(cylinder.Axis().Direction().Coord())
    origin = np.asarray(cylinder.Location().Coord())
    cosine = float(np.clip(np.dot(axis, normal), -1., 1.))
    if abs(cosine) <= 1.e-4:
        raise ValueError('The sketch strip must cross the cylinder, not run parallel to its axis.')
    axial = float(np.dot(a - origin, normal) / cosine)
    center = origin + axial * axis
    radius = cylinder.Radius()
    major_direction = axis - cosine * normal
    sine = float(np.linalg.norm(major_direction))
    semimajor = radius / abs(cosine)
    if sine <= 1.e-12:
        major_direction = along
    else:
        major_direction /= sine
    minor_direction = np.cross(normal, major_direction)
    axial_extent = semimajor * sine
    support = BRepAdaptor_Surface(face.wrapped, True)
    tolerance = max(1.e-7, 1.e-9 * semimajor)
    if (axial - axial_extent <= support.FirstVParameter() + tolerance
            or axial + axial_extent >= support.LastVParameter() - tolerance):
        raise ValueError('The whole section must lie between the cylindrical rims.')
    extent = math.hypot(semimajor * np.dot(along, major_direction), radius * np.dot(along, minor_direction))
    center_u = float(np.dot(center - a, along))
    if center_u - extent < -tolerance or center_u + extent > length + tolerance:
        raise ValueError('The source segment is too short to span the complete cylindrical section.')
    plane = cad.Plane(origin=tuple(center), x_dir=tuple(major_direction), z_dir=tuple(normal))
    if sine <= 1.e-12 or semimajor == radius:
        result = cad.Edge.make_circle(radius, plane)
    else:
        result = cad.Edge.make_ellipse(semimajor, radius, plane)
    if not result.is_valid or not result.is_closed:
        raise ValueError('Could not construct a valid closed cylindrical section.')
    return result


def intersection_curve_on_conical_face(edge, source_normal, face):
    """Intersect a straight sketch strip with a complete annular cone band."""
    if edge.geom_type != cad.GeomType.LINE:
        raise ValueError('Intersection Curve requires a straight source segment.')
    try:
        cone, (_, _, v0, v1), _, _, full, _ = conical_sector(face)
    except ValueError as exc:
        raise ValueError('Intersection Curve needs a complete conical side with two circular rims and no holes.') from exc
    if not full:
        raise ValueError('Intersection Curve needs a complete conical side with two circular rims and no holes.')
    a, b = [np.asarray(tuple(edge.position_at(t)), dtype=float) for t in (0., 1.)]
    length = float(np.linalg.norm(b - a))
    if not math.isfinite(length) or length <= 1.e-6:
        raise ValueError('Intersection Curve requires a finite nonzero segment.')
    along = (b - a) / length
    extrusion = _direction(source_normal)
    if abs(float(np.dot(along, extrusion))) > 1.e-9:
        raise ValueError('The source segment must lie in its sketch plane.')
    normal = np.cross(along, extrusion)
    normal /= np.linalg.norm(normal)

    apex = np.asarray(cone.Apex().Coord())
    origin = np.asarray(cone.Location().Coord())
    axis = np.asarray(cone.Axis().Direction().Coord())
    c = float(np.clip(np.dot(axis, normal), -1., 1.))
    in_plane = axis - c * normal
    s = float(np.linalg.norm(in_plane))
    semi = cone.SemiAngle()
    k = math.tan(semi)
    quad = c * c - (k * s) ** 2
    if not math.isfinite(quad) or quad <= 1.e-6 or abs(c) <= 1.e-6:
        raise ValueError('The sketch strip must make a closed elliptical section of the cone.')
    z0 = float(np.dot(a - apex, normal) / c)
    major_dir = along if s <= 1.e-12 else in_plane / s
    minor_dir = np.cross(normal, major_dir)
    # In the strip plane, distance squared from the cone axis is
    # (c*u)^2+v^2, and height from apex is z0+s*u. Completing the square
    # of (c*u)^2+v^2 = (k*(z0+s*u))^2 gives one native ellipse.
    shift = k * k * z0 * s / quad
    major = abs(k * z0 * c) / quad
    minor = major * math.sqrt(quad)
    if not 1.e-6 < minor <= major <= 1.e8:
        raise ValueError('The conical section is degenerate or too large.')
    center = apex + z0 * axis + shift * major_dir

    # These are extrema over the complete analytic curve, not over
    # samples. Refuse clipped sections or the opposite cone nappe.
    axial = float(np.dot(center - origin, axis))
    axial_extent = major * s
    tolerance = max(1.e-7, 1.e-9 * major)
    cone_cos = math.cos(semi)
    if (axial - axial_extent <= v0 * cone_cos + tolerance
            or axial + axial_extent >= v1 * cone_cos - tolerance):
        raise ValueError('The whole section must lie between the conical rims.')
    u = float(np.dot(center - a, along))
    extent = math.hypot(major * float(np.dot(major_dir, along)), minor * float(np.dot(minor_dir, along)))
    if u - extent < -tolerance or u + extent > length + tolerance:
        raise ValueError('The source segment is too short to span the complete conical section.')

    plane = cad.Plane(origin=tuple(center), x_dir=tuple(major_dir), z_dir=tuple(normal))
    result = (cad.Edge.make_circle(minor, plane) if s <= 1.e-12 or major == minor
              else cad.Edge.make_ellipse(major, minor, plane))
    if not result.is_valid or not result.is_closed:
        raise ValueError('Could not construct a valid closed conical section.')
    return result


def closest_projection_on_cylinder(edge, face):
    """Project to a complete finite cylindrical band where the exact result is simple."""
    if edge.geom_type != cad.GeomType.LINE:
        raise ValueError('Closest Point currently supports named straight sketch segments only.')
    try:
        cylinder, _, full, _, _ = cylindrical_rectangle(face)
    except ValueError as exc:
        raise ValueError('Closest Point requires a complete cylindrical side without holes or irregular trims.') from exc
    if not full:
        raise ValueError('Closest Point requires a complete cylindrical side, not a sector.')
    support = BRepAdaptor_Surface(face.wrapped, True)
    origin = np.asarray(cylinder.Location().Coord())
    axis = np.asarray(cylinder.Axis().Direction().Coord())
    a, b = [np.asarray(tuple(edge.position_at(t))) - origin for t in (0., 1.)]
    za, zb = np.dot(a, axis), np.dot(b, axis)
    tolerance = 1.e-8
    if (min(za, zb) < support.FirstVParameter() - tolerance
            or max(za, zb) > support.LastVParameter() + tolerance):
        raise ValueError('The projected segment must stay between the cylindrical rims.')
    ra, rb = a - za * axis, b - zb * axis
    radial_delta = rb - ra
    radial_change = np.linalg.norm(radial_delta)
    if radial_change <= tolerance:
        radial = (ra + rb) / 2.
        distance = np.linalg.norm(radial)
        if distance <= 1.e-6:
            raise ValueError('Closest Point is ambiguous on the cylinder axis.')
        if abs(zb - za) <= 1.e-6:
            raise ValueError('Closest Point does not produce a nondegenerate curve.')
        foot = origin + cylinder.Radius() * radial / distance
        return cad.Edge.make_line(tuple(foot + za * axis), tuple(foot + zb * axis))
    if abs(zb - za) > tolerance:
        raise ValueError('Use a segment parallel or perpendicular to the cylinder axis.')
    t = float(np.clip(-np.dot(ra, radial_delta) / np.dot(radial_delta, radial_delta), 0., 1.))
    if np.linalg.norm(ra + t * radial_delta) <= 1.e-6:
        raise ValueError('Closest Point is ambiguous where the segment reaches the cylinder axis.')
    foot = origin + (za + zb) / 2. * axis
    points = [foot + cylinder.Radius() * point / np.linalg.norm(point) for point in (ra, (ra + rb) / 2., rb)]
    if np.linalg.norm(points[0] - points[-1]) <= 1.e-6:
        raise ValueError('The segment projects to a point, not a curve.')
    result = cad.Edge.make_three_point_arc(*(tuple(point) for point in points))
    if not result.is_valid or result.geom_type != cad.GeomType.CIRCLE:
        raise ValueError('Could not construct an exact circular projection.')
    return result


def closest_projection_on_trimmed_cylinder(edge, face):
    """Finite rim clamp and constant-azimuth closest projection onto a sector."""
    if edge.geom_type != cad.GeomType.LINE:
        raise ValueError('Closest Point currently supports named straight sketch segments only.')
    cylinder, _, full, _, _ = cylindrical_rectangle(face)
    support = BRepAdaptor_Surface(face.wrapped, True)
    low, high = support.FirstVParameter(), support.LastVParameter()
    origin = np.asarray(cylinder.Location().Coord())
    axis = np.asarray(cylinder.Axis().Direction().Coord())
    a, b = [np.asarray(tuple(edge.position_at(t))) - origin for t in (0., 1.)]
    za, zb = np.dot(a, axis), np.dot(b, axis)
    ra, rb = a - za * axis, b - zb * axis
    if np.linalg.norm(rb - ra) > 1.e-8:
        if not full:
            raise ValueError('Closest Point on a cylindrical sector requires an axis-parallel segment.')
        if abs(za - zb) > 1.e-8:
            raise ValueError('Use a segment parallel or perpendicular to the cylinder axis.')
        # All points of an axis-perpendicular segment share the same axial
        # closest coordinate; translating to the rim leaves the angular image unchanged.
        height = np.clip((za + zb) * .5, low, high)
        projected_source = cad.Edge.make_line(tuple(origin + ra + height * axis),
                                              tuple(origin + rb + height * axis))
        return closest_projection_on_cylinder(projected_source, face)
    radial = (ra + rb) * .5
    if np.linalg.norm(radial) <= 1.e-6:
        raise ValueError('Closest Point is ambiguous on the cylinder axis.')
    start, end = np.clip((za, zb), low, high)
    if abs(end - start) <= 1.e-6:
        raise ValueError('Closest Point does not produce a nondegenerate curve.')
    x = np.asarray(cylinder.Position().XDirection().Coord())
    y = np.asarray(cylinder.Position().YDirection().Coord())
    angle = math.atan2(np.dot(radial, y), np.dot(radial, x))
    u0, u1 = support.FirstUParameter(), support.LastUParameter()
    turn = math.ceil((u0 - angle) / math.tau)
    wrapped = angle + turn * math.tau
    if full or wrapped <= u1 + 1.e-12:
        station = u0 if full and wrapped > u1 else min(u1, max(u0, wrapped))
    else:
        distances = math.cos(u0 - angle), math.cos(u1 - angle)
        if abs(distances[0] - distances[1]) <= 1.e-12:
            raise ValueError('Closest Point is ambiguous between the two sector boundaries.')
        station = u0 if distances[0] > distances[1] else u1
    endpoints = [support.Value(station, float(z)).Coord() for z in (start, end)]
    return cad.Edge.make_line(*endpoints)


def closest_projection_arc_on_sector(edge, face):
    """Exact nonconstant image of a transverse chord on a regular cylinder sector."""
    if edge.geom_type != cad.GeomType.LINE:
        raise ValueError('Closest Point requires a straight segment perpendicular to the cylinder axis.')
    cylinder, _, full, _, _ = cylindrical_rectangle(face)
    if full:
        raise ValueError('Choose an open cylindrical sector for this projection.')
    support = BRepAdaptor_Surface(face.wrapped, True)
    origin = np.asarray(cylinder.Location().Coord())
    axis = np.asarray(cylinder.Axis().Direction().Coord())
    x = np.asarray(cylinder.Position().XDirection().Coord())
    y = np.asarray(cylinder.Position().YDirection().Coord())
    a, b = [np.asarray(tuple(edge.position_at(t))) - origin for t in (0., 1.)]
    za, zb = np.dot(a, axis), np.dot(b, axis)
    if abs(za - zb) > 1.e-8:
        raise ValueError('Use a segment parallel or perpendicular to the cylinder axis.')
    ra, rb = a - za * axis, b - zb * axis
    delta = rb - ra
    squared = float(np.dot(delta, delta))
    if squared <= 1.e-16:
        raise ValueError('Closest Point does not produce a nondegenerate curve.')
    nearest = float(np.clip(-np.dot(ra, delta) / squared, 0., 1.))
    if np.linalg.norm(ra + nearest * delta) <= 1.e-6:
        raise ValueError('Closest Point is ambiguous where the segment reaches the cylinder axis.')

    def angle(vector):
        return math.atan2(np.dot(vector, y), np.dot(vector, x))

    first = angle(ra)
    sweep = math.remainder(angle(rb) - first, math.tau)
    low, high = support.FirstUParameter(), support.LastUParameter()
    # In the missing sector's middle both boundary generators are equally near.
    # Since a chord missing the axis has a monotonic angular image of <180°,
    # crossing this ray is the only possible angular discontinuity.
    half_gap = (math.tau - (high - low)) / 2.
    start_of_nearest_interval = low - half_gap
    start = start_of_nearest_interval + (first - start_of_nearest_interval) % math.tau
    end = start + sweep
    if (min(start, end) <= start_of_nearest_interval + 1.e-12
            or max(start, end) >= start_of_nearest_interval + math.tau - 1.e-12):
        raise ValueError('Closest Point is ambiguous between the two sector boundaries.')
    begin, finish = np.clip((start, end), low, high)
    radius = cylinder.Radius()
    span = abs(finish - begin)
    if span * radius <= 1.e-6:
        raise ValueError('Closest Point does not produce a nondegenerate curve.')
    height = float(np.clip((za + zb) * .5, support.FirstVParameter(), support.LastVParameter()))
    points = [support.Value(float(u), height).Coord() for u in (begin, (begin + finish) * .5, finish)]
    arc = cad.Edge.make_three_point_arc(*points)
    if (not arc.is_valid or arc.geom_type != cad.GeomType.CIRCLE
            or not math.isclose(arc.length, radius * span, abs_tol=1.e-7, rel_tol=1.e-8)
            or any((arc.position_at(t) - cad.Vector(point)).length > 1.e-7
                   for t, point in zip((0., .5, 1.), points))):
        raise ValueError('Could not construct an exact circular projection.')
    return arc


def intersection_curve_on_spherical_face(edge, source_normal, face):
    """Intersect the source normal strip with a sphere: one full circle or contiguous arc."""
    if edge.geom_type != cad.GeomType.LINE:
        raise ValueError('Intersection Curve requires a straight source segment.')
    origin, radius = _complete_sphere(face)
    a, b = (np.asarray(tuple(edge.position_at(t))) for t in (0., 1.))
    length = float(np.linalg.norm(b - a))
    if not math.isfinite(length) or length <= 1.e-6:
        raise ValueError('Intersection Curve requires a finite nonzero segment.')
    along = (b - a) / length
    extrusion = _direction(source_normal)
    if abs(np.dot(along, extrusion)) > 1.e-9:
        raise ValueError('The source segment must lie in its sketch plane.')
    normal = np.cross(along, extrusion)
    normal /= np.linalg.norm(normal)
    extrusion = np.cross(normal, along)
    signed = float(np.dot(origin - a, normal))
    tolerance = max(1.e-7, radius * 1.e-9)
    if abs(signed) >= radius - tolerance:
        raise ValueError('The source strip misses or is only tangent to the sphere.')
    center = origin - signed * normal
    section_radius = math.sqrt((radius - abs(signed)) * (radius + abs(signed)))
    station = float(np.dot(center - a, along))
    low, high = -station, length - station
    if high <= -section_radius + tolerance or low >= section_radius - tolerance:
        raise ValueError('The finite source segment does not reach the spherical section.')
    reaches_left, reaches_right = low <= -section_radius + tolerance, high >= section_radius - tolerance
    if reaches_left and reaches_right:
        frame = cad.Plane(origin=tuple(center), x_dir=tuple(along), z_dir=tuple(normal))
        result = cad.Edge.make_circle(section_radius, frame)
    elif reaches_left or reaches_right:
        limit = high if reaches_left else low
        h = math.sqrt(max(0., (section_radius - abs(limit)) * (section_radius + abs(limit))))
        end = center + along * limit
        middle = center + along * (-section_radius if reaches_left else section_radius)
        result = cad.Edge.make_three_point_arc(tuple(end - extrusion * h), tuple(middle), tuple(end + extrusion * h))
    else:
        raise ValueError('The strip crosses two separate arcs. Extend one end to include a whole side.')
    if (not result.is_valid or result.geom_type != cad.GeomType.CIRCLE
            or result.is_closed != (reaches_left and reaches_right)):
        raise ValueError('Could not construct a valid native spherical section.')
    curve = BRepAdaptor_Curve(result.wrapped).Circle()
    if (abs(curve.Radius() - section_radius) > tolerance
            or np.linalg.norm(np.asarray(curve.Location().Coord()) - center) > tolerance):
        raise ValueError('The spherical section did not preserve its analytic circle.')
    return result


def closest_projection_on_sphere(edge, face):
    # A line and the sphere center span one plane. Radial normalization
    # maps the complete line segment to a minor great-circle arc (unless
    # it reaches the center or projects to one point).
    if edge.geom_type != cad.GeomType.LINE or face.geom_type != cad.GeomType.SPHERE or face.inner_wires():
        raise ValueError('Closest Point requires a straight line and a complete spherical face.')
    center, radius = _complete_sphere(face)
    a, b = [np.asarray(tuple(edge.position_at(t))) - center for t in (0., 1.)]
    span = b - a
    squared = float(np.dot(span, span))
    if not math.isfinite(squared) or squared <= 1.e-12:
        raise ValueError('Closest Point requires a finite nonzero segment.')
    near = float(np.clip(-np.dot(a, span) / squared, 0., 1.))
    if np.linalg.norm(a + near * span) <= max(1.e-6, radius * 1.e-10):
        raise ValueError('Closest Point is ambiguous where the segment reaches the sphere center.')
    points = tuple(center + radius * vector / np.linalg.norm(vector) for vector in (a, (a + b) / 2., b))
    if np.linalg.norm(points[0] - points[2]) <= max(1.e-6, radius * 1.e-8):
        raise ValueError('The segment projects to a point, not a curve.')
    result = cad.Edge.make_three_point_arc(*(tuple(point) for point in points))
    if not result.is_valid or result.geom_type != cad.GeomType.CIRCLE:
        raise ValueError('Could not construct an exact great-circle projection.')
    circle = BRepAdaptor_Curve(result.wrapped).Circle()
    tolerance = max(1.e-7, 1.e-7 * radius)
    if (abs(circle.Radius() - radius) > tolerance
            or np.linalg.norm(np.asarray(circle.Location().Coord()) - center) > tolerance
            or result.length >= math.pi * radius):
        raise ValueError('The projected arc could not be verified on the complete sphere.')
    return result


def _closest_on_conical_generator(cone, v0, v1, station, source_radius):
    """Return axial and radial coordinates of the foot on the finite generator."""
    sine, cosine = math.sin(cone.SemiAngle()), math.cos(cone.SemiAngle())
    # Orthogonal projection onto a unit-speed (axial, radial) generator.
    # Both radii are positive, so any other azimuth increases distance.
    v = station * cosine + (source_radius - cone.RefRadius()) * sine
    if not math.isfinite(v):
        raise ValueError('Could not compute a finite closest point on the conical side.')
    v = min(v1, max(v0, v))
    return v * cosine, cone.RefRadius() + v * sine


def closest_projection_on_cone(edge, face):
    """Project a same-azimuth straight segment to one exact conical generator."""
    if edge.geom_type != cad.GeomType.LINE:
        raise ValueError('Choose a straight sketch segment for this conical projection.')
    cone, (_, _, v0, v1), radii, _, full, _ = conical_sector(face)
    if not full:
        raise ValueError('Closest Point requires a complete conical side with two circular rims.')
    axis = cad.Vector(cone.Axis().Direction().Coord())
    origin = cad.Vector(cone.Location().Coord())
    a, b = [edge.position_at(t) - origin for t in (0., 1.)]
    za, zb = a.dot(axis), b.dot(axis)
    ra, rb = a - za * axis, b - zb * axis
    tolerance = max(1.e-7, max(radii) * 1.e-10)
    if min(ra.length, rb.length) <= tolerance:
        raise ValueError('Closest Point is ambiguous on the cone axis.')
    direction = ra.normalized()
    if rb.dot(direction) <= tolerance or direction.cross(rb).length > tolerance:
        raise ValueError('The segment must stay in one radial half-plane of the cone.')
    # The untrimmed foot coordinate is affine along the source segment.
    # Clamping changes its speed but not the covered generator interval.
    points = []
    for z, r in ((za, ra.length), (zb, rb.length)):
        station, radius = _closest_on_conical_generator(cone, v0, v1, z, r)
        points.append(origin + station * axis + radius * direction)
    if (points[1] - points[0]).length <= tolerance:
        raise ValueError('The segment projects to a point, not a curve.')
    result = cad.Edge.make_line(*points)
    if not result.is_valid:
        raise ValueError('Could not construct a valid conical generator.')
    return result


def closest_projection_of_circle(edge, face):
    """Project a coaxial source arc or ring to a complete analytic side."""
    if edge.geom_type != cad.GeomType.CIRCLE:
        raise ValueError('Circular Closest Point requires a named circle or circular arc.')
    native = BRepAdaptor_Curve(edge.wrapped).Circle()
    center = cad.Vector(native.Location().Coord())
    normal = cad.Vector(native.Axis().Direction().Coord())
    source_radius = native.Radius()
    if not math.isfinite(source_radius) or source_radius <= 1.e-6:
        raise ValueError('Circular Closest Point requires a nondegenerate circle.')
    if face.geom_type == cad.GeomType.CYLINDER:
        cylinder, _, full, _, _ = cylindrical_rectangle(face)
        axis = cad.Vector(cylinder.Axis().Direction().Coord())
        origin = cad.Vector(cylinder.Location().Coord())
        offset = center - origin
        station = offset.dot(axis)
        radius = cylinder.Radius()
        tolerance = max(1.e-7, radius * 1.e-9)
        if not full or normal.cross(axis).length > 1.e-9 or (offset - station * axis).length > tolerance:
            raise ValueError('The sketch circle must be coaxial with a complete cylindrical side.')
        support = BRepAdaptor_Surface(face.wrapped, True)
        if not support.FirstVParameter() - tolerance <= station <= support.LastVParameter() + tolerance:
            raise ValueError('The projected circle must stay between the cylindrical rims.')
        target = origin + station * axis
    elif face.geom_type == cad.GeomType.SPHERE:
        center_array, sphere_radius = _complete_sphere(face)
        origin = cad.Vector(tuple(center_array))
        offset = center - origin
        station = offset.dot(normal)
        tolerance = max(1.e-7, sphere_radius * 1.e-9)
        if (offset - station * normal).length > tolerance:
            raise ValueError('The axis of the sketch circle must pass through the sphere center.')
        scale = sphere_radius / math.hypot(station, source_radius)
        radius = source_radius * scale
        target = origin + station * scale * normal
    elif face.geom_type == cad.GeomType.CONE:
        cone, (_, _, v0, v1), radii, _, full, _ = conical_sector(face)
        axis = cad.Vector(cone.Axis().Direction().Coord())
        origin = cad.Vector(cone.Location().Coord())
        offset = center - origin
        station = offset.dot(axis)
        tolerance = max(1.e-7, 1.e-9 * max(radii))
        if not full or normal.cross(axis).length > 1.e-9 or (offset - station * axis).length > tolerance:
            raise ValueError('The sketch circle must be coaxial with a complete conical side.')
        foot, radius = _closest_on_conical_generator(cone, v0, v1, station, source_radius)
        target = origin + foot * axis
    else:
        raise ValueError('Choose a complete cylindrical, spherical or conical face.')
    if not math.isfinite(radius) or radius <= tolerance:
        raise ValueError('Circular Closest Point would collapse to a point.')

    def radial(fraction):
        vector = edge.position_at(fraction) - center
        return (vector - vector.dot(normal) * normal).normalized()

    if edge.is_closed:
        start = radial(0.)
        direction = start.cross(edge.tangent_at(0.)).normalized()
        result = cad.Edge.make_circle(radius, plane=cad.Plane(target, x_dir=start, z_dir=direction))
    else:
        result = cad.Edge.make_three_point_arc(*(target + radius * radial(t) for t in (0., .5, 1.)))
    if (not result.is_valid or result.geom_type != cad.GeomType.CIRCLE or result.is_closed != edge.is_closed
            or not math.isclose(result.length, edge.length * radius / source_radius, rel_tol=1.e-8, abs_tol=tolerance)):
        raise ValueError('Could not preserve the projected circle or arc span.')
    output = BRepAdaptor_Curve(result.wrapped).Circle()
    if (abs(output.Radius() - radius) > tolerance
            or (cad.Vector(output.Location().Coord()) - target).length > tolerance
            or any((result.position_at(t) - (target + radius * radial(t))).length > tolerance
                   for t in ((0., .5) if edge.is_closed else (0., .5, 1.)))):
        raise ValueError('Could not verify the projected circular rim and direction.')
    return result


def _exact_face_reference(target):
    return valid_surface_support_reference(target) or (isinstance(target, dict) and target.get('kind') == 'face'
            and isinstance(target.get('feature_id'), str) and bool(target['feature_id'])
            and isinstance(target.get('body_id'), str) and bool(target['body_id'])
            and target.get('version') == 3 and target.get('body_frame') is True
            and target.get('track_survivors') is False)


from UI.model.sketch_generic_trimmed_closest import (
    GENERIC_APPROXIMATE_CURVE_CLOSEST, GENERIC_APPROXIMATE_TOLERANCE, GENERIC_APPROXIMATE_SUFFIX,
    GENERIC_APPROXIMATE_LOST, valid_generic_approximate_tolerance, approximate_generic_trimmed_curve,
    GENERIC_NUMERICAL_NAMED_POINT_CLOSEST,GENERIC_NUMERICAL_DATUM_POINT_CLOSEST,
    GENERIC_NUMERICAL_VERTEX_CLOSEST,GENERIC_NUMERICAL_POINT_MODES,GENERIC_NUMERICAL_POINT_LOST,
    closest_generic_trimmed_point,GENERIC_INDEPENDENT_TRIM_WITNESS,GENERIC_INDEPENDENT_TRIM_LOST,
    generic_independent_trim_witness,validate_generic_independent_trim_witness,
    GENERIC_APPROXIMATE_PERIODIC_CHART,uses_periodic_closest_chart,GENERIC_APPROXIMATE_CLOSED_SOURCE,approximate_reference_names,
)


from UI.model.sketch_generic_closest_runs import (
    GENERIC_APPROXIMATE_TRIM_RUNS,TRIM_RUN_LOST,validate_trim_runs,approximate_generic_trimmed_runs,
)


def _validate_generic_independent_support(link,required):
    target=link.get('target_face')
    if valid_surface_support_reference(target):
        required.add(GENERIC_INDEPENDENT_TRIM_WITNESS)
        validate_generic_independent_trim_witness(link.get(GENERIC_INDEPENDENT_TRIM_WITNESS))
    elif GENERIC_INDEPENDENT_TRIM_WITNESS in link:
        raise ValueError(GENERIC_INDEPENDENT_TRIM_LOST)


def _pin_generic_independent_trim(link,target_shape,target_names):
    if valid_surface_support_reference(link['target_face']):
        face=resolve_projection_face(link['target_face'],target_shape,target_names)
        link[GENERIC_INDEPENDENT_TRIM_WITNESS]=generic_independent_trim_witness(face)


def _replay_generic_independent_trim(link,face):
    if GENERIC_INDEPENDENT_TRIM_WITNESS in link and (
            generic_independent_trim_witness(face)!=link[GENERIC_INDEPENDENT_TRIM_WITNESS]):
        raise ValueError(GENERIC_INDEPENDENT_TRIM_LOST)


def validate_surface_projection(link):
    mode = link.get('direction_mode')
    if mode in GENERIC_NUMERICAL_POINT_MODES:
        required={'id','source_id','operation','kind','target_face','direction_mode'}
        target=link.get('target_face')
        kind,extra={
            GENERIC_NUMERICAL_NAMED_POINT_CLOSEST:(POINT_KIND,'point_name'),
            GENERIC_NUMERICAL_DATUM_POINT_CLOSEST:(DATUM_POINT_KIND,None),
            GENERIC_NUMERICAL_VERTEX_CLOSEST:('vertex','source_vertex'),
        }[mode]
        if extra is not None:
            required.add(extra)
        _validate_generic_independent_support(link,required)
        if (not required<=set(link)<=required|{'fallback'}
                or link.get('operation')!=PROJECT_SURFACE or link.get('kind')!=kind
                or not all(isinstance(link.get(key),str) and link[key] for key in ('id','source_id'))
                or not _exact_face_reference(target)
                or target['feature_id']==link['source_id']
                or kind==POINT_KIND and not valid_point_name(link.get('point_name'))
                or kind=='vertex' and not valid_projection_vertex(link.get('source_vertex'),link.get('source_id'))):
            raise ValueError('Invalid numerical closest point recipe.')
        if 'fallback' in link:
            saved=link['fallback']
            if (not isinstance(saved,dict) or set(saved)!={'space','edges','points'}
                    or saved['space']!='model' or saved['edges']!=[]
                    or not isinstance(saved['points'],list) or len(saved['points'])!=1
                    or not isinstance(saved['points'][0],list) or len(saved['points'][0])!=3
                    or any(type(value) not in (int,float) or not math.isfinite(value) or abs(value)>100000.
                           for value in saved['points'][0])):
                raise ValueError('Invalid saved numerical closest point.')
        return
    if mode == GENERIC_APPROXIMATE_CURVE_CLOSEST:
        required={'id','source_id','operation','kind','curve','target_face','direction_mode',GENERIC_APPROXIMATE_TOLERANCE}
        target=link.get('target_face')
        _validate_generic_independent_support(link,required)
        if GENERIC_APPROXIMATE_PERIODIC_CHART in link:
            if link[GENERIC_APPROXIMATE_PERIODIC_CHART] is not True:
                raise ValueError('Invalid approximate periodic chart recipe.')
            required.add(GENERIC_APPROXIMATE_PERIODIC_CHART)
        if GENERIC_APPROXIMATE_CLOSED_SOURCE in link:
            if link[GENERIC_APPROXIMATE_CLOSED_SOURCE] is not True:
                raise ValueError('Invalid closed approximate source recipe.')
            required.add(GENERIC_APPROXIMATE_CLOSED_SOURCE)
        if GENERIC_APPROXIMATE_TRIM_RUNS in link:
            validate_trim_runs(link[GENERIC_APPROXIMATE_TRIM_RUNS])
            required.add(GENERIC_APPROXIMATE_TRIM_RUNS)
        if (not required<=set(link)<=required|{'fallback'}
                or link.get('operation')!=PROJECT_SURFACE or link.get('kind')!='sketch_curve'
                or not all(isinstance(link.get(key),str) and link[key] for key in ('id','source_id','curve'))
                or not _exact_face_reference(target)
                or target['feature_id']==link['source_id']
                or not valid_generic_approximate_tolerance(link.get(GENERIC_APPROXIMATE_TOLERANCE))):
            raise ValueError('Invalid approximate closest curve recipe.')
        if 'fallback' in link:
            saved=link['fallback']
            if (not isinstance(saved,dict) or set(saved)!={'space','edges','points'}
                    or saved['space']!='model' or saved['points']!=[]
                    or not isinstance(saved['edges'],list)
                    or any(not isinstance(row,list) or len(row)!=2 or not isinstance(row[1],str) for row in saved['edges'])
                    or tuple(row[0] for row in saved['edges'])!=approximate_reference_names(link)):
                raise ValueError('Invalid saved approximate closest curve.')
        return
    if GENERIC_INDEPENDENT_TRIM_WITNESS in link:
        raise ValueError(GENERIC_INDEPENDENT_TRIM_LOST)
    if GENERIC_APPROXIMATE_PERIODIC_CHART in link:
        raise ValueError('Invalid approximate periodic chart recipe.')
    if GENERIC_APPROXIMATE_CLOSED_SOURCE in link:
        raise ValueError('Invalid closed approximate source recipe.')
    if GENERIC_APPROXIMATE_TRIM_RUNS in link:
        raise ValueError(TRIM_RUN_LOST)
    if GENERIC_APPROXIMATE_TOLERANCE in link:
        raise ValueError('Only the generic approximate closest curve can store its approximation tolerance.')
    if PLANAR_SPLINE_BOUNDARY_WITNESS in link:
        if mode != PLANAR_CLOSEST:
            raise ValueError('Only a native spline closest path can store its planar boundary witness.')
        validate_planar_spline_boundary_witness(link)
    if mode == CYLINDER_ARC_CLAMP_MODE:
        validate_cylinder_arc_clamp_witness(link)
    elif CYLINDER_ARC_CLAMP_WITNESS in link:
        raise ValueError('Only a pinned cylindrical arc can store its physical angular trim witnesses.')
    if CYLINDER_AXIAL_RIM_WITNESS in link:
        if mode != PIECEWISE_CYLINDER_CLOSEST:
            raise ValueError('Only a piecewise cylinder path can store axial rim donors.')
        validate_axial_rim_witness(link)
    if (GENERIC_TRIM_ENDPOINTS in link and mode not in (TRACKED_GENERIC_TRIM, TRACKED_PHYSICAL_OPEN_SECTION, TRACKED_PHYSICAL_SEAM_SECTION, EXACT_REVOLUTION_PLANE_SECTION)
            or PHYSICAL_SEAM_JOINS in link and mode != TRACKED_PHYSICAL_SEAM_SECTION
            or CLOSED_REVOLUTION_ANCHOR in link and mode != TRACKED_CLOSED_REVOLUTION_SECTION
            or CONVEX_OPERAND in link and mode != TRACKED_CONVEX_INTERIOR_SECTION
            or CONVEX_GRAPH_ALIGNMENT in link and mode != TRACKED_CONVEX_GRAPH_SECTION
            or PARTITIONED_CHART in link and mode != TRACKED_PARTITIONED_INTERIOR_SECTION
            or any(field in link for field in (GENERIC_ROUND_OPENING_WITNESSES, GENERIC_TRIM_PLATE_ELLIPSE))
            and mode != TRACKED_GENERIC_TRIM):
        raise ValueError('Only the tracked trim section may store original directed physical boundaries.')
    if GUIDE_STATION_LAWS in link and mode not in (EXACT_PIECEWISE_PROJECTIVE_SKETCH_SECTION, EXACT_ALIGNED_PROJECTIVE_SKETCH_SECTION):
        raise ValueError('Only the exact weighted guide section can store original guide station laws.')
    if ELLIPTIC_SPLINE_WITNESS in link and mode not in ELLIPTIC_SPLINE_MODES:
        raise ValueError('Only exact elliptical spline projection can store its witness.')
    if SPLINE_SECTION_BOUNDARY_IDENTITY in link:
        if mode not in SPLINE_SPLINE_SECTION_MODES:
            raise ValueError('Only exact spline pairs can store bounded opening identities.')
        validate_bounded_spline_pair_identity(link[SPLINE_SECTION_BOUNDARY_IDENTITY],
                                              allow_plain_loops=SPLINE_SECTION_OUTER_CHAMFER in link)
    if SPLINE_SECTION_OUTER_CHAMFER in link:
        if (mode not in SPLINE_SPLINE_SECTION_MODES or mode in (
                EXACT_SPLINE_SPLINE_MIXED, WEIGHTED_SPLINE_AXIS_SWITCH,
                *SPLINE_SPLINE_SEAM_MODES, *WEIGHTED_SPLINE_SEAM_MODES)
                or SPLINE_SECTION_ENDPOINT_OWNERS not in link):
            raise ValueError('Only a fixed-axis spline pair can store original outer chamfer edges.')
        validate_spline_pair_outer_chamfers(link[SPLINE_SECTION_OUTER_CHAMFER])
    if SPLINE_SECTION_ENDPOINT_OWNERS in link and mode not in SPLINE_SPLINE_SECTION_MODES:
        raise ValueError('Only exact spline pairs can store directed spline endpoint owners.')
    if CONE_ENDPOINT_DONORS in link and mode not in CONE_WINDOW_LINK_MODES:
        raise ValueError('Only a conical window section may store cone endpoint donors.')
    if TWO_WINDOW_DONORS in link and mode not in TWO_WINDOW_SECTION_MODES:
        raise ValueError('Only a two-window sector section may store cylinder endpoint donors.')
    if PLATE_END_OWNERS in link and mode != PLATE_CLIPPED_SECTOR_SECTION:
        raise ValueError('Only a plate-clipped sector section can store plate edge owners.')
    if MULTI_RECTANGULAR_BSPLINE_OPENINGS in link and mode not in (
            *MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_MODES,MULTI_OPENED_RECTANGULAR_BSPLINE_VERTEX_CLOSEST):
        raise ValueError('Only the reviewed trimmed B-spline projection can store this opening count.')
    if CHAMFERED_BSPLINE_POINT_TRIM in link and mode not in (
            *CHAMFERED_RATIONAL_BSPLINE_POINT_MODES,*CHAMFERED_BSPLINE_RAY_MODES,
            CHAMFERED_RATIONAL_BSPLINE_VERTEX_CLOSEST):
        raise ValueError('Only the reviewed chamfered B-spline point projection can store the outer chamfer.')
    if OPENED_CHAMFERED_BSPLINE_TRIM in link and mode not in (
            *OPENED_CHAMFERED_BSPLINE_POINT_MODES,*OPENED_CHAMFERED_BSPLINE_RAY_MODES,
            OPENED_CHAMFERED_BSPLINE_VERTEX_CLOSEST):
        raise ValueError('Only the reviewed opened chamfer projection can store the chamfer and opening.')
    if SPHERE_PAIR_ANCHOR in link and mode not in (SPHERE_PAIR_SECTION, SPHERICAL_PATCH_PAIR_SECTION):
        raise ValueError('Only an exact spherical pair can store its circle frame anchor.')
    if mode in (*PLANAR_POINT_MODES, *ROUND_POINT_MODES, *VERTEX_CLOSEST_MODES, *PLANAR_POINT_VECTOR_MODES,
                *RATIONAL_SURFACE_RAY_MODES):
        target = link.get('target_face')
        kind = link.get('kind')
        vertex_family = curved_vertex_link_family(link) if mode in CURVED_VERTEX_CLOSEST_MODES else None
        recipe = vertex_family.recipe if vertex_family else ROUND_POINT_RECIPE_BY_MODE.get(mode)
        expected_kind = ('vertex' if vertex_family else recipe.source_kind(mode) if recipe else
                         {PLANAR_POINT_CLOSEST: POINT_KIND, PLANAR_DATUM_POINT_CLOSEST: DATUM_POINT_KIND,
                          PLANAR_VERTEX_CLOSEST: 'vertex', PLANAR_VERTEX_GEOMETRY_VECTOR: 'vertex'}.get(mode))
        ray = RAY_RECIPE_BY_MODE.get(mode)
        if ray:
            expected_kind = POINT_KIND if ray.is_named(mode) else DATUM_POINT_KIND
        if ((expected_kind is not None and kind != expected_kind)
                or kind not in (POINT_KIND, DATUM_POINT_KIND, 'vertex')
                or not _exact_face_reference(target)
                or (kind != 'vertex' and target['feature_id'] == link.get('source_id'))):
            if mode in (RATIONAL_BSPLINE_VERTEX_CLOSEST, OPENED_RATIONAL_BSPLINE_VERTEX_CLOSEST,
                        OPENED_RECTANGULAR_RATIONAL_BSPLINE_VERTEX_CLOSEST, MULTI_OPENED_RECTANGULAR_BSPLINE_VERTEX_CLOSEST):
                raise ValueError('Closest Vertex requires a stable solid vertex and a stable weighted B-spline face.')
            if mode == RATIONAL_BEZIER_VERTEX_CLOSEST:
                raise ValueError('Closest Vertex requires a stable solid vertex and a stable weighted Bézier face.')
            if mode == BEZIER_VERTEX_CLOSEST:
                raise ValueError('Closest Vertex requires a stable solid vertex and a stable Bézier face.')
            if mode in (CHAMFERED_RATIONAL_BSPLINE_VERTEX_CLOSEST,OPENED_CHAMFERED_BSPLINE_VERTEX_CLOSEST):
                raise ValueError('Closest Vertex requires a stable solid vertex and a chamfered weighted B-spline face.')
            if vertex_family:
                raise ValueError('Closest Vertex requires a stable solid vertex and a stable round face.')
            if ray:
                label = {
                    'bspline': 'Choose a stable weighted B-spline face and the reviewed point source for Along Vector.',
                    'bezier': 'Choose a stable weighted Bézier face and the reviewed point source for Along Vector.',
                    'spherical': 'Choose a stable spherical face and the reviewed point source for Along Vector.',
                    'cylindrical': 'Choose a stable cylindrical face and the reviewed point source for Along Vector.',
                    'conical': 'Choose a stable conical face and the reviewed point source for Along Vector.',
                    'toroidal': 'Choose a stable toroidal face and the reviewed point source for Along Vector.',
                }[ray.family]
                raise ValueError(label)
            if recipe is RECTANGULAR_BEZIER_POINT_RECIPE:
                raise ValueError('Closest Point requires a point source and a stable trimmed Bézier face.')
            if recipe is BEZIER_POINT_RECIPE:
                raise ValueError('Closest Point requires a point source and a stable Bézier face.')
            if recipe in (CHAMFERED_RATIONAL_BSPLINE_POINT_RECIPE,OPENED_CHAMFERED_BSPLINE_POINT_RECIPE):
                raise ValueError('Closest Point requires a point source and a stable chamfered weighted B-spline face.')
            if recipe is MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_RECIPE:
                raise ValueError('Closest Point requires a point source and a trimmed weighted B-spline face with three or four openings.')
            if recipe is OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_RECIPE:
                raise ValueError('Closest Point requires a point source and a stable trimmed weighted B-spline face with openings.')
            if recipe is MULTI_OPENED_RATIONAL_BSPLINE_POINT_RECIPE:
                raise ValueError('Closest Point requires a point source and a stable weighted B-spline face with three or four openings.')
            if recipe is DOUBLE_OPENED_RATIONAL_BSPLINE_POINT_RECIPE:
                raise ValueError('Closest Point requires a point source and a stable weighted B-spline face with two openings.')
            if recipe is OPENED_RATIONAL_BSPLINE_POINT_RECIPE:
                raise ValueError('Closest Point requires a point source and a stable weighted B-spline face with one opening.')
            if recipe is RECTANGULAR_RATIONAL_BSPLINE_POINT_RECIPE:
                raise ValueError('Closest Point requires a point source and a stable trimmed weighted B-spline face.')
            if recipe is RATIONAL_BSPLINE_POINT_RECIPE:
                raise ValueError('Closest Point requires a point source and a stable complete weighted B-spline face.')
            if recipe is RATIONAL_BEZIER_POINT_RECIPE:
                raise ValueError('Closest Point requires a point source and a stable weighted Bézier face.')
            if recipe is RECTANGULAR_RATIONAL_BEZIER_POINT_RECIPE:
                raise ValueError('Closest Point requires a point source and a stable trimmed weighted Bézier face.')
            if recipe and recipe.face_kind == cad.GeomType.CYLINDER:
                raise ValueError('Closest Point requires a point source and a stable cylindrical face.')
            if recipe and recipe.face_kind == cad.GeomType.CONE:
                raise ValueError('Closest Point requires a point source and a stable conical face.')
            if recipe is TOROIDAL_POINT_RECIPE:
                raise ValueError('Closest Point requires a point source and a stable toroidal face.')
            if recipe is SPHERICAL_POLAR_PATCH_POINT_RECIPE:
                raise ValueError('Closest Point requires a point source and a stable polar spherical patch.')
            if recipe is SPHERICAL_PATCH_POINT_RECIPE:
                raise ValueError('Closest Point requires a point source and a stable spherical patch.')
            if recipe is SPHERICAL_SECTOR_POINT_RECIPE:
                raise ValueError('Closest Point requires a point source and a stable spherical sector.')
            raise ValueError('Closest Point requires a point source and a stable planar face.')
        fields = {'id', 'source_id', 'kind', 'operation', 'direction_mode', 'target_face', 'fallback'}
        if kind == POINT_KIND:
            if not valid_point_name(link.get('point_name')):
                raise ValueError('Select a named standalone sketch point.')
            fields.add('point_name')
        elif kind == 'vertex':
            if not valid_projection_vertex(link.get('source_vertex'), link.get('source_id')):
                if mode in (RATIONAL_BSPLINE_VERTEX_CLOSEST, OPENED_RATIONAL_BSPLINE_VERTEX_CLOSEST,
                        OPENED_RECTANGULAR_RATIONAL_BSPLINE_VERTEX_CLOSEST, MULTI_OPENED_RECTANGULAR_BSPLINE_VERTEX_CLOSEST):
                    raise ValueError('Closest Vertex requires a stable solid vertex and a stable weighted B-spline face.')
                if mode == RATIONAL_BEZIER_VERTEX_CLOSEST:
                    raise ValueError('Closest Vertex requires a stable solid vertex and a stable weighted Bézier face.')
                if mode == BEZIER_VERTEX_CLOSEST:
                    raise ValueError('Closest Vertex requires a stable solid vertex and a stable Bézier face.')
                raise ValueError('Closest Vertex requires a stable solid vertex and a stable round face.' if vertex_family
                                 else 'Closest Vertex requires a stable solid vertex and a stable planar face.')
            fields.add('source_vertex')
        if vertex_family:
            fields.add(ROUND_VERTEX_FAMILY)
        if mode in PLANAR_POINT_VECTOR_MODES or ray:
            _direction(link.get('vector'))
            fields.add('vector')
        if ray and ray.stores_opening_count:
            if not valid_ray_opening_count(mode,link.get(RATIONAL_BSPLINE_RAY_OPENINGS)):
                raise ValueError('The directed B-spline projection needs a reviewed opening count.')
            fields.add(RATIONAL_BSPLINE_RAY_OPENINGS)
        if mode == PLANAR_POINT_AXIS_VECTOR or mode in RATIONAL_SURFACE_RAY_AXIS_MODES:
            if mode == PLANAR_POINT_AXIS_VECTOR:
                validate_planar_point_direction(link.get(PROJECTION_DIRECTION_REFERENCE))
            else:
                validate_projection_direction(link.get(PROJECTION_DIRECTION_REFERENCE))
            if link[PROJECTION_DIRECTION_REFERENCE]['feature_id'] == target['feature_id']:
                raise ValueError('The construction direction must be a separate feature from the target face.')
            fields.add(PROJECTION_DIRECTION_REFERENCE)
        if mode in PLANAR_GEOMETRY_VECTOR_MODES:
            reference = link.get(PROJECTION_DIRECTION_REFERENCE)
            validate_point_geometry_guide(reference)
            if ((mode == PLANAR_POINT_GEOMETRY_VECTOR and kind not in (POINT_KIND, DATUM_POINT_KIND))
                    or reference['feature_id'] in (
                        link['source_id'], target['feature_id'])):
                raise ValueError('Model geometry must be separate from the projected point and target face.')
            fields.add(PROJECTION_DIRECTION_REFERENCE)
        if PLANAR_ROUND_POINT_REGION in link:
            if recipe is not None or ray or link[PLANAR_ROUND_POINT_REGION] not in PLANAR_ROUND_POINT_REGIONS:
                raise ValueError('Choose a valid fixed disk or ring for the planar point projection.')
            fields.add(PLANAR_ROUND_POINT_REGION)
        if PLANAR_ELLIPTIC_POINT_REGION in link:
            if (recipe is not None or ray or PLANAR_ROUND_POINT_REGION in link
                    or not valid_elliptic_point_region(link[PLANAR_ELLIPTIC_POINT_REGION])):
                raise ValueError('Choose a valid fixed ellipse and reviewed openings for the planar point projection.')
            fields.add(PLANAR_ELLIPTIC_POINT_REGION)
        if PLANAR_NATIVE_RAY_REGION in link:
            if (mode not in PLANAR_POINT_VECTOR_MODES
                    or PLANAR_ROUND_POINT_REGION in link or PLANAR_ELLIPTIC_POINT_REGION in link):
                raise ValueError('Native planar trim is available only for a directed point on that face.')
            parse_native_planar_ray_region(link[PLANAR_NATIVE_RAY_REGION])
            fields.add(PLANAR_NATIVE_RAY_REGION)
        if PLANAR_NATIVE_CLOSEST_REGION in link:
            if mode not in (*PLANAR_POINT_MODES, PLANAR_VERTEX_CLOSEST) or any(key in link for key in (
                    PLANAR_ROUND_POINT_REGION, PLANAR_ELLIPTIC_POINT_REGION, PLANAR_NATIVE_RAY_REGION)):
                raise ValueError('Native closest trim requires an independent closest point on that planar face.')
            parse_native_planar_closest_region(link[PLANAR_NATIVE_CLOSEST_REGION])
            fields.add(PLANAR_NATIVE_CLOSEST_REGION)
        if recipe is MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_RECIPE:
            count = link.get(MULTI_RECTANGULAR_BSPLINE_OPENINGS)
            if type(count) is not int or count not in (3,4):
                raise ValueError('Choose a reviewed count of three or four B-spline openings.')
            fields.add(MULTI_RECTANGULAR_BSPLINE_OPENINGS)
        if recipe is CHAMFERED_RATIONAL_BSPLINE_POINT_RECIPE or ray is CHAMFERED_BSPLINE_RAY_RECIPE:
            validate_chamfered_bspline_point_trim(link.get(CHAMFERED_BSPLINE_POINT_TRIM))
            fields.add(CHAMFERED_BSPLINE_POINT_TRIM)
        if recipe is OPENED_CHAMFERED_BSPLINE_POINT_RECIPE or ray is OPENED_CHAMFERED_BSPLINE_RAY_RECIPE:
            validate_opened_chamfered_bspline_trim(link.get(OPENED_CHAMFERED_BSPLINE_TRIM))
            fields.add(OPENED_CHAMFERED_BSPLINE_TRIM)
        if recipe is TOROIDAL_POINT_RECIPE or ray is TOROIDAL_RAY_RECIPE:
            region = link.get(TOROIDAL_POINT_REGION)
            if (region not in TOROIDAL_POINT_REGIONS
                    or ray is TOROIDAL_RAY_RECIPE and ray.is_trimmed(mode)==(region=='full-ring')):
                raise ValueError('Choose a valid fixed trim family for the toroidal point projection.')
            fields.add(TOROIDAL_POINT_REGION)
        if set(link) - fields:
            raise ValueError('Unexpected fields in a point projection recipe.')
        return
    if PROJECTION_DIRECTION_REFERENCE in link:
        if mode not in VECTOR_MODES:
            raise ValueError('Only Along Vector can use a construction direction.')
        validate_projection_direction(link[PROJECTION_DIRECTION_REFERENCE])
    if mode in SECTION_GROUP_MODES:
        topology = link.get('section_topology')
        validate_section_topology(topology, open_conics=mode == OPEN_CONE_SECTION)
        if mode == CYLINDER_ARC_CLAMP_MODE and topology != [{'closed': False, 'types': ['CIRCLE']}]:
            raise ValueError('A pinned cylindrical arc must keep exactly one open native circle.')
        if SPLINE_SECTION_ENDPOINT_OWNERS in link:
            validate_spline_section_endpoint_owners(link)
        if mode != FACE_PAIR_GROUP and has_nested_section_topology(topology):
            raise ValueError('Nested sections need two exact model faces.')
        if mode in (*EXACT_OPENED_CURTAIN_MODES, *EXACT_SPLINE_FACE_PAIR_MODES, *SPLINE_SPLINE_SECTION_MODES) and any(
                branch['closed'] or any(kind not in ('BEZIER', 'BSPLINE') for kind in branch['types'])
                for branch in topology):
            raise ValueError('The exact spline section must keep open native spline branches.')
        if mode == EXACT_SPLINE_LINE_SKETCH_SECTION and (
                len({tuple(branch['types']) for branch in topology}) != 1
                or any(branch['closed'] or branch['types'] not in (['BEZIER'], ['BSPLINE']) for branch in topology)):
            raise ValueError('The exact spline intersection must retain open native spline edges.')
        if mode == EXACT_SPLINE_LINE_RAIL_SECTION and any(
                branch != {'closed': False, 'types': ['LINE']} for branch in topology):
            raise ValueError('The exact spline rail section needs separate native straight edges.')
        if mode == EXACT_CLOSED_CONIC_RAIL_SECTION and topology != [{'closed': False, 'types': ['LINE']}] * 2:
            raise ValueError('The exact conic rail section needs two separate native straight edges.')
        if mode == EXACT_PERIODIC_SPLINE_RAIL_SECTION and (
                len(topology) % 2 or any(branch != {'closed': False, 'types': ['LINE']} for branch in topology)):
            raise ValueError('A periodic spline rail section needs separate pairs of straight native edges.')
        if mode == EXACT_PERIODIC_SPLINE_LINE_SECTION and (
                any(set(branch['types']) != {'BSPLINE'} for branch in topology)
                or any(branch['closed'] and (len(topology) != 1 or len(branch['types']) != 1)
                       for branch in topology)):
            raise ValueError('A periodic spline section needs one whole period or trimmed B-spline branches.')
        if mode == EXACT_CLOSED_CONIC_SKETCH_SECTION:
            types = {kind for branch in topology for kind in branch['types']}
            if (not 1 <= len(topology) <= 2 or len(types) != 1 or not types <= {'CIRCLE', 'ELLIPSE'}
                    or sum(len(branch['types']) for branch in topology) > 4
                    or any(branch['closed'] and (len(topology) != 1 or len(branch['types']) != 1)
                           for branch in topology)):
                raise ValueError('A closed sketch conic section must retain one whole conic or up to two trimmed branches.')
        if mode in EXACT_STATION_SKETCH_MODES and len(topology) != 1:
            raise ValueError('Exact Sketch Intersection needs one connected open native section.')
        if mode in (*EXACT_STATION_SKETCH_MODES, *EXACT_STATION_EXTRUDED_MODES) and any(
                branch['closed'] or any(kind not in ('LINE', 'BEZIER', 'BSPLINE') for kind in branch['types'])
                for branch in topology):
            raise ValueError('Exact Sketch Intersection needs open native sections.')
        if mode == PLANAR_SPLINE_ELLIPTIC_CLOSEST and not valid_elliptic_spline_witness(
                topology, link.get(ELLIPTIC_SPLINE_WITNESS)):
            raise ValueError('Invalid native elliptical spline projection witness.')
        if mode == PLANAR_SPLINE_ELLIPTIC_RIM_CLOSEST and not valid_elliptic_spline_rim_witness(
                topology, link.get(ELLIPTIC_SPLINE_WITNESS), link.get('section_roles')):
            raise ValueError('Invalid native elliptical spline circular rim witness.')
        if mode == PLANAR_SPLINE_ELLIPTIC_KNOT_RIM_CLOSEST and not valid_elliptic_spline_knot_rim_witness(
                topology, link.get(ELLIPTIC_SPLINE_WITNESS), link.get('section_roles')):
            raise ValueError('Invalid elliptical spline knot rim witness.')
        if mode == PLANAR_SPLINE_ELLIPTIC_MULTI_RIM_CLOSEST and not valid_elliptic_spline_multi_rim_witness(
                topology, link.get(ELLIPTIC_SPLINE_WITNESS), link.get('section_roles')):
            raise ValueError('Invalid elliptical spline multiple rim witness.')
        if mode == PLANAR_SPLINE_ELLIPTIC_INSIDE_RIM_CLOSEST and not valid_elliptic_spline_inside_rim_witness(
                topology, link.get(ELLIPTIC_SPLINE_WITNESS), link.get('section_roles')):
            raise ValueError('Invalid fully interior circular opening witness.')
        if mode == PLANAR_SPLINE_ELLIPTIC_ENDPOINT_RIM_CLOSEST and not valid_elliptic_spline_endpoint_rim_witness(
                topology, link.get(ELLIPTIC_SPLINE_WITNESS), link.get('section_roles')):
            raise ValueError('Invalid terminal circular opening witness.')
        if mode == PLANAR_SPLINE_ELLIPTIC_TWO_ENDPOINT_RIMS_CLOSEST and not valid_elliptic_spline_two_endpoint_rims_witness(
                topology, link.get(ELLIPTIC_SPLINE_WITNESS), link.get('section_roles')):
            raise ValueError('Invalid two-end circular opening witness.')
        if mode == PLANAR_SPLINE_ELLIPTIC_SHARED_ENDPOINT_RIM_CLOSEST and not valid_elliptic_spline_shared_endpoint_rim_witness(
                topology, link.get(ELLIPTIC_SPLINE_WITNESS), link.get('section_roles')):
            raise ValueError('Invalid shared circular endpoint witness.')
        if mode in ELLIPTIC_CLOSEST_MODES and (len(topology) != 1 or topology[0]['closed']
                or not valid_elliptic_roles(topology[0]['types'],link.get('section_roles'),
                                           pierced=mode != PLANAR_ELLIPTIC_DISK_CLOSEST,
                                           allow_elliptic=mode == PLANAR_ELLIPTIC_CONIC_OPENINGS_CLOSEST)):
            raise ValueError('An elliptical closest path must retain its native straight and rim roles.')
        if (mode in CENTRAL_SPLINE_SPHERE_SECTION_MODES and mode not in CENTRAL_SPLINE_SPHERE_MIXED_MODES
                and (len(topology) != 1 or topology[0]['types'] != ['CIRCLE'])):
            raise ValueError('Central spline Closest Point needs one native circular edge.')
        if mode in ROUND_SPLINE_MODES:
            expected = 'CIRCLE' if mode.endswith(('_sphere', '_torus')) else 'LINE'
            if (len(topology) != 1 or topology[0]['types'] != [expected]
                    or expected == 'LINE' and topology[0]['closed']):
                raise ValueError('A round spline projection must keep one native curve.')
    elif 'section_topology' in link:
        raise ValueError('A single projection cannot carry a linked intersection topology.')
    if mode == TRACKED_TWO_SKETCH_SECTION:
        if not valid_tracked_two_sketch_roles(link.get('section_roles'), topology):
            raise ValueError('Tracked sketch intersections need distinct ordered authored boundary pairs.')
    elif mode in REVERSING_SKETCH_MODES:
        validate = {
            EXACT_REVERSING_SKETCH_SECTION: valid_reversing_sketch_roles,
            EXACT_PROJECTIVE_REVERSING_SKETCH_SECTION: valid_reversing_sketch_roles,
            EXACT_PIECEWISE_PROJECTIVE_SKETCH_SECTION: lambda roles, topology: valid_piecewise_projective_witness(
                roles, topology, link.get(GUIDE_STATION_LAWS)),
            EXACT_ALIGNED_PROJECTIVE_SKETCH_SECTION: lambda roles, topology: valid_piecewise_projective_witness(
                roles, topology, link.get(GUIDE_STATION_LAWS), aligned_knots=True),
            EXACT_MULTI_REVERSING_SKETCH_SECTION: valid_multi_reversing_sketch_roles,
            EXACT_MULTI_PROJECTIVE_SKETCH_SECTION: valid_multi_reversing_sketch_roles,
            EXACT_PAIRED_REVERSING_SKETCH_SECTION: valid_paired_reversing_sketch_roles,
            EXACT_ALIGNED_REVERSING_SKETCH_SECTION: lambda roles, topology: valid_paired_reversing_sketch_roles(
                roles, topology, aligned_knots=True),
        }[mode]
        if not validate(link.get('section_roles'), topology):
            raise ValueError('The reversing spline section needs a complete directed boundary witness.')
    elif mode == EXACT_OPEN_CONIC_RAIL_SECTION:
        if not valid_open_conic_rail_roles(link.get('section_roles'), topology):
            raise ValueError('The open conic section needs ordered straight rail identities.')
    elif mode == EXACT_OPEN_CONIC_ARC_SECTION:
        if not valid_open_conic_arc_roles(link.get('section_roles'), topology):
            raise ValueError('The open conic arc section needs ordered finite analytic branch boundaries.')
    elif mode == EXACT_MATCHED_CONIC_SKETCH_SECTION:
        if not valid_matched_conic_roles(link.get('section_roles'), topology):
            raise ValueError('The matched open conics need ordered analytic branch identities.')
    elif mode == EXACT_MATCHED_CLOSED_CONIC_SKETCH_SECTION:
        if not valid_matched_closed_conic_roles(link.get('section_roles'), topology):
            raise ValueError('The complete conic pair needs two ordered periodic branch identities.')
    elif mode == EXACT_MATCHED_MIXED_CONIC_SKETCH_SECTION:
        if not valid_matched_mixed_conic_roles(link.get('section_roles'), topology):
            raise ValueError('The mixed conic pair needs two ordered branches of the original open trim.')
    elif mode in (CYLINDER_RAIL_SECTION, CONIC_RAIL_SECTION):
        validate_roles = valid_conic_rail_roles if mode == CONIC_RAIL_SECTION else valid_rail_roles
        roles = link.get('section_roles')
        if (not validate_roles(roles) or len(roles) != len(topology)
                or any(chain != {'closed': False, 'types': ['LINE']} for chain in topology)):
            raise ValueError('The exact conic section needs ordered straight rail identities.')
    elif mode in CROSS_CYLINDER_MODES:
        roles = link.get('section_roles')
        if (not valid_cross_cylinder_roles(roles) or len(roles) != len(topology)
                or any(chain != {'closed': False, 'types': ['ELLIPSE']} for chain in topology)):
            raise ValueError('The crossed-cylinder section must keep ordered native elliptical arcs.')
    elif mode == CONE_PLANE_ELLIPSE_SECTION:
        if (not valid_cone_plane_ellipse_roles(link.get('section_roles')) or len(topology) != 1
                or topology[0]['types'] != ['ELLIPSE']):
            raise ValueError('The exact inclined cone section needs one native ellipse or elliptical arc.')
    elif mode in CONE_WINDOW_LINK_MODES:
        validate_cone_window_donors(link)
    elif mode in TWO_WINDOW_SECTION_MODES:
        validate_two_window_donors(link)
    elif mode in (CYLINDER_SECTOR_OPENING_PLANE_SECTION, PLATE_CLIPPED_SECTOR_SECTION):
        if not valid_cylinder_sector_opening_plane_roles(link.get('section_roles'), topology):
            raise ValueError('The cylinder sector window section requires three oriented ellipse arcs with ordered side and rim ownership.')
    elif mode == CYLINDER_OPENING_PLANE_SECTION:
        if not valid_cylinder_opening_plane_roles(link.get('section_roles'), topology):
            raise ValueError('The cylinder window section requires two oriented ellipse arcs with distinct rim ownership.')
    elif mode == CYLINDER_PLANE_SECTION:
        if (not valid_cylinder_plane_roles(link.get('section_roles')) or len(topology) != 1
                or topology[0]['types'] != ['ELLIPSE']):
            raise ValueError('The exact inclined cylinder section needs one native ellipse or elliptical arc.')
    elif mode == SPHERE_PAIR_SECTION:
        if (not valid_sphere_pair_anchor(link.get(SPHERE_PAIR_ANCHOR))
                or not valid_sphere_pair_roles(link.get('section_roles'), topology)):
            raise ValueError('The exact spherical pair needs a frame anchor and ordered latitude branch identities.')
    elif mode == SPHERICAL_PATCH_PAIR_SECTION:
        if (not valid_sphere_pair_anchor(link.get(SPHERE_PAIR_ANCHOR))
                or not valid_spherical_patch_pair_roles(link.get('section_roles'), topology)):
            raise ValueError('The exact spherical patch pair needs a frame anchor and ordered native boundary branches.')
    elif mode == SPHERE_BAND_ARCS_SECTION:
        if not valid_sphere_band_arc_roles(link.get('section_roles'), topology):
            raise ValueError('The split spherical band must keep distinct sectors and endpoint owners.')
    elif mode == SPHERE_SECTOR_ARCS_SECTION:
        if not valid_sphere_sector_arc_roles(link.get('section_roles'), topology):
            raise ValueError('The split spherical sector must keep distinct sectors and endpoint owners.')
    elif mode == SPHERE_PLANE_ARCS_SECTION:
        if not valid_sphere_plane_arc_roles(link.get('section_roles'), topology):
            raise ValueError('The split spherical section must keep distinct angular sectors.')
    elif mode == SPHERE_PLANE_SECTION:
        if (not valid_sphere_plane_roles(link.get('section_roles')) or len(topology) != 1
                or topology[0]['types'] != ['CIRCLE']):
            raise ValueError('The exact spherical section must keep one native circle or arc.')
    elif mode in (TORUS_AXIAL_ARCS_SECTION, TORUS_MERIDIAN_ARCS_SECTION):
        check_roles = (valid_torus_meridian_arc_roles if mode == TORUS_MERIDIAN_ARCS_SECTION
                       else valid_torus_axial_arc_roles)
        if not check_roles(link.get('section_roles'), topology):
            raise ValueError('The split torus section must keep its branches and distinct angular sectors.')
    elif mode in (TORUS_MERIDIAN_SECTION, TORUS_AXIAL_SECTION):
        roles = link.get('section_roles')
        valid_roles = valid_torus_meridian_roles if mode == TORUS_MERIDIAN_SECTION else valid_torus_axial_roles
        if (not valid_roles(roles) or len(roles) != len(topology)
                or any(chain['types'] != ['CIRCLE'] for chain in topology)):
            raise ValueError('The torus section must keep its signed native circular branches.')
    elif mode == INCLINED_TORUS_MIXED_CONTACTS:
        if not valid_inclined_mixed_contact_roles(link.get('section_roles'), topology):
            raise ValueError('The mixed torus section must retain the ordered open arc and the same closed branch.')
    elif mode == INCLINED_TORUS_TWO_OPEN_CONTACTS:
        if not valid_inclined_two_open_contact_roles(link.get('section_roles'), topology):
            raise ValueError('The two open torus arcs must retain their ordered branches and both crossing contacts.')
    elif mode == INCLINED_TORUS_ONE_CONTACT:
        if not valid_inclined_one_contact_roles(link.get('section_roles'), topology):
            raise ValueError('The two torus arcs must retain their ordered branches and the same crossing side.')
    elif mode == INCLINED_TORUS_CROSSING:
        if not valid_inclined_crossing_roles(link.get('section_roles'), topology):
            raise ValueError('The crossing torus section must keep two ordered complete native circles.')
    elif mode == INCLINED_TORUS_SECTION:
        roles = link.get('section_roles')
        if (not valid_inclined_torus_roles(roles) or len(roles) != len(topology)
                or any(chain != {'closed': False, 'types': ['CIRCLE']} for chain in topology)):
            raise ValueError('The inclined torus section must keep ordered native circular arcs.')
    elif mode == OPEN_CONE_SECTION:
        roles = link.get('section_roles')
        if (not valid_open_cone_roles(roles) or len(roles) != len(topology)
                or any(chain != {'closed': False, 'types': [role.split(':')[0].upper()]}
                       for chain, role in zip(topology, roles, strict=True))):
            raise ValueError('The open cone section must keep its ordered native conic arcs.')
    elif mode in (COAXIAL_ROUND_SECTION, TOROIDAL_ROUND_SECTION):
        roles = link.get('section_roles')
        validate_roles = valid_toroidal_section_roles if mode == TOROIDAL_ROUND_SECTION else valid_circular_section_roles
        if (not validate_roles(roles) or len(roles) != len(topology)
                or any(chain['types'] != ['CIRCLE'] for chain in topology)):
            raise ValueError('The exact coaxial section needs ordered native circular identities.')
    elif mode in MERIDIAN_RIM_SPLINE_ROLES:
        roles = link.get('section_roles')
        if (topology != [{'closed': False, 'types': ['CIRCLE']}]
                or not isinstance(roles, list) or len(roles) != 1 or roles[0] not in MERIDIAN_RIM_SPLINE_ROLES[mode]):
            if mode == TORUS_MERIDIAN_CLAMP:
                raise ValueError('A torus meridian spline needs one exact arc and one minor-rim clamp role.')
            raise ValueError('A spherical meridian spline needs one exact arc and one latitude-rim clamp role.')
    elif mode in (*SECTOR_SPLINE_MODES, *EQUATORIAL_SECTOR_MODES):
        roles = link.get('section_roles')
        torus = mode == EQUATORIAL_SECTOR_MODES_BY_KIND[cad.GeomType.TORUS]
        allowed_roles = (TOROIDAL_EQUATORIAL_ROLES if torus else SECTOR_SPLINE_ROLES
                         if mode in SECTOR_SPLINE_MODES else EQUATORIAL_SECTOR_ROLES)
        if not isinstance(roles, list) or len(roles) != 1 or roles[0] not in allowed_roles:
            message = ('A sector spline projection needs one named side boundary.' if mode in SECTOR_SPLINE_MODES
                       else 'An equatorial sector spline needs an exact angular clamp.')
            raise ValueError(message)
        if torus:
            ring = link.get('section_ring')
            if ring not in TOROIDAL_EQUATORIAL_RINGS or roles[0] == 'unclamped-azimuth' and '-minor-' not in ring:
                raise ValueError('An equatorial torus projection needs one stable ring or minor rim.')
    elif mode in CYLINDER_CORNER_MODES:
        roles, corners = link.get('section_roles'), link.get('section_corner_roles')
        expected = {**CYLINDER_SPATIAL_SPLINE_SIDE_TYPES, **CYLINDER_SPATIAL_SPLINE_CLAMP_TYPES}
        corners_to_roles = {
            'start-bottom': {'cylinder-azimuth-start', 'cylinder-lower-rim'},
            'start-top': {'cylinder-azimuth-start', 'cylinder-upper-rim'},
            'end-bottom': {'cylinder-azimuth-end', 'cylinder-lower-rim'},
            'end-top': {'cylinder-azimuth-end', 'cylinder-upper-rim'},
        }
        pair = mode in CYLINDER_TWO_CORNER_MODES
        opposite_rim = mode in CYLINDER_CORNER_OPPOSITE_RIM_MODES
        opposite = opposite_rim or mode in CYLINDER_CORNER_OPPOSITE_SIDE_MODES
        error = ('The spatial cylinder projection needs both opposite endpoint corners in order.' if pair else
                 'The spatial cylinder projection needs one corner and its opposite angular side in order.'
                 if opposite and not opposite_rim else
                 'The spatial cylinder projection needs one corner and its opposite axial rim in order.'
                 if opposite_rim else 'The spatial cylinder projection needs one owned endpoint corner.')
        if (not isinstance(roles, list) or len(roles) != (3 if pair or opposite else 2)
                or roles.count('cylinder-spatial-rail') != 1
                or any(not isinstance(role, str) or role not in expected for role in roles)
                or topology != [{'closed': False, 'types': [expected[role] for role in roles]}]
                or not isinstance(corners, list) or len(corners) != (2 if pair else 1)
                or any(not isinstance(record, list) or len(record) != 2 or type(record[0]) is not int
                       or not isinstance(record[1], str) or record[1] not in corners_to_roles for record in corners)):
            raise ValueError(error)
        if pair:
            (start_idx, start), (end_idx, end) = corners
            first_side, first_rim = start.split('-')
            last_side, last_rim = end.split('-')
            if (start_idx != 0 or end_idx != 3 or roles[1] != 'cylinder-spatial-rail'
                    or first_side == last_side or first_rim == last_rim
                    or roles[0] not in corners_to_roles[start] or roles[-1] not in corners_to_roles[end]):
                raise ValueError(error)
        elif opposite:
            index, owned = corners[0]
            other = ('cylinder-upper-rim' if owned.endswith('-bottom') else 'cylinder-lower-rim') if opposite_rim else (
                'cylinder-azimuth-end' if owned.startswith('start-') else 'cylinder-azimuth-start')
            if (index not in (0, 3) or roles[1] != 'cylinder-spatial-rail'
                    or roles[0 if index == 0 else -1] not in corners_to_roles[owned]
                    or roles[-1 if index == 0 else 0] != other):
                raise ValueError(error)
        else:
            index = 0 if roles[1] == 'cylinder-spatial-rail' else 2
            if corners[0][0] != index or roles[index//2] not in corners_to_roles[corners[0][1]]:
                raise ValueError(error)
    elif mode in (CYLINDER_SPATIAL_SPLINE_SIDE_RIM, CYLINDER_WEIGHTED_SPATIAL_SIDE_RIM):
        roles = link.get('section_roles')
        expected = {**CYLINDER_SPATIAL_SPLINE_SIDE_TYPES, **CYLINDER_SPATIAL_SPLINE_CLAMP_TYPES}
        if (not isinstance(roles, list) or len(roles) != 3 or roles[1] != 'cylinder-spatial-rail'
                or any(not isinstance(role, str) or role not in expected for role in roles)
                or {expected[roles[0]], expected[roles[2]]} != {'LINE', 'CIRCLE'}
                or topology != [{'closed': False, 'types': [expected[role] for role in roles]}]):
            raise ValueError('The exact cylindrical rail must keep one angular side and one axial rim in order.')
    elif mode in (CYLINDER_SPATIAL_SPLINE_TWO_SIDES, CYLINDER_WEIGHTED_SPATIAL_TWO_SIDES):
        roles = link.get('section_roles')
        expected = CYLINDER_SPATIAL_SPLINE_SIDE_TYPES
        if (not isinstance(roles, list) or len(roles) != 3 or roles[1] != 'cylinder-spatial-rail'
                or any(not isinstance(role, str) or role not in expected for role in roles)
                or set(roles[::2]) != {'cylinder-azimuth-start', 'cylinder-azimuth-end'}
                or topology != [{'closed': False, 'types': [expected[role] for role in roles]}]):
            raise ValueError('The exact cylindrical rail must keep both opposite angular sides in the original order.')
    elif mode in (CYLINDER_SPATIAL_SPLINE_SIDE, CYLINDER_WEIGHTED_SPATIAL_SIDE):
        roles = link.get('section_roles')
        expected = CYLINDER_SPATIAL_SPLINE_SIDE_TYPES
        if (not isinstance(roles, list) or len(roles) != 2 or 'cylinder-spatial-rail' not in roles
                or any(not isinstance(role, str) or role not in expected for role in roles)
                or roles[0] == roles[1]
                or topology != [{'closed': False, 'types': [expected[role] for role in roles]}]):
            raise ValueError('The exact cylindrical rail must keep one spatial piece and one owned angular side.')
    elif mode in (CYLINDER_SPATIAL_SPLINE_TWO_RIMS, CYLINDER_WEIGHTED_SPATIAL_TWO_RIMS):
        roles = link.get('section_roles')
        expected = CYLINDER_SPATIAL_SPLINE_CLAMP_TYPES
        if (not isinstance(roles, list) or len(roles) != 3 or roles[1] != 'cylinder-spatial-rail'
                or any(not isinstance(role, str) or role not in expected for role in roles)
                or set(roles[::2]) != {'cylinder-lower-rim', 'cylinder-upper-rim'}
                or topology != [{'closed': False, 'types': [expected[role] for role in roles]}]):
            raise ValueError('The exact cylindrical rail must keep both opposite rims in the original order.')
    elif mode in (CYLINDER_SPATIAL_SPLINE_CLAMP, CYLINDER_WEIGHTED_SPATIAL_CLAMP):
        roles = link.get('section_roles')
        expected = CYLINDER_SPATIAL_SPLINE_CLAMP_TYPES
        if (not isinstance(roles, list) or len(roles) != 2 or 'cylinder-spatial-rail' not in roles
                or any(not isinstance(role, str) or role not in expected for role in roles)
                or roles[0] == roles[1]
                or topology != [{'closed': False, 'types': [expected[role] for role in roles]}]):
            raise ValueError('The exact cylindrical rail must keep one spatial piece and one owned axial rim arc.')
    elif mode in CENTRAL_SPLINE_SPHERE_MIXED_MODES:
        roles = link.get('section_roles')
        if (len(topology) != 1 or topology[0]['closed'] or not isinstance(roles, list)
                or not 2 <= len(roles) <= CENTRAL_SPLINE_SPHERE_MIXED_MAX_PIECES
                or any(not isinstance(role, str) or role not in CENTRAL_SPLINE_SPHERE_MIXED_ROLES for role in roles)
                or len(set(roles)) < 2 or 'inside-middle' not in roles
                or any(a == b for a, b in zip(roles, roles[1:]))
                or topology[0]['types'] != ['CIRCLE'] * len(roles)):
            raise ValueError('The central spline must keep both a spherical face arc and a latitude rim arc.')
    elif mode == TILTED_ELLIPSE_CONE_SECTOR_CLIPPED:
        roles = link.get('section_roles')
        if (len(topology) != 1 or topology[0]['closed'] or not isinstance(roles, list)
                or not 3 <= len(roles) <= TILTED_CONE_SECTOR_COMBINED_LIMIT or 'inside-middle' not in roles
                or any(not isinstance(role, str) or role not in TILTED_CONE_SECTOR_COMBINED_TYPES for role in roles)
                or any(a == b for a, b in zip(roles, roles[1:]))
                or not {'start-middle', 'end-middle'} & set(roles)
                or not {'inside-bottom', 'inside-top'} & set(roles)
                or topology[0]['types'] != [TILTED_CONE_SECTOR_COMBINED_TYPES[role] for role in roles]):
            raise ValueError('Invalid native conical generator, side and rim path.')
    elif mode in TILTED_ELLIPSE_CONE_SINGLE_SIDE_CORNER_MODES:
        side = 'start' if mode == TILTED_ELLIPSE_CONE_START_SIDE_CORNERS else 'end'
        corner_roles = {side+'-bottom', side+'-top'}
        corners = link.get('section_corner_roles')
        if (len(topology) != 1 or topology[0]['closed'] or topology[0]['types'] != ['LINE']
                or link.get('section_roles') != [side+'-middle'] or not isinstance(corners, list)
                or not 1 <= len(corners) <= 2
                or any(not isinstance(item, list) or len(item) != 2 or type(item[0]) is not int
                       or item[0] not in (0, 1) or not isinstance(item[1], str) or item[1] not in corner_roles
                       for item in corners)
                or len(corners) == 2 and (corners[0][0] != 0 or corners[1][0] != 1 or corners[0][1] == corners[1][1])):
            raise ValueError('Invalid native closest conical generator with endpoint corners.')
    elif mode in (TILTED_ELLIPSE_SECTOR_CORNERS_CLOSEST, TILTED_ELLIPSE_CONE_SECTOR_CORNERS):
        roles, corners = link.get('section_roles'), link.get('section_corner_roles')
        conical = mode == TILTED_ELLIPSE_CONE_SECTOR_CORNERS
        piece_types = TILTED_CONE_SECTOR_COMBINED_TYPES if conical else TILTED_SECTOR_COMBINED_TYPES
        corner_roles = TILTED_CONE_SECTOR_CORNER_ROLES if conical else TILTED_SECTOR_CORNER_ROLES
        max_pieces = TILTED_CONE_SECTOR_COMBINED_LIMIT if conical else TILTED_SECTOR_COMBINED_MAX_PIECES
        if (len(topology) != 1 or topology[0]['closed'] or not isinstance(roles, list)
                or not 2 <= len(roles) <= max_pieces
                or 'inside-middle' not in roles or not isinstance(corners, list) or not 1 <= len(corners) <= 4
                or any(not isinstance(role, str) or role not in piece_types for role in roles)
                or topology[0]['types'] != [piece_types[role] for role in roles]
                or any(not isinstance(item, list) or len(item) != 2 or type(item[0]) is not int
                       or not 0 <= item[0] <= len(roles) or not isinstance(item[1], str)
                       or item[1] not in corner_roles for item in corners)
                or any(a[0] >= b[0] for a, b in zip(corners, corners[1:]))):
            raise ValueError('Invalid native closest cone corner plateaus or boundary roles.' if conical
                             else 'Invalid native closest cylinder corner plateaus or boundary roles.')
    elif mode in TILTED_ELLIPSE_SECTOR_CLIPPED_MODES:
        roles = link.get('section_roles')
        both = mode == TILTED_ELLIPSE_SECTOR_BOTH_SIDES_CLOSEST
        if (len(topology) != 1 or topology[0]['closed'] or not isinstance(roles, list)
                or len(roles) != (3 if both else 2) or roles.count('inside-middle') != 1
                or any(not isinstance(role, str) or role not in TILTED_ELLIPSE_SECTOR_SIDE_TYPES for role in roles)
                or len(set(roles)) != len(roles) or both and roles[1] != 'inside-middle'
                or topology[0]['types'] != [TILTED_ELLIPSE_SECTOR_SIDE_TYPES[role] for role in roles]):
            raise ValueError('Invalid native tilted cylindrical sector side topology.')
    elif mode == TILTED_ELLIPSE_CONE_SECTOR_SIDES:
        roles = link.get('section_roles')
        if (len(topology) != 1 or topology[0]['closed'] or not isinstance(roles, list)
                or len(roles) not in (2, 3) or roles.count('inside-middle') != 1
                or any(not isinstance(role, str) or role not in TILTED_CONE_SECTOR_SIDE_TYPES for role in roles)
                or len(set(roles)) != len(roles) or len(roles) == 3 and roles[1] != 'inside-middle'
                or topology[0]['types'] != [TILTED_CONE_SECTOR_SIDE_TYPES[role] for role in roles]):
            raise ValueError('Invalid native tilted conical angular side topology.')
    elif mode in TILTED_ELLIPSE_CONE_MIXED_MODES:
        closed = mode == TILTED_CLOSED_ELLIPSE_CONE_MIXED
        roles = link.get('section_roles')
        if (len(topology) != 1 or topology[0]['closed'] != closed or not isinstance(roles, list)
                or not (3 if closed else 2) <= len(roles) <= 5 or 'inside-middle' not in roles
                or any(not isinstance(role, str) or role not in TILTED_ELLIPSE_CONE_MIXED_TYPES for role in roles)
                or len(set(roles)) < 2 or any(a == b for a, b in zip(roles, roles[1:]))
                or topology[0]['types'] != [TILTED_ELLIPSE_CONE_MIXED_TYPES[role] for role in roles]):
            raise ValueError('Invalid native tilted conical side and rim topology.')
    elif mode in TILTED_ELLIPSE_MIXED_CYLINDER_MODES:
        closed = mode == TILTED_CLOSED_ELLIPSE_CYLINDER_RIMS_CLOSEST
        roles = link.get('section_roles')
        if (len(topology) != 1 or topology[0]['closed'] != closed or not isinstance(roles, list)
                or not (3 if closed else 2) <= len(roles) <= TILTED_ELLIPSE_RIM_MAX_PIECES
                or any(not isinstance(role, str) or role not in TILTED_ELLIPSE_RIM_TYPES for role in roles)
                or len(set(roles)) < 2 or 'inside-middle' not in roles
                or any(a == b for a, b in zip(roles, roles[1:]))
                or topology[0]['types'] != [TILTED_ELLIPSE_RIM_TYPES[role] for role in roles]):
            raise ValueError('Invalid native tilted cylindrical side and rim topology.')
    elif mode in PIECEWISE_ROUND_CLOSEST_MODES:
        roles = link.get('section_roles')
        cylinder = mode == PIECEWISE_CYLINDER_CLOSEST
        limit = {PIECEWISE_CYLINDER_CLOSEST:5,PIECEWISE_CONE_CLOSEST:PIECEWISE_CONE_MAX_PIECES,
                 PIECEWISE_SPHERE_CLOSEST:PIECEWISE_SPHERE_MAX_PIECES,
                 PIECEWISE_TORUS_CLOSEST:PIECEWISE_TORUS_MAX_PIECES,
                 PIECEWISE_TORUS_ARC_CLOSEST:PIECEWISE_TORUS_MAX_PIECES,
                 CONIC_SPHERE_SECTOR_CLOSEST:CONIC_SPHERE_SECTOR_MAX_PIECES,
                 CONIC_SPHERE_BAND_CLOSEST:CONIC_SPHERE_BAND_MAX_PIECES}[mode]
        types = ('CIRCLE',) if mode in (PIECEWISE_SPHERE_CLOSEST, PIECEWISE_TORUS_CLOSEST, PIECEWISE_TORUS_ARC_CLOSEST, CONIC_SPHERE_SECTOR_CLOSEST, CONIC_SPHERE_BAND_CLOSEST) else ('LINE','CIRCLE','BEZIER')
        sector_conic = mode == CONIC_SPHERE_SECTOR_CLOSEST
        band_conic = mode == CONIC_SPHERE_BAND_CLOSEST
        allowed = (CONIC_SPHERE_BAND_ROLES if band_conic else CONIC_SPHERE_SECTOR_ROLES if sector_conic
                   else PIECEWISE_CYLINDER_ROLES)
        closed = len(topology) == 1 and topology[0]['closed']
        if closed and band_conic:
            allowed = CONIC_SPHERE_BAND_CLOSED_ROLES
            limit = 5
        if (len(topology) != 1 or closed and not band_conic or not isinstance(roles,list)
                or len(roles) != len(topology[0]['types']) or not 1 <= len(roles) <= limit
                or any(not isinstance(role,str) or role not in allowed for role in roles)
                or (cylinder or sector_conic) and len(set(roles)) != len(roles)
                or sector_conic and ((len(roles) > 1) != ('inside-middle' in roles)
                                     or len(roles) == 3 and roles[1] != 'inside-middle')
                or band_conic and (not set(roles) & CONIC_SPHERE_LATITUDE_ROLES
                                   or any(a == b for a, b in zip(roles, roles[1:])))
                or any(t not in types for t in topology[0]['types'])):
            raise ValueError('Invalid native round closest path topology or boundary roles.')
    elif mode in CIRCULAR_BOUNDARY_ROLE_MODES:
        topology = link['section_topology']
        if (len(topology) != 1 or not validated_circular_roles(
                link.get('section_roles'), topology[0]['types'], allow_outer=mode in ECCENTRIC_PLANAR_MODES,
                allow_polygon=mode in PIERCED_POLYGON_MODES)):
            raise ValueError('Invalid native planar nearest circular boundary roles.')
    elif mode == WEIGHTED_SPLINE_AXIS_SWITCH:
        routes=link.get('section_roles')
        if (not isinstance(routes,list) or len(routes)!=len(topology) or not 1<=len(routes)<=128
                or any(not isinstance(route,str) or not 1<=len(route)<=128 or set(route)-{'u','v'}
                       or any(a==b for a,b in zip(route,route[1:])) for route in routes)
                or routes!=sorted(routes) or not any(len(route)>1 for route in routes)):
            raise ValueError('The weighted spline section needs its ordered native axis routes.')
    elif mode == TRACKED_GENERIC_CYLINDER_RAILS:
        if topology != TRACKED_GENERIC_CYLINDER_TOPOLOGY or not valid_tracked_rail_order(link.get('section_roles')):
            raise ValueError('The tracked cylinder intersection needs two distinct directed rail identities.')
    elif mode in (TRACKED_GENERIC_SPHERICAL_ARCS, SPHERICAL_SEAM_NORMALIZED_ARCS):
        if not valid_tracked_spherical_order(link.get('section_roles'), topology):
            raise ValueError('The tracked sphere intersection needs distinct directed open arc identities.')
    elif mode not in (*ELLIPTIC_CLOSEST_MODES, *ELLIPTIC_SPLINE_RIM_MODES) and 'section_roles' in link:
        raise ValueError('Only a finite round closest path has authored boundary roles.')
    if 'section_corner_roles' in link and mode not in (*CYLINDER_CORNER_MODES, TILTED_ELLIPSE_SECTOR_CORNERS_CLOSEST, TILTED_ELLIPSE_CONE_SECTOR_CORNERS, *TILTED_ELLIPSE_CONE_SINGLE_SIDE_CORNER_MODES):
        raise ValueError('Only a combined tilted sector projection can store corner plateaus.')
    if 'section_ring' in link and mode != EQUATORIAL_SECTOR_MODES_BY_KIND[cad.GeomType.TORUS]:
        raise ValueError('Only an equatorial torus projection can store a ring or minor rim.')
    if mode in FACE_PAIR_MODES:
        first, second = link.get('source_face'), link.get('target_face')
        if (link.get('kind') != 'face' or not _exact_face_reference(first) or not _exact_face_reference(second)
                or first['feature_id'] != link.get('source_id') or first['feature_id'] == second['feature_id']
                or reference_support_identity(first) == reference_support_identity(second)
                or any(field in link for field in ('curve', 'vector', 'target_sketch'))):
            raise ValueError('Face section needs two exact faces from different body features.')
        if mode == PLATE_CLIPPED_SECTOR_SECTION:
            validate_plate_end_owners(link)
        if mode == EXACT_REVOLUTION_PLANE_SECTION:
            validate_revolution_section_link(link)
        if mode == TRACKED_PHYSICAL_SEAM_SECTION:
            validate_physical_seam_link(link)
        if mode == TRACKED_CLOSED_REVOLUTION_SECTION:
            validate_closed_revolution_link(link)
        if mode == TRACKED_CONVEX_INTERIOR_SECTION:
            validate_convex_interior_link(link)
        if mode == TRACKED_CONVEX_GRAPH_SECTION:
            validate_convex_graph_link(link)
        if mode == TRACKED_PARTITIONED_INTERIOR_SECTION:
            validate_partitioned_link(link)
        if mode == TRACKED_PHYSICAL_OPEN_SECTION:
            validate_physical_open_link(link)
        if mode == TRACKED_GENERIC_TRIM:
            owners = link.get(GENERIC_TRIM_ENDPOINTS)
            ellipse = link.get(GENERIC_TRIM_PLATE_ELLIPSE) is True
            if GENERIC_TRIM_PLATE_ELLIPSE in link and not ellipse:
                raise ValueError(GENERIC_TRIM_LOST)
            if not valid_tracked_trim_layout(topology, owners, ellipse=ellipse):
                raise ValueError('The tracked inclined ellipse needs two to six directed elliptical arcs.' if ellipse else
                                 'The tracked trim section needs three to sixteen directed straight branches.')
            validate_generic_trim_endpoints(owners, (first, second))
            if GENERIC_ROUND_OPENING_WITNESSES in link:
                validate_round_opening_witnesses(link)
            elif ellipse and any(reference_kind(owner['edge']) in ('CIRCLE','ELLIPSE')
                                 for pair in owners for owner in pair):
                raise ValueError(GENERIC_TRIM_LOST)
        return
    if link.get('kind') != 'sketch_curve' or 'source_face' in link:
        raise ValueError('Project to Surface requires a named sketch curve.')
    if mode in SKETCH_PAIR_MODES:
        target = link.get('target_sketch')
        if (not isinstance(target, dict) or set(target) != {'feature_id', 'curve'}
                or not isinstance(target['feature_id'], str) or not target['feature_id']
                or target['feature_id'] == link.get('source_id')
                or any(not isinstance(key, str) or not 1 <= len(key) <= 1024
                       for key in (link.get('curve'), target['curve']))
                or 'target_face' in link or 'vector' in link):
            raise ValueError('Intersection Curve requires named curves from two different earlier sketches.')
        return
    if 'target_sketch' in link:
        raise ValueError('A surface projection cannot also reference a second sketch.')
    target = link.get('target_face')
    if not _exact_face_reference(target) or not isinstance(link.get('curve'), str):
        raise ValueError('Project to Surface requires a stable named curve and body-local face.')
    if mode in VECTOR_MODES:
        _direction(link.get('vector'))
    elif (mode not in ('normal', 'normal_curve', *LINEAR_CLOSEST_MODES, *ANALYTIC_INTERSECTION_MODES, *ROUND_SPLINE_MODES,
                      *CIRCULAR_CLOSEST_MODES, *ADVANCED_SURFACE_SKETCH_MODES, *CURTAIN_GROUP_MODES, *EXACT_SPLINE_SECTION_MODES) or 'vector' in link):
        raise ValueError('Invalid sketch surface projection mode or vector.')


class SurfaceProjectionReferenceLost(ValueError):
    """A source identity disappeared, distinct from an invalid new projection."""


def surface_projection_target_id(link):
    field = 'target_sketch' if link['direction_mode'] in SKETCH_PAIR_MODES else 'target_face'
    return link[field]['feature_id']


def same_surface_projection(first, second):
    if first.get('operation') != PROJECT_SURFACE or second.get('operation') != PROJECT_SURFACE:
        return False
    a_mode, b_mode = first['direction_mode'], second['direction_mode']
    if (a_mode == b_mode and a_mode in FACE_PAIR_MODES
            or a_mode in _GENERIC_FACE_PAIR_MODES and b_mode in _GENERIC_FACE_PAIR_MODES
            or a_mode in SPLINE_SPLINE_SECTION_MODES and b_mode in SPLINE_SPLINE_SECTION_MODES):
        a, b = first['source_face'], first['target_face']
        c, d = second['source_face'], second['target_face']
        return (a == c and b == d) or (a == d and b == c)
    if a_mode == b_mode and a_mode in REVERSING_SKETCH_MODES:
        return all(first.get(key) == second.get(key) for key in ('source_id', 'curve', 'target_sketch'))
    if ((a_mode == b_mode and a_mode in SKETCH_PAIR_MODES)
            or a_mode in (TRACKED_TWO_SKETCH_SECTION, SKETCH_PAIR_GROUP)
            and b_mode in (TRACKED_TWO_SKETCH_SECTION, SKETCH_PAIR_GROUP)):
        def sources(link):
            target = link['target_sketch']
            return {(link['source_id'], link['curve']), (target['feature_id'], target['curve'])}

        return sources(first) == sources(second)
    fields = ('source_id', 'curve', 'point_name', 'source_vertex', 'target_face', 'direction_mode',
              PLANAR_ROUND_POINT_REGION, PLANAR_ELLIPTIC_POINT_REGION, TOROIDAL_POINT_REGION, ROUND_VERTEX_FAMILY,
              RATIONAL_BSPLINE_RAY_OPENINGS, PLANAR_NATIVE_RAY_REGION, PLANAR_NATIVE_CLOSEST_REGION,
              PLANAR_SPLINE_BOUNDARY_WITNESS, CHAMFERED_BSPLINE_POINT_TRIM, OPENED_CHAMFERED_BSPLINE_TRIM, GENERIC_APPROXIMATE_TOLERANCE, GENERIC_INDEPENDENT_TRIM_WITNESS, GENERIC_APPROXIMATE_PERIODIC_CHART)
    if not all(first.get(key) == second.get(key) for key in fields):
        return False
    a_ref, b_ref = (link.get(PROJECTION_DIRECTION_REFERENCE) for link in (first, second))
    return a_ref == b_ref if a_ref is not None or b_ref is not None else first.get('vector') == second.get('vector')


def _section_geometry(link, pieces, plane, *, creating=False):
    from UI.model.sketch_links import LinkedSketchGeometry

    section = group_section_pieces(pieces, plane, allow_nested_loops=link['direction_mode'] == FACE_PAIR_GROUP)
    topology = section_topology_record(section.topology, nested=section.nested, native_planar=section.native_planar)
    if creating:
        link['section_topology'] = topology
    elif topology != link['section_topology']:
        raise SurfaceProjectionReferenceLost('The linked intersection split, merged, or changed its native curve types.')
    return LinkedSketchGeometry(tuple((f"{link['id']}:{name}", edge) for name, edge in section.edges), (), spatial=True)


def _analytic_round_pair_geometry(link, first, second, *, creating):
    from UI.model.sketch_links import LinkedSketchGeometry

    mode = link['direction_mode']
    if mode in (SPHERE_PAIR_SECTION, SPHERICAL_PATCH_PAIR_SECTION):
        build_pair = (ordered_sphere_pair_section if mode == SPHERE_PAIR_SECTION
                      else ordered_spherical_patch_pair_section)
        anchor, roles, edges = build_pair(
            first, second, anchor=link.get(SPHERE_PAIR_ANCHOR), roles=link.get('section_roles'))
        topology = [{'closed': edge.is_closed, 'types': ['CIRCLE']} for edge in edges]
        if creating:
            link.update({SPHERE_PAIR_ANCHOR: anchor, 'section_roles': roles, 'section_topology': topology})
        elif link['section_topology'] != topology:
            raise SurfaceProjectionReferenceLost('The exact spherical pair changed its native branch topology.')
        named = tuple((f"{link['id']}:section:{index}:1", edge) for index, edge in enumerate(edges, 1))
        return LinkedSketchGeometry(named, (), spatial=True)

    project = {
        CYLINDER_RAIL_SECTION: exact_cylinder_rails,
        COAXIAL_ROUND_SECTION: exact_coaxial_round_sections,
        TOROIDAL_ROUND_SECTION: exact_toroidal_round_sections,
        CROSS_CYLINDER_SECTION: exact_cross_cylinder_sections,
        OBLIQUE_CROSS_CYLINDER_SECTION: exact_oblique_cross_cylinder_sections,
        CONIC_RAIL_SECTION: exact_conic_rails,
        OPEN_CONE_SECTION: exact_open_cone_sections,
        INCLINED_TORUS_SECTION: exact_inclined_torus_sections,
        INCLINED_TORUS_CROSSING: exact_inclined_torus_crossing,
        INCLINED_TORUS_ONE_CONTACT: exact_inclined_torus_one_contact,
        INCLINED_TORUS_TWO_OPEN_CONTACTS: exact_inclined_torus_two_open_contacts,
        INCLINED_TORUS_MIXED_CONTACTS: exact_inclined_torus_mixed_contacts,
        TORUS_MERIDIAN_SECTION: exact_torus_meridian_sections,
        TORUS_AXIAL_SECTION: exact_torus_axial_sections,
        TORUS_AXIAL_ARCS_SECTION: exact_torus_axial_arcs,
        TORUS_MERIDIAN_ARCS_SECTION: exact_torus_meridian_arcs,
        SPHERE_PLANE_SECTION: exact_sphere_plane_sections,
        SPHERE_PLANE_ARCS_SECTION: exact_sphere_plane_arcs,
        SPHERE_SECTOR_ARCS_SECTION: exact_sphere_sector_arcs,
        SPHERE_BAND_ARCS_SECTION: exact_sphere_band_arcs,
        CYLINDER_PLANE_SECTION: exact_cylinder_plane_sections,
        CYLINDER_OPENING_PLANE_SECTION: exact_cylinder_opening_plane_sections,
        CYLINDER_SECTOR_OPENING_PLANE_SECTION: exact_cylinder_sector_opening_plane_sections,
        CONE_PLANE_ELLIPSE_SECTION: exact_cone_plane_ellipses,
    }[link['direction_mode']]
    parts = project(first, second)
    roles = [part.role for part in parts]
    topology = [{'closed': part.edge.is_closed, 'types': [part.edge.geom_type.name]} for part in parts]
    if creating:
        link.update(section_topology=topology, section_roles=roles)
    elif (link['section_topology'], link['section_roles']) != (topology, roles):
        raise SurfaceProjectionReferenceLost('The exact round section lost or split a reviewed branch.')
    edges = tuple((f"{link['id']}:section:{index}:1", part.edge)
                  for index, part in enumerate(parts, 1))
    return LinkedSketchGeometry(edges, (), spatial=True)


def _piecewise_round_closest_group(link, source, face, *, creating=False):
    if link['direction_mode'] in TILTED_ELLIPSE_CONE_MIXED_MODES:
        closed = link['direction_mode'] == TILTED_CLOSED_ELLIPSE_CONE_MIXED
        try:
            path = closest_tilted_ellipse_on_cone_mixed(
                source, face, closed=closed, sector=link['direction_mode'] == TILTED_ELLIPSE_CONE_SECTOR_MIXED)
        except (ValueError, RuntimeError) as exc:
            if creating:
                raise
            raise SurfaceProjectionReferenceLost(str(exc)) from exc
        return _round_closest_path_geometry(link, path, closed, creating=creating)
    if link['direction_mode'] == TILTED_ELLIPSE_CONE_SECTOR_CLIPPED:
        try:
            path, _ = closest_tilted_ellipse_on_cone_sector_corners(
                source, face, mode=TILTED_ELLIPSE_CONE_SECTOR_CLIPPED)
        except (ValueError, RuntimeError) as exc:
            if creating:
                raise
            raise SurfaceProjectionReferenceLost(str(exc)) from exc
        return _round_closest_path_geometry(link, path, False, creating=creating)
    if link['direction_mode'] in (TILTED_ELLIPSE_SECTOR_CORNERS_CLOSEST, TILTED_ELLIPSE_CONE_SECTOR_CORNERS,
                                  *TILTED_ELLIPSE_CONE_SINGLE_SIDE_CORNER_MODES):
        try:
            if link['direction_mode'] == TILTED_ELLIPSE_SECTOR_CORNERS_CLOSEST:
                path, raw_corners = closest_tilted_ellipse_sector_corners(source, face)
            else:
                path, raw_corners = closest_tilted_ellipse_on_cone_sector_corners(source, face, mode=link['direction_mode'])
        except (ValueError, RuntimeError) as exc:
            if creating:
                raise
            raise SurfaceProjectionReferenceLost(str(exc)) from exc
        corners = [list(role) for role in raw_corners]
        if creating:
            link['section_corner_roles'] = corners
        elif corners != link['section_corner_roles']:
            raise SurfaceProjectionReferenceLost('The finite closest path changed its corner plateaus.')
        return _round_closest_path_geometry(link, path, False, creating=creating)
    try:
        projector={TILTED_ELLIPSE_CONE_SECTOR_SIDES:closest_tilted_ellipse_on_cone_sector_sides,
                   TILTED_ELLIPSE_SECTOR_AXIAL_RIMS_CLOSEST:closest_tilted_ellipse_sector_axial_rims,
                   TILTED_ELLIPSE_SECTOR_BOTH_SIDES_CLOSEST:closest_tilted_ellipse_sector_both_sides,
                   TILTED_ELLIPSE_SECTOR_SIDE_CLOSEST:closest_tilted_ellipse_sector_side,
                   TILTED_CLOSED_ELLIPSE_CYLINDER_RIMS_CLOSEST:closest_tilted_closed_ellipse_cylinder_rims,
                   TILTED_ELLIPSE_CYLINDER_RIMS_CLOSEST:closest_tilted_ellipse_cylinder_rims,
                   PIECEWISE_CYLINDER_CLOSEST:closest_piecewise_cylinder,PIECEWISE_CONE_CLOSEST:closest_piecewise_cone,
                   PIECEWISE_SPHERE_CLOSEST:closest_piecewise_sphere,
                   PIECEWISE_TORUS_CLOSEST:closest_piecewise_torus,
                   PIECEWISE_TORUS_ARC_CLOSEST:closest_piecewise_torus_arc,
                   CONIC_SPHERE_SECTOR_CLOSEST:closest_conic_on_sphere_sector,
                   CONIC_SPHERE_BAND_CLOSEST:closest_conic_on_sphere_band}[link['direction_mode']]
        path = projector(source,face)
    except (ValueError,RuntimeError) as exc:
        if creating:
            raise
        raise SurfaceProjectionReferenceLost(str(exc)) from exc
    closed = link['direction_mode'] in (CONIC_SPHERE_BAND_CLOSEST, TILTED_CLOSED_ELLIPSE_CYLINDER_RIMS_CLOSEST) and source.is_closed
    return _round_closest_path_geometry(link, path, closed, creating=creating)


def _round_closest_path_geometry(link, path, closed, *, creating):
    from UI.model.sketch_links import LinkedSketchGeometry

    topology = section_topology_record(((closed,tuple(edge.geom_type.name for edge in path.edges)),))
    roles = list(path.roles)
    if creating:
        link['section_topology'],link['section_roles']=topology,roles
    elif link['section_topology'] != topology or link['section_roles'] != roles:
        raise SurfaceProjectionReferenceLost('The finite round closest path changed its native pieces or boundary roles.')
    return LinkedSketchGeometry(tuple((f"{link['id']}:section:1:{index}",edge)
                                      for index,edge in enumerate(path.edges,1)),(),spatial=True)


def _new_spherical_conic_trim(link, source, face, original_error):
    for mode in (CONIC_SPHERE_SECTOR_CLOSEST, CONIC_SPHERE_BAND_CLOSEST):
        link['direction_mode'] = mode
        try:
            geometry = _piecewise_round_closest_group(link, source, face, creating=True)
        except ValueError:
            continue
        validate_surface_projection(link)
        return link, geometry
    from UI.model.sketch_links import LinkedSketchGeometry

    for sector in (False, True):
        try:
            edge, coverage_mode = closest_conic_coverage_on_sphere_rim(source, face, sector=sector)
        except ValueError:
            continue
        link['direction_mode'] = coverage_mode
        validate_surface_projection(link)
        return link, LinkedSketchGeometry(((f"{link['id']}:arc", edge),), (), spatial=True)
    raise original_error from None


def _exact_opened_section_group(link, source, plane, face, *, creating=False):
    try:
        pieces = exact_opened_line_curtain_section(
            source, tuple(plane.z_dir), face, weighted=link['direction_mode'] == EXACT_OPENED_WEIGHTED_CURTAIN)
        return _section_geometry(link, pieces, plane, creating=creating)
    except SurfaceProjectionReferenceLost:
        raise
    except (ValueError, RuntimeError) as exc:
        if creating:
            raise
        raise SurfaceProjectionReferenceLost(str(exc)) from exc


def _cylinder_spatial_clamp_group(link, source, face, *, creating=False):
    try:
        mode = link['direction_mode']
        if mode in CYLINDER_CORNER_MODES:
            pair = mode in CYLINDER_TWO_CORNER_MODES
            projector = {
                CYLINDER_SPATIAL_SPLINE_CORNER: nearest_spatial_spline_with_corner,
                CYLINDER_WEIGHTED_SPATIAL_CORNER: nearest_weighted_spatial_spline_with_corner,
                CYLINDER_SPATIAL_SPLINE_TWO_CORNERS: nearest_spatial_spline_with_two_corners,
                CYLINDER_SPATIAL_SPLINE_CORNER_TWO_SIDES: nearest_spatial_spline_with_corner_two_sides,
                CYLINDER_SPATIAL_SPLINE_CORNER_TWO_RIMS: nearest_spatial_spline_with_corner_two_rims,
            }
            result = (nearest_weighted_spatial_spline_with_extended_corner(source, face, mode)
                      if mode in CYLINDER_WEIGHTED_EXTENDED_CORNER_MODES else projector[mode](source, face))
            corners = [list(corner) for corner in (result.corners if pair else (result.corner,))]
            if creating:
                link['section_corner_roles'] = corners
            elif corners != link['section_corner_roles']:
                raise SurfaceProjectionReferenceLost('The finite closest path changed its corner plateaus.')
            return _round_closest_path_geometry(link, result.path, False, creating=creating)
        path = (nearest_weighted_spatial_spline_with_rim(source, face,
                                                        two_rims=mode == CYLINDER_WEIGHTED_SPATIAL_TWO_RIMS)
                if mode in (CYLINDER_WEIGHTED_SPATIAL_CLAMP, CYLINDER_WEIGHTED_SPATIAL_TWO_RIMS)
                else nearest_weighted_spatial_spline_with_side(
                    source, face, two_sides=mode == CYLINDER_WEIGHTED_SPATIAL_TWO_SIDES)
                if mode in (CYLINDER_WEIGHTED_SPATIAL_SIDE, CYLINDER_WEIGHTED_SPATIAL_TWO_SIDES)
                else nearest_weighted_spatial_spline_with_side_rim(source, face)
                if mode == CYLINDER_WEIGHTED_SPATIAL_SIDE_RIM
                else nearest_spatial_spline_with_side_rim(source, face) if mode == CYLINDER_SPATIAL_SPLINE_SIDE_RIM
                else nearest_spatial_spline_with_side(source, face, two_sides=mode == CYLINDER_SPATIAL_SPLINE_TWO_SIDES)
                if mode in (CYLINDER_SPATIAL_SPLINE_SIDE, CYLINDER_SPATIAL_SPLINE_TWO_SIDES)
                else nearest_spatial_spline_with_rim(source, face, two_rims=mode == CYLINDER_SPATIAL_SPLINE_TWO_RIMS))
        return _round_closest_path_geometry(link, path, False, creating=creating)
    except SurfaceProjectionReferenceLost:
        raise
    except (ValueError, RuntimeError) as exc:
        raise SurfaceProjectionReferenceLost(str(exc)) from exc


def _central_spline_group(link, source, plane, face, *, creating=False):
    try:
        mode = link['direction_mode']
        if mode in CENTRAL_SPLINE_SPHERE_MIXED_MODES:
            path = closest_central_spline_on_sphere_mixed(source, plane, face, sector=mode == CENTRAL_SPLINE_SPHERE_SECTOR_MIXED)
            return _round_closest_path_geometry(link, path, False, creating=creating)
        if mode in CENTRAL_SPLINE_SPHERE_RIM_MODES:
            result = closest_central_spline_on_sphere_rim(source, plane, face, mode)
        else:
            result = closest_central_spline_on_sphere(source, plane, face, trimmed=mode == CENTRAL_SPLINE_SPHERE_TRIM_CLOSEST)
        return _section_geometry(link, (result,), plane, creating=creating)
    except SurfaceProjectionReferenceLost:
        raise
    except (ValueError, RuntimeError) as exc:
        raise SurfaceProjectionReferenceLost(str(exc)) from exc


def _round_spline_group(link, source, plane, face, *, creating=False):
    try:
        mode = link['direction_mode']
        if mode in MERIDIAN_RIM_SPLINE_ROLES:
            expected = None if creating else link['section_roles'][0]
            projector = (closest_spline_on_torus_minor_rims if mode == TORUS_MERIDIAN_CLAMP
                         else closest_spline_on_sphere_latitude_rims)
            result, role = projector(source, face, expected_role=expected)
            if creating:
                link['section_roles'] = [role]
        elif mode in SECTOR_SPLINE_MODES:
            expected = None if creating else link['section_roles'][0]
            result, role = closest_spline_on_sector_side(source, face, expected_mode=mode, expected_side=expected)
            if creating:
                link['section_roles'] = [role]
        elif mode in EQUATORIAL_SECTOR_MODES:
            expected = None if creating else link['section_roles'][0]
            expected_ring = None if creating else link.get('section_ring')
            result, role, ring = closest_equatorial_spline_on_sector(
                source, face, expected_mode=mode, expected_role=expected, expected_ring=expected_ring)
            if creating:
                link['section_roles'] = [role]
                if ring is not None:
                    link['section_ring'] = ring
        else:
            projector = closest_spline_on_round_parallel if mode in PARALLEL_SPLINE_MODES else closest_spline_on_round_meridian
            result = projector(source, face, expected_mode=mode)
        return _section_geometry(link, (result,), plane, creating=creating)
    except SurfaceProjectionReferenceLost:
        raise
    except (ValueError, RuntimeError) as exc:
        if creating:
            raise
        raise SurfaceProjectionReferenceLost(str(exc)) from exc


def _require_named_section_curves(link, sketch, other_sketch):
    source = dict(named_surface_projection_curves(sketch)).get(link['curve'])
    other = dict(named_surface_projection_curves(other_sketch)).get(link['target_sketch']['curve'])
    if source is None or other is None:
        raise SurfaceProjectionReferenceLost('A named curve for the two-sketch intersection is missing or ambiguous.')
    return source, other


def _pair_group(link, sketch, other_sketch, *, creating=False):
    source, other = _require_named_section_curves(link, sketch, other_sketch)
    try:
        if link['direction_mode'] == TRACKED_TWO_SKETCH_SECTION:
            from UI.model.sketch_links import LinkedSketchGeometry

            chains = ordered_two_sketch_sections(source, sketch.plane.z_dir, other, other_sketch.plane.z_dir)
            roles = [chain.role for chain in chains]
            topology = [{'closed': False, 'types': [edge.geom_type.name for edge in chain.edges]}
                        for chain in chains]
            if creating:
                link.update({'section_roles': roles, 'section_topology': topology})
            elif link['section_roles'] != roles or link['section_topology'] != topology:
                raise SurfaceProjectionReferenceLost('The intersection changed its authored boundary pairs.')
            edges = tuple((f"{link['id']}:section:{branch}:{piece}", edge)
                          for branch, chain in enumerate(chains, 1)
                          for piece, edge in enumerate(chain.edges, 1))
            return LinkedSketchGeometry(edges, (), spatial=True)
        if link['direction_mode'] in REVERSING_SKETCH_MODES:
            from UI.model.sketch_links import LinkedSketchGeometry

            selected = link['direction_mode']
            if selected in (EXACT_PIECEWISE_PROJECTIVE_SKETCH_SECTION, EXACT_ALIGNED_PROJECTIVE_SKETCH_SECTION):
                section = exact_piecewise_projective_sketch_intersection(
                    source, sketch.plane.z_dir, other, other_sketch.plane.z_dir,
                    aligned_knots=selected == EXACT_ALIGNED_PROJECTIVE_SKETCH_SECTION)
                roles, topology, guide_laws = section.witness()
                if creating:
                    link[GUIDE_STATION_LAWS] = guide_laws
                    link.update(section_roles=roles, section_topology=topology)
                elif (link[GUIDE_STATION_LAWS], link['section_roles'], link['section_topology']) != (
                        guide_laws, roles, topology):
                    raise SurfaceProjectionReferenceLost('The weighted spline guide changed its original station laws or crossings.')
                edges = tuple((f"{link['id']}:section:{index}:{piece}", edge)
                              for index, branch in enumerate(section.branches, 1)
                              for piece, edge in enumerate(branch.pieces, 1))
                return LinkedSketchGeometry(edges, (), spatial=True)
            build, certificate = {
                EXACT_REVERSING_SKETCH_SECTION: (exact_reversing_sketch_intersection, reversing_sketch_witness),
                EXACT_PROJECTIVE_REVERSING_SKETCH_SECTION: (
                    exact_projective_reversing_sketch_intersection, reversing_sketch_witness),
                EXACT_MULTI_REVERSING_SKETCH_SECTION: (
                    exact_multi_reversing_sketch_intersection, multi_reversing_sketch_witness),
                EXACT_MULTI_PROJECTIVE_SKETCH_SECTION: (
                    exact_multi_projective_sketch_intersection, multi_reversing_sketch_witness),
                EXACT_PAIRED_REVERSING_SKETCH_SECTION: (
                    exact_paired_reversing_sketch_intersection, paired_reversing_sketch_witness),
                EXACT_ALIGNED_REVERSING_SKETCH_SECTION: (
                    exact_paired_reversing_sketch_intersection, paired_reversing_sketch_witness),
            }[selected]
            multi = selected not in (EXACT_REVERSING_SKETCH_SECTION, EXACT_PROJECTIVE_REVERSING_SKETCH_SECTION)
            options = {'aligned_knots': True} if selected == EXACT_ALIGNED_REVERSING_SKETCH_SECTION else {}
            branches = build(source, sketch.plane.z_dir, other, other_sketch.plane.z_dir, **options)
            roles, topology = certificate(branches, **options)
            if creating:
                link.update({'section_roles': roles, 'section_topology': topology})
            elif link['section_roles'] != roles or link['section_topology'] != topology:
                raise SurfaceProjectionReferenceLost('The reversing spline changed its directed finite guide crossings.')
            edges = tuple((f"{link['id']}:section:{index}:{piece}", edge)
                          for index, branch in enumerate(branches, 1)
                          for piece, edge in enumerate(branch.pieces if multi else (branch.edge,), 1))
            return LinkedSketchGeometry(edges, (), spatial=True)
        builders = {EXACT_OPEN_CONIC_RAIL_SECTION: exact_open_conic_sketch_rails,
                    EXACT_OPEN_CONIC_ARC_SECTION: ordered_open_conic_sketch_arcs,
                    EXACT_MATCHED_CONIC_SKETCH_SECTION: exact_matched_conic_sketch_sections,
                    EXACT_MATCHED_CLOSED_CONIC_SKETCH_SECTION: exact_matched_closed_conic_sketch_sections,
                    EXACT_MATCHED_MIXED_CONIC_SKETCH_SECTION: exact_matched_mixed_conic_sketch_sections}
        if build := builders.get(link['direction_mode']):
            from UI.model.sketch_links import LinkedSketchGeometry

            branches = build(source, sketch.plane.z_dir, other, other_sketch.plane.z_dir)
            roles = [item.role for item in branches]
            topology = [{'closed': item.edge.is_closed, 'types': [item.edge.geom_type.name]} for item in branches]
            if creating:
                link.update({'section_roles': roles, 'section_topology': topology})
            elif link['section_roles'] != roles or link['section_topology'] != topology:
                raise SurfaceProjectionReferenceLost('The open conic changed its ordered crossings.')
            edges = tuple((f"{link['id']}:section:{index}:1", item.edge) for index, item in enumerate(branches, 1))
            return LinkedSketchGeometry(edges, (), spatial=True)
        if link['direction_mode'] == EXACT_CLOSED_CONIC_RAIL_SECTION:
            pieces = exact_closed_conic_sketch_rails(source, sketch.plane.z_dir, other, other_sketch.plane.z_dir)
        elif link['direction_mode'] == EXACT_CLOSED_CONIC_SKETCH_SECTION:
            pieces = exact_closed_conic_sketch_intersection(source, sketch.plane.z_dir,
                                                            other, other_sketch.plane.z_dir)
        elif link['direction_mode'] == EXACT_SPLINE_LINE_SKETCH_SECTION:
            pieces = exact_spline_line_sketch_intersection(source, sketch.plane.z_dir,
                                                           other, other_sketch.plane.z_dir)
        elif link['direction_mode'] == EXACT_SPLINE_LINE_RAIL_SECTION:
            pieces = exact_spline_line_sketch_rails(source, sketch.plane.z_dir, other, other_sketch.plane.z_dir)
        elif link['direction_mode'] == EXACT_PERIODIC_SPLINE_RAIL_SECTION:
            pieces = exact_periodic_spline_rail_section(source, sketch.plane.z_dir, other, other_sketch.plane.z_dir)
        elif link['direction_mode'] == EXACT_PERIODIC_SPLINE_LINE_SECTION:
            pieces = exact_periodic_spline_line_section(source, sketch.plane.z_dir, other, other_sketch.plane.z_dir)
        elif link['direction_mode'] in EXACT_STATION_SKETCH_MODES:
            pieces = exact_affine_sketch_intersection(source, sketch.plane.z_dir, other, other_sketch.plane.z_dir,
                allow_composed=link['direction_mode'] == EXACT_COMPOSED_SKETCH_SECTION,
                allow_station_reduction=link['direction_mode'] == EXACT_REDUCED_SKETCH_SECTION)
        else:
            pieces = intersect_two_sketch_curves(source, tuple(sketch.plane.z_dir), other,
                                                tuple(other_sketch.plane.z_dir), all_pieces=True)
        return _section_geometry(link, pieces, sketch.plane, creating=creating)
    except SurfaceProjectionReferenceLost:
        raise
    except (ValueError, RuntimeError) as exc:
        if creating:
            raise
        raise SurfaceProjectionReferenceLost('The linked intersection no longer has distinguishable crossing curves.') from exc


def _face_group(link, source, plane, face, *, creating=False):
    try:
        if _CURTAIN_GROUP_TARGET_MODES.get(face.geom_type) != link['direction_mode']:
            raise ValueError('The selected intersection support changed type.')
        pieces = intersect_sketch_curtain_pieces(source, tuple(plane.z_dir), face)
        return _section_geometry(link, pieces, plane, creating=creating)
    except SurfaceProjectionReferenceLost:
        raise
    except (ValueError, RuntimeError) as exc:
        if creating:
            raise
        raise SurfaceProjectionReferenceLost('The linked intersection no longer has distinguishable crossing curves.') from exc


def _planar_closest_group(link, source, plane, face, *, creating=False):
    try:
        if link['direction_mode'] in ELLIPTIC_SPLINE_MODES:
            from UI.model.sketch_links import LinkedSketchGeometry

            roles = None
            if link['direction_mode'] == PLANAR_SPLINE_ELLIPTIC_RIM_CLOSEST:
                section, roles, witness = elliptic_spline_circular_rim_projection(source, face)
            elif link['direction_mode'] == PLANAR_SPLINE_ELLIPTIC_KNOT_RIM_CLOSEST:
                section, roles, witness = elliptic_spline_knot_rim_projection(source, face)
            elif link['direction_mode'] == PLANAR_SPLINE_ELLIPTIC_MULTI_RIM_CLOSEST:
                section, roles, witness = elliptic_spline_multiple_rims_projection(source, face)
            elif link['direction_mode'] == PLANAR_SPLINE_ELLIPTIC_INSIDE_RIM_CLOSEST:
                section, roles, witness = elliptic_spline_inside_rim_projection(source, face)
            elif link['direction_mode'] == PLANAR_SPLINE_ELLIPTIC_ENDPOINT_RIM_CLOSEST:
                section, roles, witness = elliptic_spline_endpoint_rim_projection(source, face)
            elif link['direction_mode'] == PLANAR_SPLINE_ELLIPTIC_TWO_ENDPOINT_RIMS_CLOSEST:
                section, roles, witness = elliptic_spline_two_endpoint_rims_projection(source, face)
            elif link['direction_mode'] == PLANAR_SPLINE_ELLIPTIC_SHARED_ENDPOINT_RIM_CLOSEST:
                section, roles, witness = elliptic_spline_shared_endpoint_rim_projection(source, face)
            else:
                section, witness = elliptic_spline_projection(source, face)
            topology = section_topology_record(section.topology)
            if creating:
                link['section_topology'] = topology
                link[ELLIPTIC_SPLINE_WITNESS] = witness
                if roles is not None:
                    link['section_roles'] = roles
            elif (topology, witness, roles) != (
                    link['section_topology'], link[ELLIPTIC_SPLINE_WITNESS], link.get('section_roles')):
                if link['direction_mode'] == PLANAR_SPLINE_ELLIPTIC_SHARED_ENDPOINT_RIM_CLOSEST:
                    raise SurfaceProjectionReferenceLost(
                        'The projected spline changed its shared circular opening or directed endpoint arcs.')
                if link['direction_mode'] == PLANAR_SPLINE_ELLIPTIC_TWO_ENDPOINT_RIMS_CLOSEST:
                    raise SurfaceProjectionReferenceLost(
                        'The projected spline changed one of its original circular end owners or directed spans.')
                if link['direction_mode'] == PLANAR_SPLINE_ELLIPTIC_ENDPOINT_RIM_CLOSEST:
                    raise SurfaceProjectionReferenceLost(
                        'The projected spline changed its circular opening, original endpoint or directed spans.')
                if link['direction_mode'] == PLANAR_SPLINE_ELLIPTIC_INSIDE_RIM_CLOSEST:
                    raise SurfaceProjectionReferenceLost(
                        'The projected spline changed its circular opening, directed sense or native spans.')
                raise SurfaceProjectionReferenceLost('The projected spline changed its native spans or elliptical opening types.')
            return LinkedSketchGeometry(tuple((f"{link['id']}:{name}", edge) for name, edge in section.edges),
                                        (), spatial=True)
        if link['direction_mode'] in (*ECCENTRIC_PLANAR_MODES, PLANAR_CONIC_CONVEX_CLOSEST,PLANAR_CONIC_REGION_CLOSEST,PLANAR_CONIC_PIERCED_CLOSEST,PLANAR_SPLINE_CONVEX_CLOSEST,PLANAR_SPLINE_REGION_CLOSEST,PLANAR_SPLINE_PIERCED_CLOSEST,PLANAR_SEGMENT_PIERCED_CLOSEST,*PLANAR_CONIC_ROUND_MODES,*PLANAR_SPLINE_ROUND_MODES):
            from UI.model.sketch_links import LinkedSketchGeometry

            if link['direction_mode'] in PLANAR_CONIC_ROUND_MODES:
                section=nearest_conic_on_round_face(source,face,annular=link['direction_mode']==PLANAR_CONIC_ANNULUS_CLOSEST)
            elif link['direction_mode'] in PLANAR_SPLINE_ROUND_MODES:
                section=nearest_spline_on_round_face(source,face,annular=link['direction_mode']==PLANAR_SPLINE_ANNULUS_CLOSEST)
            else:
                projectors = {
                    PLANAR_CONIC_CONVEX_CLOSEST: nearest_conic_on_convex_polygon,
                    PLANAR_CONIC_REGION_CLOSEST: nearest_conic_on_polygon_region,
                    PLANAR_CONIC_PIERCED_CLOSEST: nearest_conic_on_pierced_polygon,
                    PLANAR_SPLINE_CONVEX_CLOSEST: nearest_spline_on_convex_polygon,
                    PLANAR_SPLINE_REGION_CLOSEST: nearest_spline_on_polygon_region,
                    PLANAR_SPLINE_PIERCED_CLOSEST: nearest_spline_on_pierced_polygon,
                    PLANAR_SEGMENT_PIERCED_CLOSEST: nearest_segment_on_pierced_polygon,
                    ECCENTRIC_SEGMENT_CLOSEST: lambda edge, face: nearest_segment_on_pierced_polygon(edge, face, eccentric=True),
                    ECCENTRIC_CONIC_CLOSEST: lambda edge, face: nearest_conic_on_pierced_polygon(edge, face, eccentric=True),
                    ECCENTRIC_SPLINE_CLOSEST: lambda edge, face: nearest_spline_on_pierced_polygon(edge, face, eccentric=True),
                }
                section = projectors[link['direction_mode']](source, face)
            topology=section_topology_record(section.topology)
            circular_roles = link['direction_mode'] in CIRCULAR_BOUNDARY_ROLE_MODES
            roles = None
            if circular_roles:
                classifier = (eccentric_boundary_roles if link['direction_mode'] in ECCENTRIC_PLANAR_MODES
                              else polygonal_opening_roles)
                roles = classifier(face, tuple(edge for _, edge in section.edges))
            if creating:
                link['section_topology']=topology
                if circular_roles:
                    link['section_roles'] = roles
            elif topology!=link['section_topology']:
                raise SurfaceProjectionReferenceLost('The nearest curved path changed its native curve types.')
            elif circular_roles and roles != link['section_roles']:
                raise SurfaceProjectionReferenceLost('The nearest path moved to a different circular boundary.')
            return LinkedSketchGeometry(tuple((f"{link['id']}:{name}",edge) for name,edge in section.edges),(),spatial=True)
        projectors = {PLANAR_DISK_CLOSEST: nearest_segment_on_disk,
                      PLANAR_ELLIPTIC_DISK_CLOSEST: nearest_segment_on_elliptic_disk,
                      PLANAR_ELLIPTIC_OPENINGS_CLOSEST: lambda edge, face: nearest_segment_on_elliptic_disk(edge,face,pierced=True),
                      PLANAR_ELLIPTIC_CONIC_OPENINGS_CLOSEST: lambda edge, face:
                          nearest_segment_on_elliptic_disk(edge,face,pierced=True,allow_elliptic=True),
                      PLANAR_RECTANGLE_CLOSEST: nearest_segment_on_rectangle,
                      PLANAR_CONVEX_CLOSEST: nearest_segment_on_convex_polygon,
                      PLANAR_POLYGON_CLOSEST: nearest_segment_on_polygon_region,
                      PLANAR_ANNULUS_CLOSEST: nearest_segment_on_annulus}
        projector = projectors[link['direction_mode']]
        pieces = projector(source, face)
        geometry = _section_geometry(link,pieces,plane,creating=creating)
        if link['direction_mode'] in ELLIPTIC_CLOSEST_MODES:
            roles = ellipse_boundary_roles(face,[edge for _,edge in geometry.edges],
                                           pierced=link['direction_mode'] != PLANAR_ELLIPTIC_DISK_CLOSEST,
                                           allow_elliptic=link['direction_mode'] == PLANAR_ELLIPTIC_CONIC_OPENINGS_CLOSEST)
            if creating:
                link['section_roles'] = roles
            elif roles != link['section_roles']:
                raise SurfaceProjectionReferenceLost('The nearest path changed its elliptical boundary roles.')
        return geometry
    except SurfaceProjectionReferenceLost:
        raise
    except (ValueError, RuntimeError) as exc:
        if creating:
            raise
        raise SurfaceProjectionReferenceLost('The finite planar closest path no longer has the same native curve branches.') from exc


def make_sketch_curve_intersection(source_id, sketch, key, target_id, other_sketch, other_key, *, link_id=None,
                                   all_pieces=False, exact_affine=False, preserve_exact_mode=None,
                                   tracked_boundaries=False):
    if tracked_boundaries and (not all_pieces or exact_affine or preserve_exact_mode is not None):
        raise ValueError('Tracking sketch boundaries requires the fitted multi-branch intersection mode.')
    if preserve_exact_mode is not None and (not exact_affine or preserve_exact_mode not in EXACT_SKETCH_PAIR_MODES):
        raise ValueError('Relink must keep the original exact sketch intersection mode.')
    mode = ((preserve_exact_mode or EXACT_AFFINE_SKETCH_SECTION) if exact_affine
            else TRACKED_TWO_SKETCH_SECTION if tracked_boundaries else SKETCH_PAIR_GROUP if all_pieces else SKETCH_PAIR)
    link = {'id': uuid4().hex if link_id is None else link_id, 'operation': PROJECT_SURFACE, 'kind': 'sketch_curve',
            'source_id': source_id, 'curve': key, 'target_sketch': {'feature_id': target_id, 'curve': other_key},
            'direction_mode': mode}
    if exact_affine and preserve_exact_mode is None:
        source, other = _require_named_section_curves(link, sketch, other_sketch)
        if conic_mode := exact_closed_conic_sketch_mode(source, sketch.plane.z_dir,
                                                       other, other_sketch.plane.z_dir):
            mode = link['direction_mode'] = conic_mode
        elif periodic_mode := exact_periodic_spline_line_mode(source, sketch.plane.z_dir, other, other_sketch.plane.z_dir):
            mode = link['direction_mode'] = periodic_mode
        elif is_closed_conic_pair(source, other):
            mode = link['direction_mode'] = EXACT_MATCHED_CLOSED_CONIC_SKETCH_SECTION
        elif is_mixed_periodic_conic_pair(source, other):
            mode = link['direction_mode'] = EXACT_MATCHED_MIXED_CONIC_SKETCH_SECTION
        elif open_conic_line_defines_rails(source, sketch.plane.z_dir, other, other_sketch.plane.z_dir):
            mode = link['direction_mode'] = EXACT_OPEN_CONIC_RAIL_SECTION
        elif spline_line_sketch_defines_rails(source, sketch.plane.z_dir, other, other_sketch.plane.z_dir):
            mode = link['direction_mode'] = EXACT_SPLINE_LINE_RAIL_SECTION
    if mode in (SKETCH_PAIR_GROUP, TRACKED_TWO_SKETCH_SECTION, *EXACT_SKETCH_PAIR_MODES):
        try:
            geometry = _pair_group(link, sketch, other_sketch, creating=True)
        except SketchStationAdvanceError:
            if mode != EXACT_AFFINE_SKETCH_SECTION or preserve_exact_mode is not None:
                raise
            if is_open_spline_line_pair(source, other):
                link['direction_mode'] = EXACT_SPLINE_LINE_SKETCH_SECTION
            elif source.geom_type in SPLINE_KINDS and other.geom_type in SPLINE_KINDS:
                link['direction_mode'] = reversing_sketch_mode(source, other)
            elif is_open_conic_line_pair(source, other):
                link['direction_mode'] = EXACT_OPEN_CONIC_ARC_SECTION
            elif is_open_conic_pair(source, other):
                link['direction_mode'] = EXACT_MATCHED_CONIC_SKETCH_SECTION
            else:
                raise
            try:
                geometry = _pair_group(link, sketch, other_sketch, creating=True)
            except AlignedReversingKnotRequired:
                if link['direction_mode'] != EXACT_PAIRED_REVERSING_SKETCH_SECTION:
                    raise
                link['direction_mode'] = EXACT_ALIGNED_REVERSING_SKETCH_SECTION
                geometry = _pair_group(link, sketch, other_sketch, creating=True)
            except ValueError as old_error:
                weighted_mode = {
                    EXACT_REVERSING_SKETCH_SECTION: EXACT_PROJECTIVE_REVERSING_SKETCH_SECTION,
                    EXACT_MULTI_REVERSING_SKETCH_SECTION: EXACT_MULTI_PROJECTIVE_SKETCH_SECTION,
                    EXACT_PAIRED_REVERSING_SKETCH_SECTION: EXACT_PIECEWISE_PROJECTIVE_SKETCH_SECTION,
                }.get(link['direction_mode'])
                if weighted_mode is None:
                    raise
                candidate = dict(link, direction_mode=weighted_mode)
                try:
                    geometry = _pair_group(candidate, sketch, other_sketch, creating=True)
                except AlignedReversingKnotRequired:
                    if weighted_mode != EXACT_PIECEWISE_PROJECTIVE_SKETCH_SECTION:
                        raise
                    candidate['direction_mode'] = EXACT_ALIGNED_PROJECTIVE_SKETCH_SECTION
                    geometry = _pair_group(candidate, sketch, other_sketch, creating=True)
                except ValueError:
                    raise old_error from None
                link = candidate
        except SketchStationLawMismatch:
            if mode != EXACT_AFFINE_SKETCH_SECTION or preserve_exact_mode is not None:
                raise
            link['direction_mode'] = EXACT_COMPOSED_SKETCH_SECTION
            try:
                geometry = _pair_group(link, sketch, other_sketch, creating=True)
            except SketchStationLawMismatch:
                link['direction_mode'] = EXACT_REDUCED_SKETCH_SECTION
                geometry = _pair_group(link, sketch, other_sketch, creating=True)
            except SketchStationAdvanceError:
                if is_open_conic_line_pair(source, other):
                    link['direction_mode'] = EXACT_OPEN_CONIC_ARC_SECTION
                elif is_open_conic_pair(source, other):
                    link['direction_mode'] = EXACT_MATCHED_CONIC_SKETCH_SECTION
                else:
                    raise
                geometry = _pair_group(link, sketch, other_sketch, creating=True)
        validate_surface_projection(link)
        return link, geometry
    return link, rebuild_surface_projection(link, sketch, other_sketch, None)

def _pin_projection_face(feature_id, shape, names, index):
    faces = projection_support_faces(shape)
    if type(index) is not int or not 0 <= index < len(faces):
        raise ValueError('Choose an identifiable face on the selected support.')
    if is_independent_surface_support(shape):
        ref = surface_support_reference(feature_id, shape, index)
        face, _ = resolve_surface_support_reference(ref, shape)
        if not face.is_same(faces[index]):
            raise ValueError('The selected surface face cannot be identified uniquely.')
        return ref
    ref = make_reference(feature_id, shape, 'face', index, names, body_frame=True)
    ref['track_survivors'] = False
    if (not _exact_face_reference(ref)
            or resolve_reference(ref, shape, feature_id, tolerance=1.e-6, body_names=names) != index):
        raise ValueError('The selected section face cannot be identified uniquely.')
    return ref


def _pin_section_face(feature_id, shape, names, index):
    faces = projection_support_faces(shape)
    if type(index) is not int or not 0 <= index < len(faces) or faces[index].geom_type not in CURTAIN_KINDS:
        raise ValueError('Choose a supported face on the selected solid or surface feature.')
    return _pin_projection_face(feature_id, shape, names, index)


def _resolve_section_face(reference, shape, names):
    if valid_surface_support_reference(reference):
        try:
            return resolve_surface_support_reference(reference, shape)
        except (ValueError, KeyError, IndexError) as exc:
            raise SurfaceProjectionReferenceLost(str(exc)) from exc
    if not callable(getattr(shape, 'solids', None)) or not shape.solids():
        raise SurfaceProjectionReferenceLost('A solid used by the face section is no longer available.')
    feature_id = reference['feature_id']
    try:
        index = resolve_reference(reference, shape, feature_id, tolerance=1.e-6, body_names=names)
        body_index = names.index(reference['body_id'])
        body = shape.solids()[body_index]
        return shape.faces()[index], body
    except (ValueError, KeyError, IndexError, AttributeError) as exc:
        raise SurfaceProjectionReferenceLost('A support face of the linked intersection is unresolved.') from exc


def live_spherical_section_source(graph, link):
    """Return the unique archived first-face index if that support still exists."""
    if link.get('direction_mode') not in (SPHERE_PLANE_SECTION, SPHERE_PLANE_ARCS_SECTION, SPHERE_SECTOR_ARCS_SECTION, SPHERE_BAND_ARCS_SECTION, SPHERE_PAIR_SECTION, SPHERICAL_PATCH_PAIR_SECTION):
        return None
    source = link['source_id']
    step, shape = graph.feature_step(source), graph.results.get(source)
    if step is None or step.suppressed or shape is None or graph.link_issues.get(source):
        return None
    ref = link['source_face']
    try:
        # A nearby topological survivor is not the unchanged locked support.
        pinned = ref if valid_surface_support_reference(ref) else {**ref, 'track_survivors': False}
        face, _ = _resolve_section_face(pinned, shape, graph.body_names.get(source))
        matches = [i for i, support in enumerate(projection_support_faces(shape)) if support.is_same(face)]
    except (SurfaceProjectionReferenceLost, ValueError, RuntimeError):
        return None
    return matches[0] if len(matches) == 1 else None


def _two_face_group(link, source_shape, source_names, target_shape, target_names, *, creating=False,
                    track_new_generic=False, recognize_round_slots=False):
    mode = link['direction_mode']
    try:
        first, first_body = _resolve_section_face(link['source_face'], source_shape, source_names)
        second, second_body = _resolve_section_face(link['target_face'], target_shape, target_names)
        if (reference_support_identity(link['source_face']) == reference_support_identity(link['target_face'])
                or first_body.is_same(second_body)):
            raise ValueError('Choose support faces owned by two separate bodies.')
        plane = cad.Plane(first_body.location)
        if mode == EXACT_REVOLUTION_PLANE_SECTION:
            operands = (SectionOperand(link['source_face'], source_shape, source_names, first),
                        SectionOperand(link['target_face'], target_shape, target_names, second))
            return exact_revolution_link_geometry(link, operands, creating=creating)
        if (mode == TRACKED_GENERIC_TRIM and link.get(GENERIC_TRIM_PLATE_ELLIPSE) is True
                or creating and track_new_generic and mode == FACE_PAIR_GROUP):
            operands = (SectionOperand(link['source_face'], source_shape, source_names, first),
                        SectionOperand(link['target_face'], target_shape, target_names, second))
            try:
                return tracked_plate_ellipse_geometry(link, operands, creating=creating)
            except (ValueError, RuntimeError) as error:
                if mode == TRACKED_GENERIC_TRIM:
                    raise SurfaceProjectionReferenceLost(GENERIC_TRIM_LOST) from error
        if mode in CONE_WINDOW_LINK_MODES:
            return cone_window_link_geometry(link,(first,second),
                                             ((source_shape,source_names),(target_shape,target_names)),
                                             creating=creating)
        if mode in TWO_WINDOW_SECTION_MODES:
            return two_window_link_geometry(link, (first, second),
                                            ((source_shape, source_names), (target_shape, target_names)),
                                            creating=creating)
        if mode == PLATE_CLIPPED_SECTOR_SECTION:
            return plate_clipped_link_geometry(link, (first, second),
                                               ((source_shape, source_names), (target_shape, target_names)),
                                               creating=creating)
        if mode in EXACT_ANALYTIC_FACE_PAIR_MODES:
            return _analytic_round_pair_geometry(link, first, second, creating=creating)
        bounded_opening_options = {}
        if mode in SPLINE_SPLINE_SECTION_MODES:
            saved_chamfer = link.get(SPLINE_SECTION_OUTER_CHAMFER)
            if creating or saved_chamfer is not None:
                current_chamfer = spline_pair_outer_chamfers(first,second)
                if creating and current_chamfer is not None:
                    link[SPLINE_SECTION_OUTER_CHAMFER] = current_chamfer
                elif not creating and current_chamfer != saved_chamfer:
                    raise SurfaceProjectionReferenceLost(SPLINE_SECTION_OUTER_CHAMFER_LOST)
            uses_chamfer = SPLINE_SECTION_OUTER_CHAMFER in link
            saved_identity = link.get(SPLINE_SECTION_BOUNDARY_IDENTITY)
            # A hole-free v840 link must become unresolved when an opening
            # is added, even if the opening is remote from every branch.
            if creating or saved_identity is not None or uses_chamfer:
                current_identity = bounded_spline_pair_identity(first,second,allow_plain_loops=uses_chamfer)
                if creating and current_identity is not None:
                    link[SPLINE_SECTION_BOUNDARY_IDENTITY] = current_identity
                elif not creating and current_identity != saved_identity:
                    raise SurfaceProjectionReferenceLost(SPLINE_SECTION_BOUNDARY_LOST)
            bounded_opening_options['allow_bounded_openings'] = SPLINE_SECTION_BOUNDARY_IDENTITY in link
            bounded_opening_options['outer_chamfer'] = uses_chamfer
        if mode in WEIGHTED_SPLINE_SEAM_MODES:
            pieces=exact_spline_spline_sections(first,second,
                transverse_axis='v' if mode==WEIGHTED_SPLINE_V_SEAM else 'u',
                allow_internal_seams=True,weighted=True,weighted_seam=True,**bounded_opening_options)
        elif mode == WEIGHTED_SPLINE_AXIS_SWITCH:
            pieces,axis_routes=exact_spline_spline_sections(first,second,transverse_axis='mixed',weighted=True,
                                                            weighted_axis_switch=True,with_axis_routes=True,
                                                            **bounded_opening_options)
            roles=list(axis_routes)
            if creating:
                link['section_roles']=roles
            elif link['section_roles']!=roles:
                raise SurfaceProjectionReferenceLost('The reviewed weighted spline section changed its native axis route.')
        elif mode in MIXED_WEIGHT_SPLINE_RECIPES:
            axis,side=MIXED_WEIGHT_SPLINE_RECIPES[mode]
            pieces=exact_spline_spline_sections(first,second,transverse_axis=axis,mixed_weighted_side=side,
                                               **bounded_opening_options)
        elif mode in SPLINE_SPLINE_SECTION_MODES:
            pieces = exact_spline_spline_sections(
                first, second, transverse_axis=('mixed' if mode == EXACT_SPLINE_SPLINE_MIXED
                                                else 'v' if mode in (EXACT_SPLINE_SPLINE_V_SECTION,
                                                                     EXACT_SPLINE_SPLINE_V_SEAM,
                                                                     EXACT_WEIGHTED_SPLINE_SPLINE_V,
                                                                     EXACT_DISTINCT_WEIGHT_SPLINE_V) else 'u'),
                allow_internal_seams=mode in SPLINE_SPLINE_SEAM_MODES,
                weighted=mode in (*WEIGHTED_SPLINE_SPLINE_MODES,*DISTINCT_WEIGHT_SPLINE_MODES),
                distinct_weights=mode in DISTINCT_WEIGHT_SPLINE_MODES,**bounded_opening_options)
        elif mode in EXACT_STATION_EXTRUDED_MODES:
            pieces = exact_extruded_face_intersection(
                first, second, allow_composed=mode == EXACT_COMPOSED_EXTRUDED_SECTION,
                allow_native_chart=mode == EXACT_NATIVE_CHART_EXTRUDED_SECTION,
                allow_station_reduction=mode == EXACT_REDUCED_EXTRUDED_SECTION,
                allow_round_slots=mode == EXACT_ROUND_SLOT_EXTRUDED_SECTION,
                recognize_round_slots=recognize_round_slots,
            )
        elif mode in EXACT_SPLINE_FACE_PAIR_MODES:
            pieces = exact_plane_spline_face_pair(first, second, weighted=mode in EXACT_WEIGHTED_PAIR_MODES,
                                                   planar_region=mode in EXACT_SPLINE_REGION_PAIR_MODES)
        else:
            pieces = intersect_trimmed_faces(first, second)
        if mode == TRACKED_GENERIC_TRIM or (creating and track_new_generic and mode == FACE_PAIR_GROUP
                                            and tracked_trim_scope(first, second, pieces)):
            operands = (
                SectionOperand(link['source_face'], source_shape, source_names, first),
                SectionOperand(link['target_face'], target_shape, target_names, second),
            )
            try:
                return tracked_trim_geometry(link, pieces, operands, creating=creating)
            except (ValueError, RuntimeError) as exc:
                if mode == TRACKED_GENERIC_TRIM:
                    raise SurfaceProjectionReferenceLost(GENERIC_TRIM_LOST) from exc
                # Unsupported trim ownership leaves the existing generic recipe unchanged.
        if (mode == TRACKED_CLOSED_REVOLUTION_SECTION or
                creating and track_new_generic and mode == FACE_PAIR_GROUP
                and closed_revolution_scope(first,second,pieces)
                and all(ref.get('version') == 3 and ref.get('body_frame') is True
                        for ref in (link['source_face'],link['target_face']))):
            operands=(SectionOperand(link['source_face'],source_shape,source_names,first),
                      SectionOperand(link['target_face'],target_shape,target_names,second))
            try:
                return tracked_closed_revolution_geometry(link,pieces,operands,creating=creating)
            except (ValueError,RuntimeError) as exc:
                if mode==TRACKED_CLOSED_REVOLUTION_SECTION:
                    raise SurfaceProjectionReferenceLost(CLOSED_REVOLUTION_LOST) from exc
                # New unsupported closed cuts retain the existing generic recipe.
        if (mode == TRACKED_PARTITIONED_INTERIOR_SECTION or creating and track_new_generic and mode == FACE_PAIR_GROUP
                and partitioned_scope(first,second,pieces)
                and all(ref.get('version')==3 and ref.get('body_frame') is True
                        for ref in (link['source_face'],link['target_face']))):
            try:
                return partitioned_geometry(link,pieces,(first,second),(first_body,second_body),creating=creating)
            except (ValueError,RuntimeError) as exc:
                if mode==TRACKED_PARTITIONED_INTERIOR_SECTION:
                    raise SurfaceProjectionReferenceLost(PARTITIONED_INTERIOR_LOST) from exc
        if (mode == TRACKED_CONVEX_GRAPH_SECTION or creating and track_new_generic and mode == FACE_PAIR_GROUP
                and convex_graph_scope(first,second,pieces)
                and all(ref.get('version')==3 and ref.get('body_frame') is True
                        for ref in (link['source_face'],link['target_face']))):
            try:
                return convex_graph_geometry(link,pieces,(first,second),(first_body,second_body),creating=creating)
            except (ValueError,RuntimeError) as exc:
                if mode==TRACKED_CONVEX_GRAPH_SECTION:
                    raise SurfaceProjectionReferenceLost(CONVEX_GRAPH_LOST) from exc
        if (mode == TRACKED_CONVEX_INTERIOR_SECTION or creating and track_new_generic and mode == FACE_PAIR_GROUP
                and convex_interior_scope(first,second,pieces)
                and all(ref.get('version')==3 and ref.get('body_frame') is True
                        for ref in (link['source_face'],link['target_face']))):
            try:
                return convex_interior_geometry(link,pieces,(first,second),(first_body,second_body),creating=creating)
            except (ValueError,RuntimeError) as exc:
                if mode==TRACKED_CONVEX_INTERIOR_SECTION:
                    raise SurfaceProjectionReferenceLost(CONVEX_INTERIOR_LOST) from exc
        if (mode == TRACKED_PHYSICAL_SEAM_SECTION or
                creating and track_new_generic and mode == FACE_PAIR_GROUP and len(pieces) > 1
                and open_section_scope(first, second, pieces)
                and all(ref.get('version') == 3 and ref.get('body_frame') is True
                        for ref in (link['source_face'], link['target_face']))):
            operands = (SectionOperand(link['source_face'], source_shape, source_names, first),
                        SectionOperand(link['target_face'], target_shape, target_names, second))
            try:
                return tracked_physical_seam_geometry(link, pieces, operands, creating=creating)
            except (ValueError, RuntimeError) as exc:
                if mode == TRACKED_PHYSICAL_SEAM_SECTION:
                    raise SurfaceProjectionReferenceLost(PHYSICAL_SEAM_LOST) from exc
        if (mode == TRACKED_PHYSICAL_OPEN_SECTION or
                creating and track_new_generic and mode == FACE_PAIR_GROUP
                and open_section_scope(first, second, pieces)
                and all(ref.get('version') == 3 and ref.get('body_frame') is True
                        for ref in (link['source_face'], link['target_face']))):
            operands = (SectionOperand(link['source_face'], source_shape, source_names, first),
                        SectionOperand(link['target_face'], target_shape, target_names, second))
            try:
                return tracked_physical_open_geometry(link, pieces, operands, creating=creating)
            except (ValueError, RuntimeError) as exc:
                if mode == TRACKED_PHYSICAL_OPEN_SECTION:
                    raise SurfaceProjectionReferenceLost(PHYSICAL_OPEN_LOST) from exc
                # Unsupported physical identities remain the older generic recipe.
        if mode == SPHERICAL_SEAM_NORMALIZED_ARCS:
            try:
                roles, geometry, _proof = normalized_spherical_arc_geometry(
                    link['id'], pieces, first, second, roles=link.get('section_roles'))
                if creating:
                    link.update(section_roles=roles, section_topology=tracked_spherical_topology(len(roles)))
                return geometry
            except (ValueError, RuntimeError) as exc:
                if creating:
                    raise
                raise SurfaceProjectionReferenceLost(str(exc)) from exc
        if mode == TRACKED_GENERIC_SPHERICAL_ARCS:
            try:
                roles, geometry = tracked_spherical_arc_geometry(link['id'], pieces, first, second,
                                                                  roles=link['section_roles'])
                if creating:
                    link['section_topology'] = tracked_spherical_topology(len(roles))
                return geometry
            except (ValueError, RuntimeError) as exc:
                if creating:
                    raise
                raise SurfaceProjectionReferenceLost(SPHERICAL_ARC_MISMATCH) from exc
        track_sphere = (creating and track_new_generic and mode == FACE_PAIR_GROUP
                        and {first.geom_type, second.geom_type} == {cad.GeomType.SPHERE, cad.GeomType.PLANE})
        try:
            geometry = _section_geometry(link, pieces, plane, creating=creating)
        except ValueError as ambiguous:
            if not track_sphere or str(ambiguous) != 'Separate intersection curves cannot be distinguished on the source plane.':
                raise
            try:
                roles, geometry = tracked_spherical_arc_geometry(link['id'], pieces, first, second, canonical=True)
            except (ValueError, RuntimeError):
                raise ambiguous from None
            link.update(direction_mode=TRACKED_GENERIC_SPHERICAL_ARCS, section_roles=roles,
                        section_topology=tracked_spherical_topology(len(roles)))
            return geometry
        if (SPLINE_SECTION_ENDPOINT_OWNERS in link
                or creating and any(field in link for field in (SPLINE_SECTION_BOUNDARY_IDENTITY,
                                                               SPLINE_SECTION_OUTER_CHAMFER))):
            owners = directed_spline_endpoint_owners((first,second),link,geometry)
            if creating:
                link[SPLINE_SECTION_ENDPOINT_OWNERS] = owners
            elif link[SPLINE_SECTION_ENDPOINT_OWNERS] != owners:
                raise SurfaceProjectionReferenceLost(SPLINE_SECTION_ENDPOINT_LOST)
        if track_sphere and link['section_topology'] == tracked_spherical_topology(len(geometry.edges)):
            try:
                roles, geometry = tracked_spherical_arc_geometry(
                    link['id'], (edge for _, edge in geometry.edges), first, second)
            except (ValueError, RuntimeError):
                pass
            else:
                link.update(direction_mode=TRACKED_GENERIC_SPHERICAL_ARCS, section_roles=roles)
        if mode == TRACKED_GENERIC_CYLINDER_RAILS:
            try:
                _, geometry = tracked_generic_rail_geometry(geometry, first, second, roles=link['section_roles'])
            except (ValueError, RuntimeError) as exc:
                if creating:
                    raise
                raise SurfaceProjectionReferenceLost('The crossing no longer matches both identified cylindrical rails.') from exc
        elif (creating and track_new_generic and mode == FACE_PAIR_GROUP
              and link['section_topology'] == TRACKED_GENERIC_CYLINDER_TOPOLOGY
              and first.geom_type == second.geom_type == cad.GeomType.CYLINDER):
            try:
                roles, geometry = tracked_generic_rail_geometry(geometry, first, second)
            except (ValueError, RuntimeError):
                # The generic result stays available for unsupported trims;
                # only successful independent native witnesses change authoring.
                pass
            else:
                link.update(direction_mode=TRACKED_GENERIC_CYLINDER_RAILS, section_roles=roles)
        return geometry
    except CylinderSectorPlateClearance as exc:
        if creating:
            raise
        raise SurfaceProjectionReferenceLost(str(exc)) from exc
    except SurfaceProjectionReferenceLost as exc:
        if mode == EXACT_REVOLUTION_PLANE_SECTION and str(exc) != REVOLUTION_SECTION_LOST:
            raise SurfaceProjectionReferenceLost(REVOLUTION_SECTION_LOST) from exc
        if mode == TRACKED_PARTITIONED_INTERIOR_SECTION and str(exc) != PARTITIONED_INTERIOR_LOST:
            raise SurfaceProjectionReferenceLost(PARTITIONED_INTERIOR_LOST) from exc
        if mode == TRACKED_CONVEX_GRAPH_SECTION and str(exc) != CONVEX_GRAPH_LOST:
            raise SurfaceProjectionReferenceLost(CONVEX_GRAPH_LOST) from exc
        if mode == TRACKED_CONVEX_INTERIOR_SECTION and str(exc) != CONVEX_INTERIOR_LOST:
            raise SurfaceProjectionReferenceLost(CONVEX_INTERIOR_LOST) from exc
        if mode == TRACKED_CLOSED_REVOLUTION_SECTION and str(exc) != CLOSED_REVOLUTION_LOST:
            raise SurfaceProjectionReferenceLost(CLOSED_REVOLUTION_LOST) from exc
        if mode == TRACKED_PHYSICAL_SEAM_SECTION and str(exc) != PHYSICAL_SEAM_LOST:
            raise SurfaceProjectionReferenceLost(PHYSICAL_SEAM_LOST) from exc
        if mode == TRACKED_PHYSICAL_OPEN_SECTION and str(exc) != PHYSICAL_OPEN_LOST:
            raise SurfaceProjectionReferenceLost(PHYSICAL_OPEN_LOST) from exc
        if mode == TRACKED_GENERIC_TRIM and str(exc) != GENERIC_TRIM_LOST:
            raise SurfaceProjectionReferenceLost(GENERIC_TRIM_LOST) from exc
        raise
    except (ValueError, RuntimeError) as exc:
        if creating:
            raise
        if mode == EXACT_REVOLUTION_PLANE_SECTION:
            raise SurfaceProjectionReferenceLost(REVOLUTION_SECTION_LOST) from exc
        if mode == TRACKED_PARTITIONED_INTERIOR_SECTION:
            raise SurfaceProjectionReferenceLost(PARTITIONED_INTERIOR_LOST) from exc
        if mode == TRACKED_CONVEX_GRAPH_SECTION:
            raise SurfaceProjectionReferenceLost(CONVEX_GRAPH_LOST) from exc
        if mode == TRACKED_CONVEX_INTERIOR_SECTION:
            raise SurfaceProjectionReferenceLost(CONVEX_INTERIOR_LOST) from exc
        if mode == TRACKED_CLOSED_REVOLUTION_SECTION:
            raise SurfaceProjectionReferenceLost(CLOSED_REVOLUTION_LOST) from exc
        if mode == TRACKED_PHYSICAL_SEAM_SECTION:
            raise SurfaceProjectionReferenceLost(PHYSICAL_SEAM_LOST) from exc
        if mode == TRACKED_PHYSICAL_OPEN_SECTION:
            raise SurfaceProjectionReferenceLost(PHYSICAL_OPEN_LOST) from exc
        if link['direction_mode'] in (SPHERE_PAIR_SECTION, SPHERICAL_PATCH_PAIR_SECTION, PLATE_CLIPPED_SECTOR_SECTION, *TWO_WINDOW_SECTION_MODES, *CONE_WINDOW_LINK_MODES):
            raise SurfaceProjectionReferenceLost(str(exc)) from exc
        raise SurfaceProjectionReferenceLost('The linked intersection no longer has distinguishable crossing curves.') from exc


def _new_exact_spline_pair_group(link, source_shape, source_names, target_shape, target_names):
    from UI.model.exact_spline_spline_section import _native_surface
    from UI.model.weighted_spline_pair_section import SplineDistinctWeightLawRequired, SplineWeightLawMismatch
    from UI.model.weighted_spline_chart import is_weighted_spline

    first, _ = _resolve_section_face(link['source_face'], source_shape, source_names)
    second, _ = _resolve_section_face(link['target_face'], target_shape, target_names)
    weighted = (is_weighted_spline(_native_surface(first)), is_weighted_spline(_native_surface(second)))
    if any(weighted):
        if not all(weighted):
            side='source' if weighted[0] else 'target'
            first_failure=None
            for mode,(_,candidate_side) in MIXED_WEIGHT_SPLINE_RECIPES.items():
                if candidate_side!=side:
                    continue
                link['direction_mode']=mode
                try:
                    return _two_face_group(link,source_shape,source_names,target_shape,target_names,creating=True)
                except SplineSectionAxisError as exc:
                    first_failure=first_failure or exc
            raise first_failure from None
        first_failure = None
        mismatch = False
        for mode,seam in zip(WEIGHTED_SPLINE_SPLINE_MODES,WEIGHTED_SPLINE_SEAM_MODES,strict=True):
            link['direction_mode'] = mode
            try:
                return _two_face_group(link, source_shape, source_names, target_shape, target_names, creating=True)
            except (SplineSectionAxisError,SplineWeightLawMismatch) as exc:
                first_failure = first_failure or exc
                mismatch |= isinstance(exc,SplineWeightLawMismatch)
            except SplineSectionSeamError:
                link['direction_mode']=seam
                return _two_face_group(link,source_shape,source_names,target_shape,target_names,creating=True)
        if not mismatch:
            link['direction_mode']=WEIGHTED_SPLINE_AXIS_SWITCH
            try:
                return _two_face_group(link,source_shape,source_names,target_shape,target_names,creating=True)
            except SplineWeightLawMismatch:
                mismatch=True
            except SplineSectionAxisError:
                pass
        # Another tile may first fail its transverse axis before the
        # common-denominator solver reaches a differing tile. The new
        # recipe must independently demonstrate a distinct tile before
        # any geometry is accepted.
        distinct_failure = None
        for mode in DISTINCT_WEIGHT_SPLINE_MODES:
            link['direction_mode'] = mode
            try:
                return _two_face_group(link,source_shape,source_names,target_shape,target_names,creating=True)
            except SplineDistinctWeightLawRequired:
                continue
            except SplineSectionAxisError as exc:
                distinct_failure = distinct_failure or exc
        raise (distinct_failure if mismatch and distinct_failure is not None else first_failure) from None
    first_failure = None
    for axis, seam in ((EXACT_SPLINE_SPLINE_SECTION, EXACT_SPLINE_SPLINE_U_SEAM),
                       (EXACT_SPLINE_SPLINE_V_SECTION, EXACT_SPLINE_SPLINE_V_SEAM)):
        link['direction_mode'] = axis
        try:
            return _two_face_group(link, source_shape, source_names, target_shape, target_names, creating=True)
        except SplineSectionAxisError as exc:
            first_failure = first_failure or exc
        except SplineSectionSeamError:
            # A seam is a precise alternate proof on the same axis. Do
            # not hide outer-boundary, trim or nontransverse failures by
            # switching to a different intersection algorithm.
            link['direction_mode'] = seam
            return _two_face_group(link, source_shape, source_names, target_shape, target_names, creating=True)
    link['direction_mode'] = EXACT_SPLINE_SPLINE_MIXED
    try:
        return _two_face_group(link, source_shape, source_names, target_shape, target_names, creating=True)
    except SplineSectionAxisError:
        raise first_failure from None


def make_face_pair_intersection(source_id, source_shape, source_names, face_index,
                                target_id, target_shape, target_names, target_index, *, link_id=None,
                                exact_spline=False, preserve_exact_pair=None, exact_extruded=False,
                                exact_spline_spline=False, preserve_spline_spline=None, preserve_exact_extruded=None,
                                preserve_round_slot_topology=None,
                                exact_cylinder=False, exact_coaxial=False, exact_toroidal=False, exact_cross=False, exact_oblique_cross=False,
                                exact_conic=False, exact_open_cone=False, exact_inclined_torus=False, exact_inclined_torus_crossing=False, exact_inclined_torus_one_contact=False, exact_inclined_torus_two_open_contacts=False, exact_inclined_torus_mixed_contacts=False, exact_sphere_plane=False, exact_sphere_plane_arcs=False, exact_sphere_sector_arcs=False, exact_sphere_band_arcs=False,
                                locked_sphere_plane_source=None, exact_cylinder_plane=False, exact_cylinder_opening_plane=False,
                                exact_cylinder_sector_opening_plane=False, exact_plate_clipped_sector=False, exact_cone_ellipse=False,
                                exact_torus_meridian=False, exact_torus_axial=False, exact_torus_axial_arcs=False,
                                exact_torus_meridian_arcs=False, preserve_tracked_rail_order=None, preserve_tracked_spherical_order=None,
                                normalize_spherical_seams=False, preserve_normalized_spherical_order=None,
                                exact_sphere_pair=False, exact_spherical_patch_pair=False, preserve_sphere_pair=None,
                                exact_two_window_sector=False, exact_two_window_plate=False,
                                exact_cone_window=False, exact_cone_two_window=False,
                                exact_cone_clipped_window=False, exact_cone_clipped_two_window=False,
                                exact_revolution_plane=False):
    if not isinstance(source_id, str) or not isinstance(target_id, str) or not source_id or not target_id or source_id == target_id:
        raise ValueError('Face section needs two exact faces from different body features.')
    options = (exact_spline, exact_extruded, exact_spline_spline, exact_cylinder, exact_coaxial, exact_toroidal, exact_cross, exact_oblique_cross, exact_conic, exact_open_cone, exact_inclined_torus, exact_inclined_torus_crossing, exact_inclined_torus_one_contact, exact_inclined_torus_two_open_contacts, exact_inclined_torus_mixed_contacts, exact_sphere_plane, exact_sphere_plane_arcs, exact_sphere_sector_arcs, exact_sphere_band_arcs, exact_cylinder_plane, exact_cylinder_opening_plane, exact_cylinder_sector_opening_plane, exact_plate_clipped_sector, exact_cone_ellipse, exact_torus_meridian, exact_torus_axial, exact_torus_axial_arcs, exact_torus_meridian_arcs, normalize_spherical_seams, exact_sphere_pair, exact_spherical_patch_pair, exact_two_window_sector, exact_two_window_plate, exact_cone_window, exact_cone_two_window, exact_cone_clipped_window, exact_cone_clipped_two_window, exact_revolution_plane)
    if (any(type(flag) is not bool for flag in options) or sum(options) > 1
            or preserve_exact_pair is not None and any(options[1:])):
        raise ValueError('Choose one exact face section mode.')
    if exact_revolution_plane and link_id is not None:
        raise ValueError(REVOLUTION_SECTION_LOST)
    spherical_pair = exact_sphere_pair or exact_spherical_patch_pair
    valid_pair_roles = valid_spherical_patch_pair_roles if exact_spherical_patch_pair else valid_sphere_pair_roles
    if preserve_sphere_pair is not None and (
            not spherical_pair or link_id is None or not isinstance(preserve_sphere_pair, dict)
            or set(preserve_sphere_pair) != {SPHERE_PAIR_ANCHOR, 'section_roles'}
            or not valid_sphere_pair_anchor(preserve_sphere_pair.get(SPHERE_PAIR_ANCHOR))
            or not valid_pair_roles(preserve_sphere_pair.get('section_roles'))):
        raise ValueError('Relink must retain the saved spherical pair anchor and latitude branches.')
    if spherical_pair and link_id is not None and preserve_sphere_pair is None:
        raise ValueError('Relink must retain the saved spherical pair anchor and latitude branches.')
    if preserve_tracked_rail_order is not None and (
            any(options) or link_id is None or not valid_tracked_rail_order(preserve_tracked_rail_order)):
        raise ValueError('Relink must retain the saved directed cylindrical rail identities.')
    if preserve_tracked_spherical_order is not None and (
            any(options) or link_id is None or preserve_tracked_rail_order is not None
            or not valid_tracked_spherical_order(preserve_tracked_spherical_order)):
        raise ValueError('Relink must retain the saved directed spherical arc identities.')
    if preserve_normalized_spherical_order is not None and (
            not normalize_spherical_seams or link_id is None
            or not valid_tracked_spherical_order(preserve_normalized_spherical_order)):
        raise ValueError('Relink must keep the original normalized spherical arc sectors and directions.')
    if normalize_spherical_seams and link_id is not None and preserve_normalized_spherical_order is None:
        raise ValueError('Choose the previously reviewed spherical arc order before relinking.')
    if (type(exact_spline) is not bool or preserve_exact_pair is not None
            and (not exact_spline or preserve_exact_pair not in EXACT_SPLINE_FACE_PAIR_MODES)):
        raise ValueError('Relink must keep the original exact face section mode.')
    if preserve_spline_spline is not None and (
            not exact_spline_spline or preserve_spline_spline not in SPLINE_SPLINE_SECTION_MODES):
        raise ValueError('Relink must retain the saved exact spline-pair chart axis.')
    if preserve_exact_extruded is not None and (
            not exact_extruded or preserve_exact_extruded not in EXACT_STATION_EXTRUDED_MODES):
        raise ValueError('Relink must keep the original exact extruded face intersection mode.')
    if (preserve_round_slot_topology is not None or
            preserve_exact_extruded == EXACT_ROUND_SLOT_EXTRUDED_SECTION):
        if (preserve_exact_extruded != EXACT_ROUND_SLOT_EXTRUDED_SECTION or link_id is None
                or preserve_round_slot_topology is None):
            raise ValueError('Relink must preserve the reviewed round-slot crossing curves.')
        validate_section_topology(preserve_round_slot_topology)
    source_ref = _pin_section_face(source_id, source_shape, source_names, face_index)
    if locked_sphere_plane_source is not None:
        if not (exact_sphere_plane or exact_sphere_plane_arcs or exact_sphere_sector_arcs or exact_sphere_band_arcs or spherical_pair):
            raise ValueError('A locked sphere-plane source requires the exact spherical section mode.')
        if locked_sphere_plane_source.get('feature_id') != source_id:
            raise ValueError('Keep the original live face of the spherical section.')
        selected = projection_support_faces(source_shape)[face_index]
        ref = (locked_sphere_plane_source if valid_surface_support_reference(locked_sphere_plane_source)
               else {**locked_sphere_plane_source, 'track_survivors': False})
        pinned, _ = _resolve_section_face(ref, source_shape, source_names)
        if (not selected.is_same(pinned)
                or reference_support_identity(source_ref) != reference_support_identity(locked_sphere_plane_source)):
            raise ValueError('Keep the original live face of the spherical section.')
        source_ref = deepcopy(locked_sphere_plane_source)
    target_ref = _pin_section_face(target_id, target_shape, target_names, target_index)
    mode = (EXACT_REVOLUTION_PLANE_SECTION if exact_revolution_plane else
            (preserve_spline_spline or EXACT_SPLINE_SPLINE_SECTION) if exact_spline_spline else
            (preserve_exact_extruded or EXACT_EXTRUDED_FACE_SECTION) if exact_extruded else
            CYLINDER_RAIL_SECTION if exact_cylinder else COAXIAL_ROUND_SECTION if exact_coaxial else
            TOROIDAL_ROUND_SECTION if exact_toroidal else CROSS_CYLINDER_SECTION if exact_cross else
            OBLIQUE_CROSS_CYLINDER_SECTION if exact_oblique_cross else CONIC_RAIL_SECTION if exact_conic else
            OPEN_CONE_SECTION if exact_open_cone else INCLINED_TORUS_SECTION if exact_inclined_torus else
            INCLINED_TORUS_CROSSING if exact_inclined_torus_crossing else
            INCLINED_TORUS_ONE_CONTACT if exact_inclined_torus_one_contact else
            INCLINED_TORUS_TWO_OPEN_CONTACTS if exact_inclined_torus_two_open_contacts else
            INCLINED_TORUS_MIXED_CONTACTS if exact_inclined_torus_mixed_contacts else
            SPHERE_PAIR_SECTION if exact_sphere_pair else
            SPHERICAL_PATCH_PAIR_SECTION if exact_spherical_patch_pair else
            SPHERICAL_SEAM_NORMALIZED_ARCS if normalize_spherical_seams else
            SPHERE_PLANE_SECTION if exact_sphere_plane else
            SPHERE_PLANE_ARCS_SECTION if exact_sphere_plane_arcs else
            SPHERE_SECTOR_ARCS_SECTION if exact_sphere_sector_arcs else
            SPHERE_BAND_ARCS_SECTION if exact_sphere_band_arcs else
            CYLINDER_PLANE_SECTION if exact_cylinder_plane else
            CYLINDER_OPENING_PLANE_SECTION if exact_cylinder_opening_plane else
            CONE_CLIPPED_WINDOW_SECTION if exact_cone_clipped_window else
            CONE_CLIPPED_TWO_WINDOW_SECTION if exact_cone_clipped_two_window else
            CONE_WINDOW_SECTION if exact_cone_window else
            CONE_TWO_WINDOW_SECTION if exact_cone_two_window else
            TWO_WINDOW_PLATE_SECTION if exact_two_window_plate else
            TWO_WINDOW_SECTOR_SECTION if exact_two_window_sector else
            PLATE_CLIPPED_SECTOR_SECTION if exact_plate_clipped_sector else
            CYLINDER_SECTOR_OPENING_PLANE_SECTION if exact_cylinder_sector_opening_plane else
            CONE_PLANE_ELLIPSE_SECTION if exact_cone_ellipse else
            TORUS_MERIDIAN_SECTION if exact_torus_meridian else
            TORUS_AXIAL_SECTION if exact_torus_axial else
            TORUS_AXIAL_ARCS_SECTION if exact_torus_axial_arcs else
            TORUS_MERIDIAN_ARCS_SECTION if exact_torus_meridian_arcs else FACE_PAIR_GROUP)
    if exact_spline:
        first = projection_support_faces(source_shape)[face_index]
        second = projection_support_faces(target_shape)[target_index]
        mode = preserve_exact_pair or exact_spline_pair_mode(first, second)
    if preserve_tracked_rail_order is not None:
        mode = TRACKED_GENERIC_CYLINDER_RAILS
    if preserve_tracked_spherical_order is not None:
        mode = TRACKED_GENERIC_SPHERICAL_ARCS
    link = {'id': uuid4().hex if link_id is None else link_id, 'operation': PROJECT_SURFACE, 'kind': 'face',
            'source_id': source_id, 'direction_mode': mode, 'source_face': source_ref, 'target_face': target_ref}
    if preserve_sphere_pair is not None:
        link.update(deepcopy(preserve_sphere_pair))
    if preserve_tracked_rail_order is not None:
        link['section_roles'] = list(preserve_tracked_rail_order)
    if preserve_tracked_spherical_order is not None:
        link['section_roles'] = list(preserve_tracked_spherical_order)
    if preserve_normalized_spherical_order is not None:
        link['section_roles'] = list(preserve_normalized_spherical_order)
    if exact_spline_spline and preserve_spline_spline is None:
        geometry = _new_exact_spline_pair_group(link, source_shape, source_names, target_shape, target_names)
    elif exact_extruded and preserve_exact_extruded is None:
        args = link, source_shape, source_names, target_shape, target_names
        try:
            try:
                geometry = _two_face_group(*args, creating=True, recognize_round_slots=True)
            except SketchNativeChartRequired:
                link['direction_mode'] = EXACT_NATIVE_CHART_EXTRUDED_SECTION
                geometry = _two_face_group(*args, creating=True, recognize_round_slots=True)
            except SketchStationLawMismatch:
                link['direction_mode'] = EXACT_COMPOSED_EXTRUDED_SECTION
                try:
                    geometry = _two_face_group(*args, creating=True, recognize_round_slots=True)
                except SketchStationLawMismatch:
                    link['direction_mode'] = EXACT_REDUCED_EXTRUDED_SECTION
                    geometry = _two_face_group(*args, creating=True, recognize_round_slots=True)
        except SketchRoundSlotRequired:
            link['direction_mode'] = EXACT_ROUND_SLOT_EXTRUDED_SECTION
            geometry = _two_face_group(*args, creating=True)
    else:
        geometry = _two_face_group(link, source_shape, source_names, target_shape, target_names,
                                   creating=True, track_new_generic=link_id is None)
    if (preserve_round_slot_topology is not None
            and preserve_round_slot_topology != link['section_topology']):
        raise ValueError('Relink must preserve the reviewed round-slot crossing curves.')
    validate_surface_projection(link)
    return link, geometry


def rebuild_surface_projection(link, sketch, target_shape, target_names, *, source_names=None, direction_results=None, direction_body_names=None):
    validate_surface_projection(link)
    if reference := link.get(PROJECTION_DIRECTION_REFERENCE):
        try:
            direction = resolve_projection_direction(reference, direction_results or {}, direction_body_names)
        except ValueError as exc:
            raise SurfaceProjectionReferenceLost(str(exc)) from exc
        directed = {**link, 'vector': list(direction)}
        try:
            return _rebuild_surface_projection_geometry(directed, sketch, target_shape, target_names, source_names)
        except SurfaceProjectionReferenceLost:
            raise
        except (ValueError, RuntimeError) as exc:
            # The chosen live direction may turn tangent or leave the finite
            # support after a parameter edit. Preserve the last good model
            # curve as unresolved, not a silently clamped or unrelated result.
            raise SurfaceProjectionReferenceLost(f'{PROJECTION_DIRECTION_INVALID_PREFIX}{exc}') from exc
    return _rebuild_surface_projection_geometry(link, sketch, target_shape, target_names, source_names)


PROJECTION_DIRECTION_INVALID_PREFIX = 'The current projection direction cannot reach the target face: '


def resolve_projection_face(target, target_shape, target_names):
    if valid_surface_support_reference(target):
        face, _owner = _resolve_section_face(target, target_shape, target_names)
    else:
        if not callable(getattr(target_shape, 'solids', None)) or not target_shape.solids():
            raise SurfaceProjectionReferenceLost('The target solid face of Project to Surface is unavailable.')
        try:
            face_index = resolve_reference(target, target_shape, target['feature_id'], tolerance=1.e-6,
                                           body_names=target_names)
        except ValueError as exc:
            raise SurfaceProjectionReferenceLost(f'The target face reference is unresolved: {exc}') from exc
        face = list(target_shape.faces())[face_index]
    return face


def _rebuild_surface_projection_geometry(link, sketch, target_shape, target_names, source_names):
    from UI.model.sketch_links import LinkedSketchGeometry

    mode = link['direction_mode']
    if mode in GENERIC_NUMERICAL_POINT_MODES:
        try:
            if mode==GENERIC_NUMERICAL_VERTEX_CLOSEST:
                point=resolve_projection_vertex(link['source_vertex'],link['source_id'],sketch,source_names)
            elif mode==GENERIC_NUMERICAL_NAMED_POINT_CLOSEST:
                point=named_planar_source_point(sketch,link['point_name'])
            else:
                point=native_datum_source_point(sketch)
            if point is None:
                raise ValueError(GENERIC_NUMERICAL_POINT_LOST)
            face=resolve_projection_face(link['target_face'],target_shape,target_names)
            _replay_generic_independent_trim(link,face)
            foot=closest_generic_trimmed_point(point,face)
        except (ValueError,RuntimeError) as error:
            raise SurfaceProjectionReferenceLost(str(error)) from error
        return LinkedSketchGeometry((),(foot.point,),spatial=True,
                                    numerical_point_review=(foot.role,foot.distance))
    if mode == GENERIC_APPROXIMATE_CURVE_CLOSEST:
        source=dict(named_surface_projection_curves(sketch)).get(link['curve'])
        if source is None:
            raise SurfaceProjectionReferenceLost(GENERIC_APPROXIMATE_LOST)
        face=resolve_projection_face(link['target_face'],target_shape,target_names)
        try:
            _replay_generic_independent_trim(link,face)
            periodic=link.get(GENERIC_APPROXIMATE_PERIODIC_CHART) is True
            if periodic != uses_periodic_closest_chart(face):
                raise ValueError('Restore the original reviewed periodic chart of the approximate closest curve.')
            closed=link.get(GENERIC_APPROXIMATE_CLOSED_SOURCE) is True
            if bool(source.is_closed)!=closed:
                raise ValueError('Restore the original reviewed closure of the approximate closest curve source.')
            if GENERIC_APPROXIMATE_TRIM_RUNS in link:
                path=approximate_generic_trimmed_runs(source,face,tolerance=link[GENERIC_APPROXIMATE_TOLERANCE],
                                                     allow_periodic=periodic,allow_closed=closed)
                if tuple(link[GENERIC_APPROXIMATE_TRIM_RUNS])!=path.recipe:
                    raise ValueError(TRIM_RUN_LOST)
                return _generic_run_geometry(link,path)
            path=approximate_generic_trimmed_curve(source,face,tolerance=link[GENERIC_APPROXIMATE_TOLERANCE],
                                                   allow_periodic=periodic,allow_closed=closed)
        except (ValueError,RuntimeError) as error:
            raise SurfaceProjectionReferenceLost(str(error)) from error
        return LinkedSketchGeometry(((link['id']+GENERIC_APPROXIMATE_SUFFIX,path.edge),),(),spatial=True,
                                    approximation_review=(path.tolerance,path.max_reviewed_error,path.reviewed_stations))
    if mode in FACE_PAIR_MODES:
        return _two_face_group(link, sketch, source_names, target_shape, target_names)
    if mode in (*PLANAR_POINT_MODES, *ROUND_POINT_MODES, *VERTEX_CLOSEST_MODES, *PLANAR_POINT_VECTOR_MODES,
                *RATIONAL_SURFACE_RAY_MODES):
        if link['kind'] == 'vertex':
            try:
                source = resolve_projection_vertex(link['source_vertex'], link['source_id'], sketch, source_names)
            except ValueError as exc:
                raise SurfaceProjectionReferenceLost(f'The selected solid vertex is no longer available: {exc}') from exc
        else:
            named = link['kind'] == POINT_KIND
            source = named_planar_source_point(sketch, link['point_name']) if named else native_datum_source_point(sketch)
            if source is None:
                raise SurfaceProjectionReferenceLost('The selected standalone sketch point is no longer available.' if named
                                                    else 'The selected construction point is no longer available.')
        face = resolve_projection_face(link['target_face'], target_shape, target_names)
        try:
            if mode in CURVED_VERTEX_CLOSEST_MODES:
                recipe = curved_vertex_link_family(link).recipe
            else:
                recipe = ROUND_POINT_RECIPE_BY_MODE.get(mode)
            if ray := RAY_RECIPE_BY_MODE.get(mode):
                options = {'expected_openings':link[RATIONAL_BSPLINE_RAY_OPENINGS]} if ray.stores_opening_count else {}
                if ray is TOROIDAL_RAY_RECIPE:
                    options['region'] = link[TOROIDAL_POINT_REGION]
                if ray is CHAMFERED_BSPLINE_RAY_RECIPE:
                    options['expected'] = link[CHAMFERED_BSPLINE_POINT_TRIM]
                if ray is OPENED_CHAMFERED_BSPLINE_RAY_RECIPE:
                    options['expected'] = link[OPENED_CHAMFERED_BSPLINE_TRIM]
                point = ray.project(source,_direction(link['vector']),face,subtrim=ray.is_trimmed(mode),**options).point
            elif recipe is not None:
                if recipe is TOROIDAL_POINT_RECIPE:
                    point = recipe.foot(source, face, expected=link[TOROIDAL_POINT_REGION]).point
                elif recipe is CHAMFERED_RATIONAL_BSPLINE_POINT_RECIPE:
                    point = recipe.foot(source, face, expected=link[CHAMFERED_BSPLINE_POINT_TRIM]).point
                elif recipe is OPENED_CHAMFERED_BSPLINE_POINT_RECIPE:
                    point = recipe.foot(source, face, expected=link[OPENED_CHAMFERED_BSPLINE_TRIM]).point
                elif recipe is MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_RECIPE:
                    point = recipe.foot(source,face,expected_openings=link[MULTI_RECTANGULAR_BSPLINE_OPENINGS]).point
                else:
                    point = recipe.foot(source, face).point
            elif PLANAR_NATIVE_CLOSEST_REGION in link:
                signature = parse_native_planar_closest_region(link[PLANAR_NATIVE_CLOSEST_REGION])
                point = closest_native_planar_point(source, face, expected=signature)
            elif PLANAR_NATIVE_RAY_REGION in link:
                signature = parse_native_planar_ray_region(link[PLANAR_NATIVE_RAY_REGION])
                point = directed_native_planar_point(source, cad.Vector(_direction(link['vector'])), face,
                                                     expected=signature)
            elif region := link.get(PLANAR_ROUND_POINT_REGION):
                if mode in PLANAR_POINT_VECTOR_MODES:
                    point = directed_planar_round_point(source, cad.Vector(_direction(link['vector'])), face,
                                                        expected=region)
                else:
                    point = closest_planar_round_point(source, face, expected=region).point
            elif (ellipse := link.get(PLANAR_ELLIPTIC_POINT_REGION)) is not None:
                if mode in PLANAR_POINT_VECTOR_MODES:
                    point = directed_planar_elliptic_point(source, cad.Vector(_direction(link['vector'])), face,
                                                           expected=ellipse)
                else:
                    point = closest_planar_elliptic_point(source, face, expected=ellipse).point
            elif mode in PLANAR_POINT_VECTOR_MODES:
                point = directed_planar_point(source, cad.Vector(_direction(link['vector'])), face)
            else:
                point = closest_planar_point(source, face)
        except PlanarPointRayMiss as exc:
            reason = f'{PROJECTION_DIRECTION_INVALID_PREFIX}{exc}' if mode in PLANAR_GEOMETRY_VECTOR_MODES else str(exc)
            raise SurfaceProjectionReferenceLost(reason) from exc
        except ValueError as exc:
            raise SurfaceProjectionReferenceLost(str(exc)) from exc
        return LinkedSketchGeometry((), (point,), spatial=True)
    named = (named_surface_projection_curves
             if mode in (*AFFINE_SPLINE_VECTOR_MODES, *PARALLEL_CURVE_MODES, *CIRCULAR_CLOSEST_MODES, *SKEW_CURVE_MODES, *CURTAIN_MODES,
                         *CENTRAL_SPLINE_SPHERE_SECTION_MODES,
                         *SKETCH_PAIR_MODES, *CURTAIN_GROUP_MODES, PLANAR_CLOSEST, *ELLIPTIC_SPLINE_MODES, PLANAR_SPLINE_CONVEX_CLOSEST, PLANAR_SPLINE_REGION_CLOSEST, PLANAR_SPLINE_PIERCED_CLOSEST, *PLANAR_SPLINE_ROUND_MODES, *TRANSVERSE_SPLINE_CYLINDER_MODES, *SPLINE_CYLINDER_RIM_MODES, *SPLINE_CYLINDER_GENERATOR_MODES, *CYLINDER_SPATIAL_SPLINE_INTERIOR_MODES, *CYLINDER_SPATIAL_SPLINE_MIXED_MODES, *ROUND_SPLINE_MODES)
             else named_surface_projection_lines)
    source = dict(named(sketch)).get(link['curve'])
    if source is None:
        raise SurfaceProjectionReferenceLost('The selected named sketch curve is missing or ambiguous.')
    if mode in (SKETCH_PAIR_GROUP, TRACKED_TWO_SKETCH_SECTION, *EXACT_SKETCH_PAIR_MODES):
        return _pair_group(link, sketch, target_shape)
    if mode == SKETCH_PAIR:
        other = dict(named_surface_projection_curves(target_shape)).get(link['target_sketch']['curve'])
        if other is None:
            raise SurfaceProjectionReferenceLost('The second named sketch curve is missing or ambiguous.')
        edge = intersect_two_sketch_curves(source, tuple(sketch.plane.z_dir), other, tuple(target_shape.plane.z_dir))
        return LinkedSketchGeometry(((f"{link['id']}:section", edge),), (), spatial=True)
    face = resolve_projection_face(link['target_face'], target_shape, target_names)
    if mode in PIECEWISE_ROUND_CLOSEST_MODES:
        if CYLINDER_AXIAL_RIM_WITNESS in link:
            try:
                prove_cylinder_axial_rims(link, source, face, target_shape, target_names)
            except (ValueError, RuntimeError) as error:
                raise SurfaceProjectionReferenceLost(str(error)) from error
        return _piecewise_round_closest_group(link,source,face)
    if mode in (*ECCENTRIC_PLANAR_MODES, *PLANAR_SPLINE_ROUND_MODES, *PLANAR_CONIC_ROUND_MODES, *ELLIPTIC_SPLINE_MODES, PLANAR_SPLINE_CONVEX_CLOSEST, PLANAR_SPLINE_REGION_CLOSEST, PLANAR_SPLINE_PIERCED_CLOSEST, PLANAR_SEGMENT_PIERCED_CLOSEST, PLANAR_CONIC_CONVEX_CLOSEST, PLANAR_CONIC_REGION_CLOSEST, PLANAR_CONIC_PIERCED_CLOSEST, PLANAR_RECTANGLE_CLOSEST, PLANAR_DISK_CLOSEST, *ELLIPTIC_CLOSEST_MODES, PLANAR_CONVEX_CLOSEST, PLANAR_POLYGON_CLOSEST, PLANAR_ANNULUS_CLOSEST):
        return _planar_closest_group(link, source, sketch.plane, face)
    if mode in EXACT_OPENED_CURTAIN_MODES:
        return _exact_opened_section_group(link, source, sketch.plane, face)
    if mode in CURTAIN_GROUP_MODES:
        return _face_group(link, source, sketch.plane, face)
    if mode in PARALLEL_CURVE_MODES:
        result = exact_curve_projection_on_parallel_face(source, tuple(sketch.plane.z_dir), face, link.get('vector'))
    elif mode in SKEW_CURVE_MODES:
        if source.geom_type not in PLANAR_CURVE_KINDS or face.geom_type != cad.GeomType.PLANE:
            raise ValueError('Choose a named curved sketch edge and a planar target face.')
        vector = _direction(link['vector']) if mode in VECTOR_MODES else face.normal_at()
        result = project_curve_to_plane(source, tuple(sketch.plane.z_dir), face, tuple(vector),
                                        forward=mode in VECTOR_MODES)
    elif mode in VECTOR_CYLINDER_MODES:
        if face.geom_type != cad.GeomType.CYLINDER:
            raise ValueError('Cylindrical Along Vector requires a cylindrical face.')
        result, _ = project_line_along_vector_to_cylinder(
            source, face, _direction(link['vector']), expected_mode=mode)
    elif mode in AFFINE_SPLINE_VECTOR_MODES:
        try:
            result = project_line_to_spline_iso(
                source, face, _direction(link['vector']), allow_rational=mode == RATIONAL_SPLINE_VECTOR_MODE,
                weighted_chart=mode in (WEIGHTED_CHART_VECTOR_MODE, CONIC_WEIGHTED_VECTOR_MODE,
                                        HOLED_WEIGHTED_SPLINE_MODE),
                conic_source=mode in CONIC_SPLINE_VECTOR_MODES or (
                    mode in HOLED_SPLINE_VECTOR_MODES and source.geom_type in SPLINE_CONIC_KINDS),
                preserve_holes=mode in HOLED_SPLINE_VECTOR_MODES)
        except ValueError as exc:
            if mode not in RATIONAL_REPLAY_VECTOR_MODES:
                raise
            raise SurfaceProjectionReferenceLost(str(exc)) from exc
    elif mode==GENERATED_AXIAL_VECTOR:
        from UI.model.generated_split_projection import project_axial_line_to_extrusion
        result=project_axial_line_to_extrusion(source,face,_direction(link['vector']))
    elif mode==GENERATED_AXIAL_CLOSEST:
        from UI.model.generated_split_projection import closest_axial_line_on_extrusion
        result=closest_axial_line_on_extrusion(source,face)
    elif mode in VECTOR_CONE_MODES:
        result = project_line_along_vector_to_cone(source,face,_direction(link['vector']),expected_mode=mode)
    elif mode in VECTOR_PATCH_SPHERE_MODES:
        result, _ = vector_on_sphere_patch(source, face, _direction(link['vector']), expected_mode=mode)
    elif mode in FULL_VECTOR_SPHERE_MODES:
        result, _ = project_line_along_vector_to_sphere(
            source, face, _direction(link['vector']), expected_mode=mode)
    elif mode == PLANAR_CLOSEST:
        if PLANAR_SPLINE_BOUNDARY_WITNESS in link:
            try:
                return native_spline_boundary_geometry(link,source,face,target_shape,target_names)
            except (ValueError,RuntimeError) as error:
                raise SurfaceProjectionReferenceLost(str(error)) from error
        if face.geom_type != cad.GeomType.PLANE:
            raise ValueError('Planar Closest Point requires a planar face.')
        result = project_curve_to_plane(source, tuple(sketch.plane.z_dir), face, face.normal_at())
    elif mode in EXACT_SPLINE_CURTAIN_MODES:
        try:
            result = exact_line_curtain_section(source, tuple(sketch.plane.z_dir), face,
                                                weighted=mode == EXACT_WEIGHTED_CURTAIN)
        except ValueError as exc:
            raise SurfaceProjectionReferenceLost(str(exc)) from exc
    elif mode in CURTAIN_MODES:
        if _CURTAIN_TARGET_MODES.get(face.geom_type) != mode:
            raise ValueError('The selected intersection support changed type.')
        result = intersect_sketch_curtain(source, tuple(sketch.plane.z_dir), face)
    elif mode in (TORUS_LINE_CLOSEST, TORUS_CIRCLE_CLOSEST):
        result = closest_on_torus(source, face, circle=mode == TORUS_CIRCLE_CLOSEST)
    elif mode in (SPHERE_PATCH_LINE_CLOSEST, SPHERE_PATCH_CIRCLE_CLOSEST):
        result = closest_on_sphere_patch(source, face, circle=mode == SPHERE_PATCH_CIRCLE_CLOSEST)
    elif mode == CYLINDER_ARC_CLAMP_MODE:
        try:
            result = replay_cylinder_arc_clamp(link, source, face, target_shape, target_names)
        except (ValueError, RuntimeError) as exc:
            raise SurfaceProjectionReferenceLost(str(exc)) from exc
        return LinkedSketchGeometry(((f"{link['id']}:section:1:1", result),), (), spatial=True)
    elif mode in (CONE_PATCH_CIRCLE_CLOSEST, CYLINDER_PATCH_CIRCLE_CLOSEST):
        expected = cad.GeomType.CONE if mode == CONE_PATCH_CIRCLE_CLOSEST else cad.GeomType.CYLINDER
        if face.geom_type != expected:
            raise ValueError('The selected circular projection support changed type.')
        result = closest_circle_on_radial_patch(source, face)
    elif mode in (SPLINE_CYLINDER_COVERAGE, SPLINE_SECTOR_COVERAGE):
        try:
            result = closest_spline_coverage_on_cylinder(source, face, sector=mode == SPLINE_SECTOR_COVERAGE)
        except ValueError as exc:
            raise SurfaceProjectionReferenceLost(str(exc)) from exc
    elif mode == SPLINE_CYLINDER_CLOSEST:
        result=closest_spline_on_cylinder(source,face)
    elif mode in CYLINDER_SPATIAL_SPLINE_MIXED_MODES:
        return _cylinder_spatial_clamp_group(link, source, face)
    elif mode in CYLINDER_SPATIAL_SPLINE_INTERIOR_MODES:
        try:
            projector = (nearest_weighted_spatial_spline_on_cylinder if mode == CYLINDER_WEIGHTED_SPATIAL_SPLINE
                         else nearest_spatial_spline_on_cylinder)
            result = projector(source, face)
        except ValueError as exc:
            raise SurfaceProjectionReferenceLost(str(exc)) from exc
    elif mode in SPLINE_CYLINDER_GENERATOR_MODES:
        try:
            result = nearest_spline_on_cylinder_generator(source, face, mode=mode)
        except ValueError as exc:
            raise SurfaceProjectionReferenceLost(str(exc)) from exc
    elif mode in SPLINE_CYLINDER_RIM_MODES:
        try:
            result = nearest_spline_on_cylinder_rim(source, face, mode=mode)
        except ValueError as exc:
            raise SurfaceProjectionReferenceLost(str(exc)) from exc
    elif mode in ROUND_SPLINE_MODES:
        return _round_spline_group(link, source, sketch.plane, face)
    elif mode in TILTED_ELLIPSE_SINGLE_RIM_MODES:
        try:
            result = closest_tilted_ellipse_single_rim(source, face, mode=mode)
        except ValueError as exc:
            raise SurfaceProjectionReferenceLost(str(exc)) from exc
    elif mode in (TILTED_ELLIPSE_CYLINDER_CLOSEST, TILTED_ELLIPSE_CYLINDER_SECTOR_CLOSEST):
        try:
            result = closest_tilted_ellipse_on_cylinder(source, face, sector=mode == TILTED_ELLIPSE_CYLINDER_SECTOR_CLOSEST)
        except ValueError as exc:
            raise SurfaceProjectionReferenceLost(str(exc)) from exc
    elif mode in (ELLIPTICAL_CYLINDER_CLOSEST, ECCENTRIC_CIRCLE_CYLINDER_CLOSEST):
        result = closest_ellipse_on_cylinder(source, face, circle=mode == ECCENTRIC_CIRCLE_CYLINDER_CLOSEST)
    elif mode in CONIC_CYLINDER_COVERAGE_MODES:
        try:
            result = closest_conic_coverage_on_cylinder(
                source, face, circle=mode in (CIRCULAR_CYLINDER_COVERAGE, CIRCULAR_SECTOR_COVERAGE),
                sector=mode in CONIC_SECTOR_COVERAGE_MODES)
        except ValueError as exc:
            raise SurfaceProjectionReferenceLost(str(exc)) from exc
    elif mode in TORUS_CONIC_RIM_MODES:
        try:
            result, _ = closest_conic_on_torus_rim(
                source, face, preserve_mode=mode, sector=mode in TORUS_SECTOR_RIM_MODES)
        except ValueError as exc:
            raise SurfaceProjectionReferenceLost(str(exc)) from exc
    elif mode in TILTED_CONE_CORNER_POINT_MODES:
        try:
            point = closest_tilted_ellipse_cone_corner_point(source, face, mode=mode)
        except ValueError as exc:
            raise SurfaceProjectionReferenceLost(str(exc)) from exc
        return LinkedSketchGeometry((), (point,), spatial=True)
    elif mode in TILTED_ELLIPSE_CONE_SINGLE_SIDE_MODES:
        try:
            result = closest_tilted_ellipse_on_cone_single_side(source, face, mode=mode)
        except ValueError as exc:
            raise SurfaceProjectionReferenceLost(str(exc)) from exc
    elif mode in TILTED_ELLIPSE_CONE_MODES:
        try:
            result = closest_tilted_ellipse_on_cone(source, face, mode=mode)
        except ValueError as exc:
            raise SurfaceProjectionReferenceLost(str(exc)) from exc
    elif mode in CONE_CONIC_RIM_MODES:
        try:
            result, _ = closest_conic_on_cone_rim(source, face, preserve_mode=mode, sector=mode in CONE_SECTOR_RIM_MODES)
        except ValueError as exc:
            raise SurfaceProjectionReferenceLost(str(exc)) from exc
    elif mode in SPHERE_CONIC_RIM_COVERAGE_MODES:
        try:
            result, _ = closest_conic_coverage_on_sphere_rim(
                source, face, preserve_mode=mode, sector=mode in SPHERE_SECTOR_RIM_COVERAGE_MODES)
        except ValueError as exc:
            raise SurfaceProjectionReferenceLost(str(exc)) from exc
    elif mode in CENTRAL_SPLINE_SPHERE_SECTION_MODES:
        return _central_spline_group(link, source, sketch.plane, face)
    elif mode == CENTRAL_CONIC_SPHERE_CLOSEST:
        try:
            result = closest_central_conic_on_sphere(source, face)
        except ValueError as exc:
            raise SurfaceProjectionReferenceLost(str(exc)) from exc
    elif mode in CIRCULAR_CLOSEST_MODES:
        if _CIRCULAR_CLOSEST_TARGET_MODES.get(face.geom_type) != mode:
            raise ValueError('The selected circular projection support changed type.')
        result = closest_projection_of_circle(source, face)
    elif mode == 'intersection':
        result = intersection_curve_on_planar_face(source, tuple(sketch.plane.z_dir), face)
    elif link['direction_mode'] == 'intersection_cylinder':
        result = intersection_curve_on_cylindrical_face(source, tuple(sketch.plane.z_dir), face)
    elif mode == 'intersection_sphere':
        result = intersection_curve_on_spherical_face(source, tuple(sketch.plane.z_dir), face)
    elif mode == 'intersection_cone':
        result = intersection_curve_on_conical_face(source, tuple(sketch.plane.z_dir), face)
    elif link['direction_mode'] == 'closest':
        result = closest_projection_on_cylinder(source, face)
    elif mode == CLOSEST_CYLINDER_TRIM:
        result = closest_projection_on_trimmed_cylinder(source, face)
    elif mode == CLOSEST_CYLINDER_SECTOR_ARC:
        result = closest_projection_arc_on_sector(source, face)
    elif mode == CLOSEST_SPATIAL_CYLINDER:
        result = closest_projection_of_oblique_segment(source, face)
    elif mode == 'closest_sphere':
        result = closest_projection_on_sphere(source, face)
    elif mode == 'closest_cone':
        result = closest_projection_on_cone(source, face)
    else:
        result = exact_projection_on_planar_face(source, face, link.get('vector'))
    suffix = ('curve' if mode in (*PARALLEL_CURVE_MODES, *SKEW_CURVE_MODES, PLANAR_CLOSEST, *TILTED_ELLIPSE_CONE_MODES, *CYLINDER_SPATIAL_SPLINE_INTERIOR_MODES)
              else 'section' if mode in (*INTERSECTION_MODES[1:], *VECTOR_ROUND_MODES, *AFFINE_SPLINE_VECTOR_MODES, CLOSEST_SPATIAL_CYLINDER)
              else 'arc' if result.geom_type == cad.GeomType.CIRCLE else 'line')
    witness = mode if mode in SPLINE_CYLINDER_RIM_MODES else None
    return LinkedSketchGeometry(((f"{link['id']}:{suffix}", result),), (), spatial=True, cylinder_spline_rim=witness)


def _make_exact_point_recipe(source_id, target_id, target_shape, face_index, target_names, link_id):
    if not isinstance(source_id, str) or not source_id or not isinstance(target_id, str) or not target_id:
        raise ValueError('Select an earlier point source and a target face.')
    return {'id': uuid4().hex if link_id is None else link_id, 'source_id': source_id, 'operation': PROJECT_SURFACE,
            'target_face': _pin_projection_face(target_id, target_shape, target_names, face_index)}


def _finish_planar_point_projection(link, source, target, target_names, vector, source_names=None):
    results = direction_names = None
    if isinstance(vector, PointRayGeometryGuide):
        mode = PLANAR_VERTEX_GEOMETRY_VECTOR if link['kind'] == 'vertex' else PLANAR_POINT_GEOMETRY_VECTOR
        link.update(direction_mode=mode, vector=list(vector.resolve()))
        link[PROJECTION_DIRECTION_REFERENCE] = deepcopy(vector.reference)
        results, direction_names = vector.results, vector.body_names
    elif isinstance(vector, PlanarPointConstructionDirection):
        link.update(direction_mode=PLANAR_POINT_AXIS_VECTOR, vector=list(vector.resolve()))
        link[PROJECTION_DIRECTION_REFERENCE] = dict(vector.reference)
        results = vector.results
    elif vector is not None:
        link.update(direction_mode=PLANAR_POINT_VECTOR, vector=_direction(vector).tolist())
    face = resolve_projection_face(link['target_face'], target, target_names)
    if region := planar_round_point_kind(face):
        link[PLANAR_ROUND_POINT_REGION] = region
    elif (ellipse := planar_elliptic_point_region(face)) is not None:
        link[PLANAR_ELLIPTIC_POINT_REGION] = ellipse
    elif vector is not None and has_native_planar_ray_trim(face):
        link[PLANAR_NATIVE_RAY_REGION] = native_planar_ray_region(face)
    elif vector is None and has_native_planar_closest_trim(face):
        link[PLANAR_NATIVE_CLOSEST_REGION] = native_planar_closest_region(face)
    return link, rebuild_surface_projection(link, source, target, target_names, source_names=source_names,
                                            direction_results=results, direction_body_names=direction_names)


def make_planar_point_projection(source_id, sketch, name, target_id, target_shape, face_index, target_names,
                                 *, link_id=None, vector=None):
    link = _make_exact_point_recipe(source_id, target_id, target_shape, face_index, target_names, link_id)
    link.update(kind=POINT_KIND, direction_mode=PLANAR_POINT_CLOSEST, point_name=name)
    return _finish_planar_point_projection(link, sketch, target_shape, target_names, vector)


def make_planar_datum_projection(source_id, point, target_id, target_shape, face_index, target_names, *, link_id=None, vector=None):
    link = _make_exact_point_recipe(source_id, target_id, target_shape, face_index, target_names, link_id)
    link.update(kind=DATUM_POINT_KIND, direction_mode=PLANAR_DATUM_POINT_CLOSEST)
    return _finish_planar_point_projection(link, point, target_shape, target_names, vector)


def make_rational_bspline_ray_projection(source_id,source,target_id,target_shape,face_index,target_names,
                                         *,vector,subtrim=False,point_name=None,link_id=None):
    return _make_certified_point_ray_projection(BSPLINE_RAY_RECIPE,source_id,source,target_id,target_shape,face_index,target_names,
                                         vector=vector,subtrim=subtrim,point_name=point_name,link_id=link_id)


def make_multi_opened_rectangular_rational_bspline_ray_projection(
        source_id,source,target_id,target_shape,face_index,target_names,*,vector,point_name=None,link_id=None):
    return _make_certified_point_ray_projection(
        MULTI_RECTANGULAR_BSPLINE_RAY_RECIPE,source_id,source,target_id,target_shape,face_index,target_names,
        vector=vector,subtrim=True,point_name=point_name,link_id=link_id)


def make_rational_bezier_ray_projection(source_id,source,target_id,target_shape,face_index,target_names,
                                        *,vector,subtrim=False,point_name=None,link_id=None):
    return _make_certified_point_ray_projection(BEZIER_RAY_RECIPE,source_id,source,target_id,target_shape,face_index,target_names,
                                         vector=vector,subtrim=subtrim,point_name=point_name,link_id=link_id)


def make_spherical_ray_projection(source_id,source,target_id,target_shape,face_index,target_names,
                                   *,vector,sector=False,point_name=None,link_id=None):
    return _make_certified_point_ray_projection(SPHERICAL_RAY_RECIPE,source_id,source,target_id,target_shape,face_index,target_names,
                                         vector=vector,subtrim=sector,point_name=point_name,link_id=link_id)


def make_axial_ray_projection(source_id,source,target_id,target_shape,face_index,target_names,
                                *,vector,conical,sector=False,point_name=None,link_id=None):
    recipe = CONICAL_RAY_RECIPE if conical else CYLINDRICAL_RAY_RECIPE
    return _make_certified_point_ray_projection(recipe,source_id,source,target_id,target_shape,face_index,target_names,
                                         vector=vector,subtrim=sector,point_name=point_name,link_id=link_id)


def make_cylindrical_opening_ray_projection(source_id,source,target_id,target_shape,face_index,target_names,
                                            *,vector,sector=False,point_name=None,link_id=None):
    return _make_certified_point_ray_projection(
        CYLINDRICAL_OPENING_RAY_RECIPE,source_id,source,target_id,target_shape,face_index,target_names,
        vector=vector,subtrim=sector,point_name=point_name,link_id=link_id)


def make_conical_opening_ray_projection(source_id,source,target_id,target_shape,face_index,target_names,
                                         *,vector,sector=False,point_name=None,link_id=None):
    return _make_certified_point_ray_projection(
        CONICAL_OPENING_RAY_RECIPE,source_id,source,target_id,target_shape,face_index,target_names,
        vector=vector,subtrim=sector,point_name=point_name,link_id=link_id)


def make_conical_two_opening_ray_projection(source_id,source,target_id,target_shape,face_index,target_names,
                                             *,vector,sector=False,point_name=None,link_id=None):
    return _make_certified_point_ray_projection(
        CONICAL_TWO_OPENING_RAY_RECIPE,source_id,source,target_id,target_shape,face_index,target_names,
        vector=vector,subtrim=sector,point_name=point_name,link_id=link_id)


def make_toroidal_ray_projection(source_id,source,target_id,target_shape,face_index,target_names,
                                  *,vector,point_name=None,link_id=None):
    faces = projection_support_faces(target_shape)
    if type(face_index) is not int or not 0<=face_index<len(faces):
        raise ValueError('Choose an identifiable face on the selected support.')
    trimmed = toroidal_point_region(faces[face_index])!='full-ring'
    return _make_certified_point_ray_projection(
        TOROIDAL_RAY_RECIPE,source_id,source,target_id,target_shape,face_index,target_names,
        vector=vector,subtrim=trimmed,point_name=point_name,link_id=link_id)


def _make_certified_point_ray_projection(recipe,source_id,source,target_id,target_shape,face_index,target_names,
                                  *,vector,subtrim,point_name,link_id):
    link = _make_exact_point_recipe(source_id,target_id,target_shape,face_index,target_names,link_id)
    construction = isinstance(vector,(PlanarPointConstructionDirection,PointRayGeometryGuide))
    mode = recipe.mode(trimmed=subtrim,named=point_name is not None,axis=construction)
    face = resolve_projection_face(link['target_face'],target_shape,target_names)
    results = direction_names = None
    if construction:
        direction_names = vector.body_names if isinstance(vector,PointRayGeometryGuide) else None
        link[PROJECTION_DIRECTION_REFERENCE] = dict(vector.reference)
        results = vector.results
        vector = vector.resolve()
    link.update(kind=DATUM_POINT_KIND if point_name is None else POINT_KIND,
                direction_mode=mode,vector=_direction(vector).tolist())
    if recipe.stores_opening_count:
        link[RATIONAL_BSPLINE_RAY_OPENINGS] = len(face.inner_wires())
    if recipe is TOROIDAL_RAY_RECIPE:
        link[TOROIDAL_POINT_REGION] = toroidal_point_region(face)
    if recipe in (CHAMFERED_BSPLINE_RAY_RECIPE,OPENED_CHAMFERED_BSPLINE_RAY_RECIPE):
        _save_chamfer_point_support(link,face,opened=recipe is OPENED_CHAMFERED_BSPLINE_RAY_RECIPE)
    if point_name is not None:
        link['point_name'] = point_name
    return link,rebuild_surface_projection(link,source,target_shape,target_names,
                                           direction_results=results,direction_body_names=direction_names)


def _save_chamfer_point_support(link,face,*,opened):
    try:
        if opened:
            link[OPENED_CHAMFERED_BSPLINE_TRIM] = opened_chamfered_bspline_trim(face)
        else:
            link[CHAMFERED_BSPLINE_POINT_TRIM] = chamfered_rational_bspline_point_trim(face)
    except ValueError as exc:
        raise SurfaceProjectionReferenceLost(str(exc)) from exc


def make_opened_chamfered_bspline_ray_projection(
        source_id,source,target_id,target_shape,face_index,target_names,*,vector,point_name=None,link_id=None):
    return _make_certified_point_ray_projection(
        OPENED_CHAMFERED_BSPLINE_RAY_RECIPE,source_id,source,target_id,target_shape,face_index,target_names,
        vector=vector,subtrim=True,point_name=point_name,link_id=link_id)


def make_chamfered_rational_bspline_ray_projection(
        source_id,source,target_id,target_shape,face_index,target_names,*,vector,point_name=None,link_id=None):
    return _make_certified_point_ray_projection(
        CHAMFERED_BSPLINE_RAY_RECIPE,source_id,source,target_id,target_shape,face_index,target_names,
        vector=vector,subtrim=True,point_name=point_name,link_id=link_id)


def _make_round_point_projection(recipe, source_id, source, target_id, target_shape, face_index, target_names,
                                 *, point_name=None, link_id=None):
    link = _make_exact_point_recipe(source_id, target_id, target_shape, face_index, target_names, link_id)
    mode = recipe.mode_for_name(point_name)
    link.update(kind=recipe.source_kind(mode), direction_mode=mode)
    if point_name is not None:
        link['point_name'] = point_name
    if recipe is TOROIDAL_POINT_RECIPE:
        face = resolve_projection_face(link['target_face'], target_shape, target_names)
        try:
            link[TOROIDAL_POINT_REGION] = toroidal_point_region(face)
        except ValueError as exc:
            raise SurfaceProjectionReferenceLost(str(exc)) from exc
    elif recipe is MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_RECIPE:
        face = resolve_projection_face(link['target_face'],target_shape,target_names)
        try:
            _,_,holes = multi_opened_rectangular_rational_bspline_point_domain(face)
            link[MULTI_RECTANGULAR_BSPLINE_OPENINGS] = len(holes)
        except ValueError as exc:
            raise SurfaceProjectionReferenceLost(str(exc)) from exc
    elif recipe in (CHAMFERED_RATIONAL_BSPLINE_POINT_RECIPE,OPENED_CHAMFERED_BSPLINE_POINT_RECIPE):
        face = resolve_projection_face(link['target_face'], target_shape, target_names)
        _save_chamfer_point_support(link,face,opened=recipe is OPENED_CHAMFERED_BSPLINE_POINT_RECIPE)
    return link, rebuild_surface_projection(link, source, target_shape, target_names)


def make_opened_chamfered_bspline_point_projection(
        source_id, source, target_id, target_shape, face_index, target_names, *, point_name=None, link_id=None):
    return _make_round_point_projection(OPENED_CHAMFERED_BSPLINE_POINT_RECIPE, source_id, source,
                                        target_id, target_shape, face_index, target_names,
                                        point_name=point_name, link_id=link_id)


def make_chamfered_rational_bspline_point_projection(
        source_id, source, target_id, target_shape, face_index, target_names, *, point_name=None, link_id=None):
    return _make_round_point_projection(CHAMFERED_RATIONAL_BSPLINE_POINT_RECIPE, source_id, source,
                                        target_id, target_shape, face_index, target_names,
                                        point_name=point_name, link_id=link_id)


def make_cylindrical_point_projection(source_id, source, target_id, target_shape, face_index, target_names,
                                     *, point_name=None, link_id=None):
    return _make_round_point_projection(CYLINDRICAL_POINT_RECIPE, source_id, source, target_id, target_shape,
                                        face_index, target_names, point_name=point_name, link_id=link_id)


def make_cylindrical_opening_point_projection(source_id, source, target_id, target_shape, face_index, target_names,
                                             *, point_name=None, link_id=None):
    return _make_round_point_projection(CYLINDRICAL_OPENING_POINT_RECIPE, source_id, source, target_id, target_shape,
                                        face_index, target_names, point_name=point_name, link_id=link_id)


def make_conical_point_projection(source_id, source, target_id, target_shape, face_index, target_names,
                                 *, point_name=None, link_id=None):
    return _make_round_point_projection(CONICAL_POINT_RECIPE, source_id, source, target_id, target_shape,
                                        face_index, target_names, point_name=point_name, link_id=link_id)


def make_conical_opening_point_projection(source_id, source, target_id, target_shape, face_index, target_names,
                                          *, point_name=None, link_id=None):
    return _make_round_point_projection(CONICAL_OPENING_POINT_RECIPE, source_id, source, target_id, target_shape,
                                        face_index, target_names, point_name=point_name, link_id=link_id)


def make_conical_two_opening_point_projection(source_id, source, target_id, target_shape, face_index, target_names,
                                              *, point_name=None, link_id=None):
    return _make_round_point_projection(CONICAL_TWO_OPENING_POINT_RECIPE, source_id, source, target_id, target_shape,
                                        face_index, target_names, point_name=point_name, link_id=link_id)


def make_spherical_point_projection(source_id, source, target_id, target_shape, face_index, target_names,
                                    *, point_name=None, link_id=None):
    return _make_round_point_projection(SPHERICAL_POINT_RECIPE, source_id, source, target_id, target_shape,
                                        face_index, target_names, point_name=point_name, link_id=link_id)


def make_spherical_sector_point_projection(source_id, source, target_id, target_shape, face_index, target_names,
                                            *, point_name=None, link_id=None):
    return _make_round_point_projection(SPHERICAL_SECTOR_POINT_RECIPE, source_id, source, target_id, target_shape,
                                        face_index, target_names, point_name=point_name, link_id=link_id)


def make_spherical_patch_point_projection(source_id, source, target_id, target_shape, face_index, target_names,
                                           *, point_name=None, link_id=None):
    return _make_round_point_projection(SPHERICAL_PATCH_POINT_RECIPE, source_id, source, target_id, target_shape,
                                        face_index, target_names, point_name=point_name, link_id=link_id)


def make_spherical_polar_patch_point_projection(source_id, source, target_id, target_shape, face_index, target_names,
                                                 *, point_name=None, link_id=None):
    return _make_round_point_projection(SPHERICAL_POLAR_PATCH_POINT_RECIPE, source_id, source, target_id, target_shape,
                                        face_index, target_names, point_name=point_name, link_id=link_id)


def make_bezier_point_projection(source_id, source, target_id, target_shape, face_index, target_names,
                                 *, point_name=None, link_id=None):
    return _make_round_point_projection(BEZIER_POINT_RECIPE, source_id, source, target_id, target_shape,
                                        face_index, target_names, point_name=point_name, link_id=link_id)


def make_rectangular_bezier_point_projection(source_id, source, target_id, target_shape, face_index, target_names,
                                             *, point_name=None, link_id=None):
    return _make_round_point_projection(RECTANGULAR_BEZIER_POINT_RECIPE, source_id, source, target_id, target_shape,
                                        face_index, target_names, point_name=point_name, link_id=link_id)


def make_rational_bezier_point_projection(source_id, source, target_id, target_shape, face_index, target_names,
                                          *, point_name=None, link_id=None):
    return _make_round_point_projection(RATIONAL_BEZIER_POINT_RECIPE, source_id, source, target_id, target_shape,
                                        face_index, target_names, point_name=point_name, link_id=link_id)


def make_rectangular_rational_bezier_point_projection(source_id, source, target_id, target_shape, face_index,
                                                      target_names, *, point_name=None, link_id=None):
    return _make_round_point_projection(RECTANGULAR_RATIONAL_BEZIER_POINT_RECIPE, source_id, source, target_id,
                                        target_shape, face_index, target_names, point_name=point_name, link_id=link_id)


def make_rational_bspline_point_projection(source_id, source, target_id, target_shape, face_index, target_names,
                                           *, point_name=None, link_id=None):
    return _make_round_point_projection(RATIONAL_BSPLINE_POINT_RECIPE, source_id, source, target_id, target_shape,
                                        face_index, target_names, point_name=point_name, link_id=link_id)


def make_rectangular_rational_bspline_point_projection(source_id, source, target_id, target_shape, face_index,
                                                       target_names, *, point_name=None, link_id=None):
    return _make_round_point_projection(RECTANGULAR_RATIONAL_BSPLINE_POINT_RECIPE, source_id, source, target_id,
                                        target_shape, face_index, target_names, point_name=point_name, link_id=link_id)


def make_opened_rational_bspline_point_projection(source_id, source, target_id, target_shape, face_index,
                                                  target_names, *, point_name=None, link_id=None):
    return _make_round_point_projection(OPENED_RATIONAL_BSPLINE_POINT_RECIPE, source_id, source, target_id,
                                        target_shape, face_index, target_names, point_name=point_name, link_id=link_id)


def make_double_opened_rational_bspline_point_projection(source_id, source, target_id, target_shape, face_index,
                                                         target_names, *, point_name=None, link_id=None):
    return _make_round_point_projection(DOUBLE_OPENED_RATIONAL_BSPLINE_POINT_RECIPE, source_id, source, target_id,
                                        target_shape, face_index, target_names, point_name=point_name, link_id=link_id)


def make_multi_opened_rational_bspline_point_projection(source_id, source, target_id, target_shape, face_index,
                                                        target_names, *, point_name=None, link_id=None):
    return _make_round_point_projection(MULTI_OPENED_RATIONAL_BSPLINE_POINT_RECIPE, source_id, source, target_id,
                                        target_shape, face_index, target_names, point_name=point_name, link_id=link_id)


def make_opened_rectangular_rational_bspline_point_projection(source_id, source, target_id, target_shape, face_index,
                                                               target_names, *, point_name=None, link_id=None):
    return _make_round_point_projection(OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_RECIPE, source_id, source, target_id,
                                        target_shape, face_index, target_names, point_name=point_name, link_id=link_id)


def make_multi_opened_rectangular_rational_bspline_point_projection(
        source_id, source, target_id, target_shape, face_index, target_names, *, point_name=None, link_id=None):
    return _make_round_point_projection(MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_RECIPE,source_id,source,
                                        target_id,target_shape,face_index,target_names,
                                        point_name=point_name,link_id=link_id)


def make_toroidal_point_projection(source_id, source, target_id, target_shape, face_index, target_names,
                                   *, point_name=None, link_id=None):
    return _make_round_point_projection(TOROIDAL_POINT_RECIPE, source_id, source, target_id, target_shape,
                                        face_index, target_names, point_name=point_name, link_id=link_id)


def make_planar_vertex_projection(source_id, source_shape, source_names, vertex_index, target_id,
                                  target_shape, face_index, target_names, *, link_id=None, vector=None):
    reference = pin_projection_vertex(source_id, source_shape, source_names, vertex_index)
    return make_referenced_planar_vertex_projection(source_id, source_shape, source_names, reference, target_id,
                                                   target_shape, face_index, target_names, link_id=link_id, vector=vector)


def make_referenced_planar_vertex_projection(source_id, source_shape, source_names, reference, target_id,
                                             target_shape, face_index, target_names, *, link_id=None, vector=None):
    target = _pin_projection_face(target_id, target_shape, target_names, face_index)
    return make_planar_vertex_projection_on_face_reference(
        source_id, source_shape, source_names, reference, target, target_shape, target_names, link_id=link_id, vector=vector)


def make_planar_vertex_projection_on_face_reference(source_id, source_shape, source_names, reference, target,
                                                    target_shape, target_names, *, link_id=None, vector=None):
    link = {'id': uuid4().hex if link_id is None else link_id, 'source_id': source_id, 'operation': PROJECT_SURFACE,
            'kind': 'vertex', 'direction_mode': PLANAR_VERTEX_CLOSEST,
            'source_vertex': reference, 'target_face': target}
    return _finish_planar_point_projection(link, source_shape, target_shape, target_names, vector, source_names=source_names)


def make_round_vertex_projection(source_id, source_shape, source_names, vertex_index, target_id, target_shape,
                                 face_index, target_names, *, family, link_id=None):
    reference = pin_projection_vertex(source_id, source_shape, source_names, vertex_index)
    return make_referenced_round_vertex_projection(
        source_id, source_shape, source_names, reference, target_id, target_shape, face_index, target_names,
        family=family, link_id=link_id)


def make_referenced_round_vertex_projection(source_id, source_shape, source_names, reference, target_id,
                                            target_shape, face_index, target_names, *, family, link_id=None):
    target = _pin_projection_face(target_id, target_shape, target_names, face_index)
    return make_round_vertex_projection_on_face_reference(
        source_id, source_shape, source_names, reference, target, target_shape, target_names, family=family,
        link_id=link_id)


def make_round_vertex_projection_on_face_reference(source_id, source_shape, source_names, reference, target,
                                                    target_shape, target_names, *, family, link_id=None):
    supported = round_vertex_family(family)
    face = resolve_projection_face(target, target_shape, target_names)
    try:
        domain = supported.validate_face(face)
    except ValueError as exc:
        raise SurfaceProjectionReferenceLost(str(exc)) from exc
    link = {'id': uuid4().hex if link_id is None else link_id, 'source_id': source_id, 'operation': PROJECT_SURFACE,
            'kind': 'vertex', 'direction_mode': supported.mode, ROUND_VERTEX_FAMILY: family,
            'source_vertex': reference, 'target_face': target}
    if supported.recipe is TOROIDAL_POINT_RECIPE:
        link[TOROIDAL_POINT_REGION] = domain
    elif supported.mode == MULTI_OPENED_RECTANGULAR_BSPLINE_VERTEX_CLOSEST:
        link[MULTI_RECTANGULAR_BSPLINE_OPENINGS] = len(domain[2])
    elif supported.mode == CHAMFERED_RATIONAL_BSPLINE_VERTEX_CLOSEST:
        link[CHAMFERED_BSPLINE_POINT_TRIM] = domain
    elif supported.mode == OPENED_CHAMFERED_BSPLINE_VERTEX_CLOSEST:
        link[OPENED_CHAMFERED_BSPLINE_TRIM] = domain
    return link, rebuild_surface_projection(link, source_shape, target_shape, target_names, source_names=source_names)


def make_generic_numerical_point_projection(source_id,source,target_id,target_shape,face_index,target_names,
                                            *,point_name=None,link_id=None):
    """Explicit numerical nearest point, separate from certified families."""
    link=_make_exact_point_recipe(source_id,target_id,target_shape,face_index,target_names,link_id)
    if point_name is None:
        link.update(kind=DATUM_POINT_KIND,direction_mode=GENERIC_NUMERICAL_DATUM_POINT_CLOSEST)
    else:
        link.update(kind=POINT_KIND,direction_mode=GENERIC_NUMERICAL_NAMED_POINT_CLOSEST,point_name=point_name)
    _pin_generic_independent_trim(link,target_shape,target_names)
    return link,rebuild_surface_projection(link,source,target_shape,target_names)


def make_generic_numerical_vertex_projection(source_id,source_shape,source_names,vertex_index,
                                             target_id,target_shape,face_index,target_names,*,link_id=None):
    reference=pin_projection_vertex(source_id,source_shape,source_names,vertex_index)
    return make_referenced_generic_numerical_vertex_projection(
        source_id,source_shape,source_names,reference,target_id,target_shape,face_index,target_names,link_id=link_id)


def make_referenced_generic_numerical_vertex_projection(source_id,source_shape,source_names,reference,
                                                        target_id,target_shape,face_index,target_names,*,link_id=None):
    link=_make_exact_point_recipe(source_id,target_id,target_shape,face_index,target_names,link_id)
    link.update(kind='vertex',direction_mode=GENERIC_NUMERICAL_VERTEX_CLOSEST,source_vertex=deepcopy(reference))
    _pin_generic_independent_trim(link,target_shape,target_names)
    return link,rebuild_surface_projection(link,source_shape,target_shape,target_names,source_names=source_names)


def _generic_run_geometry(link,path):
    from UI.model.sketch_links import LinkedSketchGeometry
    return LinkedSketchGeometry(tuple(zip(approximate_reference_names(link),path.edges,strict=True)),(),spatial=True,
                                approximation_review=(path.tolerance,path.max_reviewed_error,path.reviewed_stations))


def make_generic_closest_curve_projection(source_id,sketch,key,target_id,target_shape,face_index,target_names,
                                          *,tolerance=.01,allow_periodic=False):
    """Explicit approximate reference; never an implicit fallback from exact modes."""
    from UI.model.sketch_links import LinkedSketchGeometry
    if type(allow_periodic) is not bool or not valid_generic_approximate_tolerance(tolerance):
        raise ValueError('Invalid approximate closest curve tolerance.')
    link={'id':uuid4().hex,'source_id':source_id,'operation':PROJECT_SURFACE,
          'kind':'sketch_curve','curve':key,'direction_mode':GENERIC_APPROXIMATE_CURVE_CLOSEST,
          'target_face':_pin_projection_face(target_id,target_shape,target_names,face_index),
          GENERIC_APPROXIMATE_TOLERANCE:float(tolerance)}
    face=resolve_projection_face(link['target_face'],target_shape,target_names)
    if allow_periodic and uses_periodic_closest_chart(face):
        link[GENERIC_APPROXIMATE_PERIODIC_CHART]=True
    source=dict(named_surface_projection_curves(sketch)).get(key)
    if source is not None and source.is_closed:
        link[GENERIC_APPROXIMATE_CLOSED_SOURCE]=True
    _pin_generic_independent_trim(link,target_shape,target_names)
    validate_surface_projection(link)
    if source is None:raise SurfaceProjectionReferenceLost(GENERIC_APPROXIMATE_LOST)
    periodic=link.get(GENERIC_APPROXIMATE_PERIODIC_CHART) is True
    closed=link.get(GENERIC_APPROXIMATE_CLOSED_SOURCE) is True
    try:
        # At NEW authoring time insist that any actual physical trim foot
        # use its owner run even if a smooth fit could hide the transition.
        # Older saved one-edge references replay without this new gate.
        path=approximate_generic_trimmed_curve(source,face,tolerance=float(tolerance),
                                                allow_periodic=periodic,allow_closed=closed,require_interior=True)
        return link,LinkedSketchGeometry(((link['id']+GENERIC_APPROXIMATE_SUFFIX,path.edge),),(),spatial=True,
                                    approximation_review=(path.tolerance,path.max_reviewed_error,path.reviewed_stations))
    except (ValueError,RuntimeError) as original_error:
        # A saved link never silently changes topology.
        try:
            path=approximate_generic_trimmed_runs(source,face,tolerance=float(tolerance),
                                                  allow_periodic=periodic,allow_closed=closed)
            link[GENERIC_APPROXIMATE_TRIM_RUNS]=list(path.recipe)
            validate_surface_projection(link)
            return link,_generic_run_geometry(link,path)
        except (ValueError,RuntimeError) as error:
            raise SurfaceProjectionReferenceLost(str(error)) from original_error


def make_surface_projection(source_id, sketch, key, target_id, target_shape, face_index, target_names, vector=None,
                            *, closest=False, intersection=False, link_id=None, preserve_trim=False, preserve_planar_spline_boundary=None,
                            preserve_sector_arc=False, use_curtain=False, preserve_skew=False, preserve_spatial=False,
                            all_pieces=False, preserve_eccentric=False, preserve_rectangle=False, preserve_disk=False, preserve_elliptic_disk=False, preserve_elliptic_openings=False, preserve_conic_elliptic_openings=False, preserve_convex=False,preserve_conic_convex=False,preserve_conic_region=False, preserve_conic_pierced=False,
                            preserve_polygon=False, preserve_annulus=False, preserve_segment_pierced=False, preserve_eccentric_planar=None, preserve_spline_convex=False, preserve_spline_elliptic=False, preserve_spline_elliptic_rim=False, preserve_spline_elliptic_knot_rim=False, preserve_spline_elliptic_multi_rim=False,
                            preserve_spline_elliptic_inside_rim=False, preserve_spline_elliptic_endpoint_rim=False,
                            preserve_spline_elliptic_two_endpoint_rims=False,
                            preserve_spline_elliptic_shared_endpoint_rim=False,
                            detect_spline_elliptic=True, preserve_spline_region=False, preserve_spline_pierced=False, preserve_conic_round=None, preserve_spline_round=None, preserve_round_spline=None, preserve_affine_spline=None,
                            exact_spline_section=False, preserve_exact_section=None, preserve_piecewise_cylinder=False, preserve_piecewise_cone=False, preserve_piecewise_sphere=False, preserve_piecewise_torus=False, preserve_piecewise_torus_arc=False, preserve_central_sphere_conic=False, preserve_central_sphere_spline=False, preserve_central_sphere_spline_trim=False, preserve_central_sphere_spline_rim=None, preserve_central_sphere_spline_mixed=False, preserve_central_sphere_spline_sector_mixed=False, preserve_sphere_sector_conic=False, preserve_sphere_band_conic=False, preserve_transverse_spline=None, preserve_spline_cylinder_rim=None, preserve_spline_cylinder_side=None, preserve_cylinder_spatial_spline=False, preserve_weighted_spatial_spline=False, preserve_weighted_spatial_clamp=False, preserve_weighted_spatial_two_rims=False, preserve_weighted_spatial_side=False, preserve_weighted_spatial_two_sides=False, preserve_weighted_spatial_side_rim=False, preserve_weighted_spatial_corner=False, preserve_weighted_extended_corner=None, preserve_cylinder_spatial_clamp=False, preserve_cylinder_spatial_two_rims=False, preserve_cylinder_spatial_side=False, preserve_cylinder_spatial_two_sides=False, preserve_cylinder_spatial_side_rim=False, preserve_cylinder_spatial_corner=False, preserve_cylinder_spatial_two_corners=False, preserve_cylinder_spatial_corner_two_sides=False, preserve_cylinder_spatial_corner_two_rims=False, preserve_conic_coverage=None, preserve_sphere_rim_coverage=None, preserve_cone_rim=None, preserve_tilted_cone=None, preserve_torus_rim=None, preserve_tilted_ellipse=False, preserve_tilted_ellipse_rims=False, preserve_closed_tilted_ellipse_rims=False, preserve_tilted_single_rim=None, preserve_tilted_ellipse_sector=False, preserve_tilted_ellipse_sector_side=False, preserve_tilted_both_sector_sides=False, preserve_tilted_sector_axial_rims=False, preserve_tilted_sector_corners=False):
    if (type(exact_spline_section) is not bool
            or exact_spline_section and (not intersection or use_curtain or all_pieces)
            or preserve_exact_section is not None
            and (not exact_spline_section or preserve_exact_section not in EXACT_SPLINE_SECTION_MODES)
            or closest and intersection or (use_curtain or all_pieces) and not intersection
            or preserve_skew and (closest or intersection) or (closest or intersection) and vector is not None):
        raise ValueError('Choose one projection mode.')
    accepted = {cad.GeomType.PLANE}
    if closest:
        accepted.update(_CIRCULAR_CLOSEST_TARGET_MODES)
        accepted.add(cad.GeomType.EXTRUSION)
    if vector is not None:
        accepted.update((cad.GeomType.CYLINDER,cad.GeomType.SPHERE,cad.GeomType.CONE,cad.GeomType.EXTRUSION,cad.GeomType.BEZIER,cad.GeomType.BSPLINE))
    if intersection:
        accepted.update(_CURTAIN_TARGET_MODES)
    faces = projection_support_faces(target_shape)
    if type(face_index) is not int or not 0 <= face_index < len(faces) or faces[face_index].geom_type not in accepted:
        raise ValueError('Select a planar, cylindrical, spherical, conical or toroidal face for Closest Point.' if closest
                         else 'Select a trimmed analytic, Bézier or B-spline face for Intersection Curve.'
                         if intersection else 'Along Vector supports planes and regular cylindrical, conical and spherical faces.'
                         if vector is not None else 'Select an actual planar solid face.')
    face = faces[face_index]
    target_kind = face.geom_type
    source = dict(named_surface_projection_curves(sketch)).get(key)
    if source is None:
        raise ValueError('The selected named sketch curve is missing or ambiguous.')
    if preserve_planar_spline_boundary is not None and (
            not closest or target_kind!=cad.GeomType.PLANE or source.geom_type!=cad.GeomType.LINE):
        raise ValueError('Relink must retain the original planar spline boundary.')
    if preserve_affine_spline is not None and (vector is None or target_kind not in SPLINE_KINDS
                                                or preserve_affine_spline not in AFFINE_SPLINE_VECTOR_MODES):
        raise ValueError('Relink must keep the original surface projection direction and mode.')
    elliptic_spline = (closest and source.geom_type in SPLINE_KINDS and not source.is_closed
                       and is_elliptic_spline_support(face))
    saved_elliptic = sum((preserve_spline_elliptic, preserve_spline_elliptic_rim,
                          preserve_spline_elliptic_knot_rim, preserve_spline_elliptic_multi_rim,
                          preserve_spline_elliptic_inside_rim, preserve_spline_elliptic_endpoint_rim,
                          preserve_spline_elliptic_two_endpoint_rims, preserve_spline_elliptic_shared_endpoint_rim))
    if saved_elliptic > 1:
        raise ValueError('Choose one saved elliptical spline projection mode.')
    if saved_elliptic and not elliptic_spline:
        raise ValueError('Relink needs an open native spline and an elliptical planar face.')
    curved = source.geom_type != cad.GeomType.LINE
    ellipse_cylinder = target_kind == cad.GeomType.CYLINDER and source.geom_type == cad.GeomType.ELLIPSE
    tilted_pins = sum((bool(preserve_tilted_ellipse), bool(preserve_tilted_ellipse_rims),
                       bool(preserve_closed_tilted_ellipse_rims), preserve_tilted_single_rim is not None,
                       bool(preserve_tilted_ellipse_sector), bool(preserve_tilted_ellipse_sector_side),
                       bool(preserve_tilted_both_sector_sides), bool(preserve_tilted_sector_axial_rims),
                       bool(preserve_tilted_sector_corners)))
    if (tilted_pins > 1 or tilted_pins and (not closest or not ellipse_cylinder)
            or preserve_tilted_single_rim is not None and preserve_tilted_single_rim not in TILTED_ELLIPSE_SINGLE_RIM_MODES):
        raise ValueError('Relink requires another tilted ellipse and the same cylindrical Closest Point mode.')
    cone_conic = target_kind == cad.GeomType.CONE and source.geom_type in (cad.GeomType.ELLIPSE, cad.GeomType.CIRCLE)
    torus_conic = target_kind == cad.GeomType.TORUS and source.geom_type in (cad.GeomType.ELLIPSE, cad.GeomType.CIRCLE)
    if preserve_torus_rim is not None and (
            not closest or not torus_conic or preserve_torus_rim not in TORUS_CONIC_RIM_MODES):
        raise ValueError('Relink requires the same toroidal rim coverage.')
    if preserve_tilted_cone is not None and (
            preserve_tilted_cone not in TILTED_ELLIPSE_CONE_MODES or not closest or not cone_conic
            or source.geom_type != cad.GeomType.ELLIPSE or preserve_cone_rim is not None):
        raise ValueError('Relink requires another tilted ellipse and the same conical band Closest Point mode.')
    if preserve_cone_rim is not None and (
            not closest or not cone_conic or preserve_cone_rim not in CONE_CONIC_RIM_MODES):
        raise ValueError('Relink requires the same conical rim coverage.')
    sphere_conic = target_kind == cad.GeomType.SPHERE and source.geom_type in (cad.GeomType.ELLIPSE, cad.GeomType.CIRCLE)
    if preserve_sphere_rim_coverage is not None and (
            preserve_sphere_rim_coverage not in SPHERE_CONIC_RIM_COVERAGE_MODES or not closest or not sphere_conic):
        raise ValueError('Relink requires the same spherical latitude rim coverage.')
    if (preserve_central_sphere_conic or preserve_sphere_sector_conic or preserve_sphere_band_conic) and (not closest or not sphere_conic):
        raise ValueError('Relink requires another central conic and native spherical face.')
    spline_round = target_kind in MERIDIAN_SPLINE_MODES_BY_KIND and source.geom_type in SPLINE_KINDS
    central_modes = tuple(mode for mode in (
        CENTRAL_SPLINE_SPHERE_CLOSEST if preserve_central_sphere_spline else None,
        CENTRAL_SPLINE_SPHERE_TRIM_CLOSEST if preserve_central_sphere_spline_trim else None,
        preserve_central_sphere_spline_rim,
        CENTRAL_SPLINE_SPHERE_MIXED if preserve_central_sphere_spline_mixed else None,
        CENTRAL_SPLINE_SPHERE_SECTOR_MIXED if preserve_central_sphere_spline_sector_mixed else None,
    ) if mode is not None)
    if (len(central_modes) > 1 or central_modes and (not closest or not spline_round or target_kind != cad.GeomType.SPHERE)
            or (preserve_central_sphere_spline_mixed or preserve_central_sphere_spline_sector_mixed
                or preserve_central_sphere_spline_rim is not None)
            and (preserve_round_spline is not None or preserve_transverse_spline is not None)
            or preserve_central_sphere_spline_rim is not None
            and preserve_central_sphere_spline_rim not in CENTRAL_SPLINE_SPHERE_RIM_MODES):
        raise ValueError('Relink requires another central spline and native spherical face with the original mode.')
    if preserve_transverse_spline is not None and (
            preserve_transverse_spline not in TRANSVERSE_SPLINE_CYLINDER_MODES or not closest or not spline_round
            or target_kind != cad.GeomType.CYLINDER or not transverse_cylinder_spline(source, face)):
        raise ValueError('Relink requires a transverse spline and the original cylindrical projection mode.')
    if preserve_spline_cylinder_rim is not None and (
            preserve_spline_cylinder_rim not in SPLINE_CYLINDER_RIM_MODES or not closest or not spline_round
            or target_kind != cad.GeomType.CYLINDER or central_modes
            or preserve_transverse_spline is not None or preserve_round_spline is not None):
        raise ValueError('Relink requires another open spline and the original cylinder rim mode.')
    if preserve_spline_cylinder_side is not None and (
            preserve_spline_cylinder_side not in SPLINE_CYLINDER_GENERATOR_MODES
            or not closest or not spline_round or target_kind != cad.GeomType.CYLINDER
            or central_modes or preserve_transverse_spline is not None
            or preserve_round_spline is not None or preserve_spline_cylinder_rim is not None):
        raise ValueError('Relink requires another open spline and the original cylindrical side.')
    if preserve_weighted_extended_corner is not None and preserve_weighted_extended_corner not in CYLINDER_WEIGHTED_EXTENDED_CORNER_MODES:
        raise ValueError('Choose a supported weighted cylindrical corner route.')
    cylinder_spatial_preservation = (preserve_cylinder_spatial_spline, preserve_weighted_spatial_spline,
                                     preserve_weighted_extended_corner is not None,
                                     preserve_weighted_spatial_clamp, preserve_weighted_spatial_two_rims,
                                     preserve_weighted_spatial_side, preserve_weighted_spatial_two_sides,
                                     preserve_weighted_spatial_side_rim, preserve_weighted_spatial_corner,
                                     preserve_cylinder_spatial_clamp,
                                     preserve_cylinder_spatial_two_rims, preserve_cylinder_spatial_side,
                                     preserve_cylinder_spatial_two_sides, preserve_cylinder_spatial_side_rim,
                                     preserve_cylinder_spatial_corner, preserve_cylinder_spatial_two_corners,
                                     preserve_cylinder_spatial_corner_two_sides, preserve_cylinder_spatial_corner_two_rims)
    if any(cylinder_spatial_preservation) and (
            sum(map(bool, cylinder_spatial_preservation)) != 1 or not closest or not spline_round
            or target_kind != cad.GeomType.CYLINDER
            or central_modes or preserve_transverse_spline is not None or preserve_round_spline is not None
            or preserve_spline_cylinder_rim is not None or preserve_spline_cylinder_side is not None):
        raise ValueError('Relink requires another open quadratic spline and the original spatial cylindrical rail mode.')
    if preserve_round_spline is not None and (
            not closest or not spline_round or preserve_round_spline not in
            (MERIDIAN_SPLINE_MODES_BY_KIND[target_kind], PARALLEL_SPLINE_MODES_BY_KIND.get(target_kind),
             SECTOR_SPLINE_MODES_BY_KIND.get(target_kind), EQUATORIAL_SECTOR_MODES_BY_KIND.get(target_kind),
             MERIDIAN_RIM_SPLINE_MODES_BY_KIND.get(target_kind))):
        raise ValueError('Relink requires another spline with the same round projection mode.')
    if (closest and curved and target_kind != cad.GeomType.PLANE
            and source.geom_type != cad.GeomType.CIRCLE and not ellipse_cylinder and not sphere_conic and not cone_conic and not torus_conic and not spline_round):
        raise ValueError('On this curved face, Closest Point requires a line, coaxial circle or circular arc.')
    if target_kind==cad.GeomType.EXTRUSION and not intersection and curved:
        raise ValueError('Choose a straight source parallel to the native extrusion axis.')
    if ((preserve_trim or preserve_sector_arc or preserve_spatial or preserve_piecewise_cylinder)
            and (not closest or curved or target_kind != cad.GeomType.CYLINDER)):
        raise ValueError('Relink must keep the original surface projection direction and mode.')
    if preserve_piecewise_cone and (not closest or curved or target_kind != cad.GeomType.CONE):
        raise ValueError('Relink must keep the original surface projection direction and mode.')
    if preserve_piecewise_torus_arc and (
            not closest or source.geom_type != cad.GeomType.CIRCLE or target_kind != cad.GeomType.TORUS):
        raise ValueError('Relink must retain the coaxial arc and toroidal surface mode.')
    if preserve_piecewise_torus and (not closest or curved or target_kind != cad.GeomType.TORUS):
        raise ValueError('Relink must keep the original surface projection direction and mode.')
    if preserve_piecewise_sphere and (not closest or curved or target_kind != cad.GeomType.SPHERE):
        raise ValueError('Relink must keep the original surface projection direction and mode.')
    if (preserve_rectangle or preserve_disk or preserve_elliptic_disk or preserve_elliptic_openings or preserve_conic_elliptic_openings or preserve_convex or preserve_polygon or preserve_annulus or preserve_segment_pierced) and (not closest or target_kind != cad.GeomType.PLANE or curved):
        raise ValueError('Relink must keep the original surface projection direction and mode.')
    if preserve_eccentric_planar is not None:
        required = {ECCENTRIC_SEGMENT_CLOSEST: (cad.GeomType.LINE,),
                    ECCENTRIC_CONIC_CLOSEST: (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE),
                    ECCENTRIC_SPLINE_CLOSEST: SPLINE_KINDS}
        if (not closest or target_kind != cad.GeomType.PLANE or preserve_eccentric_planar not in required
                or source.geom_type not in required[preserve_eccentric_planar]):
            raise ValueError('Relink must keep the original circular face projection type.')
    if (preserve_conic_convex or preserve_conic_region or preserve_conic_pierced) and (not closest or target_kind!=cad.GeomType.PLANE or source.geom_type not in (cad.GeomType.CIRCLE,cad.GeomType.ELLIPSE)):
        raise ValueError('Relink requires another finite planar conic projection.')
    if preserve_conic_round is not None and (preserve_conic_round not in PLANAR_CONIC_ROUND_MODES or not closest or target_kind!=cad.GeomType.PLANE or source.geom_type not in (cad.GeomType.CIRCLE,cad.GeomType.ELLIPSE)):
        raise ValueError('Relink requires another round planar conic projection.')
    if preserve_spline_round is not None and (preserve_spline_round not in PLANAR_SPLINE_ROUND_MODES or not closest or target_kind!=cad.GeomType.PLANE or source.geom_type not in SPLINE_KINDS):
        raise ValueError('Relink requires another round planar spline projection.')
    if (preserve_spline_convex or preserve_spline_region or preserve_spline_pierced) and (not closest or target_kind!=cad.GeomType.PLANE or source.geom_type not in SPLINE_KINDS):
        raise ValueError('Relink requires another finite planar spline projection.')
    coverage_modes = {
        cad.GeomType.ELLIPSE: (ELLIPTICAL_CYLINDER_COVERAGE, ELLIPTICAL_SECTOR_COVERAGE),
        cad.GeomType.CIRCLE: (CIRCULAR_CYLINDER_COVERAGE, CIRCULAR_SECTOR_COVERAGE),
    }.get(source.geom_type, ())
    if preserve_conic_coverage is not None and (not closest or target_kind != cad.GeomType.CYLINDER
                                                 or preserve_conic_coverage not in coverage_modes):
        raise ValueError('Relink must keep the original circular or elliptical coverage type.')
    if preserve_eccentric and (not closest or target_kind != cad.GeomType.CYLINDER or source.geom_type != cad.GeomType.CIRCLE):
        raise ValueError('Relink must keep the original surface projection direction and mode.')
    if preserve_skew and not curved:
        raise ValueError('Relink requires another curved sketch edge.')
    if exact_spline_section:
        if target_kind not in SPLINE_KINDS or curved:
            raise ValueError('Exact spline section needs a named straight segment and native spline face.')
        weighted = weighted_spline_target(face)
        if preserve_exact_section is not None:
            mode = preserve_exact_section
        elif face.inner_wires():
            mode = EXACT_OPENED_WEIGHTED_CURTAIN if weighted else EXACT_OPENED_AFFINE_CURTAIN
        else:
            mode = EXACT_WEIGHTED_CURTAIN if weighted else EXACT_AFFINE_CURTAIN
    elif all_pieces:
        mode = _CURTAIN_GROUP_TARGET_MODES[target_kind]
    elif intersection:
        mode = (_CURTAIN_TARGET_MODES[target_kind] if curved or use_curtain
                or target_kind not in _INTERSECTION_TARGET_MODES else _INTERSECTION_TARGET_MODES[target_kind])
    elif closest and spline_round:
        if preserve_weighted_extended_corner is not None:
            mode = preserve_weighted_extended_corner
        elif preserve_weighted_spatial_corner:
            mode = CYLINDER_WEIGHTED_SPATIAL_CORNER
        elif preserve_weighted_spatial_side_rim:
            mode = CYLINDER_WEIGHTED_SPATIAL_SIDE_RIM
        elif preserve_weighted_spatial_two_sides:
            mode = CYLINDER_WEIGHTED_SPATIAL_TWO_SIDES
        elif preserve_weighted_spatial_side:
            mode = CYLINDER_WEIGHTED_SPATIAL_SIDE
        elif preserve_weighted_spatial_two_rims:
            mode = CYLINDER_WEIGHTED_SPATIAL_TWO_RIMS
        elif preserve_weighted_spatial_clamp:
            mode = CYLINDER_WEIGHTED_SPATIAL_CLAMP
        elif preserve_weighted_spatial_spline:
            mode = CYLINDER_WEIGHTED_SPATIAL_SPLINE
        elif preserve_cylinder_spatial_corner_two_rims:
            mode = CYLINDER_SPATIAL_SPLINE_CORNER_TWO_RIMS
        elif preserve_cylinder_spatial_corner_two_sides:
            mode = CYLINDER_SPATIAL_SPLINE_CORNER_TWO_SIDES
        elif preserve_cylinder_spatial_two_corners:
            mode = CYLINDER_SPATIAL_SPLINE_TWO_CORNERS
        elif preserve_cylinder_spatial_corner:
            mode = CYLINDER_SPATIAL_SPLINE_CORNER
        elif preserve_cylinder_spatial_side_rim:
            mode = CYLINDER_SPATIAL_SPLINE_SIDE_RIM
        elif preserve_cylinder_spatial_two_sides:
            mode = CYLINDER_SPATIAL_SPLINE_TWO_SIDES
        elif preserve_cylinder_spatial_side:
            mode = CYLINDER_SPATIAL_SPLINE_SIDE
        elif preserve_cylinder_spatial_two_rims:
            mode = CYLINDER_SPATIAL_SPLINE_TWO_RIMS
        elif preserve_cylinder_spatial_clamp:
            mode = CYLINDER_SPATIAL_SPLINE_CLAMP
        elif preserve_cylinder_spatial_spline:
            mode = CYLINDER_SPATIAL_SPLINE_CLOSEST
        elif preserve_spline_cylinder_side is not None:
            mode = preserve_spline_cylinder_side
        elif preserve_spline_cylinder_rim is not None:
            mode = preserve_spline_cylinder_rim
        elif preserve_transverse_spline is not None:
            mode = preserve_transverse_spline
        elif preserve_round_spline is not None:
            mode = preserve_round_spline
        elif central_modes:
            mode, = central_modes
        elif target_kind == cad.GeomType.CYLINDER and transverse_cylinder_spline(source, face):
            mode = SPLINE_CYLINDER_CLOSEST
        elif target_kind == cad.GeomType.CYLINDER and (rim := cylinder_rim_spline_mode(source, face)):
            mode = rim
        elif target_kind == cad.GeomType.CYLINDER and (side := cylinder_spline_generator_mode(source, face)):
            mode = side
        elif target_kind == cad.GeomType.CYLINDER and (corner_mode := weighted_extended_corner_mode(source, face)):
            mode = corner_mode
        elif target_kind == cad.GeomType.CYLINDER and matches_weighted_spatial_corner(source, face):
            mode = CYLINDER_WEIGHTED_SPATIAL_CORNER
        elif target_kind == cad.GeomType.CYLINDER and matches_weighted_spatial_side_rim(source, face):
            mode = CYLINDER_WEIGHTED_SPATIAL_SIDE_RIM
        elif target_kind == cad.GeomType.CYLINDER and matches_weighted_spatial_side(source, face, two_sides=True):
            mode = CYLINDER_WEIGHTED_SPATIAL_TWO_SIDES
        elif target_kind == cad.GeomType.CYLINDER and matches_weighted_spatial_side(source, face):
            mode = CYLINDER_WEIGHTED_SPATIAL_SIDE
        elif target_kind == cad.GeomType.CYLINDER and matches_weighted_spatial_spline(source, face):
            mode = CYLINDER_WEIGHTED_SPATIAL_SPLINE
        elif target_kind == cad.GeomType.CYLINDER and matches_weighted_spatial_clamp(source, face):
            mode = CYLINDER_WEIGHTED_SPATIAL_CLAMP
        elif target_kind == cad.GeomType.CYLINDER and matches_weighted_spatial_clamp(source, face, two_rims=True):
            mode = CYLINDER_WEIGHTED_SPATIAL_TWO_RIMS
        elif target_kind == cad.GeomType.CYLINDER and matches_cylinder_spatial_spline(source, face):
            mode = CYLINDER_SPATIAL_SPLINE_CLOSEST
        elif target_kind == cad.GeomType.CYLINDER and matches_cylinder_spatial_clamp(source, face):
            mode = CYLINDER_SPATIAL_SPLINE_CLAMP
        elif target_kind == cad.GeomType.CYLINDER and matches_cylinder_spatial_clamp(source, face, two_rims=True):
            mode = CYLINDER_SPATIAL_SPLINE_TWO_RIMS
        elif target_kind == cad.GeomType.CYLINDER and matches_cylinder_spatial_side(source, face):
            mode = CYLINDER_SPATIAL_SPLINE_SIDE
        elif target_kind == cad.GeomType.CYLINDER and matches_cylinder_spatial_side(source, face, two_sides=True):
            mode = CYLINDER_SPATIAL_SPLINE_TWO_SIDES
        elif target_kind == cad.GeomType.CYLINDER and matches_cylinder_spatial_side_rim(source, face):
            mode = CYLINDER_SPATIAL_SPLINE_SIDE_RIM
        elif target_kind == cad.GeomType.CYLINDER and matches_cylinder_spatial_corner(source, face):
            mode = CYLINDER_SPATIAL_SPLINE_CORNER
        elif target_kind == cad.GeomType.CYLINDER and matches_cylinder_spatial_two_corners(source, face):
            mode = CYLINDER_SPATIAL_SPLINE_TWO_CORNERS
        elif target_kind == cad.GeomType.CYLINDER and matches_cylinder_spatial_corner_two_sides(source, face):
            mode = CYLINDER_SPATIAL_SPLINE_CORNER_TWO_SIDES
        elif target_kind == cad.GeomType.CYLINDER and matches_cylinder_spatial_corner_two_rims(source, face):
            mode = CYLINDER_SPATIAL_SPLINE_CORNER_TWO_RIMS
        elif target_kind in PARALLEL_SPLINE_MODES_BY_KIND and equatorial_round_spline(source, face):
            mode = equatorial_sector_spline_mode(source, face) or PARALLEL_SPLINE_MODES_BY_KIND[target_kind]
        elif target_kind == cad.GeomType.SPHERE and (central := oblique_central_spline_mode(source, sketch.plane, face)):
            mode = central
        else:
            mode = (sector_spline_side_mode(source, face) or meridian_rim_clamp_mode(source, face)
                    or MERIDIAN_SPLINE_MODES_BY_KIND[target_kind])
    elif preserve_torus_rim is not None:
        mode = preserve_torus_rim
    elif closest and torus_conic and source.geom_type == cad.GeomType.ELLIPSE:
        _, mode = closest_conic_on_torus_rim(source, face, sector=None)
    elif preserve_cone_rim is not None:
        mode = preserve_cone_rim
    elif closest and cone_conic and source.geom_type == cad.GeomType.ELLIPSE:
        mode = preserve_tilted_cone or tilted_ellipse_cone_mode(source, face)
        if mode is None:
            _, mode = closest_conic_on_cone_rim(source, face, sector=not conical_sector(face)[4])
    elif preserve_sphere_rim_coverage is not None:
        mode = preserve_sphere_rim_coverage
    elif closest and preserve_sphere_band_conic:
        mode = CONIC_SPHERE_BAND_CLOSEST
    elif closest and preserve_sphere_sector_conic:
        mode = CONIC_SPHERE_SECTOR_CLOSEST
    elif closest and sphere_conic and (preserve_central_sphere_conic or source.geom_type == cad.GeomType.ELLIPSE):
        mode = CENTRAL_CONIC_SPHERE_CLOSEST
    elif preserve_conic_coverage is not None:
        mode = preserve_conic_coverage
    elif closest and ellipse_cylinder:
        if preserve_tilted_sector_corners:
            mode = TILTED_ELLIPSE_SECTOR_CORNERS_CLOSEST
        elif preserve_tilted_sector_axial_rims:
            mode = TILTED_ELLIPSE_SECTOR_AXIAL_RIMS_CLOSEST
        elif preserve_tilted_both_sector_sides:
            mode = TILTED_ELLIPSE_SECTOR_BOTH_SIDES_CLOSEST
        elif preserve_tilted_ellipse_sector_side:
            mode = TILTED_ELLIPSE_SECTOR_SIDE_CLOSEST
        elif preserve_tilted_ellipse_sector:
            mode = TILTED_ELLIPSE_CYLINDER_SECTOR_CLOSEST
        elif preserve_tilted_single_rim is not None:
            mode = preserve_tilted_single_rim
        elif preserve_closed_tilted_ellipse_rims:
            mode = TILTED_CLOSED_ELLIPSE_CYLINDER_RIMS_CLOSEST
        elif preserve_tilted_ellipse_rims:
            mode = TILTED_ELLIPSE_CYLINDER_RIMS_CLOSEST
        elif preserve_tilted_ellipse or qualifies_tilted_ellipse_cylinder(source, face):
            mode = TILTED_ELLIPSE_CYLINDER_CLOSEST
        elif qualifies_tilted_ellipse_cylinder(source, face, sector=True):
            mode = TILTED_ELLIPSE_CYLINDER_SECTOR_CLOSEST
        elif qualifies_tilted_ellipse_sector_corners(source, face):
            mode = TILTED_ELLIPSE_SECTOR_CORNERS_CLOSEST
        elif qualifies_tilted_ellipse_cylinder_rims(source, face, sector=True):
            mode = TILTED_ELLIPSE_SECTOR_AXIAL_RIMS_CLOSEST
        elif qualifies_tilted_ellipse_sector_side(source, face, both=True):
            mode = TILTED_ELLIPSE_SECTOR_BOTH_SIDES_CLOSEST
        elif qualifies_tilted_ellipse_sector_side(source, face):
            mode = TILTED_ELLIPSE_SECTOR_SIDE_CLOSEST
        elif qualifies_tilted_ellipse_cylinder_rims(source, face):
            mode = (TILTED_CLOSED_ELLIPSE_CYLINDER_RIMS_CLOSEST if source.is_closed
                    else TILTED_ELLIPSE_CYLINDER_RIMS_CLOSEST)
        else:
            mode = tilted_ellipse_single_rim_mode(source, face) or ELLIPTICAL_CYLINDER_CLOSEST
    elif preserve_eccentric:
        mode = ECCENTRIC_CIRCLE_CYLINDER_CLOSEST
    elif preserve_eccentric_planar is not None:
        mode = preserve_eccentric_planar
    elif preserve_conic_round is not None:
        mode=preserve_conic_round
    elif preserve_spline_round is not None:
        mode=preserve_spline_round
    elif preserve_spline_pierced:
        mode = PLANAR_SPLINE_PIERCED_CLOSEST
    elif preserve_spline_region:
        mode = PLANAR_SPLINE_REGION_CLOSEST
    elif preserve_spline_elliptic_shared_endpoint_rim:
        mode = PLANAR_SPLINE_ELLIPTIC_SHARED_ENDPOINT_RIM_CLOSEST
    elif preserve_spline_elliptic_two_endpoint_rims:
        mode = PLANAR_SPLINE_ELLIPTIC_TWO_ENDPOINT_RIMS_CLOSEST
    elif preserve_spline_elliptic_endpoint_rim:
        mode = PLANAR_SPLINE_ELLIPTIC_ENDPOINT_RIM_CLOSEST
    elif preserve_spline_elliptic_inside_rim:
        mode = PLANAR_SPLINE_ELLIPTIC_INSIDE_RIM_CLOSEST
    elif preserve_spline_elliptic_multi_rim:
        mode = PLANAR_SPLINE_ELLIPTIC_MULTI_RIM_CLOSEST
    elif preserve_spline_elliptic_knot_rim:
        mode = PLANAR_SPLINE_ELLIPTIC_KNOT_RIM_CLOSEST
    elif preserve_spline_elliptic_rim:
        mode = PLANAR_SPLINE_ELLIPTIC_RIM_CLOSEST
    elif preserve_spline_elliptic or (
            detect_spline_elliptic and elliptic_spline and not (
                preserve_spline_convex or preserve_spline_region or preserve_spline_pierced)):
        mode = PLANAR_SPLINE_ELLIPTIC_CLOSEST
    elif preserve_spline_convex:
        mode=PLANAR_SPLINE_CONVEX_CLOSEST
    elif preserve_conic_pierced:
        mode = PLANAR_CONIC_PIERCED_CLOSEST
    elif preserve_conic_region:
        mode = PLANAR_CONIC_REGION_CLOSEST
    elif preserve_conic_convex:
        mode=PLANAR_CONIC_CONVEX_CLOSEST
    elif preserve_segment_pierced:
        mode = PLANAR_SEGMENT_PIERCED_CLOSEST
    elif preserve_rectangle or preserve_disk or preserve_elliptic_disk or preserve_elliptic_openings or preserve_conic_elliptic_openings or preserve_convex or preserve_polygon or preserve_annulus:
        mode = (PLANAR_ANNULUS_CLOSEST if preserve_annulus else PLANAR_POLYGON_CLOSEST if preserve_polygon else PLANAR_CONVEX_CLOSEST if preserve_convex
                else PLANAR_ELLIPTIC_CONIC_OPENINGS_CLOSEST if preserve_conic_elliptic_openings else
                PLANAR_ELLIPTIC_OPENINGS_CLOSEST if preserve_elliptic_openings else
                PLANAR_ELLIPTIC_DISK_CLOSEST if preserve_elliptic_disk else
                PLANAR_DISK_CLOSEST if preserve_disk else PLANAR_RECTANGLE_CLOSEST)
    elif closest:
        mode = (PLANAR_CLOSEST if target_kind == cad.GeomType.PLANE
                else PIECEWISE_TORUS_ARC_CLOSEST if preserve_piecewise_torus_arc
                else _CIRCULAR_CLOSEST_TARGET_MODES[target_kind] if curved
                else PIECEWISE_TORUS_CLOSEST if preserve_piecewise_torus
                else PIECEWISE_SPHERE_CLOSEST if preserve_piecewise_sphere
                else PIECEWISE_CONE_CLOSEST if preserve_piecewise_cone
                else PIECEWISE_CYLINDER_CLOSEST if preserve_piecewise_cylinder
                else CLOSEST_SPATIAL_CYLINDER if preserve_spatial
                else CLOSEST_CYLINDER_SECTOR_ARC if preserve_sector_arc
                else CLOSEST_CYLINDER_TRIM if preserve_trim
                else _LINEAR_CLOSEST_TARGET_MODES[target_kind])
        if target_kind == cad.GeomType.SPHERE and not preserve_piecewise_sphere:
            try:
                _complete_sphere(face)
            except ValueError:
                mode = SPHERE_PATCH_CIRCLE_CLOSEST if curved else SPHERE_PATCH_LINE_CLOSEST
        elif curved and target_kind == cad.GeomType.CYLINDER and not cylindrical_rectangle(face)[2]:
            mode = CYLINDER_PATCH_CIRCLE_CLOSEST
        elif curved and target_kind == cad.GeomType.CONE and not conical_sector(face)[4]:
            mode = CONE_PATCH_CIRCLE_CLOSEST
    elif target_kind in SPLINE_KINDS:
        weighted = weighted_spline_target(face)
        if preserve_affine_spline is not None:
            mode = preserve_affine_spline
        elif face.inner_wires():
            mode = HOLED_WEIGHTED_SPLINE_MODE if weighted else HOLED_AFFINE_SPLINE_MODE
        elif source.geom_type in SPLINE_CONIC_KINDS:
            mode = CONIC_WEIGHTED_VECTOR_MODE if weighted else CONIC_AFFINE_VECTOR_MODE
        elif weighted:
            mode = WEIGHTED_CHART_VECTOR_MODE
        else:
            mode = RATIONAL_SPLINE_VECTOR_MODE if rational_spline_source(source) else SPLINE_ISO_VECTOR_MODE
    elif target_kind==cad.GeomType.EXTRUSION:
        mode=GENERATED_AXIAL_VECTOR
    elif target_kind==cad.GeomType.CONE:
        _,mode = project_line_along_vector_to_cone(source,face,_direction(vector),with_mode=True)
    elif target_kind in (cad.GeomType.CYLINDER, cad.GeomType.SPHERE):
        if target_kind == cad.GeomType.CYLINDER:
            projector = project_line_along_vector_to_cylinder
        else:
            try:
                _complete_sphere(face)
            except ValueError:
                projector = vector_on_sphere_patch
            else:
                projector = project_line_along_vector_to_sphere
        _, mode = projector(source, face, _direction(vector))
    elif curved:
        skew = preserve_skew or sketch.plane.z_dir.cross(face.normal_at()).length > 1.e-10
        mode = SKEW_CURVE_MODES[vector is not None] if skew else PARALLEL_CURVE_MODES[vector is not None]
    else:
        mode = 'normal' if vector is None else 'vector'
    reference = _pin_projection_face(target_id, target_shape, target_names, face_index)
    link = {'id': uuid4().hex if link_id is None else link_id, 'operation': PROJECT_SURFACE, 'kind': 'sketch_curve', 'source_id': source_id,
            'curve': key, 'target_face': reference,
            'direction_mode': mode}
    if vector is not None:
        link['vector'] = list(vector)
    if preserve_planar_spline_boundary is not None:
        link[PLANAR_SPLINE_BOUNDARY_WITNESS]=deepcopy(preserve_planar_spline_boundary)
        validate_surface_projection(link)
        return link,rebuild_surface_projection(link,sketch,target_shape,target_names)
    if mode in CYLINDER_SPATIAL_SPLINE_MIXED_MODES:
        geometry = _cylinder_spatial_clamp_group(link, source, face, creating=True)
        validate_surface_projection(link)
        return link, geometry
    if mode in PIECEWISE_ROUND_CLOSEST_MODES:
        geometry = _piecewise_round_closest_group(link,source,face,creating=True)
        validate_surface_projection(link)
        return link,geometry
    if mode in EXACT_OPENED_CURTAIN_MODES:
        geometry = _exact_opened_section_group(link, source, sketch.plane, face, creating=True)
        validate_surface_projection(link)
        return link, geometry
    if mode in CENTRAL_SPLINE_SPHERE_SECTION_MODES:
        try:
            geometry = _central_spline_group(link, source, sketch.plane, face, creating=True)
        except SurfaceProjectionReferenceLost as original:
            if central_modes or mode != CENTRAL_SPLINE_SPHERE_TRIM_CLOSEST:
                raise
            # A new projection may span both kinds of valid closest locus.
            # Saved interior-only recipes never silently switch on replay/relink.
            for mixed in CENTRAL_SPLINE_SPHERE_MIXED_MODES:
                link['direction_mode'] = mixed
                try:
                    geometry = _central_spline_group(link, source, sketch.plane, face, creating=True)
                except SurfaceProjectionReferenceLost:
                    continue
                break
            else:
                raise original from None
        validate_surface_projection(link)
        return link, geometry
    if mode in ROUND_SPLINE_MODES:
        geometry = _round_spline_group(link, source, sketch.plane, face, creating=True)
        validate_surface_projection(link)
        return link, geometry
    if mode in (*ECCENTRIC_PLANAR_MODES, *PLANAR_SPLINE_ROUND_MODES, *PLANAR_CONIC_ROUND_MODES, *ELLIPTIC_SPLINE_MODES, PLANAR_SPLINE_CONVEX_CLOSEST, PLANAR_SPLINE_REGION_CLOSEST, PLANAR_SPLINE_PIERCED_CLOSEST, PLANAR_SEGMENT_PIERCED_CLOSEST, PLANAR_CONIC_CONVEX_CLOSEST, PLANAR_CONIC_REGION_CLOSEST, PLANAR_CONIC_PIERCED_CLOSEST, PLANAR_RECTANGLE_CLOSEST, PLANAR_DISK_CLOSEST, *ELLIPTIC_CLOSEST_MODES, PLANAR_CONVEX_CLOSEST, PLANAR_POLYGON_CLOSEST, PLANAR_ANNULUS_CLOSEST):
        try:
            geometry = _planar_closest_group(link, source, sketch.plane, face, creating=True)
        except ValueError as interior_error:
            if mode != PLANAR_SPLINE_ELLIPTIC_CLOSEST or preserve_spline_elliptic or not detect_spline_elliptic:
                raise
            for rim_mode in ELLIPTIC_SPLINE_RIM_MODES:
                candidate = dict(link, direction_mode=rim_mode)
                try:
                    geometry = _planar_closest_group(candidate, source, sketch.plane, face, creating=True)
                except ValueError:
                    continue
                link = candidate
                break
            else:
                raise interior_error from None
        validate_surface_projection(link)
        return link, geometry
    if all_pieces:
        geometry = _face_group(link, source, sketch.plane, face, creating=True)
        validate_surface_projection(link)
        return link, geometry
    validate_surface_projection(link)
    try:
        geometry = rebuild_surface_projection(link, sketch, target_shape, target_names)
    except SurfaceProjectionReferenceLost as radial_error:
        if mode != CENTRAL_CONIC_SPHERE_CLOSEST or preserve_central_sphere_conic:
            raise
        return _new_spherical_conic_trim(link, source, face, radial_error)
    except ConicAzimuthUncertain:
        if preserve_eccentric or mode not in (ELLIPTICAL_CYLINDER_CLOSEST, ECCENTRIC_CIRCLE_CYLINDER_CLOSEST):
            raise
        link['direction_mode'] = coverage_modes[0 if cylindrical_rectangle(face)[2] else 1]
        validate_surface_projection(link)
        return link, rebuild_surface_projection(link, sketch, target_shape, target_names)
    except SplineAzimuthReversal:
        if mode != SPLINE_CYLINDER_CLOSEST or preserve_transverse_spline is not None:
            raise
        _, _, full, _, _ = cylindrical_rectangle(face)
        link['direction_mode'] = SPLINE_CYLINDER_COVERAGE if full else SPLINE_SECTOR_COVERAGE
        validate_surface_projection(link)
        return link, rebuild_surface_projection(link, sketch, target_shape, target_names)
    except ValueError as projection_error:
        if link['direction_mode']==PLANAR_CLOSEST and source.geom_type in SPLINE_KINDS:
            boundary=tuple(face.edges())
            if has_eccentric_planar_openings(face):
                link['direction_mode'] = ECCENTRIC_SPLINE_CLOSEST
            elif len(boundary)==1 and boundary[0].geom_type==cad.GeomType.CIRCLE:
                link['direction_mode']=PLANAR_SPLINE_DISK_CLOSEST
            elif len(boundary)==2 and all(edge.geom_type==cad.GeomType.CIRCLE for edge in boundary):
                link['direction_mode']=PLANAR_SPLINE_ANNULUS_CLOSEST
            elif has_circular_opening(face):
                link['direction_mode'] = PLANAR_SPLINE_PIERCED_CLOSEST
            else:
                from UI.model.sketch_convex_closest import PolygonFrame

                try:
                    PolygonFrame.from_face(face)
                except ValueError:
                    link['direction_mode'] = PLANAR_SPLINE_REGION_CLOSEST
                else:
                    link['direction_mode'] = PLANAR_SPLINE_CONVEX_CLOSEST
            geometry=_planar_closest_group(link,source,sketch.plane,face,creating=True)
            validate_surface_projection(link)
            return link,geometry
        if link['direction_mode']==PLANAR_CLOSEST and source.geom_type in (cad.GeomType.CIRCLE,cad.GeomType.ELLIPSE):
            boundary=tuple(face.edges())
            if has_eccentric_planar_openings(face):
                link['direction_mode'] = ECCENTRIC_CONIC_CLOSEST
            elif len(boundary)==1 and boundary[0].geom_type==cad.GeomType.CIRCLE:
                link['direction_mode']=PLANAR_CONIC_DISK_CLOSEST
            elif len(boundary)==2 and all(edge.geom_type==cad.GeomType.CIRCLE for edge in boundary):
                link['direction_mode']=PLANAR_CONIC_ANNULUS_CLOSEST
            elif has_circular_opening(face):
                link['direction_mode'] = PLANAR_CONIC_PIERCED_CLOSEST
            else:
                from UI.model.sketch_convex_closest import PolygonFrame

                try:
                    PolygonFrame.from_face(face)
                except ValueError:
                    link['direction_mode'] = PLANAR_CONIC_REGION_CLOSEST
                else:
                    link['direction_mode'] = PLANAR_CONIC_CONVEX_CLOSEST
            geometry=_planar_closest_group(link,source,sketch.plane,face,creating=True)
            validate_surface_projection(link)
            return link,geometry
        if link['direction_mode'] == PLANAR_CLOSEST and not curved:
            boundary = tuple(face.edges())
            if (reference.get('kind')=='face' and any(edge.geom_type==cad.GeomType.BEZIER for edge in boundary)):
                try:
                    candidate=dict(link)
                    geometry=native_spline_boundary_geometry(candidate,source,face,target_shape,target_names,
                                                               creating=True)
                    validate_surface_projection(candidate)
                    return candidate,geometry
                except (ValueError,RuntimeError):
                    pass  # Existing planar closest families remain available.
            outside = face.outer_wire().edges()
            if len(outside) == 1 and outside[0].geom_type == cad.GeomType.ELLIPSE and face.inner_wires():
                kind = PLANAR_ELLIPTIC_CONIC_OPENINGS_CLOSEST if any(
                    edge.geom_type == cad.GeomType.ELLIPSE for wire in face.inner_wires() for edge in wire.edges()
                ) else PLANAR_ELLIPTIC_OPENINGS_CLOSEST
                link['direction_mode'] = kind
                geometry = _planar_closest_group(link,source,sketch.plane,face,creating=True)
                validate_surface_projection(link)
                return link,geometry
            if has_eccentric_planar_openings(face) or (has_circular_opening(face)
                    and not all(edge.geom_type == cad.GeomType.CIRCLE for edge in boundary)):
                link['direction_mode'] = (ECCENTRIC_SEGMENT_CLOSEST if has_eccentric_planar_openings(face)
                                          else PLANAR_SEGMENT_PIERCED_CLOSEST)
                geometry = _planar_closest_group(link, source, sketch.plane, face, creating=True)
                validate_surface_projection(link)
                return link, geometry
            if len(boundary) == 2 and all(edge.geom_type == cad.GeomType.CIRCLE for edge in boundary):
                link['direction_mode'] = PLANAR_ANNULUS_CLOSEST
                geometry = _planar_closest_group(link, source, sketch.plane, face, creating=True)
                validate_surface_projection(link)
                return link, geometry
            if len(boundary) == 1 and boundary[0].geom_type in (cad.GeomType.CIRCLE,cad.GeomType.ELLIPSE):
                link['direction_mode'] = (PLANAR_DISK_CLOSEST if boundary[0].geom_type == cad.GeomType.CIRCLE
                                          else PLANAR_ELLIPTIC_DISK_CLOSEST)
            else:
                link['direction_mode'] = PLANAR_RECTANGLE_CLOSEST
            try:
                geometry = _planar_closest_group(link, source, sketch.plane, face, creating=True)
            except ValueError:
                if link['direction_mode'] in (PLANAR_DISK_CLOSEST,PLANAR_ELLIPTIC_DISK_CLOSEST):
                    raise
                link['direction_mode'] = PLANAR_CONVEX_CLOSEST
                try:
                    geometry = _planar_closest_group(link, source, sketch.plane, face, creating=True)
                except ValueError:
                    link['direction_mode'] = PLANAR_POLYGON_CLOSEST
                    geometry = _planar_closest_group(link, source, sketch.plane, face, creating=True)
            validate_surface_projection(link)
            return link, geometry
        if link['direction_mode'] in ('closest_circle_sphere', SPHERE_PATCH_CIRCLE_CLOSEST):
            link['direction_mode'] = CENTRAL_CONIC_SPHERE_CLOSEST
            try:
                return link, rebuild_surface_projection(link, sketch, target_shape, target_names)
            except ValueError:
                return _new_spherical_conic_trim(link, source, face, projection_error)
        if link['direction_mode'] in ('closest_circle_cone', CONE_PATCH_CIRCLE_CLOSEST):
            try:
                _, selected = closest_conic_on_cone_rim(source, face, sector=not conical_sector(face)[4])
            except ValueError:
                raise projection_error from None
            link['direction_mode'] = selected
            validate_surface_projection(link)
            return link, rebuild_surface_projection(link, sketch, target_shape, target_names)
        if (link['direction_mode'] == CYLINDER_PATCH_CIRCLE_CLOSEST
                and source.geom_type == cad.GeomType.CIRCLE and not source.is_closed
                and reference.get('kind') == 'face' and not preserve_eccentric):
            try:
                path = closest_angular_clamped_cylinder_arc(source, face)
            except ValueError:
                # The older path continues to cover genuine eccentric or
                # otherwise different source families. It is never a replay
                # fallback for a saved pinned clamp.
                pass
            else:
                link['direction_mode'] = CYLINDER_ARC_CLAMP_MODE
                link['section_topology'] = [{'closed': False, 'types': ['CIRCLE']}]
                link[CYLINDER_ARC_CLAMP_WITNESS] = pin_cylinder_arc_clamp(
                    path, face, reference, target_shape, target_names)
                validate_surface_projection(link)
                return link, rebuild_surface_projection(link, sketch, target_shape, target_names)
        if link['direction_mode'] in ('closest_circle_cylinder', CYLINDER_PATCH_CIRCLE_CLOSEST):
            # Preserve the old recipe when it succeeds; the newer one
            # certifies offset circles and regular sector boundary clamping.
            link['direction_mode'] = ECCENTRIC_CIRCLE_CYLINDER_CLOSEST
            try:
                return link, rebuild_surface_projection(link, sketch, target_shape, target_names)
            except ConicAzimuthUncertain:
                link['direction_mode'] = coverage_modes[0 if cylindrical_rectangle(face)[2] else 1]
                validate_surface_projection(link)
                return link, rebuild_surface_projection(link, sketch, target_shape, target_names)
        round_fallbacks = {'closest_cone': PIECEWISE_CONE_CLOSEST,
                           SPHERE_PATCH_LINE_CLOSEST: PIECEWISE_SPHERE_CLOSEST,
                           TORUS_LINE_CLOSEST: PIECEWISE_TORUS_CLOSEST,
                           TORUS_CIRCLE_CLOSEST: PIECEWISE_TORUS_ARC_CLOSEST}
        if link['direction_mode'] in round_fallbacks:
            link['direction_mode'] = round_fallbacks[link['direction_mode']]
            try:
                geometry = _piecewise_round_closest_group(link,source,face,creating=True)
            except ValueError:
                if mode != TORUS_CIRCLE_CLOSEST:
                    raise
                _, selected = closest_conic_on_torus_rim(source, face, sector=None)
                link['direction_mode'] = selected
                validate_surface_projection(link)
                return link, rebuild_surface_projection(link, sketch, target_shape, target_names)
            validate_surface_projection(link)
            return link,geometry
        if link['direction_mode'] != 'closest':
            raise
        # Existing in-band projections keep their exact recipe and version.
        link['direction_mode'] = CLOSEST_CYLINDER_TRIM
        try:
            geometry = rebuild_surface_projection(link, sketch, target_shape, target_names)
        except SurfaceProjectionReferenceLost:
            raise
        except ValueError as trim_error:
            try:
                cylinder, _, full, _, _ = cylindrical_rectangle(face)
            except ValueError:
                raise trim_error from None
            chord = source.position_at(1.) - source.position_at(0.)
            axis = cad.Vector(cylinder.Axis().Direction().Coord())
            height_delta = chord.dot(axis)
            if abs(height_delta) > 1.e-8 and (chord - axis * height_delta).length > 1.e-8:
                link['direction_mode'] = CLOSEST_SPATIAL_CYLINDER
            elif not full and chord.length > 1.e-8 and abs(height_delta) <= 1.e-8:
                link['direction_mode'] = CLOSEST_CYLINDER_SECTOR_ARC
            else:
                raise trim_error
            try:
                geometry = rebuild_surface_projection(link, sketch, target_shape, target_names)
            except ValueError:
                if link['direction_mode'] != CLOSEST_SPATIAL_CYLINDER:
                    raise
                link['direction_mode'] = PIECEWISE_CYLINDER_CLOSEST
                geometry = _piecewise_round_closest_group(link,source,face,creating=True)
                if (set(link['section_roles']) <= {'inside-bottom', 'inside-middle', 'inside-top'}
                        and len(link['section_roles']) > 1):
                    try:
                        link[CYLINDER_AXIAL_RIM_WITNESS] = pin_cylinder_axial_rims(
                            link, source, face, target_shape, target_names)
                    except (ValueError, RuntimeError):
                        # Keep an already supported legacy geometry when its
                        # donor certification does not apply; never replay a
                        # certified path with that weaker recipe.
                        pass
                validate_surface_projection(link)
    return link, geometry


def _has_surface_projection_graph(graph, mode=None):
    if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
        return False
    for feature in graph['features']:
        params = feature.get('parameters') if isinstance(feature, dict) and feature.get('kind') == 'planar_sketch' else None
        if isinstance(params, dict) and isinstance(params.get('links'), list):
            if any(isinstance(link, dict) and link.get('operation') == PROJECT_SURFACE
                   and (mode is None or link.get('direction_mode') == mode) for link in params['links']):
                return True
    return False


def has_sketch_surface_projection_manifest(manifest, mode=None):
    graphs = [manifest.get('feature_graph')]
    history = manifest.get('graph_history')
    if isinstance(history, dict):
        for key in ('undo', 'redo'):
            if isinstance(history.get(key), list):
                graphs.extend(history[key])
    draft = manifest.get('sketch_draft')
    if isinstance(draft, dict):
        graphs.append(draft.get('graph'))
    return any(_has_surface_projection_graph(graph, mode) for graph in graphs)
